"""Compatibility adapter for Codex's one-shot native advice implementation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .advisory_native_read import NativeReadInvocation
    from .advisory_provider import AdvisoryProviderResult


@dataclass(frozen=True, slots=True)
class CodexAdvisoryProvider:
    runner: Callable[..., Awaitable[AdvisoryProviderResult]]

    async def run_once(
        self, invocation: NativeReadInvocation, *, executable: Path, model: str | None,
        effort: str | None, timeout_seconds: float, instructions: str, user_request: str,
        output_schema: Mapping[str, object],
        observer: Callable[[str, dict[str, object]], None] | None = None,
    ) -> AdvisoryProviderResult:
        return await self.runner(
            invocation, executable=executable, model=model, effort=effort,
            timeout_seconds=timeout_seconds, instructions=instructions, user_request=user_request,
            output_schema=output_schema, **({"observer": observer} if observer is not None else {}),
        )
