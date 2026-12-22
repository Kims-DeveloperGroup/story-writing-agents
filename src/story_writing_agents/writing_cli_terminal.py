"""Interactive entry for direct local writing through the borrowed terminal."""

from __future__ import annotations

import sys
from asyncio import Runner
from collections.abc import Awaitable, Mapping
from functools import partial
from pathlib import Path
from time import sleep
from typing import TYPE_CHECKING, cast

from .errors import StoryWritingAgentsError, WorkspaceFormatError
from .git.session_contracts import GIT_SESSION_WORKTREE_SIBLING_SUFFIX, GitSessionResourceState
from .interactive_terminal import (
    AdvisoryProgressRequest,
    Choice,
    ControlOutcomeKind,
    ExternalViewUnavailableError,
    InteractiveAdvisoryProgress,
    InteractiveChoiceMenu,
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
from .workspace.schema import validate_workspace_identifier
from .workspace.session_resources import require_ready_session_resources
from .workspace.writing_workspace import initialize_writing_workspace, require_writing_workspace, workspace_format
from .writing_advice import AdviceMessage
from .writing_advice_catalog import WritingAdviceCatalog
from .writing_archive import archive_markdown_paths, prepare_archive_copy, read_archive_markdown
from .writing_archive_terminal import run_archive_terminal
from .writing_cli_appearance import appearance_path, load_appearance, save_appearance
from .writing_cli_settings import AdviceSettings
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
from .writing_desktop_auth import DesktopCodexAuth
from .writing_lobby_view import (
    LobbySelection, LobbySession, LobbySettings, WritingWaitScreen, confirm_story_quit, run_lobby, run_lobby_settings,
    run_writing_wait,
)
from .writing_recent_workspaces import RecentWorkspaces, recent_workspaces_path
from .writing_session import WritingSession

if TYPE_CHECKING:
    from .writing_editor_view import WritingEditorView

_EDITOR_HELP = (
    "F2 Documents · F3 Specialist · F4 Ask",
    "F5 Review saved · F6 References · F7 Advice",
    "Ctrl+O More advice · F9 Save · F10 File menu",
    "Tab or arrow keys select an action. Enter or click activates it.",
)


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
        self, title: str, text: str, choice: str, shortcut: str, *, theme: MenuTheme, back_label: str = "Cancel",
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
        self._progress.begin((AdvisoryProgressRequest(agent, "writing-advice", "Review writing conditions"),))
        return cast(AdviceMessage, await self._progress.run(operation))


def _submit(
    ui: _Terminal, session: WritingSession, runner: Runner, command: WritingArguments, *,
    theme: MenuTheme,
):
    outcome = runner.run(session.submit(command, run_advice=ui.run_advice))
    pending = outcome.result.pending_id
    if pending is None:
        return outcome
    lines = []
    for warning in outcome.result.warnings:
        location = warning.path if warning.line is None else f"{warning.path}:{warning.line}"
        reason = warning.code.value.replace("_", " ")
        lines.append(" · ".join(filter(None, (reason, location, warning.related_path, warning.heading))))
    if outcome.advice:
        lines.append(f"Lead · {outcome.advice.response_text}")
    for line in lines:
        ui.show(line)
    try:
        ignore = ui.confirm("Warning decision", "\n".join(lines), "Ignore once", "i", theme=theme)
    except KeyboardInterrupt:
        runner.run(session.decide(CommandDecision(pending, DecisionChoice.CANCEL)))
        raise
    return runner.run(session.decide(CommandDecision(
        pending, DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL,
    )))


def _prompt_path(ui: _Terminal, label: str) -> Path | None:
    value = ui.ask(label)
    if not value:
        return None
    try:
        return Path(value).expanduser().absolute()
    except RuntimeError as error:
        raise ValueError("Choose an accessible workspace path.") from error


def _confirm_initialize(root: Path, ui: _Terminal, theme: MenuTheme) -> bool:
    if not ui.confirm(
        "Initialize writing workspace", f"Workspace location · {root}",
        "Initialize workspace", "i", theme=theme,
    ):
        return False
    initialize_writing_workspace(root)
    return True


def _choose_workspace(ui: _Terminal) -> Path | None:
    path = _prompt_path(ui, "Workspace folder")
    if path is not None and workspace_format(path) == 3:
        require_writing_workspace(path)
    return path


def _require_recent_workspace(path: Path) -> Path:
    workspace = require_writing_workspace(path)
    if workspace.root != path or workspace.main_root != path or workspace.session_id is not None:
        raise ValueError("The folder is no longer a v3 main workspace.")
    return workspace.main_root


def _recent_choices(entries: tuple[Path, ...], current: Path | None = None) -> tuple[Choice, ...]:
    return tuple(
        Choice(f"recent:{index}", f"{'Current · ' if path == current else ''}{path}",
               enabled=path != current)
        for index, path in enumerate(entries)
    )


def _copy_from_archive(
    root: Path, ui: _Terminal, theme: MenuTheme, preferred: Path | None = None,
) -> None:
    paths = archive_markdown_paths(root)
    if not paths:
        ui.show("No saved Markdown documents are available.")
        return
    source = ui.choose("Select saved v2 Markdown", tuple(Choice(path, path) for path in paths), theme=theme)
    if source is None:
        return
    options = (Choice("other", "Choose another workspace folder"), Choice("cancel", "Back"))
    if preferred is not None:
        options = (Choice("known", preferred.name), *options)
    selected = ui.choose("Select a v3 workspace", options, theme=theme)
    if selected in (None, "cancel"):
        return
    target = preferred if selected == "known" else _prompt_path(ui, "Destination v3 workspace folder")
    if target is None:
        return
    workspace = require_writing_workspace(target)
    sessions = tuple(
        item.identity.session_id for item in WritingSession.list(workspace.main_root).sessions
        if item.state is GitSessionResourceState.READY
        and (workspace.session_id is None or item.identity.session_id == workspace.session_id)
    )
    if not sessions:
        ui.show("No ready writing sessions in the destination workspace.")
        return
    name = ui.choose("Select a v3 writing session", tuple(Choice(item, item) for item in sessions), theme=theme)
    if name is None:
        return
    choice = ui.choose(
        "Copy destination",
        (
            Choice("same", "Use the same relative path"),
            Choice("manuscript", "New manuscript path"),
            Choice("core", "Choose an empty core document"),
        ),
        theme=theme,
    )
    if choice is None:
        return
    with WritingSession(workspace.main_root, name) as session, Runner() as runner:
        destination = source
        if choice == "manuscript":
            destination = ui.ask("New manuscript path")
            if destination:
                destination = CreateManuscript(destination).path
        elif choice == "core":
            empty = tuple(
                Choice(mode.value, mode.name.replace("_", " ").capitalize())
                for mode in AuthoringTarget if mode is not AuthoringTarget.MANUSCRIPT
                and session.load_document(mode.value).text in (None, "")
            )
            if not empty:
                ui.show("No empty core documents in this session.")
                return
            destination = ui.choose("Empty core document", empty, theme=theme)
        if not destination:
            return
        content = read_archive_markdown(root, source)
        command = prepare_archive_copy(session.load_document(destination), content)
        worktree = require_ready_session_resources(workspace.main_root, name).identity.worktree_root
        detail = "\n".join((f"V2 · {source}", f"V3 · {worktree / destination}", f"Destination session · {name}"))
        if not ui.confirm(
            "Confirm Markdown copy", detail, "Confirm copy to v3", "F9", theme=theme, back_label="Back",
        ):
            return
        outcome = _submit(ui, session, runner, command, theme=theme)
        if outcome.result.status is CommandStatus.COMPLETED:
            ui.show(f"Saved archive copy · {destination}")
            ui.choose(
                "Markdown copied to v3",
                (
                    Choice("session", f"Destination session · {name}", enabled=False),
                    Choice("destination", destination, enabled=False),
                    Choice("done", "Done"),
                ),
                theme=theme, selected_id="done",
            )
        else:
            ui.show(outcome.result.message or outcome.result.status.value.capitalize())


class _WritingMenu:
    def __init__(
        self, root: Path, ui: _Terminal, settings: AdviceSettings, *,
        preference: Path, theme: MenuTheme, catalog: WritingAdviceCatalog,
        recent: RecentWorkspaces | None = None,
    ) -> None:
        self.root = root
        self.ui = ui
        self.settings = settings
        self.catalog = catalog
        self._appearance_path = preference
        self._theme = theme
        self._retained = WritingWaitScreen(root.name)
        self.session: WritingSession | None = None
        self.last_session_id: str | None = None
        self._recent = recent
        self._admitted = False

    def _record_workspace(self) -> None:
        if not self._admitted and self._recent is not None:
            self._recent.record(self.root)
            self._admitted = True

    def _session_lines(self) -> tuple[str, ...]:
        return tuple(
            f"{item.identity.session_id}  ·  {item.state.value}"
            for item in WritingSession.list(self.root).sessions
        ) or ("No writing sessions. Choose New session to create one.",)

    def _replace_session(self, replacement: WritingSession | None) -> None:
        previous, self.session = self.session, replacement
        if previous is not None:
            previous.close()
        if replacement is not None:
            self.last_session_id = replacement.session_id

    def _attach(self, name: str, *, create: bool = False) -> WritingSession:
        validate_workspace_identifier(name)
        title = "Creating session…" if create else "Opening session…"
        return run_writing_wait(
            self.ui.terminal, self._theme, title, name, lambda: self._attach_session(name, create=create),
            retained=self._retained,
        )

    def _attach_session(self, name: str, *, create: bool) -> WritingSession:
        states = {item.identity.session_id: item.state for item in WritingSession.list(self.root).sessions}
        if create and name in states:
            raise ValueError(f"Writing session {name} already exists. Open it from the lobby.")
        if not create:
            state = states.get(name)
            if state is None:
                raise ValueError(f"No writing session named {name}. Choose an available session or create one.")
            if state is not GitSessionResourceState.READY:
                raise ValueError(f"Writing session {name} is {state.value}. Inspect the workspace for readiness.")
            if self.session is not None and self.session.session_id == name:
                return self.session
        discovery = self.catalog.snapshot()
        settings = self.settings.for_catalog(discovery)
        opening = WritingSession.create if create else WritingSession
        session = opening(
            self.root, name, profiles=settings.profiles(self.root), language_by_agent=settings.languages(),
            timeout_seconds=settings.timeout_seconds,
            refresh_profiles=partial(settings.profiles_after_catalog, self.root, self.catalog.snapshot)
            if discovery is None else None,
        )
        self._replace_session(session)
        return session

    def _apply_settings(self, args: list[str]) -> None:
        self._replace_advice_settings(self.settings.update(args))

    def _replace_advice_settings(self, settings: AdviceSettings, *, persist: bool = False) -> None:
        discovery = self.catalog.snapshot()
        settings = settings.for_catalog(discovery)
        if settings == self.settings:
            return
        save = None
        if persist and workspace_format(self.root) == 3:
            save = partial(settings.save, self.root)
        if self.session is not None:
            self.session.update_advice_settings(
                settings.profiles(self.root), settings.languages(), timeout_seconds=settings.timeout_seconds,
                persist=save,
                refresh_profiles=partial(settings.profiles_after_catalog, self.root, self.catalog.snapshot)
                if discovery is None else None,
            )
        elif save is not None:
            save()
        self.settings = settings

    def _set_appearance(self, theme: MenuTheme) -> str:
        try:
            save_appearance(self._appearance_path, theme)
        except OSError:
            return "Appearance unchanged: the local preference could not be saved."
        self._theme = theme
        return f"Appearance · {theme.value.title()}"

    def _show_reply_language(self) -> None:
        action = self.ui.choose(
            "Reply language",
            (Choice("default", "Use configured default"), Choice("ko", "Korean (ko)"),
             Choice("override", "Custom locale"), Choice("cancel", "Cancel")),
            theme=self._theme,
        )
        if action in ("default", "ko"):
            self._apply_settings(["language", action])
        elif action == "override":
            value = self.ui.ask("Custom locale")
            if value:
                self._apply_settings(["language", value])

    def _show_agent_settings(self) -> None:
        agents = {profile["agent"]: profile["label"] for profile in self.settings.agent_choices(self.root)}
        selected = None
        while True:
            agent = self.ui.choose(
                "Agent settings",
                (*tuple(Choice(identity, label) for identity, label in agents.items()), Choice("back", "Back")),
                theme=self._theme, highlighted_id=selected,
            )
            if agent in (None, "back"):
                return
            self._show_agent_fields(agent, agents[agent])
            selected = agent

    def _show_agent_fields(self, agent: str, label: str) -> None:
        selected = None
        while True:
            settings = self.settings.for_catalog(self.catalog.snapshot())
            profile = next(choice for choice in settings.agent_choices(self.root) if choice["agent"] == agent)
            codex = profile["provider"] == "codex"
            field = self.ui.choose(
                label,
                (
                    Choice("provider", "Provider · " + ("Codex" if codex else "AGY · Unsupported")),
                    Choice("model", "Model · " + (profile["model"] or "Configured default"), enabled=codex),
                    Choice("effort", "Reasoning level · " + (profile["effort"] or "Configured default"), enabled=codex),
                    Choice("back", "Back"),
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
        catalog = discovery.catalog if discovery is not None else None
        empty = None
        match field:
            case "provider":
                title = "Provider"
                options = (Choice("value:codex", "Codex"), Choice("agy", "AGY · Unsupported", enabled=False))
            case "model":
                title = "Model"
                options = tuple(Choice(f"value:{model.identity}", model.label) for model in catalog.models) if catalog else ()
            case "effort":
                title = "Reasoning level"
                model = catalog.model_for(profile["model"]) if catalog is not None else None
                options = tuple(Choice(f"value:{effort.identity}", effort.label) for effort in model.efforts) if model else ()
                if not options and catalog is not None:
                    empty = "No levels for this model" if model else "Choose a listed model"
            case _:
                raise ValueError("Choose an advice setting.")
        if not options:
            empty = empty or ("Loading Codex models…" if discovery is None else "Codex model list unavailable")
        choices = (Choice("default", "Configured default"), *options)
        if empty:
            choices += (Choice("unavailable", empty, enabled=False),)
        current = profile[f"{field}Override"]
        selected = "default" if current is None else f"value:{current}"
        if current is not None and not any(item.identity == selected for item in choices):
            choices += (Choice(selected, f"{current} · Unavailable", enabled=False),)
        if not any(item.enabled and item.identity == selected for item in choices):
            selected = None
        action = self.ui.choose(
            title, (*choices, Choice("back", "Back")), theme=self._theme, selected_id=selected,
        )
        if action not in (None, "back"):
            value = None if action == "default" else action.removeprefix("value:")
            self._replace_advice_settings(
                self.settings.update_agent(self.root, agent, field, value, discovery), persist=True,
            )

    def _show_live_settings(
        self, sessions: tuple[LobbySession, ...], first: int, *, allow_auth: bool = True, allow_agents: bool = True,
    ) -> None:
        notice = focus = None
        while True:
            language = self.settings.language_override or "Default"
            action = run_lobby_settings(
                self.ui.terminal, root=self.root, sessions=sessions, theme=self._theme,
                settings=LobbySettings(
                    "Korean (ko)" if language.lower() == "ko" else language,
                    not self.ui.terminal.progress_frame_collapsed,
                    self.settings.timeout_seconds,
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
                            notice = "Open a v3 writing workspace for agent settings."
                    case "language":
                        self._show_reply_language()
                    case "timeout":
                        value = self.ui.ask("Response timeout (seconds)")
                        if value is not None:
                            self._replace_advice_settings(self.settings.update_timeout(value), persist=True)
                    case "auth":
                        if allow_auth:
                            self._show_auth()
                        else:
                            notice = "Open a v3 writing workspace to check Codex sign-in."
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                notice = str(error)

    def _choose_lobby_action(self) -> LobbySelection | None:
        entries = self._recent.entries if self._recent is not None else ()
        action = self.ui.choose(
            "Workspace lobby",
            (
                Choice("open-workspace", "Open workspace"), Choice("inspect", "Inspect workspace"),
                Choice("initialize", "Initialize workspace"), Choice("archive", "Open v2 archive"),
                Choice("auth", "Codex sign-in status"),
                Choice("commit-status", "Inspect Commit status"),
                *_recent_choices(entries, self.root),
                Choice("quit", "Quit Story"),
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
                "Quit Story?", (Choice("cancel", "Cancel"), Choice("quit", "Quit Story")), theme=self._theme,
            ) == "quit"

    def _workspace_action(self, action: str) -> Path | None:
        match action:
            case "open-workspace":
                return _choose_workspace(self.ui)
            case "archive":
                archive = _prompt_path(self.ui, "V2 archive folder")
                if archive is not None and workspace_format(archive) != 2:
                    raise ValueError("Choose an existing v2 archive workspace.")
                return archive
            case "inspect":
                self._show_lobby_summary(
                    "Inspect workspace",
                    (f"Writing workspace · {self.root}", "Schema · Story v3", *self._session_lines()),
                )
            case "initialize":
                root = _prompt_path(self.ui, "New workspace folder")
                if root is not None and _confirm_initialize(root, self.ui, self._theme):
                    return root
            case "auth":
                if self._show_auth():
                    self._show_live_settings(self._lobby_sessions(), 0)
            case "commit-status":
                self._choose_commit_status_session()
        return None

    def _show_lobby_summary(self, title: str, lines: tuple[str, ...], *, back_label: str = "Back to lobby") -> None:
        choices = (Choice("back", back_label),) + tuple(
            Choice(str(index), line, enabled=False)
            for index, line in enumerate(lines)
        )
        self.ui.choose(title, choices, theme=self._theme)

    def _show_auth(self, view: WritingEditorView | None = None) -> bool:
        auth = DesktopCodexAuth()
        sibling = self.root.with_name(f"{self.root.name}{GIT_SESSION_WORKTREE_SIBLING_SUFFIX}")
        auth.bind(self.root, excluded=(sibling,))

        def choose(title: str, choices: tuple[Choice, ...], *, selected: str) -> str | None:
            if view is None:
                return self.ui.choose(title, choices, theme=self._theme, selected_id=selected)
            return view.choose(
                title, ((item.identity, item.label) for item in choices if item.enabled),
                selected=selected, note="\n".join(item.label for item in choices if not item.enabled),
                shortcuts={"refresh": "F8", "login": "F9"},
            )

        def status(action: str, token: object = None) -> dict[str, object]:
            result = auth.dispatch(action, token)
            if view is not None and result["status"] == "checking":
                view.progress("Codex sign-in status", "Checking status…")
            while result["status"] == "checking":
                sleep(.05)
                result = auth.dispatch("auth")
            if view is not None:
                label = {
                    "authenticated": "Signed in",
                    "unauthenticated": "Signed out",
                    "signing_in": "Signing in",
                    "unavailable": "Unavailable",
                }.get(str(result["status"]), "Unknown")
                view.set_provider_status(label)
            return result

        show_unavailable = False
        try:
            result = status("auth-refresh")
            while True:
                match result["status"]:
                    case "authenticated":
                        options = (Choice("ready", "Signed in · Codex is available for advice", enabled=False),)
                        if view is None:
                            options += (Choice("settings", "Settings"), Choice("back", "Back to writing"))
                        else:
                            options += (Choice("refresh", "Refresh"),)
                        action = choose("Codex connected", options, selected="back")
                        if action == "refresh":
                            result = status("auth-refresh")
                            continue
                        return action == "settings"
                    case "signing_in":
                        action = choose(
                            "Continue in Codex",
                            (Choice("wait", "Return to Story and refresh after sign-in.", enabled=False),
                             Choice("cancel", "Cancel"), Choice("refresh", "Refresh status")),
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
                        "Codex is unavailable",
                        (Choice("details", "Install Codex CLI to use Ask or Review", enabled=False),
                         Choice("back", "Back"), Choice("close", "Continue writing")),
                        selected="back",
                    )
                    if action != "back":
                        return False
                    show_unavailable = True
                signed_out = result["status"] == "unauthenticated"
                label = "Sign-in required" if signed_out else "Status could not be checked"
                choices = (Choice("status", label, enabled=False),)
                if signed_out:
                    choices += (Choice("login", "Sign in to Codex"),)
                action = choose(
                    "Codex sign-in status",
                    (*choices, Choice("refresh", "Refresh status"), Choice("close", "Close")),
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
                "Help and actions",
                (
                    Choice("editor", "Writing and editor"),
                    Choice("settings", "Settings and Codex"),
                    Choice("archive", "Read-only v2 archive"),
                    Choice("back", "Back"),
                ),
                theme=self._theme,
            )
            match selected:
                case "editor":
                    self._show_lobby_summary("Writing and editor help", _EDITOR_HELP, back_label="Back to help")
                case "settings":
                    self._show_live_settings(sessions, first)
                case "archive":
                    return self._workspace_action("archive") or False
                case _:
                    return False

    def _lobby_sessions(self, root: Path | None = None) -> tuple[LobbySession, ...]:
        target = self.root if root is None else root
        inventory = run_writing_wait(
            self.ui.terminal, self._theme, "Loading sessions…", target.name, lambda: WritingSession.list(target),
            fallback_notice=False, retained=self._retained,
        )
        return tuple(
            LobbySession(
                item.identity.session_id,
                item.state.value.replace("_", " ").capitalize(),
                item.state is GitSessionResourceState.READY,
                "Last opened in this run" if target == self.root and item.identity.session_id == self.last_session_id
                else "Local writing session",
            )
            for item in inventory.sessions
        )

    def _open_recent_workspace(self, path: Path | None) -> tuple[LobbySession, ...] | None:
        if self._recent is None or path not in self._recent.entries:
            raise ValueError("This recent workspace is no longer listed. Use Open workspace to select it.")
        if path == self.root:
            return None
        assert path is not None
        try:
            target = _require_recent_workspace(path)
            settings = self.settings.for_workspace(target, self.catalog.snapshot())
            sessions = self._lobby_sessions(target)
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            raise ValueError(f"Recent unavailable. Retry or Open. {error}") from error
        self.root, self.settings = target, settings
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
        notice = None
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
                    self._show_lobby_summary("Writing and editor help", _EDITOR_HELP, back_label="Back to writing")
                case "quit":
                    if self._confirm_quit():
                        transition = True
                        return True
                case "sessions":
                    selected = self.ui.choose(
                        "Writing sessions",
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
            self._show_lobby_summary("Commit status", ("No writing sessions to inspect.",))
            return
        selected = self.ui.choose(
            "Commit status session",
            tuple(Choice(item.identity.session_id, item.identity.session_id) for item in sessions),
            theme=self._theme,
        )
        if selected is not None:
            self._show_commit_status(selected)

    def _show_commit_status(self, session_id: str) -> None:
        result = WritingSession.inspect_commit(self.root, session_id)
        if result is None:
            self._show_lobby_summary("Commit status", ("No pending Commit.",))
            return
        state = result.state.value.replace("_", " ").capitalize()
        lines = [f"Commit status · {state}", f"Preview · {result.preview_id}"]
        if result.commit_id is not None:
            lines.append(f"Commit · {result.commit_id}")
        if result.settlement_required:
            lines.append("This Commit still requires recovery.")
        self._show_lobby_summary("Commit status", tuple(lines))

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
                self.session.close()


def _read_menu_appearance(path: Path, ui: _Terminal) -> MenuTheme:
    theme = load_appearance(path)
    if theme is None:
        ui.show("The saved appearance setting is invalid or unreadable. Using Light.")
        return MenuTheme.LIGHT
    return theme


def run_writing_terminal(root: Path, selected: str | None, *, codex_model: str | None) -> int:
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    ui = _Terminal(terminal)
    previous_workspace: Path | None = None
    settings = AdviceSettings(codex_model)
    recent = RecentWorkspaces(recent_workspaces_path())
    startup_notice = None

    def archive_settings(current: MenuTheme) -> MenuTheme:
        nonlocal settings
        location = previous_workspace or root
        restored = settings.for_workspace(location, catalog.snapshot()) if workspace_format(location) == 3 else AdviceSettings(
            settings.launch_model, settings.model_override, settings.language_override,
        )
        menu = _WritingMenu(location, ui, restored, preference=appearance_path(), theme=current, catalog=catalog)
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
                    ui.show("Story v3 writing workspace")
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
                            f"Workspace · {root}",
                            (Choice("open", "Open workspace"), Choice("init", "Initialize workspace"),
                             *_recent_choices(entries), Choice("quit", "Quit")),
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
                                raise ValueError("This recent workspace is no longer listed.")
                            target = _require_recent_workspace(path)
                            restored = settings.for_workspace(target, catalog.snapshot())
                            menu = _WritingMenu(target, ui, restored, preference=preference, theme=theme,
                                                catalog=catalog, recent=recent)
                            sessions = menu._lobby_sessions()
                        except (StoryWritingAgentsError, OSError, ValueError) as error:
                            startup_notice = f"Recent unavailable. Retry or Open. {error}"
                            continue
                        result = menu.run(None, prepared=sessions)
                        settings, previous_workspace = menu.settings, menu.root
                        if not isinstance(result, Path):
                            return result
                        root, selected = result, None
                        continue
                    if choice == "open":
                        alternate = _choose_workspace(ui)
                        if alternate is not None:
                            root, selected = alternate, None
                        continue
                    if choice != "init" or not _confirm_initialize(root, ui, theme):
                        return 0
                workspace = require_writing_workspace(root)
                previous_workspace = workspace.main_root
                if workspace.session_id is not None and selected is not None and selected != workspace.session_id:
                    raise WorkspaceFormatError("The workspace belongs to a different writing session.")
                menu = _WritingMenu(
                    workspace.main_root, ui, settings.for_workspace(workspace.main_root, catalog.snapshot()),
                    preference=preference, theme=theme, catalog=catalog, recent=recent,
                )
                result = menu.run(selected or workspace.session_id)
                settings, previous_workspace = menu.settings, menu.root
            if not isinstance(result, Path):
                return result
            root, selected = result, None


def run_archive_copy(session: WritingSession, runner: Runner, command: SaveDocument):
    """Present active v3 save preflight for a file the user selected explicitly."""
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    ui = _Terminal(terminal)
    with InteractiveInputLifecycle(terminal).session():
        theme = _read_menu_appearance(appearance_path(), ui)
        return _submit(ui, session, runner, command, theme=theme)
