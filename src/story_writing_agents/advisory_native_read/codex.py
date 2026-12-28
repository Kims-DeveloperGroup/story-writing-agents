"""Codex implementation of the native writing-provider port."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from ..advisory_provider import AdvisoryObserver, AdvisoryProviderUnavailable
from ._codex_app_server import CodexNativeAdviceResult, CodexNativeAdviceThread, run_codex_native_advice
from ._invocation import NativeReadInvocation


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


def _instructions(invocation: NativeReadInvocation, instructions: str) -> str:
    if invocation.is_virtual:
        return instructions + "\n\n" + _PLOT_READ_INSTRUCTIONS
    return instructions


class CodexAdvisoryThread:
    """Own the Codex thread behind a provider-neutral retained connection."""

    def __init__(self, *, virtual_sources_only: bool = False) -> None:
        self._thread = CodexNativeAdviceThread(virtual_sources_only=virtual_sources_only)

    @property
    def is_open(self) -> bool:
        return self._thread.is_open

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
        observer: AdvisoryObserver | None = None,
        whole_review: bool = False,
        review_response_budget: bool = False,
    ) -> CodexNativeAdviceResult:
        return await self._thread.run(
            invocation, executable=executable, user_request=user_request,
            instructions=_instructions(invocation, instructions), output_schema=output_schema,
            model=model, timeout_seconds=timeout_seconds, on_submit=on_submit,
            effort=effort, observer=observer, whole_review=whole_review or review_response_budget,
        )

    def abort(self) -> None:
        self._thread.abort()

    async def aclose(self) -> None:
        await self._thread.aclose()


class CodexAdvisoryProvider:
    """Select Codex's isolated app-server for one-shot and retained calls."""

    provider_id = "codex"
    display_name = "Codex"
    supports_plot = True
    supports_retained_plot = True
    plot_evidence = "model_delivery"

    async def run_once(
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
        observer: AdvisoryObserver | None = None,
        whole_review: bool = False,
        review_response_budget: bool = False,
        required_source_ids: tuple[str, ...] = (),
        public_no_tools: bool = False,
        require_citations: bool = True,
    ) -> CodexNativeAdviceResult:
        if public_no_tools:
            raise AdvisoryProviderUnavailable("Codex does not expose this public no-tool admission.")
        return await run_codex_native_advice(
            invocation, executable=executable, user_request=user_request,
            instructions=_instructions(invocation, instructions), output_schema=output_schema,
            model=model, timeout_seconds=timeout_seconds, on_submit=on_submit, effort=effort,
            observer=observer, whole_review=whole_review or review_response_budget,
        )

    def open_thread(self, *, virtual_sources_only: bool = False) -> CodexAdvisoryThread:
        return CodexAdvisoryThread(virtual_sources_only=virtual_sources_only)
