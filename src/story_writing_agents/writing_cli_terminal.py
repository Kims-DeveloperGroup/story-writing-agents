"""Interactive entry for direct local writing through the borrowed terminal."""

from __future__ import annotations

import sys
from asyncio import Runner
from collections.abc import Awaitable, Mapping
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
    DeleteManuscript,
    OpenDocument,
    RenameManuscript,
    SaveDocument,
    WritingArguments,
)
from .writing_desktop_auth import DesktopCodexAuth
from .writing_lobby_view import (
    LobbySelection, LobbySession, LobbySettings, WritingWaitScreen, confirm_story_quit, run_lobby, run_lobby_settings,
    run_writing_wait,
)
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
        theme: MenuTheme, selected_id: str | None = None, space_select: bool = False,
        shortcuts: Mapping[str, str] | None = None,
    ) -> str | None:
        outcome = self._choice_menu.read(
            title, choices, theme=theme, selected_id=selected_id, space_select=space_select,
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


def _apply_file_action(
    ui: _Terminal, session: WritingSession, runner: Runner, action: str, arguments: list[str], *,
    theme: MenuTheme | None,
) -> None:
    count = 2 if action == "rename" else 1
    if len(arguments) != count:
        raise ValueError("Choose the saved manuscript and its destination.")
    path = arguments[0]
    if session.has_unsaved_changes(path):
        raise ValueError("Save the manuscript before renaming or deleting it.")
    revision = session.load_document(path).sha256
    if revision is None:
        raise ValueError("Choose an existing saved manuscript.")
    if action == "delete":
        confirmed = ui.confirm(
            "Delete manuscript?", f"Manuscript · {path}", "Delete manuscript", "d", theme=theme,
        )
        if not confirmed:
            return
        command = DeleteManuscript(path, revision, True)
    else:
        command = RenameManuscript(path, arguments[1], revision)
    outcome = _submit(ui, session, runner, command, theme=theme)
    ui.show(outcome.result.message or outcome.result.status.value.capitalize())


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
        preference: Path, theme: MenuTheme,
    ) -> None:
        self.root = root
        self.ui = ui
        self.settings = settings
        self._appearance_path = preference
        self._theme = theme
        self._retained = WritingWaitScreen(root.name)
        self.session: WritingSession | None = None
        self.last_session_id: str | None = None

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
        opening = WritingSession.create if create else WritingSession
        session = opening(
            self.root, name, profiles=self.settings.profiles(),
            codex_model_override=self.settings.model_override, language_by_agent=self.settings.languages(),
        )
        self._replace_session(session)
        return session

    def _apply_settings(self, args: list[str]) -> None:
        settings = self.settings.update(args)
        if settings != self.settings and self.session is not None:
            self.session.update_advice_settings(
                settings.profiles(), settings.languages(), codex_model_override=settings.model_override,
            )
        self.settings = settings

    def _set_appearance(self, theme: MenuTheme) -> str:
        try:
            save_appearance(self._appearance_path, theme)
        except OSError:
            return "Appearance unchanged: the local preference could not be saved."
        self._theme = theme
        return f"Appearance · {theme.value.title()}"

    def _show_advice_preference(self, field: str) -> None:
        model = field == "model"
        choices = (Choice("default", "Use configured default"),)
        if not model:
            choices += (Choice("ko", "Korean (ko)"),)
        action = self.ui.choose(
            "Codex model override" if model else "Reply language",
            (*choices, Choice("override", "Custom model" if model else "Custom locale"), Choice("cancel", "Cancel")),
            theme=self._theme,
        )
        if action in ("default", "ko"):
            self._apply_settings([field, action])
        elif action == "override":
            value = self.ui.ask("Enter a model ID" if model else "Custom locale")
            if value:
                self._apply_settings([field, value])

    def _show_live_settings(self, sessions: tuple[LobbySession, ...], first: int, *, allow_auth: bool = True) -> None:
        notice = focus = None
        while True:
            model = self.settings.model_override or self.settings.launch_model or "Default"
            language = self.settings.language_override or "Default"
            action = run_lobby_settings(
                self.ui.terminal, root=self.root, sessions=sessions, theme=self._theme,
                settings=LobbySettings(
                    model,
                    "Korean (ko)" if language.lower() == "ko" else language,
                    not self.ui.terminal.progress_frame_collapsed,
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
                    case "model" | "language":
                        self._show_advice_preference(action)
                    case "auth":
                        if allow_auth:
                            self._show_auth()
                        else:
                            notice = "Open a v3 writing workspace to check Codex sign-in."
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                notice = str(error)

    def _show_workspace_tools(self, *, lobby: bool = False) -> bool | Path:
        action = self.ui.choose(
            "Workspace tools",
            (
                Choice("open", "Open workspace"), Choice("inspect", "Inspect workspace"),
                Choice("initialize", "Initialize workspace"), Choice("archive", "Open v2 archive"),
                Choice("auth", "Codex sign-in status"),
                Choice("commit-status", "Inspect Commit status"),
                Choice("quit", "Quit Story"),
            ),
            theme=self._theme,
        )
        if action == "quit":
            return self._confirm_quit()
        return self._workspace_action(action, lobby=lobby) or False

    def _confirm_quit(self) -> bool:
        try:
            return confirm_story_quit(self.ui.terminal, theme=self._theme)
        except ExternalViewUnavailableError:
            return self.ui.choose(
                "Quit Story?", (Choice("cancel", "Cancel"), Choice("quit", "Quit Story")), theme=self._theme,
            ) == "quit"

    def _workspace_action(self, action: str | None, *, lobby: bool = False) -> Path | None:
        match action:
            case "open":
                return _choose_workspace(self.ui)
            case "archive":
                archive = _prompt_path(self.ui, "V2 archive folder")
                if archive is not None and workspace_format(archive) != 2:
                    raise ValueError("Choose an existing v2 archive workspace.")
                return archive
            case "inspect":
                self._show_workspace_report(
                    "Inspect workspace",
                    (f"Writing workspace · {self.root}", "Schema · Story v3", *self._session_lines()),
                    lobby=lobby,
                )
            case "initialize":
                root = _prompt_path(self.ui, "New workspace folder")
                if root is not None and _confirm_initialize(root, self.ui, self._theme):
                    return root
            case "auth":
                if self._show_auth():
                    self._show_live_settings(self._lobby_sessions(), 0)
            case "commit-status":
                self._choose_commit_status_session(lobby=lobby)
        return None

    def _show_workspace_report(self, title: str, lines: tuple[str, ...], *, lobby: bool) -> None:
        if lobby:
            self._show_lobby_summary(title, lines)
        else:
            for line in lines:
                self.ui.show(line)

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
                    Choice("workspace", "Workspace and sessions"),
                    Choice("settings", "Settings and Codex"),
                    Choice("archive", "Read-only v2 archive"),
                    Choice("back", "Back"),
                ),
                theme=self._theme,
            )
            match selected:
                case "editor":
                    self._show_lobby_summary("Writing and editor help", _EDITOR_HELP, back_label="Back to help")
                case "workspace":
                    return self._show_workspace_tools(lobby=True)
                case "settings":
                    self._show_live_settings(sessions, first)
                case "archive":
                    return self._workspace_action("archive") or False
                case _:
                    return False

    def _lobby_sessions(self) -> tuple[LobbySession, ...]:
        inventory = run_writing_wait(
            self.ui.terminal, self._theme, "Loading sessions…", self.root.name, lambda: WritingSession.list(self.root),
            fallback_notice=False, retained=self._retained,
        )
        return tuple(
            LobbySession(
                item.identity.session_id,
                item.state.value.replace("_", " ").capitalize(),
                item.state is GitSessionResourceState.READY,
                "Last opened in this run" if item.identity.session_id == self.last_session_id
                else "Local writing session",
            )
            for item in inventory.sessions
        )

    def _dispatch_lobby(self, selection: LobbySelection, sessions: tuple[LobbySession, ...]) -> bool | Path:
        match selection.action:
            case "quit":
                return self._confirm_quit()
            case "workspace" | "commands" | "menu":
                return self._show_workspace_tools(lobby=True)
            case "archive":
                return self._workspace_action("archive") or False
            case "settings":
                self._show_live_settings(sessions, selection.first)
            case "inspect":
                return self._workspace_action("inspect", lobby=True) or False
            case "help":
                return self._show_help(sessions, selection.first)
            case "new":
                if selection.session_id is not None:
                    return self._edit_document(self._attach(selection.session_id, create=True))
            case "open":
                if selection.session_id is not None:
                    return self._edit_document(self._attach(selection.session_id))
        return False

    def _run_lobby(self) -> bool | Path:
        notice = None
        first = 0
        while self.session is None:
            try:
                sessions = self._lobby_sessions()
                selection = run_lobby(
                    self.ui.terminal, root=self.root, sessions=sessions,
                    theme=self._theme, notice=notice, first=first, retained=self._retained,
                )
            except ExternalViewUnavailableError:
                return self._show_workspace_tools(lobby=True)
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                self.ui.show(str(error))
                return True
            first, notice = selection.first, None
            try:
                result = self._dispatch_lobby(selection, sessions)
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                notice = str(error)
                if self.session is not None:
                    self.ui.show(notice)
                continue
            if result:
                return result
        return False

    def _choose_manuscript(self, session: WritingSession, title: str) -> str | None:
        paths = run_writing_wait(
            self.ui.terminal, self._theme, "Loading documents…", session.session_id, session.manuscripts,
            retained=self._retained,
        )
        if not paths:
            self.ui.show("No saved manuscripts. Use New manuscript to create a draft.")
            return None
        return self.ui.choose(title, tuple(Choice(path, path) for path in paths), theme=self._theme)

    def _open_document(self, session: WritingSession) -> bool | Path:
        selected = self.ui.choose(
            "Writing mode",
            tuple(Choice(mode.value, mode.name.replace("_", " ").capitalize()) for mode in AuthoringTarget),
            theme=self._theme,
        )
        if selected is None:
            return False
        mode = AuthoringTarget(selected)
        path = None
        if mode is AuthoringTarget.MANUSCRIPT:
            path = self._choose_manuscript(session, "Choose manuscript")
            if path is None:
                return False
        return self._edit_document(session, OpenDocument(mode, path))

    def _edit_document(
        self, session: WritingSession, document: OpenDocument = OpenDocument(AuthoringTarget.GLOBAL_OUTLINE),
    ) -> bool | Path:
        transition: tuple[str, bool | Path | str] | None = None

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
                case "workspace":
                    selected = self._show_workspace_tools(lobby=True)
                    if selected:
                        transition = ("workspace", selected)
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
                        transition = ("session", selected)
                        return True
                case "pause":
                    transition = ("pause", False)
                    return True
            return self._theme

        while True:
            session.editor(
                self.ui.terminal, document, theme=self._theme, navigate=navigate, advice_auth=self._show_auth,
                retained=self._retained,
            )
            match transition:
                case ("session", str(name)):
                    session = self._attach(name)
                    document = OpenDocument(AuthoringTarget.GLOBAL_OUTLINE)
                    transition = None
                case ("workspace", bool() | Path() as destination):
                    return destination
                case _:
                    if transition is not None and transition[0] == "pause":
                        self._replace_session(None)
                    return False

    def _choose_commit_status_session(self, *, lobby: bool = False) -> None:
        sessions = WritingSession.list(self.root).sessions
        if not sessions:
            self._show_workspace_report("Commit status", ("No writing sessions to inspect.",), lobby=lobby)
            return
        selected = self.ui.choose(
            "Commit status session",
            tuple(Choice(item.identity.session_id, item.identity.session_id) for item in sessions),
            theme=self._theme,
        )
        if selected is not None:
            self._show_commit_status(selected, lobby=lobby)

    def _show_commit_status(self, session_id: str, *, lobby: bool = False) -> None:
        result = WritingSession.inspect_commit(self.root, session_id)
        if result is None:
            self._show_workspace_report("Commit status", ("No pending Commit.",), lobby=lobby)
            return
        state = result.state.value.replace("_", " ").capitalize()
        lines = [f"Commit status · {state}", f"Preview · {result.preview_id}"]
        if result.commit_id is not None:
            lines.append(f"Commit · {result.commit_id}")
        if result.settlement_required:
            lines.append("This Commit still requires recovery.")
        self._show_workspace_report("Commit status", tuple(lines), lobby=lobby)

    def _show_writing_tools(self, session: WritingSession, runner: Runner) -> bool | Path:
        choice = self.ui.choose(
            "Writing tools",
            (
                Choice("edit", "Open document"), Choice("new", "New manuscript"),
                Choice("rename", "Rename manuscript"), Choice("delete", "Delete manuscript"),
                Choice("commit", "Selected Commit"), Choice("recovery", "Inspect Commit status"),
            ),
            theme=self._theme,
        )
        match choice:
            case "edit":
                return self._open_document(session)
            case "recovery":
                self._show_commit_status(session.session_id)
            case "commit":
                session.commit(self.ui.terminal, theme=self._theme)
            case "new":
                path = self.ui.ask("New manuscript path")
                if path:
                    created = _submit(self.ui, session, runner, CreateManuscript(path), theme=self._theme)
                    if created.result.status is CommandStatus.COMPLETED:
                        return self._edit_document(session, OpenDocument(AuthoringTarget.MANUSCRIPT, path))
                    else:
                        self.ui.show(created.result.message or created.result.status.value.capitalize())
            case "rename" | "delete":
                path = self._choose_manuscript(session, f"{choice.capitalize()} manuscript")
                if path is None:
                    return False
                paths = [path]
                if choice == "rename":
                    target = self.ui.ask("New manuscript path")
                    if not target:
                        return False
                    paths.append(target)
                _apply_file_action(self.ui, session, runner, choice, paths, theme=self._theme)
        return False

    def _show_session_actions(self, runner: Runner) -> bool | Path:
        session = self.session
        if session is None:
            return False
        selection = self.ui.choose(
            f"Writing session · {session.session_id}",
            (
                Choice("documents", "Documents"),
                Choice("writing", "Writing tools"),
                Choice("commit", "Review saved changes"),
                Choice("settings", "Settings"),
                Choice("workspace", "Workspace"),
                Choice("help", "Help"),
                Choice("pause", "Pause session"),
                Choice("quit", "Quit Story"),
            ),
            theme=self._theme,
        )
        match selection:
            case "documents":
                return self._open_document(session)
            case "writing":
                return self._show_writing_tools(session, runner)
            case "commit":
                session.commit(self.ui.terminal, theme=self._theme)
            case "settings":
                self._show_live_settings(self._lobby_sessions(), 0)
            case "workspace":
                return self._show_workspace_tools(lobby=True)
            case "help":
                return self._show_help(self._lobby_sessions())
            case "quit":
                return self._confirm_quit()
            case None | "pause":
                self._replace_session(None)
        return False

    def run(self, selected: str | None) -> int | Path:
        try:
            if selected is not None:
                entered = self._edit_document(self._attach(selected))
                if isinstance(entered, Path):
                    return entered
                if entered:
                    return 0
            with Runner() as runner:
                while True:
                    try:
                        result = self._run_lobby() if self.session is None else self._show_session_actions(runner)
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

    def archive_settings(current: MenuTheme) -> MenuTheme:
        nonlocal settings
        location = previous_workspace or root
        menu = _WritingMenu(location, ui, settings, preference=appearance_path(), theme=current)
        menu._show_live_settings((), 0, allow_auth=workspace_format(location) == 3)
        settings = menu.settings
        return menu._theme

    with InteractiveInputLifecycle(terminal).session():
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
                    choice = ui.choose(
                        f"Workspace · {root}",
                        (Choice("open", "Open workspace"), Choice("init", "Initialize workspace"),
                         Choice("quit", "Quit")),
                        theme=theme,
                    )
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
                menu = _WritingMenu(workspace.main_root, ui, settings, preference=preference, theme=theme)
                result = menu.run(selected or workspace.session_id)
                settings = menu.settings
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
