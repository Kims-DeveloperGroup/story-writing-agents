"""Connect the private WebKit bridge to one attached outline help session."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from threading import Lock
from typing import TYPE_CHECKING
from uuid import uuid4

from .writing_artifacts import MAX_REFERENCE_COUNT, ArtifactLineRange, ArtifactReference
from .writing_commands import AuthoringTarget
from .writing_history_presentation import outline_dialogue_turn, plot_response_payload, warning_payload, warning_text
from .writing_outline import (
    OutlineBusy, OutlineError, OutlineGuidance, OutlineHelp, OutlineHistoryRequest, OutlinePersistenceNotice,
    OutlinePreset, OutlineRequest, OutlineSelectionUnavailable, OutlineStale, OutlineTodo, OutlineTodoStatus,
    OutlineView, scope_label,
)
from .writing_request_auth import RequestAuthentication
from .writing_request_progress import RequestProgress
from .writing_ui_text import display_notice, idea_author_evidence, response_metadata_payload

if TYPE_CHECKING:
    from .writing_history import HistoryDetail
    from .writing_outline_session_state import OutlineHistoryPreview, OutlineHistoryResult

OUTLINE_ACTION = "editor-outline"
OUTLINE_ACTION_FIELDS = {"operation", "arguments"}

_OPERATIONS = {
    "start": {"path", "buffer"},
    "view": set(),
    "history": {"group_id", "before"},
    "document": {"source"},
    "references": set(),
    "reference-source": {"path"},
    "replace-references": {"revision", "state_revision", "references"},
    "guide": {"revision", "answer", "focus"},
    "submit-reply": {"revision", "state_revision", "submission_id", "work_key", "answer", "focus"},
    "preview": {"revision", "preset"},
    "edit": {"revision", "buffer"},
    "edit-structured": {"revision", "state_revision", "change"},
    "defer": {"revision", "section", "deferred"},
    "add": {"revision", "answer_ids"},
    "propose": {"revision", "request"},
    "apply-edit": {"revision", "proposal_id"},
    "transform": {"revision", "preset", "proposal_id"},
    "decline": {"revision", "proposal_id"},
    "apply": {"revision", "path", "buffer"},
    "discard": {"revision"},
    "reevaluate": {"revision", "state_revision"},
    "review-items": {"revision", "state_revision", "mode"},
    "start-todo": {"revision", "state_revision", "todo_id"},
    "retry-auto-guide": {"revision", "state_revision", "todo_id"},
    "decide-todo": {"revision", "state_revision", "todo_id", "action", "reason"},
    "decide-optional": {"revision", "state_revision", "section", "action"},
    "decide-idea": {"revision", "state_revision", "idea_id", "action", "reason"},
    "preview-edit": {"revision", "state_revision", "proposal_id"},
    "reject-edit": {"revision", "state_revision", "proposal_id"},
    "follow-up": {"revision", "state_revision"},
    "discuss": {"revision", "state_revision", "topic", "proposal_id"},
    "finish-work": {"revision", "state_revision"},
    "resume-work": {"revision", "state_revision"},
    "confirm-completion": {"revision", "state_revision"},
    "cancel-queued-review": {"revision", "state_revision"},
    "cancel-applied-review": {"revision", "state_revision", "review_id"},
    "start-applied-review": {"revision", "state_revision", "review_id"},
    "resolve-recovery": {"revision", "state_revision", "choice", "buffer"},
    "retry-checkpoint": {"revision", "state_revision"},
    "retry-request": {"revision", "state_revision", "retry_id"},
    "close": {"revision", "state_revision"},
    "interrupt": {"revision", "state_revision", "request_id"},
    "sign-in": {"revision", "state_revision", "request_id"},
    "sign-in-code": {"revision", "state_revision", "request_id", "code"},
}
_WRITES = {"add", "transform"}
_EVALUATIONS = {"reevaluate", "confirm-completion"}
_AUTO_GUIDE = "auto-guide"
_APPLIED_REVIEW = "review-applied-edit"
_CONTINUE_APPLIED = "continue-applied-edit"
_HISTORY_COMMANDS = {
    "guide", "discuss", "propose", "add", "apply-edit", "preview-edit", "reject-edit", "follow-up",
    "reevaluate", "review-items", "start-todo", "retry-auto-guide", "retry-request",
    "resume-work", "confirm-completion", "transform", "submit-reply", "start-applied-review",
}
_EVALUATION_MESSAGE = "플롯 및 구성 설계에서 개요를 평가 중입니다. 끝나면 편집을 계속할 수 있습니다."
_WRITE_MESSAGE = "플롯 및 구성 설계에서 개요를 업데이트 중입니다. 끝나면 편집을 계속할 수 있습니다."
_ExecutionContext = Callable[[], AbstractContextManager[None]]


class _PlotJob:
    def __init__(
        self, session: OutlineHelp, operation: str, worker: ThreadPoolExecutor,
        run: Callable[[], Awaitable[OutlineView]], *,
        evaluating: bool, execution_context: _ExecutionContext, request_id: str | None = None,
    ) -> None:
        self.operation = operation
        self.evaluating = evaluating
        self.request_id = request_id or uuid4().hex
        self.progress = RequestProgress()
        self.authentication = RequestAuthentication()
        self._guard = Lock()
        self._active: tuple[asyncio.AbstractEventLoop, asyncio.Task[None]] | None = None
        self._retired = False
        self.responses: list[tuple[str, OutlineGuidance]] = []
        self._execution: dict[str, object] | None = None
        self.future: Future[None] = worker.submit(lambda: asyncio.run(self._receive(session, run, execution_context)))

    async def _receive(
        self, session: OutlineHelp, run: Callable[[], Awaitable[OutlineView]], execution_context: _ExecutionContext,
    ) -> None:
        async def work() -> None:
            with (
                execution_context(), self.progress.observe(), self.authentication.observe(),
                session.capture_plot_responses(self.responses, on_execution=self._observe_execution),
                session.capture_retry_job(self.request_id, self.operation),
            ):
                await run()

        with self._guard:
            if self._retired:
                raise asyncio.CancelledError
            task = asyncio.create_task(work())
            self._active = asyncio.get_running_loop(), task
        try:
            await task
        finally:
            with self._guard:
                self._active = None

    def _observe_execution(self, request: OutlineRequest, record_id: str | None) -> None:
        phase = request.phase.value
        action = request.writer_task.get("action")
        kind = action.get("kind") if isinstance(action, dict) else None
        review_kind = {"review": "full-review", "applied-review": "applied-review"}.get(phase)
        if kind == "review_items":
            review_kind = "legacy-applied-review" if action.get("proposal_id") else "item-review"
        with self._guard:
            if not self._retired:
                self._execution = {
                    "phase": phase, "review_kind": review_kind, "record_id": record_id,
                    "request_id": self.request_id,
                }

    def execution(self) -> dict[str, object] | None:
        with self._guard:
            return None if self._execution is None else dict(self._execution)

    def retire(self) -> None:
        with self._guard:
            self._retired = True
            self.authentication.cancel()
            self.progress.close()
            if self._active is not None:
                loop, task = self._active
                loop.call_soon_threadsafe(task.cancel)


@dataclass(frozen=True, slots=True)
class _AppliedReview:
    id: str
    proposal_id: str
    work_key: str
    revision: int


@dataclass(slots=True)
class _WriterSubmission:
    id: str
    revision: int
    work_key: str
    answer: str
    focus: str | None
    request_id: str | None = None
    error: str | None = None
    state: str = "waiting"

    def payload(self) -> dict[str, object]:
        return {
            "submission_id": self.id, "work_key": self.work_key, "request_id": self.request_id,
            "state": self.state, "error": self.error,
        }


@dataclass(slots=True)
class _DialogueJob:
    guide: OutlineHelp
    selection: OutlineHistoryRequest
    future: Future[OutlineHistoryResult]
    preview: Future[tuple[HistoryDetail, ...]]


class DesktopOutline:
    """Keep provider work off the desktop request loop while serving the draft."""

    def __init__(
        self, open_help: Callable[..., OutlineHelp],
        restore_history: Callable[[OutlineHelp], OutlineHistoryResult] | None = None, *,
        restore_history_with_preview: Callable[[OutlineHelp, OutlineHistoryPreview], OutlineHistoryResult] | None = None,
    ) -> None:
        self._open_help = open_help
        self._restore_history = restore_history
        self._restore_history_with_preview = restore_history_with_preview
        self._dialogue_worker = ThreadPoolExecutor(max_workers=2, thread_name_prefix="story-outline-history")
        self._dialogue_job: _DialogueJob | None = None
        self._defer_history = False
        self._history_waiting = False
        self._help: OutlineHelp | None = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-outline")
        self._job: _PlotJob | None = None
        self._settled_request: dict[str, object] | None = None
        self._queued_review: tuple[str, int, _ExecutionContext] | None = None
        self._separate_review = False
        self._applied_review: _AppliedReview | None = None
        self._active_applied_review: _AppliedReview | None = None
        self._protected_work_key: str | None = None
        self._writer_submission: _WriterSubmission | None = None
        self._seen_submissions: set[str] = set()

    def close(self) -> None:
        self._queued_review = None
        if self._help is not None:
            self._help.close()
            self._help = None
        self._retire_job()
        self._retire_dialogue()
        self._worker.shutdown(wait=False, cancel_futures=True)
        self._dialogue_worker.shutdown(wait=False, cancel_futures=True)

    def active_guide(self, group_id: str) -> OutlineHelp | None:
        """Return the attached guide for this exact active group."""
        session = self._help
        return session if session is not None and not session.closed and session.history_group_id == group_id else None

    def dialogue_records(self, group_id: str) -> dict[str, dict[str, object]] | None:
        """Return exact active history membership and proposal correlation for the UI."""
        session = self.active_guide(group_id)
        if session is None:
            return None
        view = session.view()
        records: dict[str, dict[str, object]] = {
            ref.record_id: {"work_key": ref.work_key, "plot_accepted": ref.plot_accepted,
                            "accepted_work_key": ref.output_work_key, "repeat_author": ref.repeat_author}
            for ref in view.history_refs
        }
        for proposal in view.proposal_history:
            if proposal.history_record_id is not None:
                record = records.setdefault(proposal.history_record_id, {"work_key": proposal.work_key})
                record["proposal_id"] = proposal.id
        return records

    def _retire_dialogue(self) -> None:
        job, self._dialogue_job = self._dialogue_job, None
        if job is not None:
            job.future.cancel()
        self._history_waiting = False

    def _poll_dialogue(self, group_id: str, before: str | None, *, include_preview: bool = False) -> dict[str, object]:
        guide = self.active_guide(group_id)
        restore = self._restore_history
        if guide is None or restore is None or not self._defer_history:
            return {"history_state": "retired", "turns": [], "next_cursor": None}
        request = guide.history_request()
        if request is None:
            return {"history_state": "pending", "turns": [], "next_cursor": None}
        # Text edits leave this selection intact. Authority or record changes
        # start a fresh worker read, still backed by the guide's section cache.
        selection = replace(request, draft_revision=0)
        job = self._dialogue_job
        if job is None or job.guide is not guide or job.selection != selection:
            if job is not None:
                job.future.cancel()
            preview: Future[tuple[HistoryDetail, ...]] = Future()
            read_with_preview = self._restore_history_with_preview
            if self._history_waiting and read_with_preview is not None:
                future = self._dialogue_worker.submit(read_with_preview, guide, preview.set_result)
            else:
                future = self._dialogue_worker.submit(restore, guide)
            job = _DialogueJob(guide, selection, future, preview)
            self._dialogue_job = job
        if not job.future.done():
            if include_preview and before is None and job.preview.done():
                return {"history_state": "pending", **self._dialogue_records_page(group_id, job.preview.result(), None)}
            return {"history_state": "pending", "turns": [], "next_cursor": None}

        result = job.future.result()
        if result.state in ("pending", "retired"):
            self._dialogue_job = None
            return {"history_state": result.state, "turns": [], "next_cursor": None}
        page = self._dialogue_page(group_id, result, before)
        if page["next_cursor"] is None:
            self._history_waiting = False
            page["snapshot"] = self._state(guide)
            page["missing_record_ids"] = sorted(result.missing)
        return {"history_state": result.state, **page}

    def legacy_dialogue(self, group_id: str, before: str | None) -> dict[str, object] | None:
        """Serve the synchronous contract only for a guide opened in that mode."""
        guide = self.active_guide(group_id)
        if guide is None or self._restore_history is None:
            return None
        if self._defer_history:
            return {"turns": [], "next_cursor": None}
        return self._dialogue_page(group_id, self._restore_history(guide), before)

    def _dialogue_page(
        self, group_id: str, result: OutlineHistoryResult, before: str | None,
    ) -> dict[str, object]:
        if result.state in ("pending", "retired", "unavailable"):
            return {"turns": [], "next_cursor": None}
        return self._dialogue_records_page(group_id, result.records, before)

    def _dialogue_records_page(
        self, group_id: str, details: tuple[HistoryDetail, ...], before: str | None,
    ) -> dict[str, object]:
        active = self.dialogue_records(group_id)
        if active is None:
            return {"turns": [], "next_cursor": None}
        records = [item for item in reversed(details) if item.entry.record_id in active]
        start = 0
        if before is not None:
            for index, item in enumerate(records):
                if item.entry.record_id == before:
                    start = index + 1
                    break
            else:
                raise OutlineStale("대화 목록이 바뀌었습니다. 현재 대화를 새로 확인하세요.")
        selected = records[start:start + 24]
        return {
            "turns": [outline_dialogue_turn(item, **active[item.entry.record_id]) for item in selected],
            "next_cursor": selected[-1].entry.record_id if start + len(selected) < len(records) else None,
        }

    def dispatch(self, data: dict[str, object]) -> dict[str, object]:
        action, args = data["operation"], data["arguments"]
        if not isinstance(action, str) or action not in _OPERATIONS or not isinstance(args, dict):
            raise OutlineError("알 수 없는 개요 작업이거나 필드가 잘못되었습니다.")
        required = _OPERATIONS[action]
        optional = {"state_revision"} if "revision" in required else set()
        if action == "start":
            optional.update(("auto_continue", "item_review", "defer_history", "separate_review"))
        if action == "view":
            optional.add("protected_work_key")
        if action == "history":
            optional.add("include_preview")
        if action == "apply-edit":
            optional.add("review_items")
        if action == "propose":
            optional.add("focus")
        if action == "reject-edit":
            optional.add("reason")
        if action == "follow-up":
            optional.add("proposal_id")
        if action == "replace-references":
            optional.update(("reselect", "expected_versions"))
        if not required <= args.keys() <= required | optional:
            raise OutlineError("알 수 없는 개요 작업이거나 필드가 잘못되었습니다.")
        if action == "start":
            flags = ("item_review", "auto_continue", "defer_history", "separate_review")
            if any(type(args.get(key, False)) is not bool for key in flags):
                raise OutlineError("개요 검토 모드를 확인하세요.")
            if self._job is not None or (self._help is not None and not self._help.closed):
                raise OutlineBusy("개요 작성 지원 세션이 이미 열려 있습니다. 현재 화면으로 돌아가세요.")
            self._retire_dialogue()
            self._defer_history = args.get("defer_history", False)
            if self._defer_history and self._restore_history is None:
                raise OutlineError("개요 대화 복원을 시작할 수 없습니다.")
            self._help = self._open_help(
                _text(args["buffer"]), path=_text(args["path"]),
                **({"defer_history": True} if self._defer_history else {}),
            )
            self._history_waiting = self._defer_history and self._help.history_state == "pending"
            self._help.enable_request_retries()
            self._separate_review = args.get("separate_review", False)
            self._reset_separate_review()
            if self._separate_review:
                self._help.enable_applied_review()
            if args.get("item_review", False):
                self._help.enable_item_review()
            if args.get("auto_continue", False):
                self._help.enable_auto_continuation()
            self._settled_request = None
            return self._state(self._help, include_references=True)
        if action == "history":
            include_preview = args.get("include_preview", False)
            if type(include_preview) is not bool:
                raise OutlineError("개요 대화 미리보기 설정을 확인하세요.")
            return self._poll_dialogue(
                _text(args["group_id"]), _optional_text(args["before"]), include_preview=include_preview,
            )
        help_session = self._help
        if help_session is None:
            raise OutlineError("먼저 개요 작성 지원을 여세요.")

        if action == "view" and self._separate_review and "protected_work_key" in args:
            self._protected_work_key = _optional_text(args["protected_work_key"])
        error = self._finished_error() if action == "view" else None
        if action == "document":
            return _document(help_session.view(), _text(args["source"]))
        if action == "view":
            return self._state(help_session, error)
        if action == "references":
            view = help_session.view()
            return {
                "selections": self._reference_statuses(help_session),
                "read_only": self._job is not None or view.writing or view.evaluating or view.recovery == "conflict",
            }
        if action == "reference-source":
            self._check_reference_editable(help_session)
            metadata = help_session.reference_source_metadata(_text(args["path"]))
            return {"sha256": None, "lines": None} if metadata is None else {"sha256": metadata[0], "lines": metadata[1]}

        if self._history_waiting and action in _HISTORY_COMMANDS:
            raise OutlineBusy("이전 대화를 불러오는 중입니다.")
        revision = args["revision"]
        if type(revision) is not int:
            raise OutlineError("현재 개요 버전을 선택하세요.")
        state_revision = args.get("state_revision")
        if "state_revision" in args and type(state_revision) is not int:
            raise OutlineError("현재 개요 상태를 선택하세요.")
        expected = {} if state_revision is None else {"state_revision": state_revision}
        if action == "replace-references":
            self._check_reference_editable(help_session)
            help_session.replace_reference_selections(
                revision, state_revision, _reference_choices(args["references"]),
                reselect=_reference_choices(args.get("reselect", [])),
                expected_versions=_reference_versions(args.get("expected_versions", [])),
            )
            return self._state(help_session, include_references=True)
        if action in {"sign-in", "sign-in-code"}:
            view = help_session.view()
            job = self._job
            if (
                job is None or job.request_id != args["request_id"]
                or revision != view.revision or state_revision != view.state_revision
            ):
                raise OutlineStale("이 요청의 로그인 안내가 변경되었습니다.")
            if action == "sign-in-code":
                code = args["code"]
                if type(code) is not str or not re.fullmatch(r"[A-Za-z0-9_./=+~-]{1,2048}", code):
                    raise OutlineError("Google에서 발급한 인증 코드를 확인하세요.")
                started = job.authentication.provide_code(code)
            else:
                started = job.authentication.begin()
            if not started:
                raise OutlineStale("이 요청의 로그인 안내가 변경되었습니다.")
            return self._state(help_session)
        if action == "submit-reply":
            if not self._separate_review:
                raise OutlineError("개요 대화의 전송 모드를 확인하세요.")
            return self._submit_reply(help_session, revision, state_revision, args)
        if action == "interrupt":
            return self._interrupt(help_session, revision, state_revision, _text(args["request_id"]))
        if action == "start-applied-review":
            return self._start_applied_review_now(help_session, revision, state_revision, _text(args["review_id"]))
        if action in ("cancel-queued-review", "cancel-applied-review"):
            view = help_session.view()
            if revision != view.revision or state_revision != view.state_revision:
                raise OutlineStale("현재 개요가 변경되었습니다. 현재 초안을 다시 여세요.")
            if action == "cancel-queued-review":
                self._queued_review = None
            else:
                review_id = _text(args["review_id"])
                if self._separate_review and self._applied_review is not None and self._applied_review.id == review_id:
                    self._cancel_reserved_review(help_session)
                elif (self._separate_review and self._active_applied_review is not None
                      and self._active_applied_review.id == review_id and self._job is not None):
                    return self._interrupt(help_session, revision, state_revision, self._job.request_id)
                else:
                    raise OutlineStale("현재 중단할 변경 효과 검토가 없습니다.")
            return self._state(help_session)

        # Claim the editor mutation boundary synchronously at launch. The
        # worker's own lease then protects the domain until cleanup completes.
        job = self._job
        if job is not None and action in _EVALUATIONS:
            view = help_session.view()
            if revision != view.revision or state_revision != view.state_revision:
                raise OutlineStale("현재 개요가 변경되었습니다. 현재 초안을 다시 여세요.")
            if not (job.evaluating or view.evaluating or job.operation in _WRITES):
                queued = self._queued_review
                if queued is None or action == "reevaluate":
                    self._queued_review = action, view.evaluation_attempt, help_session.capture_plot_execution()
            return self._state(help_session)
        if job is not None and action != "preview-edit":
            if job.evaluating or help_session.view().evaluating:
                raise OutlineBusy(_EVALUATION_MESSAGE)
            if job.operation in _WRITES:
                raise OutlineBusy(_WRITE_MESSAGE)
            if action in ("apply-edit", "reject-edit"):
                raise OutlineBusy("현재 플롯 요청을 마친 뒤 제안을 처리하세요.")
        match action:
            case "retry-request":
                if job is not None:
                    raise OutlineBusy("다른 요청을 시작하기 전에 현재 플롯 설계 요청을 기다리세요.")
                retry_id = _text(args["retry_id"])
                operation = help_session.retry_operation(revision, state_revision, retry_id)
                retry_review = None
                if self._separate_review and operation == _APPLIED_REVIEW:
                    retry = next((row for row in help_session.retry_requests() if row["id"] == retry_id), None)
                    if retry is None:
                        raise OutlineStale("변경 효과 검토를 다시 실행할 수 없습니다.")
                    retry_review = next(
                        (row for row in help_session.view().applied_reviews if row.proposal_id == retry["proposal_id"]),
                        None,
                    )
                self._launch(operation, lambda: help_session.retry_request(revision, state_revision, retry_id))
                if retry_review is not None:
                    self._active_applied_review = _AppliedReview(
                        retry_review.id, retry_review.proposal_id, retry_review.work_key, retry_review.draft_revision,
                    )
            case "guide":
                answer, selected = _optional_text(args["answer"]), _optional_text(args["focus"])
                self._launch(action, lambda: help_session.guide(
                    revision, answer, focus=selected if answer is None else None,
                    inspection_scope=selected if answer is not None else None, **expected,
                ))
            case "preview":
                help_session.open_preview(revision, _preset(args["preset"]) if args["preset"] is not None else None, **expected)
            case "edit":
                help_session.edit(revision, _text(args["buffer"]), **expected)
            case "edit-structured":
                help_session.edit_structured(revision, state_revision, args["change"])
            case "defer":
                help_session.defer(revision, _text(args["section"]), args["deferred"], **expected)
            case "add":
                ids = args["answer_ids"]
                if not isinstance(ids, list) or any(not isinstance(id_, str) for id_ in ids):
                    raise OutlineError("개요 답변을 하나 이상 선택하세요.")
                self._launch(action, lambda: help_session.add_answers(revision, tuple(ids), **expected))
            case "propose":
                focus = _optional_text(args.get("focus"))
                target = {"focus": focus} if focus is not None else {}
                self._launch(action, lambda: help_session.propose_edit(
                    revision, _text(args["request"]), **target, **expected,
                ))
            case "apply-edit":
                proposal_id = _text(args["proposal_id"])
                item_review = args.get("review_items", False)
                if type(item_review) is not bool:
                    raise OutlineError("개요 검토 모드를 확인하세요.")
                if self._separate_review and item_review:
                    reserved = self._applied_review
                    applied = help_session.apply_edit(
                        revision, proposal_id, item_review=True, focused_review=True,
                        queued_review_id=reserved.id if reserved is not None else None, **expected,
                    )
                    self._reserve_applied_review(help_session, applied, proposal_id)
                else:
                    applied = help_session.apply_edit(revision, proposal_id, item_review=item_review, **expected)
                    start = self._start_item_review if item_review else self._start_feedback
                    start(help_session, applied, proposal_id)
            case "transform":
                preset = _preset(args["preset"])
                proposal = _optional_text(args["proposal_id"])
                self._launch(action, lambda: help_session.transform(revision, preset, proposal, **expected))
            case "decline":
                help_session.decline_transform(revision, _text(args["proposal_id"]), **expected)
            case "apply":
                if args["path"] != AuthoringTarget.GLOBAL_OUTLINE.value:
                    raise OutlineError("초안을 적용하기 전에 전체 개요로 돌아가세요.")
                buffer = help_session.apply_to_editor(revision, _text(args["buffer"]), **expected)
                self._help = None
                self._retire_job()
                self._retire_dialogue()
                return {"buffer": buffer, **self._warnings(help_session)}
            case "reevaluate":
                self._launch(action, lambda: help_session.reevaluate(revision, state_revision))
            case "review-items":
                mode = _text(args["mode"])
                self._launch(action, lambda: help_session.review_items(revision, state_revision, mode=mode))
            case "start-todo":
                todo_id = _text(args["todo_id"])
                if job is not None and job.operation == _AUTO_GUIDE:
                    view = help_session.view()
                    if todo_id == view.current_todo_id and (revision, state_revision) == (view.revision, view.state_revision):
                        return self._state(help_session)
                    state_revision = help_session.fence_auto_guide(revision, state_revision, next_todo_id=todo_id)
                    self._interrupt(help_session, revision, state_revision, job.request_id, superseded=True)
                    settled = self._settled_request
                    state_revision = help_session.view().state_revision
                    self._launch(action, lambda: help_session.start_todo(revision, state_revision, todo_id))
                    self._settled_request = settled
                else:
                    self._launch(action, lambda: help_session.start_todo(revision, state_revision, todo_id))
            case "retry-auto-guide":
                todo_id = _text(args["todo_id"])
                view = help_session.view()
                if (revision, state_revision, todo_id) != (view.revision, view.state_revision, view.auto_guide_retry_todo_id):
                    raise OutlineStale("다시 안내할 현재 작업이 변경되었습니다.")
                self._launch(_AUTO_GUIDE, lambda: help_session.guide_auto_todo(revision, state_revision, todo_id, retry=True))
            case "decide-todo":
                help_session.decide_todo(revision, state_revision, _text(args["todo_id"]),
                                         _text(args["action"]), _optional_text(args["reason"]))
                self._start_automatic_guide(help_session)
            case "decide-optional":
                help_session.decide_optional(revision, state_revision, _text(args["section"]), _text(args["action"]))
            case "decide-idea":
                help_session.decide_idea(revision, state_revision, _text(args["idea_id"]),
                                         _text(args["action"]), _optional_text(args["reason"]))
            case "preview-edit":
                proposal_id = _text(args["proposal_id"])
                buffer = help_session.preview_edit(revision, state_revision, proposal_id)
                return {"buffer": buffer, "revision": revision, "state_revision": state_revision,
                        "proposal_id": proposal_id}
            case "reject-edit":
                proposal_id = _text(args["proposal_id"])
                rejected = help_session.reject_edit(revision, state_revision, proposal_id,
                                                    reason=_optional_text(args.get("reason")))
                self._start_feedback(help_session, rejected, proposal_id)
            case "follow-up":
                proposal_id = _optional_text(args.get("proposal_id"))
                view = help_session.view()
                if view.revision != revision or view.state_revision != state_revision:
                    raise OutlineStale("현재 개요가 변경되었습니다. 현재 초안을 다시 여세요.")
                feedback = view.feedback if proposal_id is None else next(
                    (item for item in view.pending_feedback if item.proposal_id == proposal_id), None,
                )
                if feedback is not None and feedback.item_review:
                    self._start_item_review(help_session, view, feedback.proposal_id)
                else:
                    self._launch(action, lambda: help_session.follow_up(
                        revision, state_revision, proposal_id=proposal_id,
                    ))
            case "discuss":
                self._launch(action, lambda: help_session.discuss(
                    revision, state_revision, topic=_optional_text(args["topic"]),
                    proposal_id=_optional_text(args["proposal_id"]),
                ))
            case "finish-work":
                paused = help_session.finish_work(revision, state_revision)
                self._queued_review = None
                self._cancel_reserved_review(help_session)
                if self._job is not None:
                    return self._interrupt(
                        help_session, paused.revision, paused.state_revision, self._job.request_id,
                        superseded=self._job.operation == _AUTO_GUIDE,
                    )
            case "resume-work":
                asyncio.run(help_session.resume_work(revision, state_revision))
            case "confirm-completion":
                if help_session.view().evaluation_state == "current":
                    asyncio.run(help_session.confirm_completion(revision, state_revision))
                    return {**self._state(help_session), "completion_checked": True}
                self._launch(action, lambda: help_session.confirm_completion(revision, state_revision))
            case "resolve-recovery":
                help_session.resolve_recovery(revision, state_revision, _text(args["choice"]), _text(args["buffer"]))
                self._history_waiting = self._defer_history and help_session.history_state == "pending"
                if help_session.closed:
                    self._help = None
                    self._retire_job()
                    self._retire_dialogue()
                    return {"closed": True, **self._warnings(help_session)}
            case "retry-checkpoint":
                help_session.retry_checkpoint(revision, state_revision)
            case "close" | "discard":
                if action == "close":
                    help_session.leave(revision, state_revision)
                else:
                    help_session.discard(revision, **expected)
                self._help = None
                self._retire_job()
                self._retire_dialogue()
                return self._warnings(help_session)
        return self._state(help_session, include_references=action == "resolve-recovery")

    @staticmethod
    def _reference_statuses(session: OutlineHelp) -> list[dict[str, object]]:
        return [status.describe() for status in session.reference_selections()]

    def _check_reference_editable(self, session: OutlineHelp) -> None:
        # The Desktop reservation precedes the worker's OutlineHelp lease.
        view = session.view()
        if self._job is not None or view.writing or view.evaluating:
            raise OutlineBusy("플롯 요청이 끝난 뒤 참고 자료를 변경하세요.")
        if view.recovery == "conflict":
            raise OutlineError("복구할 개요를 선택한 뒤 참고 자료를 변경하세요.")

    def _reset_separate_review(self) -> None:
        self._applied_review = None
        self._active_applied_review = None
        self._protected_work_key = None
        self._writer_submission = None
        self._seen_submissions.clear()

    def _reserve_applied_review(self, session: OutlineHelp, view: OutlineView, proposal_id: str) -> None:
        record = next((row for row in view.applied_reviews if row.proposal_id == proposal_id), None)
        if record is None or record.status != "queued":
            return
        reservation = _AppliedReview(record.id, proposal_id, record.work_key, record.draft_revision)
        self._applied_review = reservation
        if session.applied_continuation_available(view.revision, view.state_revision, proposal_id):
            self._launch(_CONTINUE_APPLIED, lambda: session.continue_applied_edit(
                view.revision, view.state_revision, proposal_id,
            ))
        else:
            self._start_reserved_review(session)

    def _cancel_reserved_review(self, session: OutlineHelp, *, expired: bool = False) -> None:
        reservation, self._applied_review = self._applied_review, None
        if reservation is not None:
            session.cancel_queued_applied_review(reservation.proposal_id, expired=expired)

    def _expire_reserved_review(self, session: OutlineHelp, view: OutlineView) -> bool:
        reservation = self._applied_review
        if reservation is None or (
            (reservation.revision, reservation.work_key) == (view.revision, view.work_key) and not view.work_paused
        ):
            return False
        self._cancel_reserved_review(session, expired=True)
        return True

    def _start_reserved_review(self, session: OutlineHelp, *, force: bool = False) -> bool:
        reservation = self._applied_review
        if reservation is None or session.closed:
            return False
        view = session.view()
        if self._expire_reserved_review(session, view):
            return False
        if not force and session.applied_review_waiting_for_proposal(reservation.proposal_id) is not None:
            return False
        self._launch(_APPLIED_REVIEW, lambda: session.review_applied_edit(
            view.revision, view.state_revision, reservation.proposal_id, force=force,
        ))
        self._applied_review = None
        self._active_applied_review = reservation
        return True

    def _start_applied_review_now(
        self, session: OutlineHelp, revision: int, state_revision: int, review_id: str,
    ) -> dict[str, object]:
        active, waiting = self._active_applied_review, self._applied_review
        if self._separate_review and active is not None and active.id == review_id:
            return self._state(session)
        view = session.view()
        if (
            not self._separate_review or waiting is None or waiting.id != review_id
            or (revision, state_revision) != (view.revision, view.state_revision)
        ):
            raise OutlineStale("지금 검토할 개요 변경을 다시 확인하세요.")
        if self._job is not None or self._writer_submission is not None and self._writer_submission.state == "waiting":
            raise OutlineBusy("현재 요청이 끝난 뒤 반영한 내용을 검토하세요.")
        if not self._start_reserved_review(session, force=True):
            raise OutlineStale("지금 검토할 개요 변경을 다시 확인하세요.")
        return self._state(session)

    def _submit_reply(
        self, session: OutlineHelp, revision: int, state_revision: int, args: dict[str, object],
    ) -> dict[str, object]:
        submission_id = _text(args["submission_id"])
        answer, work_key = _text(args["answer"]), _text(args["work_key"])
        focus = _optional_text(args["focus"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", submission_id) or not answer.strip():
            raise OutlineError("보낼 개요 답변을 확인하세요.")
        if submission_id in self._seen_submissions:
            return self._state(session)
        if self._writer_submission is not None and self._writer_submission.state in ("waiting", "sending"):
            raise OutlineBusy("앞선 개요 답변의 전송이 끝난 뒤 다시 보내세요.")

        view = session.view()
        active, job = self._active_applied_review, self._job
        if job is not None and active is None:
            raise OutlineBusy("현재 요청이 끝난 뒤 답변을 보내세요.")
        if revision != view.revision or not session.reply_work_current(work_key):
            raise OutlineStale("보내려던 개요 작업이 바뀌었습니다. 입력을 확인하세요.")
        if active is None and state_revision != view.state_revision:
            raise OutlineStale("개요 작업 상태를 다시 확인한 뒤 답변을 보내세요.")
        if active is not None and (active.work_key, active.revision) != (work_key, revision):
            raise OutlineStale("보내려던 개요 작업과 진행 중인 검토가 일치하지 않습니다.")

        stopped = None if active is None else session.fence_applied_review(
            revision, state_revision, active.proposal_id,
        )
        self._writer_submission = _WriterSubmission(submission_id, revision, work_key, answer, focus)
        self._seen_submissions.add(submission_id)
        self._protected_work_key = work_key
        if job is None:
            self._start_writer_submission(session)
        else:
            if stopped is not None:
                job.retire()
            self._finished_error()
        return self._state(session)

    def _start_writer_submission(self, session: OutlineHelp) -> bool:
        writer = self._writer_submission
        if writer is None or writer.state != "waiting":
            return False
        if session.closed or writer.revision != session.view().revision or not session.reply_work_current(writer.work_key):
            writer.state = "failed"
            writer.error = "기존 개요 작업에 답변을 보낼 수 없습니다. 입력을 확인하세요."
            return False
        view = session.view()
        request_id = uuid4().hex
        self._launch("guide", lambda: session.guide_for_work(
            writer.revision, view.state_revision, writer.work_key, writer.answer, inspection_scope=writer.focus,
        ), request_id=request_id)
        writer.request_id = request_id
        writer.state = "sending"
        self._protected_work_key = None
        return True

    def _separate_review_state(self, session: OutlineHelp, view: OutlineView) -> dict[str, object]:
        reservation = self._applied_review or self._active_applied_review
        writer = self._writer_submission
        active = None
        if reservation is not None:
            awaited = None if self._active_applied_review else session.applied_review_waiting_for_proposal(
                reservation.proposal_id,
            )
            running = self._active_applied_review is not None
            active = {
                **asdict(reservation), "state": "running" if running else "waiting-for-proposal" if awaited else "queued",
                "attempt_id": self._job.request_id if running and self._job else None,
                "awaited_scope": awaited,
                "can_start": not running and self._job is None and (writer is None or writer.state != "waiting"),
            }
        return {
            "work_key": view.work_key,
            "held_completion_work_key": (
                view.pending_completion_work_key
                if view.pending_completion_work_key == self._protected_work_key else None
            ),
            "applied_review": {
                "active": active,
                "results": [
                    {"id": row.id, "proposal_id": row.proposal_id, "work_key": row.work_key,
                     "draft_revision": row.draft_revision, "draft_sha256": row.draft_sha256,
                     "status": row.status, "record_id": row.record_id, "attempt_id": row.attempt_id,
                     "changes": list(row.changes), "findings": [asdict(finding) for finding in row.findings],
                     "reverted_scopes": list(row.reverted_scopes),
                     "reverted_assessment": asdict(row.reverted_assessment) if row.reverted_assessment else None,
                     "applications": [
                         {"proposal_id": applied.proposal_id, "draft_revision": applied.draft_revision,
                          "draft_sha256": applied.draft_sha256, "changes": list(applied.changes)}
                         for applied in row.applications
                     ],
                     "unresolved": list(row.unresolved), "completed_todo_id": row.completed_todo_id,
                     "reason": display_notice(row.reason) if row.reason else None}
                    for row in view.applied_reviews
                    if not self._history_waiting
                ],
            },
            "plot_execution": None if self._job is None else self._job.execution(),
            "writer_submission": None if writer is None else writer.payload(),
        }

    def _start_item_review(self, session: OutlineHelp, view: OutlineView, proposal_id: str) -> None:
        if any(record.proposal_id == proposal_id for record in view.pending_feedback):
            self._launch("review-items", lambda: session.review_items(
                view.revision, view.state_revision, mode="changed", proposal_id=proposal_id,
            ))

    def _start_feedback(self, session: OutlineHelp, view: OutlineView, proposal_id: str) -> None:
        if any(record.proposal_id == proposal_id for record in view.pending_feedback):
            self._launch("follow-up", lambda: session.follow_up(
                view.revision, view.state_revision, proposal_id=proposal_id,
            ))

    def _start_automatic_guide(self, session: OutlineHelp) -> None:
        if self._job is not None or session.closed:
            return
        command = session.begin_auto_continuation(protected_work_key=self._protected_work_key)
        if command is not None:
            settled = self._settled_request
            self._launch(_AUTO_GUIDE, lambda: session.guide_auto_todo(*command))
            self._settled_request = settled

    def _launch(
        self, operation: str, run: Callable[[], Awaitable[OutlineView]], *, evaluating: bool = False,
        execution_context: _ExecutionContext | None = None, request_id: str | None = None,
    ) -> None:
        if self._job is not None:
            raise OutlineBusy("다른 요청을 시작하기 전에 현재 플롯 설계 요청을 기다리세요.")

        assert self._help is not None
        context = self._help.capture_plot_execution() if execution_context is None else execution_context
        self._job = _PlotJob(
            self._help, operation, self._worker, run, evaluating=evaluating or operation in _EVALUATIONS,
            execution_context=context, request_id=request_id,
        )
        self._settled_request = None

    def _interrupt(
        self, session: OutlineHelp, revision: int, state_revision: int, request_id: str, *, superseded: bool = False,
    ) -> dict[str, object]:
        view = session.view()
        if view.revision != revision or view.state_revision != state_revision:
            raise OutlineStale("현재 개요가 변경되었습니다. 현재 초안을 다시 여세요.")
        job = self._job
        if job is None or job.request_id != request_id:
            raise OutlineStale("이 플롯 설계 요청은 더 이상 대기 중이지 않습니다.")
        if not self._separate_review:
            self._queued_review = None
        active_review = self._active_applied_review
        if active_review is not None:
            revision = active_review.revision
            session.fence_applied_review(revision, state_revision, active_review.proposal_id)
        if job.operation == _AUTO_GUIDE and not superseded:
            session.fence_auto_guide(revision, state_revision)
        session.cancel_auto_continuation()
        session.cancel_pending_retry()
        job.retire()
        try:
            job.future.result()
        except (asyncio.CancelledError, CancelledError, OutlineError, OSError, RuntimeError):
            # _finished_error projects the actual terminal outcome.
            pass
        session.cancel_auto_continuation()
        return self._state(session, self._finished_error(superseded=superseded, schedule_next=False))

    def _retire_job(self) -> None:
        self._queued_review = None
        self._reset_separate_review()
        job, self._job = self._job, None
        if job is not None:
            job.retire()
            # Cancellation and recording cleanup run inside the worker. Wait
            # before handing the writer a closed/retired result.
            try:
                job.future.result()
            except (asyncio.CancelledError, CancelledError, OutlineError, OSError, RuntimeError):
                # This operation is deliberately being retired, not retried.
                pass

    def _finished_error(self, *, superseded: bool = False, schedule_next: bool = True) -> str | None:
        if self._job is None:
            if schedule_next and self._help is not None and self._separate_review:
                self._advance_separate_review(self._help)
            return None
        if not self._job.future.done():
            return None
        job = self._job
        self._job = None
        active_review, self._active_applied_review = self._active_applied_review, None
        job.progress.close()
        error_text = None
        selection_failed = False
        try:
            job.future.result()
        except (asyncio.CancelledError, CancelledError):
            error_text = "플롯 설계 요청이 중단되었습니다."
        except OutlineSelectionUnavailable as error:
            error_text = display_notice(str(error))
            selection_failed = True
        except (OutlineError, OSError, RuntimeError) as error:
            error_text = display_notice(str(error))
        if superseded:
            error_text = None
        self._settled_request = {
            "request_id": job.request_id,
            **({"superseded": True} if superseded else {}),
            "operation": job.operation,
            **({"plot_execution": job.execution()} if self._separate_review else {}),
            **({"review_id": active_review.id, "work_key": active_review.work_key,
                "proposal_id": active_review.proposal_id, "revision": active_review.revision}
               if active_review is not None else {}),
            "accepted": job.progress.accepted,
            "progress": job.progress.snapshot(),
            "authentication": job.authentication.snapshot(),
            "error": error_text,
            "responses": [] if superseded else [
                {**plot_response_payload(phase, guidance), "work_key": guidance.work_key,
                 **({"review_kind": "item-review"} if job.operation == "review-items" else {})}
                for phase, guidance in job.responses
            ],
        }
        writer = self._writer_submission
        if writer is not None and writer.request_id == job.request_id:
            writer.state = "failed" if error_text else "sent"
            writer.error = error_text
            if writer.state == "failed" and self._help is not None and self._help.reply_work_current(writer.work_key):
                self._protected_work_key = writer.work_key
        if self._separate_review:
            if schedule_next and self._help is not None:
                self._advance_separate_review(self._help, selection_failed=selection_failed)
            return error_text
        self._advance_queued_review(selection_failed)
        if schedule_next and self._help is not None:
            self._start_automatic_guide(self._help)
        return error_text

    def _advance_separate_review(self, session: OutlineHelp, *, selection_failed: bool = False) -> None:
        settled = self._settled_request
        if self._start_writer_submission(session):
            self._settled_request = settled
            return
        self._advance_queued_review(selection_failed)
        if self._job is None and self._start_reserved_review(session):
            self._settled_request = settled
            return
        self._start_automatic_guide(session)

    def _advance_queued_review(self, selection_failed: bool) -> None:
        queued, self._queued_review = self._queued_review, None
        if queued is not None and not selection_failed and self._help is not None and not self._help.closed:
            action, attempt, execution_context = queued
            view = self._help.view()
            if view.evaluation_attempt == attempt and not view.work_paused:
                settled = self._settled_request
                run = self._help.reevaluate if action == "reevaluate" else self._help.confirm_completion
                if action == "confirm-completion" and view.evaluation_state == "current":
                    asyncio.run(run(view.revision, view.state_revision))
                else:
                    self._launch(action, lambda: run(view.revision, view.state_revision),
                                 execution_context=execution_context)
                self._settled_request = settled

    @staticmethod
    def _warnings(session: OutlineHelp) -> dict[str, object]:
        warnings = session.take_history_warnings()
        return {"history_warnings": warning_payload(warnings), "history_warning": warning_text(warnings),
                **_persistence_warnings(session.persistence_notices())}

    @staticmethod
    def _retry_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        return [{**row, "error": display_notice(row["error"]) if isinstance(row["error"], str) else None}
                for row in rows]

    def _state(
        self, session: OutlineHelp, error: str | None = None, *, include_references: bool = False,
    ) -> dict[str, object]:
        view = session.view()
        if self._expire_reserved_review(session, view):
            view = session.view()
        todo_statuses = dict(view.todo_statuses)
        changed, current = view.item_review_scopes()
        review_sources = view.item_review_source_current()
        evaluation = view.review.evaluation
        evaluation_display = None if evaluation is None else asdict(evaluation)
        if evaluation_display is not None:
            del evaluation_display["quality_observation"]
            evaluation_display["overall_observation"] = evaluation.detail_observation
        operation = None if self._job is None else self._job.operation
        evaluating = view.evaluating or (self._job is not None and self._job.evaluating)
        return {
            "history_group_id": session.history_group_id,
            **({"history_state": "pending" if self._history_waiting else session.history_state}
               if self._defer_history else {}),
            **({"reference_selections": self._reference_statuses(session)} if include_references else {}),
            "pending": operation,
            "queued_review": self._queued_review[0] if self._queued_review else None,
            **(self._separate_review_state(session, view) if self._separate_review else {}),
            "request_id": None if self._job is None else self._job.request_id,
            "accepted": None if self._job is None else self._job.progress.accepted,
            "settled_request": self._settled_request,
            "evaluating": evaluating,
            "progress": self._job.progress.snapshot() if self._job is not None else None,
            "authentication": (
                self._job.authentication.snapshot() if self._job is not None
                else (self._settled_request or {}).get("authentication")
            ),
            "error": error,
            **(self._warnings(session) if self._job is None else {"history_warnings": [], "history_warning": ""}),
            **_persistence_warnings(view.persistence_notices),
            "outline": {
                "state_revision": view.state_revision,
                "retry_requests": self._retry_rows(session.retry_requests()),
                "retry_failures": self._retry_rows(session.retry_failures()),
                "draft_sha256": view.draft_sha256,
                "status": view.status,
                "evaluation_state": view.evaluation_state,
                "evaluated_sha256": view.evaluated_sha256,
                "evaluation": evaluation_display,
                "evaluation_needs_refresh": view.review.evaluation_needs_refresh,
                "item_review": {
                    "changed": list(changed), "current": list(current), "current_todo_id": view.current_todo_id,
                    "results": [
                        {"id": item.id, "message": item.message, "current": list(item.current),
                         "response_metadata": response_metadata_payload(item.response_metadata)
                         if (item.response_metadata is not None or any(row.coverage == "complete" for row in item.items)
                             or item.relationship is not None and item.relationship.coverage == "complete") else None,
                         "current_todo_id": item.current_todo_id,
                         "work_key": item.output_work_key, "completed_task": item.completed_task,
                         "items": [{"scope": row.scope, "coverage": row.coverage, "summary": row.summary,
                                    "source_current": review_sources.get((item.id, row.scope)),
                                    **({"assessments": [asdict(judgment) for judgment in row.assessments]}
                                       if row.assessments else {})}
                                   for row in item.items],
                         "relationship": asdict(item.relationship) if item.relationship is not None else None}
                        for item in view.review.item_review_results
                    ],
                },
                "required_remaining": view.required_remaining,
                "improvement_remaining": view.improvement_remaining,
                "deferred_remaining": view.deferred_remaining,
                "actual_required_unmet": view.actual_required_unmet,
                "section_states": [
                    {**asdict(item), "deferred": view.structure.is_deferred(item.section),
                     "optional_action": view.optional_action(item.section)}
                    for item in view.section_states
                ],
                "scope_labels": _scope_labels(view),
                "assessment": [asdict(item) for item in view.assessment],
                "complete": view.complete,
                "todos": [_todo_payload(todo, todo_statuses[todo.id], view.actions_for_todo(todo.id))
                          for todo in view.todos],
                "current_todo_id": view.current_todo_id,
                "current_section": view.current_section,
                "recommended_todo_id": view.recommended_todo_id,
                "working_context": _working_context_payload(view),
                "recovery": view.recovery,
                "restored_work": view.restored_work,
                "needs_initial_evaluation": view.needs_initial_evaluation and not evaluating,
                "document_sources": [
                    "draft", "original", *(["conversion"] if view.conversion_original is not None else []),
                    *(["recovered", "current"] if view.recovered_text is not None else []),
                ],
                "revision": view.revision,
                "preset": view.preset,
                "blank": view.structure.blank,
                "structured": view.structure.structured,
                "deferred": sorted(view.structure.deferred),
                "sections": [
                    {"key": section.key, "start": section.start, "end": section.end}
                    for section in (*view.structure.sections, *view.structure.targets)
                    if section.start is not None and section.end is not None
                ],
                "preview_open": view.preview_open,
                "can_preview": view.can_preview,
                "writing": view.writing or (operation is not None and operation in _WRITES),
                "evaluating": evaluating,
                "guidance": None if view.guidance is None else {
                    **{name: value for name, value in asdict(view.guidance).items() if name != "review"},
                    "response_metadata": response_metadata_payload(view.guidance.response_metadata)
                    if view.guidance.response_metadata is not None else None,
                },
                "answers": [asdict(answer) for answer in view.answers],
                "default_answer_id": view.default_answer_id,
                "preset_suggestion": asdict(view.preset_suggestion) if view.preset_suggestion is not None else None,
                "switch_suggestion": asdict(view.switch_suggestion) if view.switch_suggestion is not None else None,
                "proposed_edit": asdict(view.proposed_edit) if view.proposed_edit is not None else None,
                "feedback_pending": view.feedback_pending,
                "feedback": asdict(view.feedback) if view.feedback is not None else None,
                "pending_feedback": [asdict(item) for item in view.pending_feedback],
                "auto_guide_retry_todo_id": view.auto_guide_retry_todo_id,
                "proposal_history": [
                    {"edit": asdict(item.edit), "status": item.status, "reason": item.reason,
                     "work_key": item.work_key, "history_record_id": item.history_record_id,
                     **({"historical": True} if item.historical else {})}
                    for item in view.proposal_history
                ],
                "history_refs": [asdict(ref) for ref in view.history_refs],
                "work_paused": view.work_paused,
                "discussion_restored": view.discussion_restored,
                "review_recommendation": view.review_recommendation,
                "recommendation_reason": view.recommendation_reason,
                "has_conversion_original": view.conversion_original is not None,
                "notice": display_notice(view.notice) if view.notice is not None else None,
            },
        }


def _persistence_warnings(notices: tuple[OutlinePersistenceNotice, ...]) -> dict[str, object]:
    return {
        "persistence_notices": [asdict(notice) for notice in notices],
        "review_warning": next((notice.message for notice in notices if notice.area == "saved_review"), None),
        "recovery_warning": " ".join(notice.message for notice in notices if notice.area != "saved_review"),
    }


def _scope_labels(view: OutlineView) -> dict[str, str]:
    # A review can still refer to a renamed or removed record. Label its exact
    # identity even when no current source span or section state exists.
    scopes = {"overall", *view.structure.deferred, *(item.section for item in view.assessment)}
    for todo in view.todos:
        scopes.update((todo.scope, *todo.related_sections))
        for evidence in (todo.evidence, todo.reopen_suggestion.evidence if todo.reopen_suggestion else None):
            if isinstance(evidence, tuple):
                scopes.update(item.section for item in evidence)
    scopes.update(view.review.changed_items)
    for result in view.review.item_review_results:
        scopes.update(item.scope for item in result.items)
        scopes.update(result.current)
    if view.current_section:
        scopes.add(view.current_section)
    if view.guidance and view.guidance.focus:
        scopes.add(view.guidance.focus.section)
    if view.proposed_edit and view.proposed_edit.section:
        scopes.add(view.proposed_edit.section)
    labels = {key: scope_label(key, structured=view.structure.structured or "/" in key) for key in sorted(scopes)}
    labels.update({item.section: item.label for item in view.section_states if item.label})
    return labels


def _working_context_payload(view: OutlineView) -> dict[str, object]:
    context = asdict(view.working_context)
    for idea in context["ideas"]:
        for version in (idea, *idea["history"]):
            version["display_author_evidence"] = idea_author_evidence(version["author_evidence"], idea["id"])
    return context


def _todo_payload(todo: OutlineTodo, status: OutlineTodoStatus, actions: tuple[str, ...]) -> dict[str, object]:
    return {**asdict(todo), "status": status, "actions": actions}


def _document(view: OutlineView, source: str) -> dict[str, object]:
    if source == "draft":
        buffer = view.text
    elif source == "original":
        buffer = view.original
    elif source == "recovered" and view.recovered_text is not None:
        buffer = view.recovered_text
    elif source == "current" and view.recovered_text is not None:
        buffer = view.original
    elif source == "conversion" and view.conversion_original is not None:
        buffer = view.conversion_original
    else:
        raise OutlineError("사용 가능한 개요 문서를 선택하세요.")
    result = {"buffer": buffer, "revision": view.revision, "state_revision": view.state_revision}
    if source == "draft":
        result["structured_editor"] = {**asdict(view.editor_projection()), "revision": view.revision,
                                       "state_revision": view.state_revision}
    return result


def _reference_choice(path: object, line_range: object) -> ArtifactReference:
    try:
        span = None
        if line_range is not None:
            if type(line_range) is not dict or line_range.keys() != {"start", "end"}:
                raise ValueError
            span = ArtifactLineRange(line_range["start"], line_range["end"])
        return ArtifactReference(_text(path), span)
    except (TypeError, ValueError):
        raise OutlineError("저장된 참고 자료와 올바른 줄 범위를 선택하세요.") from None


def _reference_choices(value: object) -> tuple[ArtifactReference, ...]:
    if type(value) is not list or len(value) > MAX_REFERENCE_COUNT or any(
        type(row) is not dict or row.keys() != {"path", "line_range"} for row in value
    ):
        raise OutlineError("참고 자료는 최대 16개까지 선택할 수 있습니다.")
    return tuple(_reference_choice(row["path"], row["line_range"]) for row in value)


def _reference_versions(value: object) -> dict[ArtifactReference, str]:
    message = "참고 자료 줄 범위와 저장 버전을 다시 확인하세요."
    if type(value) is not list or len(value) > MAX_REFERENCE_COUNT or any(
        type(row) is not dict or row.keys() != {"path", "line_range", "sha256"} for row in value
    ):
        raise OutlineError(message)
    versions = {}
    for row in value:
        reference = _reference_choice(row["path"], row["line_range"])
        digest = row["sha256"]
        if (reference.line_range is None or reference in versions or type(digest) is not str
                or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest)):
            raise OutlineError(message)
        versions[reference] = digest
    return versions


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise OutlineError("개요 텍스트가 필요합니다.")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _preset(value: object) -> OutlinePreset:
    try:
        return OutlinePreset(_text(value))
    except ValueError:
        raise OutlineError("지원되는 개요 유형을 선택하세요.") from None
