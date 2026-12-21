"""Connect the private WebKit bridge to one attached outline help session."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import asdict
from threading import Lock
from uuid import uuid4

from .writing_commands import AuthoringTarget
from .writing_history_presentation import warning_payload, warning_text
from .writing_outline import (
    OutlineBusy, OutlineError, OutlineHelp, OutlinePersistenceNotice,
    OutlinePreset, OutlineStale, OutlineTodo, OutlineTodoStatus, OutlineView, scope_label,
)
from .writing_request_progress import RequestProgress

OUTLINE_ACTION = "editor-outline"
OUTLINE_ACTION_FIELDS = {"operation", "arguments"}

_OPERATIONS = {
    "start": {"path", "buffer"},
    "view": set(),
    "document": {"source"},
    "guide": {"revision", "answer", "focus"},
    "preview": {"revision", "preset"},
    "edit": {"revision", "buffer"},
    "defer": {"revision", "section", "deferred"},
    "add": {"revision", "answer_ids"},
    "propose": {"revision", "request"},
    "apply-edit": {"revision", "proposal_id"},
    "transform": {"revision", "preset", "proposal_id"},
    "decline": {"revision", "proposal_id"},
    "apply": {"revision", "path", "buffer"},
    "discard": {"revision"},
    "reevaluate": {"revision", "state_revision"},
    "start-todo": {"revision", "state_revision", "todo_id"},
    "decide-todo": {"revision", "state_revision", "todo_id", "action", "reason"},
    "decide-optional": {"revision", "state_revision", "section", "action"},
    "preview-edit": {"revision", "state_revision", "proposal_id"},
    "reject-edit": {"revision", "state_revision", "proposal_id"},
    "resolve-recovery": {"revision", "state_revision", "choice", "buffer"},
    "retry-checkpoint": {"revision", "state_revision"},
    "close": {"revision", "state_revision"},
    "interrupt": {"revision", "state_revision", "request_id"},
}
_WRITES = {"add", "transform"}
_EVALUATIONS = {"guide", "reevaluate", "start-todo"}
_EVALUATION_MESSAGE = "Plot is evaluating the outline. You can continue editing when it finishes."
_WRITE_MESSAGE = "Plot is updating the outline. You can continue editing when it finishes."


class _PlotJob:
    def __init__(
        self, operation: str, worker: ThreadPoolExecutor, run: Callable[[], Awaitable[OutlineView]], *,
        evaluating: bool,
    ) -> None:
        self.operation = operation
        self.evaluating = evaluating
        self.request_id = uuid4().hex
        self.progress = RequestProgress()
        self._guard = Lock()
        self._active: tuple[asyncio.AbstractEventLoop, asyncio.Task[None]] | None = None
        self._retired = False
        self.future: Future[None] = worker.submit(lambda: asyncio.run(self._receive(run)))

    async def _receive(self, run: Callable[[], Awaitable[OutlineView]]) -> None:
        async def work() -> None:
            with self.progress.observe():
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

    def retire(self) -> None:
        with self._guard:
            self._retired = True
            self.progress.close()
            if self._active is not None:
                loop, task = self._active
                loop.call_soon_threadsafe(task.cancel)


class DesktopOutline:
    """Keep provider work off the desktop request loop while serving the draft."""

    def __init__(self, open_help: Callable[..., OutlineHelp]) -> None:
        self._open_help = open_help
        self._help: OutlineHelp | None = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-outline")
        self._job: _PlotJob | None = None
        self._settled_request: dict[str, object] | None = None

    def close(self) -> None:
        if self._help is not None:
            self._help.close()
            self._help = None
        self._retire_job()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def dispatch(self, data: dict[str, object]) -> dict[str, object]:
        action, args = data["operation"], data["arguments"]
        if not isinstance(action, str) or action not in _OPERATIONS or not isinstance(args, dict):
            raise OutlineError("Unknown outline action or invalid fields.")
        required = _OPERATIONS[action]
        optional = {"state_revision"} if "revision" in required else set()
        if action == "propose":
            optional.add("focus")
        if not required <= args.keys() <= required | optional:
            raise OutlineError("Unknown outline action or invalid fields.")
        if action == "start":
            if self._job is not None or (self._help is not None and not self._help.closed):
                raise OutlineBusy("An outline help session is already open. Return to its current view.")
            self._help = self._open_help(_text(args["buffer"]), path=_text(args["path"]))
            self._settled_request = None
            return self._state(self._help)
        help_session = self._help
        if help_session is None:
            raise OutlineError("Open outline help first.")

        error = self._finished_error() if action == "view" else None
        if action == "document":
            return _document(help_session.view(), _text(args["source"]))
        if action == "view":
            return self._state(help_session, error)

        revision = args["revision"]
        if type(revision) is not int:
            raise OutlineError("Choose a current outline revision.")
        state_revision = args.get("state_revision")
        if "state_revision" in args and type(state_revision) is not int:
            raise OutlineError("Choose a current outline state revision.")
        expected = {} if state_revision is None else {"state_revision": state_revision}
        if action == "interrupt":
            return self._interrupt(help_session, revision, state_revision, _text(args["request_id"]))

        # Claim the editor mutation boundary synchronously at launch. The
        # worker's own lease then protects the domain until cleanup completes.
        job = self._job
        if job is not None and action != "preview-edit":
            if job.evaluating or help_session.view().evaluating:
                raise OutlineBusy(_EVALUATION_MESSAGE)
            if job.operation in _WRITES:
                raise OutlineBusy(_WRITE_MESSAGE)
        match action:
            case "guide":
                self._launch(action, lambda: help_session.guide(
                    revision, _optional_text(args["answer"]), focus=_optional_text(args["focus"]), **expected,
                ))
            case "preview":
                help_session.open_preview(revision, _preset(args["preset"]) if args["preset"] is not None else None, **expected)
            case "edit":
                help_session.edit(revision, _text(args["buffer"]), **expected)
            case "defer":
                help_session.defer(revision, _text(args["section"]), args["deferred"], **expected)
            case "add":
                ids = args["answer_ids"]
                if not isinstance(ids, list) or any(not isinstance(id_, str) for id_ in ids):
                    raise OutlineError("Choose one or more outline answers.")
                self._launch(action, lambda: help_session.add_answers(revision, tuple(ids), **expected))
            case "propose":
                focus = _optional_text(args.get("focus"))
                target = {"focus": focus} if focus is not None else {}
                self._launch(action, lambda: help_session.propose_edit(
                    revision, _text(args["request"]), **target, **expected,
                ), evaluating=help_session.view().structure.structured)
            case "apply-edit":
                help_session.apply_edit(revision, _text(args["proposal_id"]), **expected)
            case "transform":
                preset = _preset(args["preset"])
                proposal = _optional_text(args["proposal_id"])
                self._launch(action, lambda: help_session.transform(revision, preset, proposal, **expected))
            case "decline":
                help_session.decline_transform(revision, _text(args["proposal_id"]), **expected)
            case "apply":
                if args["path"] != AuthoringTarget.GLOBAL_OUTLINE.value:
                    raise OutlineError("Return to the overall outline before applying the draft.")
                buffer = help_session.apply_to_editor(revision, _text(args["buffer"]), **expected)
                self._help = None
                self._retire_job()
                return {"buffer": buffer, **self._warnings(help_session)}
            case "reevaluate":
                self._launch(action, lambda: help_session.reevaluate(revision, state_revision))
            case "start-todo":
                self._launch(action, lambda: help_session.start_todo(revision, state_revision, _text(args["todo_id"])))
            case "decide-todo":
                help_session.decide_todo(revision, state_revision, _text(args["todo_id"]),
                                         _text(args["action"]), _optional_text(args["reason"]))
            case "decide-optional":
                help_session.decide_optional(revision, state_revision, _text(args["section"]), _text(args["action"]))
            case "preview-edit":
                proposal_id = _text(args["proposal_id"])
                buffer = help_session.preview_edit(revision, state_revision, proposal_id)
                return {"buffer": buffer, "revision": revision, "state_revision": state_revision,
                        "proposal_id": proposal_id}
            case "reject-edit":
                help_session.reject_edit(revision, state_revision, _text(args["proposal_id"]))
            case "resolve-recovery":
                help_session.resolve_recovery(revision, state_revision, _text(args["choice"]), _text(args["buffer"]))
                if help_session.closed:
                    self._help = None
                    self._retire_job()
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
                return self._warnings(help_session)
        return self._state(help_session)

    def _launch(
        self, operation: str, run: Callable[[], Awaitable[OutlineView]], *, evaluating: bool = False,
    ) -> None:
        if self._job is not None:
            raise OutlineBusy("Wait for the current Plot request before starting another.")

        self._job = _PlotJob(operation, self._worker, run, evaluating=evaluating or operation in _EVALUATIONS)
        self._settled_request = None

    def _interrupt(
        self, session: OutlineHelp, revision: int, state_revision: int, request_id: str,
    ) -> dict[str, object]:
        view = session.view()
        if view.revision != revision or view.state_revision != state_revision:
            raise OutlineStale("The current outline has changed. Reopen the current draft.")
        job = self._job
        if job is None or job.request_id != request_id:
            raise OutlineStale("This Plot request is no longer pending.")
        job.retire()
        try:
            job.future.result()
        except (asyncio.CancelledError, CancelledError, OutlineError, OSError, RuntimeError):
            # _finished_error projects the actual terminal outcome.
            pass
        return self._state(session, self._finished_error())

    def _retire_job(self) -> None:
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

    def _finished_error(self) -> str | None:
        if self._job is None or not self._job.future.done():
            return None
        job = self._job
        self._job = None
        job.progress.close()
        error_text = None
        try:
            job.future.result()
        except (asyncio.CancelledError, CancelledError):
            error_text = "Plot request interrupted."
        except (OutlineError, OSError, RuntimeError) as error:
            error_text = str(error)
        self._settled_request = {
            "request_id": job.request_id,
            "operation": job.operation,
            "accepted": job.progress.accepted,
            "progress": job.progress.snapshot(),
            "error": error_text,
        }
        return error_text

    @staticmethod
    def _warnings(session: OutlineHelp) -> dict[str, object]:
        warnings = session.take_history_warnings()
        return {"history_warnings": warning_payload(warnings), "history_warning": warning_text(warnings),
                **_persistence_warnings(session.persistence_notices())}

    def _state(self, session: OutlineHelp, error: str | None = None) -> dict[str, object]:
        view = session.view()
        todo_statuses = dict(view.todo_statuses)
        operation = None if self._job is None else self._job.operation
        evaluating = view.evaluating or (self._job is not None and self._job.evaluating)
        return {
            "history_group_id": session.history_group_id,
            "pending": operation,
            "request_id": None if self._job is None else self._job.request_id,
            "accepted": None if self._job is None else self._job.progress.accepted,
            "settled_request": self._settled_request,
            "evaluating": evaluating,
            "progress": self._job.progress.snapshot() if self._job is not None else None,
            "error": error,
            **(self._warnings(session) if self._job is None else {"history_warnings": [], "history_warning": ""}),
            **_persistence_warnings(view.persistence_notices),
            "outline": {
                "state_revision": view.state_revision,
                "draft_sha256": view.draft_sha256,
                "status": view.status,
                "evaluation_state": view.evaluation_state,
                "evaluated_sha256": view.evaluated_sha256,
                "evaluation": None if view.review.evaluation is None else asdict(view.review.evaluation),
                "evaluation_needs_refresh": view.review.evaluation_needs_refresh,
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
                "working_context": asdict(view.working_context),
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
                "guidance": asdict(view.guidance) if view.guidance is not None else None,
                "answers": [asdict(answer) for answer in view.answers],
                "default_answer_id": view.default_answer_id,
                "preset_suggestion": asdict(view.preset_suggestion) if view.preset_suggestion is not None else None,
                "switch_suggestion": asdict(view.switch_suggestion) if view.switch_suggestion is not None else None,
                "proposed_edit": asdict(view.proposed_edit) if view.proposed_edit is not None else None,
                "has_conversion_original": view.conversion_original is not None,
                "notice": view.notice,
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
    if view.current_section:
        scopes.add(view.current_section)
    if view.guidance and view.guidance.focus:
        scopes.add(view.guidance.focus.section)
    if view.proposed_edit and view.proposed_edit.section:
        scopes.add(view.proposed_edit.section)
    labels = {key: scope_label(key, structured=view.structure.structured or "/" in key) for key in sorted(scopes)}
    labels.update({item.section: item.label for item in view.section_states if item.label})
    return labels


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
        raise OutlineError("Choose an available outline document.")
    return {"buffer": buffer, "revision": view.revision, "state_revision": view.state_revision}


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise OutlineError("Expected outline text.")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _preset(value: object) -> OutlinePreset:
    try:
        return OutlinePreset(_text(value))
    except ValueError:
        raise OutlineError("Choose a supported outline preset.") from None
