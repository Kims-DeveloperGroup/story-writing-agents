"""Run one Codex advice turn with a virtual executor and native output witness."""

from __future__ import annotations

import asyncio
import json
import math
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..provider_process import stop_process
from ..structured_output_validation import diagnose_value
from ._codex_executor import CodexReadExecutor
from ._codex_witness import CodexTurnWitness, object_id
from ._invocation import NativeReadInvocation, NativeReadReceipt
from ._wire import decode_evidence_line

_SUPPORTED_APP_SERVER = re.compile(r"story_advisory/0\.172\.0(?: |$)")
_MAX_RPC_BYTES = 1024 * 1024
_MAX_STREAM_BYTES = 8 * 1024 * 1024
_MAX_EVENTS = 4096
_CONFIG_FLAGS = (
    "--disable", "apps",
    "--disable", "multi_agent",
    "--disable", "shell_snapshot",
    "--disable", "hooks",
    "--disable", "browser_use",
    "--disable", "browser_use_external",
    "--disable", "browser_use_full_cdp_access",
    "--disable", "in_app_browser",
    "--disable", "in_app_local_automation",
    "--disable", "request_permissions_tool",
    "-c", "project_root_markers=[]",
    "-c", 'web_search="disabled"',
    "-c", 'shell_environment_policy.inherit="none"',
)
_READ_INSTRUCTIONS = (
    "Use approved source id and range metadata below. To read content, use the native terminal "
    "tool with exactly ./story-read READ_ID SOURCE_ID or ./story-read READ_ID SOURCE_ID START END. "
    "START and END are inclusive original line numbers. Use each read id at most once. "
    "Return advisory text and evidence only as required by the supplied output schema."
)


@dataclass(frozen=True, slots=True)
class CodexNativeAdviceResult:
    """Schema-checked provider response and content-free authenticated read receipts."""

    response: dict[str, object]
    receipts: tuple[NativeReadReceipt, ...]


async def run_codex_native_advice(
    invocation: NativeReadInvocation,
    *,
    executable: Path,
    user_request: str,
    instructions: str,
    output_schema: Mapping[str, object],
    model: str | None,
    timeout_seconds: float,
) -> CodexNativeAdviceResult:
    """Run a fresh host-controlled app-server process/turn on the verified platform."""
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Codex native advisory requires a finite positive timeout")
    if sys.platform != "darwin" or not executable.is_absolute():
        raise RuntimeError("Codex native advisory launch is unavailable on this host")
    launched = executable.resolve(strict=True)
    if not launched.is_file():
        raise RuntimeError("Codex native advisory executable is unavailable")
    with invocation, TemporaryDirectory(prefix="story-codex-advice-", dir="/private/tmp") as process_directory:
        invocation._bind_stream()
        executor = CodexReadExecutor(invocation)
        async with asyncio.timeout(timeout_seconds), executor.listen() as endpoint:
            process = await asyncio.create_subprocess_exec(
                str(launched), "app-server", *_CONFIG_FLAGS,
                cwd=process_directory, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=_MAX_RPC_BYTES,
            )
            try:
                connection = _AppServer(process)
                thread_id = await connection.open(executor, endpoint, instructions, model)
                sources = [source.describe() for source in invocation.approved_sources]
                prompt = json.dumps(
                    {"user_request": user_request, "approved_sources": sources, "read_ids": invocation.read_ids},
                    ensure_ascii=False, separators=(",", ":"),
                )
                reply = await connection.turn(thread_id, prompt, output_schema, invocation, executor)
                await connection.close_input()
                if await asyncio.wait_for(process.wait(), timeout=3) != 0:
                    raise RuntimeError("Codex advisory process did not close successfully")
            finally:
                await stop_process(process)
        invocation._record_native_outcome(success=True)
    return CodexNativeAdviceResult(reply, invocation.receipts)


class _AppServer:
    """Own one bounded stdio connection to the trusted native provider process."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("Codex native advisory protocol transport is unavailable")
        self._input = process.stdin
        self._output = process.stdout
        self._received_bytes = 0
        self._received_events = 0
        self._sequence = 0

    async def open(
        self, executor: CodexReadExecutor, endpoint: tuple[str, str], instructions: str, model: str | None,
    ) -> str:
        initialized = await self._request("initialize", {
            "clientInfo": {"name": "story_advisory", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True},
        })
        user_agent = initialized.get("userAgent")
        if (
            type(user_agent) is not str
            or _SUPPORTED_APP_SERVER.match(user_agent) is None
            or initialized.get("platformOs") != "macos"
        ):
            raise RuntimeError("Unsupported Codex native advisory protocol")
        await self._send({"method": "initialized"})
        configuration = await self._request("config/read", {"includeLayers": False})
        overrides = _isolation_overrides(configuration)
        url, token = endpoint
        await self._request("environment/add", {
            "environmentId": "story-advisory",
            "execServerUrl": url,
            "authBearerToken": token,
        })
        params: dict[str, object] = {
            "cwd": executor.cwd,
            "environments": [{"environmentId": "story-advisory", "cwd": executor.cwd}],
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "ephemeral": True,
            "experimentalRawEvents": True,
            "developerInstructions": instructions + "\n\n" + _READ_INSTRUCTIONS,
            "config": overrides,
        }
        if model is not None:
            params["model"] = model
        opened = await self._request("thread/start", params)
        if opened.get("cwd") != executor.cwd or opened.get("approvalPolicy") != "never":
            raise RuntimeError("Codex native advisory thread did not adopt its approved environment")
        thread_id = object_id(opened.get("thread"))
        executor.bind_thread(thread_id)
        status = await self._request("mcpServerStatus/list", {"threadId": thread_id})
        _require_mcp_disabled(status)
        return thread_id

    async def turn(
        self, thread_id: str, prompt: str, schema: Mapping[str, object],
        invocation: NativeReadInvocation, executor: CodexReadExecutor,
    ) -> dict[str, object]:
        started = await self._request("turn/start", {
            "threadId": thread_id,
            "input": [{"type": "text", "text": prompt}],
            "outputSchema": dict(schema),
        })
        witness = CodexTurnWitness(thread_id, object_id(started.get("turn")), invocation, executor)
        while not witness.done:
            witness.consume(await self._receive())
        if witness.answer is None:
            raise RuntimeError("Codex advisory response is missing")
        response = decode_evidence_line(witness.answer.encode("utf-8") + b"\n", _MAX_RPC_BYTES)
        if diagnose_value(response, schema):
            raise RuntimeError("Codex advisory response violates its schema")
        return response

    async def close_input(self) -> None:
        self._input.close()
        await self._input.wait_closed()

    async def _request(self, method: str, params: dict[str, object]) -> dict[str, object]:
        self._sequence += 1
        sequence = self._sequence
        await self._send({"id": sequence, "method": method, "params": params})
        while True:
            event = await self._receive()
            if "id" not in event:
                continue
            if event.get("id") != sequence or type(event.get("result")) is not dict:
                raise RuntimeError(f"Codex advisory protocol could not establish {method}")
            return event["result"]

    async def _send(self, event: dict[str, object]) -> None:
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) >= _MAX_RPC_BYTES:
            raise RuntimeError("Codex advisory protocol request exceeded its limit")
        self._input.write(encoded + b"\n")
        await self._input.drain()

    async def _receive(self) -> dict[str, object]:
        raw = await self._output.readline()
        self._received_bytes += len(raw)
        self._received_events += 1
        if self._received_bytes > _MAX_STREAM_BYTES or self._received_events > _MAX_EVENTS:
            raise RuntimeError("Codex native advisory event limit exceeded")
        event = decode_evidence_line(raw, _MAX_RPC_BYTES)
        if event.get("method") in (
            "error", "mcpServer/startupStatus/updated", "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
        ):
            raise RuntimeError("Codex advisory environment reported an unsupported capability")
        return event


def _isolation_overrides(response: dict[str, object]) -> dict[str, object]:
    config = response.get("config")
    if type(config) is not dict:
        raise RuntimeError("Unable to verify Codex advisory settings")
    disabled = {}
    for key in ("mcp_servers", "plugins"):
        registered = config.get(key, {})
        if type(registered) is not dict:
            raise RuntimeError("Unable to verify Codex integration settings")
        disabled[key] = {name: {"enabled": False} for name in registered}
    return {**disabled, "skills": {"bundled": {"enabled": False}}}


def _require_mcp_disabled(response: dict[str, object]) -> None:
    data = response.get("data")
    if type(data) is not list or response.get("nextCursor") is not None:
        raise RuntimeError("Unable to verify Codex advisory MCP isolation")
    for server in data:
        if (
            type(server) is not dict
            or server.get("runtimeStatus") != "disabled"
            or server.get("tools") != {}
            or server.get("resources") != []
            or server.get("resourceTemplates") != []
        ):
            raise RuntimeError("An MCP tool is available to the Codex advisory thread")
