"""Connect the packaged macOS window to local Story operations over private pipes."""

from __future__ import annotations

import json
import re
import select
import subprocess
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from .errors import StoryWritingAgentsError
from .git.session_contracts import GIT_SESSION_WORKTREE_SIBLING_SUFFIX
from .interactive_terminal import MenuTheme
from .provider_catalog import ProviderCatalog
from .workspace.schema import validate_workspace_identifier
from .workspace.writing_workspace import require_writing_workspace
from .writing_advice_catalog import WritingAdviceCatalog
from .writing_advisory_host import ADVICE_CLEANUP_WARNING, AdviceCleanupPending
from .writing_cli_appearance import appearance_path, load_appearance, save_appearance
from .writing_cli_settings import AdviceSettings, AdviceSettingsUpdate
from .writing_advice_preferences import PreferenceCommitState, PreferenceWriteUncertain
from .writing_desktop_archive import ARCHIVE_ACTION_FIELDS, ARCHIVE_BACKGROUND_ACTIONS, DesktopArchive
from .writing_desktop_auth import DesktopAntigravityAuth, DesktopCodexAuth
from .writing_desktop_editor import (
    BACKGROUND_ADVICE_ACTIONS, EDITOR_ACTION_FIELDS, HISTORY_ACTIONS, OUTLINE_ACTION, OUTLINE_DIALOGUE_ACTION,
    PREVIEW_ACTION, RETRY_ACTIONS,
    DesktopAdviceError, DesktopEditor,
)
from .writing_desktop_workspace import DesktopLocation, DesktopLocations, desktop_path, session_rows
from .writing_recent_workspaces import RecentWorkspaces, recent_workspaces_path
from .writing_request_progress import RequestProgress
from .writing_session import WritingSession

_HOST = Path("/usr/bin/osascript")
_ASSETS = Path(__file__).resolve().with_name("desktop_assets")
_READY = b'{"event":"ready"}\n'
_SHUTDOWN = b'{"event":"shutdown"}\n'
_STARTUP_SECONDS = 8.0
# One supported 8 MiB document or diff may expand by 6x in ASCII JSON.
# Match the native bridge's frame bounds and leave room for its metadata.
_REQUEST_LIMIT = 56 * 1024 * 1024
_RESPONSE_LIMIT = 56 * 1024 * 1024
# Native requests put the ID first, even if WebKit reordered message fields.
_ID_PREFIX = re.compile(rb'\s*\{\s*"id"\s*:\s*("(?:[^"\\]|\\.)*"|[0-9]+)\s*[,}]')
_DRAIN_CHUNK = 64 * 1024
_ADVICE_PROGRESS_ACTIONS = {
    "editor-ask", "editor-review", "editor-conversation-ask", "editor-conversation-review", "editor-decide",
}
_AUTH_ACTION_FIELDS = {
    "auth": set(),
    "auth-refresh": set(),
    "auth-start": set(),
    "auth-cancel": {"token"},
}
_PROVIDER_AUTH_ACTION_FIELDS = {
    "provider-auth": {"provider"},
    "provider-auth-refresh": {"provider"},
    "provider-auth-start": {"provider"},
    "provider-auth-code": {"provider", "token", "code"},
    "provider-auth-cancel": {"provider", "token"},
}
_ACTION_FIELDS = {
    "state": set(),
    "create-session": {"name"},
    "open-session": {"name"},
    "back": set(),
    "theme": {"value"},
    "model": {"value"},
    "language": {"value"},
    "timeout": {"value"},
    "advice-settings": set(),
    "advice-provider": {"agent"},
    "advice-setting": {"agent", "field", "value"},
    "progress": {"value"},
    **_AUTH_ACTION_FIELDS,
    **_PROVIDER_AUTH_ACTION_FIELDS,
    "workspace-probe": {"path"},
    "workspace-open": {"path"},
    "workspace-open-recent": {"path"},
    "workspace-initialize": {"path"},
    "workspace-inspect": set(),
    "workspace-commit-status": {"session"},
    **ARCHIVE_ACTION_FIELDS,
    **EDITOR_ACTION_FIELDS,
}


class DesktopUnavailableError(RuntimeError):
    """Report that the graphical host failed before any UI action could run."""


class _DesktopLobby:
    def __init__(self, root: Path, codex_model: str | None, *, antigravity_model: str | None = None) -> None:
        self._locations = DesktopLocations(root)
        self._auth = DesktopCodexAuth()
        self._agy_auth = DesktopAntigravityAuth()
        self._session: WritingSession | None = None
        self._retired_sessions: list[WritingSession] = []
        self._editor: DesktopEditor | None = None
        self._archive: DesktopArchive | None = None
        self._last_sessions: list[dict[str, object]] = []
        self._startup_notice: str | None = None
        self._advice = AdviceSettings(codex_model, launch_antigravity_model=antigravity_model)
        self._settings_updates: dict[Path, AdviceSettingsUpdate] = {}
        self._catalog = WritingAdviceCatalog(self.root)
        self._progress = True
        self._appearance = appearance_path()
        self._recent = RecentWorkspaces(recent_workspaces_path())
        stored = load_appearance(self._appearance)
        self._theme = stored if stored is not None else MenuTheme.LIGHT
        self._appearance_notice = (
            "저장된 화면 모드를 읽을 수 없습니다. 밝은 모드를 사용합니다." if stored is None else None
        )
        location = self._locations.active
        if location.kind in ("writing", "archive"):
            try:
                self._switch_workspace(location)
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                self._startup_notice = str(error)

    @property
    def root(self) -> Path:
        location = self._locations.active
        return location.main_root or location.path

    def close(self) -> None:
        try:
            self._detach()
            self._retry_retired_sessions()
            if self._retired_sessions:
                raise AdviceCleanupPending(ADVICE_CLEANUP_WARNING)
        finally:
            self._catalog.close()
            try:
                self._auth.close()
            finally:
                self._agy_auth.close()

    def _detach(self) -> None:
        editor, self._editor = self._editor, None
        session, self._session = self._session, None
        try:
            self._retire_attachment(editor, session)
        finally:
            if self._archive is not None:
                self._archive.cancel()

    def _retire_attachment(self, editor: DesktopEditor | None, session: WritingSession | None) -> None:
        if session is not None and all(item is not session for item in self._retired_sessions):
            self._retired_sessions.append(session)
        try:
            _close_attachment(editor, session)
        except AdviceCleanupPending:
            pass
        else:
            if session is not None:
                self._retired_sessions.remove(session)

    def _retry_retired_sessions(self) -> None:
        for session in tuple(self._retired_sessions):
            try:
                session.close()
            except AdviceCleanupPending:
                continue
            self._retired_sessions.remove(session)

    def _bind_auth(self, root: Path | None) -> None:
        excluded = () if root is None else (root.with_name(f"{root.name}{GIT_SESSION_WORKTREE_SIBLING_SUFFIX}"),)
        self._auth.bind(root, excluded=excluded)
        self._agy_auth.bind(root, excluded=excluded)

    def _open(self, name: str, *, create: bool) -> None:
        name = validate_workspace_identifier(name)
        root = self._locations.active.writing_root()
        if create and any(item.identity.session_id == name for item in WritingSession.list(root).sessions):
            raise ValueError(f"집필 세션 {name}이(가) 이미 있습니다. 로비에서 여세요.")
        replacement = self._make_session(root, name, create=create)
        new_editor = _prepare_editor(replacement)
        previous_session, self._session = self._session, replacement
        previous_editor, self._editor = self._editor, new_editor
        self._startup_notice = None
        self._retire_attachment(previous_editor, previous_session)

    def _make_session(
        self, root: Path, name: str, *, create: bool = False, settings: AdviceSettings | None = None,
    ) -> WritingSession:
        update = self._settings_updates.get(require_writing_workspace(root).main_root)
        if settings is None:
            if update is not None and update.ticket.pending:
                settings = self._advice.with_workspace_selection(update.previous)
            else:
                settings = (
                    self._advice if self._locations.active.kind == "writing" and root == self.root
                    else self._advice.for_workspace(root)
                )
        discovery = self._catalog.snapshot()
        settings = settings.for_catalog(discovery)
        profiles = settings.profiles(root)
        owner = WritingSession.create if create else WritingSession
        return owner(
            root, name,
            profiles=profiles,
            language_by_agent=settings.languages(),
            timeout_seconds=settings.timeout_seconds,
            availability=settings.availability_for(profiles),
            refresh_profiles=partial(settings.execution_after_catalog, root, self._catalog.snapshot)
            if discovery is None else None,
            **({"settings_ticket": update.ticket} if update is not None and update.ticket.pending else {}),
        )

    def _switch_workspace(self, location: DesktopLocation) -> None:
        session: WritingSession | None = None
        editor: DesktopEditor | None = None
        archive: DesktopArchive | None = None
        sessions: list[dict[str, object]] = []
        if location.kind == "writing":
            root = location.writing_root()
            sessions = session_rows(location)
            update = self._settings_updates.get(root)
            confirmed = update.reconcile() if update is not None and update.ticket.pending else None
            if update is not None and update.ticket.pending:
                settings = self._advice.with_workspace_selection(confirmed or update.previous)
            else:
                settings = self._advice.for_workspace(root, self._catalog.snapshot())
            if location.session is not None:
                session = self._make_session(location.path, location.session, settings=settings)
                editor = _prepare_editor(session)
        elif location.kind == "archive":
            settings = AdviceSettings(
                self._advice.launch_model, self._advice.model_override, self._advice.language_override,
                launch_antigravity_model=self._advice.launch_antigravity_model,
            )
            archive = DesktopArchive(location, self._make_session)
        else:
            raise ValueError(location.error or "초기화된 집필 워크스페이스 또는 v2 보관함을 선택하세요.")

        # Publish only after the complete new attachment is available.
        previous_editor, self._editor = self._editor, editor
        previous_session, self._session = self._session, session
        previous_archive, self._archive = self._archive, archive
        self._locations.activate(location)
        self._advice = settings
        if location.kind == "writing" and update is not None and confirmed is not None:
            update.ticket.settle()
            self._settings_updates.pop(root, None)
        self._bind_auth(location.main_root if location.kind == "writing" else None)
        self._last_sessions = sessions
        self._startup_notice = None
        try:
            self._retire_attachment(previous_editor, previous_session)
        finally:
            if previous_archive is not None:
                previous_archive.cancel()
        if location.kind == "writing":
            self._recent.record(root)

    def _open_recent_workspace(self, value: object) -> DesktopLocation:
        if self._session is not None or self._editor is not None or self._archive is not None:
            raise ValueError("최근 워크스페이스를 열기 전에 워크스페이스 로비로 돌아가세요.")
        if not isinstance(value, str) or not any(str(path) == value for path in self._recent.entries):
            raise ValueError("이 최근 워크스페이스는 더 이상 목록에 없습니다. 워크스페이스 열기로 선택하세요.")
        path = Path(value)
        current = self._locations.active
        if current.kind == "writing" and path == current.main_root:
            return current
        try:
            location = self._locations.probe(value)
            if location.kind != "writing" or location.path != path or location.main_root != path or location.session is not None:
                raise ValueError(location.error or "이 폴더는 더 이상 v3 기본 워크스페이스가 아닙니다.")
            self._switch_workspace(location)
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            raise ValueError(f"최근 워크스페이스를 열 수 없습니다. {error} 다시 시도하거나 워크스페이스 열기를 사용하세요.") from error
        return location

    def _inspect_workspace(self) -> dict[str, object]:
        location = self._locations.active
        sessions = manuscripts = 0
        if location.kind == "writing":
            sessions = len(session_rows(location))
            if self._session is not None:
                manuscripts = len(self._session.manuscripts())
        elif self._archive is not None:
            archive = self._archive.dispatch("archive-list", {})["sessions"]
            sources = self._archive.dispatch("archive-copy-sources", {})["paths"]
            assert isinstance(archive, list) and isinstance(sources, tuple)
            sessions, manuscripts = len(archive), len(sources)
        return {**location.describe(), "sessions": sessions, "manuscripts": manuscripts,
                "session": location.session if self._session is None else self._session.session_id}

    def _commit_status(self, name: str) -> dict[str, object]:
        name = validate_workspace_identifier(name)
        result = WritingSession.inspect_commit(self._locations.active.writing_root(), name)
        return {
            "session": name,
            "state": "no_pending_commit" if result is None else result.state.value,
            "commit": None if result is None else result.commit_id,
            "preview_id": None if result is None else result.preview_id,
            "settlement_required": result is not None and result.settlement_required,
        }

    def _reconcile_advice(self, *, accept_current: bool = False) -> bool:
        location = self._locations.active
        if location.kind != "writing":
            return True
        root = location.writing_root()
        update = self._settings_updates.get(root)
        if update is None:
            return True
        if not update.ticket.pending:
            self._settings_updates.pop(root, None)
            return True
        confirmed = update.reconcile(accept_current=accept_current)
        if confirmed is None:
            return False
        restored = self._advice.with_workspace_selection(confirmed)
        if self._session is not None:
            profiles = restored.profiles(root)
            self._session.update_advice_settings(
                profiles, restored.languages(), timeout_seconds=restored.timeout_seconds,
                availability=restored.availability_for(profiles), ticket=update.ticket,
            )
        self._advice = restored
        update.ticket.settle()
        self._settings_updates.pop(root, None)
        return True

    def _refresh_advice(self, root: Path) -> bool:
        refreshed = self._advice.refreshed_for_workspace(root)
        if refreshed is None:
            return False
        if refreshed is self._advice:
            return True
        update = AdviceSettingsUpdate.begin(root, self._advice, refreshed)
        try:
            self._settings_updates[root] = update
            if self._session is not None:
                profiles = refreshed.profiles(root)
                self._session.update_advice_settings(
                    profiles, refreshed.languages(), timeout_seconds=refreshed.timeout_seconds,
                    availability=refreshed.availability_for(profiles), ticket=update.ticket,
                )
            self._advice = refreshed
            update.ticket.settle()
            self._settings_updates.pop(root, None)
        except BaseException as error:
            update.ticket.abort_before_write()
            try:
                self._reconcile_advice()
            except Exception as recovery_error:
                error.add_note(f"Settings reconciliation failed: {type(recovery_error).__name__}")
            raise
        return True

    def _apply_advice(self, updated: AdviceSettings, *, persist: bool = False) -> None:
        location = self._locations.active
        outstanding = self._settings_updates.get(location.writing_root()) if location.kind == "writing" else None
        if outstanding is not None and outstanding.ticket.pending:
            self._reconcile_advice()
            raise ValueError("설정 저장 상태를 확인한 뒤 원하는 설정을 다시 선택하세요.")
        discovery = self._catalog.snapshot()
        updated = updated.for_catalog(discovery)
        if updated == self._advice:
            return
        saved = updated
        save = None
        update = None
        try:
            if persist and self._locations.active.kind == "writing":
                root = self._locations.active.writing_root()
                update = AdviceSettingsUpdate.begin(root, self._advice, updated)
                self._settings_updates[root] = update

                def save() -> None:
                    nonlocal saved
                    assert update is not None
                    saved = update.save()
            if self._session is not None:
                profiles = updated.profiles(self.root)
                self._session.update_advice_settings(
                    profiles, updated.languages(), timeout_seconds=updated.timeout_seconds,
                    availability=updated.availability_for(profiles), persist=save,
                    refresh_profiles=partial(updated.execution_after_catalog, self.root, self._catalog.snapshot)
                    if discovery is None else None,
                    **({"ticket": update.ticket} if update is not None else {}),
                )
            elif save is not None:
                save()
            self._advice = saved
            if update is not None:
                update.ticket.settle()
                self._settings_updates.pop(root, None)
        except BaseException as error:
            if update is not None:
                update.ticket.abort_before_write()
                try:
                    recovered = self._reconcile_advice()
                except Exception as recovery_error:
                    error.add_note(f"Settings reconciliation failed: {type(recovery_error).__name__}")
                else:
                    if (recovered and isinstance(error, PreferenceWriteUncertain)
                            and update.ticket.observation[0] is PreferenceCommitState.COMMITTED):
                        return
            raise

    def _advice_settings(self, *, recheck: bool = False) -> dict[str, object]:
        if not self._reconcile_advice(accept_current=recheck):
            raise ValueError("설정 저장 여부를 확인할 수 없습니다. 다시 확인하세요.")
        root = self._locations.active.writing_root()
        if recheck:
            self._retry_retired_sessions()
            if self._session is not None:
                self._session.retry_advice_cleanup()
        refresh_warning = ("저장된 설정을 확인하지 못해 이전 값을 유지합니다."
                           if recheck and not self._refresh_advice(root) else None)
        discovery = self._catalog.snapshot()
        catalog = discovery.catalog if discovery is not None else None
        agents = self._advice.agent_choices(root)
        observations = {
            str(agent["agent"]): self._catalog.antigravity_snapshot(
                root, agent["model"], retry_failed=recheck, refresh=recheck,
            )
            for agent in agents if agent["provider"] == "antigravity"
        }
        _, availability, qualified = self._advice.execution_with_qualified_catalogs(
            root, tuple(observations.values()),
        )
        observations = dict(zip(observations, qualified, strict=True))

        def catalog_models(value: ProviderCatalog | None) -> list[dict[str, object]]:
            models = value.models if value is not None else ()
            return [{
                "identity": model.identity, "label": model.label, "defaultEffort": model.default_effort,
                "efforts": [{"identity": effort.identity, "label": effort.label} for effort in model.efforts],
            } for model in models]

        result: dict[str, object] = {
            "agents": agents,
            "timeoutSeconds": self._advice.timeout_seconds,
            "catalogState": discovery.state.value if discovery is not None else "loading",
            "models": catalog_models(catalog),
        }
        if observations:
            result["catalogsByAgent"] = {
                str(agent["agent"]): {
                    "provider": agent["provider"],
                    "availability": availability[str(agent["agent"])].state.value,
                    "state": (observations[str(agent["agent"])].state.value
                              if observations[str(agent["agent"])] is not None else "loading"),
                    "effortModel": (observations[str(agent["agent"])].effort_model
                                    if observations[str(agent["agent"])] is not None else None),
                    "models": catalog_models(observations[str(agent["agent"])].catalog
                                             if observations[str(agent["agent"])] is not None else None),
                }
                for agent in agents if agent["provider"] == "antigravity"
            }
        if refresh_warning is not None:
            result["refreshWarning"] = refresh_warning
        if self._retired_sessions or (self._session is not None and self._session.advice_cleanup_pending):
            result["cleanupWarning"] = ADVICE_CLEANUP_WARNING
        return result

    def _dispatch(self, action: str, data: dict[str, object]) -> dict[str, object] | None:
        if action in _AUTH_ACTION_FIELDS:
            return self._auth.dispatch(action, data.get("token"))
        if action in _PROVIDER_AUTH_ACTION_FIELDS:
            provider = data["provider"]
            if provider not in ("codex", "antigravity"):
                raise ValueError("인증할 제공자를 선택하세요.")
            operation = action.removeprefix("provider-")
            if provider == "codex":
                if operation == "auth-code":
                    raise ValueError("Codex 로그인에는 Google 인증 코드를 사용할 수 없습니다.")
                result = self._auth.dispatch(operation, data.get("token"))
                return {**result, "provider": provider, "attempt": self._auth.attempt}
            return {**self._agy_auth.dispatch(operation, data.get("token"), data.get("code")), "provider": provider}
        if action in ARCHIVE_ACTION_FIELDS:
            if self._archive is None:
                raise ValueError("먼저 읽기 전용 v2 보관함을 여세요.")
            return self._archive.dispatch(action, data)
        if action in EDITOR_ACTION_FIELDS:
            if self._editor is None:
                raise ValueError("편집기를 사용하기 전에 집필 세션을 여세요.")
            return self._editor.dispatch(action, data)
        location = self._locations.active
        if location.kind != "writing" and action in ("create-session", "open-session", "workspace-commit-status"):
            raise ValueError(location.error or "먼저 집필 워크스페이스를 여세요.")
        match action:
            case "workspace-open-recent":
                return self._open_recent_workspace(data["path"]).describe()
            case "workspace-probe":
                return self._locations.probe(data["path"]).describe()
            case "workspace-open" | "workspace-initialize":
                if (action == "workspace-initialize" and self._archive is not None
                        and desktop_path(data["path"]).is_relative_to(self.root)):
                    raise ValueError("읽기 전용 보관함 외부에서 새 워크스페이스를 선택하세요.")
                location = (self._locations.probe(data["path"]) if action == "workspace-open"
                            else self._locations.initialize(data["path"]))
                self._switch_workspace(location)
                return location.describe()
            case "workspace-inspect":
                return self._inspect_workspace()
            case "workspace-commit-status":
                return self._commit_status(_short_text(data["session"]))
            case "create-session" | "open-session":
                self._open(_short_text(data["name"]), create=action == "create-session")
            case "back":
                self._auth.reset()
                self._agy_auth.reset()
                self._detach()
            case "theme":
                theme = MenuTheme(_short_text(data["value"]))
                save_appearance(self._appearance, theme)
                self._theme, self._appearance_notice = theme, None
            case "model" | "language":
                self._apply_advice(self._advice.update([action, _short_text(data["value"])]))
            case "timeout":
                self._apply_advice(self._advice.update_timeout(data["value"]), persist=True)
            case "advice-settings":
                return self._advice_settings(recheck=data.get("recheck") is True)
            case "advice-provider":
                root = location.writing_root()
                update = self._settings_updates.get(root)
                if update is not None and update.ticket.pending:
                    raise ValueError("설정 저장 여부를 확인할 수 없습니다. 다시 확인하세요.")
                agent = _short_text(data["agent"])
                if self._session is not None:
                    provider = self._session.advice_provider(agent)
                else:
                    profile = self._advice.profiles(root).get(agent)
                    provider = profile.provider if profile is not None else None
                if provider is None:
                    raise ValueError("현재 에이전트 설정을 확인하세요.")
                return {"provider": provider}
            case "advice-setting":
                root = location.writing_root()
                value = data["value"]
                agent = _short_text(data["agent"])
                field = _short_text(data["field"])
                discovery = self._catalog.snapshot()
                if field in ("model", "effort"):
                    profile = self._advice.profiles(root).get(agent)
                    if profile is not None and profile.provider == "antigravity":
                        discovery = self._catalog.antigravity_snapshot(root, profile.model)
                self._apply_advice(self._advice.update_agent(
                    root, agent, field, None if value is None else _short_text(value), discovery,
                    observe_model=partial(self._catalog.antigravity_snapshot, root, refresh=True, wait=True),
                ), persist=True)
            case "progress":
                value = data["value"]
                if type(value) is not bool:
                    raise ValueError("진행 설정에는 불리언 값이 필요합니다.")
                self._progress = value
        return None

    def _state(self, error: str | None, *, admitted_rows: bool = False) -> dict[str, object]:
        sessions, manuscripts = [], []
        model = self._advice.model_override or self._advice.launch_model or "default"
        language = self._advice.language_override or "default"
        location = self._locations.active
        update = self._settings_updates.get(location.writing_root()) if location.kind == "writing" else None
        recheck = "설정 저장 여부를 확인할 수 없습니다. 에이전트 설정을 다시 열어 확인하세요." if (
            update is not None and update.ticket.pending
        ) else None
        cleanup = (ADVICE_CLEANUP_WARNING if self._retired_sessions or (
            self._session is not None and self._session.advice_cleanup_pending) else None)
        notice = error or recheck or cleanup or self._startup_notice or location.error or self._appearance_notice
        if location.kind == "writing":
            sessions = [{**row, "state": "unavailable", "ready": False} for row in self._last_sessions]
            try:
                sessions = self._last_sessions if admitted_rows else session_rows(location)
                self._last_sessions = sessions
                if self._session is not None:
                    manuscripts = list(self._session.manuscripts())
                if self._advice.model_override is None or self._advice.language_override is None:
                    settings = self._advice.for_catalog(self._catalog.snapshot())
                    model_line, language_line, _ = settings.lines(self.root, [])
                    if self._advice.model_override is None:
                        model = model_line.partition(" · ")[2] or model
                    if self._advice.language_override is None:
                        language = language_line.partition(" · ")[2] or language
            except (StoryWritingAgentsError, OSError, ValueError) as problem:
                notice = notice or str(problem)
        workspace = self._locations.state()
        workspace["recentWorkspaces"] = [
            {"path": str(path), "name": path.name or str(path),
             "current": location.kind == "writing" and path == location.main_root}
            for path in self._recent.entries
        ]
        return {
            "workspace": workspace,
            "sessions": sessions,
            "session": None if self._session is None else self._session.session_id,
            "manuscripts": manuscripts,
            "theme": self._theme.value,
            "model": model,
            "language": language,
            "modelOverride": self._advice.model_override or self._advice.launch_model,
            "languageOverride": self._advice.language_override,
            "timeoutSeconds": self._advice.timeout_seconds,
            "progress": self._progress,
            "notice": notice,
        }

    def receive(
        self, raw: bytes, *, on_progress: Callable[[dict[str, object]], None] | None = None,
    ) -> dict[str, object]:
        previous_location = self._locations.active
        identifier = None
        action = None
        result = None
        error = None
        warning = None
        try:
            message = json.loads(raw)
            if not isinstance(message, dict):
                raise ValueError("잘못된 데스크톱 요청입니다.")
            identifier = _request_id(message.get("id"))
            action, data = message.get("action"), message.get("data")
            if (message.keys() != {"id", "action", "data"} or not isinstance(action, str)
                    or action not in _ACTION_FIELDS or not isinstance(data, dict)
                    or (data.keys() != _ACTION_FIELDS[action] and not (
                        action in RETRY_ACTIONS and data.keys() == _ACTION_FIELDS[action] - {"retry_of_request_id"}
                    ) and not (
                        action == "advice-settings" and data.keys() == {"recheck"} and data["recheck"] is True
                    ))):
                raise ValueError("알 수 없는 데스크톱 작업이거나 필드가 잘못되었습니다.")
            if on_progress is not None and action in _ADVICE_PROGRESS_ACTIONS:
                progress = RequestProgress(on_update=lambda snapshot: on_progress({
                    "id": identifier, "progress": "request_progress", "snapshot": snapshot,
                }))
                with progress.observe():
                    result = self._dispatch(action, data)
            else:
                result = self._dispatch(action, data)
        except DesktopAdviceError as problem:
            error = str(problem)
            warning = problem
        except (StoryWritingAgentsError, OSError, ValueError, RecursionError) as problem:
            error = str(problem)
        response = {"id": identifier, "ok": error is None}
        if not isinstance(action, str) or (
                action not in _PROVIDER_AUTH_ACTION_FIELDS and action != "advice-provider"
                and action not in (PREVIEW_ACTION, OUTLINE_ACTION, OUTLINE_DIALOGUE_ACTION)
                and action not in HISTORY_ACTIONS and action not in BACKGROUND_ADVICE_ACTIONS
                and action not in ARCHIVE_BACKGROUND_ACTIONS):
            # A main-workspace switch already verified its inventory in this request.
            admitted = error is None and self._locations.active is not previous_location and self._session is None
            response["state"] = self._state(error, admitted_rows=admitted)
        elif (action == "editor-command-poll" and isinstance(result, dict)
              and result.get("state") != "running"):
            # File effects occur after the initial bridge response; publish their current inventory now.
            response["state"] = self._state(error)
        if result is not None:
            response["result"] = result
        if error is not None:
            response["error"] = error
        if warning is not None:
            response["history_warnings"] = warning.history_warnings
            response["history_warning"] = warning.history_warning
        return response


def _prepare_editor(session: WritingSession) -> DesktopEditor:
    try:
        return DesktopEditor(session)
    except BaseException:
        session.close()
        raise


def _close_attachment(editor: DesktopEditor | None, session: WritingSession | None) -> None:
    try:
        if editor is not None:
            editor.cancel_pending_file_command()
    finally:
        try:
            if session is not None:
                session.close()
        finally:
            if editor is not None:
                editor.close()


def _request_id(value: object) -> str | int:
    if isinstance(value, str) and 0 < len(value) <= 64:
        return value
    if type(value) is int and 0 <= value <= ((1 << 53) - 1):
        return value
    raise ValueError("잘못된 데스크톱 요청 ID입니다.")


def _short_text(value: object) -> str:
    if isinstance(value, str) and 0 < len(value) <= 256:
        return value
    raise ValueError("이 데스크톱 작업에는 짧은 텍스트 값이 필요합니다.")


def _oversized_id(prefix: bytes) -> str | int | None:
    match = _ID_PREFIX.match(prefix, 0, 1024)
    if match is not None:
        try:
            return _request_id(json.loads(match[1]))
        except ValueError:
            pass
    return None


def _encode_reply(reply: dict[str, object]) -> bytes:
    return json.dumps(reply, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


def _serve(lobby: _DesktopLobby, requests: BinaryIO, responses: BinaryIO) -> None:
    def send_progress(message: dict[str, object]) -> None:
        responses.write(_encode_reply(message))
        responses.flush()

    while line := requests.readline(_REQUEST_LIMIT + 1):
        if len(line) > _REQUEST_LIMIT or not line.endswith(b"\n"):
            identifier = _oversized_id(line)
            while line and not line.endswith(b"\n"):
                line = requests.readline(_DRAIN_CHUNK)
            reply = {"id": identifier, "ok": False, "error": "데스크톱 요청이 메시지 크기 제한을 초과했습니다."}
        else:
            reply = lobby.receive(line, on_progress=send_progress)
        response = _encode_reply(reply)
        if len(response) > _RESPONSE_LIMIT:
            response = _encode_reply({
                "id": reply["id"], "ok": False, "error": "데스크톱 응답이 메시지 크기 제한을 초과했습니다.",
            })
        responses.write(response)
        responses.flush()


def _stop(process: subprocess.Popen[bytes]) -> None:
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run_writing_desktop(
    root: Path, *, codex_model: str | None = None, antigravity_model: str | None = None,
) -> int:
    """Run the locally packaged graphical lobby without a listening service."""
    if sys.platform != "darwin":
        raise DesktopUnavailableError("Story 그래픽 창은 macOS에서 사용할 수 있습니다.")
    entry = _ASSETS / "index.html"
    host = _ASSETS / "host.js"
    if not entry.is_file() or not host.is_file():
        raise DesktopUnavailableError("패키지에 포함된 Story 창이 불완전합니다.")
    with TemporaryDirectory(prefix="story-window-") as rules:
        try:
            process = subprocess.Popen(
                [str(_HOST), "-l", "JavaScript", str(host), str(entry), rules],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            )
        except OSError as error:
            raise DesktopUnavailableError("macOS Story 창을 시작할 수 없습니다.") from error
        assert process.stdin is not None and process.stdout is not None
        try:
            if not select.select([process.stdout], [], [], _STARTUP_SECONDS)[0]:
                raise DesktopUnavailableError("macOS Story 창이 준비되지 않았습니다.")
            if process.stdout.readline(len(_READY) + 1) != _READY:
                raise DesktopUnavailableError("macOS Story 창에서 로컬 페이지를 불러올 수 없습니다.")
            lobby = (_DesktopLobby(root, codex_model) if antigravity_model is None else
                     _DesktopLobby(root, codex_model, antigravity_model=antigravity_model))
            try:
                _serve(lobby, process.stdout, process.stdin)
            except BrokenPipeError:
                # Closing the window can end the input pipe while a reply is in flight.
                pass
            finally:
                lobby.close()
        finally:
            try:
                if process.poll() is None:
                    process.stdin.write(_SHUTDOWN)
                    process.stdin.flush()
            except BrokenPipeError:
                pass
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            process.stdout.close()
            _stop(process)
        return 0 if process.returncode == 0 else 2
