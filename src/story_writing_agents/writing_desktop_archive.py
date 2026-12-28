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
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
from .writing_desktop_workspace import (
    DesktopLocation,
    desktop_path,
    directory_identity,
    inspect_location,
    session_rows,
)
from .writing_session import WritingSession
from .writing_ui_text import command_message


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
    "archive-copy-poll": {"operation_id"},
    "archive-copy-sign-in": {"operation_id"},
    "archive-copy-sign-in-code": {"operation_id", "code"},
    "archive-copy-interrupt": {"operation_id"},
}
ARCHIVE_BACKGROUND_ACTIONS = frozenset({
    "archive-copy-poll", "archive-copy-sign-in", "archive-copy-sign-in-code", "archive-copy-interrupt",
})


def _text(value: object, limit: int = 4096) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= limit or "\x00" in value:
        raise ValueError("허용 범위의 텍스트 값을 입력하세요.")
    return value


def _writing_location(path: Path) -> DesktopLocation:
    location = inspect_location(path)
    if location.kind != "writing" or location.main_root is None:
        raise ValueError("기존 v3 집필 워크스페이스를 선택하세요.")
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
        raise ValueError("워크스페이스가 다른 집필 세션에 속합니다.")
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
    session_closed: bool = False
    runner_closed: bool = False
    cleanup_uncertain: bool = False

    def close(self) -> None:
        failure: Exception | None = None
        try:
            if not self.session_closed:
                self.session.close()
                self.session_closed = True
        except Exception as error:
            failure = error
        try:
            if not self.runner_closed:
                self.runner.close()
                self.runner_closed = True
        except Exception as error:
            failure = failure or error
        if failure is not None:
            self.cleanup_uncertain = True
            raise failure


@dataclass(slots=True)
class _RunningCopy:
    preview: _CopyPreview
    session: WritingSession
    runner: Runner
    requests: WritingCommandRequests
    completed: tuple[str, dict[str, object]] | None = None
    runner_closed: bool = False
    session_closed: bool = False
    cleanup_uncertain: bool = False

    def close(self) -> None:
        self.requests.close()
        failure: Exception | None = None
        try:
            if not self.runner_closed:
                self.runner.close()
                self.runner_closed = True
        except Exception as error:
            failure = error
        try:
            if not self.session_closed:
                self.session.close()
                self.session_closed = True
        except Exception as error:
            failure = failure or error
        if failure is not None:
            self.cleanup_uncertain = True
            raise failure


class DesktopArchive:
    """Own one source location and at most one preview or pending copy decision."""

    def __init__(self, location: DesktopLocation, open_session: Callable[[Path, str], WritingSession]) -> None:
        self._location = location
        self._open_session = open_session
        self._preview: _CopyPreview | None = None
        self._pending: _PendingCopy | None = None
        self._running: _RunningCopy | None = None
        self._retired: list[_RunningCopy | _PendingCopy] = []
        self._completed: tuple[str, dict[str, object]] | None = None
        self._source()

    def cancel(self) -> None:
        self._preview = None
        self._completed = None
        running = self._running
        if running is not None:
            running.close()
            self._running = None
        for retired in self._retired:
            try:
                retired.close()
            except Exception:
                pass  # Retain the uncertain resource for a later close attempt.
        pending, self._pending = self._pending, None
        if pending is not None:
            pending.close()

    def _source(self) -> Path:
        path = self._location.path
        if (self._location.kind != "archive" or directory_identity(path) != self._location.identity
                or workspace_format(path) != 2):
            raise ValueError("선택한 보관함 폴더가 변경되었습니다. 다시 여세요.")
        return path

    def _read(self, root: Path, data: dict[str, object]) -> dict[str, object]:
        mode, value = data["mode"], data["value"]
        if mode == "all":
            if value is not None:
                raise ValueError("모든 보관 이벤트를 선택할 때는 범위 값을 사용하지 않습니다.")
        elif mode not in ("from", "last") or type(value) is not int or value < 1:
            raise ValueError("모든 이벤트, 양의 마지막 개수 또는 양의 시작 순번을 선택하세요.")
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
            raise ValueError("읽기 전용 보관함 외부의 집필 세션을 선택하세요.")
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
            raise ValueError("복사 원본 또는 대상이 변경되었습니다. 다시 미리보세요.")
        if session is not None:
            if prepare_archive_copy(session.load_document(preview.command.path), content) != preview.command:
                raise ValueError("저장된 복사 대상이 변경되었습니다. 다시 미리보세요.")

    def _confirm(self, token: object) -> dict[str, object]:
        preview = self._preview
        if preview is None or _text(token, 64) != preview.token:
            raise ValueError("복사 미리보기가 더 이상 최신 상태가 아닙니다.")
        self._preview = None
        identity = preview.destination.resources.identity
        self._check(preview)
        session = self._open_session(preview.destination.location.path, identity.session_id)
        runner = Runner()
        held = False
        try:
            self._check(preview, session)
            antigravity, generation = session.file_command_route()
            if antigravity:
                requests = WritingCommandRequests(runner)
                snapshot = requests.start(lambda: session.submit(
                    preview.command, interactive_authentication=True, expected_advice_generation=generation,
                ))
                self._completed = None
                self._running = _RunningCopy(preview, session, runner, requests)
                held = True
                return self._copy_snapshot(snapshot)
            outcome = runner.run(session.submit(preview.command, expected_advice_generation=generation))
            projected = self._finish_copy(preview, session, runner, outcome)
            held = self._pending is not None
            return projected
        finally:
            if not held:
                try:
                    session.close()
                finally:
                    runner.close()

    def _finish_copy(
        self, preview: _CopyPreview, session: WritingSession, runner: Runner, outcome: AdvisoryCommandOutcome,
    ) -> dict[str, object]:
        result = outcome.result
        if result.status is CommandStatus.AWAITING_DECISION and result.pending_id is not None:
            pending = _PendingCopy(uuid4().hex, result.pending_id, preview, session, runner)
            self._pending = pending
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
            raise ValueError(command_message(result.message, result.status.value) if result.message else "보관함 복사본을 저장할 수 없습니다.")
        return {"status": "completed", **preview.facts()}

    def _copy_snapshot(self, snapshot: WritingCommandRequestSnapshot) -> dict[str, object]:
        result: dict[str, object] = {
            "status": "command_pending", "operation_id": snapshot.operation_id, "state": snapshot.state,
        }
        if snapshot.authentication is not None:
            result["authentication"] = {
                "provider": snapshot.authentication.provider, "status": snapshot.authentication.status,
            }
        if snapshot.state == "running":
            return result
        running = self._running
        if running is None:
            raise ValueError("이 복사 요청은 더 이상 유효하지 않습니다.")
        running.requests.release(snapshot.operation_id)
        held = False
        try:
            if snapshot.state == "cancelled":
                result["result"] = {"status": "canceled"}
            elif snapshot.outcome is not None:
                result["result"] = self._finish_copy(running.preview, running.session, running.runner, snapshot.outcome)
                held = self._pending is not None
            else:
                result["result"] = {"status": "failed", "message": snapshot.error or "복사 요청을 완료하지 못했습니다."}
        except ValueError as error:
            result["result"] = {"status": "failed", "message": str(error)}
        if held:
            self._running = None
            self._completed = snapshot.operation_id, result
            return result
        running.completed = snapshot.operation_id, result
        return self._close_and_publish(running)

    def _close_and_publish(self, running: _RunningCopy) -> dict[str, object]:
        assert running.completed is not None
        operation_id, result = running.completed
        if self._retire(running):
            projected = result.get("result")
            if isinstance(projected, dict):
                projected["cleanup_warning"] = "요청 결과는 확인됐지만 연결 정리 상태는 확인되지 않았습니다."
        self._running = None
        self._completed = operation_id, result
        return result

    def _retire(self, owner: _RunningCopy | _PendingCopy) -> bool:
        try:
            owner.close()
        except Exception:
            if all(item is not owner for item in self._retired):
                self._retired.append(owner)
            return True
        return owner.cleanup_uncertain

    def _copy_request(self, action: str, data: dict[str, object]) -> dict[str, object]:
        operation_id = _text(data["operation_id"], 64)
        if action == "archive-copy-poll" and self._completed is not None and self._completed[0] == operation_id:
            return self._completed[1]
        running = self._running
        if running is None:
            raise ValueError("이 복사 요청은 더 이상 유효하지 않습니다.")
        if running.completed is not None:
            if running.completed[0] != operation_id or action not in {"archive-copy-poll", "archive-copy-interrupt"}:
                raise ValueError("이 복사 요청은 더 이상 유효하지 않습니다.")
            return self._close_and_publish(running)
        match action:
            case "archive-copy-poll":
                snapshot = running.requests.poll(operation_id)
            case "archive-copy-sign-in":
                snapshot = running.requests.begin_authentication(operation_id)
            case "archive-copy-sign-in-code":
                snapshot = running.requests.provide_authentication_code(operation_id, _text(data["code"], 2048))
            case "archive-copy-interrupt":
                snapshot = running.requests.cancel(operation_id)
            case _:
                raise ValueError("알 수 없는 복사 요청입니다.")
        return self._copy_snapshot(snapshot)

    def _decide(self, token: object, raw_choice: object) -> dict[str, object]:
        choice = DecisionChoice(_text(raw_choice, 16))
        pending = self._pending
        if pending is None or _text(token, 64) != pending.token:
            raise ValueError("복사 경고 결정이 더 이상 유효하지 않습니다.")
        self._pending = None
        try:
            if choice is DecisionChoice.IGNORE:
                self._check(pending.preview, pending.session)
            outcome = pending.runner.run(pending.session.decide(CommandDecision(pending.pending_id, choice)))
            if outcome.result.status is CommandStatus.CANCELLED:
                result = {"status": "canceled"}
            elif outcome.result.status is not CommandStatus.COMPLETED:
                raise ValueError(command_message(outcome.result.message, outcome.result.status.value) if outcome.result.message else "보관함 복사본을 저장할 수 없습니다.")
            else:
                result = {"status": "completed", **pending.preview.facts()}
        finally:
            cleanup_uncertain = self._retire(pending)
        if cleanup_uncertain:
            result["cleanup_warning"] = "요청 결과는 확인됐지만 연결 정리 상태는 확인되지 않았습니다."
        return result

    def dispatch(self, action: str, data: dict[str, object]) -> dict[str, object]:
        if action in ARCHIVE_BACKGROUND_ACTIONS:
            return self._copy_request(action, data)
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
                    raise ValueError("1부터 200 사이의 정수 검색 제한을 입력하세요.")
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
        raise ValueError("알 수 없는 보관함 작업입니다.")
