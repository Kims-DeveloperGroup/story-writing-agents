"""Observe Antigravity 1.5.24 headless native-read command outcomes."""

from __future__ import annotations

import re

from ..writing_artifacts.references import MAX_REFERENCE_COUNT, MAX_REFERENCE_UTF8_BYTES
from ._invocation import NativeReadInvocation, NativeReadRequest
from ._wire import decode_evidence_line, unarmor_frame

_CONVERSATION_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_MAX_EVENT_BYTES = 6 * MAX_REFERENCE_UTF8_BYTES + 8192
_SUCCESS_PREFIX = "Command exited with code 0.\n\nCommand output:\n"


class AntigravityNativeReadStream:
    """Use process-owned JSONL and an independent model delivery witness.

    The launcher must enforce the helper allowlist and OS resource boundary.
    Native terminal output alone is insufficient to attest model delivery.
    """

    def __init__(self, invocation: NativeReadInvocation, *, cwd: str, model: str) -> None:
        invocation._bind_stream()
        self._invocation = invocation
        self._cwd = cwd
        self._model = model
        self._conversation_id: str | None = None
        self._pending: dict[int, NativeReadRequest] = {}
        self._completed: set[int] = set()
        self._result_seen = False
        self._result_success = False
        self._invalid = False
        self._finished = False

    def serve(self, request: NativeReadRequest) -> str:
        """Return a readable JSON string frame unaffected by PTY line endings."""
        return self._invocation._serve(request, armored=True)

    def observe_line(self, line: bytes) -> None:
        if self._finished:
            raise RuntimeError("native read stream already terminated")
        if not self._invalid:
            try:
                self._observe_event(decode_evidence_line(line, _MAX_EVENT_BYTES))
            except ValueError:
                self._invalid = True

    def observe_model_delivery(
        self, *, call_id: str, conversation_id: str, step_index: int, output: str
    ) -> None:
        """Submit transport output from an independently authenticated model-input record."""
        if self._finished:
            raise RuntimeError("native read stream already terminated")
        if (
            self._invalid
            or self._conversation_id is None
            or conversation_id != self._conversation_id
            or type(step_index) is not int
            or step_index not in self._completed
        ):
            return
        try:
            framed = _command_frame(output)
        except ValueError:
            framed = b""
        self._invocation._observe_model_delivery(call_id, self._execution_id(step_index), framed)

    def finish(self, returncode: int) -> None:
        if self._finished:
            raise RuntimeError("native read stream already terminated")
        success = (
            self._conversation_id is not None
            and self._result_seen
            and self._result_success
            and not self._invalid
            and not self._pending
            and type(returncode) is int
            and returncode == 0
        )
        self._invocation._record_native_outcome(success=success)
        self._finished = True

    def _observe_event(self, event: dict[str, object]) -> None:
        kind = event.get("event")
        if kind == "init":
            self._observe_init(event)
            return
        if self._conversation_id is None or self._result_seen:
            raise ValueError("Antigravity event outside its conversation")
        if kind not in ("result", "step_update"):
            raise ValueError("unsupported Antigravity native read event")
        payload = event.get(kind)
        if type(payload) is not dict or payload.get("conversation_id") != self._conversation_id:
            raise ValueError("Antigravity event has the wrong conversation ID")
        if kind == "result":
            self._result_seen = True
            self._result_success = payload.get("status") == "SUCCESS"
        elif payload.get("step_type") == "tool" or "tool_info" in payload:
            self._observe_tool(payload)

    def _observe_init(self, event: dict[str, object]) -> None:
        conversation_id = event.get("conversation_id")
        init = event.get("init")
        if (
            self._conversation_id is not None
            or type(conversation_id) is not str
            or _CONVERSATION_ID.fullmatch(conversation_id) is None
            or type(init) is not dict
            or init.get("cwd") != self._cwd
            or init.get("model") != self._model
            or init.get("permission_mode") != "request-review"
        ):
            raise ValueError("unexpected Antigravity native read startup")
        self._conversation_id = conversation_id

    def _observe_tool(self, payload: dict[str, object]) -> None:
        step_index = payload.get("step_index")
        tool = payload.get("tool_info")
        if (
            type(step_index) is not int
            or not 0 <= step_index <= 0x7FFF_FFFF
            or payload.get("tool_name") != "run_command"
            or type(tool) is not dict
            or tool.get("name") != "run_command"
        ):
            raise ValueError("unexpected Antigravity native read tool")
        parameters = tool.get("parameters")
        if type(parameters) is not dict or parameters.keys() != {"CommandLine"}:
            raise ValueError("unexpected Antigravity native command parameters")
        command = parameters.get("CommandLine")
        request = NativeReadRequest.from_command(command) if type(command) is str else None
        if request is None:
            raise ValueError("Antigravity command outside native read allowlist")
        state = payload.get("state")
        if state == "ACTIVE":
            if (
                step_index in self._pending
                or step_index in self._completed
                or len(self._pending) + len(self._completed) >= MAX_REFERENCE_COUNT
            ):
                raise ValueError("unexpected Antigravity native command start")
            self._pending[step_index] = request
            return
        if state != "DONE" or self._pending.pop(step_index, None) != request:
            raise ValueError("unexpected Antigravity native command completion")
        framed = _command_frame(tool.get("output"))
        self._completed.add(step_index)
        self._invocation._observe_completion(
            request, self._execution_id(step_index), framed.decode("utf-8", errors="strict"),
            success=True,
        )

    def _execution_id(self, step_index: int) -> str:
        return f"{self._conversation_id}:{step_index}"


def _command_frame(output: object) -> bytes:
    if type(output) is not str or not output.startswith(_SUCCESS_PREFIX) or len(output) > _MAX_EVENT_BYTES:
        raise ValueError("invalid Antigravity native read output")
    return unarmor_frame(output[len(_SUCCESS_PREFIX):].encode("utf-8", errors="strict"))
