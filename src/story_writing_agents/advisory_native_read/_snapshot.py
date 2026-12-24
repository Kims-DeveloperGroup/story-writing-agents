"""Capture approved saved excerpts or explicit immutable Plot snapshots."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol
from unicodedata import category

from ..writing_artifacts.authorization import (
    ReferenceAuthorizationError,
    ReferenceAuthorizationErrorCode,
    select_reference_bytes,
)
from ..writing_artifacts.references import (
    MAX_REFERENCE_COUNT,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactContentSnapshot,
    ArtifactLineRange,
    ArtifactReference,
)

MAX_VIRTUAL_SOURCE_COUNT = 32


class NativeReadSourceReader(Protocol):
    """Read saved source snapshots on the caller's owning thread."""

    def read_current(self, paths: tuple[str, ...]) -> tuple[ArtifactContentSnapshot, ...]:
        """Return stable snapshots through any authority acquired for this operation."""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class NativeVirtualSnapshot:
    """One host-supplied reference without any filesystem authority."""

    path: str
    content: bytes
    start_line: int = 1
    end_line: int | None = None
    description: str = ""
    index_path: str | None = None
    writer_selected: bool = False


@dataclass(frozen=True, slots=True)
class _VirtualReference:
    path: str
    line_range: ArtifactLineRange | None
    sha256: str
    line_count: int
    utf8_bytes: int
    description: str
    index_path: str | None
    writer_selected: bool


@dataclass(frozen=True, slots=True)
class NativeReadSource:
    """Content-free source metadata for the initial invocation."""

    source_id: str
    reference: ArtifactReference | _VirtualReference

    @property
    def is_virtual(self) -> bool:
        return isinstance(self.reference, _VirtualReference)

    def describe(self) -> dict[str, object]:
        line_range = self.reference.line_range
        result: dict[str, object] = {
            "source_id": self.source_id,
            "path": self.reference.path,
            "range": (
                {"start": line_range.start, "end": line_range.end}
                if line_range is not None else "whole"
            ),
        }
        if isinstance(self.reference, _VirtualReference):
            result.update(kind="virtual_outline", sha256=self.reference.sha256)
            if self.reference.description or self.reference.index_path or self.reference.writer_selected:
                result.update(
                    description=self.reference.description,
                    line_count=self.reference.line_count,
                    utf8_bytes=self.reference.utf8_bytes,
                    index_path=self.reference.index_path,
                    writer_selected=self.reference.writer_selected,
                )
        return result


class NativeReadRevisionMismatch(RuntimeError):
    """An approved source changed before its native read snapshot was captured."""


@dataclass(frozen=True, slots=True)
class NativeReadSourceProof:
    """Exact approved view and source revision, with no source content."""

    source: NativeReadSource
    source_sha256: str
    line_range: ArtifactLineRange | None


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
    repository: NativeReadSourceReader,
    approved: tuple[ArtifactReference, ...],
    *,
    expected_sha256: Mapping[str, str] | None = None,
) -> tuple[CapturedNativeSource, ...]:
    if type(approved) is not tuple or len(approved) > MAX_REFERENCE_COUNT:
        raise ValueError("native read approval exceeds its source limit")
    if any(type(reference) is not ArtifactReference for reference in approved):
        raise TypeError("native read requires exact artifact references")

    paths = tuple(dict.fromkeys(reference.path for reference in approved))
    expected = dict(expected_sha256) if expected_sha256 is not None else {}
    if not expected.keys() <= set(paths):
        raise ValueError("expected source revision is outside the approved scope")
    observed = repository.read_current(paths) if paths else ()
    snapshots = {item.path: item for item in observed}
    if any(
        path not in snapshots or snapshots[path].source.source_sha256 != digest
        for path, digest in expected.items()
    ):
        raise NativeReadRevisionMismatch("An approved source changed before the read.")
    if len(observed) != len(paths) or snapshots.keys() != set(paths):
        raise ValueError("an approved saved source is unavailable")
    captured: list[CapturedNativeSource] = []
    for ordinal, reference in enumerate(approved, start=1):
        document = snapshots[reference.path]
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


def capture_virtual_sources(
    snapshots: tuple[NativeVirtualSnapshot, ...],
) -> tuple[CapturedNativeSource, ...]:
    """Use only bytes and ranges supplied by the current Plot request."""
    if type(snapshots) is not tuple or len(snapshots) > MAX_VIRTUAL_SOURCE_COUNT:
        raise ValueError("native read approval exceeds its source limit")
    captured: list[CapturedNativeSource] = []
    identities: dict[str, str] = {}
    for ordinal, snapshot in enumerate(snapshots, start=1):
        if type(snapshot) is not NativeVirtualSnapshot:
            raise TypeError("Plot requires exact virtual snapshot references")
        path, content = snapshot.path, snapshot.content
        if (
            type(path) is not str or not path or len(path.encode("utf-8")) > 4096
            or path.startswith(("/", "\\")) or any(part in (".", "..") for part in path.split("/"))
            or any(category(character) in ("Cc", "Cf", "Cs") for character in path)
        ):
            raise ValueError("invalid Plot logical reference identity")
        if type(content) is not bytes or len(content) > MAX_VIEWER_UTF8_BYTES:
            raise ValueError("Plot snapshot exceeds its source limit")
        if (
            type(snapshot.description) is not str
            or (snapshot.index_path is not None and type(snapshot.index_path) is not str)
            or type(snapshot.writer_selected) is not bool
        ):
            raise ValueError("invalid virtual reference metadata")
        digest = sha256(content).hexdigest()
        if identities.setdefault(path, digest) != digest:
            raise ValueError("different revisions of one Plot source")
        if (
            type(snapshot.start_line) is not int or snapshot.start_line < 1
            or (snapshot.end_line is not None and type(snapshot.end_line) is not int)
        ):
            raise ValueError("invalid Plot reference range")
        _, count = select_reference_bytes(content, None, max_selected_bytes=MAX_VIEWER_UTF8_BYTES)
        declared = None
        if snapshot.start_line != 1 or snapshot.end_line is not None:
            end = count if snapshot.end_line is None else snapshot.end_line
            declared = ArtifactLineRange(snapshot.start_line, end)
        selected, _ = select_reference_bytes(content, declared, max_selected_bytes=MAX_VIEWER_UTF8_BYTES)
        actual = declared if declared is not None else ArtifactLineRange(1, count) if count else None
        captured.append(CapturedNativeSource(
            NativeReadSource(f"s{ordinal:02d}", _VirtualReference(
                path, declared, digest, actual.end - actual.start + 1 if actual else 0,
                len(selected), snapshot.description, snapshot.index_path, snapshot.writer_selected,
            )),
            digest, actual, selected,
        ))
    return tuple(captured)
