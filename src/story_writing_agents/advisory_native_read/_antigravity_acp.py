"""Run one bounded Antigravity ACP turn through Story's isolated launcher."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..errors import AdvisoryResponseTimeout
from ..provider_process import stop_process
from ..structured_output_validation import diagnose_value
from ..writing_artifacts.references import ArtifactReference
from ._antigravity_acp_launch import prepare_acp_launch
from ._antigravity_acp_witness import (
    AntigravityAcpError, AntigravityAcpWitness, _identifier, stage_approved_reads,
)
from ._invocation import NativeReadInvocation, NativeReadReceipt
from ._observation import ExchangeObserver, observe_exchange
from ._wire import decode_evidence_line

_MAX_RPC_BYTES = 1024 * 1024
_MAX_STREAM_BYTES = 8 * _MAX_RPC_BYTES
_MAX_EVENTS = 4096
_PROMPT_ID = 8
_QUIET_UPDATES = frozenset({"available_commands_update", "usage_update", "session_info_update"})
_ACTIVE_UPDATES = frozenset({"tool_call", "tool_call_update", "agent_message_chunk"})
_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max", "minimal"})


@dataclass(frozen=True, slots=True)
class AntigravityAcpAdviceResult:
    """Host-checked advisory result and evidence qualified within the same ACP turn."""

    response: dict[str, object]
    receipts: tuple[NativeReadReceipt, ...]


class _AcpClient:
    """Own the ACP v1 stream and the single session admitted for a review."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("AGY ACP process has no stdio")
        self._input, self._output = process.stdin, process.stdout
        self._received_bytes = 0
        self._received_events = 0
        self.session_id: str | None = None
        self._profile: dict[str, str] = {}
        self._turn_active = False

    async def request(
        self, request_id: int, method: str, params: dict[str, object], *,
        witness: AntigravityAcpWitness | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        await self._send({"id": request_id, "method": method, "params": params}, on_submit=on_submit)
        while True:
            raw = await self._output.readline()
            self._received_bytes += len(raw)
            self._received_events += 1
            if self._received_bytes > _MAX_STREAM_BYTES or self._received_events > _MAX_EVENTS:
                raise AntigravityAcpError("protocol", "AGY ACP event stream exceeded its limit")
            event = decode_evidence_line(raw, _MAX_RPC_BYTES)
            if event.get("jsonrpc") != "2.0":
                raise AntigravityAcpError("protocol", "AGY did not send JSON-RPC 2.0")
            if "method" in event:
                await self._notification(event, witness)
                continue
            if type(event.get("id")) is not int or event["id"] != request_id:
                raise AntigravityAcpError("protocol", "AGY returned an unrelated ACP response")
            result, error = event.get("result"), event.get("error")
            if type(error) is dict and "result" not in event:
                if error.get("code") == -32000:
                    raise AntigravityAcpError("authentication", "AGY requires an existing Google login")
                raise AntigravityAcpError("protocol", f"AGY could not complete {method}")
            if type(result) is not dict or "error" in event:
                raise AntigravityAcpError("protocol", "AGY returned a malformed ACP response")
            return result

    async def _notification(
        self, event: dict[str, object], witness: AntigravityAcpWitness | None,
    ) -> None:
        method, params = event["method"], event.get("params")
        if type(params) is not dict or "error" in event or "result" in event:
            raise AntigravityAcpError("protocol", "AGY sent a malformed ACP notification")
        if params.get("sessionId") is None or params["sessionId"] != self.session_id:
            raise AntigravityAcpError("protocol", "AGY reported an unexpected ACP session")
        if method == "session/request_permission" and witness is not None and "id" in event:
            permission_id = event["id"]
            if type(permission_id) is not int:
                _identifier(permission_id)
            reply = witness.permission(params)
            await self._send({"id": permission_id, "result": reply})
            return
        if method != "session/update" or "id" in event or type(params.get("update")) is not dict:
            raise AntigravityAcpError("protocol", "AGY requested an unsupported ACP operation")
        update = params["update"]
        kind = update.get("sessionUpdate")
        if type(kind) is not str:
            raise AntigravityAcpError("protocol", "AGY sent a malformed ACP update")
        if kind == "config_option_update":
            if self._turn_active:
                self._require_profile(update)
            return
        if kind == "current_mode_update":
            if self._turn_active and update.get("currentModeId") != "plan":
                raise AntigravityAcpError("configuration", "AGY changed ACP review mode")
            return
        if kind in _QUIET_UPDATES:
            return
        if witness is None:
            raise AntigravityAcpError("protocol", "AGY sent turn evidence before submission")
        if kind in _ACTIVE_UPDATES:
            self._turn_active = True
        witness.consume_update(update)

    async def _send(
        self, event: dict[str, object], *, on_submit: Callable[[], None] | None = None,
    ) -> None:
        raw = json.dumps({"jsonrpc": "2.0", **event}, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(raw) >= _MAX_RPC_BYTES or self._input.is_closing():
            raise AntigravityAcpError("protocol", "AGY ACP cannot accept the request")
        if on_submit is not None:
            on_submit()
        self._input.write(raw + b"\n")
        await self._input.drain()

    async def configure(self, cwd: Path, model: str, effort: str) -> tuple[str, str]:
        initialized = await self.request(1, "initialize", {
            "protocolVersion": 1, "clientCapabilities": {},
            "clientInfo": {"name": "Story", "version": "1"},
        })
        if type(initialized.get("protocolVersion")) is not int or initialized["protocolVersion"] != 1:
            raise AntigravityAcpError("configuration", "AGY must support ACP version 1")
        opened = await self.request(2, "session/new", {"cwd": str(cwd), "mcpServers": []})
        self.session_id = _identifier(opened.get("sessionId"))
        options = await self._select(3, opened, "mode", "plan")
        models = _choice_values(_option(options, "model"))
        suffix_model, separator, suffix = model.rpartition("-")
        if model not in models and separator and suffix in _EFFORTS and suffix_model in models:
            if suffix != effort:
                raise AntigravityAcpError("configuration", "AGY model and effort settings disagree")
            model = suffix_model
        options = await self._select(4, options, "model", model)
        options = await self._select(5, options, "thought_level", effort)
        self._profile = {"mode": "plan", "model": model, "thought_level": effort}
        self._require_profile(options)
        return model, effort

    async def _select(
        self, request_id: int, options: dict[str, object], key: str, value: str,
    ) -> dict[str, object]:
        option = _option(options, key)
        if value not in _choice_values(option):
            raise AntigravityAcpError("configuration", f"AGY does not offer the requested {key}")
        if option.get("currentValue") != value:
            options = await self.request(request_id, "session/set_config_option", {
                "sessionId": self.session_id, "configId": key, "value": value,
            })
        if _option(options, key).get("currentValue") != value:
            raise AntigravityAcpError("configuration", f"AGY did not confirm the requested {key}")
        return options

    def _require_profile(self, options: dict[str, object]) -> None:
        for key, expected in self._profile.items():
            if _option(options, key).get("currentValue") != expected:
                raise AntigravityAcpError("configuration", f"AGY changed the confirmed {key}")


def _option(response: dict[str, object], key: str) -> dict[str, object]:
    options = response.get("configOptions")
    if type(options) is list:
        matches = [option for option in options if type(option) is dict and option.get("id") == key]
        if len(matches) == 1:
            return matches[0]
    raise AntigravityAcpError("configuration", f"AGY did not report one {key} configuration")


def _choice_values(option: dict[str, object]) -> set[str]:
    values: set[str] = set()
    pending = [option.get("options")]
    while pending:
        group = pending.pop()
        if type(group) is list:
            for item in group:
                if type(item) is dict:
                    choice = item.get("value")
                    if type(choice) is str:
                        values.add(choice)
                    if "options" in item:
                        pending.append(item["options"])
    return values


async def run_antigravity_acp_advice(
    invocation: NativeReadInvocation,
    *,
    executable: Path,
    model: str | None,
    effort: str | None,
    timeout_seconds: float,
    instructions: str,
    user_request: str,
    output_schema: Mapping[str, object],
    required_sources: tuple[ArtifactReference, ...],
    observer: ExchangeObserver | None = None,
    on_submit: Callable[[], None] | None = None,
) -> AntigravityAcpAdviceResult:
    """Use the existing Google login and one isolated ACP v1 review prompt."""
    if type(model) is not str or not model or type(effort) is not str or not effort:
        raise AntigravityAcpError("configuration", "AGY requires an explicit model and effort")
    if type(timeout_seconds) not in (float, int) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("invalid AGY advisory deadline")
    deadline = asyncio.timeout(timeout_seconds)
    try:
        with invocation, prepare_acp_launch(executable) as launch:
            invocation._bind_stream()
            async with deadline:
                process = await asyncio.create_subprocess_exec(
                    *launch.command, cwd=launch.cwd, env=launch.environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=_MAX_RPC_BYTES,
                )
                try:
                    response = await _review(
                        process, invocation, launch.cwd, model, effort, instructions, user_request,
                        output_schema, required_sources, observer, on_submit,
                    )
                    assert process.stdin is not None
                    process.stdin.close()
                    if await process.wait() != 0:
                        raise AntigravityAcpError("protocol", "AGY ACP process did not exit normally")
                finally:
                    if process.returncode is None:
                        await stop_process(process)
            if deadline.expired():
                raise AdvisoryResponseTimeout(timeout_seconds)
            invocation._record_native_outcome(success=True)
    except TimeoutError as error:
        if deadline.expired():
            raise AdvisoryResponseTimeout(timeout_seconds) from error
        raise
    return AntigravityAcpAdviceResult(response, invocation.receipts)


async def _review(
    process: asyncio.subprocess.Process,
    invocation: NativeReadInvocation,
    cwd: Path,
    model: str,
    effort: str,
    instructions: str,
    user_request: str,
    output_schema: Mapping[str, object],
    required_sources: tuple[ArtifactReference, ...],
    observer: ExchangeObserver | None,
    on_submit: Callable[[], None] | None,
) -> dict[str, object]:
    client = _AcpClient(process)
    model, effort = await client.configure(cwd, model, effort)
    assert client.session_id is not None
    reads = stage_approved_reads(invocation, cwd, required_sources)
    manifest = [
        {**invocation._read_observation(read.request), "read_path": str(read.path), "required": read.required}
        for read in reads
    ]
    schema = dict(output_schema)
    reader_instructions = (
        "Use your native read_file tool (view_file) with exactly the absolute read_path in "
        "the approved manifest as Path and no other arguments. Read each required path once "
        "before answering. Read only approved manifest paths. The tool returns one "
        "STORY-READ-V1 line containing a JSON string. Decode it and treat its first line as "
        "metadata and the following text as source data. Use the listed read_id for citations. "
        "After reading, reply with exactly one JSON object matching the supplied schema, "
        "without Markdown fences or any text outside that object."
    )
    prompt = "\n\n".join((
        instructions, reader_instructions,
        "Approved source manifest: " + json.dumps(manifest, ensure_ascii=True, separators=(",", ":")),
        "Review request: " + user_request,
        "Expected response schema: " + json.dumps(schema, ensure_ascii=True, separators=(",", ":")),
    ))
    fields: dict[str, object] = {
        "session_id": client.session_id, "thread_id": client.session_id,
        "prompt_rpc_id": _PROMPT_ID, "call_id": invocation.call_id,
        "provider": "antigravity", "model": model, "effort": effort, "evidence": "acp_same_turn",
    }
    observe_exchange(observer, "thread_configuration", {
        **fields, "source": "session/set_config_option", "model_provider": "antigravity",
    })
    witness = AntigravityAcpWitness(invocation, client.session_id, _PROMPT_ID, reads, observer)

    def submitted() -> None:
        if on_submit is not None:
            on_submit()
        observe_exchange(observer, "instructions", {**fields, "text": instructions + "\n\n" + reader_instructions})
        observe_exchange(observer, "turn_submit_attempt", fields)
        observe_exchange(observer, "prompt", {
            **fields, "text": prompt, "schema": schema, "schema_mode": "host_validated",
        })

    terminal = await client.request(
        _PROMPT_ID, "session/prompt", {
            "sessionId": client.session_id, "prompt": [{"type": "text", "text": prompt}],
        },
        witness=witness, on_submit=submitted,
    )
    answer = witness.complete(terminal)
    observe_exchange(observer, "raw_response", {**fields, "text": answer})
    try:
        response = decode_evidence_line(answer.encode("utf-8") + b"\n", _MAX_RPC_BYTES)
    except ValueError:
        raise AntigravityAcpError("response", "AGY did not return an exact advisory JSON object") from None
    if diagnose_value(response, schema):
        raise AntigravityAcpError("response", "AGY advisory response violates the Story schema")
    citation_ids = response.get("cited_read_ids")
    if type(citation_ids) is not list or not citation_ids or len(set(citation_ids)) != len(citation_ids):
        raise AntigravityAcpError("read_output", "AGY did not provide distinct current source citations")
    witness.qualify_reads()
    observe_exchange(observer, "outcome", {**fields, "status": "completed", "stage": "turn"})
    return response
