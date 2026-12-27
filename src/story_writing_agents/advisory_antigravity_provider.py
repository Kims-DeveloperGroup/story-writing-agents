"""Isolated adapter for AGY's source-free one-shot advice implementation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from .advisory_provider import AdvisoryProviderUnavailable

if TYPE_CHECKING:
    from .advisory_native_read import NativeReadInvocation
    from .advisory_provider import AdvisoryProviderResult


class AntigravityAdvisoryProvider:
    async def run_once(
        self, invocation: NativeReadInvocation, *, executable: Path, model: str | None,
        effort: str | None, timeout_seconds: float, instructions: str, user_request: str,
        output_schema: Mapping[str, object],
        observer: Callable[[str, dict[str, object]], None] | None = None,
    ) -> AdvisoryProviderResult:
        try:
            from .advisory_native_read.antigravity_advice import run_antigravity_advice
        except ModuleNotFoundError as error:
            if error.name != f"{__package__}.advisory_native_read.antigravity_advice":
                raise
            raise AdvisoryProviderUnavailable("The isolated AGY advice runtime is not ready.") from error
        return await run_antigravity_advice(
            invocation, executable=executable, model=model, effort=effort,
            timeout_seconds=timeout_seconds, instructions=instructions, user_request=user_request,
            output_schema=output_schema, observer=observer,
        )
