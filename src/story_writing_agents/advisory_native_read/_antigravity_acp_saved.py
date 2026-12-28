"""Stage approved saved excerpts for bounded, on-demand ACP reads."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..writing_artifacts.references import MAX_REFERENCE_TOTAL_BYTES, ArtifactLineRange, ArtifactReference
from ._antigravity_acp_witness import AcpReadCancellation, AntigravityAcpError
from ._invocation import _LINES, NativeReadInvocation, NativeReadRequest
from ._snapshot import CapturedNativeSource

_OUTPUT_LIMIT = 10 * 1024
_BODY_LIMIT = _OUTPUT_LIMIT - 256
_READ_KEYS = frozenset({"Path", "StartLine", "EndLine"})
_SEPARATORS = {"\u0085": r"\u0085", "\u2028": r"\u2028", "\u2029": r"\u2029"}


def _json(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for character, escaped in _SEPARATORS.items():
        text = text.replace(character, escaped)
    return text


@dataclass(frozen=True, slots=True)
class _Page:
    start: int | None
    end: int | None
    digest: bytes
    size: int
    readable: bool


@dataclass(frozen=True, slots=True)
class _SavedRead:
    request: NativeReadRequest
    path: str
    page: int
    page_count: int
    digest: bytes
    size: int
    frame: str = field(repr=False)

    @property
    def arguments(self) -> dict[str, object]:
        return {"Path": self.path, "StartLine": self.page, "EndLine": self.page}

    def verified_frame(self, output: object) -> str:
        prefix = f"Showing lines {self.page}-{self.page} of {self.page_count}\n{self.page}: "
        if type(output) is not str or not output.startswith(prefix):
            raise AntigravityAcpError("read_output", "AGY did not return the approved saved page")
        body = output[len(prefix):].removesuffix("\n").encode("utf-8")
        if len(body) != self.size or hashlib.sha256(body).digest() != self.digest:
            raise AntigravityAcpError("read_output", "AGY changed or truncated a saved page")
        return self.frame


def _contains(scope: ArtifactReference, required: ArtifactReference) -> bool:
    if scope.path != required.path:
        return False
    if scope.line_range is None:
        return True
    return (
        required.line_range is not None
        and scope.line_range.start <= required.line_range.start
        and required.line_range.end <= scope.line_range.end
    )


def _stage_source(capture: CapturedNativeSource, path: Path) -> tuple[_Page, ...]:
    pages: list[_Page] = []
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o400), "wb") as file:
        def write(first: int | None, last: int | None, text: str | None) -> None:
            data = (
                {"start_line": first, "end_line": last, "content": text}
                if text is not None else {"start_line": first, "end_line": last, "unavailable": True}
            )
            raw = _json(data).encode("utf-8")
            if len(raw) + 128 > _OUTPUT_LIMIT:
                data = {"start_line": first, "end_line": last, "unavailable": True}
                raw = _json(data).encode("utf-8")
                text = None
            file.write(raw + b"\n")
            pages.append(_Page(first, last, hashlib.sha256(raw).digest(), len(raw), text is not None))

        if not capture.content:
            write(None, None, "")
            return tuple(pages)
        assert capture.line_range is not None
        first = capture.line_range.start
        pieces: list[str] = []
        size = 0
        for index, match in enumerate(_LINES.finditer(capture.content), start=first):
            raw_line = match[0]
            if len(raw_line) > _BODY_LIMIT:
                if pieces:
                    write(first, index - 1, "".join(pieces))
                    pieces, size = [], 0
                write(index, index, None)
                first = index + 1
                continue
            line = raw_line.decode("utf-8")
            encoded_size = len(_json(line)[1:-1].encode("utf-8"))
            if size and size + encoded_size > _BODY_LIMIT:
                write(first, index - 1, "".join(pieces))
                first, pieces, size = index, [], 0
            if encoded_size > _BODY_LIMIT:
                write(index, index, None)
                first = index + 1
            else:
                pieces.append(line)
                size += encoded_size
        if pieces:
            write(first, capture.line_range.end, "".join(pieces))
    return tuple(pages)


class AcpSavedReads:
    """Own one ACP turn's immutable staged pages and on-demand read IDs."""

    def __init__(
        self, invocation: NativeReadInvocation, cwd: Path, required: tuple[ArtifactReference, ...],
    ) -> None:
        captures = invocation._approved_saved_captures()
        if not required or any(
            not any(_contains(capture.source.reference, reference) for capture in captures)
            for reference in required
        ):
            raise AntigravityAcpError("read_scope", "AGY has no approved frame for a required source")
        self._invocation = invocation
        self._pages: dict[str, tuple[_Page, ...]] = {}
        self._aliases: dict[str, tuple[str, str]] = {}
        self._mandatory: set[str] = set()
        self._requested: set[tuple[str, int]] = set()
        self._assigned: dict[str, tuple[str, int]] = {}
        self._native_output_bytes = 0
        self.manifest: list[dict[str, object]] = []
        for ordinal, capture in enumerate(captures, start=1):
            source = capture.source
            temporary = cwd / f"saved-source-{ordinal:02d}.tmp"
            pages = _stage_source(capture, temporary)
            source_id = source.source_id
            self._pages[source_id] = pages
            mandatory = any(_contains(source.reference, reference) for reference in required)
            if mandatory:
                self._mandatory.add(source_id)
            template = str(cwd / f"saved-source-{ordinal:02d}-{{read_id}}.txt")
            for read_id in invocation.read_ids:
                alias = str(cwd / f"saved-source-{ordinal:02d}-{read_id}.txt")
                os.link(temporary, alias, follow_symlinks=False)
                self._aliases[alias] = source_id, read_id
            temporary.unlink()
            self.manifest.append({
                **source.describe(), "read_path_template": template, "page_count": len(pages),
                "required": mandatory, "page_encoding": "json",
                "has_unreadable_pages": any(not page.readable for page in pages),
            })

    def resolve(self, arguments: object) -> _SavedRead | AcpReadCancellation:
        if type(arguments) is not dict or arguments.keys() != _READ_KEYS:
            raise AntigravityAcpError("read_denied", "AGY must request one approved saved page")
        path, first, last = arguments["Path"], arguments["StartLine"], arguments["EndLine"]
        if type(path) is not str or path not in self._aliases:
            raise AntigravityAcpError("read_denied", "AGY requested a file outside the approved sources")
        source_id, read_id = self._aliases[path]
        pages = self._pages[source_id]
        if type(first) is not int or type(last) is not int or first != last or not 1 <= first <= len(pages):
            raise AntigravityAcpError("read_denied", "AGY requested an unapproved saved page")
        page = pages[first - 1]
        key = source_id, first
        if key in self._requested or read_id in self._assigned:
            raise AntigravityAcpError("read_denied", "AGY repeated a saved page or read ID")
        if not page.readable:
            self._requested.add(key)
            self._assigned[read_id] = key
            return AcpReadCancellation(path, first, last)
        prefix = f"Showing lines {first}-{first} of {len(pages)}\n{first}: "
        output_size = len(prefix.encode("utf-8")) + page.size + 1
        if output_size > _OUTPUT_LIMIT or self._native_output_bytes + output_size > MAX_REFERENCE_TOTAL_BYTES:
            raise AntigravityAcpError("read_scope", "AGY saved reads exceed the current native output budget")
        span = ArtifactLineRange(page.start, page.end) if page.start is not None and page.end is not None else None
        request = NativeReadRequest(read_id, source_id, span)
        try:
            frame = self._invocation.serve(request)
        except ValueError:
            raise AntigravityAcpError("read_scope", "AGY saved reads exceed the current read budget") from None
        self._requested.add(key)
        self._assigned[read_id] = key
        self._native_output_bytes += output_size
        return _SavedRead(request, path, first, len(pages), page.digest, page.size, frame)

    def required_complete(self, completed: frozenset[str]) -> bool:
        actual = {self._assigned[read_id] for read_id in completed if read_id in self._assigned}
        return all(
            all((source_id, page) in actual for page in range(1, len(self._pages[source_id]) + 1))
            for source_id in self._mandatory
        )
