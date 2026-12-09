"""Interactive entry for direct local writing through the borrowed terminal."""

from __future__ import annotations

import sys
from asyncio import Runner
from collections.abc import Awaitable, Callable
from functools import cache
from pathlib import Path
from typing import cast

from .errors import StoryWritingAgentsError, WorkspaceFormatError
from .git.session_contracts import GitSessionResourceState
from .interactive_terminal import (
    AdvisoryProgressRequest,
    Choice,
    ControlOutcomeKind,
    ExternalViewUnavailableError,
    InteractiveAdvisoryProgress,
    InteractiveChoiceMenu,
    InteractiveInputLifecycle,
    InteractiveMainInput,
    InteractivePromptInput,
    InteractiveSemanticOutput,
    InteractiveTerminal,
    MenuTheme,
    Notice,
    Prompt,
    TerminalActionKind,
    build_stream_terminal,
)
from .interactive_terminal.selected_commit_view import SelectedCommitView
from .workspace.schema import validate_workspace_identifier
from .workspace.writing_workspace import initialize_writing_workspace, require_writing_workspace, workspace_format
from .writing_advice import AdviceMessage
from .writing_archive import archive_markdown_paths, prepare_archive_copy, read_archive_markdown
from .writing_archive_terminal import run_archive_terminal
from .writing_cli_appearance import appearance_path, load_appearance, save_appearance
from .writing_cli_commands import CommandScope, complete_command, help_lines, parse_command
from .writing_cli_settings import AdviceSettings, codex_auth_lines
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
    parse_writing_arguments,
)
from .writing_lobby_view import LobbySelection, LobbySession, LobbySettings, run_lobby, run_lobby_settings
from .writing_session import WritingSession

class _Terminal:
    def __init__(self, terminal: InteractiveTerminal) -> None:
        self.terminal = terminal
        self._prompt = InteractivePromptInput(terminal)
        self._main = InteractiveMainInput(terminal)
        self._choice_menu = InteractiveChoiceMenu(terminal)
        self._progress = InteractiveAdvisoryProgress(terminal)
        self._output = InteractiveSemanticOutput(terminal)

    def ask(self, label: str) -> str | None:
        result = self._prompt.read_prompt(Prompt(label))
        return result.text if result.kind is ControlOutcomeKind.COMMIT else None

    def choose(
        self, title: str, choices: tuple[Choice, ...], *,
        theme: MenuTheme, selected_id: str | None = None, space_select: bool = False,
    ) -> str | None:
        outcome = self._choice_menu.read(
            title, choices, theme=theme, selected_id=selected_id, space_select=space_select,
        )
        if outcome.kind is ControlOutcomeKind.INTERRUPT:
            raise KeyboardInterrupt
        return outcome.text

    def confirm(self, title: str, text: str, choice: str, shortcut: str, *, theme: MenuTheme) -> bool:
        try:
            return SelectedCommitView(self.terminal, theme=theme).confirm(title, text, choice, shortcut)
        except ExternalViewUnavailableError:
            self.show(text)
            return self.choose(
                title, (Choice("cancel", "Cancel"), Choice("approve", choice)), theme=theme,
            ) == "approve"

    def show(self, message: str) -> None:
        self._output.write_component(Notice(message))

    def read_command(
        self, scope: CommandScope, available_ids: Callable[[], tuple[str, ...]], *,
        session_id: str | None = None,
    ) -> str | None:
        def project(buffer: str, cursor: int):
            try:
                return complete_command(scope, buffer, cursor, available_ids)
            except (StoryWritingAgentsError, OSError, ValueError):
                return None

        result = self._main.read_commands(
            project, session_id=session_id, allow_empty=True,
        )
        if result.kind is TerminalActionKind.INTERRUPT:
            raise KeyboardInterrupt
        return result.text if result.kind is TerminalActionKind.LINE else None

    def progress(self, args: list[str]) -> None:
        match [value.lower() for value in args]:
            case [] | ["toggle"]:
                self.terminal.toggle_progress_frame()
            case ["on" | "expanded" | "show"]:
                self.terminal.progress_frame_collapsed = False
            case ["off" | "collapsed" | "hide"]:
                self.terminal.progress_frame_collapsed = True
            case _:
                raise ValueError("Usage: /progress [on | off | toggle]")
        state = "off" if self.terminal.progress_frame_collapsed else "on"
        self.show(f"Progress display · {state}")

    async def run_advice(self, operation: Awaitable[AdviceMessage], agent: str) -> AdviceMessage:
        self._progress.begin((AdvisoryProgressRequest(agent, "writing-advice", "Review writing conditions"),))
        return cast(AdviceMessage, await self._progress.run(operation))


def _apply_file_action(
    ui: _Terminal, session: WritingSession, runner: Runner, action: str, arguments: list[str], *,
    theme: MenuTheme | None,
) -> None:
    count = 2 if action == "rename" else 1
    if len(arguments) != count:
        raise ValueError("Enter rename PATH NEW_PATH or delete PATH.")
    path = arguments[0]
    if session.has_unsaved_changes(path):
        raise ValueError("Save the manuscript before renaming or deleting it.")
    revision = session.load_document(path).sha256
    if revision is None:
        raise ValueError("Choose an existing saved manuscript.")
    if action == "delete":
        if theme is None:
            confirmed = ui.ask(f"Delete {path}. Type delete to confirm") == "delete"
        else:
            confirmed = ui.choose(
                "Confirm manuscript deletion",
                (Choice("cancel", "Cancel"), Choice("delete", f"Delete {path}")),
                theme=theme,
            ) == "delete"
        if not confirmed:
            return
        command = DeleteManuscript(path, revision, True)
    else:
        command = RenameManuscript(path, arguments[1], revision)
    outcome = _submit(ui, session, runner, command, theme=theme)
    ui.show(outcome.result.message or outcome.result.status.value.capitalize())


def _submit(
    ui: _Terminal, session: WritingSession, runner: Runner, command: WritingArguments, *,
    theme: MenuTheme | None = None,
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
        if theme is None:
            ignore = ui.ask("Type ignore to continue, or Enter to cancel") == "ignore"
        elif isinstance(command, SaveDocument):
            ignore = ui.confirm("Warning decision", "\n".join(lines), "Ignore once", "i", theme=theme)
        else:
            choices = tuple(Choice(f"warning-{i}", line, enabled=False) for i, line in enumerate(lines))
            ignore = ui.choose(
                "Warning decision", (*choices, Choice("cancel", "Cancel"), Choice("ignore", "Ignore once")),
                theme=theme,
            ) == "ignore"
    except KeyboardInterrupt:
        runner.run(session.decide(CommandDecision(pending, DecisionChoice.CANCEL)))
        raise
    return runner.run(session.decide(CommandDecision(
        pending, DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL,
    )))


def _writing_action(
    ui: _Terminal, session: WritingSession, runner: Runner, action: str, args: list[str], *,
    theme: MenuTheme, menu: bool = False,
) -> None:
    decision_theme = theme if menu else None
    match action, args:
        case "edit", _:
            session.editor(ui.terminal, parse_writing_arguments(("open_document", *args)), theme=theme)
        case "new", [path]:
            created = _submit(ui, session, runner, CreateManuscript(path), theme=decision_theme)
            if created.result.status is CommandStatus.COMPLETED:
                session.editor(ui.terminal, OpenDocument(AuthoringTarget.MANUSCRIPT, path), theme=theme)
            else:
                ui.show(created.result.message or created.result.status.value.capitalize())
        case "commit", []:
            session.commit(ui.terminal, theme=theme)
        case "rename" | "delete", _:
            _apply_file_action(ui, session, runner, action, args, theme=decision_theme)
        case _:
            ui.show("Unknown writing command. Enter /help for available commands.")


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


def _copy_from_archive(root: Path, ui: _Terminal, theme: MenuTheme) -> None:
    paths = archive_markdown_paths(root)
    if not paths:
        ui.show("No saved Markdown documents are available.")
        return
    source = ui.choose("Choose saved Markdown", tuple(Choice(path, path) for path in paths), theme=theme)
    if source is None:
        return
    target = _prompt_path(ui, "Destination v3 workspace folder")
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
    name = ui.choose("Destination writing session", tuple(Choice(item, item) for item in sessions), theme=theme)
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
        detail = "\n".join((
            f"Source archive · {root}", f"Saved source · {source}",
            f"Destination workspace · {workspace.main_root}", f"Destination session · {name}",
            f"Destination path · {destination}",
        ))
        if not ui.confirm("Copy archived Markdown", detail, "Save copy", "s", theme=theme):
            return
        outcome = _submit(ui, session, runner, command, theme=theme)
        if outcome.result.status is CommandStatus.COMPLETED:
            ui.show(f"Saved archive copy · {destination}")
        else:
            ui.show(outcome.result.message or outcome.result.status.value.capitalize())


class _WritingMenu:
    def __init__(
        self, root: Path, ui: _Terminal, codex_model: str | None, *,
        preference: Path, theme: MenuTheme,
    ) -> None:
        self.root = root
        self.ui = ui
        self.settings = AdviceSettings(codex_model)
        self._appearance_path = preference
        self._theme = theme
        self.session: WritingSession | None = None
        self.last_session_id: str | None = None

    def _ready_ids(self) -> tuple[str, ...]:
        return tuple(
            item.identity.session_id for item in WritingSession.list(self.root).sessions
            if item.state is GitSessionResourceState.READY
        )

    def _list_sessions(self) -> None:
        for line in self._session_lines():
            self.ui.show(line)

    def _session_lines(self) -> tuple[str, ...]:
        return tuple(
            f"{item.identity.session_id}  ·  {item.state.value}"
            for item in WritingSession.list(self.root).sessions
        ) or ("No writing sessions. Use /session create NAME.",)

    def _orientation(self) -> None:
        self.ui.show("Writing · Codex" if self.session is not None else "Story v3 · Writing sessions")
        self.ui.show(f"Workspace: {self.root}")
        self.ui.show(f"Session: {self.session.session_id}" if self.session is not None else "Session: lobby")
        self.ui.show("Enter: Actions · /help · Tab · /quit")

    def _replace_session(self, replacement: WritingSession | None) -> None:
        previous, self.session = self.session, replacement
        if previous is not None:
            previous.close()
        if replacement is not None:
            self.last_session_id = replacement.session_id
        self._orientation()

    def _attach(self, name: str, *, create: bool = False) -> WritingSession:
        validate_workspace_identifier(name)
        states = {item.identity.session_id: item.state for item in WritingSession.list(self.root).sessions}
        if create and name in states:
            raise ValueError(f"Writing session {name} already exists. Use /session resume {name}.")
        if not create:
            state = states.get(name)
            if state is None:
                raise ValueError(f"No writing session named {name}. Use /session list or /session create NAME.")
            if state is not GitSessionResourceState.READY:
                raise ValueError(f"Writing session {name} is {state.value}. Use /session list to check readiness.")
            if self.session is not None and self.session.session_id == name:
                self.ui.show(f"Session: {name}")
                return self.session
        opening = WritingSession.create if create else WritingSession
        session = opening(
            self.root, name, profiles=self.settings.profiles(),
            codex_model_override=self.settings.model_override, language_by_agent=self.settings.languages(),
        )
        self._replace_session(session)
        return session

    def _session_command(self, args: list[str]) -> None:
        match args:
            case [] | ["list"]:
                self._list_sessions()
            case ["create", name]:
                self._attach(name, create=True)
            case ["resume", name]:
                self._attach(name)
            case ["resume"]:
                ready = self._ready_ids()
                if self.last_session_id is not None and self.last_session_id in ready:
                    self._attach(self.last_session_id)
                elif len(ready) == 1:
                    self._attach(ready[0])
                else:
                    self._list_sessions()
                    if ready:
                        self.ui.show("Choose a writing session with /session resume NAME.")
            case ["pause"] if self.session is not None:
                self._replace_session(None)
            case _:
                scope = CommandScope.WRITING if self.session is not None else CommandScope.LOBBY
                self.ui.show(help_lines(scope, ["/session"])[0])

    def _apply_settings(self, args: list[str]) -> None:
        settings = self.settings.update(args)
        lines = settings.lines(self.root, args)
        if settings != self.settings and self.session is not None:
            self.session.update_advice_settings(
                settings.profiles(), settings.languages(), codex_model_override=settings.model_override,
            )
        self.settings = settings
        for line in lines:
            self.ui.show(line)

    def _choose_appearance(self) -> None:
        selected = self.ui.choose(
            "Appearance",
            tuple(Choice(theme.value, theme.value.title()) for theme in MenuTheme),
            theme=self._theme,
            selected_id=self._theme.value,
        )
        if selected is None or selected == self._theme.value:
            return
        self.ui.show(self._set_appearance(MenuTheme(selected)))

    def _set_appearance(self, theme: MenuTheme) -> str:
        try:
            save_appearance(self._appearance_path, theme)
        except OSError:
            return "Appearance unchanged: the local preference could not be saved."
        self._theme = theme
        return f"Appearance · {theme.value.title()}"

    def _show_advice_settings(self) -> None:
        self._apply_settings([])
        choice = self.ui.choose(
            "Advice settings",
            (Choice("model", "Codex model"), Choice("language", "Reply language")),
            theme=self._theme,
        )
        if choice is not None:
            self._show_advice_preference(choice)

    def _show_advice_preference(self, field: str, *, offer_korean: bool = False) -> None:
        choices = (Choice("default", "Use workspace default"),)
        if offer_korean and field == "language":
            choices += (Choice("ko", "Korean (ko)"),)
        action = self.ui.choose(
            "Advice preference",
            (*choices, Choice("override", "Enter an override")),
            theme=self._theme,
        )
        if action in ("default", "ko"):
            self._apply_settings([field, action])
        elif action == "override":
            value = self.ui.ask("Codex model" if field == "model" else "Reply language")
            if value:
                self._apply_settings([field, value])

    def _show_live_settings(self, sessions: tuple[LobbySession, ...], first: int) -> None:
        notice = focus = None
        while True:
            model, language, _ = self.settings.lines(self.root, [])
            action = run_lobby_settings(
                self.ui.terminal, root=self.root, sessions=sessions, theme=self._theme,
                settings=LobbySettings(
                    model.removeprefix("Codex model · "),
                    language.removeprefix("Reply language · "),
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
                        self._show_advice_preference(action, offer_korean=True)
                    case "auth":
                        self._show_lobby_summary(
                            "Codex sign-in status", tuple(codex_auth_lines(self.root)),
                            back_label="Back to Settings",
                        )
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
            return self.ui.confirm(
                "Quit Story", "Close this local Story workspace?", "Quit Story", "q", theme=self._theme,
            )
        return self._workspace_action(action, lobby=lobby) or False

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
                self._show_workspace_report(
                    "Codex sign-in status", tuple(codex_auth_lines(self.root)), lobby=lobby,
                )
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

    def _dispatch_lobby(self, selection: LobbySelection, sessions: tuple[LobbySession, ...]) -> bool | Path:
        match selection.action:
            case "quit":
                return True
            case "workspace":
                return self._show_workspace_tools(lobby=True)
            case "archive":
                return self._workspace_action("archive") or False
            case "settings":
                self._show_live_settings(sessions, selection.first)
            case "inspect":
                return self._workspace_action("inspect", lobby=True) or False
            case "help":
                self._show_lobby_summary(
                    "Help and actions",
                    (
                        "Open a local session or create a new one.",
                        "Use Tab or the arrow keys and press Enter to activate.",
                        "Use Escape to open the command prompt.",
                    ),
                )
            case "new":
                name = self.ui.ask("Session name")
                if name:
                    self._open_document(self._attach(name, create=True))
            case "open":
                if selection.session_id is not None:
                    self._open_document(self._attach(selection.session_id))
        return False

    def _run_lobby(self) -> bool | Path | None:
        notice = None
        first = 0
        while self.session is None:
            try:
                sessions = tuple(
                    LobbySession(
                        item.identity.session_id,
                        item.state.value.replace("_", " ").capitalize(),
                        item.state is GitSessionResourceState.READY,
                        "Last opened in this run" if item.identity.session_id == self.last_session_id
                        else "Local writing session",
                    )
                    for item in WritingSession.list(self.root).sessions
                )
                selection = run_lobby(
                    self.ui.terminal, root=self.root, sessions=sessions,
                    theme=self._theme, notice=notice, first=first,
                )
            except ExternalViewUnavailableError:
                return None
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                self.ui.show(str(error))
                return None
            if selection.action == "commands":
                return None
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

    def _show_settings(self) -> None:
        choices = (Choice("appearance", "Appearance"), Choice("advice", "Advice settings"))
        while True:
            choice = self.ui.choose("Settings", choices, theme=self._theme)
            if choice == "appearance":
                self._choose_appearance()
            else:
                if choice == "advice":
                    self._show_advice_settings()
                return

    def _choose_manuscript(self, session: WritingSession, title: str) -> str | None:
        paths = session.manuscripts()
        if not paths:
            self.ui.show("No saved manuscripts. Use New manuscript to create a draft.")
            return None
        return self.ui.choose(title, tuple(Choice(path, path) for path in paths), theme=self._theme)

    def _open_document(self, session: WritingSession) -> None:
        selected = self.ui.choose(
            "Writing mode",
            tuple(Choice(mode.value, mode.name.replace("_", " ").capitalize()) for mode in AuthoringTarget),
            theme=self._theme,
        )
        if selected is None:
            return
        mode = AuthoringTarget(selected)
        path = None
        if mode is AuthoringTarget.MANUSCRIPT:
            path = self._choose_manuscript(session, "Choose manuscript")
            if path is None:
                return
        session.editor(self.ui.terminal, OpenDocument(mode, path), theme=self._theme)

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

    def _show_writing_tools(self, session: WritingSession, runner: Runner) -> None:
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
                self._open_document(session)
            case "recovery":
                self._show_commit_status(session.session_id)
            case "commit":
                session.commit(self.ui.terminal, theme=self._theme)
            case "new":
                path = self.ui.ask("New manuscript path")
                if path:
                    _writing_action(self.ui, session, runner, choice, [path], theme=self._theme, menu=True)
            case "rename" | "delete":
                path = self._choose_manuscript(session, f"{choice.capitalize()} manuscript")
                if path is None:
                    return
                paths = [path]
                if choice == "rename":
                    target = self.ui.ask("New manuscript path")
                    if not target:
                        return
                    paths.append(target)
                _apply_file_action(self.ui, session, runner, choice, paths, theme=self._theme)

    def _show_actions(self, scope: CommandScope, runner: Runner) -> bool | Path:
        progress = "Off" if self.ui.terminal.progress_frame_collapsed else "On"
        choices = (
            Choice("open", "Open session"),
            Choice("create", "Create session"),
            Choice("list", "List sessions"),
        )
        if self.session is not None:
            choices += (Choice("pause", "Pause session"), Choice("writing", "Writing tools"))
        choices += (
            Choice("settings", "Settings"),
            Choice("progress", f"Progress display: {progress}"),
            Choice("help", "Help"),
            Choice("quit", "Quit"),
            Choice("workspace", "Workspace tools"),
        )
        match self.ui.choose("Actions", choices, theme=self._theme):
            case "open":
                names = self._ready_ids()
                if not names:
                    self.ui.show("No ready sessions. Use Actions to create a session.")
                    return False
                name = self.ui.choose(
                    "Open session", tuple(Choice(name, name) for name in names), theme=self._theme,
                )
                if name is not None:
                    self._session_command(["resume", name])
            case "create":
                name = self.ui.ask("Session name")
                if name:
                    self._session_command(["create", name])
            case "list" | "pause" as action:
                self._session_command([action])
            case "settings":
                self._show_settings()
            case "writing" if self.session is not None:
                self._show_writing_tools(self.session, runner)
            case "progress":
                self._dispatch("/progress", [], scope, runner)
            case "help":
                self._dispatch("/help", [], scope, runner)
            case "quit":
                return True
            case "workspace":
                return self._show_workspace_tools()
        return False

    def _dispatch(self, action: str, args: list[str], scope: CommandScope, runner: Runner) -> None:
        match action, args:
            case "", []:
                return
            case "/help", _:
                for line in help_lines(scope, args):
                    self.ui.show(line)
                if not args:
                    self.ui.show("Press Enter on an empty prompt to open Actions.")
            case "help", [] if self.session is not None:
                self._dispatch("/help", [], scope, runner)
            case "/session", _:
                self._session_command(args)
            case "/auth", []:
                for line in codex_auth_lines(self.root):
                    self.ui.show(line)
            case "/auth", _:
                self.ui.show("Usage: /auth")
            case "/settings", _:
                self._apply_settings(args)
            case "/progress", _:
                self.ui.progress(args)
            case _, _ if self.session is not None:
                _writing_action(self.ui, self.session, runner, action, args, theme=self._theme)
            case "new", [name]:
                self._attach(name, create=True)
            case _, [] if not action.startswith("/"):
                self._attach(action)
            case _:
                self.ui.show("Enter /help for available commands.")

    def run(self, selected: str | None) -> int | Path:
        live_lobby = selected is None
        try:
            if selected is not None:
                self._attach(selected)
            with Runner() as runner:
                while True:
                    if live_lobby and self.session is None:
                        result = self._run_lobby()
                        if isinstance(result, Path):
                            return result
                        if result:
                            return 0
                        if result is None:
                            live_lobby = False
                            self._orientation()
                    scope = CommandScope.LOBBY if self.session is None else CommandScope.WRITING
                    name = None if self.session is None else self.session.session_id
                    request = self.ui.read_command(scope, cache(self._ready_ids), session_id=name)
                    if request is None:
                        return 0
                    try:
                        action, args = parse_command(scope, request)
                        if action in {"exit", "/quit"} and not args:
                            return 0
                        if request == "":
                            action = self._show_actions(scope, runner)
                            if isinstance(action, Path):
                                return action
                            if action:
                                return 0
                        else:
                            self._dispatch(action, args, scope, runner)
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
    with InteractiveInputLifecycle(terminal).session():
        while True:
            version = workspace_format(root)
            preference = appearance_path()
            theme = _read_menu_appearance(preference, ui)
            if version == 2:
                result = run_archive_terminal(
                    root, ui, theme=theme,
                    copy=lambda archive, _: _copy_from_archive(archive, ui, theme),
                    open_workspace=lambda _archive, _: _choose_workspace(ui),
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
                if workspace.session_id is not None and selected is not None and selected != workspace.session_id:
                    raise WorkspaceFormatError("The workspace belongs to a different writing session.")
                menu = _WritingMenu(workspace.main_root, ui, codex_model, preference=preference, theme=theme)
                result = menu.run(selected or workspace.session_id)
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
