"""Interactive entry for direct local writing through the borrowed terminal."""

from __future__ import annotations

import shlex
import sys
from asyncio import Runner
from pathlib import Path

from .agents import ROSTER
from .conversation_storage.v2_archive_reader import read_v2_history
from .errors import StoryWritingAgentsError
from .interactive_terminal import (
    ControlOutcomeKind,
    InteractiveInputLifecycle,
    InteractivePromptInput,
    InteractiveSemanticOutput,
    InteractiveTerminal,
    Notice,
    Prompt,
    build_stream_terminal,
)
from .provider_adapter import AgentExecutionProfile, ExecutionValueSource
from .workspace.writing_workspace import initialize_writing_workspace, workspace_format
from .writing_archive import archive_overview, archive_record, export_archive, search_archive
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
from .writing_session import WritingSession

_COMMANDS = (
    "edit MODE [PATH]     Open a document in the editor",
    "Modes: global_outline, part_outlines, character_sheets, narrative_rules, manuscript",
    "new PATH             Open a new manuscript draft",
    "rename PATH NEW_PATH Rename an existing manuscript",
    "delete PATH           Delete a manuscript after confirmation",
    "commit               Preview and commit selected saved files",
    "help                 Show writing commands",
    "exit                 Close the writing session",
)


class _Terminal:
    def __init__(self, terminal: InteractiveTerminal) -> None:
        self.terminal = terminal
        self._prompt = InteractivePromptInput(terminal)
        self._output = InteractiveSemanticOutput(terminal)

    def ask(self, label: str) -> str | None:
        result = self._prompt.read_prompt(Prompt(label))
        return result.text if result.kind is ControlOutcomeKind.COMMIT else None

    def show(self, message: str) -> None:
        self._output.write_component(Notice(message))


def _profiles(model: str | None) -> dict[str, AgentExecutionProfile] | None:
    if model is None:
        return None
    default, explicit = ExecutionValueSource.PROVIDER_DEFAULT, ExecutionValueSource.LAUNCH_OVERRIDE
    return {agent_id: AgentExecutionProfile(agent_id, "codex", default, model, explicit, None, default)
            for agent_id in ROSTER}


def _choose_session(root: Path, selected: str | None, ui: _Terminal, model: str | None) -> WritingSession | None:
    profiles = _profiles(model)
    if selected is not None:
        return WritingSession(root, selected, profiles=profiles)
    ui.show("Writing sessions")
    for item in WritingSession.list(root).sessions:
        ui.show(f"{item.identity.session_id}  ·  {item.state.value}")
    choice = ui.ask("Enter a session ID, new SESSION, or exit")
    if choice is None or choice.strip() in {"", "exit"}:
        return None
    tokens = shlex.split(choice)
    if len(tokens) == 2 and tokens[0] == "new":
        return WritingSession.create(root, tokens[1], profiles=profiles)
    if len(tokens) != 1:
        raise ValueError("Enter one session ID or new SESSION.")
    return WritingSession(root, tokens[0], profiles=profiles)


def _apply_file_action(ui: _Terminal, session: WritingSession, runner: Runner, action: str, arguments: list[str]) -> None:
    count = 2 if action == "rename" else 1
    if len(arguments) != count:
        raise ValueError("Enter rename PATH NEW_PATH or delete PATH.")
    path = arguments[0]
    revision = session.load_document(path).sha256
    if revision is None:
        raise ValueError("Choose an existing saved manuscript.")
    if action == "delete":
        if ui.ask(f"Delete {path}. Type delete to confirm") != "delete":
            return
        command = DeleteManuscript(path, revision, True)
    else:
        command = RenameManuscript(path, arguments[1], revision)
    outcome = _submit(ui, session, runner, command)
    ui.show(outcome.result.message or outcome.result.status.value.capitalize())


def _submit(ui: _Terminal, session: WritingSession, runner: Runner, command: WritingArguments):
    outcome = runner.run(session.submit(command))
    if outcome.result.pending_id is not None:
        for warning in outcome.result.warnings:
            location = warning.path if warning.line is None else f"{warning.path}:{warning.line}"
            reason = warning.code.value.replace("_", " ")
            ui.show(" · ".join(filter(None, (reason, location, warning.related_path or warning.heading))))
        if outcome.advice:
            ui.show(f"Lead · {outcome.advice.response_text}")
        decision = ui.ask("Type ignore to continue, or Enter to cancel")
        outcome = runner.run(session.decide(CommandDecision(
            outcome.result.pending_id, DecisionChoice.IGNORE if decision == "ignore" else DecisionChoice.CANCEL,
        )))
    return outcome


def _write(ui: _Terminal, session: WritingSession) -> int:
    ui.show("Writing · Codex")
    for description in _COMMANDS:
        ui.show(description)
    with Runner() as runner:
        while True:
            request = ui.ask("Writing command")
            if request is None or request.strip() == "exit":
                return 0
            try:
                tokens = shlex.split(request)
                if not tokens:
                    continue
                action, *args = tokens
                if action == "edit":
                    session.editor(ui.terminal, parse_writing_arguments(("open_document", *args)))
                elif action == "new" and len(args) == 1:
                    created = _submit(ui, session, runner, CreateManuscript(args[0]))
                    if created.result.status is CommandStatus.COMPLETED:
                        session.editor(ui.terminal, OpenDocument(AuthoringTarget.MANUSCRIPT, args[0]))
                    else:
                        ui.show(created.result.message or created.result.status.value.capitalize())
                elif action == "commit" and not args:
                    session.commit(ui.terminal)
                elif action in {"rename", "delete"}:
                    _apply_file_action(ui, session, runner, action, args)
                elif action == "help" and not args:
                    for description in _COMMANDS:
                        ui.show(description)
                else:
                    ui.show("Unknown writing command. Enter help for the available commands.")
            except (StoryWritingAgentsError, OSError, ValueError) as error:
                ui.show(str(error))


def _read_archive(root: Path, ui: _Terminal) -> int:
    ui.show("v2 Story archive · Read only")
    ui.show("list · read SESSION CONVERSATION · search QUERY · export FILE · exit")
    while True:
        request = ui.ask("Archive command")
        if request is None or request.strip() == "exit":
            return 0
        try:
            tokens = shlex.split(request)
            if tokens == ["list"]:
                for group in archive_overview(root)["sessions"]:
                    ui.show(group["id"])
                    for item in group["conversations"]:
                        ui.show(f"{item['id']}  ·  {item['subject']}  ·  {item['status']}")
            elif len(tokens) == 3 and tokens[0] == "read":
                for record in read_v2_history(root, tokens[1], tokens[2]):
                    event = archive_record(record)
                    ui.show(f"{event['sequence']}  ·  {event['kind']}")
                    if event["requires_inspection"]:
                        ui.show("Historical operation requires inspection.")
                    for field in event["fields"]:
                        ui.show(f"{field['key']}  ·  {field['text']}")
            elif len(tokens) >= 2 and tokens[0] == "search":
                for event in search_archive(root, " ".join(tokens[1:])):
                    ui.show(f"{event['session']} · {event['conversation']} · {event['sequence']} · {event['kind']}")
            elif len(tokens) == 2 and tokens[0] == "export":
                receipt = export_archive(root, Path(tokens[1]))
                ui.show(f"Exported {receipt['path']}")
                ui.show(f"SHA-256 {receipt['sha256']}")
            else:
                ui.show("Enter list, read SESSION CONVERSATION, search QUERY, export FILE, or exit.")
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            ui.show(str(error))


def run_writing_terminal(root: Path, selected: str | None, *, codex_model: str | None) -> int:
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    ui = _Terminal(terminal)
    with InteractiveInputLifecycle(terminal).session():
        version = workspace_format(root)
        if version == 2:
            return _read_archive(root, ui)
        if version is None:
            ui.show("Story v3 writing workspace")
            if ui.ask(f"Initialize {root}. Type init to continue") != "init":
                return 0
            initialize_writing_workspace(root)
        session = _choose_session(root, selected, ui, codex_model)
        if session is None:
            return 0
        with session:
            return _write(ui, session)


def run_archive_copy(session: WritingSession, runner: Runner, command: SaveDocument):
    """Present active v3 save preflight for a file the user selected explicitly."""
    terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
    with InteractiveInputLifecycle(terminal).session():
        return _submit(_Terminal(terminal), session, runner, command)
