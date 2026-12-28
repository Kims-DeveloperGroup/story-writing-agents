"""Select an explicitly configured native writing provider."""

from __future__ import annotations

from .advisory_provider import AdvisoryProvider


def resolve_advisory_provider(provider_id: str) -> AdvisoryProvider | None:
    """Load only the selected implementation, without starting a provider."""
    if provider_id == "codex":
        from .advisory_native_read.codex import CodexAdvisoryProvider

        return CodexAdvisoryProvider()
    if provider_id == "antigravity":
        from .advisory_native_read.antigravity import AntigravityAcpAdvisoryProvider

        return AntigravityAcpAdvisoryProvider()
    return None
