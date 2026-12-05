"""Capture only approved excerpts from the guarded saved-artifact repository."""

from __future__ import annotations

from dataclasses import dataclass

from ..writing_artifacts.authorization import (
    ReferenceAuthorizationError,
    ReferenceAuthorizationErrorCode,
    select_reference_bytes,
)
from ..writing_artifacts.references import (
    MAX_REFERENCE_COUNT,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactLineRange,
    ArtifactReference,
)
from ..writing_artifacts.repository import WritingArtifactRepository


@dataclass(frozen=True, slots=True)
class NativeReadSource:
    """Content-free source metadata for the initial invocation."""

    source_id: str
    reference: ArtifactReference

    def describe(self) -> dict[str, object]:
        line_range = self.reference.line_range
        return {
            "source_id": self.source_id,
            "path": self.reference.path,
            "range": (
                {"start": line_range.start, "end": line_range.end}
                if line_range is not None else "whole"
            ),
        }


@dataclass(frozen=True, slots=True, repr=False)
class CapturedNativeSource:
    source: NativeReadSource
    source_sha256: str
    line_range: ArtifactLineRange | None
    content: bytes

    def select(
        self, requested: ArtifactLineRange | None, *, max_bytes: int
    ) -> tuple[bytes, ArtifactLineRange | None, bool]:
        declared_range = self.source.reference.line_range
        if requested is None:
            if len(self.content) > max_bytes:
                raise ValueError("native read exceeds its output limit")
            return self.content, self.line_range, declared_range is None

        if (
            self.line_range is None
            or requested.start < self.line_range.start
            or requested.end > self.line_range.end
        ):
            raise ValueError("native read falls outside the approved source range")

        offset = self.line_range.start - 1
        relative_range = ArtifactLineRange(requested.start - offset, requested.end - offset)
        try:
            selected, _ = select_reference_bytes(
                self.content, relative_range, max_selected_bytes=max_bytes
            )
        except ReferenceAuthorizationError as exc:
            if exc.code is not ReferenceAuthorizationErrorCode.READ_LIMIT_EXCEEDED:
                raise
            raise ValueError("native read exceeds its output limit") from None
        return selected, requested, False


def capture_native_sources(
    repository: WritingArtifactRepository,
    approved: tuple[ArtifactReference, ...],
) -> tuple[CapturedNativeSource, ...]:
    if type(approved) is not tuple or len(approved) > MAX_REFERENCE_COUNT:
        raise ValueError("native read approval exceeds its source limit")
    if any(type(reference) is not ArtifactReference for reference in approved):
        raise TypeError("native read requires exact artifact references")

    paths = tuple(dict.fromkeys(reference.path for reference in approved))
    snapshots = dict(zip(paths, repository.read_current(paths), strict=True)) if paths else {}
    captured: list[CapturedNativeSource] = []
    for ordinal, reference in enumerate(approved, start=1):
        document = snapshots[reference.path]
        if document.path != reference.path:
            raise ValueError("saved source does not match its approved path")
        selected, line_count = select_reference_bytes(
            document.content, reference.line_range, max_selected_bytes=MAX_VIEWER_UTF8_BYTES
        )
        line_range = reference.line_range
        if line_range is None and line_count:
            line_range = ArtifactLineRange(1, line_count)
        captured.append(
            CapturedNativeSource(
                NativeReadSource(f"s{ordinal:02d}", reference),
                document.source.source_sha256,
                line_range,
                selected,
            )
        )
    return tuple(captured)
