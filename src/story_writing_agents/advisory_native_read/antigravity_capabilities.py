"""Public, source-free AGY ACP configuration observation boundary."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ._antigravity_acp import AntigravityAcpConfiguration, inspect_antigravity_configuration
from ._antigravity_acp_credentials import (
    AntigravityCredentialError, antigravity_authorization_generation, catalog_probe, credential_lease,
)

__all__ = (
    "AntigravityAcpConfiguration", "observe_antigravity_capabilities",
    "current_antigravity_authorization_generation", "hold_antigravity_authorization_generation",
)


async def observe_antigravity_capabilities(
    executable: Path, *, selected_model: str | None, timeout_seconds: float,
) -> AntigravityAcpConfiguration:
    """Observe offered options in an isolated session, without a model prompt."""
    return await inspect_antigravity_configuration(
        executable, selected_model=selected_model, timeout_seconds=timeout_seconds,
    )


def current_antigravity_authorization_generation() -> str | None:
    """Return a local metadata change marker, never credential contents."""
    return antigravity_authorization_generation()


@contextmanager
def hold_antigravity_authorization_generation(expected: str) -> Iterator[None]:
    """Hold the existing credential lock while a scoped selection is committed."""
    with catalog_probe(), credential_lease() as lease:
        if lease.authorization_generation() != expected:
            raise AntigravityCredentialError("AGY login scope changed before selection was committed.")
        yield
