"""Plot transport over the existing isolated native Codex boundary."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import asdict
from pathlib import Path
from threading import Event, RLock, Thread
from typing import Any

from ..advisory_native_read import (
    CodexNativeAdviceResult,
    CodexNativeAdviceThread,
    NativeReadInvocation,
    NativeVirtualSnapshot,
    run_codex_native_advice,
)
from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES
from ._plot import OutlinePhase, OutlineRequest, OutlineUnavailable, plot_instructions, plot_session_instructions
from ._references import OutlineDeliveredRange, OutlineProviderResult

_Observer = Callable[[str, dict[str, object]], None]
_MAX_PRIOR_DELIVERIES = 256
_WORKER_CLEANUP_SECONDS = 10
_PLOT_READ_INSTRUCTIONS = (
    "Each story-read result must reach the model as a complete, separate tool output item. "
    "In the native exec tool, use the actual approved IDs and inclusive range with this pattern: "
    'const results = await Promise.allSettled([tools.exec_command({cmd:"./story-read READ_ID SOURCE_ID START END",'
    "max_output_tokens:12000})]); results.forEach(text); "
    "Do not concatenate or summarize returned frames. For outline/rules, read at most ten "
    "consecutive lines per read and use a separate exec call for each potentially large result. "
    "Use smaller consecutive intervals for other large sources. If output is clipped, use a new "
    "read ID with a smaller interval. Continue until all required intervals have been delivered."
)


def _capture(request: OutlineRequest, observer: _Observer | None) -> NativeReadInvocation:
    return NativeReadInvocation.capture_virtual(
        tuple(NativeVirtualSnapshot(
            reference.path, reference.text.encode("utf-8"), reference.start_line, reference.end_line,
        ) for reference in request.references),
        max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES, observer=observer,
    )


def _current_delivery(
    invocation: NativeReadInvocation, result: CodexNativeAdviceResult,
) -> tuple[OutlineDeliveredRange, ...]:
    delivered = []
    for receipt in result.receipts:
        span = receipt.line_range
        versions = {proof.source_sha256 for proof in invocation.source_proofs
                    if proof.source.reference.path == receipt.path}
        if receipt.call_id == invocation.call_id and versions and receipt.source_sha256 not in versions:
            raise OutlineUnavailable("Plot returned evidence from a different reference version.")
        if receipt.call_id != invocation.call_id or not any(
            proof.source.reference.path == receipt.path and proof.source_sha256 == receipt.source_sha256
            and (span is None and proof.line_range is None or (
                span is not None and proof.line_range is not None
                and proof.line_range.start <= span.start <= span.end <= proof.line_range.end
            )) for proof in invocation.source_proofs
        ):
            raise OutlineUnavailable("Plot returned evidence outside the current reference scope.")
        if span is not None:
            delivered.append(OutlineDeliveredRange(
                receipt.path, receipt.source_sha256, span.start, span.end, receipt.call_id,
            ))
    return tuple(delivered)


def _prior_delivery(
    invocation: NativeReadInvocation, ledger: tuple[OutlineDeliveredRange, ...],
) -> tuple[OutlineDeliveredRange, ...]:
    """Reauthorize exactly the overlap of the current manifest and proven past delivery."""
    result = []
    for proof in invocation.source_proofs:
        span = proof.line_range
        if span is None:
            continue
        matching = sorted(
            (row for row in ledger
             if row.path == proof.source.reference.path and row.sha256 == proof.source_sha256),
            key=lambda row: (row.start_line, -row.end_line),
        )
        next_line = span.start
        for row in matching:
            start = max(next_line, row.start_line)
            end = min(span.end, row.end_line)
            if start <= end:
                result.append(OutlineDeliveredRange(row.path, row.sha256, start, end, row.call_id, prior=True))
                next_line = end + 1
    return tuple(dict.fromkeys(result))


def _remember(
    current: tuple[OutlineDeliveredRange, ...], old: tuple[OutlineDeliveredRange, ...],
) -> tuple[OutlineDeliveredRange, ...]:
    # Recent exact ranges win. The ledger carries no source characters.
    by_range: dict[tuple[str, str, int, int], OutlineDeliveredRange] = {}
    for row in (*current, *old):
        by_range.setdefault((row.path, row.sha256, row.start_line, row.end_line), row)
    return tuple(by_range.values())[:_MAX_PRIOR_DELIVERIES]


def _session_instructions() -> str:
    return (
        plot_session_instructions() + "\n\n"
        "Only use facts from the current request and its current authorized source manifest. "
        "An earlier conversation is working context, not authority to use obsolete decisions "
        "or sources outside this request. Previously delivered ranges are allowed only if listed "
        "as previously_delivered for this turn; read missing necessary ranges using the native "
        "story-read command. Read commands can access only the current logical snapshot.\n\n"
        + _PLOT_READ_INSTRUCTIONS
    )


class _CallerObserver:
    """Serialize worker observations on the caller's recorder-owning event loop."""

    def __init__(self, observer: _Observer | None) -> None:
        self._observer = observer
        self._loop = asyncio.get_running_loop()
        self._guard = RLock()
        self._pending: deque[tuple[str, dict[str, object]]] = deque()

    def offer(self, kind: str, content: dict[str, object]) -> None:
        if self._observer is None:
            return
        with self._guard:
            was_empty = not self._pending
            self._pending.append((kind, content))
        if was_empty:
            self._loop.call_soon_threadsafe(self.drain)

    def drain(self) -> None:
        if self._observer is None:
            return
        while True:
            with self._guard:
                if not self._pending:
                    return
                kind, content = self._pending.popleft()
            try:
                self._observer(kind, content)
            except Exception:
                # Observation may fail independently from native evidence.
                pass


class PlotConversation:
    """Session-owned native connection on a single lazy worker loop."""

    def __init__(self) -> None:
        self._guard = RLock()
        self._lifecycle = RLock()
        self._ready = Event()
        self._worker: Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._active: Future[OutlineProviderResult] | None = None
        self._retiring = False
        self._closed = False
        # Accessed only by the worker loop.
        self._task: asyncio.Task[OutlineProviderResult] | None = None
        self._connection: CodexNativeAdviceThread | None = None
        self._scope: tuple[object, ...] | None = None
        self._ledger: tuple[OutlineDeliveredRange, ...] = ()
        self._last_call: str | None = None

    def _start_worker(self) -> asyncio.AbstractEventLoop:
        if self._worker is None:
            self._ready.clear()
            self._worker = Thread(target=self._run_loop, name="story-plot-native", daemon=True)
            self._worker.start()
            self._ready.wait()
        if self._loop is None or self._loop.is_closed():
            raise OutlineUnavailable("Plot conversation worker is unavailable.")
        return self._loop

    def _run_loop(self) -> None:
        try:
            with asyncio.Runner() as runner:
                self._loop = runner.get_loop()
                self._ready.set()
                self._loop.run_forever()
        finally:
            self._ready.set()

    def _launch(
        self, action: Callable[[], Coroutine[Any, Any, OutlineProviderResult]],
        completion: Future[OutlineProviderResult],
    ) -> None:
        task = asyncio.create_task(action())
        self._task = task

        def finish(settled: asyncio.Task[OutlineProviderResult]) -> None:
            self._task = None
            with self._guard:
                self._active = None
            if settled.cancelled():
                completion.cancel()
            elif (error := settled.exception()) is not None:
                completion.set_exception(error)
            else:
                completion.set_result(settled.result())

        task.add_done_callback(finish)

    async def run(
        self, invocation: NativeReadInvocation, payload: dict[str, object], schema: dict[str, object],
        *, scope: tuple[str, ...], executable: Path, model: str | None, effort: str | None,
        language: str | None, timeout_seconds: float, observer: _Observer | None,
    ) -> OutlineProviderResult:
        caller = _CallerObserver(observer)
        with self._guard:
            if self._closed or self._retiring or self._active is not None:
                raise OutlineUnavailable("Plot conversation is unavailable or already running.")
            loop = self._start_worker()
            completion: Future[OutlineProviderResult] = Future()
            self._active = completion
            loop.call_soon_threadsafe(self._launch, lambda: self._turn(
                invocation, payload, schema, scope=scope, executable=executable,
                model=model, effort=effort, language=language, timeout_seconds=timeout_seconds,
                observer=caller.offer,
            ), completion)
        wrapped = asyncio.wrap_future(completion)
        try:
            return await asyncio.shield(wrapped)
        except asyncio.CancelledError as error:
            # Even a racing success is not admitted after caller cancellation.
            # Retire its connection before allowing another turn to reuse that context.
            try:
                self.invalidate()
            except Exception as cleanup:
                error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
            if not wrapped.cancel() and not wrapped.cancelled():
                wrapped.exception()
            raise
        finally:
            caller.drain()

    async def _turn(
        self, invocation: NativeReadInvocation, payload: dict[str, object], schema: dict[str, object],
        *, scope: tuple[str, ...], executable: Path, model: str | None, effort: str | None,
        language: str | None, timeout_seconds: float, observer: _Observer,
    ) -> OutlineProviderResult:
        try:
            profile = (*scope, executable.resolve(strict=True), model, effort, language)
            if self._connection is None or not self._connection.is_open or profile != self._scope:
                await self._close_native()
                self._connection = CodexNativeAdviceThread(virtual_sources_only=True)
                self._scope = profile
            prior = _prior_delivery(invocation, self._ledger)
            if self._last_call is not None:
                payload = {**payload, "previous_plot_call_id": self._last_call}
            if prior:
                payload = {**payload, "previously_delivered": [asdict(row) for row in prior]}

            def observe(kind: str, content: dict[str, object]) -> None:
                observer(kind, content)
                if kind == "prompt":
                    for row in prior:
                        observer("source_reused", {
                            "kind": "virtual_outline", "path": row.path, "sha256": row.sha256,
                            "line_range": [row.start_line, row.end_line],
                            "previous_call_id": row.call_id, "call_id": invocation.call_id,
                        })

            result = await self._connection.run(
                invocation, executable=executable, model=model, effort=effort,
                timeout_seconds=timeout_seconds, instructions=_session_instructions(),
                user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                output_schema=schema, observer=observe, whole_review=payload["purpose"] == OutlinePhase.REVIEW,
            )
            current = _current_delivery(invocation, result)
        except BaseException as error:
            try:
                await self._close_native()
            except (Exception, asyncio.CancelledError) as cleanup:
                error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
            raise
        self._ledger = _remember(current, self._ledger)
        self._last_call = invocation.call_id
        return OutlineProviderResult(result.response, (*current, *prior))

    async def _close_native(self) -> None:
        connection, self._connection = self._connection, None
        self._scope = None
        self._ledger = ()
        self._last_call = None
        if connection is not None:
            await connection.aclose()

    async def _cancel_and_close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self._close_native()

    def _retire(self, *, closing: bool) -> None:
        with self._lifecycle:
            with self._guard:
                if self._closed:
                    return
                self._closed = closing
                self._retiring = True
                loop, worker = self._loop, self._worker
            retire_worker = closing
            try:
                if loop is not None and not loop.is_closed():
                    cleanup = asyncio.run_coroutine_threadsafe(self._cancel_and_close(), loop)
                    try:
                        cleanup.result(timeout=_WORKER_CLEANUP_SECONDS)
                    except TimeoutError:
                        # An unsettled context cannot admit any later request.
                        cleanup.cancel()
                        retire_worker = True
                        raise OutlineUnavailable("Plot conversation cleanup timed out.") from None
            finally:
                if retire_worker and worker is not None:
                    if loop is not None and not loop.is_closed():
                        loop.call_soon_threadsafe(loop.stop)
                    worker.join(timeout=_WORKER_CLEANUP_SECONDS)
                with self._guard:
                    if retire_worker:
                        self._closed = True
                        self._worker = None
                        self._loop = None
                    self._retiring = False

    def invalidate(self) -> None:
        """Drop a superseded or uncertain native context, preserving the session worker."""
        self._retire(closing=False)

    def close(self) -> None:
        """Retire native context and worker on Story Session detachment."""
        self._retire(closing=True)


async def run_plot_outline(
    request: OutlineRequest,
    *,
    provider: str,
    executable: Path | None,
    model: str | None,
    effort: str | None,
    language: str | None,
    timeout_seconds: float,
    observer: _Observer | None = None,
    conversation: PlotConversation | None = None,
    scope: tuple[str, ...] = (),
) -> OutlineProviderResult:
    """Use the configured Plot profile and the current immutable request sources only."""
    if provider != "codex" or executable is None:
        if conversation is not None:
            conversation.invalidate()
        raise OutlineUnavailable("Plot outline help requires an available Codex profile.")
    try:
        invocation = _capture(request, observer)
    except BaseException as error:
        if conversation is not None:
            try:
                conversation.invalidate()
            except Exception as cleanup:
                error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
        raise
    payload = {**request.payload, "purpose": request.phase}
    if language is not None:
        payload["response_language"] = language
    if conversation is not None and scope:
        return await conversation.run(
            invocation, payload, request.output_schema, scope=scope,
            executable=executable, model=model, effort=effort, language=language,
            timeout_seconds=timeout_seconds, observer=observer,
        )
    # A caller outside a session with no stable work identity uses a fresh turn.
    if conversation is not None:
        conversation.invalidate()
    result = await run_codex_native_advice(
        invocation, executable=executable, model=model, effort=effort,
        timeout_seconds=timeout_seconds, instructions=plot_instructions(request.phase) + "\n\n" + _PLOT_READ_INSTRUCTIONS,
        user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        output_schema=request.output_schema, observer=observer, whole_review=request.phase == OutlinePhase.REVIEW,
    )
    return OutlineProviderResult(result.response, _current_delivery(invocation, result))
