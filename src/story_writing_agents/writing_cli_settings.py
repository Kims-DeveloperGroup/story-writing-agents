"""Workspace-local advice preferences and transient launch options shared by Story interfaces."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .agents import ROSTER
from .writing_ui_text import role_label
from .config import ConfigManager
from .provider_adapter import AgentExecutionProfile, ExecutionValueSource
from .provider_auth import ProviderAuthService
from .provider_catalog import ProviderCatalog, ProviderCatalogDiscovery, ProviderCatalogState
from .workspace.writing_workspace import require_writing_workspace
from .writing_advice_availability import (
    AvailabilityDecision, AvailabilityEvidence, AvailabilitySource, AvailabilityState, ProviderObservationScope,
    decide_availability,
)
from .writing_advice_catalog import (
    antigravity_observation_scope, catalog_executable_digest, confirmed_antigravity_catalogs, current_antigravity_scope,
)
from .writing_advice_preferences import (
    PreferenceCommitState, PreferenceSnapshot, PreferenceUpdateTicket, load_preferences_for_refresh,
    load_preferences_snapshot,
    reconcile_preferences, save_preferences,
)
from .writing_advice_selection import (
    AgentSelection, PROVIDERS, decode_selections, encode_selections, stored_effort, stored_model,
)
from .writing_codex_path import LocalPathIdentity, find_story_antigravity, find_story_codex
from .writing_session import resolve_writing_advice_profiles


_DEFAULT_TIMEOUT = 60
_MAX_TIMEOUT = 9_007_199_254_740_991
_AGY_EFFORT_RECHECK = (
    "새 AGY 모델의 추론 수준을 확인하지 못해 이전 설정을 유지했습니다. "
    "다시 확인하거나 추론 수준을 기본값으로 바꾼 뒤 모델을 선택하세요."
)


@dataclass(frozen=True, slots=True)
class AdviceSettings:
    launch_model: str | None
    model_override: str | None = None
    language_override: str | None = None
    _agents: tuple[AgentSelection, ...] = ()
    timeout_seconds: int = _DEFAULT_TIMEOUT
    launch_antigravity_model: str | None = None
    _revision: str | None = None
    _scopes: tuple[ProviderObservationScope, ...] = ()
    _evidence: tuple[AvailabilityEvidence, ...] = ()
    _selection_guards: tuple[tuple[str, str, ProviderCatalogDiscovery], ...] = ()

    def for_workspace(
        self, root: Path, discovery: ProviderCatalogDiscovery | None = None,
    ) -> AdviceSettings:
        """Restore independent valid selections, keeping transient launch options."""
        return self._from_snapshot(load_preferences_snapshot(root)).for_catalog(discovery)

    def _from_snapshot(self, snapshot: PreferenceSnapshot) -> AdviceSettings:
        stored = snapshot.value
        options = decode_selections(stored, legacy=snapshot.legacy)
        timeout = stored.get("timeout_seconds")
        if type(timeout) is not int or not 0 < timeout <= _MAX_TIMEOUT:
            timeout = _DEFAULT_TIMEOUT
        return replace(self, _agents=options, timeout_seconds=timeout, _revision=snapshot.revision,
                       _scopes=(), _evidence=(), _selection_guards=())

    def for_catalog(self, discovery: ProviderCatalogDiscovery | None) -> AdviceSettings:
        """Attach positive scoped observations without modifying confirmed selections."""
        scope = antigravity_observation_scope(discovery)
        if scope is None or discovery is None or discovery.catalog is None:
            return self
        models = {model.identity for model in discovery.catalog.models}
        retained = tuple(
            item for item in self._evidence if item.scope == scope and item.effort is not None
            and item.state is AvailabilityState.SUPPORTED and item.model in models
            and item.model != discovery.effort_model
        )
        model_rows = tuple(AvailabilityEvidence(scope, model.identity, None, AvailabilityState.SUPPORTED,
                                                AvailabilitySource.CATALOG_PRESENCE)
                           for model in discovery.catalog.models)
        effort_rows = tuple(
            AvailabilityEvidence(scope, model.identity, effort.identity, AvailabilityState.SUPPORTED,
                                 AvailabilitySource.CATALOG_PRESENCE)
            for model in discovery.catalog.models if model.identity == discovery.effort_model
            for effort in model.efforts
        )
        observed = {(item.model, item.effort) for item in (*model_rows, *effort_rows)}
        unavailable = tuple(item for item in self._evidence if item.scope == scope
                            and item.state is AvailabilityState.UNAVAILABLE
                            and (item.model, item.effort) not in observed)
        return self.with_availability(scope, (*retained, *unavailable, *model_rows, *effort_rows))

    def refreshed_for_workspace(self, root: Path) -> AdviceSettings | None:
        """Read a complete current snapshot, retaining transient launch options."""
        snapshot = load_preferences_for_refresh(root)
        if snapshot is None:
            return None
        if snapshot.revision == self._revision:
            return self
        return self.with_verified_snapshot(snapshot)

    def with_verified_snapshot(self, snapshot: PreferenceSnapshot) -> AdviceSettings | None:
        """Adopt only a complete, writable v2 snapshot."""
        # A missing v2 file or damaged/noncanonical fields cannot prove that
        # previously confirmed overrides were intentionally cleared.
        if snapshot.legacy or not snapshot.readable or not snapshot.writable:
            return None
        stored = snapshot.value
        agents = stored.get("agents")
        timeout = stored.get("timeout_seconds")
        if (type(agents) is not dict or type(timeout) is not int or not 0 < timeout <= _MAX_TIMEOUT
                or encode_selections(decode_selections(stored, legacy=False)) != agents):
            return None
        return self._from_snapshot(snapshot)

    def with_workspace_selection(self, other: AdviceSettings) -> AdviceSettings:
        """Adopt verified workspace values while retaining this launch's transient options."""
        return replace(self, _agents=other._agents, timeout_seconds=other.timeout_seconds,
                       _revision=other._revision, _scopes=(), _evidence=(), _selection_guards=())

    def profiles_after_catalog(
        self, root: Path, snapshot: Callable[[], ProviderCatalogDiscovery | None],
    ) -> dict[str, AgentExecutionProfile] | None:
        """Resolve once the existing startup job settles, without starting another discovery."""
        discovery = snapshot()
        if discovery is None:
            return None
        return self.for_catalog(discovery).profiles(root)

    def execution_after_catalog(
        self, root: Path, snapshot: Callable[[], ProviderCatalogDiscovery | None],
    ) -> tuple[dict[str, AgentExecutionProfile], dict[str, AvailabilityDecision]] | None:
        """Refresh profiles and their admission decisions from the same settings snapshot."""
        discovery = snapshot()
        if discovery is None:
            return None
        settings = self.for_catalog(discovery)
        profiles = settings.profiles(root)
        return profiles, settings.availability_for(profiles)

    def execution_with_catalogs(
        self, root: Path, discoveries: tuple[ProviderCatalogDiscovery | None, ...],
    ) -> tuple[dict[str, AgentExecutionProfile], dict[str, AvailabilityDecision]]:
        """Resolve choices and only currently qualified catalog evidence together."""
        profiles, decisions, _ = self.execution_with_qualified_catalogs(root, discoveries)
        return profiles, decisions

    def execution_with_qualified_catalogs(
        self, root: Path, discoveries: tuple[ProviderCatalogDiscovery | None, ...],
    ) -> tuple[dict[str, AgentExecutionProfile], dict[str, AvailabilityDecision],
               tuple[ProviderCatalogDiscovery | None, ...]]:
        """Return the same scoped observations used for admission and presentation."""
        settings = self
        scopes: dict[str, ProviderObservationScope] = {}
        executables: dict[str, Path] = {}
        if not any(discovery is not None and discovery.provider == "antigravity" and discovery.ready
                   for discovery in discoveries):
            profiles = self.profiles(root)
            return profiles, self.availability_for(profiles), discoveries
        executable = _selected_executable(root, "antigravity")
        qualified: list[ProviderCatalogDiscovery | None] = []
        accepted: list[tuple[int, ProviderCatalogDiscovery, ProviderObservationScope]] = []
        for discovery in discoveries:
            scope = current_antigravity_scope(discovery, executable)
            if scope is not None:
                settings = settings.for_catalog(discovery)
                scopes[scope.provider] = scope
                executables[scope.provider] = scope.executable
                qualified.append(discovery)
                assert discovery is not None
                accepted.append((len(qualified) - 1, discovery, scope))
            elif discovery is not None and discovery.provider == "antigravity" and discovery.ready:
                qualified.append(ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE))
            else:
                qualified.append(discovery)
        if accepted:
            current = scopes["antigravity"]
            fresh = _selected_executable(root, "antigravity") if len(accepted) > 1 else executable
            if len(accepted) > 1 and current_antigravity_scope(accepted[-1][1], fresh) != current:
                settings, scopes, executables = self, {}, {}
                current = None
            for index, _, scope in accepted:
                if scope != current:
                    qualified[index] = ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
        profiles = settings.profiles(root)
        decisions = settings.availability_for(profiles, current_scopes=scopes, executables=executables)
        current_catalogs = tuple(discovery for discovery in qualified
                                 if discovery is not None and discovery.provider == "antigravity" and discovery.ready)
        for agent, profile in profiles.items():
            decision = decisions[agent]
            if profile.provider != "antigravity" or decision.scope is None:
                continue
            if _omits_exact_choice(profile, current_catalogs):
                decisions[agent] = replace(decision, state=AvailabilityState.UNAVAILABLE)
            elif (profile.model is None or profile.effort is None) and decision.state is AvailabilityState.SUPPORTED:
                decisions[agent] = replace(decision, state=AvailabilityState.UNKNOWN)
        return profiles, decisions, tuple(qualified)

    def save(self, root: Path, *, ticket: PreferenceUpdateTicket | None = None) -> AdviceSettings:
        """Publish confirmed selections and return a new revision-qualified snapshot."""
        value = {
            "agents": encode_selections(self._agents),
            "timeout_seconds": self.timeout_seconds,
        }
        observations = tuple(item[2] for item in self._selection_guards)
        with confirmed_antigravity_catalogs(root, observations):
            revision = (save_preferences(root, value, revision=self._revision) if ticket is None else
                        save_preferences(root, value, revision=self._revision, ticket=ticket))
        return replace(self, _revision=revision, _selection_guards=())

    def update_timeout(self, value: object) -> AdviceSettings:
        """Accept positive seconds representable exactly by the shared UI and runtime."""
        text = value.strip() if type(value) is str else ""
        if not text.isascii() or not text.isdecimal():
            raise ValueError("양의 정수 초를 입력하세요.")
        try:
            seconds = int(text)
        except ValueError:
            raise ValueError("제한 시간을 표현할 수 없습니다.") from None
        if seconds <= 0:
            raise ValueError("양의 정수 초를 입력하세요.")
        if seconds > _MAX_TIMEOUT:
            raise ValueError("제한 시간을 표현할 수 없습니다.")
        return replace(self, timeout_seconds=seconds)

    def _resolve(self, root: Path) -> tuple[dict[str, AgentExecutionProfile], dict[str, str]]:
        backends = {option.agent: option.provider for option in self._agents if option.provider is not None}
        profiles, languages = resolve_writing_advice_profiles(
            require_writing_workspace(root), None, self.languages(), backend_overrides=backends,
        )
        override, default = ExecutionValueSource.LAUNCH_OVERRIDE, ExecutionValueSource.PROVIDER_DEFAULT
        for agent, profile in profiles.items():
            launch = self.launch_model if profile.provider == "codex" else self.launch_antigravity_model
            if launch is not None:
                validator = (ConfigManager.validate_codex_model if profile.provider == "codex"
                             else ConfigManager.validate_antigravity_model)
                model = validator(launch)
                profile = replace(profile, model=model, model_source=override, effort=None, effort_source=default)
            if profile.provider == "codex" and self.model_override is not None:
                model = ConfigManager.validate_codex_model(self.model_override)
                if model != profile.model:
                    profile = replace(profile, effort=None, effort_source=default)
                profile = replace(profile, model=model, model_source=override)
            option = self._options(agent)
            choice = option.for_provider(profile.provider)
            if option.provider is not None:
                profile = replace(profile, provider_source=override)
            if choice.model is not None:
                if choice.model != profile.model:
                    profile = replace(profile, effort=None, effort_source=default)
                profile = replace(profile, model=choice.model, model_source=override)
            if choice.effort is not None and choice.effort_model == profile.model:
                profile = replace(profile, effort=choice.effort, effort_source=override)
            profiles[agent] = profile
        return profiles, languages

    def profiles(self, root: Path) -> dict[str, AgentExecutionProfile]:
        """Resolve workspace, launch and selected-agent settings in that order."""
        return self._resolve(root)[0]

    def with_availability(
        self, scope: ProviderObservationScope, evidence: tuple[AvailabilityEvidence, ...],
    ) -> AdviceSettings:
        """Install only observations from the provider owner's current scope.

        The owning provider must change its credential-free authorization
        generation when authentication changes. A later projection or new
        selection must also supply the current scope and executable; ordinary
        catalogs do not supply them and leave availability unknown.
        """
        if type(scope) is not ProviderObservationScope or type(evidence) is not tuple:
            raise TypeError("availability requires an explicit provider scope and evidence tuple")
        if any(type(item) is not AvailabilityEvidence or item.scope != scope for item in evidence):
            raise ValueError("availability evidence does not match the provider scope")
        scopes = tuple(item for item in self._scopes if item.provider != scope.provider)
        previous = tuple(item for item in self._evidence if item.scope.provider != scope.provider)
        return replace(self, _scopes=(*scopes, scope), _evidence=(*previous, *evidence))

    def availability(self, root: Path) -> dict[str, AvailabilityDecision]:
        """Project exact admission-time observations without changing saved choices."""
        return self.availability_for(self.profiles(root))

    def availability_for(
        self, profiles: dict[str, AgentExecutionProfile], *,
        current_scopes: Mapping[str, ProviderObservationScope] | None = None,
        executables: Mapping[str, Path] | None = None,
    ) -> dict[str, AvailabilityDecision]:
        """Qualify observations against the same resolved profile snapshot."""
        result = {}
        for agent, profile in profiles.items():
            scope = next((item for item in self._scopes if item.provider == profile.provider), None)
            current = None if current_scopes is None else current_scopes.get(profile.provider)
            executable = None if executables is None else executables.get(profile.provider)
            if scope is None or scope != current or not scope.matches_executable(executable):
                scope = None
            decision = decide_availability(profile, scope, self._evidence)
            choice = self._options(agent).for_provider(profile.provider)
            decision = replace(
                decision, choice_guard_known=True,
                saved_default_effort_model=(choice.effort_model if choice.model is None and choice.effort is not None
                                            else None),
            )
            launch = (self.model_override or self.launch_model if profile.provider == "codex"
                      else self.launch_antigravity_model)
            if (choice.model is None and choice.effort is not None and choice.effort_model != profile.model
                    and launch is None):
                decision = replace(decision, exact_choice_safe=False)
            result[agent] = decision
        return result

    def _options(self, agent: str) -> AgentSelection:
        return next((option for option in self._agents if option.agent == agent), AgentSelection(agent))

    def _with_options(self, option: AgentSelection) -> AdviceSettings:
        if option == self._options(option.agent):
            return self
        others = tuple(old for old in self._agents if old.agent != option.agent)
        return replace(self, _agents=others if option == AgentSelection(option.agent) else (*others, option))

    def _guard_selection(
        self, agent: str, field: str, discovery: ProviderCatalogDiscovery | None, *, clear_effort: bool = False,
    ) -> AdviceSettings:
        guards = tuple(item for item in self._selection_guards
                       if item[0] != agent or (item[1] != field and not (clear_effort and item[1] == "effort")))
        if discovery is not None:
            guards = (*guards, (agent, field, discovery))
        return replace(self, _selection_guards=guards)

    def update_agent(
        self, root: Path, agent: str, field: str, value: str | None,
        discovery: ProviderCatalogDiscovery | None, *, current_scope: ProviderObservationScope | None = None,
        observe_model: Callable[[str], ProviderCatalogDiscovery | None] | None = None,
    ) -> AdviceSettings:
        """Validate one dropdown selection and return a revised value."""
        if agent not in ROSTER:
            raise ValueError("집필 에이전트를 선택하세요.")
        previous = self
        self = self.for_catalog(discovery)
        option = self._options(agent)
        match field:
            case "provider":
                if value is not None and value not in PROVIDERS:
                    raise ValueError("지원하지 않는 에이전트 제공자입니다.")
                return self._with_options(replace(option, provider=value))
            case "model":
                profile = self.profiles(root)[agent]
                provider = profile.provider
                choice = option.for_provider(provider)
                if value == choice.model:
                    return previous
                if value is None:
                    # Clear only the model override. A saved effort still belongs to its original model.
                    updated = self._with_options(option.with_provider_selection(provider, replace(choice, model=None)))
                    return (updated._guard_selection(agent, "model", None)
                            if provider == "antigravity" else updated)
                executable = _selected_executable(root, provider)
                catalog = _catalog_for_executable(discovery, provider, executable)
                if provider == "antigravity":
                    current_scope = current_antigravity_scope(discovery, executable)
                    if current_scope is None:
                        catalog = None
                scope = _scope_for_executable(self._scopes, provider, executable, current_scope=current_scope)
                _validated, valid = stored_model(value, provider)
                if not valid:
                    raise ValueError("안전한 모델 이름을 선택하세요.")
                observed = decide_availability(replace(profile, model=value, effort=None), scope, self._evidence)
                if observed.state is AvailabilityState.UNAVAILABLE:
                    raise ValueError("이 모델을 사용할 수 없습니다. 다시 확인하거나 다른 모델을 선택하세요.")
                listed = catalog is not None and catalog.provider == provider and catalog.model_for(value) is not None
                supported = listed or (provider == "codex" and observed.state is AvailabilityState.SUPPORTED)
                if not supported:
                    name = "Codex" if provider == "codex" else "AGY"
                    raise ValueError(f"{name} 모델 목록에서 모델을 선택하세요.")
                if (provider == "antigravity" and
                        (scope is None or current_antigravity_scope(discovery, executable) != scope)):
                    raise ValueError("AGY 모델 목록을 다시 확인한 뒤 선택하세요.")
                choice = replace(choice, model=value)
                option = option.with_provider_selection(provider, choice)
                updated = self._with_options(option)
                selected_profile = updated.profiles(root)[agent]
                effective = selected_profile.model
                if choice.effort is None or choice.effort_model == effective:
                    return (updated._guard_selection(agent, "model", discovery,
                                                     clear_effort=choice.effort is None)
                            if provider == "antigravity" else updated)
                observed = decide_availability(replace(selected_profile, effort=choice.effort), scope, self._evidence)
                selection_discovery = discovery
                if (provider == "antigravity" and effective is not None
                        and observed.state is not AvailabilityState.UNAVAILABLE):
                    target = discovery
                    if discovery is None or discovery.effort_model != effective:
                        target = observe_model(effective) if observe_model is not None else None
                    target_scope = current_antigravity_scope(target, executable)
                    if (target is None or target.effort_model != effective or target_scope is None
                            or (current_scope is not None and target_scope != current_scope)):
                        raise ValueError(_AGY_EFFORT_RECHECK)
                    supported = _supports_effort(target.catalog, effective, choice.effort, discovery=target)
                    if not supported and not target.effort_options_complete:
                        raise ValueError(_AGY_EFFORT_RECHECK)
                    selection_discovery = target
                else:
                    supported = (catalog is not None and catalog.provider == provider
                                 and _supports_effort(catalog, effective, choice.effort, discovery=discovery))
                qualified = supported or (provider == "codex" and observed.state is AvailabilityState.SUPPORTED)
                if observed.state is not AvailabilityState.UNAVAILABLE and qualified:
                    updated = self._with_options(option.with_provider_selection(
                        provider, replace(choice, effort_model=effective),
                    ))
                else:
                    updated = self._with_options(option.with_provider_selection(
                        provider, replace(choice, effort=None, effort_model=None),
                    ))
                return (updated._guard_selection(agent, "model", selection_discovery, clear_effort=True)
                        if provider == "antigravity" else updated)
            case "effort":
                profile = self.profiles(root)[agent]
                choice = option.for_provider(profile.provider)
                if value == choice.effort and (value is None or choice.effort_model == profile.model):
                    return previous
                if value is None:
                    updated = self._with_options(option.with_provider_selection(
                        profile.provider, replace(choice, effort=None, effort_model=None),
                    ))
                    return (updated._guard_selection(agent, "effort", None)
                            if profile.provider == "antigravity" else updated)
                _validated, valid = stored_effort(value, profile.provider)
                if not valid:
                    raise ValueError("안전한 추론 수준을 선택하세요.")
                executable = _selected_executable(root, profile.provider)
                catalog = _catalog_for_executable(discovery, profile.provider, executable)
                model_supported = (catalog is not None and catalog.provider == profile.provider
                                   and _supports_effort(catalog, profile.model, value, discovery=discovery))
                if profile.provider == "antigravity":
                    current_scope = current_antigravity_scope(discovery, executable)
                    if current_scope is None:
                        model_supported = False
                scope = _scope_for_executable(self._scopes, profile.provider, executable, current_scope=current_scope)
                observed = decide_availability(replace(profile, effort=value), scope, self._evidence)
                supported = model_supported or (profile.provider == "codex"
                                                and observed.state is AvailabilityState.SUPPORTED)
                if (observed.state is AvailabilityState.UNAVAILABLE or
                        not supported):
                    name = "Codex" if profile.provider == "codex" else "AGY"
                    raise ValueError(f"이 {name} 모델이 지원하는 추론 수준을 선택하세요.")
                if (profile.provider == "antigravity" and
                        (scope is None or current_antigravity_scope(discovery, executable) != scope)):
                    raise ValueError("AGY 추론 수준을 다시 확인한 뒤 선택하세요.")
                updated = self._with_options(option.with_provider_selection(
                    profile.provider, replace(choice, effort=value, effort_model=profile.model),
                ))
                return (updated._guard_selection(agent, "effort", discovery)
                        if profile.provider == "antigravity" else updated)
        raise ValueError("에이전트 설정을 선택하세요.")

    def agent_choices(self, root: Path) -> tuple[dict[str, str | None], ...]:
        """Project effective values and the saved choices that apply in this workspace."""
        choices = []
        for agent, profile in self.profiles(root).items():
            option = self._options(agent)
            choice = option.for_provider(profile.provider)
            choices.append({
                "agent": agent, "label": role_label(agent), "provider": profile.provider,
                "model": profile.model, "effort": profile.effort,
                "providerOverride": option.provider,
                "modelOverride": choice.model,
                "effortOverride": choice.effort if choice.effort_model == profile.model else None,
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
                raise ValueError("사용법: /settings [model [MODEL|default] | language [LANG|default]]")

    def lines(self, root: Path, args: list[str]) -> tuple[str, ...]:
        profiles, languages = self._resolve(root)
        codex_models = {
            agent: profile.model or "제공자 기본값"
            for agent, profile in profiles.items()
            if profile.provider == "codex"
        }
        model = _describe("Codex 모델", codex_models, fallback="설정된 에이전트에서 Codex를 사용할 수 없습니다.")
        language = _describe("응답 언어", languages, fallback="워크스페이스 기본값")
        if args[:1] == ["model"]:
            return (model,)
        if args[:1] == ["language"]:
            return (language,)
        return model, language, "/settings model MODEL 또는 /settings language LANG을 사용하세요. 변경은 Story 종료까지 적용됩니다."


@dataclass(frozen=True, slots=True)
class AdviceSettingsUpdate:
    """One UI publication around immutable before/after settings snapshots."""

    root: Path
    previous: AdviceSettings
    proposed: AdviceSettings
    ticket: PreferenceUpdateTicket

    @classmethod
    def begin(cls, root: Path, previous: AdviceSettings, proposed: AdviceSettings) -> AdviceSettingsUpdate:
        return cls(root, previous, proposed, PreferenceUpdateTicket(previous._revision))

    def save(self) -> AdviceSettings:
        return self.proposed.save(self.root, ticket=self.ticket)

    def reconcile(self, *, accept_current: bool = False) -> AdviceSettings | None:
        state, current = reconcile_preferences(self.root, self.ticket)
        if state in (PreferenceCommitState.PREVIOUS, PreferenceCommitState.NOT_PUBLISHED):
            return self.previous
        if state is PreferenceCommitState.COMMITTED:
            candidate = self.ticket.observation[2]
            if candidate is not None:
                return replace(self.proposed, _revision=candidate, _selection_guards=())
        if accept_current and current is not None:
            # An unrelated revision says nothing about whether this write happened.
            # Explicit recheck can adopt only a complete verified v2 file.
            return self.previous.with_verified_snapshot(current)
        return None


def _omits_exact_choice(
    profile: AgentExecutionProfile, discoveries: tuple[ProviderCatalogDiscovery, ...],
) -> bool:
    if profile.model is None:
        return False
    models = tuple((discovery, discovery.catalog.model_for(profile.model)) for discovery in discoveries
                   if discovery.catalog is not None)
    if not any(model is not None for _, model in models):
        return any(discovery.unavailable_model == profile.model for discovery, _ in models)
    if profile.effort is None:
        return False
    effort_catalogs = tuple((discovery, model) for discovery, model in models
                            if discovery.effort_model == profile.model and model is not None)
    return (any(discovery.effort_options_complete for discovery, _ in effort_catalogs)
            and all(effort.identity != profile.effort for _, model in effort_catalogs for effort in model.efforts))


def _selected_executable(root: Path, provider: str) -> LocalPathIdentity | None:
    executable = (find_story_codex(root) if provider == "codex" else
                  find_story_antigravity(root) if provider == "antigravity" else None)
    return executable if executable is not None and executable.current() else None


def _catalog_for_executable(
    discovery: ProviderCatalogDiscovery | None, provider: str, executable: LocalPathIdentity | None,
) -> ProviderCatalog | None:
    if discovery is None or discovery.provider != provider or executable is None or not executable.current():
        return None
    if provider == "antigravity":
        return discovery.catalog if current_antigravity_scope(discovery, executable) is not None else None
    if discovery.executable_identity != (executable.path, executable.device, executable.inode):
        return None
    if discovery.executable_digest is None or catalog_executable_digest(executable) != discovery.executable_digest:
        return None
    return discovery.catalog


def _scope_for_executable(
    scopes: tuple[ProviderObservationScope, ...], provider: str, executable: LocalPathIdentity | None, *,
    current_scope: ProviderObservationScope | None = None,
) -> ProviderObservationScope | None:
    if executable is None or not executable.current() or current_scope is None:
        return None
    return next((scope for scope in scopes if scope.provider == provider
                 and scope == current_scope and scope.matches_executable(executable.path)), None)


def _supports_effort(
    catalog: ProviderCatalog | None, model_id: str | None, value: str, *,
    discovery: ProviderCatalogDiscovery | None = None,
) -> bool:
    # AGY's legacy parser fabricates low/medium/high for every model. Those
    # rows are not model-specific support evidence for new selections.
    qualifies = (catalog is not None and (catalog.provider == "codex" or
                 (catalog.provider == "antigravity" and discovery is not None
                  and discovery.effort_model == model_id)))
    model = catalog.model_for(model_id) if catalog is not None and qualifies else None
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
    lines = (f"Codex 인증 · {status.state.value}",)
    if status.authenticated:
        return lines
    if status.state.value == "unavailable":
        return *lines, "Codex CLI를 설치한 다음 터미널에서 codex login을 실행하세요."
    return *lines, "터미널에서 codex login을 실행한 뒤 /auth를 재시도하세요."
