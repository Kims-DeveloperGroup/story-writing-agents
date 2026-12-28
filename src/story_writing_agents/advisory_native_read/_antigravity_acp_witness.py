"""Match AGY read-file approvals and exact snapshot returns on one ACP prompt."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..writing_artifacts.references import MAX_REFERENCE_TOTAL_BYTES, ArtifactLineRange, ArtifactReference
from ..writing_request_progress import mark_request_accepted
from ._invocation import _LINES, NativeReadInvocation, NativeReadReceipt, NativeReadRequest
from ._observation import ExchangeObserver, observe_exchange
from ._snapshot import CapturedNativeSource
from ._wire import unarmor_frame

_MAX_REPLY_BYTES = 32_768
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_ADVICE_ANSWER_PREFIX = re.compile(r'\{\s*"(?:response_text|cited_read_ids)"\s*:')
_READ_TOOL = "read_file"
_PAGE_BODY_BYTES = 7_680


class AntigravityAcpError(RuntimeError):
    """A bounded diagnostic for the ACP failure stage."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AcpRead(Protocol):
    """One exact native read whose return can authenticate a Story frame."""

    @property
    def request(self) -> NativeReadRequest: ...

    @property
    def arguments(self) -> dict[str, object]: ...

    def verified_frame(self, output: object) -> str: ...


@dataclass(frozen=True, slots=True)
class _ApprovedRead:
    path: Path
    request: NativeReadRequest
    required: bool
    armor: str = field(repr=False)

    @property
    def arguments(self) -> dict[str, object]:
        return {"Path": str(self.path)}

    def verified_frame(self, output: object) -> str:
        return _returned_frame(output, self.armor).decode("utf-8")


@dataclass(frozen=True, slots=True)
class AcpReadCancellation:
    """An approved argument shape that must be denied without running the tool."""

    path: str
    first: int
    last: int

    @property
    def arguments(self) -> dict[str, object]:
        return {"Path": self.path, "StartLine": self.first, "EndLine": self.last}


@dataclass(slots=True)
class _ToolExecution:
    read: AcpRead | AcpReadCancellation
    authorized: bool = False
    rejected: bool = False
    completed: bool = False


def _contains_source(scope: ArtifactReference, required: ArtifactReference) -> bool:
    if scope.path != required.path:
        return False
    if scope.line_range is None:
        return True
    wanted = required.line_range
    return (
        wanted is not None
        and scope.line_range.start <= wanted.start <= wanted.end <= scope.line_range.end
    )


def stage_approved_reads(
    invocation: NativeReadInvocation, cwd: Path, required_sources: tuple[ArtifactReference, ...],
    *, allow_empty: bool = False,
) -> tuple[_ApprovedRead, ...]:
    """Materialize only host-approved frames in the launcher's isolated directory."""
    approved = invocation.approved_sources
    if not required_sources and not (allow_empty and not approved):
        raise AntigravityAcpError("read_scope", "AGY has no approved frame for a required source")
    if any(
        not any(_contains_source(source.reference, required) for source in approved)
        for required in required_sources
    ):
        raise AntigravityAcpError("read_scope", "AGY has no approved frame for a required source")
    reads: list[_ApprovedRead] = []
    if invocation.is_virtual:
        raise AntigravityAcpError("read_scope", "AGY does not accept virtual advisory sources")
    pages: list[tuple[CapturedNativeSource, ArtifactLineRange | None]] = []
    for capture in invocation._approved_saved_captures():
        for span in _saved_pages(capture, len(invocation.read_ids) - len(pages)):
            pages.append((capture, span))
    for (capture, span), read_id in zip(pages, invocation.read_ids):
        source = capture.source
        request = NativeReadRequest(read_id, source.source_id, span)
        try:
            armor = invocation._serve(request, armored=True)
        except ValueError:
            raise AntigravityAcpError("read_scope", "AGY saved sources exceed the current read budget") from None
        target = cwd / f"{read_id}.txt"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(target, flags, 0o400), "wb") as file:
            file.write(armor.encode("utf-8"))
        reads.append(_ApprovedRead(
            target, request,
            any(_contains_source(source.reference, required) for required in required_sources),
            armor,
        ))
    return tuple(reads)


def requires_deferred_saved_reads(invocation: NativeReadInvocation) -> bool:
    """Keep large optional captures out of the actual native-read budget."""
    captures = invocation._approved_saved_captures()
    if any(
        marker in capture.content
        for capture in captures for marker in (b"\xc2\x85", b"\xe2\x80\xa8", b"\xe2\x80\xa9")
    ):
        return True
    page_count = 0
    try:
        for capture in captures:
            page_count += len(_saved_pages(capture, len(invocation.read_ids) - page_count))
    except AntigravityAcpError:
        return True
    # JSON may expand a single source byte into a six-byte escape. Include
    # per-frame metadata so the eager path cannot exhaust the real budget.
    upper_bound = 6 * sum(len(capture.content) for capture in captures) + 1024 * page_count
    return upper_bound > MAX_REFERENCE_TOTAL_BYTES


def _saved_pages(
    source: CapturedNativeSource, remaining: int,
) -> tuple[ArtifactLineRange | None, ...]:
    """Split only on original line boundaries, keeping each armored return bounded."""
    if remaining < 1:
        raise AntigravityAcpError("read_scope", "AGY saved sources exceed the current read count")
    if not source.content:
        return (source.source.reference.line_range,)
    assert source.line_range is not None
    result: list[ArtifactLineRange] = []
    first = source.line_range.start
    size = 0
    for index, match in enumerate(_LINES.finditer(source.content), start=source.line_range.start):
        line = match[0]
        if len(line) > _PAGE_BODY_BYTES:
            raise AntigravityAcpError("read_scope", "A saved source line exceeds the AGY read page limit")
        line_size = len(json.dumps(line.decode("utf-8"), ensure_ascii=False)[1:-1].encode("utf-8"))
        if line_size > _PAGE_BODY_BYTES:
            raise AntigravityAcpError("read_scope", "A saved source line exceeds the AGY read page limit")
        if size + line_size > _PAGE_BODY_BYTES:
            result.append(ArtifactLineRange(first, index - 1))
            if len(result) >= remaining:
                raise AntigravityAcpError("read_scope", "AGY saved sources exceed the current read count")
            first, size = index, 0
        size += line_size
    if not result:
        return (source.source.reference.line_range,)
    result.append(ArtifactLineRange(first, source.line_range.end))
    return tuple(result)


def _returned_frame(output: object, expected: str) -> bytes:
    if type(output) is not str:
        raise AntigravityAcpError("read_output", "AGY did not return a complete source frame")
    if output != "Showing lines 1-1 of 1\n1: " + expected.removesuffix("\n"):
        raise AntigravityAcpError("read_output", "AGY changed or truncated an approved source frame")
    return unarmor_frame(expected.encode("utf-8"))


def _matches_arguments(actual: object, expected: dict[str, object]) -> bool:
    return type(actual) is dict and actual.keys() == expected.keys() and all(
        type(actual[key]) is type(value) and actual[key] == value for key, value in expected.items()
    )


def _identifier(value: object) -> str:
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise AntigravityAcpError("protocol", "AGY sent an invalid ACP identifier")
    return value


def _starts_with_json_object(text: str) -> bool:
    candidate = text.lstrip()
    if not candidate.startswith("{"):
        return False
    try:
        json.JSONDecoder(parse_int=str, parse_float=str).raw_decode(candidate)
    except (ValueError, RecursionError):
        return False
    return True


class AntigravityAcpWitness:
    """Qualify only reads whose ACP tool lifecycle leads to this prompt's answer."""

    def __init__(
        self, invocation: NativeReadInvocation, session_id: str, prompt_id: int,
        reads: tuple[_ApprovedRead, ...], observer: ExchangeObserver | None,
        *, resolve_read: Callable[[object], AcpRead | AcpReadCancellation] | None = None,
        on_read_failure: Callable[[AcpRead], None] | None = None,
        advice_readiness: Callable[[frozenset[str]], bool] | None = None,
        max_reply_bytes: int = _MAX_REPLY_BYTES,
        max_reply_chunks: int = _MAX_REPLY_BYTES,
    ) -> None:
        self._invocation = invocation
        self._session_id = session_id
        self._prompt_id = prompt_id
        self._reads = {str(read.path): read for read in reads}
        self._required = {read.request.read_id for read in reads if read.required}
        self._observer = observer
        self._resolve_read = resolve_read
        self._on_read_failure = on_read_failure
        self._advice_readiness = advice_readiness
        self._max_reply_bytes = max_reply_bytes
        self._max_reply_chunks = max_reply_chunks
        self._tools: dict[str, _ToolExecution] = {}
        self._started_reads: set[str] = set()
        self._completed_reads: set[str] = set()
        self._failed_plot_reads: dict[str, frozenset[str]] = {}
        self._reply_read_ids: frozenset[str] = frozenset()
        self._reply_id: str | None = None
        self._earlier_messages: set[str] = set()
        self._early_advice: dict[str, list[str] | None] = {}
        self._early_advice_bytes = 0
        self._early_advice_chunks = 0
        self._reply: list[str] = []
        self._reply_bytes = 0
        self._accepted = False

    def _accept(self) -> None:
        if not self._accepted:
            self._accepted = True
            mark_request_accepted()
            observe_exchange(self._observer, "turn_started", {
                "session_id": self._session_id, "thread_id": self._session_id,
                "prompt_rpc_id": self._prompt_id, "turn_id": str(self._prompt_id),
                "call_id": self._invocation.call_id,
            })

    def consume_update(self, update: dict[str, object]) -> None:
        kind = update.get("sessionUpdate")
        if kind == "tool_call":
            self._accept()
            self._start_tool(update)
        elif kind == "tool_call_update":
            self._accept()
            self._update_tool(update)
        elif kind == "agent_message_chunk":
            self._accept()
            self._observe_message(update)
        elif kind not in ("agent_thought_chunk", "plan", "usage_update", "session_info_update",
                         "available_commands_update", "user_message_chunk"):
            raise AntigravityAcpError("protocol", "AGY sent an unsupported ACP update")

    def _read_for_call(self, call: dict[str, object]) -> AcpRead | AcpReadCancellation:
        if call.get("name") != _READ_TOOL:
            raise AntigravityAcpError("read_denied", "AGY requested a tool outside the approved read")
        args = call.get("rawInput")
        if self._resolve_read is not None:
            return self._resolve_read(args)
        if type(args) is not dict or args.keys() != {"Path"}:
            raise AntigravityAcpError("read_denied", "AGY requested a tool outside the approved read")
        path = args["Path"]
        if type(path) is not str or path not in self._reads:
            raise AntigravityAcpError("read_denied", "AGY requested a file outside the approved read")
        return self._reads[path]

    def _start_tool(self, update: dict[str, object]) -> None:
        tool_id = _identifier(update.get("toolCallId"))
        if (
            tool_id in self._tools or update.get("status") not in (None, "pending", "in_progress")
            or update.get("rawOutput") is not None
        ):
            raise AntigravityAcpError("read_denied", "AGY repeated or altered an approved read")
        self._reset_provisional_reply()
        read = self._read_for_call(update)
        fields: dict[str, object]
        if isinstance(read, AcpReadCancellation):
            fields = {"status": "denied", "reason": "read_page_too_large"}
        else:
            read_id = read.request.read_id
            if read_id in self._started_reads:
                raise AntigravityAcpError("read_denied", "AGY repeated an approved read")
            self._started_reads.add(read_id)
            fields = self._invocation._read_observation(read.request)
        self._tools[tool_id] = _ToolExecution(read)
        observe_exchange(self._observer, "tool_call", {
            **fields,
            "name": _READ_TOOL, "execution_id": tool_id, "session_id": self._session_id,
            "prompt_rpc_id": self._prompt_id,
        })

    def _reset_provisional_reply(self) -> None:
        if self._reply and _starts_with_json_object("".join(self._reply)):
            kind = "Plot" if self._resolve_read is not None else "advisory"
            raise AntigravityAcpError("response", f"AGY continued after a complete {kind} response")
        if self._reply_id is not None:
            self._earlier_messages.add(self._reply_id)
        self._reply_id = None
        self._reply.clear()
        self._reply_bytes = 0
        self._reply_read_ids = frozenset()

    def permission(self, params: dict[str, object]) -> dict[str, object]:
        call, options = params.get("toolCall"), params.get("options")
        if type(call) is not dict or type(options) is not list:
            raise AntigravityAcpError("read_denied", "AGY requested malformed read permission")
        tool_id = _identifier(call.get("toolCallId"))
        execution = self._tools.get(tool_id)
        if execution is None or execution.authorized or execution.rejected or execution.completed:
            raise AntigravityAcpError("read_denied", "AGY requested unbound or repeated read permission")
        if call.get("name") != _READ_TOOL or not _matches_arguments(call.get("rawInput"), execution.read.arguments):
            raise AntigravityAcpError("read_denied", "AGY changed an approved read permission")
        if any(type(option) is not dict for option in options):
            raise AntigravityAcpError("read_denied", "AGY sent malformed permission options")
        option_ids = [_identifier(option.get("optionId")) for option in options]
        rejected = isinstance(execution.read, AcpReadCancellation)
        decision = "reject_once" if rejected else "allow_once"
        offered = [
            option_id for option, option_id in zip(options, option_ids, strict=True)
            if option.get("kind") == decision
        ]
        if len(set(option_ids)) != len(option_ids) or len(offered) != 1:
            message = (
                "AGY did not offer a one-time read rejection." if rejected
                else "AGY did not offer one-time read permission"
            )
            raise AntigravityAcpError("read_denied", message)
        execution.rejected = rejected
        execution.authorized = not rejected
        return {"outcome": {"outcome": "selected", "optionId": offered[0]}}

    def _update_tool(self, update: dict[str, object]) -> None:
        tool_id = _identifier(update.get("toolCallId"))
        execution = self._tools.get(tool_id)
        if execution is None or execution.completed:
            raise AntigravityAcpError("read_denied", "AGY updated an unbound or completed read")
        arguments = update.get("rawInput")
        if (
            update.get("name") not in (None, _READ_TOOL)
            or (arguments is not None and not _matches_arguments(arguments, execution.read.arguments))
        ):
            raise AntigravityAcpError("read_denied", "AGY changed the approved read arguments")
        status = update.get("status")
        raw_output = update.get("rawOutput")
        if status in (None, "pending", "in_progress") and raw_output is None:
            return
        read = execution.read
        if isinstance(read, AcpReadCancellation):
            if not execution.rejected or status != "failed" or raw_output not in (None, ""):
                raise AntigravityAcpError("read_output", "AGY returned data or success for a rejected read")
            execution.completed = True
            return
        if (
            self._resolve_read is not None and self._advice_readiness is None
            and execution.authorized and status == "failed"
            and raw_output in (None, "") and read.request.line_range is not None
        ):
            execution.completed = True
            self._failed_plot_reads[read.request.read_id] = frozenset(self._completed_reads)
            if self._on_read_failure is not None:
                self._on_read_failure(read)
            observe_exchange(self._observer, "tool_result", {
                **self._invocation._read_observation(read.request),
                "status": "failed", "reason": "native_read_failed", "execution_id": tool_id,
                "session_id": self._session_id, "prompt_rpc_id": self._prompt_id,
            })
            return
        if status != "completed" or not execution.authorized:
            raise AntigravityAcpError("read_output", "AGY did not complete an authorized source read")
        frame = read.verified_frame(raw_output)
        self._invocation._observe_completion(read.request, tool_id, frame, success=True)
        execution.completed = True
        self._completed_reads.add(read.request.read_id)

    def _advice_reads_complete(self) -> bool:
        ready = (
            self._required <= self._completed_reads if self._advice_readiness is None
            else self._advice_readiness(frozenset(self._completed_reads))
        )
        return ready and all(execution.completed for execution in self._tools.values())

    def _observe_early_advice(self, message_id: str, content: object) -> None:
        self._earlier_messages.add(message_id)
        fragments = self._early_advice.setdefault(message_id, [])
        if fragments is None or type(content) is not dict or content.get("type") != "text":
            return
        text = content.get("text")
        if type(text) is not str or not text:
            return
        if not fragments:
            text = text.lstrip()
            if not text:
                return
            if not text.startswith("{"):
                self._early_advice[message_id] = None
                return
        self._early_advice_bytes += len(text.encode("utf-8"))
        self._early_advice_chunks += 1
        if self._early_advice_bytes > self._max_reply_bytes or self._early_advice_chunks > self._max_reply_chunks:
            raise AntigravityAcpError("response", "AGY early advisory response exceeded its limit")
        fragments.append(text)
        if ":" not in text and "}" not in text:
            return
        answer = "".join(fragments)
        if "}" in text and _starts_with_json_object(answer):
            raise AntigravityAcpError("read_output", "AGY sent a complete advisory response before finishing its reads")
        if _ADVICE_ANSWER_PREFIX.match(answer) is not None:
            raise AntigravityAcpError("read_output", "AGY began its advisory response before finishing its reads")

    def _observe_message(self, update: dict[str, object]) -> None:
        message_id = _identifier(update.get("messageId"))
        content = update.get("content")
        plot = self._resolve_read is not None and self._advice_readiness is None
        if not plot and (message_id in self._early_advice or not self._advice_reads_complete()):
            self._observe_early_advice(message_id, content)
            return
        if plot and self._reply_id not in (None, message_id):
            self._reset_provisional_reply()
        if (
            type(content) is not dict or content.get("type") != "text"
            or type(content.get("text")) is not str
            or self._reply_id not in (None, message_id)
            or message_id in self._earlier_messages
        ):
            raise AntigravityAcpError("response", "AGY did not send one final text message")
        text = content["text"]
        if plot and text and self._reply_bytes == 0:
            self._reply_read_ids = frozenset(self._completed_reads)
        self._reply_bytes += len(text.encode("utf-8"))
        if self._reply_bytes > self._max_reply_bytes or len(self._reply) >= self._max_reply_chunks:
            raise AntigravityAcpError("response", "AGY advisory response exceeded its limit")
        self._reply_id = message_id
        self._reply.append(text)

    def complete(self, result: dict[str, object]) -> str:
        if result.get("stopReason") != "end_turn":
            raise AntigravityAcpError("response", "AGY did not finish the ACP prompt normally")
        if (self._resolve_read is None or self._advice_readiness is not None) and not self._advice_reads_complete():
            raise AntigravityAcpError("read_output", "AGY did not finish the required source reads")
        if self._reply_id is None or not self._reply:
            raise AntigravityAcpError("response", "AGY did not answer after completing the source reads")
        return "".join(self._reply)

    def require_completed_plot_reads(self) -> None:
        if self._resolve_read is None or self._advice_readiness is not None:
            return
        if self._started_reads - self._reply_read_ids - self._failed_plot_reads.keys():
            raise AntigravityAcpError("read_output", "AGY answered before completing an approved Plot read")
        for execution in self._tools.values():
            read = execution.read
            if isinstance(read, AcpReadCancellation):
                continue
            before_failure = self._failed_plot_reads.get(read.request.read_id)
            if before_failure is not None and not self._recovered_plot_range(read.request, before_failure):
                raise AntigravityAcpError("read_output", "AGY answered before recovering a failed Plot range")

    def _recovered_plot_range(self, request: NativeReadRequest, before_failure: frozenset[str]) -> bool:
        failed_span = request.line_range
        if failed_span is None:
            return False
        recovery_ids = self._reply_read_ids - before_failure
        spans = sorted(
            (read.request.line_range for execution in self._tools.values()
             if not isinstance(read := execution.read, AcpReadCancellation)
             and read.request.source_id == request.source_id
             and read.request.read_id in recovery_ids and read.request.line_range is not None),
            key=lambda span: (span.start, span.end),
        )
        next_line = failed_span.start
        for span in spans:
            if span.start > next_line:
                break
            next_line = max(next_line, span.end + 1)
            if next_line > failed_span.end:
                return True
        return False

    def qualify_reads(self) -> tuple[NativeReadReceipt, ...]:
        qualified = []
        for tool_id, execution in self._tools.items():
            read = execution.read
            if isinstance(read, AcpReadCancellation):
                continue
            if (self._resolve_read is not None and self._advice_readiness is None
                    and read.request.read_id not in self._reply_read_ids):
                continue
            receipt = self._invocation._qualify_acp_same_turn(read.request, tool_id)
            if receipt is None:
                raise AntigravityAcpError("read_output", "AGY could not match the source evidence")
            qualified.append(receipt)
            observe_exchange(self._observer, "source_read", {
                **self._invocation._read_observation(read.request),
                "evidence": receipt.evidence, "execution_id": tool_id,
                "session_id": self._session_id, "prompt_rpc_id": self._prompt_id,
                "message_id": self._reply_id,
            })
        return tuple(qualified)
