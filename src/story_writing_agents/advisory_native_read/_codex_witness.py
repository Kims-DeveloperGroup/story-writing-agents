"""Correlate a Codex turn's native command and model-visible tool outputs."""

from __future__ import annotations

import re

from ._codex_executor import CodexReadExecutor, CodexVirtualRead
from ._invocation import NativeReadInvocation

_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_MAX_OFFERS = 64


class CodexTurnWitness:
    """Correlate exact virtual stdout with command and model-visible tool output."""

    def __init__(
        self, thread_id: str, turn_id: str, invocation: NativeReadInvocation,
        executor: CodexReadExecutor,
    ) -> None:
        self._thread_id = thread_id
        self._turn_id = turn_id
        self._invocation = invocation
        self._executor = executor
        self._calls: set[str] = set()
        self._active_call: str | None = None
        self._call_reads: dict[str, CodexVirtualRead] = {}
        self._observed_executions: set[str] = set()
        self._awaiting_followup = False
        self._response_ids: set[str] = set()
        self.answer: str | None = None
        self.done = False

    def consume(self, event: dict[str, object]) -> None:
        if "id" in event:
            raise RuntimeError("Codex advisory attempted an unapproved callback")
        method = event.get("method")
        if method in ("thread/compacted", "thread/compaction/started"):
            raise RuntimeError("Codex advisory context was compacted")
        if method not in ("item/completed", "rawResponseItem/completed", "rawResponse/completed", "turn/completed"):
            return
        params = event.get("params")
        if type(params) is not dict or params.get("threadId") != self._thread_id:
            raise RuntimeError("Codex advisory event has invalid thread binding")
        if method == "turn/completed":
            turn = params.get("turn")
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

    def _observe_native_item(self, item: dict[str, object]) -> None:
        kind = item.get("type")
        if kind == "agentMessage":
            if item.get("phase") in (None, "final_answer") and type(item.get("text")) is str:
                self.answer = item["text"]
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
        self._invocation._observe_completion(read.request, identifier, read.stdout, success=True)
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
            if (
                item.get("name") != "exec"
                or self._active_call is not None
                or call in self._calls
                or len(self._calls) >= _MAX_OFFERS
            ):
                raise RuntimeError("Codex advisory requested an unapproved or overlapping tool call")
            self._calls.add(call)
            self._active_call = call
            self.answer = None
            return
        if call != self._active_call:
            raise RuntimeError("Codex native tool output has no matching call")
        self._active_call = None
        self._match_model_output(item.get("output"))
        self._call_reads.clear()

    def _match_model_output(self, parts: object) -> None:
        if type(parts) is not list:
            return
        expected = {read.stdout: execution for execution, read in self._call_reads.items()}
        matched: set[str] = set()
        for part in parts:
            if type(part) is not dict or part.get("type") != "input_text" or type(part.get("text")) is not str:
                continue
            observed = part["text"]
            identifier = expected.get(observed)
            if identifier is None:
                continue
            if identifier in matched:
                raise RuntimeError("Codex native tool output repeated a read frame")
            matched.add(identifier)
            self._invocation._observe_model_delivery(self._invocation.call_id, identifier, observed.encode("utf-8"))
        if matched:
            self._awaiting_followup = True


def object_id(value: object) -> str:
    identifier = value.get("id") if type(value) is dict else None
    if type(identifier) is not str or _ID.fullmatch(identifier) is None:
        raise RuntimeError("Codex advisory protocol returned an invalid identity")
    return identifier
