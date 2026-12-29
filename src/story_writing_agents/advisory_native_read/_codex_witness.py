"""Correlate a Codex turn's native command and model-visible tool outputs."""

from __future__ import annotations

import json
import math
import re

from ..writing_request_progress import request_progress_observer
from ._codex_executor import CodexReadExecutor, CodexVirtualRead
from ._invocation import MAX_VIRTUAL_READ_COUNT, NativeReadInvocation, NativeReadReceipt
from ._observation import ExchangeObserver, observe_exchange
from ._wire import decode_evidence_line

_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_CHUNK_ID = re.compile(r"[0-9a-f]{6}")
_EXEC_OUTPUT_KEYS = {"chunk_id", "wall_time_seconds", "exit_code", "original_token_count", "output"}
_MAX_EXEC_ENVELOPE_BYTES = 1024 * 1024
_MAX_OFFERS = 64
_MAX_NATIVE_TOKEN_COUNT = (1 << 63) - 1


def _usage_counter(usage: object, key: str) -> int | None:
    value = usage.get(key) if type(usage) is dict else None
    return value if type(value) is int and 0 <= value <= _MAX_NATIVE_TOKEN_COUNT else None


class _CodexResponseUsage:
    """Reduce the upstream responses that contributed to an admitted turn."""

    def __init__(self) -> None:
        self._input: int | None = 0
        self._output: int | None = 0
        self._accepted = True
        self._tool = False
        self._answer = False
        self._final = False

    def tool(self) -> None:
        if self._tool:
            self.invalidate()
        self._tool = True

    def answer(self) -> None:
        if self._answer:
            self.invalidate()
        self._answer = True

    def invalidate(self) -> None:
        self._accepted = False

    def complete(self, raw: object) -> None:
        # rust-v0.179.0's experimental event reports upstream completion,
        # including resampling. Pair it with accepted turn activity instead
        # of treating every same-turn completion as a contribution.
        if self._final or self._tool == self._answer:
            self.invalidate()
        self._final = self._answer
        self._tool = self._answer = False
        self._input = self._add(self._input, _usage_counter(raw, "inputTokens"))
        self._output = self._add(self._output, _usage_counter(raw, "outputTokens"))

    @staticmethod
    def _add(total: int | None, value: int | None) -> int | None:
        if total is None or value is None:
            return None
        combined = total + value
        return combined if combined <= _MAX_NATIVE_TOKEN_COUNT else None

    def counters(self) -> tuple[int | None, int | None]:
        if not self._accepted or not self._final or self._tool or self._answer:
            return None, None
        return self._input, self._output


class CodexTurnWitness:
    """Correlate exact virtual stdout with command and model-visible tool output."""

    def __init__(
        self, thread_id: str, turn_id: str, invocation: NativeReadInvocation,
        executor: CodexReadExecutor, *, observer: ExchangeObserver | None = None,
    ) -> None:
        self._observer = observer
        self._progress = request_progress_observer()
        self._reasoning_item: str | None = None
        self._reasoning_index = -1
        self._reasoning_section = False
        self._reasoning_items: set[str] = set()
        self._thread_id = thread_id
        self._turn_id = turn_id
        self._invocation = invocation
        self._max_offers = 2 * MAX_VIRTUAL_READ_COUNT if invocation.is_virtual else _MAX_OFFERS
        self._executor = executor
        self._calls: set[str] = set()
        self._active_call: str | None = None
        self._call_reads: dict[str, CodexVirtualRead] = {}
        self._observed_executions: set[str] = set()
        self._awaiting_followup = False
        self._pending_deliveries: list[NativeReadReceipt] = []
        self._response_ids: set[str] = set()
        self._usage = _CodexResponseUsage()
        self.answer: str | None = None
        self.done = False

    @property
    def usage_counters(self) -> tuple[int | None, int | None]:
        return self._usage.counters() if self.done and self.answer is not None else (None, None)

    def observe_before_acknowledgement(self, event: dict[str, object]) -> None:
        """Retain the existing pre-admission progress boundary and reject incomplete usage."""
        self.observe_reasoning(event)
        params = event.get("params")
        if (type(params) is not dict or params.get("threadId") != self._thread_id
                or params.get("turnId") != self._turn_id):
            return
        method, item = event.get("method"), params.get("item")
        if method in ("rawResponse/completed", "rawResponseItem/completed") or (
            method == "item/completed" and type(item) is dict and item.get("type") == "agentMessage"
        ):
            self._usage.invalidate()

    def consume(self, event: dict[str, object]) -> None:
        if "id" in event:
            raise RuntimeError("Codex advisory attempted an unapproved callback")
        method = event.get("method")
        if method in ("thread/compacted", "thread/compaction/started"):
            raise RuntimeError("Codex advisory context was compacted")
        if self.observe_reasoning(event):
            return
        if method == "item/agentMessage/delta":
            self._observe_agent_message_delta(event.get("params"))
            return
        if method not in ("item/completed", "rawResponseItem/completed", "rawResponse/completed", "turn/completed"):
            return
        params = event.get("params")
        if type(params) is not dict or params.get("threadId") != self._thread_id:
            raise RuntimeError("Codex advisory event has invalid thread binding")
        if method == "turn/completed":
            turn = params.get("turn")
            if type(turn) is dict and turn.get("id") == self._turn_id:
                status = turn.get("status")
                if status in ("completed", "failed", "interrupted"):
                    observe_exchange(self._observer, "outcome", {
                        "stage": "provider_turn", "status": status, "turn_id": self._turn_id,
                    })
            if (
                type(turn) is not dict
                or object_id(turn) != self._turn_id
                or turn.get("status") != "completed"
                or self._active_call is not None
                or self._awaiting_followup
            ):
                raise RuntimeError("Codex native advisory turn did not finish")
            self.done = True
            return
        if params.get("turnId") != self._turn_id:
            raise RuntimeError("Codex advisory event has invalid turn binding")
        if method == "rawResponse/completed":
            response_id = params.get("responseId")
            if type(response_id) is not str or _ID.fullmatch(response_id) is None or response_id in self._response_ids:
                raise RuntimeError("Codex advisory response identity is invalid")
            self._response_ids.add(response_id)
            self._usage.complete(params.get("usage"))
            self._observe_confirmed_deliveries(response_id)
            self._awaiting_followup = False
            return
        item = params.get("item")
        if type(item) is not dict:
            raise RuntimeError("Codex advisory event has no typed item")
        if item.get("type") in ("contextCompaction", "compaction"):
            raise RuntimeError("Codex advisory context was compacted")
        if method == "item/completed":
            self._observe_native_item(item)
        else:
            self._observe_model_item(item)

    def observe_reasoning(self, event: dict[str, object]) -> bool:
        """Observe public summary only; tolerate malformed presentation events."""
        method = event.get("method")
        params = event.get("params")
        if method in ("item/started", "item/completed"):
            item = params.get("item") if type(params) is dict else None
            if type(item) is not dict or item.get("type") != "reasoning":
                return method == "item/started"
        elif method not in ("item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded"):
            return False
        if (self.done or self._progress is None or type(params) is not dict
                or params.get("threadId") != self._thread_id or params.get("turnId") != self._turn_id):
            return True
        if method in ("item/started", "item/completed"):
            identifier = item.get("id")
            if type(identifier) is not str or _ID.fullmatch(identifier) is None:
                return True
            if method == "item/started":
                if identifier not in self._reasoning_items:
                    self._reasoning_items.add(identifier)
                    self._reasoning_item = identifier
                    self._reasoning_index = -1
                    self._reasoning_section = True
                    self._progress.begin_reasoning_summary()
            else:
                summary = item.get("summary")
                # A completion can be observed without deltas; its typed item
                # identifies exactly the public summary from that turn.
                if self._reasoning_item is None and identifier not in self._reasoning_items:
                    self._reasoning_items.add(identifier)
                    self._reasoning_item = identifier
                    self._progress.begin_reasoning_summary()
                if identifier == self._reasoning_item:
                    if type(summary) is list and all(type(part) is str for part in summary):
                        self._progress.complete_reasoning_summary(summary)
                    self._reasoning_item = None
            return True
        if self._reasoning_item is None or params.get("itemId") != self._reasoning_item:
            return True
        index = params.get("summaryIndex")
        if (type(index) is not int or index < 0
                or index not in (self._reasoning_index, self._reasoning_index + 1)):
            return True
        new_section = self._reasoning_section or index != self._reasoning_index
        if method == "item/reasoning/summaryPartAdded":
            self._reasoning_index = index
            self._reasoning_section = new_section
        else:
            delta = params.get("delta")
            if type(delta) is str and self._progress.append_reasoning_summary(delta, new_section=new_section):
                self._reasoning_index = index
                self._reasoning_section = False
        return True

    def _mark_activity(self, activity: str) -> None:
        if self._progress is not None and not self.done:
            self._progress.mark_activity(activity)

    def _observe_agent_message_delta(self, params: object) -> None:
        if (type(params) is not dict or params.get("threadId") != self._thread_id
                or params.get("turnId") != self._turn_id):
            return
        item_id, delta = params.get("itemId"), params.get("delta")
        if type(item_id) is str and _ID.fullmatch(item_id) and type(delta) is str:
            if delta:
                self._mark_activity("Response received")
            observe_exchange(self._observer, "agent_message_delta", {
                "item_id": item_id, "text": delta, "partial": True,
            })

    def _observe_native_item(self, item: dict[str, object]) -> None:
        kind = item.get("type")
        if kind == "agentMessage":
            if type(item.get("text")) is str:
                content = {"text": item["text"]}
                item_id = item.get("id")
                if type(item_id) is str and _ID.fullmatch(item_id):
                    content["item_id"] = item_id
                if item.get("phase") in (None, "final_answer"):
                    self._mark_activity("Response received")
                    self.answer = item["text"]
                    self._usage.answer()
                    observe_exchange(self._observer, "raw_response", content)
                else:
                    observe_exchange(self._observer, "agent_message", {
                        **content, "phase": item.get("phase"),
                    })
            return
        if kind != "commandExecution":
            return
        identifier = object_id(item)
        read = self._executor.admitted_read(identifier)
        if read is None:
            if item.get("status") == "completed":
                raise RuntimeError("Codex reported an unapproved successful command")
            return
        if (
            identifier in self._observed_executions
            or self._active_call is None
            or item.get("cwd") != self._executor.cwd
            or item.get("command") not in (
                f"/bin/zsh -c '{read.request.command}'", f"/bin/zsh -lc '{read.request.command}'",
            )
            or type(item.get("exitCode")) is not int
            or item["exitCode"] != 0
            or item.get("status") != "completed"
            or item.get("aggregatedOutput") != read.stdout
        ):
            raise RuntimeError("Codex native read completion evidence did not match")
        if read.error_code is None:
            self._invocation._observe_completion(read.request, identifier, read.stdout, success=True)
            self._mark_activity("Source read")
        self._call_reads[identifier] = read
        self._observed_executions.add(identifier)

    def _observe_model_item(self, item: dict[str, object]) -> None:
        kind = item.get("type")
        if kind not in ("custom_tool_call", "custom_tool_call_output", "function_call", "function_call_output"):
            return
        call = item.get("call_id")
        if type(call) is not str or _ID.fullmatch(call) is None:
            raise RuntimeError("Codex native tool call lacks a valid identifier")
        if kind in ("custom_tool_call", "function_call"):
            admitted = (
                item.get("name") == "exec"
                and self._active_call is None
                and call not in self._calls
                and len(self._calls) < self._max_offers
            )
            content = {"call_id": call, "name": item.get("name"), "admitted": admitted}
            for field in ("arguments", "input"):
                if field in item:
                    content[field] = item[field]
            observe_exchange(self._observer, "tool_call", content)
            if not admitted:
                raise RuntimeError("Codex advisory requested an unapproved or overlapping tool call")
            self._calls.add(call)
            self._active_call = call
            self.answer = None
            self._usage.tool()
            return
        if call != self._active_call:
            raise RuntimeError("Codex native tool output has no matching call")
        self._active_call = None
        observe_exchange(self._observer, "tool_result", {
            "call_id": call, "output": item.get("output"),
        })
        self._match_model_output(item.get("output"))
        self._call_reads.clear()

    def _match_model_output(self, parts: object) -> None:
        if type(parts) is not list:
            return
        expected = {read.stdout: execution for execution, read in self._call_reads.items()}
        matched: set[str] = set()
        matched_error = False
        for part in parts:
            if type(part) is not dict or part.get("type") != "input_text" or type(part.get("text")) is not str:
                continue
            observed = part["text"]
            if observed not in expected:
                observed = _exec_output_text(observed)
            if observed is None or observed not in expected:
                continue
            identifier = expected[observed]
            if self._call_reads[identifier].error_code is not None:
                # Independent rejected reads may have identical error frames.
                matched_error = True
                continue
            if identifier in matched:
                raise RuntimeError("Codex native tool output repeated a read frame")
            matched.add(identifier)
            receipt = self._invocation._observe_model_delivery(
                self._invocation.call_id, identifier, observed.encode("utf-8"),
            )
            if receipt is not None:
                self._pending_deliveries.append(receipt)
            self._observe_source_frame(identifier, observed)
        if matched or matched_error:
            self._awaiting_followup = True

    def _observe_source_frame(self, identifier: str, observed: str) -> None:
        if self._observer is None:
            return
        read = self._call_reads[identifier]
        observe_exchange(self._observer, "source_read", {
            **self._invocation._read_observation(read.request),
            "execution_id": identifier, "output": observed,
        })

    def _observe_confirmed_deliveries(self, response_id: str) -> None:
        # A matched tool frame is provisional until the correlated model
        # response is witnessed. Keep this observation separate from whether
        # the invocation will ultimately issue accepted citation receipts.
        for receipt in self._pending_deliveries:
            if self._invocation._has_provisional_delivery(receipt):
                self._mark_activity("Source delivered")
                span = receipt.line_range
                delivery: dict[str, object] = {
                    "execution_id": receipt.execution_id, "read_id": receipt.read_id,
                    "path": receipt.path, "sha256": receipt.source_sha256,
                    "line_range": [span.start, span.end] if span is not None else None,
                    "selected_sha256": receipt.selected_sha256,
                    "selected_utf8_bytes": receipt.selected_utf8_bytes,
                    "response_id": response_id,
                }
                if self._invocation.is_virtual:
                    requested = receipt.requested_range
                    delivery.update(
                        kind="virtual_outline", call_id=receipt.call_id,
                        requested_range=[requested.start, requested.end] if requested is not None else None,
                        partial=receipt.next_line is not None,
                        next_line=receipt.next_line, limit_reason=receipt.limit_reason,
                    )
                observe_exchange(self._observer, "source_delivery", delivery)
        self._pending_deliveries.clear()


def _exec_output_text(text: str) -> str | None:
    """Unwrap the pinned Codex exec result without accepting partial stdout."""
    if not text.startswith("{"):
        return None
    encoded = text.encode("utf-8", errors="strict") + b"\n"
    if len(encoded) > _MAX_EXEC_ENVELOPE_BYTES:
        return None
    try:
        # Truncated or non-JSON output is an unconfirmed delivery. Once the
        # JSON syntax is complete, however, scalar and duplicate-key errors
        # in the observed value must fail the turn rather than be ignored.
        json.loads(text, parse_int=lambda _: 0, parse_float=lambda _: 0, parse_constant=lambda _: 0)
    except (ValueError, RecursionError):
        return None
    value = decode_evidence_line(encoded, _MAX_EXEC_ENVELOPE_BYTES)
    if value.keys() == {"i", "status", "value"}:
        # Some scripts print the index beside the Promise.allSettled result.
        # The index is envelope metadata, not an identity for the read.
        index = value["i"]
        if type(index) is not int or index < 0:
            return None
        value = {"status": value["status"], "value": value["value"]}
    elif value.keys() == {"read", "result"}:
        # The label is generated by the model's script, not by the read
        # executor. It cannot identify the source or establish delivery.
        result = value["result"]
        if type(result) is not dict or result.keys() != {"status", "value"}:
            return None
        value = result
    if value.keys() == {"status", "value"}:
        result = value["value"]
        if value["status"] != "fulfilled" or type(result) is not dict:
            return None
        value = result
    if value.keys() != _EXEC_OUTPUT_KEYS:
        return None
    chunk = value["chunk_id"]
    duration = value["wall_time_seconds"]
    status = value["exit_code"]
    token_count = value["original_token_count"]
    output = value["output"]
    if (
        type(chunk) is not str
        or _CHUNK_ID.fullmatch(chunk) is None
        or type(duration) not in (int, float)
        or (type(duration) is float and not math.isfinite(duration))
        or duration < 0
        or type(status) is not int
        or status != 0
        or type(token_count) is not int
        or token_count < 0
        or type(output) is not str
    ):
        return None
    return output


def object_id(value: object) -> str:
    identifier = value.get("id") if type(value) is dict else None
    if type(identifier) is not str or _ID.fullmatch(identifier) is None:
        raise RuntimeError("Codex advisory protocol returned an invalid identity")
    return identifier
