"""Terminal-local advice preferences and explicit Codex sign-in status."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .agents import ROSTER
from .config import ConfigManager
from .provider_adapter import AgentExecutionProfile, ExecutionValueSource
from .provider_auth import ProviderAuthService
from .workspace.writing_workspace import require_writing_workspace
from .writing_session import resolve_writing_advice_profiles


@dataclass(frozen=True, slots=True)
class AdviceSettings:
    launch_model: str | None
    model_override: str | None = None
    language_override: str | None = None

    def profiles(self) -> dict[str, AgentExecutionProfile] | None:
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

    def languages(self) -> dict[str, str] | None:
        if self.language_override is None:
            return None
        return dict.fromkeys(ROSTER, self.language_override)

    def update(self, args: list[str]) -> AdviceSettings:
        match args:
            case ["model", value]:
                model = None if value == "default" else ConfigManager.validate_codex_model(value)
                return replace(self, model_override=model)
            case ["language", value]:
                language = None if value == "default" else ConfigManager.validate_language(value)
                return replace(self, language_override=language)
            case [] | ["model"] | ["language"]:
                return self
            case _:
                raise ValueError("Usage: /settings [model [MODEL|default] | language [LANG|default]]")

    def lines(self, root: Path, args: list[str]) -> tuple[str, ...]:
        profiles, languages = resolve_writing_advice_profiles(
            require_writing_workspace(root), self.profiles(), self.languages(),
            codex_model_override=self.model_override,
        )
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
