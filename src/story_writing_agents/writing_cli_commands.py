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
    _Command("/help", "[COMMAND]", "사용 가능한 명령 표시", ("/?",)),
    _Command("/quit", "", "Story 종료", ("/exit",)),
)
_WORKSPACE = (
    _Command("/session", "[list | create NAME | resume [NAME]]", "집필 세션 관리"),
    _Command("/auth", "", "Codex 로그인 확인"),
    _Command("/settings", "[model [MODEL|default] | language [LANG|default]]", "에이전트 설정 표시 또는 변경"),
    _Command("/progress", "[on | off | toggle]", "요청 진행 상황 표시 설정", ("/toggle",)),
)
_NEW_SESSION = _Command("/new", "SESSION", "집필 세션 생성 및 열기", bare_action=True)
_EDIT_MODES = tuple(mode.name.lower() for mode in AuthoringTarget)
_WRITING = (
    _Command(
        "/edit", "MODE [PATH]", f"편집기에서 문서 열기. 모드: {', '.join(_EDIT_MODES)}",
        bare_action=True,
    ),
    _Command("/new", "PATH", "새 원고 초안 열기", bare_action=True),
    _Command("/rename", "PATH NEW_PATH", "기존 원고 이름 변경", bare_action=True),
    _Command("/delete", "PATH", "확인 후 원고 삭제", bare_action=True),
    _Command("/commit", "", "선택한 저장 파일 미리보기 및 커밋", bare_action=True),
)
_ARCHIVE = (
    _Command("/list", "", "보관된 세션과 대화 목록", bare_action=True),
    _Command("/read", "SESSION CONVERSATION", "한 보관 대화의 모든 기록 읽기", bare_action=True),
    _Command("/export", "FILE", "워크스페이스 외부의 새 파일로 보관함 내보내기", bare_action=True),
    _Command("/conversation", "[list [--all] [QUERY] | resume [ID]]", "보관된 대화 찾기 또는 선택"),
    _Command("/search", "QUERY", "보관된 대화 기록 검색"),
    _Command("/transcript", "[ID [COUNT] [--from SEQUENCE]]", "보관된 대화 기록 읽기"),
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
    raise ValueError("알 수 없는 명령입니다. 사용 가능한 명령을 보려면 /help를 입력하세요.")


def help_lines(scope: CommandScope, args: list[str]) -> tuple[str, ...]:
    commands = _commands(scope)
    if args:
        if len(args) != 1:
            raise ValueError("사용법: /help [COMMAND]")
        name = "/" + args[0].removeprefix("/")
        commands = tuple(command for command in commands if name in (command.name, *command.aliases))
        if not commands:
            raise ValueError("알 수 없는 명령입니다. 사용 가능한 명령을 보려면 /help를 입력하세요.")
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
