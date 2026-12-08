"""Navigate saved v2 conversations in the read-only Story terminal."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path
from typing import Protocol

from .conversation_storage.archive import ConversationArchiveConversation
from .conversation_storage.v2_archive_reader import read_v2_archive, read_v2_history
from .conversations import CollaborationReadableRecord, project_collaboration_readable_history
from .errors import StoryWritingAgentsError
from .interactive_terminal import Choice, MenuTheme
from .writing_archive import archive_overview, archive_record, export_archive, search_archive
from .writing_cli_commands import CommandScope, help_lines, parse_command


class _Terminal(Protocol):
    def read_command(
        self, scope: CommandScope, available_ids: Callable[[], tuple[str, ...]], *,
        session_id: str | None = None,
    ) -> str | None: ...

    def show(self, message: str) -> None: ...

    def ask(self, label: str) -> str | None: ...

    def choose(
        self, title: str, choices: tuple[Choice, ...], *,
        theme: MenuTheme, selected_id: str | None = None, space_select: bool = False,
    ) -> str | None: ...

    def confirm(
        self, title: str, text: str, choice: str, shortcut: str, *, theme: MenuTheme,
    ) -> bool: ...


def _conversations(root: Path) -> tuple[ConversationArchiveConversation, ...]:
    return tuple(
        conversation
        for session in read_v2_archive(root).sessions
        for conversation in session.conversations
    )


def _identifier(item: ConversationArchiveConversation) -> str:
    return f"{item.session_id}/{item.conversation_id}"


def _conversation_ids(root: Path) -> tuple[str, ...]:
    conversations = _conversations(root)
    counts = Counter(item.conversation_id for item in conversations)
    return tuple(
        _identifier(item) if counts[item.conversation_id] > 1 else item.conversation_id
        for item in conversations
    )


def _conversation_summary(item: ConversationArchiveConversation) -> str:
    return f"{_identifier(item)}  ·  {item.subject}  ·  {item.status.value}"


def _matching_conversations(
    root: Path, *, include_archived: bool, query: str = "",
) -> tuple[ConversationArchiveConversation, ...]:
    needle = query.casefold()
    return tuple(
        item for item in _conversations(root)
        if (include_archived or item.status.value != "archived")
        and needle in _conversation_summary(item).casefold()
    )


def _show_conversations(
    ui: _Terminal, root: Path, *, include_archived: bool, query: str = "",
) -> None:
    matches = _matching_conversations(root, include_archived=include_archived, query=query)
    for item in matches:
        ui.show(_conversation_summary(item))
    if not matches:
        ui.show("No archived conversations match.")


def _choose(
    root: Path, target: str | None, current: str | None,
) -> ConversationArchiveConversation:
    conversations = _conversations(root)
    key = target or current
    matches = tuple(
        item for item in conversations
        if key is None or key in (item.conversation_id, _identifier(item))
    )
    if not matches:
        raise ValueError("No matching conversation. Enter /conversation list --all.")
    if len(matches) > 1:
        raise ValueError("Choose a conversation ID or SESSION/ID with /conversation list --all.")
    return matches[0]


def _show_transcript(ui: _Terminal, records: Iterable[CollaborationReadableRecord]) -> None:
    shown = False
    for record in records:
        event = archive_record(record)
        ui.show(f"{event['sequence']}  ·  {event['kind']}")
        if event["requires_inspection"]:
            ui.show("Historical operation requires inspection.")
        for field in event["fields"]:
            ui.show(f"{field['key']}  ·  {field['text']}")
        shown = True
    if not shown:
        ui.show("No archived records in this transcript range.")


def _positive_integer(value: str) -> int:
    if not value.isascii() or not value.isdigit() or len(value) > 18 or int(value) < 1:
        raise ValueError("Transcript count and sequence must be positive ASCII integers.")
    return int(value)


def _range_value(ui: _Terminal, prompt: str, previous: int | None) -> int | None:
    while (value := ui.ask(prompt)) is not None:
        if not value:
            return None
        try:
            return _positive_integer(value)
        except ValueError as error:
            ui.show(str(error))
    return previous


def _transcript(
    ui: _Terminal, root: Path, args: list[str], current: str | None,
) -> None:
    target = args[0] if args else None
    remainder = args[1:]
    count = start = None
    if target and target.startswith("--"):
        raise ValueError("Usage: /transcript [ID [COUNT] [--from SEQUENCE]]")
    if remainder and remainder[0] != "--from":
        count = _positive_integer(remainder[0])
        remainder = remainder[1:]
    if remainder:
        if len(remainder) != 2 or remainder[0] != "--from":
            raise ValueError("Usage: /transcript [ID [COUNT] [--from SEQUENCE]]")
        start = _positive_integer(remainder[1])
    _show_selected_transcript(ui, _choose(root, target, current), count=count, start=start)


def _show_selected_transcript(
    ui: _Terminal, item: ConversationArchiveConversation, *, count: int | None, start: int | None,
) -> None:
    records = project_collaboration_readable_history(item.events)
    if start is not None:
        records = tuple(record for record in records if record.sequence >= start)[:count]
    elif count is not None:
        records = records[-count:]
    _show_transcript(ui, records)


def _show_search(ui: _Terminal, root: Path, args: list[str]) -> None:
    matches = search_archive(root, " ".join(args))
    for event in matches:
        ui.show(f"{event['session']} · {event['conversation']} · {event['sequence']} · {event['kind']}")
    if not matches:
        ui.show("No archived records match.")


def _export(ui: _Terminal, root: Path, destination: str) -> None:
    receipt = export_archive(root, Path(destination))
    ui.show(f"Exported {receipt['path']}")
    ui.show(f"SHA-256 {receipt['sha256']}")


class _ArchiveMenu:
    def __init__(self, root: Path, ui: _Terminal, theme: MenuTheme) -> None:
        self.root = root
        self.ui = ui
        self.theme = theme
        self.current: str | None = None
        self.include_archived = False
        self.query = ""

    def actions(self, *, can_copy: bool, can_switch: bool) -> str | None:
        choices = (
            Choice("browse", "Browse conversations"),
            Choice("transcript", "Read transcript"),
            Choice("search", "Search archive"),
            Choice("export", "Export archive"),
        )
        if can_copy:
            choices += (Choice("copy", "Copy saved manuscript"),)
        if can_switch:
            choices += (Choice("workspace", "Open workspace"),)
        return self.ui.choose(
            "Archive actions · Read only",
            (*choices, Choice("help", "Help"), Choice("quit", "Quit")),
            theme=self.theme,
        )

    def export(self) -> None:
        destination = self.ui.ask("New archive export path")
        if not destination:
            return
        path = Path(destination)
        if not path.name or path.name in {".", ".."}:
            raise ValueError("Choose a destination file outside the archived workspace.")
        try:
            path = path.parent.resolve(strict=True) / path.name
        except RuntimeError as error:
            raise ValueError("Use an existing physical destination directory.") from error
        details = f"Source archive · {self.root.absolute()}\nDestination · {path}"
        if self.ui.confirm("Confirm archive export", details, "Export archive", "e", theme=self.theme):
            _export(self.ui, self.root, str(path))

    def browse(self) -> None:
        while True:
            include_label = "[x] Include archived" if self.include_archived else "[ ] Include archived"
            choice = self.ui.choose(
                "Browse conversations",
                (
                    Choice("list", "List conversations"), Choice("select", "Select conversation"),
                    Choice("include", include_label), Choice("filter", "Filter conversations"),
                    Choice("back", "Back"),
                ),
                theme=self.theme,
                space_select=True,
            )
            match choice:
                case "list":
                    _show_conversations(self.ui, self.root, include_archived=self.include_archived, query=self.query)
                    return
                case "select":
                    self.select_conversation()
                    return
                case "include":
                    self.include_archived = not self.include_archived
                case "filter":
                    query = self.ui.ask("Filter conversations · blank clears the filter")
                    if query is not None:
                        self.query = query
                case _:
                    return

    def select_conversation(self) -> str | None:
        matches = _matching_conversations(self.root, include_archived=self.include_archived, query=self.query)
        if not matches:
            self.ui.show("No archived conversations match.")
            return None
        choices = []
        for number, item in enumerate(matches, 1):
            identity = _identifier(item)
            label = identity
            if len(label) > 58:
                label = f"{number}. {identity[:24]}…{identity[-24:]}"
            choices.append(Choice(identity, label, description=item.subject))
        selected = self.current if any(choice.identity == self.current for choice in choices) else None
        choice = self.ui.choose("Select conversation", tuple(choices), theme=self.theme, selected_id=selected)
        if choice is not None:
            item = next(item for item in matches if _identifier(item) == choice)
            self.set_conversation(item)
        return choice

    def set_conversation(self, item: ConversationArchiveConversation) -> None:
        self.current = _identifier(item)
        self.ui.show(f"Conversation {self.current} · {item.subject}")

    def transcript(self) -> None:
        selected = self.current or self.select_conversation()
        if selected is None:
            return
        count = start = None
        while True:
            choice = self.ui.choose(
                f"Transcript · {selected}",
                (
                    Choice("count", f"Count · {count if count is not None else 'All'}"),
                    Choice("start", f"From · {start if start is not None else 'Beginning'}"),
                    Choice("read", "Read transcript"), Choice("back", "Back"),
                ),
                theme=self.theme,
            )
            match choice:
                case "count":
                    count = _range_value(self.ui, "Transcript count · blank for all", count)
                case "start":
                    start = _range_value(self.ui, "From sequence · blank for beginning", start)
                case "read":
                    item = _choose(self.root, selected, None)
                    _show_selected_transcript(self.ui, item, count=count, start=start)
                    return
                case _:
                    return


def run_archive_terminal(
    root: Path, ui: _Terminal, *, theme: MenuTheme = MenuTheme.LIGHT,
    copy: Callable[[Path, _Terminal], None] | None = None,
    open_workspace: Callable[[Path, _Terminal], Path | None] | None = None,
) -> int | Path:
    """Run read-only archive controls until exit or a workspace selection."""
    scope = CommandScope.ARCHIVE
    ui.show("v2 Story archive · Read only")
    ui.show(f"Workspace: {root}")
    ui.show("Enter: Archive actions · /help · Tab · /quit")
    menu = _ArchiveMenu(root, ui, theme)
    while True:
        request = ui.read_command(scope, cache(lambda: _conversation_ids(root)), session_id="archive")
        if request is None:
            return 0
        try:
            if request == "":
                match menu.actions(can_copy=copy is not None, can_switch=open_workspace is not None):
                    case "browse":
                        menu.browse()
                    case "transcript":
                        menu.transcript()
                    case "search":
                        query = ui.ask("Search archive text")
                        if query is not None:
                            _show_search(ui, root, [query])
                    case "export":
                        menu.export()
                    case "copy" if copy is not None:
                        copy(root, ui)
                    case "workspace" if open_workspace is not None:
                        workspace = open_workspace(root, ui)
                        if workspace is not None:
                            return workspace
                    case "help":
                        for line in help_lines(scope, []):
                            ui.show(line)
                    case "quit":
                        return 0
                continue
            action, args = parse_command(scope, request)
            match action, args:
                case "", []:
                    continue
                case "exit" | "/quit", []:
                    return 0
                case "/help", _:
                    for line in help_lines(scope, args):
                        ui.show(line)
                case "list", []:
                    for group in archive_overview(root)["sessions"]:
                        ui.show(group["id"])
                        for item in group["conversations"]:
                            ui.show(f"{item['id']}  ·  {item['subject']}  ·  {item['status']}")
                case "/conversation", [] | ["list", *_]:
                    query = args[1:]
                    include_archived = query[:1] == ["--all"]
                    if include_archived:
                        query = query[1:]
                    _show_conversations(ui, root, include_archived=include_archived, query=" ".join(query))
                case "/conversation", ["resume"] | ["resume", _]:
                    item = _choose(root, args[1] if len(args) == 2 else None, menu.current)
                    menu.set_conversation(item)
                case "/conversation", [subcommand, *_] if subcommand not in {"list", "resume"}:
                    ui.show("Unknown command. Enter /help for available commands.")
                case "/conversation", _:
                    ui.show("Usage: /conversation [list [--all] [QUERY] | resume [ID]]")
                case "read", [session_id, conversation_id]:
                    _show_transcript(ui, read_v2_history(root, session_id, conversation_id))
                case "/transcript", _:
                    _transcript(ui, root, args, menu.current)
                case "search" | "/search", _:
                    _show_search(ui, root, args)
                case "export", [destination]:
                    _export(ui, root, destination)
                case _:
                    ui.show("Enter /help for archive commands.")
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            ui.show(str(error))
