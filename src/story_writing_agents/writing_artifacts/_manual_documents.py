"""User-led document snapshots and writes under the artifact repository lease."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from ..errors import WorkspaceFormatError, WorkspaceSecurityError
from ._manual_document_custody import (
    ManualDocumentConflict,
    ManualDocumentCustody,
    SavedDocumentChange,
)
from ._storage import SecureFileSnapshot, SecureWorkspaceStorage
from .catalog import ArtifactKind, canonical_artifact_kind
from .outline_review import (
    MAX_OUTLINE_REVIEW_BYTES,
    OUTLINE_DOCUMENT_PATH,
    OUTLINE_REVIEW_PATH,
    OutlineReviewError,
    SavedOutlineReviewSnapshot,
    is_selected_commit_path,
    validate_outline_review,
)
from .relationship_policy import (
    MAX_RELATIONSHIP_ARTIFACTS,
    MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
    MAX_RELATIONSHIP_STATE_UTF8_BYTES,
    project_manual_link_breaks,
)


_LINE_END = re.compile(rb"\r\n|\r|\n")


class ManualDocumentAction(StrEnum):
    SAVE = "save"
    RENAME = "rename"
    DELETE = "delete"


@dataclass(frozen=True, slots=True)
class ManualDocumentEdit:
    """One validated user document operation with its exact source precondition."""

    action: ManualDocumentAction
    path: str
    expected_sha256: str | None
    content: bytes | None = field(default=None, repr=False)
    destination: str | None = None

    def __post_init__(self) -> None:
        if type(self.action) is not ManualDocumentAction or canonical_artifact_kind(self.path) is None:
            raise ValueError("invalid manual document operation")
        digest = self.expected_sha256
        if digest is not None and (type(digest) is not str or re.fullmatch(r"[a-f0-9]{64}", digest) is None):
            raise ValueError("invalid document revision")
        if self.action is ManualDocumentAction.SAVE:
            if type(self.content) is not bytes or self.destination is not None:
                raise ValueError("a Save requires the exact document bytes")
            if len(self.content) > MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES:
                raise ValueError("the document exceeds the saved document size limit")
            _require_document_utf8(self.content)
            return
        if canonical_artifact_kind(self.path) is not ArtifactKind.MANUSCRIPT or digest is None or self.content is not None:
            raise ValueError("only an existing manuscript can be renamed or deleted")
        if self.action is ManualDocumentAction.RENAME:
            if canonical_artifact_kind(self.destination) is not ArtifactKind.MANUSCRIPT or self.destination == self.path:
                raise ValueError("choose a different manuscript destination")
        elif self.destination is not None:
            raise ValueError("a deletion has no destination")


@dataclass(frozen=True, slots=True)
class ManualDocumentLinkBreak:
    """One currently saved source location affected by the proposed operation."""

    source_path: str
    source_sha256: str
    line: int
    target_path: str


@dataclass(frozen=True, slots=True)
class ManualDocumentSnapshot:
    """Related saved bytes and a content-free proof usable over a user decision."""

    documents: tuple[tuple[str, bytes | None], ...] = field(repr=False)
    broken_links: tuple[ManualDocumentLinkBreak, ...] = ()

    @property
    def fingerprint(self) -> str:
        proof = (
            tuple((path, _digest(data)) for path, data in self.documents),
            tuple((link.source_path, link.source_sha256, link.line, link.target_path) for link in self.broken_links),
        )
        encoded = json.dumps(proof, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class ManualDocumentStore:
    """Read and change canonical files only inside its repository's existing lease."""

    def __init__(
        self,
        storage: SecureWorkspaceStorage,
        canonical_state: Callable[[], dict[str, bytes]],
        *,
        staging_directory: str,
        custody_path: str,
        review_custody_path: str,
    ) -> None:
        self._storage = storage
        self._canonical_state = canonical_state
        self._staging_directory = staging_directory
        self._custody = ManualDocumentCustody(
            storage, custody_path, staging_directory,
            max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
            max_paths=MAX_RELATIONSHIP_ARTIFACTS,
            max_state_bytes=MAX_RELATIONSHIP_STATE_UTF8_BYTES,
        )
        self._review_custody = ManualDocumentCustody(
            storage, review_custody_path, staging_directory,
            max_bytes=MAX_OUTLINE_REVIEW_BYTES, max_paths=1,
            max_state_bytes=MAX_OUTLINE_REVIEW_BYTES, review_only=True,
        )

    def read_saved_outline_review(self) -> SavedOutlineReviewSnapshot:
        try:
            outline = self._storage.read_bytes(
                OUTLINE_DOCUMENT_PATH, max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
            )
            review = self._storage.read_bytes_if_exists(
                OUTLINE_REVIEW_PATH, max_bytes=MAX_OUTLINE_REVIEW_BYTES,
            )
            _require_document_utf8(outline)
            return SavedOutlineReviewSnapshot(review, hashlib.sha256(outline).hexdigest())
        except (WorkspaceFormatError, WorkspaceSecurityError, OSError):
            raise OutlineReviewError("Saved outline review could not be read.") from None

    def save_outline_review(
        self, payload: bytes, *, expected_outline_sha256: str, expected_review_sha256: str | None,
    ) -> SavedOutlineReviewSnapshot:
        if type(expected_outline_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", expected_outline_sha256) is None:
            raise ValueError("invalid saved outline revision")
        if validate_outline_review(payload) != expected_outline_sha256:
            raise ManualDocumentConflict("review envelope does not match the expected saved outline")
        if expected_review_sha256 is not None and (
            type(expected_review_sha256) is not str
            or re.fullmatch(r"[a-f0-9]{64}", expected_review_sha256) is None
        ):
            raise ValueError("invalid saved review revision")

        def require_outline() -> None:
            outline = self._storage.read_bytes(
                OUTLINE_DOCUMENT_PATH, max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
            )
            if _digest(_require_document_utf8(outline)) != expected_outline_sha256:
                raise ManualDocumentConflict("the saved outline changed")

        require_outline()
        current_review = self._storage.read_bytes_if_exists(
            OUTLINE_REVIEW_PATH, max_bytes=MAX_OUTLINE_REVIEW_BYTES,
        )
        if _digest(current_review) != expected_review_sha256:
            raise ManualDocumentConflict("the saved outline review changed")
        try:
            with self._review_custody.mutation("save", OUTLINE_REVIEW_PATH, None) as record:
                self._publish_save(
                    OUTLINE_REVIEW_PATH, payload, expected_review_sha256, record,
                    max_bytes=MAX_OUTLINE_REVIEW_BYTES, before_publish=require_outline,
                )
        except (FileExistsError, FileNotFoundError):
            raise ManualDocumentConflict("the saved outline review changed") from None
        return SavedOutlineReviewSnapshot(payload, expected_outline_sha256)

    def capture_saved_commit_changes(
        self, base: Mapping[str, bytes], selected_paths: tuple[str, ...] | None,
    ) -> tuple[SavedDocumentChange, ...]:
        if any(not is_selected_commit_path(path) for path in base) or (
            selected_paths is not None and (
                type(selected_paths) is not tuple
                or len(set(selected_paths)) != len(selected_paths)
                or any(not is_selected_commit_path(path) for path in selected_paths)
            )
        ):
            raise ValueError("expected selected Commit paths")
        documents = {path: content for path, content in base.items() if path != OUTLINE_REVIEW_PATH}
        document_paths = None if selected_paths is None else tuple(
            path for path in selected_paths if path != OUTLINE_REVIEW_PATH
        )
        changes = self._custody.capture(documents, document_paths) if document_paths != () else ()
        if selected_paths is not None and OUTLINE_REVIEW_PATH not in selected_paths:
            return changes
        review_base = {OUTLINE_REVIEW_PATH: base[OUTLINE_REVIEW_PATH]} if OUTLINE_REVIEW_PATH in base else {}
        try:
            review = self._review_custody.capture(
                review_base, None if selected_paths is None else (OUTLINE_REVIEW_PATH,),
            )
            for change in review:
                validate_outline_review(change.content)
        except (WorkspaceFormatError, WorkspaceSecurityError, ManualDocumentConflict, OSError):
            if selected_paths is not None:
                raise ManualDocumentConflict("the saved outline review could not be verified") from None
            return changes
        return tuple(sorted((*changes, *review), key=lambda item: item.path))

    def capture_saved_changes(
        self, base_documents: Mapping[str, bytes], selected_paths: tuple[str, ...] | None
    ) -> tuple[SavedDocumentChange, ...]:
        return self._custody.capture(base_documents, selected_paths)

    def inspect(
        self,
        paths: tuple[str, ...],
        edit: ManualDocumentEdit | None,
    ) -> ManualDocumentSnapshot:
        """Observe exact related files and only newly broken links."""
        if type(paths) is not tuple or any(canonical_artifact_kind(path) is None for path in paths):
            raise ValueError("expected canonical document paths")
        if len(set(paths)) != len(paths):
            raise ValueError("expected distinct document paths")
        if edit is not None and (
            type(edit) is not ManualDocumentEdit or edit.path not in paths
            or (edit.destination is not None and edit.destination not in paths)
        ):
            raise ValueError("the inspection must cover the operation")
        documents = tuple((path, self._read(path)) for path in paths)
        if edit is None or edit.action is ManualDocumentAction.SAVE:
            return ManualDocumentSnapshot(documents)
        related = dict(documents)
        if _digest(related[edit.path]) != edit.expected_sha256 or (
            edit.destination is not None and related[edit.destination] is not None
        ):
            return ManualDocumentSnapshot(documents)
        state = self._canonical_state()
        if any(state.get(path) != data for path, data in documents):
            raise ManualDocumentConflict("saved documents changed during inspection")
        links = project_manual_link_breaks(state, edit.path, edit.destination)
        warnings = []
        line_positions: dict[str, tuple[int, int, str]] = {}
        for source, edge in links:
            data = state[source]
            previous = line_positions.get(source)
            if previous is None:
                previous = (0, 1, hashlib.sha256(data).hexdigest())
            cursor, line, digest = previous
            end = edge.destination_start_utf8_byte
            line += sum(1 for _ in _LINE_END.finditer(data, cursor, end))
            line_positions[source] = (end, line, digest)
            warnings.append(ManualDocumentLinkBreak(source, digest, line, edge.target_path))
        return ManualDocumentSnapshot(documents, tuple(dict.fromkeys(warnings)))

    def apply(
        self,
        paths: tuple[str, ...],
        edit: ManualDocumentEdit | None,
        *,
        expected_fingerprint: str,
    ) -> ManualDocumentSnapshot:
        """Recheck the user-held proof immediately before the exact filesystem operation."""
        inspection = self.inspect(paths, edit)
        if inspection.fingerprint != expected_fingerprint:
            raise ManualDocumentConflict("saved document preconditions changed")
        if edit is None:
            return inspection
        observed = dict(inspection.documents)
        if _digest(observed[edit.path]) != edit.expected_sha256:
            raise ManualDocumentConflict("the saved document changed")
        if edit.destination is not None and observed[edit.destination] is not None:
            raise ManualDocumentConflict("the destination already exists")
        try:
            with self._custody.mutation(edit.action.value, edit.path, edit.destination) as record:
                if edit.action is ManualDocumentAction.SAVE:
                    assert edit.content is not None
                    self._publish_save(
                        edit.path, edit.content, edit.expected_sha256, record,
                        max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
                    )
                elif edit.action is ManualDocumentAction.RENAME:
                    assert edit.expected_sha256 is not None and edit.destination is not None
                    self._storage.rename_document(
                        edit.path, edit.destination, expected_sha256=edit.expected_sha256,
                        max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
                        before_move=lambda original: record(original, original, None),
                    )
                else:
                    assert edit.expected_sha256 is not None
                    self._storage.unlink(
                        edit.path,
                        expected_sha256=edit.expected_sha256,
                        retirement_directory=self._staging_directory,
                        before_retire=lambda original, retired: record(original, None, retired),
                    )
        except (FileExistsError, FileNotFoundError) as exc:
            raise ManualDocumentConflict("saved document preconditions changed") from exc
        return inspection

    def _publish_save(
        self, path: str, content: bytes, expected_sha256: str | None,
        record: Callable[[SecureFileSnapshot | None, SecureFileSnapshot, str | None], None],
        *, max_bytes: int, before_publish: Callable[[], None] | None = None,
    ) -> None:
        def record_publication(original: SecureFileSnapshot | None, staged: SecureFileSnapshot) -> None:
            if before_publish is not None:
                before_publish()
            record(original, staged, None)

        if expected_sha256 is None:
            self._storage.publish_bytes(
                path, content, expected_sha256=None, expected_exists=False,
                create_only=True, staging_directory=self._staging_directory,
                before_create=lambda staged: record_publication(None, staged),
            )
        else:
            self._storage.replace_manual_document(
                path, content, expected_sha256=expected_sha256,
                staging_directory=self._staging_directory, max_bytes=max_bytes,
                before_exchange=record_publication,
            )

    def _read(self, path: str) -> bytes | None:
        data = self._storage.read_bytes_if_exists(path, max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES)
        return None if data is None else _require_document_utf8(data)


def _require_document_utf8(data: bytes) -> bytes:
    try:
        data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise WorkspaceFormatError("artifact content is not strict UTF-8") from exc
    if b"\x00" in data:
        raise WorkspaceFormatError("artifact content contains NUL")
    return data


def _digest(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()
