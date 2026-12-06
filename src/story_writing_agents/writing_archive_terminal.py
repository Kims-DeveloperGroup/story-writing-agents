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
from .writing_archive import archive_overview, archive_record, export_archive, search_archive
from .writing_cli_commands import CommandScope, help_lines, parse_command


class _Terminal(Protocol):
    def read_command(
        self, scope: CommandScope, available_ids: Callable[[], tuple[str, ...]], *,
        session_id: str | None = None,
    ) -> str | None: ...

    def show(self, message: str) -> None: ...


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


def _show_conversations(
    ui: _Terminal, root: Path, *, include_archived: bool, query: str = "",
) -> None:
    needle = query.casefold()
    matched = False
    for item in _conversations(root):
        text = f"{_identifier(item)}  ·  {item.subject}  ·  {item.status.value}"
        if (include_archived or item.status.value != "archived") and needle in text.casefold():
            ui.show(text)
            matched = True
    if not matched:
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
    item = _choose(root, target, current)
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


def run_archive_terminal(root: Path, ui: _Terminal) -> int:
    """Run archive navigation without attaching a writing or provider session."""
    scope = CommandScope.ARCHIVE
    ui.show("v2 Story archive · Read only")
    ui.show(f"Workspace: {root}")
    ui.show("/help · Tab · /quit")
    current: str | None = None
    while True:
        request = ui.read_command(scope, cache(lambda: _conversation_ids(root)), session_id="archive")
        if request is None:
            return 0
        try:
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
                    item = _choose(root, args[1] if len(args) == 2 else None, current)
                    current = _identifier(item)
                    ui.show(f"Conversation {current} · {item.subject}")
                case "/conversation", [subcommand, *_] if subcommand not in {"list", "resume"}:
                    ui.show("Unknown command. Enter /help for available commands.")
                case "/conversation", _:
                    ui.show("Usage: /conversation [list [--all] [QUERY] | resume [ID]]")
                case "read", [session_id, conversation_id]:
                    _show_transcript(ui, read_v2_history(root, session_id, conversation_id))
                case "/transcript", _:
                    _transcript(ui, root, args, current)
                case "search" | "/search", _:
                    _show_search(ui, root, args)
                case "export", [destination]:
                    receipt = export_archive(root, Path(destination))
                    ui.show(f"Exported {receipt['path']}")
                    ui.show(f"SHA-256 {receipt['sha256']}")
                case _:
                    ui.show("Enter /help for archive commands.")
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            ui.show(str(error))
