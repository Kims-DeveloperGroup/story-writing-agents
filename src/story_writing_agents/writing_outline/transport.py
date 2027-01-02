"""Session-owned Plot transport over the native writing-provider boundary."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable, Coroutine
from concurrent.futures import Future, InvalidStateError
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock, Thread
from typing import Any

from ..advisory_native_read import (
    NativeReadInvocation,
    NativeVirtualSnapshot,
)
from ..advisory_provider import AdvisoryProvider, AdvisoryProviderResult, AdvisoryProviderThread
from ..advisory_provider_selection import resolve_advisory_provider
from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES
from ._plot import OutlinePhase, OutlineRequest, OutlineUnavailable, plot_instructions, plot_session_instructions
from ._references import OutlineDeliveredRange, OutlineProviderResult, text_digest

_Observer = Callable[[str, dict[str, object]], None]
_MAX_PRIOR_DELIVERIES = 256
_WORKER_CLEANUP_SECONDS = 10


def _fail_completion(completion: Future[OutlineProviderResult], error: BaseException) -> None:
    try:
        completion.set_exception(error)
    except InvalidStateError:
        # The caller may have cancelled the wrapped future concurrently.
        pass


def _cancel_worker_task(task: asyncio.Task[OutlineProviderResult]) -> None:
    if not task.done() and not task.cancelling():
        task.cancel()


def _uses_review_response_budget(payload: dict[str, object]) -> bool:
    purpose = payload["purpose"]
    action = payload.get("action")
    return purpose in (OutlinePhase.REVIEW, OutlinePhase.APPLIED_REVIEW) or (
        purpose == OutlinePhase.GUIDE and isinstance(action, dict) and action.get("kind") == "review_items"
    )


def _capture(request: OutlineRequest, observer: _Observer | None) -> NativeReadInvocation:
    return NativeReadInvocation.capture_virtual(
        tuple(NativeVirtualSnapshot(
            reference.path, reference.text.encode("utf-8"), reference.start_line, reference.end_line,
            description=reference.label, index_path=reference.index_path, writer_selected=reference.writer_selected,
        ) for reference in request.references),
        max_output_utf8_bytes=min(10 * 1024, MAX_REFERENCE_UTF8_BYTES), observer=observer,
    )


def _current_delivery(
    invocation: NativeReadInvocation, result: AdvisoryProviderResult, *, evidence: str = "model_delivery",
) -> tuple[OutlineDeliveredRange, ...]:
    delivered = []
    for receipt in result.receipts:
        if receipt.evidence != evidence:
            raise OutlineUnavailable("Plot returned evidence for a different delivery boundary.")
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
        "or sources outside this request. The current document manifest and any version changes govern reuse of earlier information. "
        "Previously delivered ranges are observation only; decide yourself whether retained context is sufficient or you need fresh source reads. "
        "Read commands can access only the current logical snapshot."
    )


@dataclass(frozen=True, slots=True)
class _ReferenceVersion:
    path: str
    sha256: str
    start: int
    end: int | None
    lines: tuple[str, ...]


def _source_manifest(request: OutlineRequest) -> tuple[_ReferenceVersion, ...]:
    # Only hashes of authorized line contents survive on the worker. Never
    # retain the old manuscript or grant access to an unselected line.
    return tuple(_ReferenceVersion(ref.path, ref.sha256, ref.start_line, ref.end_line,
                                   tuple(text_digest(line) for line in ref.authorized_lines()))
                 for ref in request.references)


def _source_changes(
    previous: tuple[_ReferenceVersion, ...], current: tuple[_ReferenceVersion, ...],
) -> list[dict[str, object]]:
    old = {(item.path, item.start, item.end): item for item in previous}
    changes = []
    for item in current:
        earlier = old.get((item.path, item.start, item.end))
        if earlier is not None and earlier.sha256 == item.sha256:
            continue
        row = {"path": item.path, "sha256": item.sha256}
        if earlier is None:
            row["location_status"] = "previous_location_unknown"
        else:
            row["previous_sha256"] = earlier.sha256
            if earlier.lines == item.lines:
                row["location_status"] = "authorized_content_unchanged"
            else:
                # The bounds surround all line changes, including insertions
                # and deletions; unchanged middle lines may be in this window.
                first = 0
                common = min(len(earlier.lines), len(item.lines))
                while first < common and earlier.lines[first] == item.lines[first]:
                    first += 1
                tail = 0
                while tail < common - first and earlier.lines[-1 - tail] == item.lines[-1 - tail]:
                    tail += 1
                row.update(location_status="changed_window", after_line=item.start + first - 1,
                           previous_lines=[item.start + first, item.start + len(earlier.lines) - tail - 1]
                           if first < len(earlier.lines) - tail else None,
                           current_lines=[item.start + first, item.start + len(item.lines) - tail - 1]
                           if first < len(item.lines) - tail else None)
        changes.append(row)
    return changes


def _observed_prior_ranges(prior: tuple[OutlineDeliveredRange, ...]) -> list[dict[str, object]]:
    observed: dict[tuple[str, str], list[list[int]]] = {}
    for row in prior:
        observed.setdefault((row.path, row.sha256), []).append([row.start_line, row.end_line])
    return [{"path": path, "sha256": digest, "ranges": ranges} for (path, digest), ranges in observed.items()]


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
        self._host_owner: object | None = None
        self._host_task: asyncio.Task[Any] | None = None
        self._host_waiters: deque[tuple[object, Future[None], asyncio.Task[Any] | None]] = deque()
        self._retiring = False
        self._stopping = False
        self._closed = False
        # Native connection and ledger are accessed only by the worker loop.
        # The task pointer is also inspected under _guard by stop_admissions.
        self._task: asyncio.Task[OutlineProviderResult] | None = None
        self._stop_cancel_task: asyncio.Task[OutlineProviderResult] | None = None
        self._connection: AdvisoryProviderThread | None = None
        self._scope: tuple[object, ...] | None = None
        self._ledger: tuple[OutlineDeliveredRange, ...] = ()
        self._last_call: str | None = None
        self._last_manifest: tuple[_ReferenceVersion, ...] = ()
        self._last_working_context: dict[str, object] | None = None

    @asynccontextmanager
    async def host_turn(self) -> AsyncIterator[None]:
        """Keep the turn exclusive through host acceptance; reject task reentry."""
        token = object()
        ready: Future[None] = Future()
        task = asyncio.current_task()
        with self._guard:
            if self._closed or self._stopping or (task is not None and self._host_task is task):
                raise OutlineUnavailable("Plot conversation is unavailable or already running.")
            immediate = self._host_owner is None
            if immediate:
                self._host_owner = token
                self._host_task = task
                ready.set_result(None)
            else:
                self._host_waiters.append((token, ready, task))
        try:
            if not immediate:
                await asyncio.wrap_future(ready)
            # A grant can be followed by close before this task resumes.
            with self._guard:
                if self._closed or self._stopping or self._host_owner is not token:
                    raise OutlineUnavailable("Plot conversation is unavailable or already running.")
            yield
        finally:
            self._release_host_turn(token)

    def _release_host_turn(self, token: object) -> None:
        with self._guard:
            if self._host_owner is not token:
                for waiter in self._host_waiters:
                    if waiter[0] is token:
                        self._host_waiters.remove(waiter)
                        waiter[1].cancel()
                        break
                return
            self._host_owner = None
            self._host_task = None
            while self._host_waiters:
                next_token, ready, task = self._host_waiters.popleft()
                if not ready.set_running_or_notify_cancel():
                    continue
                if self._closed or self._stopping:
                    ready.set_exception(OutlineUnavailable("Plot conversation is unavailable or already running."))
                else:
                    self._host_owner = next_token
                    self._host_task = task
                    ready.set_result(None)
                    break

    def _reject_host_waiters(self) -> None:
        # The caller owns _guard; closed sessions cannot admit new work.
        while self._host_waiters:
            _, ready, _ = self._host_waiters.popleft()
            if ready.set_running_or_notify_cancel():
                ready.set_exception(OutlineUnavailable("Plot conversation is unavailable or already running."))

    def stop_admissions(self) -> None:
        """Revoke new host leases and retained turns without waiting for cleanup."""
        with self._guard:
            if self._stopping:
                return
            self._stopping = True
            self._reject_host_waiters()
            pending = self._active if self._task is None else None
            if pending is not None:
                self._active = None
            task, loop = self._task, self._loop
            if task is not None and loop is not None:
                try:
                    loop.call_soon_threadsafe(_cancel_worker_task, task)
                except RuntimeError:
                    # The normal close path still owns worker cleanup.
                    pass
                else:
                    self._stop_cancel_task = task
        if pending is not None:
            _fail_completion(pending, OutlineUnavailable("Plot conversation is unavailable or already running."))

    def require_admissions(self) -> None:
        """Reject a host operation after admission shutdown has begun."""
        with self._guard:
            if self._closed or self._stopping:
                raise OutlineUnavailable("Plot conversation is unavailable or already running.")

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
        try:
            with self._guard:
                if (self._active is not completion or completion.done()
                        or self._closed or self._stopping or self._retiring):
                    if self._active is completion:
                        self._active = None
                    rejected = True
                else:
                    rejected = False
                    coroutine = action()
                    try:
                        task = asyncio.create_task(coroutine)
                    except BaseException:
                        coroutine.close()
                        raise
                    self._task = task
        except BaseException as error:
            with self._guard:
                if self._active is completion:
                    self._active = None
            _fail_completion(completion, error)
            return
        if rejected:
            _fail_completion(completion, OutlineUnavailable("Plot conversation is unavailable or already running."))
            return

        def finish(settled: asyncio.Task[OutlineProviderResult]) -> None:
            with self._guard:
                if self._task is settled:
                    self._task = None
                if self._stop_cancel_task is settled:
                    self._stop_cancel_task = None
                if self._active is completion:
                    self._active = None
            if settled.cancelled():
                completion.cancel()
            else:
                error = settled.exception()
                if error is not None:
                    _fail_completion(completion, error)
                else:
                    try:
                        completion.set_result(settled.result())
                    except InvalidStateError:
                        pass

        task.add_done_callback(finish)

    async def run(
        self, invocation: NativeReadInvocation, payload: dict[str, object], schema: dict[str, object],
        *, scope: tuple[str, ...], executable: Path, model: str | None, effort: str | None,
        language: str | None, timeout_seconds: float, observer: _Observer | None,
        manifest: tuple[_ReferenceVersion, ...] = (),
        provider: AdvisoryProvider | None = None,
    ) -> OutlineProviderResult:
        if provider is None:
            provider = resolve_advisory_provider("codex")
            if provider is None:
                raise OutlineUnavailable("Plot outline help requires an available Codex profile.")
        caller = _CallerObserver(observer)
        with self._guard:
            if self._closed or self._stopping or self._retiring or self._active is not None:
                raise OutlineUnavailable("Plot conversation is unavailable or already running.")
            loop = self._start_worker()
            completion: Future[OutlineProviderResult] = Future()
            self._active = completion
            loop.call_soon_threadsafe(self._launch, lambda: self._turn(
                invocation, payload, schema, scope=scope, executable=executable,
                model=model, effort=effort, language=language, timeout_seconds=timeout_seconds,
                observer=caller.offer, manifest=manifest, provider=provider,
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
        manifest: tuple[_ReferenceVersion, ...], provider: AdvisoryProvider,
    ) -> OutlineProviderResult:
        try:
            self._require_worker_admission()
            profile = (provider.provider_id, *scope, executable.resolve(strict=True), model, effort, language)
            if self._connection is None or not self._connection.is_open or profile != self._scope:
                await self._close_native()
                with self._guard:
                    self._require_worker_admission()
                    self._connection = provider.open_thread(virtual_sources_only=True)
                    self._scope = profile
            prior = _prior_delivery(invocation, self._ledger)
            changes = _source_changes(self._last_manifest, manifest)
            payload = {**payload, "source_changes": changes}
            summary = payload.get("previous_review")
            working = summary.get("working_context") if isinstance(summary, dict) else None
            if self._last_call is not None:
                payload["previous_plot_call_id"] = self._last_call
                if isinstance(working, dict) and self._last_working_context is not None:
                    unchanged = [key for key, value in working.items() if self._last_working_context.get(key) == value]
                    payload["previous_review"] = {**summary,
                        "working_context": {key: value for key, value in working.items() if key not in unchanged},
                        "unchanged_working_context_fields": unchanged,
                    }
            if prior:
                payload["previously_delivered"] = _observed_prior_ranges(prior)

            def observe(kind: str, content: dict[str, object]) -> None:
                observer(kind, content)
                if kind == "prompt":
                    for row in prior:
                        observer("source_reused", {
                            "kind": "virtual_outline", "path": row.path, "sha256": row.sha256,
                            "line_range": [row.start_line, row.end_line],
                            "previous_call_id": row.call_id, "call_id": invocation.call_id,
                            "observation": "previous_delivery_available_on_current_thread",
                        })

            with self._guard:
                self._require_worker_admission()
                turn = self._connection.run(
                    invocation, executable=executable, model=model, effort=effort,
                    timeout_seconds=timeout_seconds, instructions=_session_instructions(),
                    user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    output_schema=schema, observer=observe, whole_review=payload["purpose"] == OutlinePhase.REVIEW,
                    review_response_budget=_uses_review_response_budget(payload),
                )
            result = await turn
            current = _current_delivery(invocation, result)
        except BaseException as error:
            try:
                await self._close_native()
            except (Exception, asyncio.CancelledError) as cleanup:
                error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
            raise
        self._ledger = _remember(current, self._ledger)
        self._last_call = invocation.call_id
        self._last_manifest = manifest
        self._last_working_context = working if isinstance(working, dict) else None
        return OutlineProviderResult(result.response, (*current, *prior))

    def _require_worker_admission(self) -> None:
        with self._guard:
            if self._closed or self._stopping or self._retiring:
                raise OutlineUnavailable("Plot conversation is unavailable or already running.")

    async def _close_native(self) -> None:
        connection, self._connection = self._connection, None
        self._scope = None
        self._ledger = ()
        self._last_call = None
        self._last_manifest = ()
        self._last_working_context = None
        if connection is not None:
            await connection.aclose()

    async def _cancel_and_close(self) -> None:
        if self._task is not None and not self._task.done():
            with self._guard:
                stop_cancel_scheduled = self._stop_cancel_task is self._task
            if not stop_cancel_scheduled:
                _cancel_worker_task(self._task)
            await asyncio.gather(self._task, return_exceptions=True)
        await self._close_native()

    def _retire(self, *, closing: bool) -> None:
        with self._lifecycle:
            with self._guard:
                if self._closed:
                    return
                self._closed = closing
                if closing:
                    self._stopping = True
                    self._reject_host_waiters()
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
                        self._reject_host_waiters()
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
    adapter = resolve_advisory_provider(provider)
    if adapter is None or adapter.provider_id != provider or not adapter.supports_plot or executable is None:
        if conversation is not None:
            conversation.invalidate()
        if adapter is not None and adapter.provider_id == provider:
            raise OutlineUnavailable(f"Plot outline help requires an available {adapter.display_name} profile.")
        raise OutlineUnavailable("The configured Plot provider is unavailable.")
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
    isolated_review = request.phase == OutlinePhase.APPLIED_REVIEW or payload.pop("isolated_review", False) is True
    if not isolated_review and conversation is not None and scope and adapter.supports_retained_plot:
        return await conversation.run(
            invocation, payload, request.output_schema, scope=scope,
            executable=executable, model=model, effort=effort, language=language,
            timeout_seconds=timeout_seconds, observer=observer, manifest=_source_manifest(request), provider=adapter,
        )
    # A review uses a separate invocation and leaves the creative thread
    # available for the writer's next Guide turn.
    if conversation is not None and not isolated_review:
        conversation.invalidate()
    payload["source_changes"] = _source_changes((), _source_manifest(request))
    result = await adapter.run_once(
        invocation, executable=executable, model=model, effort=effort,
        timeout_seconds=timeout_seconds, instructions=plot_instructions(request.phase),
        user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        output_schema=request.output_schema, observer=observer, whole_review=request.phase == OutlinePhase.REVIEW,
        review_response_budget=_uses_review_response_budget(payload),
    )
    return OutlineProviderResult(result.response, _current_delivery(invocation, result, evidence=adapter.plot_evidence))
