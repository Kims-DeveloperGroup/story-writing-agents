"""Session-owned checkpoint and saved-review publication for outline help."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from hashlib import sha256
from threading import RLock
from typing import Literal
from uuid import uuid4

from .agents import PLOT_ARCHITECT
from .errors import WorkspaceFormatError, WorkspaceSecurityError
from .history_storage import AdvisoryHistoryError, encode_json, publish_json, read_json
from .workspace.session_artifact_binding import (
    SessionArtifactAccess,
    SessionArtifactBinding,
    SessionArtifactBindingError,
)
from .writing_artifacts.outline_review import OUTLINE_DOCUMENT_PATH
from .writing_artifacts.repository import ManualDocumentConflict
from .writing_commands import DocumentRevision
from .writing_history import WritingHistoryStore, is_local_outline_display
from .writing_outline import (
    OutlineCheckpointFrame,
    OutlinePersistenceNotice,
    OutlineRestore,
    OutlineRestoredTurn,
    OutlineUnavailable,
    decode_checkpoint,
    decode_saved_review,
    encode_checkpoint,
    encode_saved_review,
)


_CHECKPOINT_NAME = "checkpoint.json"
_MAX_CHECKPOINT_BYTES = 64 * 1024 * 1024
_MAX_HISTORY_BYTES = 64 * 1024 * 1024
_ID = re.compile(r"[a-f0-9]{32}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_STORAGE_ERRORS = (
    AdvisoryHistoryError, WorkspaceFormatError, WorkspaceSecurityError,
    SessionArtifactBindingError, ManualDocumentConflict, OSError, ValueError,
    UnicodeError, RecursionError, OverflowError,
)


class _CheckpointConflict(ValueError):
    """The observed checkpoint is outside the retained publication lineage."""


class _CheckpointInvalid(ValueError):
    """The saved envelope or its domain payload could not be validated."""


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    work_id: str
    state_revision: int
    frame: OutlineCheckpointFrame | None = field(repr=False)
    review_known: bool
    review_sha256: str | None
    pending_review_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class _SavedObservation:
    outline_sha256: str | None
    review_known: bool
    review_sha256: str | None
    content: bytes | None = field(default=None, repr=False)


def _notice(
    area: Literal["checkpoint", "saved_review", "recovery"], code: str, message: str,
    *, retryable: bool = True,
) -> OutlinePersistenceNotice:
    return OutlinePersistenceNotice(area, code, message, retryable)


def _digest(value: object | None) -> str | None:
    return None if value is None else sha256(encode_json(value)).hexdigest()


def _optional_digest(value: object) -> str | None:
    if value is not None and (type(value) is not str or _DIGEST.fullmatch(value) is None):
        raise ValueError("Invalid outline recovery digest.")
    return value


def _require_work(work_id: str, state_revision: int) -> None:
    if type(work_id) is not str or _ID.fullmatch(work_id) is None or (
        type(state_revision) is not int or not 0 <= state_revision < 2**63
    ):
        raise ValueError("Invalid outline recovery work identity.")


class OutlineSessionState:
    """Join immutable domain frames, private checkpoint CAS, and actual Save."""

    def __init__(self, binding: SessionArtifactBinding) -> None:
        self._binding = binding
        self._generation = binding.generation_provenance()
        self._session_id = binding.resources.identity.session_id
        self._lock = RLock()
        self._closed = False
        self._token: object | None = None
        self._group_id: str | None = None
        self._checkpoint_known = False
        self._checkpoint_digest: str | None = None
        self._record: _Checkpoint | None = None
        self._attempted: tuple[_Checkpoint, str] | None = None
        self._latest: OutlineCheckpointFrame | None = None
        self._initial_review: tuple[bool, str | None] = (False, None)
        self._terminal: tuple[str, int] | None = None
        self._discard_pending = False

    def rebind(self, binding: SessionArtifactBinding) -> None:
        """Refresh an ordinary Commit's binding without adopting another generation."""
        with self._lock:
            if self._closed or binding.generation_provenance() != self._generation or (
                binding.resources.identity != self._binding.resources.identity
            ):
                self._closed = True
                self._token = None
                raise SessionArtifactBindingError("The outline worktree generation changed. Reopen the session.")
            self._binding = binding

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._token = None

    def open(self, history: WritingHistoryStore) -> tuple[OutlineRestore, OutlineGuidePersistence]:
        """Return restoration inputs and one callback capability for this guide."""
        with self._lock:
            if self._closed:
                raise OutlineUnavailable("The writing session is closed.")
            self._token = token = object()
            notices: list[OutlinePersistenceNotice] = []
            observed = _SavedObservation(None, False, None)
            binding = self._binding.transfer_to_current_thread()
            try:
                with binding.open_ready_resources() as access:
                    try:
                        self._synchronize(access, refresh=True)
                        if self._discard_pending:
                            self._write_discard(access)
                        if (
                            not self._discard_pending and self._record is not None
                            and self._record.frame is None
                            and self._terminal == (self._record.work_id, self._record.state_revision)
                        ):
                            # The new guide has a fresh callback token. Keep
                            # the acknowledged tombstone/digest for durable CAS,
                            # and retire the earlier guide's in-memory barrier.
                            self._terminal = None
                    except _STORAGE_ERRORS as error:
                        notices.append(self._checkpoint_notice(error))
                    observed = self._observe_saved(access)
                    if self._record is not None and self._record.frame is not None and not self._discard_pending:
                        try:
                            acknowledged = self._acknowledged(self._record, observed)
                            if acknowledged != self._record:
                                self._persist(access, acknowledged)
                        except _STORAGE_ERRORS as error:
                            notices.append(self._checkpoint_notice(error))
            except _STORAGE_ERRORS:
                notices.append(_notice("recovery", "source_unavailable", "The saved outline or checkpoint could not be read."))

            frame = None if self._terminal is not None else self._latest
            if frame is None and self._terminal is None and self._record is not None:
                frame = self._record.frame
            if self._latest is not None and (
                self._record is None or self._record.frame != self._latest
            ):
                notices.append(_notice("checkpoint", "unsaved_checkpoint", "Recoverable outline work is retained locally. Retry checkpoint."))
            self._latest = frame
            group_id = frame.history_group_id if frame is not None else uuid4().hex
            self._group_id = group_id
            if frame is None:
                # A new work may begin from the observed saved review. An
                # unacknowledged recovered frame retains its original CAS
                # baseline even if its first checkpoint did not reach disk.
                self._initial_review = (observed.review_known, observed.review_sha256)
            saved_review = None
            if not observed.review_known:
                notices.append(_notice("saved_review", "review_unavailable", "The saved outline review could not be read safely."))
            elif observed.content is not None:
                try:
                    saved_review = decode_saved_review(observed.content)
                except _STORAGE_ERRORS:
                    notices.append(_notice("saved_review", "review_invalid", "The saved outline review contains invalid guide state."))
            if frame is not None and self._record is not None and self._record.frame is not None:
                record = self._record
                if observed.review_known and record.review_known and observed.review_sha256 != record.review_sha256:
                    notices.append(self._review_conflict())
                elif not record.review_known:
                    notices.append(_notice("saved_review", "review_revision_unknown", "The prior saved-review revision is unavailable; it cannot be replaced safely."))

            turns = ()
            if frame is not None and frame.history_refs:
                try:
                    pin = binding.acquire_generation_pin()
                    try:
                        turns, incomplete = _hydrate_history(history, frame)
                        binding.require_generation_pin(pin)
                    finally:
                        pin.close()
                except _STORAGE_ERRORS:
                    turns, incomplete = (), True
                if incomplete:
                    notices.append(_notice("recovery", "history_incomplete", "Some prior outline dialogue could not be restored from History."))
            return (
                OutlineRestore(observed.outline_sha256, saved_review, frame, group_id, turns, tuple(notices)),
                OutlineGuidePersistence(self, token),
            )

    def require_active(self, token: object) -> None:
        with self._lock:
            if self._closed or self._token is not token:
                raise OutlineUnavailable("The outline help session is no longer attached.")

    def operation_binding(self, token: object) -> SessionArtifactBinding:
        with self._lock:
            self.require_active(token)
            return self._binding.transfer_to_current_thread()

    def checkpoint(self, token: object, frame: OutlineCheckpointFrame) -> OutlinePersistenceNotice | None:
        with self._lock:
            try:
                self.require_active(token)
                if type(frame) is not OutlineCheckpointFrame or frame.history_group_id != self._group_id:
                    raise _CheckpointConflict("Outline work belongs to another guide.")
                _require_work(frame.work_id, frame.state_revision)
                encode_checkpoint(frame)
                if self._terminal is not None and (
                    frame.work_id == self._terminal[0] or self._discard_pending
                ):
                    raise _CheckpointConflict("The outline work was discarded.")
                latest = self._latest
                if latest is not None and (
                    frame.work_id != latest.work_id
                    or frame.state_revision < latest.state_revision
                    or (frame.state_revision == latest.state_revision and frame != latest)
                ):
                    raise _CheckpointConflict("The outline work revision changed.")
                self._latest = frame
                self._terminal = None
                binding = self._binding.transfer_to_current_thread()
                with binding.open_ready_resources() as access:
                    self._synchronize(access)
                    observed = self._observe_saved(access)
                    return self._persist_frame(access, frame, observed)
            except OutlineUnavailable:
                return _notice("checkpoint", "checkpoint_retired", "The outline help session is no longer attached.", retryable=False)
            except _STORAGE_ERRORS as error:
                return self._checkpoint_notice(error)

    def discard(self, token: object, *, work_id: str, state_revision: int) -> OutlinePersistenceNotice | None:
        with self._lock:
            try:
                self.require_active(token)
                _require_work(work_id, state_revision)
                if self._latest is not None and (
                    self._latest.work_id != work_id or state_revision < self._latest.state_revision
                ):
                    raise _CheckpointConflict("The outline work revision changed.")
                if self._terminal is not None and (
                    work_id != self._terminal[0] or state_revision < self._terminal[1]
                ):
                    raise _CheckpointConflict("The outline work was already discarded.")
                # Retire in memory first. Even a failed disk write cannot admit
                # a late callback from this work. An identical discard retries.
                self._terminal = (work_id, state_revision)
                self._latest = None
                self._discard_pending = True
                binding = self._binding.transfer_to_current_thread()
                with binding.open_ready_resources() as access:
                    self._synchronize(access)
                    self._write_discard(access)
                return None
            except OutlineUnavailable:
                return _notice("checkpoint", "checkpoint_retired", "The outline help session is no longer attached.", retryable=False)
            except _STORAGE_ERRORS as error:
                return self._checkpoint_notice(error)

    def saved(self, request_id: str, document: DocumentRevision) -> str | None:
        """Publish matching review only after the document host confirms actual Save."""
        if document.path != OUTLINE_DOCUMENT_PATH or document.sha256 is None:
            return None
        with self._lock:
            if self._closed or self._terminal is not None:
                return None
            try:
                binding = self._binding.transfer_to_current_thread()
                with binding.open_ready_resources() as access:
                    self._synchronize(access)
                    frame = self._latest or (self._record.frame if self._record is not None else None)
                    if frame is None:
                        return None
                    self._latest = frame
                    observed = self._observe_saved(access)
                    if frame.draft_sha256 != document.sha256:
                        # Independently edited saved bytes do not grant review
                        # publication. Retain the unresolved temporary work.
                        record = self._frame_record(frame, observed)
                        self._persist(access, record)
                        return None
                    if observed.outline_sha256 != document.sha256:
                        return "Outline saved. The saved outline changed before its review could be published."
                    notice = self._persist_frame(access, frame, observed)
                    return notice.message if notice is not None else None
            except _STORAGE_ERRORS as error:
                return self._checkpoint_notice(error).message

    def _observe_saved(self, access: SessionArtifactAccess) -> _SavedObservation:
        try:
            snapshot = access.repository.read_saved_outline_review()
            return _SavedObservation(
                snapshot.saved_outline_sha256, True, snapshot.sha256, snapshot.content,
            )
        except _STORAGE_ERRORS:
            try:
                data = access.repository.inspect_manual_documents((OUTLINE_DOCUMENT_PATH,)).documents[0][1]
                digest = None if data is None else sha256(data).hexdigest()
            except _STORAGE_ERRORS:
                digest = None
            return _SavedObservation(digest, False, None)

    def _frame_record(self, frame: OutlineCheckpointFrame, observed: _SavedObservation) -> _Checkpoint:
        record = self._record
        if record is not None and record.frame is not None:
            if record.work_id != frame.work_id:
                raise _CheckpointConflict("Another outline work is already stored.")
            if frame.state_revision < record.state_revision or (
                frame.state_revision == record.state_revision and frame != record.frame
            ):
                raise _CheckpointConflict("The stored outline work revision changed.")
            record = self._acknowledged(record, observed)
            return replace(record, state_revision=frame.state_revision, frame=frame)
        if record is not None and record.work_id == frame.work_id:
            raise _CheckpointConflict("The outline work was discarded.")
        known, digest = self._initial_review
        return _Checkpoint(frame.work_id, frame.state_revision, frame, known, digest)

    def _persist_frame(
        self, access: SessionArtifactAccess, frame: OutlineCheckpointFrame, observed: _SavedObservation,
    ) -> OutlinePersistenceNotice | None:
        record = self._frame_record(frame, observed)
        self._persist(access, record)
        if observed.outline_sha256 is None:
            return _notice("saved_review", "outline_unavailable", "The outline work was kept; the saved outline could not be checked.")
        if observed.outline_sha256 != frame.draft_sha256:
            return None
        try:
            payload = encode_saved_review(frame, saved_outline_sha256=observed.outline_sha256)
        except _STORAGE_ERRORS:
            return _notice("saved_review", "review_invalid", "The outline work was kept; its saved review is invalid or oversized.")
        if payload is None:
            return None
        if not observed.review_known or not record.review_known:
            return _notice("saved_review", "review_revision_unknown", "The outline work was kept; the saved review revision is unavailable.")
        if observed.review_sha256 != record.review_sha256:
            return self._review_conflict()
        target = sha256(payload).hexdigest()
        if target == observed.review_sha256:
            if record.pending_review_sha256 is not None:
                self._persist(access, replace(record, pending_review_sha256=None))
            return None
        pending = replace(record, pending_review_sha256=target)
        # Durable intent precedes sidecar publication. The frame supplies the
        # deterministic payload on retry; no duplicate review body is stored.
        self._persist(access, pending)
        try:
            saved = access.repository.save_outline_review(
                payload, expected_outline_sha256=observed.outline_sha256,
                expected_review_sha256=record.review_sha256,
            )
        except _STORAGE_ERRORS:
            return _notice("saved_review", "review_save_failed", "The outline work was kept; its saved review could not be published. Retry checkpoint.")
        if saved.sha256 != target:
            return _notice("saved_review", "review_save_unverified", "The saved review publication could not be verified.")
        try:
            self._persist(access, replace(pending, review_sha256=target, pending_review_sha256=None))
        except _STORAGE_ERRORS:
            return _notice("checkpoint", "review_ack_pending", "The review was saved; its checkpoint acknowledgement needs retry.")
        return None

    @staticmethod
    def _acknowledged(record: _Checkpoint, observed: _SavedObservation) -> _Checkpoint:
        if observed.review_known and record.pending_review_sha256 is not None and (
            observed.review_sha256 == record.pending_review_sha256
        ):
            return replace(record, review_known=True, review_sha256=observed.review_sha256, pending_review_sha256=None)
        return record

    def _write_discard(self, access: SessionArtifactAccess) -> None:
        assert self._terminal is not None
        work_id, revision = self._terminal
        if self._record is not None and self._record.frame is not None and (
            self._record.work_id != work_id or revision < self._record.state_revision
        ):
            raise _CheckpointConflict("The stored outline work revision changed.")
        # A terminal record keeps the CAS barrier but no draft or review data.
        record = _Checkpoint(work_id, revision, None, False, None)
        self._persist(access, record)
        self._discard_pending = False

    def _synchronize(self, access: SessionArtifactAccess, *, refresh: bool = False) -> None:
        """Reconcile exact attempted publication or reopen acknowledged work."""
        with access.open_outline_checkpoint_scope() as directory:
            raw = None if directory is None else read_json(directory, _CHECKPOINT_NAME, _MAX_CHECKPOINT_BYTES)
        digest = _digest(raw)
        if self._attempted is not None and digest == self._attempted[1]:
            self._record, self._checkpoint_digest = self._attempted
            self._checkpoint_known = True
            self._attempted = None
            return
        if self._checkpoint_known:
            if digest == self._checkpoint_digest:
                self._attempted = None
                return
            # A separate attachment may have continued this physical session.
            # Only a newly opened guide with no local unacknowledged work may
            # adopt the new durable checkpoint; live callbacks remain CAS-bound.
            acknowledged = self._record.frame if self._record is not None else None
            if not refresh or self._attempted is not None or self._discard_pending or self._latest != acknowledged:
                raise _CheckpointConflict("The private outline checkpoint changed.")
        elif raw is not None and (self._latest is not None or self._discard_pending):
            raise _CheckpointConflict("The previous private outline checkpoint could not be verified.")
        try:
            record = None if raw is None else self._decode(raw)
        except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
            raise _CheckpointInvalid("The private outline checkpoint contains invalid state.") from None
        if self._terminal is not None and record is not None and record.frame is not None and (
            record.work_id == self._terminal[0]
        ):
            raise _CheckpointConflict("Discarded outline work cannot be restored.")
        self._record, self._checkpoint_digest = record, digest
        self._checkpoint_known = True
        if refresh and not self._discard_pending:
            self._latest = None if record is None else record.frame
            self._terminal = None

    def _persist(self, access: SessionArtifactAccess, record: _Checkpoint) -> None:
        if not self._checkpoint_known:
            raise _CheckpointConflict("The prior private outline checkpoint is unavailable.")
        value = self._encode(record)
        digest = _digest(value)
        assert digest is not None
        if digest == self._checkpoint_digest:
            return
        self._attempted = (record, digest)
        with access.open_outline_checkpoint_scope(create=True) as directory:
            if directory is None:
                raise AdvisoryHistoryError("The outline checkpoint directory is unavailable.")
            publish_json(
                directory, _CHECKPOINT_NAME, value, limit=_MAX_CHECKPOINT_BYTES,
                expected_digest=self._checkpoint_digest,
            )
        self._record, self._checkpoint_digest = record, digest
        self._attempted = None

    def _encode(self, record: _Checkpoint) -> dict[str, object]:
        return {
            "schema_version": 1, "session_id": self._session_id, "generation": self._generation,
            "work_id": record.work_id, "state_revision": record.state_revision,
            "frame": None if record.frame is None else encode_checkpoint(record.frame),
            "review_known": record.review_known, "review_sha256": record.review_sha256,
            "pending_review_sha256": record.pending_review_sha256,
        }

    def _decode(self, raw: object) -> _Checkpoint:
        if type(raw) is not dict or raw.keys() != {
            "schema_version", "session_id", "generation", "work_id", "state_revision",
            "frame", "review_known", "review_sha256", "pending_review_sha256",
        } or (
            type(raw["schema_version"]) is not int or raw["schema_version"] != 1
            or raw["session_id"] != self._session_id or raw["generation"] != self._generation
            or type(raw["review_known"]) is not bool
        ):
            raise ValueError("Invalid private outline checkpoint envelope.")
        work_id, state_revision = raw["work_id"], raw["state_revision"]
        _require_work(work_id, state_revision)
        frame = None if raw["frame"] is None else decode_checkpoint(raw["frame"])
        review_sha256 = _optional_digest(raw["review_sha256"])
        pending_sha256 = _optional_digest(raw["pending_review_sha256"])
        if (
            (frame is not None and (frame.work_id != work_id or frame.state_revision != state_revision))
            or (not raw["review_known"] and (review_sha256 is not None or pending_sha256 is not None))
            or (frame is None and (raw["review_known"] or review_sha256 is not None or pending_sha256 is not None))
        ):
            raise ValueError("Inconsistent private outline checkpoint.")
        return _Checkpoint(work_id, state_revision, frame, raw["review_known"], review_sha256, pending_sha256)

    @staticmethod
    def _checkpoint_notice(error: Exception) -> OutlinePersistenceNotice:
        if isinstance(error, _CheckpointConflict):
            return _notice("checkpoint", "checkpoint_changed", "The outline checkpoint changed; recoverable work was kept.")
        if isinstance(error, _CheckpointInvalid):
            return _notice("recovery", "checkpoint_invalid", "The saved outline checkpoint contains invalid state and was preserved.")
        return _notice("checkpoint", "checkpoint_unavailable", "The outline checkpoint could not be read or saved. Retry checkpoint.")

    @staticmethod
    def _review_conflict() -> OutlinePersistenceNotice:
        return _notice("saved_review", "review_changed", "The saved outline review changed; the prior expected revision was retained.")


class OutlineGuidePersistence:
    """One guide's immutable callback capability, independent of UI thread."""

    def __init__(self, owner: OutlineSessionState, token: object) -> None:
        self._owner, self._token = owner, token

    def checkpoint(self, state: OutlineCheckpointFrame) -> OutlinePersistenceNotice | None:
        return self._owner.checkpoint(self._token, state)

    def discard(self, *, work_id: str, state_revision: int) -> OutlinePersistenceNotice | None:
        return self._owner.discard(self._token, work_id=work_id, state_revision=state_revision)

    def operation_binding(self) -> SessionArtifactBinding:
        return self._owner.operation_binding(self._token)

    def require_active(self) -> None:
        self._owner.require_active(self._token)


def _hydrate_history(
    history: WritingHistoryStore, frame: OutlineCheckpointFrame,
) -> tuple[tuple[OutlineRestoredTurn, ...], bool]:
    """Recover authorized answers and accepted discussion within the actual byte limit."""
    turns: list[OutlineRestoredTurn] = []
    incomplete = False
    total = 0
    for ref in frame.history_refs:
        if ref.answer_id is None and (not ref.plot_accepted or ref.work_key in ("evaluation", "item-review")):
            turns.append(OutlineRestoredTurn(ref, None, None, None))
            continue
        if total >= _MAX_HISTORY_BYTES:
            incomplete = True
            turns.append(OutlineRestoredTurn(ref, None, None, None))
            continue
        author = message = question = metadata = None
        try:
            detail = history.read(ref.record_id)
            entry = detail.entry
            if (
                entry.record_id != ref.record_id or entry.agent_id != PLOT_ARCHITECT
                or entry.group_id != frame.history_group_id or detail.request is None
                or (entry.activity, detail.request.get("purpose")) not in {
                    ("outline_guide", "guide"), ("outline_review", "review"), ("outline_edit", "edit"),
                }
            ):
                raise ValueError("Unqualified outline history reference.")
            if detail.read_issues:
                incomplete = True
            if ref.answer_id is not None:
                if entry.activity != "outline_guide" or detail.request.get("answer_id") != ref.answer_id:
                    raise ValueError("Unqualified outline answer reference.")
                author = _history_text(detail.request.get("answer"), required=True)
            elif entry.activity == "outline_edit":
                author = _history_text(detail.request.get("directive"), required=True)
            if ref.plot_accepted and ref.work_key != "evaluation":
                if entry.status != "completed" or detail.response is None:
                    raise ValueError("Unqualified outline response reference.")
                displayed = detail.response.get("displayed")
                if type(displayed) is not dict:
                    raise ValueError("Missing accepted outline message.")
                message = _history_text(displayed.get("message"), required=True)
                question = _history_text(displayed.get("question"))
                if not is_local_outline_display(entry.activity, detail.response, message, question):
                    metadata = detail.response_metadata
            size = sum(len(value.encode("utf-8")) for value in (author, message, question) if value is not None)
            if total + size > _MAX_HISTORY_BYTES:
                raise ValueError("Outline dialogue exceeds restoration limits.")
            total += size
        except _STORAGE_ERRORS:
            incomplete = True
            # A qualified author answer remains useful even if its Plot reply
            # was unavailable, but never retain unbounded or unqualified text.
            if author is not None:
                size = len(author.encode("utf-8"))
                if total + size <= _MAX_HISTORY_BYTES:
                    total += size
                else:
                    author = None
            message = question = metadata = None
        turns.append(OutlineRestoredTurn(ref, author, message, question, metadata))
    return tuple(turns), incomplete


def _history_text(value: object, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if type(value) is not str or "\0" in value or (required and not value.strip()):
        raise ValueError("Invalid outline history text.")
    value.encode("utf-8")
    return value
