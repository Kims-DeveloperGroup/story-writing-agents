"""Deterministic capability fixture for terminal rendering tests."""

from __future__ import annotations

from story_writing_agents.interactive_terminal._model import CapabilityProfile, TerminalCapabilities


def _capability(
    profile: CapabilityProfile,
    *,
    width: int = 80,
) -> TerminalCapabilities:
    """Build one correlated deterministic input-render capability."""

    raw = profile is not CapabilityProfile.LINE
    return TerminalCapabilities(
        profile,
        width,
        input_tty=raw,
        output_tty=raw,
        raw_mode=raw,
        cursor_controls=raw,
        decorative_sgr=profile is CapabilityProfile.ANSI,
    )
