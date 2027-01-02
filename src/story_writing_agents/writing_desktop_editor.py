"""Project one attached writing session onto the private desktop message contract."""

from __future__ import annotations

from asyncio import CancelledError, Runner
from collections.abc import Coroutine, Iterator, Sequence
from contextvars import copy_context
from html import escape
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict

from .advisory_native_read import NativeReadReceipt
from .agents import SPECIALIST_IDS
from .errors import StoryWritingAgentsError
from .git.selected_story_commits import SelectedCommitError, SelectedCommitPathSummary
from .git.session_contracts import GitSessionResourceError
from .workspace.session_artifact_binding import SessionArtifactBindingError
from .writing_advice import AdviceMessage, AdvicePurpose
from .writing_advisory_history import AdvisoryConversation, AdvisoryHistoryTurn
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_advice_requests import AdviceRequestSnapshot
from .writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
from .writing_artifacts import MAX_VIEWER_UTF8_BYTES, ArtifactLineRange, ArtifactReference
from .writing_commands import (
    AskSpecialist,
    AuthoringTarget,
    CommandDecision,
    CommandResult,
    CommandStatus,
    CreateManuscript,
    DecisionChoice,
    DeleteManuscript,
    DocumentRevision,
    OpenDocument,
    RenameManuscript,
    ReviewDocument,
    SaveDocument,
    WritingArguments,
)
from .writing_cli_appearance import appearance_path
from .writing_desktop_outline import OUTLINE_ACTION, OUTLINE_ACTION_FIELDS, DesktopOutline
from .writing_desktop_reading_state import DesktopOutlineReadingState
from .writing_history import HistoryWarning
from .writing_history_presentation import (
    ACTIVITY_LABELS, AGENT_LABELS, EvidenceByRead, ReadIdentity, advisory_read_evidence, detail_payload, event_payload,
    outline_dialogue_turn, page_payload, receipt_read_identity, recorded_read_identity, warning_payload, warning_text,
)
from .writing_session import WritingSession
from .writing_response_metadata import ResponseMetadata
from .writing_ui_text import command_message, response_metadata_payload, role_label

PREVIEW_ACTION = "editor-render"
_PREVIEW_HTML_BYTES = 48 * 1024 * 1024
_ASK_FIELDS = {"agent_id", "question", "sources", "mode"}
_REVIEW_FIELDS = {"agent_id", "path", "expected_sha256", "sources", "line_range"}
HISTORY_ACTIONS = frozenset({"editor-history-list", "editor-history-read", "editor-history-event", "editor-advice-evidence"})
RETRY_ACTIONS = frozenset({"editor-conversation-ask", "editor-conversation-review"})
BACKGROUND_ADVICE_ACTIONS = frozenset({
    "editor-advice-start", "editor-advice-list", "editor-advice-poll",
    "editor-advice-decide", "editor-advice-cancel", "editor-advice-sign-in", "editor-advice-sign-in-code",
    "editor-command-poll", "editor-command-sign-in", "editor-command-sign-in-code", "editor-command-cancel",
})
OUTLINE_DIALOGUE_ACTION = "editor-outline-dialogue"
OUTLINE_READING_ACTION = "editor-outline-reading"
_ADVICE_ACTIONS = frozenset({"editor-ask", "editor-review"}) | RETRY_ACTIONS

EDITOR_ACTION_FIELDS = {
    PREVIEW_ACTION: {"text"},
    OUTLINE_ACTION: OUTLINE_ACTION_FIELDS,
    OUTLINE_DIALOGUE_ACTION: {"group_id", "before"},
    OUTLINE_READING_ACTION: {"group_id", "state"},
    "editor-open": {"mode", "path"},
    "editor-save": {"path", "expected_sha256", "buffer"},
    "editor-new": {"path"},
    "editor-rename": {"path", "new_path", "expected_sha256"},
    "editor-delete": {"path", "expected_sha256", "confirmed"},
    "editor-references": set(),
    "editor-ask": _ASK_FIELDS,
    "editor-review": _REVIEW_FIELDS,
    "editor-conversations": set(),
    "editor-conversation-new": {"agent_id", "title"},
    "editor-conversation-read": {"conversation_id"},
    "editor-conversation-revision": {"path"},
    "editor-conversation-ask": _ASK_FIELDS | {"conversation_id", "retry_of_request_id"},
    "editor-conversation-review": _REVIEW_FIELDS | {"conversation_id", "prior_review_id", "retry_of_request_id"},
    "editor-history-list": {"conversation_id", "agent_id", "activity", "limit", "before"},
    "editor-history-read": {"record_id"},
    "editor-history-event": {"record_id", "event_index"},
    "editor-decide": {"pending_id", "choice"},
    "editor-advice-start": {"action", "arguments", "document_path"},
    "editor-advice-list": set(),
    "editor-advice-evidence": {"request_id", "conversation_id", "agent_id"},
    "editor-advice-poll": {"request_id"},
    "editor-advice-decide": {"request_id", "pending_id", "choice"},
    "editor-advice-cancel": {"request_id"},
    "editor-advice-sign-in": {"request_id"},
    "editor-advice-sign-in-code": {"request_id", "code"},
    "editor-command-poll": {"operation_id"},
    "editor-command-sign-in": {"operation_id"},
    "editor-command-sign-in-code": {"operation_id", "code"},
    "editor-command-cancel": {"operation_id"},
    "commit-candidates": set(),
    "commit-preview": {"paths", "message"},
    "commit-confirm": {"preview_id"},
    "commit-decide": {"pending_id", "choice"},
    "commit-finish-confirmation": {"pending_id", "approved"},
    "commit-status": set(),
    "commit-session-status": {"session_id"},
}


class DesktopAdviceError(ValueError):
    """Preserve operation-specific history warnings alongside an exceptional advice result."""

    def __init__(self, message: str, warnings: tuple[HistoryWarning, ...]) -> None:
        super().__init__(message)
        self.history_warnings = warning_payload(warnings)
        self.history_warning = warning_text(warnings)


class DesktopEditor:
    """Own graphical request projection and remember one exact file warning."""

    def __init__(self, session: WritingSession) -> None:
        self._session = session
        self._runner = Runner()
        self._file_requests = WritingCommandRequests(self._runner)
        self._file_arguments: WritingArguments | None = None
        self._file_completed: tuple[str, dict[str, object]] | None = None
        self._outline = DesktopOutline(
            session.open_outline_help, session.restore_outline_history,
            restore_history_with_preview=session.restore_outline_history,
        )
        self._outline_reading = DesktopOutlineReadingState(
            appearance_path().with_name("outline-reading"), session.root, session.session_id,
        )
        self._pending: tuple[str, WritingArguments, str | None] | None = None

    def cancel_pending_file_command(self) -> None:
        """Revoke an unfinished login before retiring its session attachment."""
        self._file_requests.close()

    def close(self) -> None:
        self._pending = None
        self.cancel_pending_file_command()
        try:
            self._outline.close()
        finally:
            try:
                self._outline_reading.close()
            finally:
                self._runner.close()

    def dispatch(self, action: str, data: dict[str, object]) -> dict[str, object]:
        try:
            return self._dispatch(action, data)
        except (SelectedCommitError, SessionArtifactBindingError) as error:
            raise ValueError(str(error)) from error

    def _dispatch(self, action: str, data: dict[str, object]) -> dict[str, object]:
        if action == PREVIEW_ACTION:
            return {"html": _render_preview(_text(data["text"]))}
        if action == OUTLINE_ACTION:
            return self._outline.dispatch(data)
        if action == OUTLINE_DIALOGUE_ACTION:
            return self._outline_dialogue(_text(data["group_id"]), _optional_text(data["before"]))
        if action == OUTLINE_READING_ACTION:
            return self._outline_reading_state(_text(data["group_id"]), data["state"])
        match action:
            case "editor-command-poll":
                operation_id = _text(data["operation_id"])
                if self._file_completed is not None and self._file_completed[0] == operation_id:
                    return self._file_completed[1]
                return self._file_snapshot(self._file_requests.poll(operation_id))
            case "editor-command-sign-in":
                return self._file_snapshot(self._file_requests.begin_authentication(_text(data["operation_id"])))
            case "editor-command-sign-in-code":
                return self._file_snapshot(self._file_requests.provide_authentication_code(
                    _text(data["operation_id"]), _text(data["code"]),
                ))
            case "editor-command-cancel":
                return self._file_snapshot(self._file_requests.cancel(_text(data["operation_id"])))
            case "editor-advice-start":
                return self._start_advice(data)
            case "editor-advice-list":
                return {"requests": [self._advice_snapshot(item) for item in self._session.list_advice_requests()]}
            case "editor-advice-evidence":
                return self._advice_evidence(
                    _text(data["request_id"]), _optional_text(data["conversation_id"]), _text(data["agent_id"]),
                )
            case "editor-advice-poll":
                return self._advice_snapshot(self._session.poll_advice_request(_text(data["request_id"])))
            case "editor-advice-decide":
                return self._advice_snapshot(self._session.decide_advice_request(
                    _text(data["request_id"]), _decision(data),
                ))
            case "editor-advice-cancel":
                return self._advice_snapshot(self._session.cancel_advice_request(_text(data["request_id"])))
            case "editor-advice-sign-in":
                return self._advice_snapshot(self._session.begin_advice_authentication(_text(data["request_id"])))
            case "editor-advice-sign-in-code":
                return self._advice_snapshot(self._session.provide_advice_authentication_code(
                    _text(data["request_id"]), _text(data["code"]),
                ))
            case "editor-open":
                return self._submit(OpenDocument(_mode(data["mode"]), _optional_text(data["path"])))
            case "editor-save":
                path = _text(data["path"])
                expected = _optional_text(data["expected_sha256"])
                buffer = _text(data["buffer"])
                if len(buffer) > MAX_VIEWER_UTF8_BYTES or len(buffer.encode("utf-8")) > MAX_VIEWER_UTF8_BYTES:
                    raise ValueError("이 문서는 지원되는 저장 크기를 초과합니다.")
                return self._submit(SaveDocument(path, expected, buffer))
            case "editor-new":
                return self._submit(CreateManuscript(_text(data["path"])))
            case "editor-rename":
                return self._submit(RenameManuscript(
                    _text(data["path"]), _text(data["new_path"]), _text(data["expected_sha256"]),
                ))
            case "editor-delete":
                return self._submit(DeleteManuscript(
                    _text(data["path"]), _text(data["expected_sha256"]), data["confirmed"] is True,
                ))
            case "editor-references":
                return {
                    "paths": [reference.path for reference in self._session.available_references()],
                    "specialists": [
                        {"id": agent, "label": role_label(agent)}
                        for agent in SPECIALIST_IDS
                    ],
                }
            case "editor-history-list":
                limit = data["limit"]
                if type(limit) is not int:
                    raise ValueError("이력 페이지 크기를 선택하세요.")
                page = self._session.list_history(
                    conversation_id=_optional_text(data["conversation_id"]),
                    agent_id=_optional_text(data["agent_id"]), activity=_optional_text(data["activity"]),
                    limit=limit, before=_optional_text(data["before"]),
                )
                return {
                    **page_payload(page),
                    "agent_options": dict(AGENT_LABELS),
                    "activity_options": dict(ACTIVITY_LABELS),
                }
            case "editor-history-read":
                return detail_payload(self._session.read_history(_text(data["record_id"])))
            case "editor-history-event":
                ordinal = data["event_index"]
                if type(ordinal) is not int or ordinal < 0:
                    raise ValueError("기록된 통신 이벤트를 선택하세요.")
                return event_payload(self._session.read_history(_text(data["record_id"])), ordinal)
            case "editor-conversations":
                return {"conversations": [_conversation(item) for item in self._session.list_advisory_conversations()]}
            case "editor-conversation-new":
                return {"conversation": _conversation(self._session.create_advisory_conversation(
                    _text(data["agent_id"]), _text(data["title"]),
                ))}
            case "editor-conversation-read":
                conversation, turns, pending = self._session.read_advisory_conversation(_text(data["conversation_id"]))
                return {
                    "conversation": _conversation(conversation),
                    "turns": [_recorded_advice(turn, None) for turn in turns],
                    "pending": None if pending is None else {
                        "state": pending.state, "request_id": pending.request_id, "request": _conversation_request(pending.request),
                    },
                }
            case "editor-conversation-revision":
                revision = self._session.load_document(_text(data["path"]))
                return {"sha256": revision.sha256, "lines": _saved_line_count(revision.text)}
            case "editor-ask" | "editor-conversation-ask":
                mode = data["mode"]
                arguments = AskSpecialist(
                    _text(data["agent_id"]), _text(data["question"]), self._references(data["sources"]),
                    None if mode is None else _mode(mode),
                )
                if action == "editor-ask":
                    return self._submit(arguments)
                return self._submit(
                    arguments, conversation_id=_text(data["conversation_id"]),
                    retry_of_request_id=_optional_text(data.get("retry_of_request_id")),
                )
            case "editor-review" | "editor-conversation-review":
                target = ArtifactReference(_text(data["path"]), _line_range(data["line_range"]))
                arguments = ReviewDocument(
                    _text(data["agent_id"]), target, _text(data["expected_sha256"]),
                    self._references(data["sources"]),
                )
                if action == "editor-review":
                    return self._submit(arguments)
                return self._submit(
                    arguments, conversation_id=_text(data["conversation_id"]),
                    prior_review_id=_optional_text(data["prior_review_id"]),
                    retry_of_request_id=_optional_text(data.get("retry_of_request_id")),
                )
            case "editor-decide":
                return self._decide(_decision(data))
            case "commit-candidates":
                return {"paths": [_commit_path(path) for path in self._session.commit_candidates()]}
            case "commit-preview":
                preview = self._session.prepare_commit(_paths(data["paths"]), _text(data["message"]))
                return {
                    "preview_id": preview.preview_id,
                    "branch": preview.branch,
                    "base_head": preview.base_head,
                    "author": {"name": preview.identity.author.name, "email": preview.identity.author.email},
                    "index_clean": True,
                    "paths": [_commit_path(path) for path in preview.paths],
                    "message": preview.message,
                    "diff": preview.diff,
                }
            case "commit-confirm":
                return _command(self._session.confirm_commit(_text(data["preview_id"])))
            case "commit-decide":
                return _command(self._session.decide_commit(_decision(data)))
            case "commit-finish-confirmation":
                approved = data["approved"]
                if type(approved) is not bool:
                    raise ValueError("최종 커밋 승인 또는 취소를 선택하세요.")
                return _command(self._session.finish_commit_confirmation(
                    _text(data["pending_id"]), approved=approved,
                ))
            case "commit-status":
                return self._commit_status(self._session.session_id)
            case "commit-session-status":
                try:
                    return self._commit_status(_text(data["session_id"]))
                except GitSessionResourceError as error:
                    raise ValueError(str(error)) from error
        raise ValueError("알 수 없는 데스크톱 편집기 작업입니다.")

    def _commit_status(self, session_id: str) -> dict[str, object]:
        outcome = self._session.inspect_commit(self._session.root, session_id)
        return {"outcome": None if outcome is None else {
            "state": outcome.state.value,
            "preview_id": outcome.preview_id,
            "commit_id": outcome.commit_id,
            "settlement_required": outcome.settlement_required,
        }}

    def _start_advice(self, data: dict[str, object]) -> dict[str, object]:
        action, raw = data["action"], data["arguments"]
        if (not isinstance(action, str) or action not in _ADVICE_ACTIONS or type(raw) is not dict
                or (raw.keys() != EDITOR_ACTION_FIELDS[action] and not (
                    action in RETRY_ACTIONS and raw.keys() == EDITOR_ACTION_FIELDS[action] - {"retry_of_request_id"}
                ))):
            raise ValueError("알 수 없는 에이전트 요청이거나 필드가 잘못되었습니다.")
        references = self._references(raw["sources"])
        if action.endswith("ask"):
            mode = raw["mode"]
            arguments: AskSpecialist | ReviewDocument = AskSpecialist(
                _text(raw["agent_id"]), _text(raw["question"]), references,
                None if mode is None else _mode(mode),
            )
        else:
            arguments = ReviewDocument(
                _text(raw["agent_id"]), ArtifactReference(_text(raw["path"]), _line_range(raw["line_range"])),
                _text(raw["expected_sha256"]), references,
            )
        return self._advice_snapshot(self._session.start_advice_request(
            arguments, document_path=_text(data["document_path"]),
            conversation_id=_text(raw["conversation_id"]) if action in RETRY_ACTIONS else None,
            prior_review_id=_optional_text(raw.get("prior_review_id")),
            retry_of_request_id=_optional_text(raw.get("retry_of_request_id")),
        ))

    def _advice_evidence(self, request_id: str, conversation_id: str | None, agent_id: str) -> dict[str, object]:
        if conversation_id is not None:
            conversation, turns, _ = self._session.read_advisory_conversation(conversation_id)
            turn = next((item for item in turns if item.request_id == request_id), None)
            if conversation.agent_id != agent_id or turn is None:
                raise ValueError("이 대화에서 해당 응답을 찾을 수 없습니다.")
            evidence = advisory_read_evidence(
                self._session.read_history, turn.advice.get("history_record_id"), request_id,
                agent_id, conversation_id=conversation_id,
            )
            return _recorded_receipts(turn, evidence)
        snapshot = self._session.poll_advice_request(request_id)
        outcome = snapshot.outcome
        if (snapshot.request_id != request_id or snapshot.conversation_id is not None or snapshot.agent_id != agent_id
                or snapshot.state != "completed" or outcome is None
                or outcome.advice is None or outcome.advice.agent_id != agent_id):
            raise ValueError("이 요청의 응답을 찾을 수 없습니다.")
        evidence = advisory_read_evidence(
            self._session.read_history, outcome.history_record_id, outcome.result.request_id, agent_id,
        )
        return _live_receipts(outcome.advice, evidence)

    def _advice_snapshot(self, snapshot: AdviceRequestSnapshot) -> dict[str, object]:
        arguments = snapshot.arguments
        review = isinstance(arguments, ReviewDocument)
        target = None
        if isinstance(arguments, ReviewDocument):
            span = arguments.target.line_range
            target = {
                "path": arguments.target.path,
                "line_range": None if span is None else {"start": span.start, "end": span.end},
                "expected_sha256": arguments.expected_sha256,
            }
        result: dict[str, object] = {
            "request_id": snapshot.request_id, "document_path": snapshot.document_path,
            "agent_id": snapshot.agent_id, "conversation_id": snapshot.conversation_id,
            "question": arguments.question if isinstance(arguments, AskSpecialist) else None,
            "review": review, "review_target": target,
            "state": snapshot.state, "elapsed_seconds": snapshot.elapsed_seconds,
            "reasoning_observed": snapshot.reasoning_observed, "accepted": snapshot.accepted,
            "activity": snapshot.activity, "reasoning_summary": snapshot.reasoning_summary,
            "outcome": None if snapshot.outcome is None else self._project(
                snapshot.outcome, arguments, conversation_id=snapshot.conversation_id, include_evidence=False,
            ),
            "error": snapshot.error,
            "lead_explanation": None if snapshot.lead_explanation is None else {
                "response_text": snapshot.lead_explanation.response_text,
                "response_metadata": response_metadata_payload(snapshot.lead_explanation.response_metadata),
            },
        }
        if snapshot.authentication is not None:
            result["authentication"] = {
                "provider": snapshot.authentication.provider, "status": snapshot.authentication.status,
            }
        return result

    def _outline_reading_state(self, group_id: str, value: object) -> dict[str, object]:
        active = self._outline.active_guide(group_id) is not None
        if value is None:
            return {"state": self._outline_reading.load(group_id) if active else None}
        return {"saved": active and self._outline_reading.save(group_id, value)}

    def _outline_dialogue(self, group_id: str, before: str | None) -> dict[str, object]:
        active = self._outline.legacy_dialogue(group_id, before)
        if active is not None:
            return active
        page = self._session.list_history(conversation_id=group_id, limit=24, before=before)
        return {
            "turns": [outline_dialogue_turn(self._session.read_history(entry.record_id))
                      for entry in page.entries if entry.activity in ("outline_guide", "outline_review", "outline_edit", "outline_applied-review")],
            "next_cursor": page.next_cursor,
        }

    def _submit(
        self, arguments: WritingArguments, *, conversation_id: str | None = None,
        prior_review_id: str | None = None, retry_of_request_id: str | None = None,
    ) -> dict[str, object]:
        generation = None
        if conversation_id is None and isinstance(arguments, (
            OpenDocument, SaveDocument, CreateManuscript, RenameManuscript, DeleteManuscript,
        )):
            antigravity, generation = self._session.file_command_route()
            if antigravity:
                self._file_completed = None
                snapshot = self._file_requests.start(lambda: self._session.submit(
                    arguments, interactive_authentication=True, expected_advice_generation=generation,
                ))
                self._file_arguments = arguments
                return self._file_snapshot(snapshot)
        if conversation_id is None:
            # Even a local file command may execute a Lead warning explanation.
            outcome = self._run_advice(self._session.submit(
                arguments, **({"expected_advice_generation": generation} if generation is not None else {}),
            ))
        else:
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            outcome = self._run_advice(self._session.submit_advisory_turn(
                conversation_id, arguments, prior_review_id=prior_review_id,
                **({"retry_of_request_id": retry_of_request_id} if retry_of_request_id is not None else {}),
            ), group_id=conversation_id)
        if outcome.result.pending_id is not None:
            self._pending = outcome.result.pending_id, arguments, outcome.result.request_id
        return self._project(outcome, arguments, conversation_id=conversation_id)

    def _file_snapshot(self, snapshot: WritingCommandRequestSnapshot) -> dict[str, object]:
        result: dict[str, object] = {
            "status": "command_pending", "operation_id": snapshot.operation_id, "state": snapshot.state,
        }
        if snapshot.authentication is not None:
            result["authentication"] = {
                "provider": snapshot.authentication.provider, "status": snapshot.authentication.status,
            }
        if snapshot.state != "running":
            arguments = self._file_arguments
            if arguments is None:
                raise ValueError("이 파일 요청은 더 이상 유효하지 않습니다.")
            if snapshot.outcome is not None:
                outcome = snapshot.outcome
                if outcome.result.pending_id is not None:
                    self._pending = outcome.result.pending_id, arguments, outcome.result.request_id
                projected = self._project(outcome, arguments)
                if outcome.result.status is CommandStatus.STALE and snapshot.authentication is not None:
                    projected["request_stale"] = True
                result["result"] = projected
            else:
                status = CommandStatus.CANCELLED if snapshot.state == "cancelled" else CommandStatus.FAILED
                result["result"] = self._project(AdvisoryCommandOutcome(CommandResult(
                    status, message=snapshot.error or "파일 요청이 중단되었습니다.",
                )), arguments)
            self._file_requests.release(snapshot.operation_id)
            self._file_arguments = None
            self._file_completed = snapshot.operation_id, result
        return result

    def _run_advice(
        self, operation: Coroutine[Any, Any, AdvisoryCommandOutcome], *,
        command_id: str | None = None, group_id: str | None = None,
    ) -> AdvisoryCommandOutcome:
        try:
            return self._runner.run(operation, context=copy_context())
        except (CancelledError, StoryWritingAgentsError, OSError, ValueError, RuntimeError, RecursionError) as error:
            # The worker has unwound before this exceptional result. Ordinary
            # outcomes already carry their own command-scoped warnings.
            warnings = self._session.take_history_warnings(command_id=command_id, group_id=group_id)
            if warnings or isinstance(error, CancelledError):
                message = "에이전트 요청이 중단되었습니다." if isinstance(error, CancelledError) else str(error)
                raise DesktopAdviceError(message, warnings) from error
            raise

    def _decide(self, decision: CommandDecision) -> dict[str, object]:
        pending = self._pending
        arguments = pending[1] if pending is not None and pending[0] == decision.pending_id else None
        operation = self._session.decide(decision)
        outcome = (self._run_advice(operation, command_id=pending[2])
                   if pending is not None and arguments is not None else self._runner.run(operation))
        if arguments is not None:
            if outcome.result.pending_id is None:
                self._pending = None
            else:
                self._pending = outcome.result.pending_id, arguments, outcome.result.request_id
        return self._project(outcome, arguments)

    def _project(
        self, outcome: AdvisoryCommandOutcome, arguments: WritingArguments | None, *,
        conversation_id: str | None = None, include_evidence: bool = True,
    ) -> dict[str, object]:
        result = outcome.result
        document = None
        if result.status is CommandStatus.COMPLETED:
            document = self._document(arguments, result.request_id)
        elif result.status is CommandStatus.STALE and isinstance(arguments, SaveDocument):
            try:
                revision = self._session.load_document(arguments.path)
                document = _revision(_path_mode(arguments.path), revision)
            except (SessionArtifactBindingError, OSError, ValueError):
                # A failed read cannot replace the stale Save outcome.
                pass
        evidence: EvidenceByRead | None = {} if include_evidence else None
        advice = outcome.advice
        if include_evidence and advice is not None and advice.read_sources:
            evidence = advisory_read_evidence(
                self._session.read_history, outcome.history_record_id, result.request_id, advice.agent_id,
                conversation_id=conversation_id,
            )
        projected = _command(
            result, document=document, advice=advice, response_metadata=outcome.response_metadata, evidence=evidence,
        )
        recorded = outcome.recorded_advice
        if recorded is not None:
            if include_evidence and advice is None and isinstance(arguments, (AskSpecialist, ReviewDocument)):
                evidence = advisory_read_evidence(
                    self._session.read_history, recorded.advice.get("history_record_id"), recorded.request_id,
                    arguments.agent_id, conversation_id=conversation_id,
                )
            projected["recorded_advice"] = _recorded_advice(recorded, evidence)
        projected["history_warnings"] = warning_payload(outcome.history_warnings)
        projected["history_warning"] = warning_text(outcome.history_warnings)
        return projected

    def _document(
        self, arguments: WritingArguments | None, request_id: str | None,
    ) -> dict[str, object] | None:
        match arguments:
            case OpenDocument(mode=mode) if request_id is not None:
                revision = self._session.opened_document(request_id)
                return None if revision is None else _revision(mode, revision)
            case CreateManuscript(path=path):
                return _revision(AuthoringTarget.MANUSCRIPT, DocumentRevision(path, None))
            case SaveDocument(path=path, buffer=buffer):
                return _revision(_path_mode(path), DocumentRevision(path, buffer))
            case RenameManuscript(new_path=path, expected_sha256=expected):
                try:
                    revision = self._session.load_document(path)
                except (SessionArtifactBindingError, OSError, ValueError):
                    # The rename succeeded. A later read must not erase that outcome.
                    return None
                if revision.sha256 == expected:
                    return _revision(AuthoringTarget.MANUSCRIPT, revision)
        return None

    def _references(self, value: object) -> tuple[ArtifactReference, ...]:
        references = tuple(ArtifactReference(path) for path in _paths(value))
        if references and not set(references).issubset(self._session.available_references()):
            raise ValueError("이 세션에서 현재 저장된 참고 자료를 선택하세요.")
        return references


def _render_preview(text: str) -> str:
    if len(text) > MAX_VIEWER_UTF8_BYTES or len(text.encode("utf-8")) > MAX_VIEWER_UTF8_BYTES:
        raise ValueError("이 원고는 Markdown 미리보기 지원 크기를 초과합니다.")
    parser = MarkdownIt("commonmark", {"html": False})
    parser.add_render_rule("link_open", _inert_link)
    parser.add_render_rule("link_close", _inert_link)
    parser.add_render_rule("image", _image_label)
    rendered = parser.render(text)
    if len(rendered.encode("utf-8")) > _PREVIEW_HTML_BYTES:
        raise ValueError("렌더링한 Markdown이 미리보기 크기 제한을 초과했습니다.")
    return rendered


def _inert_link(
    _renderer: RendererHTML, tokens: Sequence[Token], index: int, _options: OptionsDict, _env: EnvType,
) -> str:
    return "<span>" if tokens[index].nesting > 0 else "</span>"


def _image_label(
    _renderer: RendererHTML, tokens: Sequence[Token], index: int, _options: OptionsDict, _env: EnvType,
) -> str:
    return escape("".join(_alternate_text(tokens[index].children or ())))


def _alternate_text(tokens: Sequence[Token]) -> Iterator[str]:
    for token in tokens:
        if token.type in {"text", "text_special", "code_inline"}:
            yield token.content
        elif token.type in {"softbreak", "hardbreak"}:
            yield "\n"
        elif token.children:
            yield from _alternate_text(token.children)


def _text(value: object) -> str:
    if type(value) is not str:
        raise ValueError("이 데스크톱 작업에는 텍스트가 필요합니다.")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _paths(value: object) -> tuple[str, ...]:
    if type(value) is not list:
        raise ValueError("저장된 경로 목록을 선택하세요.")
    paths = tuple(_text(path) for path in value)
    if len(set(paths)) != len(paths):
        raise ValueError("서로 다른 저장 경로를 선택하세요.")
    return paths


def _mode(value: object) -> AuthoringTarget:
    return AuthoringTarget(_text(value))


def _path_mode(path: str) -> AuthoringTarget:
    if path.startswith("manuscript/"):
        return AuthoringTarget.MANUSCRIPT
    return AuthoringTarget(path)


def _line_range(value: object) -> ArtifactLineRange | None:
    if value is None:
        return None
    if type(value) is not dict or value.keys() != {"start", "end"}:
        raise ValueError("저장 문서 전체 또는 시작과 끝을 포함한 줄 범위 하나를 선택하세요.")
    start, end = value["start"], value["end"]
    if type(start) is not int or type(end) is not int:
        raise ValueError("줄 범위에는 정수를 선택하세요.")
    return ArtifactLineRange(start, end)


def _saved_line_count(value: str | None) -> int:
    if not value:
        return 0
    return value.count("\n") + value.count("\r") - value.count("\r\n") + int(value[-1] not in "\r\n")


def _conversation(item: AdvisoryConversation) -> dict[str, str]:
    return {
        "id": item.conversation_id, "title": item.title, "agent_id": item.agent_id,
        "specialist": role_label(item.agent_id),
    }


def _recorded_range(value: object) -> dict[str, int] | None:
    if value is None:
        return None
    if type(value) is not list or len(value) != 2 or any(type(part) is not int for part in value):
        raise ValueError("에이전트 기록의 저장 범위가 잘못되었습니다.")
    span = ArtifactLineRange(*value)
    return {"start": span.start, "end": span.end}


def _conversation_request(request: dict[str, object]) -> dict[str, object]:
    purpose = AdvicePurpose(_text(request.get("purpose")))
    if purpose not in (AdvicePurpose.SPECIALIST_ANSWER, AdvicePurpose.SPECIALIST_REVIEW):
        raise ValueError("에이전트 기록의 요청 유형이 잘못되었습니다.")
    return {
        "purpose": purpose.value,
        "question": _text(request.get("question")) if purpose is AdvicePurpose.SPECIALIST_ANSWER else None,
        "mode": _optional_text(request.get("mode")),
        "target_path": _text(request.get("target_path")) if purpose is AdvicePurpose.SPECIALIST_REVIEW else None,
        "target_range": _recorded_range(request.get("target_range")),
        "expected_sha256": _text(request.get("expected_sha256")) if purpose is AdvicePurpose.SPECIALIST_REVIEW else None,
        "prior_review_id": _optional_text(request.get("prior_review_id")),
    }


def _recorded_advice(turn: AdvisoryHistoryTurn, evidence: EvidenceByRead | None) -> dict[str, object]:
    return {
        "request_id": turn.request_id,
        "request": _conversation_request(turn.request),
        "response_text": _text(turn.advice.get("text")),
        "response_metadata": response_metadata_payload(turn.response_metadata),
        "previous_revision": turn.advice.get("previous_revision") is True,
        **_recorded_receipts(turn, evidence),
    }


def _recorded_receipts(turn: AdvisoryHistoryTurn, evidence: EvidenceByRead | None) -> dict[str, object]:
    sources = turn.advice.get("read_sources", [])
    if type(sources) is not list:
        raise ValueError("에이전트 기록의 출처 정보가 잘못되었습니다.")
    read_sources = []
    cited_sources = []
    for item in sources:
        if type(item) is not dict:
            raise ValueError("에이전트 기록의 출처 정보가 잘못되었습니다.")
        key = recorded_read_identity(item)
        receipt = {
            "path": _text(item.get("path")),
            "line_range": _recorded_range(item.get("line_range")),
            "source_sha256": _text(item.get("sha256")),
            **_receipt_state(evidence, key),
        }
        read_sources.append(receipt)
        if item.get("cited") is True:
            cited_sources.append(receipt)
    return {"read_sources": read_sources, "cited_sources": cited_sources}


def _receipt_state(evidence: EvidenceByRead | None, identity: ReadIdentity | None) -> dict[str, str]:
    if evidence is None:
        return {}
    return {"evidence": evidence.get(identity, "unverified") if identity is not None else "unverified"}


def _decision(data: dict[str, object]) -> CommandDecision:
    return CommandDecision(_text(data["pending_id"]), DecisionChoice(_text(data["choice"])))


def _revision(mode: AuthoringTarget, revision: DocumentRevision) -> dict[str, object]:
    return {
        "mode": mode.value,
        "path": revision.path,
        "text": revision.text if revision.text is not None else "",
        "sha256": revision.sha256,
    }


def _command(
    result: CommandResult, *, document: dict[str, object] | None = None,
    advice: AdviceMessage | None = None, response_metadata: ResponseMetadata | None = None,
    evidence: EvidenceByRead | None = None,
) -> dict[str, object]:
    return {
        "status": result.status.value,
        "request_id": result.request_id,
        "pending_id": result.pending_id,
        "warnings": [{
            "code": warning.code.value,
            "path": warning.path,
            "source_sha256": warning.source_sha256,
            "heading": warning.heading,
            "line": warning.line,
            "related_path": warning.related_path,
        } for warning in result.warnings],
        "advisory_text": result.advisory_text,
        "message": command_message(result.message, result.status.value) if result.message is not None else None,
        "document": document,
        "advice": None if advice is None else {
            "agent_id": advice.agent_id,
            "purpose": advice.purpose.value,
            "response_text": advice.response_text,
            "response_metadata": response_metadata_payload(response_metadata),
            **_live_receipts(advice, evidence),
            "previous_revision": advice.previous_revision,
        },
    }


def _live_receipts(advice: AdviceMessage, evidence: EvidenceByRead | None) -> dict[str, object]:
    return {
        "read_sources": [_source(item, evidence) for item in advice.read_sources],
        "cited_sources": [_source(item, evidence) for item in advice.cited_sources],
    }


def _source(receipt: NativeReadReceipt, evidence: EvidenceByRead | None) -> dict[str, object]:
    selection = receipt.line_range
    return {
        "path": receipt.path,
        "line_range": None if selection is None else {"start": selection.start, "end": selection.end},
        "whole": receipt.whole,
        "source_sha256": receipt.source_sha256,
        "selected_sha256": receipt.selected_sha256,
        "selected_utf8_bytes": receipt.selected_utf8_bytes,
        **_receipt_state(evidence, receipt_read_identity(receipt)),
    }


def _commit_path(path: SelectedCommitPathSummary) -> dict[str, object]:
    return {
        "path": path.path,
        "before_sha256": path.before_sha256,
        "after_sha256": path.after_sha256,
        "receipt_id": path.receipt_id,
        "rename_group": path.rename_group,
    }
