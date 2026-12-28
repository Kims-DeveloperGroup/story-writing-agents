"""Host-only read authority and provisional delivery evidence for one advice call."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from threading import RLock
from types import TracebackType
from typing import Literal
from uuid import uuid4

from ..writing_artifacts.references import (
    MAX_REFERENCE_COUNT,
    MAX_REFERENCE_TOTAL_BYTES,
    MAX_REFERENCE_UTF8_BYTES,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactLineRange,
    ArtifactReference,
)
from ._observation import ExchangeObserver, observe_exchange
from ._snapshot import (
    CapturedNativeSource,
    NativeReadSource,
    NativeReadSourceProof,
    NativeReadSourceReader,
    NativeVirtualSnapshot,
    capture_native_sources,
    capture_virtual_sources,
)
from ._wire import armor_frame

READ_IDS = tuple(f"r{ordinal:02d}" for ordinal in range(1, MAX_REFERENCE_COUNT + 1))
MAX_VIRTUAL_READ_COUNT = 64
_VIRTUAL_READ_IDS = tuple(f"r{ordinal:02d}" for ordinal in range(1, MAX_VIRTUAL_READ_COUNT + 1))
_ORDINAL = r"(?:0[1-9]|1[0-6])"
_VIRTUAL_ORDINAL = r"(?:0[1-9]|[1-5][0-9]|6[0-4])"
_SCOPE = r"_[a-f0-9]{32}"
_READ_ID = re.compile(rf"r(?:{_ORDINAL}(?:{_SCOPE})?|{_VIRTUAL_ORDINAL}{_SCOPE})")
_SOURCE_ID = re.compile(rf"s(?:{_ORDINAL}(?:{_SCOPE})?|{_VIRTUAL_ORDINAL}{_SCOPE})")
_LINES = re.compile(rb"[^\r\n]*(?:\r\n?|\n)|[^\r\n]+\Z")
_READ_COMMAND = re.compile(
    rf"\./story-read ({_READ_ID.pattern}) ({_SOURCE_ID.pattern})(?: ([1-9][0-9]{{0,7}}) ([1-9][0-9]{{0,7}}))?"
)


@dataclass(frozen=True, slots=True)
class NativeReadRequest:
    """One command over an approved source and optional original line numbers."""

    read_id: str
    source_id: str
    line_range: ArtifactLineRange | None = None

    def __post_init__(self) -> None:
        if type(self.read_id) is not str or _READ_ID.fullmatch(self.read_id) is None:
            raise ValueError("unknown native read ID")
        if type(self.source_id) is not str or _SOURCE_ID.fullmatch(self.source_id) is None:
            raise ValueError("unknown native source ID")
        if self.line_range is not None and type(self.line_range) is not ArtifactLineRange:
            raise TypeError("native read range must use exact artifact lines")

    @property
    def command(self) -> str:
        prefix = f"./story-read {self.read_id} {self.source_id}"
        if self.line_range is None:
            return prefix
        return f"{prefix} {self.line_range.start} {self.line_range.end}"

    @classmethod
    def from_command(cls, command: str) -> NativeReadRequest | None:
        match = _READ_COMMAND.fullmatch(command)
        if match is None:
            return None
        read_id, source_id, start, end = match.groups()
        try:
            line_range = ArtifactLineRange(int(start), int(end)) if start is not None else None
            return cls(read_id, source_id, line_range)
        except ValueError:
            return None


@dataclass(frozen=True, slots=True)
class NativeReadReceipt:
    """Content-free evidence from a successful, fully observed current call."""

    call_id: str
    read_id: str
    path: str
    line_range: ArtifactLineRange | None
    whole: bool
    source_sha256: str
    selected_sha256: str
    selected_utf8_bytes: int
    execution_id: str
    requested_range: ArtifactLineRange | None = None
    next_line: int | None = None
    limit_reason: str | None = None
    evidence: Literal["model_delivery", "acp_same_turn"] = "model_delivery"


@dataclass(frozen=True, slots=True)
class _ServedRead:
    request: NativeReadRequest
    digest: bytes
    selected_sha256: str
    selected_utf8_bytes: int
    line_range: ArtifactLineRange | None
    whole: bool
    requested_range: ArtifactLineRange | None = None
    next_line: int | None = None
    limit_reason: str | None = None


class _NativeReadRejected(ValueError):
    """Content-free reason for a recoverable native read denial."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True, repr=False)
class _FramedRead:
    selected: bytes
    line_range: ArtifactLineRange | None
    whole: bool
    frame: bytes
    output: bytes
    requested_range: ArtifactLineRange | None = None
    next_line: int | None = None
    limit_reason: str | None = None


class NativeReadInvocation:
    """Single owner of immutable excerpts and pending receipts. No process launch authority."""

    @classmethod
    def capture(
        cls,
        repository: NativeReadSourceReader,
        approved: tuple[ArtifactReference, ...],
        *,
        max_output_utf8_bytes: int,
        expected_sha256: Mapping[str, str] | None = None,
        unique_ids: bool = False,
        paged_reads: bool = False,
        observer: ExchangeObserver | None = None,
    ) -> NativeReadInvocation:
        """Use a trusted provider output limit, including the receipt header."""
        if type(max_output_utf8_bytes) is not int or not 1 <= max_output_utf8_bytes <= (
            MAX_REFERENCE_UTF8_BYTES
        ):
            raise ValueError("invalid native read output limit")
        captured = capture_native_sources(repository, approved, expected_sha256=expected_sha256)
        invocation = cls(captured, max_output_utf8_bytes, unique_ids=unique_ids, paged_reads=paged_reads)
        invocation._observe_capture(observer)
        return invocation

    @classmethod
    def capture_virtual(
        cls,
        snapshots: tuple[NativeVirtualSnapshot, ...],
        *,
        max_output_utf8_bytes: int,
        observer: ExchangeObserver | None = None,
    ) -> NativeReadInvocation:
        """Create a turn-scoped Plot manifest from host-supplied bytes only."""
        if type(max_output_utf8_bytes) is not int or not 1 <= max_output_utf8_bytes <= MAX_REFERENCE_UTF8_BYTES:
            raise ValueError("invalid native read output limit")
        invocation = cls(
            capture_virtual_sources(snapshots), max_output_utf8_bytes, unique_ids=True, virtual_only=True,
        )
        invocation._observe_capture(observer)
        return invocation

    def _observe_capture(self, observer: ExchangeObserver | None) -> None:
        if observer is not None:
            for proof in self.source_proofs:
                span = proof.line_range
                observe_exchange(observer, "host_snapshot", {
                    "call_id": self.call_id,
                    **proof.source.describe(),
                    "sha256": proof.source_sha256,
                    "line_range": [span.start, span.end] if span is not None else None,
                })

    def __init__(
        self, captured: tuple[CapturedNativeSource, ...], max_output_utf8_bytes: int,
        *, unique_ids: bool = False, virtual_only: bool = False, paged_reads: bool = False,
    ) -> None:
        if type(unique_ids) is not bool:
            raise TypeError("native read ID scope must be Boolean")
        if type(virtual_only) is not bool or (virtual_only and not unique_ids):
            raise ValueError("virtual read scope must have turn-specific IDs")
        if type(paged_reads) is not bool:
            raise TypeError("native paged-read policy must be Boolean")
        if any(item.source.is_virtual != virtual_only for item in captured):
            raise ValueError("native read source policy does not match its captured sources")
        self._call_id = uuid4().hex
        self._virtual = virtual_only
        self._read_ids = _VIRTUAL_READ_IDS if virtual_only or paged_reads else READ_IDS
        if unique_ids:
            suffix = f"_{self._call_id}"
            self._read_ids = tuple(f"{read_id}{suffix}" for read_id in self._read_ids)
            captured = tuple(
                replace(item, source=replace(item.source, source_id=f"{item.source.source_id}{suffix}"))
                for item in captured
            )
        elif paged_reads:
            self._read_ids = READ_IDS + tuple(
                f"{read_id}_{self._call_id}" for read_id in _VIRTUAL_READ_IDS[len(READ_IDS):]
            )
        self._sources = {item.source.source_id: item for item in captured}
        self._source_proofs = tuple(
            NativeReadSourceProof(item.source, item.source_sha256, item.line_range)
            for item in captured
        )
        self._max_output_utf8_bytes = max_output_utf8_bytes
        self._total_output_utf8_bytes = 0
        self._lock = RLock()
        self._used_ids: set[str] = set()
        self._served: dict[str, _ServedRead] = {}
        self._completed_reads: dict[str, NativeReadReceipt] = {}
        self._delivered: dict[str, NativeReadReceipt] = {}
        self._same_turn_reads: dict[str, NativeReadReceipt] = {}
        self._rejected: set[str] = set()
        self._receipts: tuple[NativeReadReceipt, ...] = ()
        self._active = False
        self._closed = False
        self._stream_bound = False
        self._native_finished = False
        self._native_success = False

    def __enter__(self) -> NativeReadInvocation:
        with self._lock:
            if self._active or self._closed:
                raise RuntimeError("native read invocation cannot be reopened")
            self._active = True
            return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        with self._lock:
            if exc_type is None and self._native_success:
                qualified = self._delivered | self._same_turn_reads
                self._receipts = tuple(
                    qualified[read_id] for read_id in self._served if read_id in qualified
                )
            self._closed = True
            self._active = False
            self._sources.clear()
            self._served.clear()
            self._completed_reads.clear()
            self._delivered.clear()
            self._same_turn_reads.clear()

    @property
    def call_id(self) -> str:
        return self._call_id

    @property
    def is_virtual(self) -> bool:
        """Identify the narrowly authorized, non-filesystem Plot invocation."""
        return self._virtual

    @property
    def approved_sources(self) -> tuple[NativeReadSource, ...]:
        """Exact ordered approved manifest, with no document characters."""
        with self._lock:
            self._require_active()
            return tuple(item.source for item in self._sources.values())

    @property
    def source_proofs(self) -> tuple[NativeReadSourceProof, ...]:
        """Immutable saved revisions and covered intervals from this exact capture."""
        return self._source_proofs

    @property
    def read_ids(self) -> tuple[str, ...]:
        return self._read_ids

    @property
    def receipts(self) -> tuple[NativeReadReceipt, ...]:
        """Publish results only after successful process completion and scope exit."""
        with self._lock:
            if not self._closed:
                raise RuntimeError("native read evidence is still provisional")
            return self._receipts

    def _approved_virtual_captures(self) -> tuple[CapturedNativeSource, ...]:
        """Give the local ACP adapter only the frozen, admitted Plot bytes."""
        with self._lock:
            self._require_active()
            if not self._virtual:
                raise ValueError("only a Plot invocation has virtual captures")
            return tuple(self._sources.values())

    def _approved_saved_captures(self) -> tuple[CapturedNativeSource, ...]:
        """Give the local ACP adapter this call's already admitted saved excerpts."""
        with self._lock:
            self._require_active()
            if self._virtual:
                raise ValueError("saved advice cannot use virtual captures")
            return tuple(self._sources.values())

    def serve(self, request: NativeReadRequest) -> str:
        """Return snapshotted bytes to the trusted helper, with a call-bound frame."""
        return self._serve(request, armored=False)

    def _serve(self, request: NativeReadRequest, *, armored: bool) -> str:
        if type(request) is not NativeReadRequest:
            raise TypeError("native read requires a validated request")
        with self._lock:
            self._require_active()
            if request.read_id not in self._read_ids:
                raise _NativeReadRejected("read_id_outside_invocation", "native read is outside the current invocation")
            if self._native_finished or request.read_id in self._used_ids:
                raise _NativeReadRejected("read_id_consumed", "native read already consumed")
            self._used_ids.add(request.read_id)
            source = self._sources.get(request.source_id)
            if source is None:
                raise _NativeReadRejected("source_not_approved", "native source was not approved")
            aggregate_remaining = MAX_REFERENCE_TOTAL_BYTES - self._total_output_utf8_bytes
            limit = min(self._max_output_utf8_bytes, aggregate_remaining)
            if self._virtual:
                result = self._virtual_page(
                    request, source, limit=limit, aggregate_remaining=aggregate_remaining, armored=armored,
                )
            else:
                selected, line_range, whole = source.select(request.line_range, max_bytes=limit)
                result = self._frame_read(request, source, selected, line_range, whole, armored=armored)
                if len(result.output) > limit:
                    raise ValueError("native read exceeds its output limit")
            self._total_output_utf8_bytes += len(result.output)
            self._served[request.read_id] = _ServedRead(
                request,
                hashlib.sha256(result.frame).digest(),
                hashlib.sha256(result.selected).hexdigest(),
                len(result.selected),
                result.line_range,
                result.whole,
                result.requested_range,
                result.next_line,
                result.limit_reason,
            )
            return result.output.decode("utf-8", errors="strict")

    def _frame_read(
        self, request: NativeReadRequest, source: CapturedNativeSource, selected: bytes,
        line_range: ArtifactLineRange | None, whole: bool, *, armored: bool,
        requested_range: ArtifactLineRange | None = None, next_line: int | None = None,
        limit_reason: str | None = None,
    ) -> _FramedRead:
        fields: dict[str, object] = {
            "call_id": self.call_id,
            "read_id": request.read_id,
            "source_id": request.source_id,
            "start": line_range.start if line_range is not None else None,
            "end": line_range.end if line_range is not None else None,
            "whole": whole,
        }
        if self._virtual:
            fields.update(
                sha256=source.source_sha256,
                requested_start=requested_range.start if requested_range is not None else None,
                requested_end=requested_range.end if requested_range is not None else None,
                status="partial" if next_line is not None else "complete",
                next_line=next_line,
                limit_reason=limit_reason,
            )
        header = json.dumps(fields, separators=(",", ":")).encode("ascii")
        body = selected
        if not selected and not armored and not self._virtual:
            body = b"NO CONTENT\n"
        framed = header + b"\n" + body
        output = armor_frame(framed) if armored else framed
        return _FramedRead(
            selected, line_range, whole, framed, output, requested_range, next_line, limit_reason,
        )

    def _virtual_page(
        self, request: NativeReadRequest, source: CapturedNativeSource, *, limit: int,
        aggregate_remaining: int, armored: bool,
    ) -> _FramedRead:
        try:
            selected, span, whole = source.select(request.line_range, max_bytes=MAX_VIEWER_UTF8_BYTES)
        except ValueError as error:
            raise _NativeReadRejected("range_not_approved", "native read falls outside the approved source range") from error
        if len(selected) <= limit:
            complete = self._frame_read(
                request, source, selected, span, whole, armored=armored, requested_range=span,
            )
            if len(complete.output) <= limit:
                return complete

        # The size bound includes the actual return header and transport encoding.
        # Find the greatest prefix of complete original lines that still fits.
        reason = (
            "aggregate_byte_limit" if aggregate_remaining < self._max_output_utf8_bytes else "return_byte_limit"
        )
        if span is not None:
            page = self._partial_virtual_page(
                request, source, selected, span, limit=limit, reason=reason, armored=armored,
            )
            if page is not None:
                return page
        if reason == "aggregate_byte_limit":
            raise _NativeReadRejected(reason, "native read aggregate output limit cannot fit the requested frame")
        if span is None:
            raise _NativeReadRejected(reason, "native read output limit cannot fit the empty source frame")
        raise _NativeReadRejected(
            "line_exceeds_return_limit", "native read output limit cannot fit a complete original line",
        )

    def _partial_virtual_page(
        self, request: NativeReadRequest, source: CapturedNativeSource, selected: bytes,
        span: ArtifactLineRange, *, limit: int, reason: str, armored: bool,
    ) -> _FramedRead | None:
        ends: list[int] = []
        for match in _LINES.finditer(selected):
            # A partial return must omit at least one requested line.
            if match.end() > limit or match.end() == len(selected):
                break
            ends.append(match.end())
        lower, upper = 0, len(ends)
        best: _FramedRead | None = None
        while lower < upper:
            count = (lower + upper + 1) // 2
            page_span = ArtifactLineRange(span.start, span.start + count - 1)
            candidate = self._frame_read(
                request, source, selected[:ends[count - 1]], page_span, False,
                armored=armored, requested_range=span, next_line=page_span.end + 1,
                limit_reason=reason,
            )
            if len(candidate.output) <= limit:
                best = candidate
                lower = count
            else:
                upper = count - 1
        return best

    def _observe_completion(
        self,
        request: NativeReadRequest,
        execution_id: str,
        output: str,
        *,
        success: bool,
    ) -> None:
        with self._lock:
            self._require_active()
            read_id = request.read_id
            served = self._served.get(read_id)
            if read_id in self._rejected:
                return
            if (
                not success
                or read_id in self._completed_reads
                or served is None
                or served.request != request
                or hashlib.sha256(output.encode("utf-8", errors="strict")).digest() != served.digest
            ):
                self._reject_read(read_id)
                return

            source = self._sources[request.source_id]
            self._completed_reads[read_id] = NativeReadReceipt(
                call_id=self.call_id,
                read_id=read_id,
                path=source.source.reference.path,
                line_range=served.line_range,
                whole=served.whole,
                source_sha256=source.source_sha256,
                selected_sha256=served.selected_sha256,
                selected_utf8_bytes=served.selected_utf8_bytes,
                execution_id=execution_id,
                requested_range=served.requested_range,
                next_line=served.next_line,
                limit_reason=served.limit_reason,
            )

    def _read_observation(self, request: NativeReadRequest) -> dict[str, object]:
        """Describe an actual served read without disclosing unselected content."""
        with self._lock:
            served = self._served.get(request.read_id)
            source = self._sources.get(request.source_id)
            if served is None or source is None or served.request != request:
                return {}
            span = served.line_range
            content: dict[str, object] = {
                "call_id": self.call_id, "read_id": request.read_id, "source_id": request.source_id,
                "path": source.source.reference.path, "sha256": source.source_sha256,
                "line_range": [span.start, span.end] if span is not None else None,
                "whole": served.whole, "selected_sha256": served.selected_sha256,
                "selected_utf8_bytes": served.selected_utf8_bytes,
            }
            if self._virtual:
                content["kind"] = "virtual_outline"
                requested = served.requested_range
                content["requested_range"] = [requested.start, requested.end] if requested is not None else None
                content["partial"] = served.next_line is not None
                content["next_line"] = served.next_line
                content["limit_reason"] = served.limit_reason
            return content

    def _denied_virtual_read(self, request: NativeReadRequest) -> dict[str, object]:
        """Identify a denied Plot request without granting or disclosing any other source."""
        with self._lock:
            if not self._virtual:
                return {}
            requested = request.line_range
            content: dict[str, object] = {
                "kind": "virtual_outline", "call_id": self.call_id, "read_id": request.read_id,
                "source_id": request.source_id,
                "requested_range": [requested.start, requested.end] if requested is not None else None,
            }
            source = self._sources.get(request.source_id)
            if source is not None:
                content.update(path=source.source.reference.path, sha256=source.source_sha256)
            return content

    def _virtual_error_frame(self, request: NativeReadRequest, error: _NativeReadRejected) -> str:
        """Return only metadata for an application-level rejection, never a source receipt."""
        description = self._denied_virtual_read(request)
        description.pop("path", None)
        description.update(status="error", error_code=error.code, message=str(error))
        return json.dumps(description, separators=(",", ":")) + "\n"

    def _observe_model_delivery(
        self, call_id: str, execution_id: str, output: bytes,
    ) -> NativeReadReceipt | None:
        with self._lock:
            self._require_active()
            if call_id != self.call_id or self._native_finished:
                return None
            completed = next(
                (read for read in self._completed_reads.values() if read.execution_id == execution_id),
                None,
            )
            if completed is None:
                return None
            read_id = completed.read_id
            if (
                read_id in self._delivered
                or type(output) is not bytes
                or len(output) > self._max_output_utf8_bytes
                or hashlib.sha256(output).digest() != self._served[read_id].digest
            ):
                self._reject_read(read_id)
                return None
            self._delivered[read_id] = completed
            return completed

    def _qualify_acp_same_turn(
        self, request: NativeReadRequest, execution_id: str,
    ) -> NativeReadReceipt | None:
        """Qualify an exact completion after its ACP prompt and response both finish."""
        with self._lock:
            self._require_active()
            read_id = request.read_id
            receipt = self._completed_reads.get(read_id)
            if (
                self._native_finished
                or receipt is None
                or self._served[read_id].request != request
                or receipt.execution_id != execution_id
                or read_id in self._delivered
                or read_id in self._same_turn_reads
            ):
                return None
            qualified = replace(receipt, evidence="acp_same_turn")
            self._same_turn_reads[read_id] = qualified
            return qualified

    def _has_provisional_delivery(self, receipt: NativeReadReceipt) -> bool:
        with self._lock:
            return self._delivered.get(receipt.read_id) == receipt

    def _reject_read(self, read_id: str) -> None:
        self._rejected.add(read_id)
        self._completed_reads.pop(read_id, None)
        self._delivered.pop(read_id, None)
        self._same_turn_reads.pop(read_id, None)

    def _bind_stream(self) -> None:
        with self._lock:
            self._require_active()
            if self._stream_bound:
                raise RuntimeError("a native read invocation owns exactly one provider stream")
            self._stream_bound = True

    def _record_native_outcome(self, *, success: bool) -> None:
        with self._lock:
            self._require_active()
            if self._native_finished:
                raise RuntimeError("native read invocation already terminated")
            self._native_finished = True
            self._native_success = success

    def _require_active(self) -> None:
        if not self._active or self._closed:
            raise RuntimeError("native read invocation is not active")
