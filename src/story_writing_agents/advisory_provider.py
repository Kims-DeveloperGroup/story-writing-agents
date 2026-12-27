"""Provider-neutral one-shot advice contract and isolated provider selection."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .advisory_native_read import NativeReadInvocation, NativeReadReceipt


class AdvisoryProviderUnavailable(RuntimeError):
    """The requested provider cannot safely admit an invocation."""

    def __init__(self, message: str, *, reason: str = "runtime") -> None:
        super().__init__(message)
        self.reason = reason


class AdvisoryProviderEvidenceError(RuntimeError):
    """The current provider invocation could not be independently verified."""


class AdvisoryProviderRejected(RuntimeError):
    """The provider explicitly rejected this exact invocation."""


class AdvisoryProviderResult(Protocol):
    response: Mapping[str, object]
    receipts: tuple[NativeReadReceipt, ...]


class AdvisoryProvider(Protocol):
    async def run_once(
        self, invocation: NativeReadInvocation, *, executable: Path, model: str | None,
        effort: str | None, timeout_seconds: float, instructions: str, user_request: str,
        output_schema: Mapping[str, object],
        observer: Callable[[str, dict[str, object]], None] | None = None,
    ) -> AdvisoryProviderResult: ...


def resolve_advisory_provider(
    provider: str, *, codex_runner: Callable[..., Awaitable[AdvisoryProviderResult]],
) -> AdvisoryProvider:
    """Select without importing or starting the other provider's implementation."""
    if provider == "codex":
        from .advisory_codex_provider import CodexAdvisoryProvider
        return CodexAdvisoryProvider(codex_runner)
    if provider == "antigravity":
        from .advisory_antigravity_provider import AntigravityAdvisoryProvider
        return AntigravityAdvisoryProvider()
    raise AdvisoryProviderUnavailable("The configured advice provider is not supported.")
