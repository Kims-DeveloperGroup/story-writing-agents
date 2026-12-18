"""Plot transport over the existing isolated native Codex boundary."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from ..advisory_native_read import NativeReadInvocation, run_codex_native_advice
from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES, ArtifactContentSnapshot
from ._plot import OutlineRequest, OutlineUnavailable, plot_instructions


class _NoSavedSources:
    """The outline provider is not a saved-source reader."""

    def read_current(self, paths: tuple[str, ...]) -> tuple[ArtifactContentSnapshot, ...]:
        raise RuntimeError("Outline help has no saved source authority.")


async def run_plot_outline(
    request: OutlineRequest,
    *,
    provider: str,
    executable: Path | None,
    model: str | None,
    effort: str | None,
    language: str | None,
    timeout_seconds: float,
    observer: Callable[[str, dict[str, object]], None] | None = None,
) -> dict[str, object]:
    """Use the configured Plot profile and the captured writer input only."""
    if provider != "codex" or executable is None:
        raise OutlineUnavailable("Plot outline help requires an available Codex profile.")
    invocation = NativeReadInvocation.capture(
        _NoSavedSources(), (), max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES,
        **({"observer": observer} if observer is not None else {}),
    )
    payload = {"purpose": request.phase, **request.payload}
    if language is not None:
        payload["response_language"] = language
    result = await run_codex_native_advice(
        invocation,
        executable=executable,
        model=model,
        effort=effort,
        timeout_seconds=timeout_seconds,
        instructions=plot_instructions(request.phase),
        user_request=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        output_schema=request.output_schema,
        **({"observer": observer} if observer is not None else {}),
    )
    if result.receipts:
        raise OutlineUnavailable("Plot returned unexpected saved source evidence.")
    return result.response
