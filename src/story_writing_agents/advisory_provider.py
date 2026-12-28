"""Provider-neutral native advice calls and retained connection contracts.

Implementations own their native processes and may publish only read receipts
qualified by the supplied invocation. Callers retain source and result policy.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .advisory_native_read import NativeReadInvocation, NativeReadReceipt


AdvisoryObserver = Callable[[str, dict[str, object]], None]


class AdvisoryProviderUnavailable(RuntimeError):
    """The selected provider cannot admit the current operation."""


class AdvisoryProviderSelectionUnavailable(AdvisoryProviderUnavailable):
    """The current provider session cannot admit one explicit selection."""

    def __init__(self, *, choice: str) -> None:
        if choice not in ("model", "effort"):
            raise ValueError("selection must identify the model or effort")
        self.choice = choice
        super().__init__(
            "현재 공급자 세션에서 선택한 모델 또는 추론 수준을 사용할 수 없습니다. "
            "설정에서 확인하거나 변경한 뒤 직접 다시 요청하세요."
        )


class AdvisoryProviderAuthenticationRequired(AdvisoryProviderUnavailable):
    """The provider requires sign-in before the current prompt was submitted."""


class AdvisoryProviderSourceFailure(RuntimeError):
    """The selected provider could not complete the required source reads."""

    def __init__(self, message: str, *, denied: bool = False) -> None:
        super().__init__(message)
        self.denied = denied


class AdvisoryProviderResult(Protocol):
    """The provider's response and this invocation's authenticated receipts."""

    @property
    def response(self) -> dict[str, object]: ...

    @property
    def receipts(self) -> tuple[NativeReadReceipt, ...]: ...


class AdvisoryProviderThread(Protocol):
    """A provider-owned connection bound to its creating thread and loop."""

    @property
    def is_open(self) -> bool: ...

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
    ) -> AdvisoryProviderResult: ...

    def abort(self) -> None: ...

    async def aclose(self) -> None: ...


class AdvisoryProvider(Protocol):
    """One provider's stateless factory and native invocation boundary.

    ``provider_id`` is stable across compatible uses of the implementation and
    distinct between providers. It is part of each retained connection scope.
    ``whole_review`` identifies a whole-outline evaluation. Providers may use
    ``review_response_budget`` to accommodate longer responses for any review.
    """

    provider_id: str
    display_name: str
    supports_plot: bool
    supports_retained_plot: bool
    plot_evidence: str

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
    ) -> AdvisoryProviderResult:
        """Run one turn, with any mandatory source IDs selected by the feature host."""
        ...

    def open_thread(self, *, virtual_sources_only: bool = False) -> AdvisoryProviderThread: ...


@runtime_checkable
class BrowserAuthenticationProvider(Protocol):
    """Optional browser sign-in separate from any admitted model turn."""

    async def browser_login(
        self, executable: Path, *, open_browser: Callable[[str], None], request_code: Callable[[], Awaitable[str]],
    ) -> None: ...
