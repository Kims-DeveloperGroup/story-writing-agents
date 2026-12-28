"""Compatibility imports for the session-owned Plot transport."""

from __future__ import annotations

from ..advisory_native_read import NativeReadInvocation, NativeVirtualSnapshot
from .transport import PlotConversation, run_plot_outline


def __getattr__(name: str) -> object:
    """Preserve explicit legacy Codex imports without loading them eagerly."""
    if name in ("CodexNativeAdviceResult", "CodexNativeAdviceThread", "run_codex_native_advice"):
        from .. import advisory_native_read

        return getattr(advisory_native_read, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
