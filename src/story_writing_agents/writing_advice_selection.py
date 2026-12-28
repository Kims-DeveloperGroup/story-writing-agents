"""Pure provider-qualified selections and safe preference decoding for writing."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from .agents import ROSTER
from .config import ConfigManager
from .errors import ConfigurationError
from .provider_catalog import CATALOG_MAX_IDENTITY_BYTES


PROVIDERS = ("codex", "antigravity")
_EFFORT_TOKEN = re.compile(r"[a-z][a-z0-9_-]{0,31}")


@dataclass(frozen=True, slots=True)
class ProviderSelection:
    """The last confirmed model and its model-qualified effort for one provider."""

    model: str | None = None
    effort: str | None = None
    effort_model: str | None = None


@dataclass(frozen=True, slots=True)
class AgentSelection:
    """One role's selected provider and independent provider-specific choices."""

    agent: str
    provider: str | None = None
    codex: ProviderSelection = ProviderSelection()
    antigravity: ProviderSelection = ProviderSelection()

    def for_provider(self, provider: str) -> ProviderSelection:
        if provider not in PROVIDERS:
            raise ValueError("unknown writing provider")
        return self.codex if provider == "codex" else self.antigravity

    def with_provider_selection(self, provider: str, choice: ProviderSelection) -> AgentSelection:
        if provider not in PROVIDERS:
            raise ValueError("unknown writing provider")
        return replace(self, **{provider: choice})


def stored_model(value: object, provider: str) -> tuple[str | None, bool]:
    """Return a safe opaque identity and whether the supplied value is valid."""
    if provider not in PROVIDERS:
        return None, False
    try:
        validator = (ConfigManager.validate_codex_model if provider == "codex"
                     else ConfigManager.validate_antigravity_model)
        model = validator(value)
        if model is not None and (any(character.isspace() for character in model)
                                  or len(model.encode("utf-8")) > CATALOG_MAX_IDENTITY_BYTES):
            return None, False
        return model, True
    except (ConfigurationError, UnicodeEncodeError):
        return None, False


def stored_effort(value: object, provider: str) -> tuple[str | None, bool]:
    """Validate safe storage syntax without claiming provider/model support."""
    if provider not in PROVIDERS:
        return None, False
    if value is None:
        return None, True
    if type(value) is not str or _EFFORT_TOKEN.fullmatch(value) is None:
        return None, False
    return value, True


def _choice(raw: object, provider: str) -> ProviderSelection:
    if type(raw) is not dict or raw.get("provider") not in (None, provider):
        return ProviderSelection()
    model, model_ok = stored_model(raw.get("model"), provider)
    effort, effort_ok = stored_effort(raw.get("effort"), provider)
    effort_model, effort_model_ok = stored_model(raw.get("effort_model"), provider)
    if (not model_ok or not effort_ok or not effort_model_ok or effort is None or effort_model is None
            or (model is not None and model != effort_model)):
        effort, effort_model = None, None
    return ProviderSelection(model, effort, effort_model)


def decode_selections(value: dict[str, object], *, legacy: bool) -> tuple[AgentSelection, ...]:
    """Decode only independently valid role/provider parts without using a catalog."""
    raw_agents = value.get("agents")
    if type(raw_agents) is not dict:
        return ()
    result = []
    for agent in ROSTER:
        raw = raw_agents.get(agent)
        if type(raw) is not dict:
            continue
        active = raw.get("provider")
        if legacy:
            # The old writer only allowed Codex selections; contradictory
            # provider ownership cannot be inherited as a Codex choice.
            if active is not None and active != "codex":
                continue
            selection = AgentSelection(agent, active, codex=_choice(raw, "codex"))
        else:
            provider = active if active in PROVIDERS else None
            raw_providers = raw.get("providers")
            if type(raw_providers) is not dict:
                raw_providers = {}
            selection = AgentSelection(
                agent, provider,
                codex=_choice(raw_providers.get("codex"), "codex"),
                antigravity=_choice(raw_providers.get("antigravity"), "antigravity"),
            )
        if selection != AgentSelection(agent):
            result.append(selection)
    return tuple(result)


def encode_selections(selections: tuple[AgentSelection, ...]) -> dict[str, object]:
    """Encode confirmed choices only; catalog and launch observations are transient."""
    result: dict[str, object] = {}
    for selection in selections:
        providers = {}
        for provider in PROVIDERS:
            choice = selection.for_provider(provider)
            if choice != ProviderSelection():
                providers[provider] = {
                    "model": choice.model, "effort": choice.effort, "effort_model": choice.effort_model,
                }
        if selection.provider is not None or providers:
            result[selection.agent] = {"provider": selection.provider, "providers": providers}
    return result
