"""Run isolated Codex advice with virtual executors and native output witnesses."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import current_thread

from ..errors import AdvisoryResponseTimeout, AdvisoryReviewSchemaError
from ..provider_process import stop_process
from ..structured_output_validation import diagnose_value
from ..writing_request_progress import mark_request_accepted
from ._codex_executor import CodexReadExecutor
from ._codex_witness import CodexTurnWitness, object_id
from ._observation import ExchangeObserver, observe_exchange, observe_response_usage
from ._invocation import READ_IDS, NativeReadInvocation, NativeReadReceipt
from ._snapshot import NativeReadSourceProof
from ._wire import decode_evidence_line

_APP_SERVER_IDENTITY = re.compile(r"story_advisory/\S+(?: |$)")
_MAX_RPC_BYTES = 1024 * 1024
_MAX_STREAM_BYTES = 8 * 1024 * 1024
_MAX_EVENTS = 4096
_MAX_REVIEW_MESSAGE_DELTAS = 32768
_REVIEW_HISTORY_CHUNK = 1024
_ENVIRONMENT_ID = "story-advisory"
_CONFIG_FLAGS = (
    "--disable", "concurrent_reasoning_summaries",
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


class CodexNativeReviewSchemaError(AdvisoryReviewSchemaError):
    """Keep a rejected whole-review candidate available for domain diagnostics."""

    def __init__(self, candidate: object) -> None:
        super().__init__(candidate, "Codex advisory response violates its schema")


class _ReviewResponseObserver:
    """Preserve whole-review response text without a History entry per token."""

    def __init__(self, observer: ExchangeObserver) -> None:
        self._observer = observer
        self._item_id: str | None = None
        self._text = ""

    def __call__(self, kind: str, content: dict[str, object]) -> None:
        item_id, delta = content.get("item_id"), content.get("text")
        if (kind != "agent_message_delta" or type(item_id) is not str
                or type(delta) is not str or content.get("partial") is not True):
            self.flush()
            observe_exchange(self._observer, kind, content)
            return
        if self._item_id != item_id:
            self.flush()
            self._item_id = item_id
        text = self._text + delta
        boundary = len(text) // _REVIEW_HISTORY_CHUNK * _REVIEW_HISTORY_CHUNK
        for start in range(0, boundary, _REVIEW_HISTORY_CHUNK):
            self._emit(text[start:start + _REVIEW_HISTORY_CHUNK])
        self._text = text[boundary:]
        if boundary and not self._text:
            self._item_id = None

    def _emit(self, text: str) -> None:
        observe_exchange(self._observer, "agent_message_delta", {
            "item_id": self._item_id, "text": text, "partial": True,
        })

    def flush(self) -> None:
        if self._item_id is not None:
            self._emit(self._text)
            self._item_id = None
            self._text = ""


@contextmanager
def _review_observation(
    invocation: NativeReadInvocation, observer: ExchangeObserver | None, whole_review: bool,
) -> Iterator[ExchangeObserver | None]:
    if type(whole_review) is not bool or (whole_review and not invocation.is_virtual):
        raise ValueError("Whole-review response budget requires a virtual Plot invocation")
    if not whole_review or observer is None:
        yield observer
        return
    buffered = _ReviewResponseObserver(observer)
    try:
        yield buffered
    finally:
        buffered.flush()


@asynccontextmanager
async def _response_deadline(timeout_seconds: float) -> AsyncIterator[None]:
    """Translate only cancellation converted by our response deadline."""
    deadline = asyncio.timeout(timeout_seconds)
    cancellation = None
    try:
        async with deadline:
            try:
                yield
            except asyncio.CancelledError as error:
                cancellation = error
                raise
    except TimeoutError as error:
        if deadline.expired() and cancellation is not None and error.__cause__ is cancellation:
            raise AdvisoryResponseTimeout(timeout_seconds) from error
        raise
    if deadline.expired():
        # A consumer that suppressed deadline cancellation must not publish a late result.
        raise AdvisoryResponseTimeout(timeout_seconds)


async def run_codex_native_advice(
    invocation: NativeReadInvocation,
    *,
    executable: Path,
    user_request: str,
    instructions: str,
    output_schema: Mapping[str, object],
    model: str | None,
    timeout_seconds: float,
    on_submit: Callable[[], None] | None = None,
    effort: str | None = None,
    observer: ExchangeObserver | None = None,
    whole_review: bool = False,
) -> CodexNativeAdviceResult:
    """Run a fresh host-controlled app-server process/turn on the verified platform."""
    launched = _validate_launch(executable, timeout_seconds)
    with (
        invocation,
        _review_observation(invocation, observer, whole_review) as observer,
        TemporaryDirectory(prefix="story-codex-advice-", dir="/private/tmp") as process_directory,
    ):
        invocation._bind_stream()
        executor = CodexReadExecutor(invocation, observer=observer)
        # Acquire under the response deadline, but release only after it has exited.
        cleanup = AsyncExitStack()
        try:
            async with _response_deadline(timeout_seconds):
                endpoint = await cleanup.enter_async_context(executor.listen())
                process = await _launch(launched, process_directory)
                cleanup.push_async_callback(stop_process, process)
                connection = _AppServer(process)
                thread_id = await connection.open(executor, endpoint, instructions, model, observer=observer)
                reply = await connection.turn(
                    thread_id, _prompt(user_request, invocation), output_schema, invocation, executor,
                    on_submit=on_submit, effort=effort, observer=observer, whole_review=whole_review,
                )
            async with asyncio.timeout(3):
                await connection.close_input()
                if await process.wait() != 0:
                    raise RuntimeError("Codex advisory process did not close successfully")
        except BaseException as error:
            try:
                await cleanup.aclose()
            except (Exception, asyncio.CancelledError) as cleanup_error:
                error.add_note(f"Codex advisory process cleanup failed: {type(cleanup_error).__name__}")
            raise
        else:
            await cleanup.aclose()
        invocation._record_native_outcome(success=True)
    return CodexNativeAdviceResult(reply, invocation.receipts)


class CodexNativeAdviceThread:
    """Own one live, ephemeral Codex thread bound to its creating caller and source scope."""

    def __init__(self, *, virtual_sources_only: bool = False) -> None:
        if type(virtual_sources_only) is not bool:
            raise TypeError("native thread source policy must be Boolean")
        self._virtual_sources_only = virtual_sources_only
        self._owner_thread = current_thread()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._active = False
        self._closed = False
        self._directory: TemporaryDirectory | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._transport: asyncio.SubprocessTransport | None = None
        self._connection: _AppServer | None = None
        self._executor: CodexReadExecutor | None = None
        self._thread_id: str | None = None
        self._launch_profile: tuple[Path, str, str | None, str | None] | None = None
        self._previous_sources: tuple[NativeReadSourceProof, ...] | None = None

    @property
    def is_open(self) -> bool:
        """Report a verified native thread whose process still accepts turns."""
        return (
            not self._closed and self._thread_id is not None
            and self._process is not None and self._process.returncode is None
        )

    async def run(
        self,
        invocation: NativeReadInvocation,
        *,
        executable: Path,
        user_request: str,
        instructions: str,
        output_schema: Mapping[str, object],
        model: str | None,
        timeout_seconds: float,
        on_submit: Callable[[], None] | None = None,
        effort: str | None = None,
        observer: ExchangeObserver | None = None,
        whole_review: bool = False,
    ) -> CodexNativeAdviceResult:
        """Run one turn, registering only this invocation's executor before native submission."""
        self._require_owner()
        if self._closed or self._active:
            raise RuntimeError("Codex advisory thread is unavailable")
        self._active = True
        try:
            if invocation.read_ids[0] in READ_IDS:
                raise ValueError("Codex continuation requires turn-scoped advisory IDs")
            if invocation.is_virtual != self._virtual_sources_only:
                raise ValueError("Codex continuation source policy changed")
            launched = _validate_launch(executable, timeout_seconds)
            profile = (launched, instructions, model, effort)
            if self._launch_profile is not None and (
                profile != self._launch_profile or (
                    not self._virtual_sources_only and not self._same_sources(invocation.source_proofs)
                )
            ):
                raise RuntimeError("Codex advisory thread scope changed")
            with invocation, _review_observation(invocation, observer, whole_review) as observer:
                invocation._bind_stream()
                executor = CodexReadExecutor(invocation, observer=observer)
                self._executor = executor
                cleanup = AsyncExitStack()
                try:
                    async with _response_deadline(timeout_seconds):
                        endpoint = await cleanup.enter_async_context(executor.listen())
                        reused_thread = self._connection is not None
                        connection, thread_id = await self._open_turn(executor, endpoint, profile, observer=observer)
                        self._require_open()
                        if reused_thread:
                            observe_exchange(observer, "instructions", {
                                "text": instructions + "\n\n" + _READ_INSTRUCTIONS,
                                "thread_id": thread_id, "inherited": True,
                            })
                        reply = await connection.turn(
                            thread_id, _prompt(user_request, invocation), output_schema, invocation, executor,
                            use_current_environment=True, on_submit=on_submit, effort=effort,
                            observer=observer, reused_thread=reused_thread, whole_review=whole_review,
                        )
                except BaseException as error:
                    try:
                        await cleanup.aclose()
                    except (Exception, asyncio.CancelledError) as cleanup_error:
                        error.add_note(f"Codex advisory executor cleanup failed: {type(cleanup_error).__name__}")
                    raise
                else:
                    await cleanup.aclose()
                self._require_open()
                self._previous_sources = invocation.source_proofs
                invocation._record_native_outcome(success=True)
            return CodexNativeAdviceResult(reply, invocation.receipts)
        except BaseException as error:
            try:
                await self.aclose()
            except (Exception, asyncio.CancelledError) as cleanup:
                error.add_note(f"Codex advisory thread cleanup failed: {type(cleanup).__name__}")
            raise
        finally:
            self._executor = None
            self._active = False

    async def _open_turn(
        self, executor: CodexReadExecutor, endpoint: tuple[str, str], profile: tuple[Path, str, str | None, str | None],
        *, observer: ExchangeObserver | None = None,
    ) -> tuple[_AppServer, str]:
        if self._connection is not None and self._thread_id is not None:
            if not self.is_open:
                raise RuntimeError("Codex advisory process is unavailable")
            self._connection.reset_event_budget()
            await self._connection.rebind(self._thread_id, executor, endpoint, observer=observer)
            return self._connection, self._thread_id
        executable, instructions, model, _ = profile
        self._directory = TemporaryDirectory(prefix="story-codex-advice-", dir="/private/tmp")
        self._process, self._transport = await _launch_thread_process(executable, self._directory.name)
        if self._closed:
            raise RuntimeError("Codex advisory thread was closed")
        connection = _AppServer(self._process)
        thread_id = await connection.open(executor, endpoint, instructions, model, observer=observer)
        self._connection = connection
        self._thread_id = thread_id
        self._launch_profile = profile
        return connection, thread_id

    def _same_sources(self, current: tuple[NativeReadSourceProof, ...]) -> bool:
        previous = self._previous_sources
        if previous is None or len(previous) != len(current):
            return False
        return all(
            old.source.reference == new.source.reference
            and old.source_sha256 == new.source_sha256
            and old.line_range == new.line_range
            for old, new in zip(previous, current, strict=True)
        )

    def abort(self) -> None:
        """Invalidate the thread and terminate its process when the owner cannot await."""
        if current_thread() is not self._owner_thread:
            raise RuntimeError("Codex advisory thread belongs to another caller")
        self._closed = True
        if self._executor is not None:
            self._executor.revoke()
        try:
            if self._transport is not None:
                self._transport.close()
                self._transport = None
        finally:
            if self._directory is not None:
                self._directory.cleanup()
                self._directory = None

    async def aclose(self) -> None:
        """Invalidate the thread and await bounded cleanup on its owning event loop."""
        self._require_owner()
        self.abort()
        process = self._process
        if process is not None:
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except TimeoutError:
                pass
        self._process = None
        self._connection = None
        self._thread_id = None
        self._previous_sources = None
        self._launch_profile = None

    def _require_open(self) -> None:
        if not self.is_open:
            raise RuntimeError("Codex advisory thread is no longer available")

    def _require_owner(self) -> None:
        loop = asyncio.get_running_loop()
        if current_thread() is not self._owner_thread or (self._loop is not None and self._loop is not loop):
            raise RuntimeError("Codex advisory thread belongs to another caller")
        self._loop = loop


def _validate_launch(executable: Path, timeout_seconds: float) -> Path:
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Codex native advisory requires a finite positive timeout")
    if sys.platform != "darwin" or not executable.is_absolute():
        raise RuntimeError("Codex native advisory launch is unavailable on this host")
    launched = executable.resolve(strict=True)
    if not launched.is_file():
        raise RuntimeError("Codex native advisory executable is unavailable")
    return launched


def _advisory_environment() -> dict[str, str]:
    environment = os.environ.copy()
    # Let app-server identify itself using Story's initialize clientInfo.
    environment.pop("CODEX_INTERNAL_ORIGINATOR_OVERRIDE", None)
    return environment


async def _launch(executable: Path, directory: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        str(executable), "app-server", *_CONFIG_FLAGS,
        cwd=directory, env=_advisory_environment(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=_MAX_RPC_BYTES,
    )


async def _launch_thread_process(
    executable: Path, directory: str,
) -> tuple[asyncio.subprocess.Process, asyncio.SubprocessTransport]:
    # Keep the public transport so synchronous attachment teardown also closes its pipes.
    loop = asyncio.get_running_loop()

    def make_protocol() -> asyncio.subprocess.SubprocessStreamProtocol:
        return asyncio.subprocess.SubprocessStreamProtocol(limit=_MAX_RPC_BYTES, loop=loop)

    transport, protocol = await loop.subprocess_exec(
        make_protocol, str(executable), "app-server", *_CONFIG_FLAGS,
        cwd=directory, env=_advisory_environment(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return asyncio.subprocess.Process(transport, protocol, loop), transport


def _prompt(user_request: str, invocation: NativeReadInvocation) -> str:
    read_ids: object = invocation.read_ids
    if invocation.is_virtual:
        read_ids = {
            "pattern": f"rNN_{invocation.call_id}",
            "ordinal_range": f"01-{len(invocation.read_ids):02d}",
            "usage": "Replace NN with an unused two-digit ordinal in the indicated range.",
        }
    return json.dumps(
        {
            "user_request": user_request,
            "approved_sources": [source.describe() for source in invocation.approved_sources],
            "read_ids": read_ids,
        },
        ensure_ascii=False, separators=(",", ":"),
    )


class _AppServer:
    """Own one bounded stdio connection to the trusted native provider process."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("Codex native advisory protocol transport is unavailable")
        self._input = process.stdin
        self._output = process.stdout
        self._received_bytes = 0
        self._received_events = 0
        self._received_review_deltas = 0
        self._sequence = 0
        self._model: str | None = None
        # At most one surviving observation per configuration field. Reused
        # turns can identify the original source without replaying old reroutes.
        self._configuration: list[dict[str, object]] = []

    async def open(
        self, executor: CodexReadExecutor, endpoint: tuple[str, str], instructions: str, model: str | None,
        *, observer: ExchangeObserver | None = None,
    ) -> str:
        initialized = await self._request("initialize", {
            "clientInfo": {"name": "story_advisory", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True},
        })
        user_agent = initialized.get("userAgent")
        if (
            type(user_agent) is not str
            or _APP_SERVER_IDENTITY.match(user_agent) is None
            or initialized.get("platformOs") != "macos"
        ):
            raise RuntimeError("Unsupported Codex native advisory protocol")
        await self._send({"method": "initialized"})
        configuration = await self._request("config/read", {"includeLayers": False})
        overrides = _isolation_overrides(configuration)
        await self._register_environment(endpoint)
        params: dict[str, object] = {
            "cwd": executor.cwd,
            "environments": [_environment(executor)],
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "ephemeral": True,
            "experimentalRawEvents": True,
            "developerInstructions": instructions + "\n\n" + _READ_INSTRUCTIONS,
            "config": overrides,
        }
        if model is not None:
            params["model"] = model
        instructions_observed = False

        def observe_instructions() -> None:
            nonlocal instructions_observed
            instructions_observed = True
            observe_exchange(observer, "instructions", {
                "text": params["developerInstructions"], "inherited": False,
            })

        pending: list[dict[str, object]] = []
        opened = await self._request(
            "thread/start", params,
            after_write=observe_instructions,
            on_notification=pending.append,
        )
        try:
            observed_thread_id = object_id(opened.get("thread"))
        except RuntimeError:
            observed_thread_id = None
        if observed_thread_id is not None:
            self._configuration.clear()
            for event in pending:
                self._observe_execution_notification(event, observed_thread_id, observer)
            self._observe_configuration(opened, "thread/start", observed_thread_id, observer)
        if opened.get("cwd") != executor.cwd or opened.get("approvalPolicy") != "never":
            raise RuntimeError("Codex native advisory thread did not adopt its approved environment")
        thread_id = object_id(opened.get("thread"))
        if not instructions_observed:
            observe_instructions()
        executor.bind_thread(thread_id)
        await self._check_mcp(thread_id, observer=observer)
        self._model = model
        return thread_id

    async def rebind(
        self, thread_id: str, executor: CodexReadExecutor, endpoint: tuple[str, str],
        *, observer: ExchangeObserver | None = None,
    ) -> None:
        for configuration in self._configuration:
            if configuration["thread_id"] == thread_id:
                observe_exchange(observer, "thread_configuration", {**configuration, "inherited": True})
        await self._register_environment(
            endpoint, on_notification=lambda event: self._observe_execution_notification(event, thread_id, observer),
        )
        executor.bind_thread(thread_id)
        await self._check_mcp(thread_id, observer=observer)

    def _observe_configuration(
        self, settings: dict[str, object], source: str, thread_id: str, observer: ExchangeObserver | None,
    ) -> None:
        fields: dict[str, object] = {}
        for native_key, key in (
            ("model", "model"), ("modelProvider", "model_provider"),
            ("reasoningEffort" if source == "thread/start" else "effort", "effort"),
        ):
            value = settings.get(native_key)
            if type(value) is str and value:
                fields[key] = value
            elif key == "effort" and native_key in settings and value is None:
                fields[key] = None
        if not fields:
            return
        content = {"source": source, "thread_id": thread_id, **fields}
        # Retain known fields and their own source if a subsequent notification
        # omits them. New observations themselves are always recorded in full.
        previous = [{key: value for key, value in item.items() if key not in fields}
                    for item in self._configuration]
        self._configuration = [item for item in previous if any(
            key in item for key in ("model", "model_provider", "effort")
        )] + [content]
        observe_exchange(observer, "thread_configuration", content)

    def _observe_execution_notification(
        self, event: dict[str, object], thread_id: str, observer: ExchangeObserver | None,
        *, turn_id: str | None = None,
    ) -> None:
        if "id" in event:
            return
        method, params = event.get("method"), event.get("params")
        if type(params) is not dict or params.get("threadId") != thread_id:
            return
        if method == "thread/settings/updated":
            settings = params.get("threadSettings")
            if type(settings) is dict:
                self._observe_configuration(settings, method, thread_id, observer)
        elif method == "model/rerouted" and turn_id is not None and params.get("turnId") == turn_id:
            previous, current = params.get("fromModel"), params.get("toModel")
            if type(previous) is str and previous and type(current) is str and current:
                content = {"source": method, "thread_id": thread_id, "turn_id": turn_id,
                           "from_model": previous, "to_model": current}
                reason = params.get("reason")
                if type(reason) is str:
                    content["reason"] = reason
                observe_exchange(observer, "model_rerouted", content)

    async def _register_environment(
        self, endpoint: tuple[str, str], *,
        on_notification: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        url, token = endpoint
        await self._request("environment/add", {
            "environmentId": _ENVIRONMENT_ID,
            "execServerUrl": url,
            "authBearerToken": token,
        }, on_notification=on_notification)

    async def _check_mcp(self, thread_id: str, *, observer: ExchangeObserver | None = None) -> None:
        status = await self._request(
            "mcpServerStatus/list", {"threadId": thread_id},
            on_notification=lambda event: self._observe_execution_notification(event, thread_id, observer),
        )
        _require_mcp_disabled(status)

    def reset_event_budget(self) -> None:
        self._received_bytes = 0
        self._received_events = 0
        self._received_review_deltas = 0

    async def turn(
        self, thread_id: str, prompt: str, schema: Mapping[str, object],
        invocation: NativeReadInvocation, executor: CodexReadExecutor, *,
        use_current_environment: bool = False, on_submit: Callable[[], None] | None = None,
        effort: str | None = None, observer: ExchangeObserver | None = None,
        reused_thread: bool = False, whole_review: bool = False,
    ) -> dict[str, object]:
        params: dict[str, object] = {
            "threadId": thread_id,
            "input": [{"type": "text", "text": prompt}],
            "outputSchema": dict(schema),
            "summary": "auto",
        }
        if effort is not None:
            params["effort"] = effort
        if use_current_environment:
            params["environments"] = [_environment(executor)]
        prompt_observed = False

        def observe_prompt() -> None:
            nonlocal prompt_observed
            prompt_observed = True
            observe_exchange(observer, "prompt", {
                "text": prompt, "schema": params["outputSchema"],
                "thread_id": thread_id, "call_id": invocation.call_id,
                "provider": "codex", "model": self._model, "effort": effort,
                "reused_thread": reused_thread,
            })

        stage = "submit"
        try:
            pending: list[dict[str, object]] = []
            turn_id = None
            try:
                started = await self._request(
                    "turn/start", params, before_send=on_submit,
                    before_write=lambda: observe_exchange(observer, "turn_submit_attempt", {
                        "thread_id": thread_id, "call_id": invocation.call_id,
                    }),
                    after_write=observe_prompt, observer=observer, on_notification=pending.append,
                )
                turn_id = object_id(started.get("turn"))
                if not prompt_observed:
                    # The correlated acknowledgement confirms the request was received.
                    observe_prompt()
            finally:
                for event in pending:
                    self._observe_execution_notification(event, thread_id, observer, turn_id=turn_id)
            mark_request_accepted()
            observe_exchange(observer, "turn_started", {"thread_id": thread_id, "turn_id": turn_id})
            witness = CodexTurnWitness(thread_id, turn_id, invocation, executor, observer=observer)
            stage = "receive"
            for event in pending:
                witness.observe_before_acknowledgement(event)
            pending.clear()
            while not witness.done:
                event = await self._receive(
                    observer=observer, thread_id=thread_id, turn_id=turn_id, whole_review=whole_review,
                )
                self._observe_execution_notification(event, thread_id, observer, turn_id=turn_id)
                witness.consume(event)
            stage = "response"
            if witness.answer is None:
                raise RuntimeError("Codex advisory response is missing")
            response = decode_evidence_line(witness.answer.encode("utf-8") + b"\n", _MAX_RPC_BYTES)
            stage = "response_validation"
            if diagnose_value(response, schema):
                if whole_review:
                    raise CodexNativeReviewSchemaError(response)
                raise RuntimeError("Codex advisory response violates its schema")
        except asyncio.CancelledError:
            observe_exchange(observer, "outcome", {"status": "cancelled", "stage": stage})
            raise
        except Exception as error:
            observe_exchange(observer, "outcome", {
                "status": "failed", "stage": stage, "error": type(error).__name__,
            })
            raise
        input_tokens, output_tokens = witness.usage_counters
        observe_response_usage(
            observer, provider="codex", call_id=invocation.call_id, thread_id=thread_id, turn_id=turn_id,
            input_tokens=input_tokens, output_tokens=output_tokens,
        )
        observe_exchange(observer, "outcome", {"status": "completed", "stage": "turn"})
        return response

    async def close_input(self) -> None:
        self._input.close()
        await self._input.wait_closed()

    async def _request(
        self, method: str, params: dict[str, object], *, before_send: Callable[[], None] | None = None,
        before_write: Callable[[], None] | None = None, after_write: Callable[[], None] | None = None,
        observer: ExchangeObserver | None = None,
        on_notification: Callable[[dict[str, object]], None] | None = None,
    ) -> dict[str, object]:
        self._sequence += 1
        sequence = self._sequence
        await self._send(
            {"id": sequence, "method": method, "params": params},
            before_send=before_send, before_write=before_write, after_write=after_write,
        )
        while True:
            event = await self._receive()
            if "id" not in event:
                if on_notification is not None:
                    notification = event.get("method")
                    if notification in ("thread/settings/updated", "model/rerouted") or (
                        method == "turn/start" and notification in (
                            "item/started", "item/completed",
                            "item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded",
                            "rawResponse/completed", "rawResponseItem/completed",
                        )
                    ):
                        on_notification(event)
                continue
            if event.get("id") != sequence or type(event.get("result")) is not dict:
                error = event.get("error")
                if event.get("id") == sequence and type(error) is dict:
                    code = error.get("code")
                    observe_exchange(observer, "outcome", {
                        "status": "failed", "stage": "provider_rpc", "method": method,
                        "code": code if type(code) is int else None,
                    })
                raise RuntimeError(f"Codex advisory protocol could not establish {method}")
            return event["result"]

    async def _send(
        self, event: dict[str, object], *, before_send: Callable[[], None] | None = None,
        before_write: Callable[[], None] | None = None, after_write: Callable[[], None] | None = None,
    ) -> None:
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) >= _MAX_RPC_BYTES:
            raise RuntimeError("Codex advisory protocol request exceeded its limit")
        if before_send is not None:
            before_send()
        if before_write is not None:
            before_write()
        can_observe_handoff = after_write is not None and not self._input.is_closing()
        self._input.write(encoded + b"\n")
        if can_observe_handoff and not self._input.is_closing():
            assert after_write is not None
            after_write()
        await self._input.drain()

    async def _receive(
        self, *, observer: ExchangeObserver | None = None,
        thread_id: str | None = None, turn_id: str | None = None, whole_review: bool = False,
    ) -> dict[str, object]:
        raw = await self._output.readline()
        self._received_bytes += len(raw)
        self._received_events += 1
        if self._received_bytes > _MAX_STREAM_BYTES or (not whole_review and self._received_events > _MAX_EVENTS):
            raise RuntimeError("Codex native advisory event limit exceeded")
        event = decode_evidence_line(raw, _MAX_RPC_BYTES)
        params = event.get("params")
        if (whole_review and event.get("method") == "item/agentMessage/delta"
                and type(params) is dict and params.get("threadId") == thread_id and params.get("turnId") == turn_id
                and type(params.get("itemId")) is str and type(params.get("delta")) is str):
            self._received_events -= 1
            self._received_review_deltas += 1
        if self._received_events > _MAX_EVENTS or self._received_review_deltas > _MAX_REVIEW_MESSAGE_DELTAS:
            raise RuntimeError("Codex native advisory event limit exceeded")
        if event.get("method") in ("thread/compacted", "thread/compaction/started"):
            raise RuntimeError("Codex advisory context was compacted")
        if event.get("method") in (
            "error", "mcpServer/startupStatus/updated", "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
        ):
            params = event.get("params")
            if (event.get("method") == "error" and turn_id is not None and type(params) is dict
                    and params.get("threadId") == thread_id and params.get("turnId") == turn_id):
                observe_exchange(observer, "outcome", {
                    "status": "failed", "stage": "provider_notification", "turn_id": turn_id,
                })
            raise RuntimeError("Codex advisory environment reported an unsupported capability")
        return event


def _environment(executor: CodexReadExecutor) -> dict[str, str]:
    return {"environmentId": _ENVIRONMENT_ID, "cwd": executor.cwd}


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
