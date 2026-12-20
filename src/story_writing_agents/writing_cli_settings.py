"""Workspace-local advice preferences and transient launch options shared by Story interfaces."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .agents import AGENT_SPECS, ROSTER
from .config import ConfigManager
from .errors import ConfigurationError
from .provider_adapter import AgentExecutionProfile, ExecutionValueSource
from .provider_auth import ProviderAuthService
from .provider_catalog import CATALOG_MAX_IDENTITY_BYTES, ProviderCatalog, ProviderCatalogDiscovery
from .workspace.writing_workspace import require_writing_workspace
from .writing_advice_preferences import load_preferences, save_preferences
from .writing_session import resolve_writing_advice_profiles


_DEFAULT_TIMEOUT = 60
_MAX_TIMEOUT = 9_007_199_254_740_991


@dataclass(frozen=True, slots=True)
class _AgentAdviceOptions:
    agent: str
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    effort_model: str | None = None

    def apply(self, profile: AgentExecutionProfile) -> AgentExecutionProfile:
        if profile.provider != "codex":
            return profile
        override = ExecutionValueSource.LAUNCH_OVERRIDE
        if self.provider is not None:
            profile = replace(profile, provider_source=override)
        if self.model is not None:
            if self.model != profile.model:
                profile = replace(profile, effort=None, effort_source=ExecutionValueSource.PROVIDER_DEFAULT)
            profile = replace(profile, model=self.model, model_source=override)
        if self.effort is not None and self.effort_model == profile.model:
            profile = replace(profile, effort=self.effort, effort_source=override)
        return profile


@dataclass(frozen=True, slots=True)
class AdviceSettings:
    launch_model: str | None
    model_override: str | None = None
    language_override: str | None = None
    _agents: tuple[_AgentAdviceOptions, ...] = ()
    timeout_seconds: int = _DEFAULT_TIMEOUT

    def for_workspace(
        self, root: Path, discovery: ProviderCatalogDiscovery | None = None,
    ) -> AdviceSettings:
        """Restore independent valid selections, keeping transient launch options."""
        stored = load_preferences(root)
        raw_agents = stored.get("agents")
        options = []
        if isinstance(raw_agents, dict):
            for agent in ROSTER:
                raw = raw_agents.get(agent)
                if not isinstance(raw, dict):
                    continue
                provider = "codex" if raw.get("provider") == "codex" else None
                model = _stored_model(raw.get("model"))
                effort_model = _stored_model(raw.get("effort_model"))
                try:
                    effort = ConfigManager.validate_codex_reasoning_effort(raw.get("effort"))
                except ConfigurationError:
                    effort = None
                if effort_model is None or (model is not None and effort_model != model):
                    effort = None
                option = _AgentAdviceOptions(agent, provider, model, effort, effort_model if effort else None)
                if option != _AgentAdviceOptions(agent):
                    options.append(option)
        timeout = stored.get("timeout_seconds")
        if type(timeout) is not int or not 0 < timeout <= _MAX_TIMEOUT:
            timeout = _DEFAULT_TIMEOUT
        return replace(self, _agents=tuple(options), timeout_seconds=timeout).for_catalog(discovery)

    def for_catalog(self, discovery: ProviderCatalogDiscovery | None) -> AdviceSettings:
        """Apply authoritative catalog fallback independently to stored model and effort choices."""
        catalog = discovery.catalog if discovery is not None else None
        if catalog is None or catalog.provider != "codex":
            return self
        options = []
        for option in self._agents:
            if option.model is not None and catalog.model_for(option.model) is None:
                option = replace(option, model=None)
            if option.effort is not None and not _supports_effort(catalog, option.effort_model, option.effort):
                option = replace(option, effort=None, effort_model=None)
            if option != _AgentAdviceOptions(option.agent):
                options.append(option)
        return replace(self, _agents=tuple(options))

    def profiles_after_catalog(
        self, root: Path, snapshot: Callable[[], ProviderCatalogDiscovery | None],
    ) -> dict[str, AgentExecutionProfile] | None:
        """Resolve once the existing startup job settles, without starting another discovery."""
        discovery = snapshot()
        if discovery is None:
            return None
        return self.for_catalog(discovery).profiles(root)

    def save(self, root: Path) -> None:
        """Persist only workspace selections, including their model-qualified effort."""
        save_preferences(root, {
            "agents": {
                option.agent: {"provider": option.provider, "model": option.model,
                               "effort": option.effort, "effort_model": option.effort_model}
                for option in self._agents
                if option != _AgentAdviceOptions(option.agent)
            },
            "timeout_seconds": self.timeout_seconds,
        })

    def update_timeout(self, value: object) -> AdviceSettings:
        """Accept positive seconds representable exactly by the shared UI and runtime."""
        text = value.strip() if type(value) is str else ""
        if not text.isascii() or not text.isdecimal():
            raise ValueError("Enter positive whole seconds.")
        try:
            seconds = int(text)
        except ValueError:
            raise ValueError("Timeout cannot be represented.") from None
        if seconds <= 0:
            raise ValueError("Enter positive whole seconds.")
        if seconds > _MAX_TIMEOUT:
            raise ValueError("Timeout cannot be represented.")
        return replace(self, timeout_seconds=seconds)

    def _launch_profiles(self) -> dict[str, AgentExecutionProfile] | None:
        model = self.launch_model
        if model is None:
            return None
        default = ExecutionValueSource.PROVIDER_DEFAULT
        return {
            agent: AgentExecutionProfile(
                agent, "codex", default, model, ExecutionValueSource.LAUNCH_OVERRIDE, None, default,
            )
            for agent in ROSTER
        }

    def _resolve(self, root: Path) -> tuple[dict[str, AgentExecutionProfile], dict[str, str]]:
        backends = {option.agent: option.provider for option in self._agents if option.provider is not None}
        profiles, languages = resolve_writing_advice_profiles(
            require_writing_workspace(root), self._launch_profiles(), self.languages(),
            codex_model_override=self.model_override, backend_overrides=backends,
        )
        for option in self._agents:
            profiles[option.agent] = option.apply(profiles[option.agent])
        return profiles, languages

    def profiles(self, root: Path) -> dict[str, AgentExecutionProfile]:
        """Resolve workspace, launch and selected-agent settings in that order."""
        return self._resolve(root)[0]

    def _options(self, agent: str) -> _AgentAdviceOptions:
        return next((option for option in self._agents if option.agent == agent), _AgentAdviceOptions(agent))

    def _with_options(self, option: _AgentAdviceOptions) -> AdviceSettings:
        if option == self._options(option.agent):
            return self
        others = tuple(old for old in self._agents if old.agent != option.agent)
        return replace(self, _agents=others if option == _AgentAdviceOptions(option.agent) else (*others, option))

    def update_agent(
        self, root: Path, agent: str, field: str, value: str | None,
        discovery: ProviderCatalogDiscovery | None,
    ) -> AdviceSettings:
        """Validate one dropdown selection and return a revised value."""
        if agent not in ROSTER:
            raise ValueError("Choose a writing agent.")
        self = self.for_catalog(discovery)
        option = self._options(agent)
        catalog = discovery.catalog if discovery is not None else None
        match field:
            case "provider":
                if value not in (None, "codex"):
                    raise ValueError("This advice provider is unsupported.")
                updated = self._with_options(replace(option, provider=value))
                if updated.profiles(root)[agent].provider != "codex":
                    return self._with_options(_AgentAdviceOptions(agent))
                return updated
            case "model":
                if value is not None:
                    if self.profiles(root)[agent].provider != "codex":
                        raise ValueError("Choose a supported advice provider first.")
                    if catalog is None or catalog.model_for(value) is None:
                        raise ValueError("Choose a model from the Codex model list.")
                option = replace(option, model=value)
                updated = self._with_options(option)
                effective = updated.profiles(root)[agent].model
                if option.effort is None or option.effort_model == effective:
                    return updated
                if _supports_effort(catalog, effective, option.effort):
                    return self._with_options(replace(option, effort_model=effective))
                return self._with_options(replace(option, effort=None, effort_model=None))
            case "effort":
                if value is None:
                    return self._with_options(replace(option, effort=None, effort_model=None))
                profile = self.profiles(root)[agent]
                if profile.provider != "codex" or not _supports_effort(catalog, profile.model, value):
                    raise ValueError("Choose a reasoning level supported by this Codex model.")
                return self._with_options(replace(option, effort=value, effort_model=profile.model))
        raise ValueError("Choose an advice setting.")

    def agent_choices(self, root: Path) -> tuple[dict[str, str | None], ...]:
        """Project effective values and the saved choices that apply in this workspace."""
        choices = []
        for agent, profile in self.profiles(root).items():
            option = self._options(agent)
            uses_codex = profile.provider == "codex"
            choices.append({
                "agent": agent, "label": AGENT_SPECS[agent].display_name, "provider": profile.provider,
                "model": profile.model, "effort": profile.effort,
                "providerOverride": option.provider,
                "modelOverride": option.model if uses_codex else None,
                "effortOverride": option.effort if uses_codex and option.effort_model == profile.model else None,
            })
        return tuple(choices)

    def languages(self) -> dict[str, str] | None:
        if self.language_override is None:
            return None
        return dict.fromkeys(ROSTER, self.language_override)

    def update(self, args: list[str]) -> AdviceSettings:
        match args:
            case ["model", value]:
                model = None if value == "default" else ConfigManager.validate_codex_model(value)
                if model == self.model_override:
                    return self
                return replace(self, model_override=model)
            case ["language", value]:
                language = None if value == "default" else ConfigManager.validate_language(value)
                return replace(self, language_override=language)
            case [] | ["model"] | ["language"]:
                return self
            case _:
                raise ValueError("Usage: /settings [model [MODEL|default] | language [LANG|default]]")

    def lines(self, root: Path, args: list[str]) -> tuple[str, ...]:
        profiles, languages = self._resolve(root)
        codex_models = {
            agent: profile.model or "provider default"
            for agent, profile in profiles.items()
            if profile.provider == "codex"
        }
        model = _describe("Codex model", codex_models, fallback="Codex is unavailable for the configured agents")
        language = _describe("Reply language", languages, fallback="workspace default")
        if args[:1] == ["model"]:
            return (model,)
        if args[:1] == ["language"]:
            return (language,)
        return model, language, "Use /settings model MODEL or /settings language LANG. Changes last until Story exits."


def _stored_model(value: object) -> str | None:
    try:
        model = ConfigManager.validate_codex_model(value)
    except ConfigurationError:
        return None
    if model is None or any(character.isspace() for character in model):
        return None
    return model if len(model.encode("utf-8")) <= CATALOG_MAX_IDENTITY_BYTES else None


def _supports_effort(catalog: ProviderCatalog | None, model_id: str | None, value: str) -> bool:
    model = catalog.model_for(model_id) if catalog is not None else None
    return model is not None and any(effort.identity == value for effort in model.efforts)


def _describe(label: str, values: dict[str, str], *, fallback: str) -> str:
    unique = set(values.values())
    if len(unique) < 2:
        detail = next(iter(unique), fallback)
    else:
        detail = ", ".join(f"{agent}={value}" for agent, value in values.items())
    return f"{label} · {detail}"


def codex_auth_lines(root: Path) -> tuple[str, ...]:
    status = ProviderAuthService(root).probe("codex")
    lines = (f"Codex authentication · {status.state.value}",)
    if status.authenticated:
        return lines
    if status.state.value == "unavailable":
        return *lines, "Install the Codex CLI, then run codex login in your terminal."
    return *lines, "Run codex login in your terminal, then retry /auth."
