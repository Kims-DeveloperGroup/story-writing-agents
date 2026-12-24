"""Conversation-scoped saved reference selection values and snapshot resolution.

The selecting consumer owns persistence and admission. This module consumes only
snapshots supplied through its owner's existing saved-artifact read boundary.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Literal

from .authorization import ReferenceAuthorizationError, select_reference_bytes
from .references import (
    MAX_REFERENCE_COUNT,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactContentSnapshot,
    ArtifactReference,
)


def _valid_digest(value: object) -> bool:
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


@dataclass(frozen=True, slots=True)
class ArtifactReferenceSelection:
    """One explicitly selected saved document or fixed inclusive line range.

    The whole-source digest identifies the original version. For a partial
    selection, the digest of the exact selected bytes (including line endings)
    also protects its original coordinates across a subsequent source change.
    """

    reference: ArtifactReference
    source_sha256: str
    range_sha256: str | None = None

    def __post_init__(self) -> None:
        if type(self.reference) is not ArtifactReference or not _valid_digest(self.source_sha256):
            raise ValueError("Invalid saved reference selection.")
        if self.range_sha256 is not None and (
            self.reference.line_range is None or not _valid_digest(self.range_sha256)
        ):
            raise ValueError("Invalid saved reference range fingerprint.")


@dataclass(frozen=True, slots=True)
class ArtifactSelectionStatus:
    """Content-free selection and its status in the current saved worktree."""

    selection: ArtifactReferenceSelection
    status: Literal["ready", "reselect", "unavailable"]
    current_sha256: str | None
    line_count: int | None
    previous_sha256: str | None = None

    def describe(self) -> dict[str, object]:
        reference = self.selection.reference
        lines = reference.line_range
        return {
            "path": reference.path,
            "source_path": "saved/" + reference.path,
            "status": self.status,
            "selected_sha256": self.previous_sha256 or self.selection.source_sha256,
            "current_sha256": self.current_sha256,
            "line_range": None if lines is None else {"start": lines.start, "end": lines.end},
            "line_count": self.line_count,
        }


@dataclass(frozen=True, slots=True)
class ArtifactSelectionCapture:
    """Validated selection with an immutable snapshot only where permitted.

    The snapshot retains the original saved line coordinates. Consumers must
    use the selected range when constructing their bounded read grants.
    """

    status: ArtifactSelectionStatus
    snapshot: ArtifactContentSnapshot | None = field(repr=False)


class ArtifactSelectionAccess:
    """Capture explicit selections without widening repository authority."""

    def __init__(self, read_current: Callable[[tuple[str, ...]], tuple[ArtifactContentSnapshot, ...]]) -> None:
        self._read_current = read_current

    def _snapshots(self, references: tuple[ArtifactReference, ...]) -> dict[str, ArtifactContentSnapshot]:
        paths = tuple(dict.fromkeys(reference.path for reference in references))
        if not paths:
            return {}
        snapshots = self._read_current(paths)
        if any(type(snapshot) is not ArtifactContentSnapshot or snapshot.path not in paths for snapshot in snapshots):
            raise ValueError("Invalid saved reference snapshot returned by artifact reader.")
        by_path = {snapshot.path: snapshot for snapshot in snapshots}
        if len(by_path) != len(snapshots):
            raise ValueError("Duplicate saved reference snapshot returned by artifact reader.")
        return by_path

    def source_metadata(self, reference: ArtifactReference) -> tuple[str, int] | None:
        """Describe a current saved source using the same reader as selection."""
        snapshot = self._snapshots((reference,)).get(reference.path)
        return None if snapshot is None else self._metadata(snapshot)

    @staticmethod
    def _metadata(snapshot: ArtifactContentSnapshot) -> tuple[str, int]:
        _, count = select_reference_bytes(snapshot.content, None, max_selected_bytes=MAX_VIEWER_UTF8_BYTES)
        return snapshot.source.source_sha256, count

    def replace(
        self,
        current: tuple[ArtifactReferenceSelection, ...],
        references: tuple[ArtifactReference, ...],
        *,
        reselect: tuple[ArtifactReference, ...] = (),
        expected_versions: Mapping[ArtifactReference, str] | None = None,
    ) -> tuple[ArtifactReferenceSelection, ...]:
        """Return all desired choices atomically, preserving existing range grants.

        A previously selected range is refreshed only when the caller explicitly
        reselects it. Adding or removing another source cannot authorize changed
        bytes at a stale range's coordinates. A supplied version check binds a
        newly chosen or reselected range to the snapshot seen by the author.
        """
        if type(references) is not tuple or type(reselect) is not tuple or any(
            type(reference) is not ArtifactReference for reference in (*references, *reselect)
        ):
            raise ValueError("Invalid saved reference choices.")
        references = tuple(dict.fromkeys(references))
        if len(references) > MAX_REFERENCE_COUNT:
            raise ValueError("Too many saved reference choices.")
        previous = {selection.reference: selection for selection in current}
        explicit = set(reselect)
        if not explicit.issubset(references):
            raise ValueError("Reselection must identify a chosen reference.")
        requested = tuple(reference for reference in references if reference not in previous or reference in explicit)
        expected = {} if expected_versions is None else dict(expected_versions)
        if any(reference not in requested or reference.line_range is None or not _valid_digest(digest)
               for reference, digest in expected.items()):
            raise ValueError("Invalid saved reference version check.")
        snapshots = self._snapshots(requested)
        selections = dict(previous)
        for reference in requested:
            snapshot = snapshots.get(reference.path)
            if snapshot is None:
                raise ValueError("The selected saved reference is unavailable.")
            source_sha256 = snapshot.source.source_sha256
            if reference in expected and expected[reference] != source_sha256:
                raise ValueError("저장된 참고 자료가 바뀌었습니다. 줄 범위를 다시 선택하세요.")
            try:
                selected, _ = select_reference_bytes(
                    snapshot.content, reference.line_range, max_selected_bytes=MAX_VIEWER_UTF8_BYTES,
                )
            except ReferenceAuthorizationError as error:
                raise ValueError("The saved reference line range is unavailable.") from error
            selections[reference] = ArtifactReferenceSelection(
                reference, source_sha256,
                None if reference.line_range is None else sha256(selected).hexdigest(),
            )
        return tuple(selections[reference] for reference in references)

    def capture(self, selections: tuple[ArtifactReferenceSelection, ...]) -> tuple[ArtifactSelectionCapture, ...]:
        """Resolve choices against current saved bytes, without moving a range."""
        snapshots = self._snapshots(tuple(selection.reference for selection in selections))
        return tuple(self._capture(selection, snapshots.get(selection.reference.path)) for selection in selections)

    @staticmethod
    def _capture(
        selection: ArtifactReferenceSelection, snapshot: ArtifactContentSnapshot | None,
    ) -> ArtifactSelectionCapture:
        if snapshot is None:
            return ArtifactSelectionCapture(ArtifactSelectionStatus(selection, "unavailable", None, None), None)
        source_sha256, count = ArtifactSelectionAccess._metadata(snapshot)
        lines = selection.reference.line_range
        if lines is not None:
            if lines.end > count or selection.range_sha256 is None:
                return ArtifactSelectionCapture(ArtifactSelectionStatus(selection, "reselect", source_sha256, count), None)
            selected, _ = select_reference_bytes(snapshot.content, lines, max_selected_bytes=MAX_VIEWER_UTF8_BYTES)
            if sha256(selected).hexdigest() != selection.range_sha256:
                return ArtifactSelectionCapture(ArtifactSelectionStatus(selection, "reselect", source_sha256, count), None)
        current = replace(selection, source_sha256=source_sha256)
        previous = selection.source_sha256 if current != selection else None
        return ArtifactSelectionCapture(ArtifactSelectionStatus(current, "ready", source_sha256, count, previous), snapshot)
