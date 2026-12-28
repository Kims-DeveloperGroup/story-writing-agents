"""Antigravity ACP implementation of the Story advisory provider port."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Never

from ..advisory_provider import (
    AdvisoryObserver, AdvisoryProviderSelectionUnavailable, AdvisoryProviderSourceFailure, AdvisoryProviderUnavailable,
)
from ..errors import AdvisoryResponseTimeout
from ..writing_artifacts.references import ArtifactReference
from ._antigravity_acp import AntigravityAcpAdviceResult, AntigravityAcpError, run_antigravity_acp_advice
from ._antigravity_acp_plot import run_antigravity_acp_plot
from ._invocation import NativeReadInvocation
from .antigravity_auth import run_antigravity_browser_login


class AntigravityAcpAdvisoryProvider:
    """Run one admitted Plot or advice operation in a fresh ACP session."""

    provider_id = "antigravity"
    display_name = "Antigravity"
    supports_plot = True
    supports_retained_plot = False
    plot_evidence = "acp_same_turn"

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
    ) -> AntigravityAcpAdviceResult:
        try:
            if type(public_no_tools) is not bool or type(require_citations) is not bool:
                raise AdvisoryProviderUnavailable("Antigravity received an invalid advice policy.")
            if invocation.is_virtual:
                if required_source_ids or public_no_tools:
                    raise AdvisoryProviderSourceFailure("AGY Plot does not accept a separate mandatory source list.")
                return await run_antigravity_acp_plot(
                    invocation, executable=executable, model=model, effort=effort,
                    timeout_seconds=timeout_seconds, instructions=instructions, user_request=user_request,
                    output_schema=output_schema, whole_review=whole_review, observer=observer, on_submit=on_submit,
                    review_response_budget=review_response_budget,
                )
            if whole_review:
                raise AdvisoryProviderUnavailable("AGY whole-outline review requires virtual Plot sources.")
            approved = {
                proof.source.source_id: proof.source.reference
                for proof in invocation.source_proofs
                if isinstance(proof.source.reference, ArtifactReference)
            }
            if public_no_tools and (approved or required_source_ids or require_citations):
                raise AdvisoryProviderSourceFailure("Public warning explanations cannot access sources or citations.")
            if not public_no_tools and (not required_source_ids or any(
                type(source_id) is not str or source_id not in approved for source_id in required_source_ids
            )):
                raise AdvisoryProviderSourceFailure("Antigravity could not confirm the required source reads.")
            return await run_antigravity_acp_advice(
                invocation, executable=executable, model=model, effort=effort,
                timeout_seconds=timeout_seconds, instructions=instructions, user_request=user_request,
                output_schema=output_schema,
                required_sources=tuple(approved[source_id] for source_id in required_source_ids),
                observer=observer, on_submit=on_submit,
                **({"public_no_tools": True} if public_no_tools else {}),
                **({"require_citations": False} if not require_citations else {}),
            )
        except AntigravityAcpError as error:
            if error.code in ("model_unavailable", "effort_unavailable"):
                choice = "model" if error.code == "model_unavailable" else "effort"
                raise AdvisoryProviderSelectionUnavailable(choice=choice) from None
            if error.code == "configuration":
                raise AdvisoryProviderUnavailable(
                    "Antigravity could not confirm the selected model and reasoning level.",
                ) from None
            if error.code in ("read_scope", "read_denied", "read_output"):
                raise AdvisoryProviderSourceFailure(
                    "Antigravity could not confirm the required source reads.", denied=error.code == "read_denied",
                ) from None
            raise
        except AdvisoryResponseTimeout:
            raise
        except OSError:
            raise AdvisoryProviderUnavailable("Antigravity could not establish its local review boundary.") from None

    async def browser_login(
        self, executable: Path, *, open_browser: Callable[[str], None], request_code: Callable[[], Awaitable[str]],
    ) -> None:
        await run_antigravity_browser_login(executable, open_browser=open_browser, request_code=request_code)

    def open_thread(self, *, virtual_sources_only: bool = False) -> Never:
        raise AdvisoryProviderUnavailable("Antigravity uses a fresh session for every supported operation.")
