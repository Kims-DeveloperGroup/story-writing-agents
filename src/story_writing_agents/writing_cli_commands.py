"""Reachable slash commands and their call-local terminal suggestions."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from .document_modes import AuthoringTarget


class CommandScope(StrEnum):
    LOBBY = "lobby"
    WRITING = "writing"
    ARCHIVE = "archive"


@dataclass(frozen=True, slots=True)
class _Command:
    name: str
    syntax: str
    description: str
    aliases: tuple[str, ...] = ()
    bare_action: bool = False


_COMMON = (
    _Command("/help", "[COMMAND]", "Show available commands", ("/?",)),
    _Command("/quit", "", "Exit Story", ("/exit",)),
)
_WORKSPACE = (
    _Command("/session", "[list | create NAME | resume [NAME]]", "Manage writing sessions"),
    _Command("/auth", "", "Check Codex sign-in"),
    _Command("/settings", "[model [MODEL|default] | language [LANG|default]]", "Show or change advice settings"),
    _Command("/progress", "[on | off | toggle]", "Set advice progress display", ("/toggle",)),
)
_NEW_SESSION = _Command("/new", "SESSION", "Create and open a writing session", bare_action=True)
_EDIT_MODES = tuple(mode.name.lower() for mode in AuthoringTarget)
_WRITING = (
    _Command(
        "/edit", "MODE [PATH]", f"Open a document in the editor. Modes: {', '.join(_EDIT_MODES)}",
        bare_action=True,
    ),
    _Command("/new", "PATH", "Open a new manuscript draft", bare_action=True),
    _Command("/rename", "PATH NEW_PATH", "Rename an existing manuscript", bare_action=True),
    _Command("/delete", "PATH", "Delete a manuscript after confirmation", bare_action=True),
    _Command("/commit", "", "Preview and commit selected saved files", bare_action=True),
)
_ARCHIVE = (
    _Command("/list", "", "List archived sessions and conversations", bare_action=True),
    _Command("/read", "SESSION CONVERSATION", "Read all records from one archived conversation", bare_action=True),
    _Command("/export", "FILE", "Export the archive to a new file outside the workspace", bare_action=True),
    _Command("/conversation", "[list [--all] [QUERY] | resume [ID]]", "Find or select an archived conversation"),
    _Command("/search", "QUERY", "Search archived conversation records"),
    _Command("/transcript", "[ID [COUNT] [--from SEQUENCE]]", "Read archived conversation records"),
)


def _commands(scope: CommandScope) -> tuple[_Command, ...]:
    if scope is CommandScope.ARCHIVE:
        return _ARCHIVE + _COMMON
    if scope is CommandScope.WRITING:
        session, *others = _WORKSPACE
        session = _Command(session.name, "[list | create NAME | resume [NAME] | pause]", session.description)
        return (session, *others, *_WRITING, *_COMMON)
    return (*_WORKSPACE, _NEW_SESSION, *_COMMON)


def _tokens(scope: CommandScope) -> tuple[str, ...]:
    return tuple(token for command in _commands(scope) for token in (command.name, *command.aliases))


def parse_command(scope: CommandScope, line: str) -> tuple[str, list[str]]:
    """Parse the command line and admit slash names only in their actual scopes."""
    if scope is CommandScope.ARCHIVE:
        parts = line.split(maxsplit=1)
        if parts and parts[0] == "/search":
            return "/search", parts[1:]
        if len(parts) == 2 and parts[0] == "/conversation":
            subcommand = parts[1].split(maxsplit=1)
            if subcommand and subcommand[0] == "list":
                tail = subcommand[1:]
                if tail and tail[0].split(maxsplit=1)[0] == "--all":
                    tail = tail[0].split(maxsplit=1)
                return "/conversation", ["list", *tail]
    tokens = shlex.split(line)
    if not tokens:
        return "", []
    action, *args = tokens
    if not action.startswith("/"):
        return action, args
    for command in _commands(scope):
        if action in (command.name, *command.aliases):
            name = command.name.removeprefix("/") if command.bare_action else command.name
            return name, args
    raise ValueError("Unknown command. Enter /help for available commands.")


def help_lines(scope: CommandScope, args: list[str]) -> tuple[str, ...]:
    commands = _commands(scope)
    if args:
        if len(args) != 1:
            raise ValueError("Usage: /help [COMMAND]")
        name = "/" + args[0].removeprefix("/")
        commands = tuple(command for command in commands if name in (command.name, *command.aliases))
        if not commands:
            raise ValueError("Unknown command. Enter /help for available commands.")
    return tuple(
        f"{' '.join(filter(None, (command.name, command.syntax)))}  ·  {command.description}"
        + (f" ({', '.join(command.aliases)})" if command.aliases else "")
        for command in commands
    )


def _arguments(
    scope: CommandScope,
    previous: tuple[str, ...],
    available_ids: Callable[[], tuple[str, ...]],
) -> tuple[str, ...]:
    match previous:
        case ("/help" | "/?",):
            return _tokens(scope)
        case ("/session",):
            choices = ("list", "create", "resume")
            return (*choices, "pause") if scope is CommandScope.WRITING else choices
        case ("/session", "resume") | ("/conversation", "resume") | ("/transcript",):
            return available_ids()
        case ("/progress" | "/toggle",):
            return ("on", "off", "toggle")
        case ("/settings",):
            return ("model", "language")
        case ("/settings", "model" | "language"):
            return ("default",)
        case ("/edit",):
            return _EDIT_MODES
        case ("/conversation",):
            return ("list", "resume")
        case ("/conversation", "list"):
            return ("--all",)
        case ("/transcript", _):
            return ("--from",)
        case ("/transcript", _, count) if count.isascii() and count.isdigit():
            return ("--from",)
        case _:
            return ()


def complete_command(
    scope: CommandScope,
    buffer: str,
    cursor: int,
    available_ids: Callable[[], tuple[str, ...]],
) -> tuple[str, int, int, tuple[str, ...]] | None:
    """Replace exactly the token under the cursor, preserving the remaining line."""
    line = buffer.lstrip(" \t")
    if not line.startswith("/"):
        return None
    start = cursor
    while start and buffer[start - 1] not in " \t":
        start -= 1
    end = cursor
    while end < len(buffer) and buffer[end] not in " \t":
        end += 1
    previous = tuple(buffer[:start].split())
    tokens = _tokens(scope) if not previous else (
        _arguments(scope, previous, available_ids) if previous[0] in _tokens(scope) else ()
    )
    active = buffer[start:end]
    if previous in {("/help",), ("/?",)} and not active.startswith("/"):
        active = "/" + active
    if not tokens or (cursor == end and active in tokens):
        return None
    position = f"writing-command:{scope}:{len(previous)}"
    return position, start, end, tokens
