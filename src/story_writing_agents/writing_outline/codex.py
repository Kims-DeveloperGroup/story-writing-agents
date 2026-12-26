"""Plot transport over the existing isolated native Codex boundary."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass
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
from ._references import OutlineDeliveredRange, OutlineProviderResult, text_digest

_Observer = Callable[[str, dict[str, object]], None]
_MAX_PRIOR_DELIVERIES = 256
_WORKER_CLEANUP_SECONDS = 10
_PLOT_READ_INSTRUCTIONS = (
    "Each story-read result must reach the model as a complete, separate tool output item. "
    "Use the actual approved source IDs and a fresh read ID from read_ids.pattern with its allowed ordinal range. "
    "Use inclusive authorized line ranges. For a page, a complete native exec input is: "
    'text(await tools.exec_command({cmd:"./story-read READ_ID SOURCE_ID START END",max_output_tokens:12000})); '
    "End this tool invocation after that page. Several small independent reads can be sent together as separate output items "
    "when their combined output fits; for long sources use a new tool invocation for each page, not a loop of large outputs. "
    "Do not concatenate or summarize frames. A result's status and actual range identify complete or partial output. "
    "When status is partial, continue at next_line using a fresh read ID for the same document and version as needed. "
    "If status is error, correct the requested range/source or consult another admitted source; no contents were returned for that read. "
    "For large pages, request one read command per tool invocation within the same turn. Combine multiple commands only when "
    "their expected total output is small enough to fit the tool result. In particular, do not batch many full rule pages. "
    "Inspect the actual returned frames; if the tool output is clipped, repeat only the missing interval independently with a fresh ID "
    "before judging it unavailable. Decide when you have sufficient context."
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


def _response_language_instruction(language: str) -> str:
    name = "한국어 (Korean, Hangul)" if language.casefold() == "ko" else language
    return (
        f"GUIDE and REVIEW response language: {name}. Write newly composed explanations, questions, proposal "
        f"reasons, task guidance, and evaluation conclusions in {name}. The language of earlier turns and source "
        "material does not change this setting. Preserve existing wording, exact quotations, proper names and "
        "foreign manuscript wording specifically requested by the writer. Use the configured language around quoted "
        "text. Check new prose separately from quotes before returning the answer."
    )


def _session_instructions(language: str | None) -> str:
    language_rule = _response_language_instruction(language) + "\n\n" if language is not None else ""
    return (
        language_rule + plot_session_instructions() + "\n\n"
        "Only use facts from the current request and its current authorized source manifest. "
        "An earlier conversation is working context, not authority to use obsolete decisions "
        "or sources outside this request. The current document manifest and any version changes govern reuse of earlier information. "
        "Previously delivered ranges are observation only; decide yourself whether retained context is sufficient or you need fresh source reads. "
        "Read commands can access only the current logical snapshot.\n\n"
        + _PLOT_READ_INSTRUCTIONS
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
        self._retiring = False
        self._closed = False
        # Accessed only by the worker loop.
        self._task: asyncio.Task[OutlineProviderResult] | None = None
        self._connection: CodexNativeAdviceThread | None = None
        self._scope: tuple[object, ...] | None = None
        self._ledger: tuple[OutlineDeliveredRange, ...] = ()
        self._last_call: str | None = None
        self._last_manifest: tuple[_ReferenceVersion, ...] = ()
        self._last_working_context: dict[str, object] | None = None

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
        manifest: tuple[_ReferenceVersion, ...] = (),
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
                observer=caller.offer, manifest=manifest,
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
        manifest: tuple[_ReferenceVersion, ...],
    ) -> OutlineProviderResult:
        try:
            profile = (*scope, executable.resolve(strict=True), model, effort, language)
            if self._connection is None or not self._connection.is_open or profile != self._scope:
                await self._close_native()
                self._connection = CodexNativeAdviceThread(virtual_sources_only=True)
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

            result = await self._connection.run(
                invocation, executable=executable, model=model, effort=effort,
                timeout_seconds=timeout_seconds, instructions=_session_instructions(language),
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
        self._last_manifest = manifest
        self._last_working_context = working if isinstance(working, dict) else None
        return OutlineProviderResult(result.response, (*current, *prior))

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
    language_rule = ""
    if language is not None:
        payload["response_language"] = language
        if request.phase in (OutlinePhase.GUIDE, OutlinePhase.REVIEW):
            language_rule = _response_language_instruction(language)
            payload = {"response_language_instruction": language_rule, **payload}
    if conversation is not None and scope:
        return await conversation.run(
            invocation, payload, request.output_schema, scope=scope,
            executable=executable, model=model, effort=effort, language=language,
            timeout_seconds=timeout_seconds, observer=observer, manifest=_source_manifest(request),
        )
    # A caller outside a session with no stable work identity uses a fresh turn.
    if conversation is not None:
        conversation.invalidate()
    payload["source_changes"] = _source_changes((), _source_manifest(request))
    instructions = plot_instructions(request.phase) + "\n\n" + _PLOT_READ_INSTRUCTIONS
    if language_rule:
        instructions = language_rule + "\n\n" + instructions
    result = await run_codex_native_advice(
        invocation, executable=executable, model=model, effort=effort,
        timeout_seconds=timeout_seconds, instructions=instructions,
        user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        output_schema=request.output_schema, observer=observer, whole_review=request.phase == OutlinePhase.REVIEW,
    )
    return OutlineProviderResult(result.response, _current_delivery(invocation, result))
