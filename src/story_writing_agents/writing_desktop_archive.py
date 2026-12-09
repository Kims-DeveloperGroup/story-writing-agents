"""Desktop archive presentation and single-use authorization for v3 Markdown copies."""

from __future__ import annotations

from asyncio import Runner
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .conversation_storage.v2_archive_reader import read_v2_history
from .git.session_contracts import GitSessionResourceInspection
from .workspace.schema import validate_workspace_identifier
from .workspace.session_resources import require_ready_session_resources
from .workspace.writing_workspace import workspace_format
from .writing_archive import (
    archive_markdown_paths,
    archive_overview,
    archive_record,
    export_archive,
    prepare_archive_copy,
    read_archive_markdown,
    search_archive,
)
from .writing_commands import CommandDecision, CommandStatus, DecisionChoice, SaveDocument
from .writing_desktop_workspace import (
    DesktopLocation,
    desktop_path,
    directory_identity,
    inspect_location,
    session_rows,
)
from .writing_session import WritingSession


ARCHIVE_ACTION_FIELDS = {
    "archive-list": set(),
    "archive-read": {"session", "conversation", "mode", "value"},
    "archive-search": {"query", "limit"},
    "archive-export": {"destination"},
    "archive-copy-sources": set(),
    "archive-copy-sessions": {"path"},
    "archive-copy-preview": {"source", "workspace", "session", "destination"},
    "archive-copy-confirm": {"token"},
    "archive-copy-decide": {"token", "choice"},
    "archive-copy-cancel": set(),
}


def _text(value: object, limit: int = 4096) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= limit or "\x00" in value:
        raise ValueError("Enter a bounded text value.")
    return value


def _writing_location(path: Path) -> DesktopLocation:
    location = inspect_location(path)
    if location.kind != "writing" or location.main_root is None:
        raise ValueError("Choose an existing v3 writing workspace.")
    return location


@dataclass(frozen=True, slots=True)
class _CopyDestination:
    location: DesktopLocation
    resources: GitSessionResourceInspection
    main_identity: tuple[int, int]
    worktree_identity: tuple[int, int]


def _copy_destination(path: Path, session: str) -> _CopyDestination:
    location = _writing_location(path)
    if location.session is not None and location.session != session:
        raise ValueError("The workspace belongs to a different writing session.")
    assert location.main_root is not None
    main_identity = directory_identity(location.main_root)
    resources = require_ready_session_resources(location.main_root, session)
    worktree_identity = directory_identity(resources.identity.worktree_root)
    return _CopyDestination(location, resources, main_identity, worktree_identity)


@dataclass(frozen=True, slots=True)
class _CopyPreview:
    token: str
    source: str
    destination: _CopyDestination
    command: SaveDocument = field(repr=False)
    byte_count: int

    def facts(self) -> dict[str, object]:
        identity = self.destination.resources.identity
        return {
            "source": self.source,
            "workspace": str(identity.main_root),
            "session": identity.session_id,
            "destination": self.command.path,
            "target": str(identity.worktree_root / self.command.path),
            "bytes": self.byte_count,
        }


@dataclass(slots=True)
class _PendingCopy:
    token: str
    pending_id: str
    preview: _CopyPreview
    session: WritingSession
    runner: Runner

    def close(self) -> None:
        try:
            self.session.close()
        finally:
            self.runner.close()


class DesktopArchive:
    """Own one source location and at most one preview or pending copy decision."""

    def __init__(self, location: DesktopLocation, open_session: Callable[[Path, str], WritingSession]) -> None:
        self._location = location
        self._open_session = open_session
        self._preview: _CopyPreview | None = None
        self._pending: _PendingCopy | None = None
        self._source()

    def cancel(self) -> None:
        self._preview = None
        pending, self._pending = self._pending, None
        if pending is not None:
            pending.close()

    def _source(self) -> Path:
        path = self._location.path
        if (self._location.kind != "archive" or directory_identity(path) != self._location.identity
                or workspace_format(path) != 2):
            raise ValueError("The selected archive folder changed. Open it again.")
        return path

    def _read(self, root: Path, data: dict[str, object]) -> dict[str, object]:
        mode, value = data["mode"], data["value"]
        if mode == "all":
            if value is not None:
                raise ValueError("All archived events do not take a range value.")
        elif mode not in ("from", "last") or type(value) is not int or value < 1:
            raise ValueError("Choose all events, a positive last count, or a positive starting sequence.")
        records = read_v2_history(root, _text(data["session"], 256), _text(data["conversation"], 256))
        if mode == "last" and isinstance(value, int):
            records = records[-value:]
        elif mode == "from" and isinstance(value, int):
            records = tuple(record for record in records if record.sequence >= value)
        return {"events": [archive_record(record) for record in records]}

    def _prepare(self, root: Path, data: dict[str, object]) -> dict[str, object]:
        self.cancel()
        source = _text(data["source"])
        destination = _copy_destination(desktop_path(data["workspace"]),
                                        validate_workspace_identifier(_text(data["session"], 256)))
        if destination.resources.identity.worktree_root.is_relative_to(root):
            raise ValueError("Choose a writing session outside the read-only archive.")
        content = read_archive_markdown(root, source)
        self._source()
        with self._open_session(destination.location.path, destination.resources.identity.session_id) as session:
            command = prepare_archive_copy(session.load_document(_text(data["destination"])), content)
        preview = _CopyPreview(uuid4().hex, source, destination, command, len(content.encode("utf-8")))
        self._preview = preview
        return {"token": preview.token, **preview.facts()}

    def _check(self, preview: _CopyPreview, session: WritingSession | None = None) -> None:
        root = self._source()
        content = read_archive_markdown(root, preview.source)
        self._source()
        destination = preview.destination
        identity = destination.resources.identity
        if content != preview.command.buffer or _copy_destination(destination.location.path, identity.session_id) != destination:
            raise ValueError("The copy source or destination changed. Preview it again.")
        if session is not None:
            if prepare_archive_copy(session.load_document(preview.command.path), content) != preview.command:
                raise ValueError("The saved copy destination changed. Preview it again.")

    def _confirm(self, token: object) -> dict[str, object]:
        preview = self._preview
        if preview is None or _text(token, 64) != preview.token:
            raise ValueError("The copy preview is no longer current.")
        self._preview = None
        identity = preview.destination.resources.identity
        self._check(preview)
        session = self._open_session(preview.destination.location.path, identity.session_id)
        runner = Runner()
        held = False
        try:
            self._check(preview, session)
            outcome = runner.run(session.submit(preview.command))
            result = outcome.result
            if result.status is CommandStatus.AWAITING_DECISION and result.pending_id is not None:
                pending = _PendingCopy(uuid4().hex, result.pending_id, preview, session, runner)
                self._pending = pending
                held = True
                return {
                    "status": "warning", "token": pending.token, **preview.facts(),
                    "warnings": [
                        {"path": warning.path, "line": warning.line, "code": warning.code.value,
                         "related_path": warning.related_path, "heading": warning.heading,
                         "source_sha256": warning.source_sha256}
                        for warning in result.warnings
                    ],
                    "advisory_text": result.advisory_text,
                }
            if result.status is not CommandStatus.COMPLETED:
                raise ValueError(result.message or "The archive copy could not be saved.")
            return {"status": "completed", **preview.facts()}
        finally:
            if not held:
                try:
                    session.close()
                finally:
                    runner.close()

    def _decide(self, token: object, raw_choice: object) -> dict[str, object]:
        choice = DecisionChoice(_text(raw_choice, 16))
        pending = self._pending
        if pending is None or _text(token, 64) != pending.token:
            raise ValueError("The copy warning decision is no longer current.")
        self._pending = None
        try:
            if choice is DecisionChoice.IGNORE:
                self._check(pending.preview, pending.session)
            outcome = pending.runner.run(pending.session.decide(CommandDecision(pending.pending_id, choice)))
            if outcome.result.status is CommandStatus.CANCELLED:
                return {"status": "canceled"}
            if outcome.result.status is not CommandStatus.COMPLETED:
                raise ValueError(outcome.result.message or "The archive copy could not be saved.")
            return {"status": "completed", **pending.preview.facts()}
        finally:
            pending.close()

    def dispatch(self, action: str, data: dict[str, object]) -> dict[str, object]:
        if action == "archive-copy-cancel":
            self.cancel()
            return {"status": "canceled"}
        if action == "archive-copy-decide":
            return self._decide(data["token"], data["choice"])
        root = self._source()
        match action:
            case "archive-list":
                return archive_overview(root)
            case "archive-read":
                return self._read(root, data)
            case "archive-search":
                limit = data["limit"]
                if type(limit) is not int:
                    raise ValueError("Enter a whole-number search limit between 1 and 200.")
                return {"matches": search_archive(root, _text(data["query"]), limit=limit)}
            case "archive-export":
                return export_archive(root, desktop_path(data["destination"]))
            case "archive-copy-sources":
                return {"paths": archive_markdown_paths(root)}
            case "archive-copy-sessions":
                location = _writing_location(desktop_path(data["path"]))
                assert location.main_root is not None
                return {"path": str(location.main_root), "name": location.main_root.name,
                        "sessions": session_rows(location, location.session)}
            case "archive-copy-preview":
                return self._prepare(root, data)
            case "archive-copy-confirm":
                return self._confirm(data["token"])
        raise ValueError("Unknown archive action.")
