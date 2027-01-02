"""Session-owned checkpoint and saved-review publication for outline help."""

from __future__ import annotations

import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
from threading import RLock
from typing import Literal
from uuid import uuid4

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
from .writing_history import (
    HistoryDetail, OutlineHistoryCache, OutlineHistoryRecords, WritingHistoryStore, is_local_outline_display,
)
from .writing_outline import (
    OutlineCheckpointFrame,
    OutlineHistoryRef,
    OutlineHistoryRequest,
    OutlineHistoryState,
    OutlinePersistenceNotice,
    OutlineRestore,
    OutlineRestoredTurn,
    OutlineUnavailable,
    decode_checkpoint,
    decode_outline_restored_reverted_review,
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


@dataclass(frozen=True, slots=True)
class OutlineHistoryResult:
    state: OutlineHistoryState | Literal["retired"]
    records: tuple[HistoryDetail, ...] = ()
    turns: tuple[OutlineRestoredTurn, ...] = ()
    missing: frozenset[str] = frozenset()


OutlineHistoryPreview = Callable[[tuple[HistoryDetail, ...]], None]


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

    def open(
        self, history: WritingHistoryStore, *, defer_history: bool = False,
    ) -> tuple[OutlineRestore, OutlineGuidePersistence]:
        """Return local restoration inputs and one callback capability for this guide."""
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

            persistence = OutlineGuidePersistence(self, token, history)
        requested = None if frame is None else OutlineHistoryRequest(
            frame.work_id, frame.history_group_id, frame.draft_revision, frame.history_refs,
            tuple(item.history_record_id for item in frame.proposal_history if item.history_record_id is not None),
            tuple(item.record_id for item in frame.retries if item.record_id is not None),
        )
        result = OutlineHistoryResult("empty")
        if requested is not None and requested.record_ids:
            result = OutlineHistoryResult("pending") if defer_history else persistence.read_history(requested)
            if result.state == "partial":
                notices.append(_notice("recovery", "history_incomplete", "Some prior outline dialogue could not be restored from History."))
            elif result.state == "unavailable":
                notices.append(_notice("recovery", "history_unavailable", "Prior outline dialogue could not be read safely from History."))
        return (
            OutlineRestore(
                observed.outline_sha256, saved_review, frame, group_id, result.turns, tuple(notices),
                "unavailable" if result.state == "retired" else result.state, result.missing,
            ),
            persistence,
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

    def __init__(self, owner: OutlineSessionState, token: object, history: WritingHistoryStore) -> None:
        self._owner, self._token = owner, token
        self._history = history
        self._history_cache = OutlineHistoryCache()

    def checkpoint(self, state: OutlineCheckpointFrame) -> OutlinePersistenceNotice | None:
        return self._owner.checkpoint(self._token, state)

    def discard(self, *, work_id: str, state_revision: int) -> OutlinePersistenceNotice | None:
        return self._owner.discard(self._token, work_id=work_id, state_revision=state_revision)

    def operation_binding(self) -> SessionArtifactBinding:
        return self._owner.operation_binding(self._token)

    def require_active(self) -> None:
        self._owner.require_active(self._token)



    def read_history(
        self, request: OutlineHistoryRequest, on_preview: OutlineHistoryPreview | None = None,
    ) -> OutlineHistoryResult:
        """Check the attachment and perform the read without the checkpoint lock."""
        try:
            binding = self.operation_binding()
            record_ids = request.record_ids
            if not record_ids:
                return OutlineHistoryResult("empty")
            pin = binding.acquire_generation_pin()
            try:
                def publish_prefix(prefix: OutlineHistoryRecords) -> None:
                    confirmed = _project_history(
                        request, prefix, tuple(detail.entry.record_id for detail in prefix.records),
                    ).records
                    if confirmed and on_preview is not None:
                        binding.require_generation_pin(pin)
                        self.require_active()
                        on_preview(confirmed)

                if on_preview is None:
                    read = self._history.read_outline_records(request.group_id, record_ids, self._history_cache)
                else:
                    read = self._history.read_outline_records(
                        request.group_id, record_ids, self._history_cache, publish_prefix,
                    )
                result = _project_history(request, read, record_ids)
                binding.require_generation_pin(pin)
            finally:
                pin.close()
            self.require_active()
        except OutlineUnavailable:
            return OutlineHistoryResult("retired")
        except _STORAGE_ERRORS:
            return OutlineHistoryResult("unavailable", missing=frozenset(request.record_ids))
        return result


_OUTLINE_HISTORY_PURPOSES = {
    "outline_guide": "guide", "outline_review": "review", "outline_edit": "edit",
    "outline_placement": "placement", "outline_transform": "transform", "outline_applied-review": "applied-review",
}


def _focused_review_matches(
    detail: HistoryDetail, ref: OutlineHistoryRef | None, submitted: dict[str, object],
) -> bool:
    action = submitted.get("action")
    if (
        ref is None or ref.execution_kind != "applied-review" or ref.answer_id is not None
        or not isinstance(action, dict) or action.get("kind") != "review_applied"
        or action.get("work_key") != ref.work_key
    ):
        return False
    if not ref.plot_accepted:
        return True
    result = (detail.response or {}).get("outline_applied_review")
    if (
        detail.entry.status != "completed" or not isinstance(result, dict)
        or result.get("record_id") != detail.entry.record_id
        or result.get("status") not in ("complete", "partial")
        or type(result.get("findings")) is not list
        or type(action.get("draft_revision")) is not int or action["draft_revision"] != result.get("draft_revision")
    ):
        return False
    fields = (("review_id", "id"), ("proposal_id", "proposal_id"), ("work_key", "work_key"),
              ("attempt_id", "attempt_id"), ("draft_sha256", "draft_sha256"))
    if not all(isinstance(action.get(source), str) and action[source] == result.get(target)
               for source, target in fields):
        return False
    applications = action.get("applications")
    if applications not in (None, []) or result.get("applications") not in (None, []):
        if not _focused_applications_match(action, result):
            return False
    reverted = action.get("reverted_scopes", [])
    if type(reverted) is not list or not all(isinstance(scope, str) for scope in reverted):
        return False
    if reverted != result.get("reverted_scopes", []):
        return False
    changes = result.get("changes")
    if (
        type(changes) is not list or not changes or not all(isinstance(scope, str) for scope in changes)
        or len(set(changes)) != len(changes) or len(set(reverted)) != len(reverted)
        or not set(reverted) <= set(changes)
    ):
        return False
    if applications and set(changes) != {scope for member in applications for scope in member["changes"]}:
        return False
    eligible = set(changes) - set(reverted)
    findings = result["findings"]
    if not eligible:
        return _only_reverted_scopes(result, action)
    if not all(type(row) is dict and isinstance(row.get("scope"), str) and row["scope"] in eligible for row in findings):
        return False
    return bool(findings) and len({row["scope"] for row in findings}) == len(findings)


def _focused_applications_match(action: dict[str, object], result: dict[str, object]) -> bool:
    applications = action.get("applications")
    if type(applications) is not list or not applications or applications != result.get("applications"):
        return False
    prior_revision = -1
    proposals = set()
    for member in applications:
        if not isinstance(member, dict) or member.keys() != {"proposal_id", "draft_revision", "draft_sha256", "changes"}:
            return False
        proposal, revision, sha = member["proposal_id"], member["draft_revision"], member["draft_sha256"]
        changes = member["changes"]
        if (
            not isinstance(proposal, str) or proposal in proposals or type(revision) is not int
            or revision <= prior_revision or not isinstance(sha, str) or len(sha) != 64
            or any(ch not in "0123456789abcdef" for ch in sha)
            or type(changes) is not list or not changes or not all(isinstance(scope, str) for scope in changes)
        ):
            return False
        prior_revision = revision
        proposals.add(proposal)
    last = applications[-1]
    return all(last[key] == action.get(key) for key in ("proposal_id", "draft_revision", "draft_sha256"))


def _only_reverted_scopes(result: dict[str, object], action: dict[str, object]) -> bool:
    changes, reverted = result.get("changes"), result.get("reverted_scopes")
    assessment = result.get("reverted_assessment")
    if (
        result.get("status") != "complete" or type(reverted) is not list or type(changes) is not list
        or not changes or not all(isinstance(scope, str) for scope in (*changes, *reverted))
        or set(reverted) != set(changes) or result.get("completed_todo_id") is not None
        or result.get("findings") != [] or not isinstance(assessment, dict)
        or assessment.keys() - {"decision_key"} != {"assessment", "reason", "scope", "quote"}
        or not isinstance(assessment["reason"], str) or not assessment["reason"].strip()
    ):
        return False
    scope, quote, decision = assessment["scope"], assessment["quote"], assessment.get("decision_key")
    quoted = isinstance(scope, str) and scope in reverted and isinstance(quote, str) and bool(quote.strip())
    if assessment["assessment"] == "no_material_change":
        return decision is None and (quoted or scope is None and quote is None)
    checked_scopes = action.get("current_check_scopes")
    if (
        assessment["assessment"] != "decision_impact" or not quoted
        or not isinstance(checked_scopes, list) or scope not in checked_scopes
    ):
        return False
    offered = action.get("current_check_decision_keys")
    keys = offered.get(scope) if isinstance(offered, dict) else None
    return isinstance(decision, str) and isinstance(keys, list) and decision in keys


def _project_history(
    request: OutlineHistoryRequest, read: OutlineHistoryRecords, record_ids: tuple[str, ...],
) -> OutlineHistoryResult:
    """Correlate exact author input and accepted output without exposing unchecked material."""
    records = {detail.entry.record_id: detail for detail in read.records}
    refs = {ref.record_id: ref for ref in request.refs}
    missing = set(record_ids) - records.keys()
    missing.update(issue.record_id for issue in read.issues if issue.record_id is not None
                   and issue.section in ("request", "response"))
    incomplete = bool(read.issues)
    turns: list[OutlineRestoredTurn] = []
    dialogue = []
    proposals = frozenset(request.proposal_record_ids)
    total = 0
    for record_id in record_ids:
        detail = records.get(record_id)
        if detail is None:
            continue
        entry, submitted = detail.entry, detail.request or {}
        ref = refs.get(record_id)
        purpose = _OUTLINE_HISTORY_PURPOSES.get(entry.activity)
        if purpose is None or submitted.get("purpose") != purpose or (
            purpose == "applied-review" and not _focused_review_matches(detail, ref, submitted)
        ) or (
            ref is not None and ref.answer_id is not None
            and (entry.activity != "outline_guide" or submitted.get("answer_id") != ref.answer_id)
        ):
            missing.add(record_id)
            incomplete = True
            continue
        author = message = question = metadata = None
        request_complete = True
        try:
            if ref is not None and ref.answer_id is not None:
                author = _history_text(submitted.get("answer"), required=True)
            elif entry.activity == "outline_edit" or submitted.get("directive") is not None:
                author = _history_text(submitted.get("directive"), required=True)
        except _STORAGE_ERRORS:
            request_complete = False
            incomplete = True
            missing.add(record_id)
        # Recorded evaluation and item review results can be valid without
        # a general dialogue reply. They stay available as their own cards.
        response = detail.response or {}
        is_message = (
            ref is not None and ref.plot_accepted and purpose != "applied-review"
            and ref.work_key not in ("evaluation", "item-review")
        )
        try:
            if is_message:
                if entry.status != "completed":
                    raise ValueError("Unqualified outline response reference.")
                displayed = response.get("displayed")
                if type(displayed) is dict:
                    message = _history_text(displayed.get("message"), required=True)
                    question = _history_text(displayed.get("question"))
                else:
                    message = _history_text(response.get("text"), required=True)
                if not is_local_outline_display(entry.activity, response, message, question):
                    metadata = detail.response_metadata
        except _STORAGE_ERRORS:
            message = question = metadata = None
            missing.add(record_id)
            incomplete = True
        if not request_complete:
            # A previously accepted independent response can be displayed but
            # must not overwrite an unverified answer in the domain.
            author = None
        size = sum(len(value.encode("utf-8")) for value in (author, message, question) if value is not None)
        if total + size > _MAX_HISTORY_BYTES:
            missing.add(record_id)
            incomplete = True
            continue
        total += size
        if ref is not None:
            reverted_review = None
            if purpose == "applied-review" and ref.plot_accepted:
                focused = response["outline_applied_review"]
                if _only_reverted_scopes(focused, submitted["action"]):
                    reverted_review = decode_outline_restored_reverted_review(focused)
            turns.append(OutlineRestoredTurn(ref, author, message, question, metadata, reverted_review=reverted_review))
        if ref is not None or record_id in proposals:
            visible_author = author if author is not None or (ref is not None and ref.answer_id is not None) else (
                _history_text_if_valid(submitted.get("answer"))
            )
            dialogue.append(_dialogue_detail(detail, ref, visible_author, message, question, is_message))
    dialogue.sort(key=lambda detail: (detail.entry.sequence or 0, detail.entry.record_id))
    return OutlineHistoryResult("partial" if incomplete or missing else "ready", tuple(dialogue), tuple(turns), frozenset(missing))


def _dialogue_detail(
    detail: HistoryDetail, ref: OutlineHistoryRef | None, author: str | None, message: str | None, question: str | None,
    is_message: bool,
) -> HistoryDetail:
    # Fresh projections never expose the mutable storage-cache dictionaries.
    # Keep only the values needed to render dialogue and its structured cards.
    request, response = detail.request or {}, detail.response or {}
    action = request.get("action")
    submitted = {"purpose": request.get("purpose")}
    if request.get("purpose") == "review":
        submitted["outline_draft_sha256"] = request.get("outline_draft_sha256")
    if author is not None:
        submitted["answer" if request.get("answer") is not None else "directive"] = author
    if type(action) is dict:
        submitted["action"] = {
            key: action[key] for key in ("kind", "proposal_id") if isinstance(action.get(key), str)
        }
    displayed = None
    if is_message and message is not None:
        displayed = {"message": message, "question": question}
    elif ref is not None and ref.plot_accepted and ref.work_key in ("evaluation", "item-review"):
        source = response.get("displayed")
        if type(source) is dict:
            displayed = {key: _history_text_if_valid(source.get(key)) for key in ("message", "question")}
            if source.get("question") is not None and displayed["question"] is None:
                displayed = None
        elif text := _history_text_if_valid(response.get("text")):
            displayed = {"message": text}
    projected = {
        "message": _history_text_if_valid(response.get("message")),
        "displayed": displayed,
        "displayed_local_notice": response.get("displayed_local_notice"),
    }
    if (
        "outline_review_display" in response and ref is not None
        and ref.plot_accepted and ref.work_key == "evaluation"
    ):
        review = response["outline_review_display"]
        # An invalid structured result must not look like an older summary-only result.
        projected["outline_review_display"] = deepcopy(review) if type(review) is dict else None
    if (
        ref is not None and ref.plot_accepted and ref.execution_kind == "applied-review"
        and _focused_review_matches(detail, ref, request)
    ):
        focused = response["outline_applied_review"]
        accepted = {key: deepcopy(focused[key]) for key in (
            "id", "proposal_id", "work_key", "draft_revision", "draft_sha256", "status", "reason",
            "attempt_id", "record_id", "changes", "unresolved", "completed_todo_id",
            "unresolved_connections", "applications", "reverted_scopes", "reverted_assessment",
        ) if key in focused}
        effects = []
        links = []
        record_id = detail.entry.record_id
        for finding in focused["findings"]:
            if not isinstance(finding, dict) or not isinstance(finding.get("scope"), str):
                continue
            connections = finding.get("connections")
            proven = [deepcopy(link) for link in connections
                      if isinstance(link, dict) and link.get("record_id") == record_id] if type(connections) is list else []
            if finding.get("record_id") == record_id:
                effects.append({**deepcopy(finding), "connections": proven})
            elif proven:
                links.append({"scope": finding["scope"], "connections": proven})
        if effects or links or _only_reverted_scopes(focused, request["action"]):
            projected["outline_applied_review"] = {**accepted, "findings": effects, "connection_updates": links}
    return replace(detail, request=submitted, response=projected, events=deepcopy(detail.events))


def _history_text_if_valid(value: object) -> str | None:
    try:
        return _history_text(value)
    except _STORAGE_ERRORS:
        return None


def _history_text(value: object, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if type(value) is not str or "\0" in value or (required and not value.strip()):
        raise ValueError("Invalid outline history text.")
    value.encode("utf-8")
    return value
