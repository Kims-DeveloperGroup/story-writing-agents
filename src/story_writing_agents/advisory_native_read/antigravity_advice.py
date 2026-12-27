"""Fresh AGY sessions for closed, source-free Story replies."""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from ..advisory_provider import AdvisoryProviderEvidenceError, AdvisoryProviderRejected, AdvisoryProviderUnavailable
from ..agent_context.accounting import canonical_provider_json
from ..antigravity_native_recovery import (
    SAFE_CONVERSATION_ID,
    has_current_finish,
    native_recovery_baseline,
)
from ..antigravity_native_outcome import _NATIVE_PARTIAL_TIMEOUT
from ..errors import AdvisoryResponseTimeout
from ..provider_process import stop_process
from ..provider_schema_patterns import NONBLANK_TEXT_PATTERN
from ..structured_output_validation import diagnose_value
from ..writing_request_progress import mark_request_accepted
from ._antigravity_isolation import isolated_session
from ._invocation import NativeReadInvocation
from ._observation import ExchangeObserver, observe_exchange
from ._wire import decode_evidence_line


_MAX_LINE = 256 * 1024
_MAX_EVENTS = 4096
_ADVICE_PATTERN = r"^[^\u0000]*" + NONBLANK_TEXT_PATTERN.replace("[^", r"[^\u0000", 1) + r"[^\u0000]*\z"
_NATIVE_PATTERN = re.sub(r"\\u([0-9a-fA-F]{4})", r"\\x{\1}", _ADVICE_PATTERN)


@dataclass(frozen=True, slots=True)
class AntigravityAdviceResult:
    response: dict[str, object]
    receipts: tuple[()] = ()


def _render_schema(schema: Mapping[str, object]) -> dict[str, object]:
    native = json.loads(canonical_provider_json(schema))
    try:
        text = native["properties"]["response_text"]
        expected = {
            "type": "object", "additionalProperties": False,
            "required": ["response_text"],
            "properties": {"response_text": {
                "type": "string", "pattern": _ADVICE_PATTERN, "maxLength": text["maxLength"],
            }},
        }
        if type(text["maxLength"]) is not int or text["maxLength"] not in (500, 2000) or not _same_schema(native, expected):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("AGY requires the closed Story advice schema.") from None
    text["pattern"] = _NATIVE_PATTERN
    return native


def _same_schema(actual: object, expected: dict[str, object]) -> bool:
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


async def _read_event(stream: asyncio.StreamReader) -> dict[str, object] | None:
    try:
        line = await stream.readline()
        if not line:
            return None
        event = decode_evidence_line(line, _MAX_LINE)
        canonical_provider_json(event)
        return event
    except (ValueError, TypeError, RecursionError):
        raise AdvisoryProviderEvidenceError("AGY returned invalid stream evidence.") from None


def _require_startup(
    event: dict[str, object] | None, *, cwd: Path, model: str, effort: str, agent: str,
) -> str:
    if not event or event.get("event") != "init" or type(event.get("init")) is not dict:
        raise AdvisoryProviderUnavailable("AGY startup could not confirm the isolated advice session. Check AGY sign-in in the dedicated Story home.")
    start = event["init"]
    thread = event.get("conversation_id")
    if (start.get("model") != model or start.get("agent") != agent or start.get("cwd") != str(cwd)
            or type(thread) is not str or SAFE_CONVERSATION_ID.fullmatch(thread) is None
            or start.get("effort", effort) != effort):
        raise AdvisoryProviderUnavailable("AGY did not confirm the requested advice configuration.", reason="model")
    if start.get("tools") != ["finish"] or start.get("permission_mode") != "strict":
        raise AdvisoryProviderUnavailable("AGY did not confirm a finish-only session.", reason="finish_only")
    return thread


async def _read_result(
    stream: asyncio.StreamReader, thread: str, schema: dict[str, object],
    *, on_accepted: Callable[[], None] | None = None,
) -> dict[str, object]:
    for _ in range(_MAX_EVENTS):
        event = await _read_event(stream)
        if event is None:
            break
        kind = event.get("event")
        payload = event.get(kind) if type(kind) is str else None
        if type(payload) is not dict or payload.get("conversation_id") != thread:
            break
        if kind == "step_update":
            tool = payload.get("tool_info")
            if (payload.get("subagent_info") is not None or payload.get("tool_name", "finish") != "finish"
                    or (tool is not None and (type(tool) is not dict or tool.get("name") != "finish"
                                             or payload.get("tool_name") != "finish"))
                    or (payload.get("step_type") == "tool" and payload.get("tool_name") != "finish")):
                raise AdvisoryProviderEvidenceError("AGY reported an unexpected tool or subagent.")
            if (on_accepted is not None and payload.get("step_type") == "agent_response"
                    and payload.get("state") in ("ACTIVE", "DONE")
                    and type(payload.get("step_index")) is int and payload["step_index"] > 0):
                on_accepted()
                on_accepted = None
            continue
        if (kind == "result" and payload.get("status") == "ERROR"
                and type(payload.get("error")) is str and payload["error"] and await _read_event(stream) is None):
            raise AdvisoryProviderRejected("AGY reported an error for the current advice request.")
        if (kind == "result" and payload.get("status") == "SUCCESS" and not payload.get("error")
                and type(payload.get("num_turns")) is int and payload["num_turns"] == 1
                and _same_schema(payload.get("json_schema"), schema)
                and type(payload.get("structured_output")) is dict and await _read_event(stream) is None):
            return payload["structured_output"]
        break
    raise AdvisoryProviderEvidenceError("AGY did not return one current result with the exact submitted advice schema.")


async def _native_timeout(stream: asyncio.StreamReader) -> bool:
    diagnostics = bytearray()
    while chunk := await stream.read(4096):
        diagnostics.extend(chunk)
        if len(diagnostics) > _MAX_LINE:
            raise AdvisoryProviderEvidenceError("AGY diagnostics exceeded the observation limit.")
    return _NATIVE_PARTIAL_TIMEOUT.search(diagnostics) is not None


@asynccontextmanager
async def _deadline(seconds: float) -> AsyncIterator[None]:
    deadline = asyncio.timeout(seconds)
    try:
        async with deadline:
            yield
    except TimeoutError as error:
        if deadline.expired():
            raise AdvisoryResponseTimeout(seconds) from error
        raise


async def run_antigravity_advice(
    invocation: NativeReadInvocation, *, executable: Path, model: str | None, effort: str | None,
    timeout_seconds: float, instructions: str, user_request: str, output_schema: Mapping[str, object],
    observer: ExchangeObserver | None = None,
) -> AntigravityAdviceResult:
    """Check the isolated startup, send one turn, and bind its reply to AGY's trace."""
    if invocation.source_proofs or invocation.is_virtual:
        raise ValueError("AGY advice cannot receive source access.")
    if not model or not effort or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise AdvisoryProviderUnavailable("Select an AGY model and its supported reasoning level.", reason="model")
    schema = _render_schema(output_schema)
    prompt = instructions + "\n\n" + user_request
    message = canonical_provider_json({"event": "user", "message": {"content": prompt}}) + b"\n"
    with invocation, isolated_session(executable, model, effort, schema, timeout_seconds) as session:
        baseline = native_recovery_baseline(session, session.native_state, None)
        if baseline is None:
            raise AdvisoryProviderUnavailable("AGY advice cannot verify a fresh private trace.")
        async with _deadline(timeout_seconds):
            try:
                process = await asyncio.create_subprocess_exec(
                    *session.command, cwd=session.cwd, env=session.environment, limit=_MAX_LINE,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except OSError:
                raise AdvisoryProviderUnavailable("The isolated AGY process could not start.") from None
            assert process.stdin is not None and process.stdout is not None and process.stderr is not None
            native_timeout = asyncio.create_task(_native_timeout(process.stderr))
            try:
                start = await _read_event(process.stdout)
                thread = _require_startup(start, cwd=session.cwd, model=model, effort=effort, agent=session.agent)
                accepted = False

                def record_acceptance() -> None:
                    nonlocal accepted
                    if not accepted:
                        accepted = True
                        mark_request_accepted()
                        observe_exchange(observer, "turn_started", {"thread_id": thread, "turn_number": 1})

                observe_exchange(observer, "turn_submit_attempt", {"thread_id": thread, "call_id": invocation.call_id})
                process.stdin.write(message)
                await process.stdin.drain()
                observe_exchange(observer, "prompt", {
                    "text": prompt, "schema": schema, "thread_id": thread, "call_id": invocation.call_id,
                    "provider": "antigravity", "model": model, "effort": effort, "reused_thread": False,
                    "reported_model": start["init"].get("model"), "reported_effort": start["init"].get("effort"),
                })
                process.stdin.close()
                try:
                    response = await _read_result(process.stdout, thread, schema, on_accepted=record_acceptance)
                except (AdvisoryProviderEvidenceError, AdvisoryProviderRejected):
                    await stop_process(process)
                    if await native_timeout:
                        raise AdvisoryResponseTimeout(timeout_seconds) from None
                    raise
                partial_timeout = await native_timeout
                if await process.wait() != 0 or diagnose_value(response, output_schema) or not has_current_finish(
                    session, session.native_state, baseline, thread, prompt, response, "", strict_unicode=True,
                ):
                    if partial_timeout:
                        raise AdvisoryResponseTimeout(timeout_seconds)
                    raise AdvisoryProviderEvidenceError("AGY advice could not verify the current completion and response.")
            finally:
                await stop_process(process)
                native_timeout.cancel()
                await asyncio.gather(native_timeout, return_exceptions=True)
        record_acceptance()
        observe_exchange(observer, "raw_response", {"text": canonical_provider_json(response).decode("utf-8"), "schema": schema})
        invocation._record_native_outcome(success=True)
    return AntigravityAdviceResult(response)
