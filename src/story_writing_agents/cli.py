"""Installed command entry for direct writing and read-only v2 history."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .errors import StoryWritingAgentsError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="story",
        description="Edit and commit your writing. On macOS, Story opens a graphical workspace by default.",
    )
    parser.add_argument("--terminal", action="store_true", help="open the interactive terminal")
    commands = parser.add_subparsers(dest="command")
    chat = commands.add_parser("chat", help="open the writing workspace in the terminal")
    chat.add_argument("session", nargs="?")
    chat.add_argument("--workspace", type=Path)
    chat.add_argument("--codex-model")
    desktop = commands.add_parser("gui", help="open the graphical workspace on macOS")
    desktop.add_argument("--workspace", type=Path)
    desktop.add_argument("--codex-model")
    initialize = commands.add_parser("init", help="initialize a new v3 writing workspace")
    initialize.add_argument("workspace", nargs="?", type=Path, default=Path("."))
    inspect = commands.add_parser("inspect", help="inspect a writing workspace without modifying it")
    inspect.add_argument("--workspace", type=Path)
    session = commands.add_parser("session", help="list or create a local writing session")
    session_actions = session.add_subparsers(dest="action", required=True)
    listing = session_actions.add_parser("list")
    listing.add_argument("--workspace", type=Path)
    for name in ("create", "commit-status"):
        operation = session_actions.add_parser(name)
        operation.add_argument("session")
        operation.add_argument("--workspace", type=Path)
    archive = commands.add_parser("archive", help="read or export an existing v2 workspace")
    archive_actions = archive.add_subparsers(dest="action", required=True)
    for name in ("list", "read", "search", "export", "copy"):
        operation = archive_actions.add_parser(name)
        operation.add_argument("--workspace", type=Path)
        if name == "read":
            operation.add_argument("session")
            operation.add_argument("conversation")
        elif name == "search":
            operation.add_argument("query")
            operation.add_argument("--limit", type=int, default=50)
        elif name == "export":
            operation.add_argument("destination", type=Path)
        elif name == "copy":
            operation.add_argument("path")
            operation.add_argument("--into", required=True, type=Path, metavar="V3_WORKSPACE")
            operation.add_argument("--session", required=True)
            operation.add_argument("--destination", metavar="CANONICAL_MARKDOWN_PATH")
    return parser


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _root(explicit: Path | None) -> Path:
    from .workspace.writing_workspace import workspace_format

    if explicit is not None:
        return explicit.absolute()
    current = Path.cwd()
    for option in (current, *current.parents):
        if workspace_format(option) is not None:
            return option
    return current


def _emit(payload: object) -> int:
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True))
    return 0


def _archive(root: Path, args: argparse.Namespace) -> int:
    from .conversation_storage.v2_archive_reader import read_v2_history
    from .writing_archive import archive_overview, archive_record, export_archive, search_archive

    if args.action == "list":
        return _emit(archive_overview(root))
    if args.action == "read":
        records = read_v2_history(root, args.session, args.conversation)
        return _emit({"schema_version": 2, "read_only": True, "events": [archive_record(item) for item in records]})
    if args.action == "search":
        return _emit({"schema_version": 2, "read_only": True, "matches": search_archive(root, args.query, limit=args.limit)})
    if args.action == "export":
        return _emit(export_archive(root, args.destination))
    return _copy(root, args)


def _copy(root: Path, args: argparse.Namespace) -> int:
    from asyncio import Runner

    from .writing_archive import prepare_archive_copy, read_archive_markdown
    from .writing_commands import CommandStatus
    from .writing_session import WritingSession

    content = read_archive_markdown(root, args.path)
    destination = args.destination or args.path
    with WritingSession(args.into.absolute(), args.session) as session, Runner() as runner:
        command = prepare_archive_copy(session.load_document(destination), content)
        if _interactive():
            from .writing_cli_terminal import run_archive_copy

            outcome = run_archive_copy(session, runner, command)
        else:
            outcome = runner.run(session.submit(command))
        if outcome.result.status is not CommandStatus.COMPLETED:
            raise ValueError(outcome.result.message or "Run archive copy in a terminal to review the warning.")
    return _emit({"session": args.session, "path": destination, "bytes": len(content.encode("utf-8"))})


def _run(args: argparse.Namespace) -> int:
    from .workspace.writing_workspace import initialize_writing_workspace, workspace_format

    root = _root(getattr(args, "workspace", None))
    desktop_default = args.command is None and not args.terminal and sys.platform == "darwin"
    if args.command == "gui" or desktop_default:
        from .writing_desktop import DesktopUnavailableError, run_writing_desktop

        try:
            return run_writing_desktop(root, codex_model=getattr(args, "codex_model", None))
        except DesktopUnavailableError as error:
            if not desktop_default:
                raise ValueError(str(error)) from error
    if args.command == "archive":
        return _archive(root, args)
    if args.command == "init":
        workspace = initialize_writing_workspace(root)
        if not _interactive():
            return _emit({"schema_version": 3, "workspace": str(workspace.root)})
    elif args.command == "inspect":
        version = workspace_format(root)
        if version is None:
            raise ValueError("No initialized Story workspace was found.")
        return _emit({"schema_version": version, "workspace": str(root), "read_only": version == 2})
    elif args.command == "session":
        from .writing_session import WritingSession

        if args.action == "create":
            with WritingSession.create(root, args.session):
                return _emit({"session": args.session, "state": "ready"})
        if args.action == "commit-status":
            recovery = WritingSession.inspect_commit(root, args.session)
            return _emit({
                "session": args.session,
                "state": "no_pending_commit" if recovery is None else recovery.state.value,
                "commit": None if recovery is None else recovery.commit_id,
                "preview_id": None if recovery is None else recovery.preview_id,
                "settlement_required": recovery is not None and recovery.settlement_required,
            })
        return _emit({"sessions": [
            {"id": item.identity.session_id, "state": item.state.value}
            for item in WritingSession.list(root).sessions
        ]})
    from .writing_cli_terminal import run_writing_terminal

    return run_writing_terminal(root, getattr(args, "session", None), codex_model=getattr(args, "codex_model", None))


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch the active v3 commands without loading the legacy runtime."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.terminal and args.command not in (None, "chat"):
        parser.error("--terminal is only available for interactive writing")
    if args.command in (None, "chat") and not _interactive():
        print("Story requires an interactive terminal. Run story --help for other commands.", file=sys.stderr)
        return 2
    try:
        return _run(args)
    except (StoryWritingAgentsError, OSError, ValueError) as error:
        print(f"story: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
