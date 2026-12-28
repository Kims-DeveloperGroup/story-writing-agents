"""Scope provider availability evidence to one exact writing execution profile."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

from .provider_adapter import AgentExecutionProfile, ExecutionValueSource


class AvailabilityState(StrEnum):
    SUPPORTED = "supported"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"


class AvailabilitySource(StrEnum):
    """Evidence classes supplied only by the owning provider observation path."""

    CATALOG_PRESENCE = "catalog_presence"
    COMPLETE_CATALOG = "complete_catalog"
    PROVIDER_REJECTION = "provider_rejection"


@dataclass(frozen=True, slots=True)
class ProviderObservationScope:
    """A provider executable and credential-free authorization generation."""

    provider: str
    executable: Path
    device: int
    inode: int
    authorization_generation: str
    executable_stamp: tuple[int, int, int, int] | None = None
    authorization_is_current: Callable[[str], bool] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.provider not in {"codex", "antigravity"}:
            raise ValueError("unknown availability provider")
        if not isinstance(self.executable, Path) or not self.executable.is_absolute():
            raise ValueError("availability executable must be an absolute path")
        if type(self.device) is not int or type(self.inode) is not int or self.device < 0 or self.inode < 0:
            raise ValueError("availability executable identity is required")
        if type(self.authorization_generation) is not str or not self.authorization_generation:
            raise ValueError("availability authorization generation is required")

    def matches_executable(self, executable: Path | None) -> bool:
        if executable is None:
            return False
        try:
            path = executable.resolve(strict=True)
            status = path.stat()
            stamp = status.st_mode, status.st_size, status.st_mtime_ns, status.st_ctime_ns
            return (path == self.executable and (status.st_dev, status.st_ino) == (self.device, self.inode)
                    and (self.executable_stamp is None or stamp == self.executable_stamp))
        except (OSError, RuntimeError, ValueError):
            return False

    def is_current(self, executable: Path | None) -> bool:
        """Recheck the executable and, when available, the provider's authorization."""
        return (self.matches_executable(executable)
                and (self.authorization_is_current is None
                     or self.authorization_is_current(self.authorization_generation)))


@dataclass(frozen=True, slots=True)
class AvailabilityEvidence:
    """One observed model or model-qualified effort, not a persisted selection."""

    scope: ProviderObservationScope
    model: str
    effort: str | None
    state: AvailabilityState
    source: AvailabilitySource

    def __post_init__(self) -> None:
        if type(self.scope) is not ProviderObservationScope:
            raise TypeError("availability scope is required")
        if type(self.model) is not str or not self.model:
            raise ValueError("availability model is required")
        if self.effort is not None and (type(self.effort) is not str or not self.effort):
            raise ValueError("availability effort must be non-empty text or None")
        if not isinstance(self.state, AvailabilityState) or not isinstance(self.source, AvailabilitySource):
            raise TypeError("availability state and source must be explicit")
        if self.state is AvailabilityState.UNKNOWN:
            raise ValueError("an observation cannot prove unknown availability")
        if self.state is AvailabilityState.UNAVAILABLE and self.source is AvailabilitySource.CATALOG_PRESENCE:
            raise ValueError("catalog presence cannot prove unavailability")
        if self.state is AvailabilityState.SUPPORTED and self.source is AvailabilitySource.PROVIDER_REJECTION:
            raise ValueError("provider rejection cannot prove support")


@dataclass(frozen=True, slots=True)
class AvailabilityDecision:
    """An admission-time observation attached to the exact immutable profile."""

    profile: AgentExecutionProfile
    scope: ProviderObservationScope | None
    state: AvailabilityState
    exact_choice_safe: bool = True
    saved_default_effort_model: str | None = None
    choice_guard_known: bool = False

    def __post_init__(self) -> None:
        if type(self.profile) is not AgentExecutionProfile or not isinstance(self.state, AvailabilityState):
            raise TypeError("availability decision requires a profile and explicit state")
        if self.scope is not None and type(self.scope) is not ProviderObservationScope:
            raise TypeError("availability decision scope is invalid")
        if type(self.exact_choice_safe) is not bool:
            raise TypeError("exact choice safety must be explicit")
        if self.saved_default_effort_model is not None and (
            type(self.saved_default_effort_model) is not str or not self.saved_default_effort_model
        ):
            raise ValueError("saved effort model must be non-empty text or None")
        if type(self.choice_guard_known) is not bool:
            raise TypeError("saved choice guard must be explicit")

    def for_profile(self, profile: AgentExecutionProfile) -> AvailabilityDecision | None:
        """Retain an exact choice across source-label changes without dropping safety."""
        previous = self.profile
        if (previous.agent_id, previous.provider, previous.model, previous.effort) != (
            profile.agent_id, profile.provider, profile.model, profile.effort,
        ):
            return None
        if profile == previous:
            return self
        safe = self.exact_choice_safe
        if self.choice_guard_known:
            if (self.saved_default_effort_model is not None
                    and self.saved_default_effort_model != profile.model
                    and profile.model_source is not ExecutionValueSource.LAUNCH_OVERRIDE):
                safe = False
        elif (previous.model_source is ExecutionValueSource.LAUNCH_OVERRIDE
              and profile.model_source is not ExecutionValueSource.LAUNCH_OVERRIDE):
            # A legacy caller supplied no saved-choice association to recheck.
            safe = False
        return replace(self, profile=profile, exact_choice_safe=safe)

    def blocks(self, profile: AgentExecutionProfile, executable: Path | None) -> bool:
        if self.profile != profile:
            return False
        if not self.exact_choice_safe:
            return True
        return (self.state is AvailabilityState.UNAVAILABLE and self.scope is not None
                and self.scope.provider == profile.provider and self.scope.is_current(executable))


def decide_availability(
    profile: AgentExecutionProfile,
    scope: ProviderObservationScope | None,
    evidence: tuple[AvailabilityEvidence, ...],
) -> AvailabilityDecision:
    """Do not infer support or rejection from missing, foreign, or partial rows."""
    if (scope is None or scope.provider != profile.provider or profile.model is None
            or not scope.matches_executable(scope.executable)):
        return AvailabilityDecision(profile, scope, AvailabilityState.UNKNOWN)
    matching = tuple(item for item in evidence if item.scope == scope and item.model == profile.model)
    model_rows = tuple(item for item in matching if item.effort is None)
    effort_rows = tuple(item for item in matching if item.effort == profile.effort and item.effort is not None)
    # Later observations in the same authenticated scope supersede earlier
    # ones for the same exact model or model-qualified effort.
    model_state = model_rows[-1].state if model_rows else AvailabilityState.UNKNOWN
    effort_state = effort_rows[-1].state if effort_rows else AvailabilityState.UNKNOWN
    if model_state is AvailabilityState.UNAVAILABLE or effort_state is AvailabilityState.UNAVAILABLE:
        state = AvailabilityState.UNAVAILABLE
    elif (model_state is AvailabilityState.SUPPORTED
          and (profile.effort is None or effort_state is AvailabilityState.SUPPORTED)):
        state = AvailabilityState.SUPPORTED
    else:
        state = AvailabilityState.UNKNOWN
    return AvailabilityDecision(profile, scope, state)
