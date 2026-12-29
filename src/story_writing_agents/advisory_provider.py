"""Provider-neutral native advice calls and retained connection contracts.

Implementations own their native processes and may publish only read receipts
qualified by the supplied invocation. Callers retain source and result policy.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
import re
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .advisory_native_read import NativeReadInvocation, NativeReadReceipt


# After native response validation, implementations offer "response_usage"
# with provider, call_id, thread_id, turn_id (when available), and independent
# input_tokens/output_tokens. Only exact counts for this invocation are usable.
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


@dataclass(frozen=True, slots=True, repr=False)
class AdvisorySourceBinding:
    """Content-free approved saved scope and version for a pre-submit resume."""

    path: str
    start_line: int | None
    end_line: int | None
    source_sha256: str

    def __post_init__(self) -> None:
        if type(self.path) is not str or not self.path:
            raise ValueError("an advisory source path is required")
        if (self.start_line is None) != (self.end_line is None) or (
            self.start_line is not None and (
                type(self.start_line) is not int or type(self.end_line) is not int
                or self.start_line < 1 or self.end_line < self.start_line
            )
        ):
            raise ValueError("an advisory source range must be exact")
        if type(self.source_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", self.source_sha256) is None:
            raise ValueError("an advisory source version must be a SHA-256")


class AdvisoryProviderAuthenticationRequired(AdvisoryProviderUnavailable):
    """Authentication is needed; only an explicit pre-submit proof permits resume."""

    def __init__(
        self, message: str, *, before_submit: bool = False,
        approved_sources: tuple[AdvisorySourceBinding, ...] | None = None,
    ) -> None:
        super().__init__(message)
        if type(before_submit) is not bool or (
            approved_sources is not None and (
                type(approved_sources) is not tuple
                or any(type(item) is not AdvisorySourceBinding for item in approved_sources)
            )
        ):
            raise TypeError("invalid advisory authentication snapshot")
        self.before_submit = before_submit
        self.approved_sources = approved_sources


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
        public_no_tools: bool = False,
        require_citations: bool = True,
    ) -> AdvisoryProviderResult:
        """Run one turn with host-selected sources and explicit public-tool policy."""
        ...

    def open_thread(self, *, virtual_sources_only: bool = False) -> AdvisoryProviderThread: ...


@runtime_checkable
class BrowserAuthenticationProvider(Protocol):
    """Optional browser sign-in separate from any admitted model turn."""

    async def browser_login(
        self, executable: Path, *, open_browser: Callable[[str], None], request_code: Callable[[], Awaitable[str]],
    ) -> None: ...
