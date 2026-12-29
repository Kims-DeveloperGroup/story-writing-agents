"""Interactive entry for direct local writing through the borrowed terminal."""

from __future__ import annotations

import sys
from asyncio import Runner
from collections.abc import Awaitable, Mapping
from functools import partial
from pathlib import Path
from time import sleep
from typing import TYPE_CHECKING, Protocol, cast

from .errors import StoryWritingAgentsError, WorkspaceFormatError
from .git.session_contracts import GIT_SESSION_WORKTREE_SIBLING_SUFFIX, GitSessionResourceState
from .interactive_terminal import (
    AdvisoryProgressRequest,
    Choice,
    ControlOutcomeKind,
    ExternalViewUnavailableError,
    InteractiveAdvisoryProgress,
    InteractiveChoiceMenu,
    InteractiveExternalViewer,
    InteractiveInputLifecycle,
    InteractivePromptInput,
    InteractiveSemanticOutput,
    InteractiveTerminal,
    MenuTheme,
    Notice,
    Prompt,
    build_stream_terminal,
)
from .interactive_terminal.selected_commit_view import SelectedCommitView
from .provider_catalog import ProviderCatalogState
from .workspace.schema import validate_workspace_identifier
from .workspace.session_resources import require_ready_session_resources
from .workspace.writing_workspace import initialize_writing_workspace, require_writing_workspace, workspace_format
from .writing_advice import AdviceMessage
from .writing_advice_availability import AvailabilityState
from .writing_advice_catalog import WritingAdviceCatalog
from .writing_command_requests import WritingCommandRequests
from .writing_command_terminal import run_file_command
from .writing_advisory_host import ADVICE_CLEANUP_WARNING, AdviceCleanupPending
from .writing_archive import archive_markdown_paths, prepare_archive_copy, read_archive_markdown
from .writing_archive_terminal import run_archive_terminal
from .writing_cli_appearance import appearance_path, load_appearance, save_appearance
from .writing_ui_text import command_message, role_label, status_label, warning_heading, warning_label
from .writing_cli_settings import AdviceSettings, AdviceSettingsUpdate
from .writing_advice_preferences import PreferenceCommitState, PreferenceWriteUncertain
from .writing_commands import (
    CommandDecision,
    CommandStatus,
    DecisionChoice,
    AuthoringTarget,
    CreateManuscript,
    OpenDocument,
    SaveDocument,
    WritingArguments,
)
from .writing_desktop_auth import DesktopAntigravityAuth, DesktopCodexAuth
from .writing_editor_canvas import EditorCanvas
from .writing_lobby_view import (
    LobbySelection, LobbySession, LobbySettings, WritingWaitScreen, confirm_story_quit, run_lobby, run_lobby_settings,
    run_writing_wait,
)
from .writing_recent_workspaces import RecentWorkspaces, recent_workspaces_path
from .writing_session import WritingSession

if TYPE_CHECKING:
    from .writing_editor_view import WritingEditorView

_EDITOR_HELP = (
    "F2 문서 · F3 전문가 · F4 질문",
    "F5 저장본 검토 · F6 참고 자료 · F7 에이전트",
    "Ctrl+O 에이전트 메뉴 · F9 저장 · F10 파일 메뉴",
    "Tab 또는 방향키로 동작을 선택하고 Enter 또는 클릭으로 실행하세요.",
)


class _SecretInputHost(Protocol):
    def terminal_size(self) -> tuple[int, int]: ...
    def color_enabled(self) -> bool: ...
    def present(self, frame: str) -> None: ...
    def read_event(self) -> str | None: ...


class _Terminal:
    def __init__(self, terminal: InteractiveTerminal) -> None:
        self.terminal = terminal
        self._prompt = InteractivePromptInput(terminal)
        self._choice_menu = InteractiveChoiceMenu(terminal)
        self._progress = InteractiveAdvisoryProgress(terminal)
        self._output = InteractiveSemanticOutput(terminal)

    def ask(self, label: str) -> str | None:
        result = self._prompt.read_prompt(Prompt(label))
        return result.text if result.kind is ControlOutcomeKind.COMMIT else None

    def ask_secret(self, *, theme: MenuTheme) -> str | None:
        """Read a Google code on the borrowed terminal without painting its bytes."""
        result = None

        def visit(host: _SecretInputHost) -> None:
            nonlocal result
            value = ""
            while True:
                columns, rows = host.terminal_size()
                canvas = EditorCanvas(max(1, columns - 1), max(1, rows), theme, host.color_enabled())
                canvas.put(1, 2, "Google 인증 코드", ink="accent", bold=True)
                canvas.put(3, 2, "•" * min(len(value), max(1, columns - 5)))
                canvas.put(5, 2, "Enter/F9 확인 · Esc 취소", ink="muted")
                host.present(canvas.render())
                event = host.read_event()
                if event == "key\tinterrupt":
                    raise KeyboardInterrupt
                if event in (None, "key\teof", "key\tescape", "key\tctrl_q"):
                    return
                if event in ("key\tenter", "key\tf9") and value:
                    result = value
                    return
                if event == "key\tbackspace":
                    value = value[:-1]
                elif event == "key\tctrl_u":
                    value = ""
                elif event.startswith("text\t"):
                    entered = event.partition("\t")[2]
                    if len(value) + len(entered) <= 4096 and all("!" <= character <= "~" for character in entered):
                        value += entered

        try:
            InteractiveExternalViewer(self.terminal).open(visit, transient_only=True, editor_keys=True)
        except ExternalViewUnavailableError:
            return None
        return result

    def choose(
        self, title: str, choices: tuple[Choice, ...], *,
        theme: MenuTheme, selected_id: str | None = None, highlighted_id: str | None = None,
        space_select: bool = False,
        shortcuts: Mapping[str, str] | None = None,
    ) -> str | None:
        outcome = self._choice_menu.read(
            title, choices, theme=theme, selected_id=selected_id, highlighted_id=highlighted_id,
            space_select=space_select,
            show_shortcuts=True, shortcuts=shortcuts,
        )
        if outcome.kind is ControlOutcomeKind.INTERRUPT:
            raise KeyboardInterrupt
        return outcome.text

    def confirm(
        self, title: str, text: str, choice: str, shortcut: str, *, theme: MenuTheme, back_label: str = "취소",
    ) -> bool:
        try:
            return SelectedCommitView(self.terminal, theme=theme).confirm(
                title, text, choice, shortcut, show_shortcuts=True, back_label=back_label,
            )
        except ExternalViewUnavailableError:
            self.show(text)
            return self.choose(
                title, (Choice("cancel", back_label), Choice("approve", choice)), theme=theme,
            ) == "approve"

    def show(self, message: str) -> None:
        self._output.write_component(Notice(message))

    async def run_advice(self, operation: Awaitable[AdviceMessage], agent: str) -> AdviceMessage:
        self._progress.begin((AdvisoryProgressRequest(agent, "writing-advice", "집필 조건 검토"),))
        return cast(AdviceMessage, await self._progress.run(operation))


def _submit(
    ui: _Terminal, session: WritingSession, runner: Runner, command: WritingArguments, *,
    theme: MenuTheme,
):
    antigravity, generation = session.file_command_route()
    if antigravity:
        requests = WritingCommandRequests(runner)
        snapshot = requests.start(lambda: session.submit(
            command, interactive_authentication=True, expected_advice_generation=generation,
        ))
        outcome = run_file_command(ui.terminal, theme, requests, snapshot)
    else:
        outcome = runner.run(session.submit(
            command, run_advice=ui.run_advice, expected_advice_generation=generation,
        ))
    pending = outcome.result.pending_id
    if pending is None:
        return outcome
    lines = []
    if message := command_message(outcome.result.message, outcome.result.status):
        lines.append(message)
    for warning in outcome.result.warnings:
        location = warning.path if warning.line is None else f"{warning.path}:{warning.line}"
        reason = warning_label(warning.code.value)
        lines.append(" · ".join(filter(None, (reason, location, warning.related_path, warning_heading(warning.heading)))))
    if outcome.advice:
        lines.append(f"총괄 · {outcome.advice.response_text}")
    for line in lines:
        ui.show(line)
    try:
        ignore = ui.confirm("경고 확인", "\n".join(lines), "한 번 무시", "i", theme=theme)
    except KeyboardInterrupt:
        runner.run(session.decide(CommandDecision(pending, DecisionChoice.CANCEL)))
        raise
    return runner.run(session.decide(CommandDecision(
        pending, DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL,
    )))


def _retry_retired_sessions(sessions: list[WritingSession]) -> None:
    for session in tuple(sessions):
        try:
            session.close()
        except AdviceCleanupPending:
            continue
        sessions.remove(session)


def _prompt_path(ui: _Terminal, label: str) -> Path | None:
    value = ui.ask(label)
    if not value:
        return None
    try:
        return Path(value).expanduser().absolute()
    except RuntimeError as error:
        raise ValueError("접근 가능한 워크스페이스 경로를 선택하세요.") from error


def _confirm_initialize(root: Path, ui: _Terminal, theme: MenuTheme) -> bool:
    if not ui.confirm(
        "집필 워크스페이스 초기화", f"워크스페이스 위치 · {root}",
        "워크스페이스 초기화", "i", theme=theme,
    ):
        return False
    initialize_writing_workspace(root)
    return True


def _choose_workspace(ui: _Terminal) -> Path | None:
    path = _prompt_path(ui, "워크스페이스 폴더")
    if path is not None and workspace_format(path) == 3:
        require_writing_workspace(path)
    return path


def _require_recent_workspace(path: Path) -> Path:
    workspace = require_writing_workspace(path)
    if workspace.root != path or workspace.main_root != path or workspace.session_id is not None:
        raise ValueError("이 폴더는 더 이상 v3 기본 워크스페이스가 아닙니다.")
    return workspace.main_root


def _recent_choices(entries: tuple[Path, ...], current: Path | None = None) -> tuple[Choice, ...]:
    return tuple(
        Choice(f"recent:{index}", f"{'현재 · ' if path == current else ''}{path}",
               enabled=path != current)
        for index, path in enumerate(entries)
    )


def _copy_from_archive(
    root: Path, ui: _Terminal, theme: MenuTheme, preferred: Path | None = None,
) -> None:
    paths = archive_markdown_paths(root)
    if not paths:
        ui.show("저장된 Markdown 문서 없음.")
        return
    source = ui.choose("저장된 v2 Markdown 선택", tuple(Choice(path, path) for path in paths), theme=theme)
    if source is None:
        return
    options = (Choice("other", "다른 워크스페이스 폴더 선택"), Choice("cancel", "뒤로"))
    if preferred is not None:
        options = (Choice("known", preferred.name), *options)
    selected = ui.choose("v3 워크스페이스 선택", options, theme=theme)
    if selected in (None, "cancel"):
        return
    target = preferred if selected == "known" else _prompt_path(ui, "대상 v3 워크스페이스 폴더")
    if target is None:
        return
    workspace = require_writing_workspace(target)
    sessions = tuple(
        item.identity.session_id for item in WritingSession.list(workspace.main_root).sessions
        if item.state is GitSessionResourceState.READY
        and (workspace.session_id is None or item.identity.session_id == workspace.session_id)
    )
    if not sessions:
        ui.show("대상 워크스페이스에 준비된 집필 세션 없음.")
        return
    name = ui.choose("v3 집필 세션 선택", tuple(Choice(item, item) for item in sessions), theme=theme)
    if name is None:
        return
    choice = ui.choose(
        "복사 대상",
        (
            Choice("same", "같은 상대 경로 사용"),
            Choice("manuscript", "새 원고 경로"),
            Choice("core", "빈 핵심 문서 선택"),
        ),
        theme=theme,
    )
    if choice is None:
        return
    with WritingSession(workspace.main_root, name) as session, Runner() as runner:
        destination = source
        if choice == "manuscript":
            destination = ui.ask("새 원고 경로")
            if destination:
                destination = CreateManuscript(destination).path
        elif choice == "core":
            empty = tuple(
                Choice(mode.value, {"GLOBAL_OUTLINE": "전체 개요", "PART_OUTLINES": "부별 개요", "CHARACTER_SHEETS": "인물 설정", "NARRATIVE_RULES": "서사 규칙"}[mode.name])
                for mode in AuthoringTarget if mode is not AuthoringTarget.MANUSCRIPT
                and session.load_document(mode.value).text in (None, "")
            )
            if not empty:
                ui.show("이 세션에 빈 핵심 문서 없음.")
                return
            destination = ui.choose("빈 핵심 문서", empty, theme=theme)
        if not destination:
            return
        content = read_archive_markdown(root, source)
        command = prepare_archive_copy(session.load_document(destination), content)
        worktree = require_ready_session_resources(workspace.main_root, name).identity.worktree_root
        detail = "\n".join((f"V2 · {source}", f"V3 · {worktree / destination}", f"대상 세션 · {name}"))
        if not ui.confirm(
            "Markdown 복사 확인", detail, "v3 복사 확인", "F9", theme=theme, back_label="뒤로",
        ):
            return
        outcome = _submit(ui, session, runner, command, theme=theme)
        if outcome.result.status is CommandStatus.COMPLETED:
            ui.show(f"보관함 복사본 저장됨 · {destination}")
            ui.choose(
                "Markdown을 v3에 복사했습니다.",
                (
                    Choice("session", f"대상 세션 · {name}", enabled=False),
                    Choice("destination", destination, enabled=False),
                    Choice("done", "완료"),
                ),
                theme=theme, selected_id="done",
            )
        else:
            ui.show(command_message(outcome.result.message, outcome.result.status) or status_label(outcome.result.status))


class _WritingMenu:
    def __init__(
        self, root: Path, ui: _Terminal, settings: AdviceSettings, *,
        preference: Path, theme: MenuTheme, catalog: WritingAdviceCatalog,
        recent: RecentWorkspaces | None = None,
        settings_updates: dict[Path, AdviceSettingsUpdate] | None = None,
        retired_sessions: list[WritingSession] | None = None,
    ) -> None:
        self.root = root
        self.ui = ui
        self.settings = settings
        self._settings_updates = {} if settings_updates is None else settings_updates
        update = self._settings_updates.get(root)
        if update is not None and update.ticket.pending:
            self.settings = self.settings.with_workspace_selection(update.previous)
        self._retired_sessions = [] if retired_sessions is None else retired_sessions
        self.catalog = catalog
        self._appearance_path = preference
        self._theme = theme
        self._retained = WritingWaitScreen(root.name)
        self.session: WritingSession | None = None
        self.last_session_id: str | None = None
        self._recent = recent
        self._admitted = False
        self._settings_auth_agent: str | None = None
        self._reconcile_settings()

    def _record_workspace(self) -> None:
        if not self._admitted and self._recent is not None:
            self._recent.record(self.root)
            self._admitted = True

    def _session_lines(self) -> tuple[str, ...]:
        return tuple(
            f"{item.identity.session_id}  ·  {status_label(item.state.value)}"
            for item in WritingSession.list(self.root).sessions
        ) or ("집필 세션 없음. 새 세션을 선택하여 생성하세요.",)

    def _replace_session(self, replacement: WritingSession | None) -> None:
        previous, self.session = self.session, replacement
        if previous is not None:
            if all(item is not previous for item in self._retired_sessions):
                self._retired_sessions.append(previous)
            try:
                previous.close()
            except AdviceCleanupPending:
                pass
            else:
                self._retired_sessions.remove(previous)
        if replacement is not None:
            self.last_session_id = replacement.session_id

    def _attach(self, name: str, *, create: bool = False) -> WritingSession:
        validate_workspace_identifier(name)
        title = "세션 생성 중…" if create else "세션 여는 중…"
        return run_writing_wait(
            self.ui.terminal, self._theme, title, name, lambda: self._attach_session(name, create=create),
            retained=self._retained,
        )

    def _attach_session(self, name: str, *, create: bool) -> WritingSession:
        states = {item.identity.session_id: item.state for item in WritingSession.list(self.root).sessions}
        if create and name in states:
            raise ValueError(f"집필 세션 {name}은 이미 있습니다. 로비에서 열어 주세요.")
        if not create:
            state = states.get(name)
            if state is None:
                raise ValueError(f"해당 이름의 집필 세션이 없습니다: {name}. 사용 가능한 세션을 선택하거나 생성하세요.")
            if state is not GitSessionResourceState.READY:
                raise ValueError(f"집필 세션 {name} 상태: {status_label(state.value)}. 워크스페이스에서 준비 상태를 확인하세요.")
            if self.session is not None and self.session.session_id == name:
                return self.session
        discovery = self.catalog.snapshot()
        settings = self.settings.for_catalog(discovery)
        profiles = settings.profiles(self.root)
        opening = WritingSession.create if create else WritingSession
        update = self._settings_updates.get(self.root)
        session = opening(
            self.root, name, profiles=profiles, language_by_agent=settings.languages(),
            timeout_seconds=settings.timeout_seconds, availability=settings.availability_for(profiles),
            refresh_profiles=partial(settings.execution_after_catalog, self.root, self.catalog.snapshot)
            if discovery is None else None,
            **({"settings_ticket": update.ticket} if update is not None and update.ticket.pending else {}),
        )
        self._replace_session(session)
        return session

    def _apply_settings(self, args: list[str]) -> None:
        self._replace_advice_settings(self.settings.update(args))

    def _reconcile_settings(self, *, accept_current: bool = False) -> bool:
        update = self._settings_updates.get(self.root)
        if update is None:
            return True
        if not update.ticket.pending:
            self._settings_updates.pop(self.root, None)
            return True
        confirmed = update.reconcile(accept_current=accept_current)
        if confirmed is None:
            return False
        restored = self.settings.with_workspace_selection(confirmed)
        if self.session is not None:
            profiles = restored.profiles(self.root)
            self.session.update_advice_settings(
                profiles, restored.languages(), timeout_seconds=restored.timeout_seconds,
                availability=restored.availability_for(profiles), ticket=update.ticket,
            )
        self.settings = restored
        update.ticket.settle()
        self._settings_updates.pop(self.root, None)
        return True

    def _refresh_settings(self) -> bool:
        refreshed = self.settings.refreshed_for_workspace(self.root)
        if refreshed is None:
            return False
        if refreshed is self.settings:
            return True
        update = AdviceSettingsUpdate.begin(self.root, self.settings, refreshed)
        try:
            self._settings_updates[self.root] = update
            if self.session is not None:
                profiles = refreshed.profiles(self.root)
                self.session.update_advice_settings(
                    profiles, refreshed.languages(), timeout_seconds=refreshed.timeout_seconds,
                    availability=refreshed.availability_for(profiles), ticket=update.ticket,
                )
            self.settings = refreshed
            update.ticket.settle()
            self._settings_updates.pop(self.root, None)
        except BaseException as error:
            update.ticket.abort_before_write()
            try:
                self._reconcile_settings()
            except Exception as recovery_error:
                error.add_note(f"Settings reconciliation failed: {type(recovery_error).__name__}")
            raise
        return True

    def _replace_advice_settings(self, settings: AdviceSettings, *, persist: bool = False) -> None:
        outstanding = self._settings_updates.get(self.root)
        if outstanding is not None and outstanding.ticket.pending:
            self._reconcile_settings()
            raise ValueError("설정 저장 상태를 확인한 뒤 원하는 설정을 다시 선택하세요.")
        discovery = self.catalog.snapshot()
        settings = settings.for_catalog(discovery)
        if settings == self.settings:
            return
        saved = settings
        save = None
        update = None
        try:
            if persist and workspace_format(self.root) == 3:
                update = AdviceSettingsUpdate.begin(self.root, self.settings, settings)
                self._settings_updates[self.root] = update

                def save() -> None:
                    nonlocal saved
                    assert update is not None
                    saved = update.save()
            if self.session is not None:
                profiles = settings.profiles(self.root)
                self.session.update_advice_settings(
                    profiles, settings.languages(), timeout_seconds=settings.timeout_seconds,
                    availability=settings.availability_for(profiles), persist=save,
                    refresh_profiles=partial(settings.execution_after_catalog, self.root, self.catalog.snapshot)
                    if discovery is None else None,
                    **({"ticket": update.ticket} if update is not None else {}),
                )
            elif save is not None:
                save()
            self.settings = saved
            if update is not None:
                update.ticket.settle()
                self._settings_updates.pop(self.root, None)
        except BaseException as error:
            if update is not None:
                update.ticket.abort_before_write()
                try:
                    recovered = self._reconcile_settings()
                except Exception as recovery_error:
                    error.add_note(f"Settings reconciliation failed: {type(recovery_error).__name__}")
                else:
                    if (recovered and isinstance(error, PreferenceWriteUncertain)
                            and update.ticket.observation[0] is PreferenceCommitState.COMMITTED):
                        return
            raise

    def _set_appearance(self, theme: MenuTheme) -> str:
        try:
            save_appearance(self._appearance_path, theme)
        except OSError:
            return "로컬 환경 설정을 저장할 수 없어 화면 테마가 변경되지 않았습니다."
        self._theme = theme
        return f"화면 테마 · {status_label(theme.value)}"

    def _show_reply_language(self) -> None:
        action = self.ui.choose(
            "응답 언어",
            (Choice("default", "기본값 사용"), Choice("ko", "한국어 (ko)"),
             Choice("override", "사용자 지정 언어"), Choice("cancel", "취소")),
            theme=self._theme,
        )
        if action in ("default", "ko"):
            self._apply_settings(["language", action])
        elif action == "override":
            value = self.ui.ask("사용자 지정 언어")
            if value:
                self._apply_settings(["language", value])

    def _show_agent_settings(self) -> None:
        agents = {profile["agent"]: role_label(profile["label"]) for profile in self.settings.agent_choices(self.root)}
        selected = None
        while True:
            agent = self.ui.choose(
                "에이전트 설정",
                (*tuple(Choice(identity, label) for identity, label in agents.items()), Choice("back", "뒤로")),
                theme=self._theme, highlighted_id=selected,
            )
            if agent in (None, "back"):
                return
            self._show_agent_fields(agent, agents[agent])
            selected = agent

    def _show_agent_fields(self, agent: str, label: str) -> None:
        self._settings_auth_agent = agent
        selected = None
        initial = next(choice for choice in self.settings.agent_choices(self.root) if choice["agent"] == agent)
        if initial["provider"] == "antigravity":
            self.catalog.antigravity_snapshot(self.root, initial["model"], refresh=True)
        while True:
            settings = self.settings.for_catalog(self.catalog.snapshot())
            profile = next(choice for choice in settings.agent_choices(self.root) if choice["agent"] == agent)
            codex = profile["provider"] == "codex"
            if not codex:
                self.catalog.antigravity_snapshot(self.root, profile["model"])
            field = self.ui.choose(
                label,
                (
                    Choice("provider", "제공자 · " + ("Codex" if codex else "AGY")),
                    Choice("model", "모델 · " + (profile["model"] or "기본값")),
                    Choice("effort", "추론 수준 · " + (profile["effort"] or "기본값")),
                    Choice("back", "뒤로"),
                ),
                theme=self._theme, highlighted_id=selected,
            )
            if field in (None, "back"):
                return
            self._show_agent_values(agent, field)
            selected = field

    def _show_agent_values(self, agent: str, field: str) -> None:
        discovery = self.catalog.snapshot()
        settings = self.settings.for_catalog(discovery)
        profile = next(choice for choice in settings.agent_choices(self.root) if choice["agent"] == agent)
        agy = profile["provider"] == "antigravity"
        empty = None
        missing = "지원 여부 미확인"
        if agy and field in ("model", "effort"):
            discovery = self.catalog.antigravity_snapshot(self.root, profile["model"])
            _, decisions, (discovery,) = self.settings.execution_with_qualified_catalogs(self.root, (discovery,))
            if decisions[agent].state is AvailabilityState.UNAVAILABLE:
                empty = "현재 사용 불가 · 기본값 선택"
                missing = "저장값"
            elif discovery is not None and discovery.state is ProviderCatalogState.AUTHENTICATION_REQUIRED:
                empty = "AGY Google 로그인 필요"
        catalog = discovery.catalog if discovery is not None else None
        match field:
            case "provider":
                title = "제공자"
                options = (Choice("value:codex", "Codex"), Choice("value:antigravity", "AGY"))
            case "model":
                title = "모델"
                options = tuple(Choice(f"value:{model.identity}", model.label) for model in catalog.models) if catalog else ()
            case "effort":
                title = "추론 수준"
                model = catalog.model_for(profile["model"]) if catalog is not None and discovery is not None and (
                    not agy or discovery.effort_model == profile["model"]
                ) else None
                options = tuple(Choice(f"value:{effort.identity}", effort.label) for effort in model.efforts) if model else ()
                if not options and catalog is not None and empty is None:
                    empty = "이 모델의 추론 수준 미확인" if agy else (
                        "이 모델의 추론 수준 없음" if model else "목록에서 모델 선택"
                    )
            case _:
                raise ValueError("에이전트 설정을 선택하세요.")
        if not options:
            name = "Codex" if profile["provider"] == "codex" else "AGY"
            unavailable = "Codex 모델 목록 사용 불가" if name == "Codex" else "AGY 모델 목록 미확인"
            empty = empty or (f"{name} 모델 불러오는 중…" if discovery is None else unavailable)
        choices = (Choice("default", "기본값"), *options)
        if empty:
            choices += (Choice("unavailable", empty, enabled=False),)
        current = profile[f"{field}Override"]
        selected = "default" if current is None else f"value:{current}"
        if current is not None and not any(item.identity == selected for item in choices):
            choices += (Choice(selected, f"{current} · {missing}", enabled=False),)
        if not any(item.enabled and item.identity == selected for item in choices):
            selected = None
        action = self.ui.choose(
            title, (*choices, Choice("back", "뒤로")), theme=self._theme, selected_id=selected,
        )
        if action not in (None, "back"):
            value = None if action == "default" else action.removeprefix("value:")
            self._replace_advice_settings(
                self.settings.update_agent(
                    self.root, agent, field, value, discovery,
                    observe_model=partial(self.catalog.antigravity_snapshot, self.root, refresh=True, wait=True),
                ), persist=True,
            )

    def _confirmed_advice_provider(self, agent: str) -> str | None:
        update = self._settings_updates.get(self.root)
        if update is not None and update.ticket.pending:
            return None
        try:
            if self.session is not None:
                provider = self.session.advice_provider(agent)
            else:
                profile = self.settings.profiles(self.root).get(agent)
                provider = profile.provider if profile is not None else None
        except (StoryWritingAgentsError, OSError, RuntimeError, ValueError):
            return None
        return provider if provider in ("codex", "antigravity") else None

    def _settings_auth_provider(self) -> str | None:
        if self._settings_auth_agent is not None:
            return self._confirmed_advice_provider(self._settings_auth_agent)
        update = self._settings_updates.get(self.root)
        if update is not None and update.ticket.pending:
            return None
        try:
            profiles = self.settings.profiles(self.root)
            providers = {self.session.advice_provider(agent) if self.session is not None else profile.provider
                         for agent, profile in profiles.items()}
        except (StoryWritingAgentsError, OSError, RuntimeError, ValueError):
            return None
        if len(providers) == 1:
            provider = next(iter(providers))
            return provider if provider in ("codex", "antigravity") else None
        return None

    def _show_live_settings(
        self, sessions: tuple[LobbySession, ...], first: int, *, allow_auth: bool = True, allow_agents: bool = True,
    ) -> None:
        notice = None
        _retry_retired_sessions(self._retired_sessions)
        if self.session is not None:
            self.session.retry_advice_cleanup()
        if not self._reconcile_settings(accept_current=True):
            notice = "설정 저장 여부를 확인할 수 없습니다. 다시 확인하세요."
        elif allow_agents and not self._refresh_settings():
            notice = "저장된 설정을 확인하지 못해 이전 값을 유지합니다."
        if notice is None and (self._retired_sessions or (
                self.session is not None and self.session.advice_cleanup_pending)):
            notice = ADVICE_CLEANUP_WARNING
        focus = None
        while True:
            language = self.settings.language_override or "기본값"
            action = run_lobby_settings(
                self.ui.terminal, root=self.root, sessions=sessions, theme=self._theme,
                settings=LobbySettings(
                    "한국어 (ko)" if language.lower() == "ko" else language,
                    not self.ui.terminal.progress_frame_collapsed,
                    self.settings.timeout_seconds,
                    self._settings_auth_provider(),
                ),
                first=first, notice=notice, focus=focus,
            )
            focus, notice = action, None
            try:
                match action:
                    case "done":
                        return
                    case "light" | "dark":
                        if action != self._theme.value:
                            notice = self._set_appearance(MenuTheme(action))
                    case "progress":
                        self.ui.terminal.toggle_progress_frame()
                    case "agents":
                        if allow_agents:
                            self._show_agent_settings()
                        else:
                            notice = "에이전트 설정을 사용하려면 v3 집필 워크스페이스를 여세요."
                    case "language":
                        self._show_reply_language()
                    case "timeout":
                        value = self.ui.ask("응답 제한 시간(초)")
                        if value is not None:
                            self._replace_advice_settings(self.settings.update_timeout(value), persist=True)
                    case "auth":
                        if allow_auth:
                            self._show_auth(choose_provider=True)
                        else:
                            notice = "제공자 로그인 확인을 위해 v3 집필 워크스페이스를 여세요."
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                notice = str(error)
            if notice is None and (self._retired_sessions or (
                    self.session is not None and self.session.advice_cleanup_pending)):
                notice = ADVICE_CLEANUP_WARNING

    def _choose_lobby_action(self) -> LobbySelection | None:
        entries = self._recent.entries if self._recent is not None else ()
        action = self.ui.choose(
            "워크스페이스 로비",
            (
                Choice("open-workspace", "워크스페이스 열기"), Choice("inspect", "워크스페이스 검사"),
                Choice("initialize", "워크스페이스 초기화"), Choice("archive", "v2 보관함 열기"),
                Choice("auth", "Codex 로그인 상태"),
                Choice("commit-status", "커밋 상태 검사"),
                *_recent_choices(entries, self.root),
                Choice("quit", "Story 종료"),
            ),
            theme=self._theme,
        )
        if action is None:
            return None
        if action.startswith("recent:"):
            return LobbySelection("open-recent", workspace_path=entries[int(action.removeprefix("recent:"))])
        return LobbySelection(action)

    def _confirm_quit(self) -> bool:
        try:
            return confirm_story_quit(self.ui.terminal, theme=self._theme)
        except ExternalViewUnavailableError:
            return self.ui.choose(
                "Story를 종료할까요?", (Choice("cancel", "취소"), Choice("quit", "Story 종료")), theme=self._theme,
            ) == "quit"

    def _workspace_action(self, action: str) -> Path | None:
        match action:
            case "open-workspace":
                return _choose_workspace(self.ui)
            case "archive":
                archive = _prompt_path(self.ui, "v2 보관함 폴더")
                if archive is not None and workspace_format(archive) != 2:
                    raise ValueError("기존 v2 보관함 워크스페이스를 선택하세요.")
                return archive
            case "inspect":
                self._show_lobby_summary(
                    "워크스페이스 검사",
                    (f"집필 워크스페이스 · {self.root}", "스키마 · Story v3", *self._session_lines()),
                )
            case "initialize":
                root = _prompt_path(self.ui, "새 워크스페이스 폴더")
                if root is not None and _confirm_initialize(root, self.ui, self._theme):
                    return root
            case "auth":
                if self._show_auth():
                    self._show_live_settings(self._lobby_sessions(), 0)
            case "commit-status":
                self._choose_commit_status_session()
        return None

    def _show_lobby_summary(self, title: str, lines: tuple[str, ...], *, back_label: str = "로비로 돌아가기") -> None:
        choices = (Choice("back", back_label),) + tuple(
            Choice(str(index), line, enabled=False)
            for index, line in enumerate(lines)
        )
        self.ui.choose(title, choices, theme=self._theme)

    def _show_auth(
        self, view: WritingEditorView | None = None, *, provider: str | None = None,
        choose_provider: bool = False,
    ) -> bool:
        def choose(title: str, choices: tuple[Choice, ...], *, selected: str) -> str | None:
            if view is None:
                return self.ui.choose(title, choices, theme=self._theme, selected_id=selected)
            return view.choose(
                title, ((item.identity, item.label) for item in choices if item.enabled),
                selected=selected, note="\n".join(item.label for item in choices if not item.enabled),
                shortcuts={"refresh": "F8", "login": "F9"},
            )

        agent = getattr(view, "advice_auth_specialist", None) if view is not None else self._settings_auth_agent
        if provider is None and (view is not None or choose_provider):
            if agent is not None:
                provider = self._confirmed_advice_provider(agent)
                if provider is None:
                    notice = "현재 에이전트 설정을 확인한 뒤 다시 시도하세요."
                    if view is not None:
                        view.page("제공자 확인", notice)
                    else:
                        self._show_lobby_summary("제공자 확인", (notice,))
                    return False
            elif choose_provider:
                provider = self._settings_auth_provider()
            if provider is None:
                provider = choose("인증할 제공자", (
                    Choice("codex", "Codex"), Choice("antigravity", "AGY"), Choice("back", "뒤로"),
                ), selected="back")
                if provider in (None, "back"):
                    return False
        provider = provider or "codex"
        if provider not in ("codex", "antigravity"):
            raise ValueError("인증할 제공자를 선택하세요.")
        agy = provider == "antigravity"
        name = "AGY" if agy else "Codex"
        auth = DesktopAntigravityAuth() if agy else DesktopCodexAuth()
        sibling = self.root.with_name(f"{self.root.name}{GIT_SESSION_WORKTREE_SIBLING_SUFFIX}")
        auth.bind(self.root, excluded=(sibling,))

        def status(action: str, token: object = None, code: object = None) -> dict[str, object]:
            result = auth.dispatch(action, token, code) if agy else auth.dispatch(action, token)
            if view is not None and result["status"] in ("checking", "cancelling"):
                view.progress(name + " 로그인 상태", "상태 확인 중…")
            while result["status"] in ("checking", "cancelling"):
                sleep(.05)
                result = auth.dispatch("auth")
            if view is not None:
                label = {
                    "authenticated": "로그인됨", "unauthenticated": "로그아웃됨",
                    "signing_in": "로그인 중", "code_required": "인증 코드 필요",
                    "unavailable": "사용할 수 없음",
                }.get(str(result["status"]), "알 수 없음")
                setter = getattr(view, "set_advice_provider_status", None)
                if callable(setter):
                    setter(provider, label)
                else:
                    view.set_provider_status(label)
            return result

        show_unavailable = False
        try:
            result = status("auth-refresh")
            while True:
                match result["status"]:
                    case "authenticated":
                        options = (Choice("ready", "로그인됨 · " + name + " 사용 가능", enabled=False),)
                        if view is None:
                            options += (Choice("settings", "설정"), Choice("back", "집필로 돌아가기"))
                        else:
                            options += (Choice("refresh", "새로 고침"),)
                        action = choose(name + " 연결됨", options, selected="back")
                        if action == "refresh":
                            result = status("auth-refresh")
                            continue
                        return action == "settings"
                    case "code_required" if agy:
                        token = result["pending"]
                        code = (view.prompt("Google 인증 코드", field="인증 코드", submit="확인", secret=True)
                                if view is not None else self.ui.ask_secret(theme=self._theme))
                        try:
                            if code is None:
                                result = status("auth-cancel", token)
                            else:
                                result = status("auth-code", token, code)
                        except ValueError:
                            notice = "인증 코드를 확인하거나 현재 로그인 상태를 다시 확인하세요."
                            if view is not None:
                                view.page("Google 인증 코드", notice)
                            else:
                                self._show_lobby_summary("Google 인증 코드", (notice,))
                            result = status("auth")
                        finally:
                            code = None
                        continue
                    case "signing_in":
                        action = choose(
                            "Google에서 계속" if agy else "Codex에서 계속",
                            (Choice("wait", "로그인 후 Story로 돌아와 새로 고침하세요.", enabled=False),
                             Choice("cancel", "취소"), Choice("refresh", "상태 새로 고침")),
                            selected="cancel",
                        )
                        if action != "refresh":
                            try:
                                result = status("auth-cancel", result["pending"])
                            except ValueError:
                                result = status("auth")
                        else:
                            result = status("auth-refresh")
                        continue
                missing = result["status"] == "unavailable"
                if missing and not show_unavailable:
                    action = choose(
                        name + " 사용 불가",
                        (Choice("details", "질문 또는 검토를 위해 " + name + " CLI를 설치하세요.", enabled=False),
                         Choice("back", "뒤로"), Choice("close", "집필 계속")),
                        selected="back",
                    )
                    if action != "back":
                        return False
                    show_unavailable = True
                signed_out = result["status"] == "unauthenticated"
                label = ("로그인 필요" if signed_out else "로그인이 취소되었습니다." if result["status"] == "cancelled"
                         else "로그인을 완료하지 못했습니다." if result["status"] == "failed"
                         else "상태를 확인하지 못했습니다.")
                choices = (Choice("status", label, enabled=False),)
                if signed_out or agy and not missing:
                    choices += (Choice("login", "Google 로그인" if agy else "Codex 로그인"),)
                action = choose(
                    name + " 로그인 상태",
                    (*choices, Choice("refresh", "상태 새로 고침"), Choice("close", "닫기")),
                    selected="close",
                )
                if action not in ("refresh", "login"):
                    return False
                show_unavailable = False
                result = status("auth-start" if action == "login" else "auth-refresh")
        finally:
            auth.close()

    def _show_help(self, sessions: tuple[LobbySession, ...], first: int = 0) -> bool | Path:
        while True:
            selected = self.ui.choose(
                "도움말 및 동작",
                (
                    Choice("editor", "집필 및 편집기"),
                    Choice("settings", "설정 및 Codex"),
                    Choice("archive", "읽기 전용 v2 보관함"),
                    Choice("back", "뒤로"),
                ),
                theme=self._theme,
            )
            match selected:
                case "editor":
                    self._show_lobby_summary("집필 및 편집기 도움말", _EDITOR_HELP, back_label="도움말로 돌아가기")
                case "settings":
                    self._show_live_settings(sessions, first)
                case "archive":
                    return self._workspace_action("archive") or False
                case _:
                    return False

    def _lobby_sessions(self, root: Path | None = None) -> tuple[LobbySession, ...]:
        target = self.root if root is None else root
        inventory = run_writing_wait(
            self.ui.terminal, self._theme, "세션 불러오는 중…", target.name, lambda: WritingSession.list(target),
            fallback_notice=False, retained=self._retained,
        )
        return tuple(
            LobbySession(
                item.identity.session_id,
                status_label(item.state.value),
                item.state is GitSessionResourceState.READY,
                "이번 실행에서 마지막으로 연 세션" if target == self.root and item.identity.session_id == self.last_session_id
                else "로컬 집필 세션",
            )
            for item in inventory.sessions
        )

    def _open_recent_workspace(self, path: Path | None) -> tuple[LobbySession, ...] | None:
        if self._recent is None or path not in self._recent.entries:
            raise ValueError("이 워크스페이스는 최근 목록에 없습니다. 워크스페이스 열기로 선택하세요.")
        if path == self.root:
            return None
        assert path is not None
        try:
            target = _require_recent_workspace(path)
            update = self._settings_updates.get(target)
            confirmed = update.reconcile() if update is not None and update.ticket.pending else None
            if update is not None and update.ticket.pending:
                settings = self.settings.with_workspace_selection(confirmed or update.previous)
            else:
                settings = self.settings.for_workspace(target, self.catalog.snapshot())
            sessions = self._lobby_sessions(target)
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            raise ValueError(f"최근 워크스페이스 사용 불가. 재시도하거나 열어 주세요. {error}") from error
        self.root, self.settings = target, settings
        self._settings_auth_agent = None
        if update is not None and confirmed is not None:
            update.ticket.settle()
            self._settings_updates.pop(target, None)
        self.last_session_id = None
        self._retained = WritingWaitScreen(target.name)
        self._admitted = False
        self._record_workspace()
        return sessions

    def _dispatch_lobby(self, selection: LobbySelection, sessions: tuple[LobbySession, ...]) -> bool | Path:
        match selection.action:
            case "quit":
                return self._confirm_quit()
            case "open-workspace" | "inspect" | "initialize" | "archive" | "auth" | "commit-status":
                return self._workspace_action(selection.action) or False
            case "settings":
                self._show_live_settings(sessions, selection.first)
            case "help":
                return self._show_help(sessions, selection.first)
            case "new":
                if selection.session_id is not None:
                    return self._edit_document(self._attach(selection.session_id, create=True))
            case "open":
                if selection.session_id is not None:
                    return self._edit_document(self._attach(selection.session_id))
        return False

    def _run_lobby(self, prepared: tuple[LobbySession, ...] | None = None) -> bool | Path:
        pending = self._settings_updates.get(self.root)
        notice = ("설정 저장 여부를 확인할 수 없습니다. 설정에서 다시 확인하세요."
                  if pending is not None and pending.ticket.pending else None)
        if notice is None and self._retired_sessions:
            notice = ADVICE_CLEANUP_WARNING
        first = 0
        while True:
            try:
                sessions = self._lobby_sessions() if prepared is None else prepared
                prepared = None
                self._record_workspace()
                entries = self._recent.entries if self._recent is not None else ()
                try:
                    selection = run_lobby(
                        self.ui.terminal, root=self.root, sessions=sessions,
                        theme=self._theme, notice=notice, first=first, retained=self._retained,
                        recent_workspaces=entries,
                    )
                except ExternalViewUnavailableError:
                    if notice:
                        self.ui.show(notice)
                    selection = self._choose_lobby_action()
                    if selection is None:
                        return True
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                self.ui.show(str(error))
                return True
            first, notice = selection.first, None
            try:
                if selection.action == "open-recent":
                    prepared = self._open_recent_workspace(selection.workspace_path)
                    if prepared is not None:
                        first = 0
                    continue
                result = self._dispatch_lobby(selection, sessions)
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                notice = str(error)
                continue
            if result:
                return result

    def _edit_document(self, session: WritingSession) -> bool:
        transition: str | bool | None = None

        def navigate(action: str) -> bool | MenuTheme:
            nonlocal transition
            match action:
                case "settings":
                    self._show_live_settings(self._lobby_sessions(), 0)
                case "auth":
                    if self._show_auth():
                        self._show_live_settings(self._lobby_sessions(), 0)
                case "help":
                    self._show_lobby_summary("집필 및 편집기 도움말", _EDITOR_HELP, back_label="집필로 돌아가기")
                case "quit":
                    if self._confirm_quit():
                        transition = True
                        return True
                case "sessions":
                    selected = self.ui.choose(
                        "집필 세션",
                        tuple(
                            Choice(item.identity, item.identity, enabled=item.ready)
                            for item in self._lobby_sessions()
                        ),
                        theme=self._theme, selected_id=session.session_id,
                    )
                    if selected is not None and selected != session.session_id:
                        transition = selected
                        return True
                case "pause":
                    return True
            return self._theme

        try:
            while True:
                session.editor(
                    self.ui.terminal, OpenDocument(AuthoringTarget.GLOBAL_OUTLINE),
                    theme=self._theme, navigate=navigate, advice_auth=self._show_auth,
                    retained=self._retained,
                )
                if not isinstance(transition, str):
                    return transition is True
                session = self._attach(transition)
                transition = None
        finally:
            self._replace_session(None)

    def _choose_commit_status_session(self) -> None:
        sessions = WritingSession.list(self.root).sessions
        if not sessions:
            self._show_lobby_summary("커밋 상태", ("검사할 집필 세션 없음.",))
            return
        selected = self.ui.choose(
            "커밋 상태를 확인할 세션",
            tuple(Choice(item.identity.session_id, item.identity.session_id) for item in sessions),
            theme=self._theme,
        )
        if selected is not None:
            self._show_commit_status(selected)

    def _show_commit_status(self, session_id: str) -> None:
        result = WritingSession.inspect_commit(self.root, session_id)
        if result is None:
            self._show_lobby_summary("커밋 상태", ("대기 중인 커밋 없음.",))
            return
        state = status_label(result.state.value)
        lines = [f"커밋 상태 · {state}", f"미리보기 · {result.preview_id}"]
        if result.commit_id is not None:
            lines.append(f"커밋 · {result.commit_id}")
        if result.settlement_required:
            lines.append("이 커밋은 아직 복구가 필요합니다.")
        self._show_lobby_summary("커밋 상태", tuple(lines))

    def run(
        self, selected: str | None, *, prepared: tuple[LobbySession, ...] | None = None,
    ) -> int | Path:
        try:
            if selected is not None:
                session = self._attach(selected)
                self._record_workspace()
                if self._edit_document(session):
                    return 0
            while True:
                try:
                    result = self._run_lobby(prepared)
                    prepared = None
                    if isinstance(result, Path):
                        return result
                    if result:
                        return 0
                except (StoryWritingAgentsError, OSError, ValueError) as error:
                    self.ui.show(str(error))
        finally:
            if self.session is not None:
                self._replace_session(None)


def _read_menu_appearance(path: Path, ui: _Terminal) -> MenuTheme:
    theme = load_appearance(path)
    if theme is None:
        ui.show("저장된 화면 테마를 읽을 수 없어 밝은 테마를 사용합니다.")
        return MenuTheme.LIGHT
    return theme


def run_writing_terminal(
    root: Path, selected: str | None, *, codex_model: str | None, antigravity_model: str | None = None,
) -> int:
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    ui = _Terminal(terminal)
    previous_workspace: Path | None = None
    settings = AdviceSettings(codex_model, launch_antigravity_model=antigravity_model)
    settings_updates: dict[Path, AdviceSettingsUpdate] = {}
    retired_sessions: list[WritingSession] = []
    recent = RecentWorkspaces(recent_workspaces_path())
    startup_notice = None

    def finish(result: int) -> int:
        _retry_retired_sessions(retired_sessions)
        if retired_sessions:
            ui.show(ADVICE_CLEANUP_WARNING)
            return 1
        return result

    def archive_settings(current: MenuTheme) -> MenuTheme:
        nonlocal settings
        location = previous_workspace or root
        restored = settings.for_workspace(location, catalog.snapshot()) if workspace_format(location) == 3 else AdviceSettings(
            settings.launch_model, settings.model_override, settings.language_override,
            launch_antigravity_model=settings.launch_antigravity_model,
        )
        menu = _WritingMenu(location, ui, restored, preference=appearance_path(), theme=current, catalog=catalog,
                            settings_updates=settings_updates, retired_sessions=retired_sessions)
        menu._show_live_settings((), 0, allow_auth=workspace_format(location) == 3, allow_agents=False)
        settings = menu.settings
        return menu._theme

    with WritingAdviceCatalog(root) as catalog, InteractiveInputLifecycle(terminal).session():
        while True:
            version = workspace_format(root)
            preference = appearance_path()
            theme = _read_menu_appearance(preference, ui)
            if version == 2:
                result = run_archive_terminal(
                    root, ui, theme=theme,
                    copy=lambda archive, _: _copy_from_archive(archive, ui, theme, previous_workspace),
                    open_workspace=lambda _archive, _: previous_workspace or _choose_workspace(ui),
                    open_settings=archive_settings,
                )
            else:
                if version is None:
                    ui.show("Story v3 집필 워크스페이스")
                    entries = recent.entries
                    selection = None
                    if entries:
                        try:
                            selection = run_lobby(
                                ui.terminal, root=root, sessions=(), theme=theme, notice=startup_notice,
                                recent_workspaces=entries, unselected=True,
                            )
                        except ExternalViewUnavailableError:
                            if startup_notice:
                                ui.show(startup_notice)
                    startup_notice = None
                    if selection is None:
                        choice = ui.choose(
                            f"워크스페이스 · {root}",
                            (Choice("open", "워크스페이스 열기"), Choice("init", "워크스페이스 초기화"),
                             *_recent_choices(entries), Choice("quit", "종료")),
                            theme=theme,
                        )
                        if choice is not None and choice.startswith("recent:"):
                            selection = LobbySelection("open-recent", workspace_path=entries[int(choice.removeprefix("recent:"))])
                    else:
                        choice = {"open-workspace": "open", "initialize": "init", "quit": "quit"}.get(selection.action)
                    if selection is not None and selection.action == "open-recent":
                        try:
                            path = selection.workspace_path
                            if path not in entries or path is None:
                                raise ValueError("이 워크스페이스는 더 이상 최근 목록에 없습니다.")
                            target = _require_recent_workspace(path)
                            restored = settings.for_workspace(target, catalog.snapshot())
                            menu = _WritingMenu(target, ui, restored, preference=preference, theme=theme,
                                                catalog=catalog, recent=recent, settings_updates=settings_updates,
                                                retired_sessions=retired_sessions)
                            sessions = menu._lobby_sessions()
                        except (StoryWritingAgentsError, OSError, ValueError) as error:
                            startup_notice = f"최근 워크스페이스 사용 불가. 재시도하거나 열어 주세요. {error}"
                            continue
                        result = menu.run(None, prepared=sessions)
                        settings, previous_workspace = menu.settings, menu.root
                        if not isinstance(result, Path):
                            return finish(result)
                        root, selected = result, None
                        continue
                    if choice == "open":
                        alternate = _choose_workspace(ui)
                        if alternate is not None:
                            root, selected = alternate, None
                        continue
                    if choice != "init" or not _confirm_initialize(root, ui, theme):
                        return finish(0)
                workspace = require_writing_workspace(root)
                previous_workspace = workspace.main_root
                if workspace.session_id is not None and selected is not None and selected != workspace.session_id:
                    raise WorkspaceFormatError("이 워크스페이스는 다른 집필 세션에 속합니다.")
                menu = _WritingMenu(
                    workspace.main_root, ui, settings.for_workspace(workspace.main_root, catalog.snapshot()),
                    preference=preference, theme=theme, catalog=catalog, recent=recent, settings_updates=settings_updates,
                    retired_sessions=retired_sessions,
                )
                result = menu.run(selected or workspace.session_id)
                settings, previous_workspace = menu.settings, menu.root
            if not isinstance(result, Path):
                return finish(result)
            root, selected = result, None


def run_archive_copy(session: WritingSession, runner: Runner, command: SaveDocument):
    """Present active v3 save preflight for a file the user selected explicitly."""
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    ui = _Terminal(terminal)
    with InteractiveInputLifecycle(terminal).session():
        theme = _read_menu_appearance(appearance_path(), ui)
        return _submit(ui, session, runner, command, theme=theme)
