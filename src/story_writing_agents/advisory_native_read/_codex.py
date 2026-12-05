"""Normalize the supported Codex JSONL evidence for one trusted process stream."""

from __future__ import annotations

import json
import re

from ..writing_artifacts.references import MAX_REFERENCE_COUNT, MAX_REFERENCE_UTF8_BYTES
from ._invocation import NativeReadInvocation, NativeReadRequest

_MAX_EVENT_BYTES = 6 * MAX_REFERENCE_UTF8_BYTES + 8192
_ITEM_ID = re.compile(r"item_[0-9]{1,16}")
_ZSH_COMMAND = re.compile(r"/bin/zsh -c '([^'\r\n]+)'")


class CodexNativeReadStream:
    """Consume complete native JSONL lines framed by the provider process owner.

    This observer does not grant shell capability. Its caller must have enforced
    the OS boundary and the exact helper command allowlist before spawning.
    """

    def __init__(self, invocation: NativeReadInvocation) -> None:
        invocation._bind_stream()
        self._invocation = invocation
        self._pending: dict[str, str] = {}
        self._completed: set[str] = set()
        self._started = False
        self._completed_turn = False
        self._invalid = False
        self._finished = False

    def observe_line(self, line: bytes) -> None:
        if self._finished:
            raise RuntimeError("native read stream already terminated")
        if self._invalid:
            return
        if type(line) is not bytes or not line.endswith(b"\n") or len(line) > _MAX_EVENT_BYTES:
            self._invalid = True
            return
        try:
            event = json.loads(
                line.decode("utf-8", errors="strict"),
                object_pairs_hook=_unique_object,
                parse_constant=_invalid_constant,
            )
            self._observe_event(event)
        except (ValueError, RecursionError):
            self._invalid = True

    def observe_model_delivery(
        self, *, call_id: str, execution_id: str, output_utf8: bytes
    ) -> None:
        """Accept the exact frame from independently authenticated model-input evidence.

        Call after the corresponding native completion and before finish(). Use the
        delivered payload after truncation, excluding its verified transport envelope.
        Raw CLI stdout and assistant prose are insufficient.
        """
        if self._finished:
            raise RuntimeError("native read stream already terminated")
        if not self._invalid:
            self._invocation._observe_model_delivery(call_id, execution_id, output_utf8)

    def finish(self, returncode: int) -> None:
        """Finish after collecting the entire process stream and its OS exit status."""
        success = (
            self._started and self._completed_turn and not self._invalid
            and not self._pending and type(returncode) is int and returncode == 0
        )
        self._invocation._record_native_outcome(success=success)
        self._finished = True

    def _observe_event(self, event: object) -> None:
        if type(event) is not dict:
            raise ValueError("invalid Codex native event")
        event_type = event.get("type")
        if type(event_type) is not str:
            raise ValueError("Codex native event lacks a type")
        if event_type == "turn.started":
            if self._started:
                raise ValueError("duplicate Codex native turn start")
            self._started = True
        elif event_type == "turn.completed":
            if not self._started or self._completed_turn or self._pending:
                raise ValueError("unexpected Codex native turn completion")
            self._completed_turn = True
        elif event_type in {"turn.failed", "turn.cancelled", "turn.interrupted", "error"}:
            self._invalid = True
        elif event_type in {"item.started", "item.completed", "item.updated"}:
            item = event.get("item")
            if type(item) is not dict or not self._started or self._completed_turn:
                raise ValueError("unexpected Codex native item event")
            if item.get("type") == "command_execution":
                self._observe_command(event_type, item)

    def _observe_command(self, event_type: str, item: dict[str, object]) -> None:
        execution_id = item.get("id")
        command = item.get("command")
        if (
            type(execution_id) is not str
            or _ITEM_ID.fullmatch(execution_id) is None
            or type(command) is not str
        ):
            raise ValueError("invalid Codex native command identity")

        if event_type == "item.started":
            if (
                execution_id in self._pending
                or execution_id in self._completed
                or len(self._pending) + len(self._completed) >= MAX_REFERENCE_COUNT
                or item.get("status") != "in_progress"
                or "exit_code" not in item
                or item["exit_code"] is not None
            ):
                raise ValueError("invalid Codex native command start")
            self._pending[execution_id] = command
            return

        if self._pending.get(execution_id) != command:
            raise ValueError("Codex native command has no matching start")
        if event_type == "item.updated":
            return

        self._pending.pop(execution_id)
        self._completed.add(execution_id)
        exit_code = item.get("exit_code")
        output = item.get("aggregated_output")
        status = item.get("status")
        if (
            type(output) is not str
            or type(status) is not str
            or status not in {"completed", "failed"}
            or "exit_code" not in item
            or (type(exit_code) is not int and (exit_code is not None or status != "failed"))
        ):
            raise ValueError("invalid Codex native command completion")
        success = status == "completed" and type(exit_code) is int and exit_code == 0
        command_match = _ZSH_COMMAND.fullmatch(command)
        request = NativeReadRequest.from_command(command_match[1]) if command_match else None
        if request is None:
            if success:
                raise ValueError("Codex completed a command outside the native read allowlist")
            return
        self._invocation._observe_completion(request, execution_id, output, success=success)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Codex native event field")
        result[key] = value
    return result


def _invalid_constant(value: str) -> object:
    raise ValueError("invalid JSON number")
