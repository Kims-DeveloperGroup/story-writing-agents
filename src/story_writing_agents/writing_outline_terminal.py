"""Borrow the Terminal for one Overall Outline Help workflow."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import CancelledError, Future
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from threading import Event, Thread
from time import monotonic
from typing import TYPE_CHECKING, Any

from terminal_text_input import TextInput

from .interactive_terminal import MenuTheme
from .writing_artifacts import MAX_REFERENCE_COUNT, ArtifactLineRange, ArtifactReference
from .writing_editor_advice_panel import AdviceBounds, AdvicePanel, paint_advice_panel
from .writing_editor_advice_view import InlineAdvice
from .writing_outline import OutlineError, OutlineGuidance, OutlineHelp, OutlinePreset, OutlineSelectionUnavailable, OutlineView
from .writing_history_presentation import plot_response_payload, warning_text
from .writing_ui_text import display_notice, progress_label, status_label
from .writing_outline_terminal_layout import OutlineFrame, OutlinePicker
from .writing_outline_terminal_review import idea_actions, ordered_todos, section_name, selected_todo, todo_actions
from .writing_outline_terminal_view import RESTORED_OUTLINE_START, OutlinePresentation
from .writing_request_progress import RequestProgress

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorTerminal


_Move = frozenset(("left", "right", "up", "down", "home", "end", "page_up", "page_down", "ctrl_a", "ctrl_e"))
_DOCUMENT_PANES = frozenset(("draft", "original", "conversion", "before", "after", "recovered",
                             "context", "sections", "warnings"))
_ExecutionContext = Callable[[], AbstractContextManager[None]]
_DialogueRows = tuple[dict[str, object], ...]
_HISTORY_PHASE_SECONDS = 0.8
_HISTORY_POLL_SECONDS = 0.1


class _PlotWorker:
    """Own a private event loop for Plot while the Terminal owns input and paint."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._ready = Event()
        self._active: tuple[Future[OutlineView], asyncio.Task[OutlineView]] | None = None

    def submit(self, operation: Callable[[], Coroutine[Any, Any, OutlineView]]) -> Future[OutlineView]:
        if self._thread is None:
            self._thread = Thread(target=self._run, name="story-outline-help")
            self._thread.start()
            self._ready.wait()
        loop = self._loop
        if loop is None:
            raise OutlineError("플롯 개요 도움말을 시작하지 못했습니다.")
        future: Future[OutlineView] = Future()

        def finished(task: asyncio.Task[OutlineView]) -> None:
            self._active = None
            # Publish cancellation only after the domain's finally blocks
            # have released the evaluation/write lease.
            if task.cancelled():
                future.cancel()
            elif (error := task.exception()) is not None:
                future.set_exception(error)
            else:
                future.set_result(task.result())

        def start() -> None:
            task = loop.create_task(operation())
            self._active = future, task
            task.add_done_callback(finished)

        loop.call_soon_threadsafe(start)
        return future

    def interrupt(self, future: Future[OutlineView]) -> None:
        loop = self._loop
        if loop is None:
            return

        def cancel() -> None:
            active = self._active
            if active is not None and active[0] is future and not active[1].cancelling():
                active[1].cancel()

        loop.call_soon_threadsafe(cancel)

    def _run(self) -> None:
        try:
            with asyncio.Runner() as runner:
                loop = self._loop = runner.get_loop()
                self._ready.set()
                loop.run_forever()
        finally:
            self._ready.set()

    def close(self) -> None:
        if self._thread is not None:
            if self._loop is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join()


@dataclass(frozen=True, slots=True)
class _Job:
    future: Future[OutlineView]
    action: str
    writing: bool
    evaluating: bool
    progress: RequestProgress
    sent: str | None = None
    answer_count: int = 0
    focus: str | None = None
    proposal_id: str | None = None
    responses: list[tuple[str, OutlineGuidance]] = field(default_factory=list)


def _revisions(view: OutlineView) -> tuple[int, int]:
    return view.revision, view.state_revision


def _expected(view: OutlineView) -> dict[str, int]:
    return {"state_revision": view.state_revision}


class _OutlineReferenceHost:
    """Present the shared selector in the already borrowed Plot surface."""

    def __init__(self, screen: OutlineTerminalSession) -> None:
        self._screen = screen

    def advice_bounds(self) -> AdviceBounds:
        columns, rows = self._screen.host.terminal_size()
        if columns >= 100 and rows >= 20:
            return AdviceBounds(columns - 37, 4, 35, rows - 4)
        return AdviceBounds(1, 0, max(1, columns - 2), rows, compact=True)

    def present_advice(self, panel: AdvicePanel, bounds: AdviceBounds) -> bool:
        if self.advice_bounds() != bounds:
            return False
        host = self._screen.host
        frame = self._screen._paint_frame(self._screen.help.view(), host.terminal_size(), history_phase=0)
        if host.terminal_size() != frame.bounds or self.advice_bounds() != bounds:
            return False
        paint_advice_panel(frame.canvas, panel)
        cursor = None if panel.cursor is None else (bounds.top + panel.cursor[0], bounds.left + panel.cursor[1])
        present = getattr(host, "present_editor_frame", None)
        if callable(present):
            return present(frame.canvas.render(), size=frame.bounds, cursor=cursor)
        host.present(frame.canvas.render())
        return True

    def read_advice_event(self, bounds: AdviceBounds) -> str | None:
        if self.advice_bounds() != bounds:
            return "resize"
        event = self._screen.host.read_event()
        if event is None or not event.startswith("pointer\t"):
            return event
        if self.advice_bounds() != bounds:
            return "resize"
        parts = event.split("\t")
        if len(parts) != 5 or not all(value.isascii() and value.isdigit() for value in parts[2:4]):
            return "idle"
        column, row = int(parts[2]) - bounds.left, int(parts[3]) - bounds.top
        if not (1 <= column <= bounds.width and 1 <= row <= bounds.height):
            return "idle"
        return f"pointer\t{parts[1]}\t{column}\t{row}\t{parts[4]}"

    def suspend_advice(self) -> str:
        return "key\tescape"


def _reference_range_label(reference: ArtifactReference) -> str:
    lines = reference.line_range
    return "전체 저장본" if lines is None else f"{lines.start}–{lines.end}행"


class OutlineTerminalSession:
    """Own responsive guide presentation, focus, and revision-qualified user actions."""

    def __init__(
        self, help_: OutlineHelp, current_buffer: Callable[[], str],
        on_history_warning: Callable[[str], None] | None = None, *,
        transcript: tuple[tuple[str, str], ...] = (),
        history_reader: Callable[[], _DialogueRows] | None = None,
        history_reader_with_preview: Callable[[Callable[[_DialogueRows], None]], _DialogueRows] | None = None,
        defer_history: bool = False,
        reference_inventory: Callable[[], tuple[ArtifactReference, ...]] | None = None,
    ) -> None:
        self.help = help_
        self.current_buffer = current_buffer
        self._on_history_warning = on_history_warning or (lambda _text: None)
        self.history_warning = ""
        view = self.help.view()
        self.tab = "guide" if view.structure.blank else "draft"
        self.document_tab = "draft"
        self.todo_expanded = True
        self.draft = TextInput(view.text)
        self.readers = {"original": TextInput(view.original)}
        self.reply = TextInput(multiline=False)
        self.request_edit = False
        self.picker: OutlinePicker | None = None
        self.previous_edit = view.proposed_edit
        self.previous_status = "이전 제안"
        self.comparison_id: str | None = None
        self.comparison_revision: int | None = None
        self.scroll: dict[str, int] = {}
        self._guide_viewport: tuple[int, int] | None = None
        self._first_response: str | None = None
        self.selected_todo: str | None = None
        self.reveal_todo = True
        self.selected_section: str | None = None
        self.requested_section: str | None = None
        self.caret_requested = False
        self.reveal_section = True
        self.notice: str | None = None
        self.pressed: tuple[tuple[int, int], tuple[int, int], str] | None = None
        self.result: str | None = None
        self.finished = False
        self.worker = _PlotWorker()
        self.job: _Job | None = None
        self._queued_review: tuple[int, _ExecutionContext] | None = None
        self.interrupting = False
        self.last_guidance = view.guidance
        self.transcript: list[tuple[str, str]] = list(transcript)
        self._history_reader = history_reader
        self._history_reader_with_preview = history_reader_with_preview
        self._defer_history = defer_history and history_reader is not None
        self._history_pending = self._defer_history and self.help.history_state == "pending"
        self._history_future: Future[_DialogueRows] | None = None
        self._history_preview: Future[_DialogueRows] | None = None
        self._history_motion_start: float | None = None
        self._history_scrolled = False
        self._history_record_rows: dict[str, int] = {}
        self._history_anchor: tuple[str, int] | None = None
        self._history_problem: str | None = None
        self._initial_evaluation_revision: int | None = None
        self._reference_inventory = reference_inventory
        self._reference_count = None if reference_inventory is None else len(self.help.reference_selections())
        self.dialogue = history_reader() if history_reader is not None and not self._defer_history else ()
        self._live_responses: dict[str, dict[str, object]] = {}
        self._opened = False
        self.suspended = False
        self.host: EditorTerminal
        self.theme: MenuTheme
        if not transcript and not self.dialogue and view.guidance is not None:
            for answer in view.answers:
                self.transcript.append(("나: 저장된 답변", answer.text))
            if view.guidance.response_id is not None and view.guidance.response_metadata is not None:
                self._retain_plot_responses((("guide", view.guidance),))
            else:
                self.transcript.append(("플롯", self._guidance_text(view)))

    @staticmethod
    def _guidance_text(view: OutlineView) -> str:
        guidance = view.guidance
        return "\n".join(filter(None, (guidance.message, guidance.question))) if guidance else ""

    def close(self) -> None:
        self._queued_review = None
        self._initial_evaluation_revision = None
        self._history_pending = False
        self._history_motion_start = None
        self._history_preview = None
        if self._history_future is not None:
            self._history_future.cancel()
            self._history_future = None
        if self.job is not None:
            self.job.progress.close()
        self.worker.close()
        self.help.close()

    def status(self) -> tuple[str, int, bool, str | None, str] | None:
        """Describe an active mutation lock without borrowing a Terminal."""
        self._settle()
        if self.help.closed:
            return None
        view = self.help.view()
        if not self._locked(view):
            return None
        job = self.job
        progress = job.progress.snapshot() if job is not None else None
        return (self._operation_label(view), progress["elapsed_seconds"] if progress else 0,
                self._evaluating(view), progress["activity"] if progress else None,
                progress["reasoning_summary"] if progress else "")

    def _operation_label(self, view: OutlineView) -> str:
        action = self.job.action if self.job is not None else ""
        if self._evaluating(view):
            return "전체 개요 재평가 중" if action == "reevaluate" else "전체 개요 평가 중"
        return {
            "convert": "개요 변환 중", "placement": "답변 추가 중", "edit": "편집 준비 중",
        }.get(action, "플롯 대기 중")

    def _pending_label(self, view: OutlineView) -> str:
        job = self.job
        if job is None:
            return ""
        progress = job.progress.snapshot()
        minutes, seconds = divmod(progress["elapsed_seconds"], 60)
        label = self._operation_label(view)
        if self.interrupting:
            label = "플롯 요청 중단 중…"
        elif job.sent is not None and not job.progress.accepted:
            label = "플롯에 전송 중"
        elif progress["activity"]:
            label = progress_label(progress["activity"])
        elif progress["reasoning_observed"]:
            label = "추론 확인됨"
        elif self._evaluating(view):
            label = "개요 평가 중"
        return f"{label} (경과 {minutes}:{seconds:02d})"

    def _motion_step(self) -> int | None:
        preference = getattr(self.host, "reduced_motion", None)
        return None if callable(preference) and preference() is not False else int(monotonic() * 5)

    def _restoration_phase(self, view: OutlineView, bounds: tuple[int, int]) -> int:
        columns, rows = bounds
        visible = (columns >= 34 and rows >= 9 and (self.tab == "guide" or columns >= 100 and rows >= 20))
        if not self._history_pending or self.picker is not None or view.recovery == "conflict" or not visible:
            self._history_motion_start = None
            return 0
        preference = getattr(self.host, "reduced_motion", None)
        if callable(preference) and preference() is not False:
            self._history_motion_start = None
            return 0
        now = monotonic()
        if self._history_motion_start is None:
            self._history_motion_start = now
        return int((now - self._history_motion_start) / _HISTORY_PHASE_SECONDS) % 3

    def _read_event(self, frame: OutlineFrame, history_phase: int) -> str | None:
        read_before = getattr(self.host, "read_event_before", None)
        future = self._history_future
        if future is None or not callable(read_before):
            return self.host.read_event()
        # Poll the worker without rebuilding a same-phase frame on every idle interval.
        preview = self._history_preview
        while not (future.done() or (preview is not None and preview.done())) and (
            self._restoration_phase(frame.view, frame.bounds) == history_phase
        ):
            timeout = _HISTORY_POLL_SECONDS
            if self._history_motion_start is not None:
                elapsed = monotonic() - self._history_motion_start
                timeout = min(timeout, _HISTORY_PHASE_SECONDS - elapsed % _HISTORY_PHASE_SECONDS)
            event = read_before(timeout)
            if event != "idle" or self.host.terminal_size() != frame.bounds:
                return event
        return "idle"

    def _start_history(self) -> None:
        reader = self._history_reader
        if not self._history_pending or reader is None or self._history_future is not None:
            return
        future: Future[_DialogueRows] = Future()
        self._history_future = future
        reader_with_preview = self._history_reader_with_preview
        preview: Future[_DialogueRows] = Future()
        if reader_with_preview is not None:
            self._history_preview = preview

        def read() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(reader() if reader_with_preview is None else reader_with_preview(preview.set_result))
            except BaseException as error:
                future.set_exception(error)

        Thread(target=read, name="story-outline-history", daemon=True).start()

    def _settle_history(self) -> None:
        future = self._history_future
        if future is None:
            return
        if not future.done():
            preview = self._history_preview
            if preview is not None and preview.done():
                self._history_preview = None
                if not self.help.closed:
                    self.dialogue = preview.result()
            return
        self._history_future = None
        self._history_preview = None
        self._history_pending = False
        self._history_motion_start = None
        if self.help.closed:
            return
        try:
            self.dialogue = future.result()
        except (CancelledError, OSError, RuntimeError, ValueError):
            self.dialogue = ()
            self._history_problem = "이전 대화를 불러오지 못했습니다."
        else:
            state = self.help.history_state
            if state == "partial":
                self._history_problem = "이전 대화 일부를 불러오지 못했습니다."
            elif state == "unavailable":
                self._history_problem = "이전 대화를 불러오지 못했습니다."
        # Restoring stored guidance never overrides a position chosen by the reader.
        self.last_guidance = self.help.view().guidance
        if self.dialogue and not self._history_scrolled and self._first_response is None:
            self._first_response = RESTORED_OUTLINE_START

    def _after_first_editable_paint(self, frame: OutlineFrame) -> None:
        view = frame.view
        if self.picker is not None or view.recovery == "conflict" or not frame.panes:
            return
        if self._history_pending:
            self._start_history()
            return
        revision, self._initial_evaluation_revision = self._initial_evaluation_revision, None
        if revision == view.revision and view.needs_initial_evaluation and not view.work_paused:
            self._reevaluate(view, initial=True)

    def run(self, host: EditorTerminal, theme: MenuTheme) -> str | None:
        self.host, self.theme = host, theme
        self.suspended = False
        self.pressed = None
        try:
            if not self._opened:
                self._open(self.help.view())
                self._opened = True
            while not self.finished and not self.suspended:
                self._settle_history()
                self._settle()
                view = self.help.view()
                self._synchronize(view)
                bounds = self.host.terminal_size()
                history_phase = self._restoration_phase(view, bounds)
                frame = self._paint_frame(view, bounds, history_phase)
                if "guide" in frame.line_heights:
                    self._guide_viewport = (frame.line_heights["guide"], frame.line_tails["guide"])
                self._history_record_rows = frame.guide_record_rows
                if any(pane.name == "todo" for pane in frame.panes):
                    self.reveal_todo = False
                if any(pane.name == "sections" for pane in frame.panes):
                    self.reveal_section = False
                present = getattr(self.host, "present_editor_frame", None)
                if callable(present):
                    if not present(frame.canvas.render(), size=frame.bounds, cursor=frame.cursor):
                        self.pressed = None
                        continue
                else:
                    self.host.present(frame.canvas.render())
                if not self._history_pending and frame.line_heights.get("guide", 0):
                    self._history_anchor = None
                if frame.shown_response_start == self._first_response:
                    self._first_response = None
                self._after_first_editable_paint(frame)
                event = self._read_event(frame, history_phase)
                if event in (None, "key\teof"):
                    break
                if self.host.terminal_size() != frame.bounds:
                    self.pressed = None
                    continue
                self._input(event, frame)
        finally:
            if not self.suspended:
                self.close()
        return self.result

    def _paint_frame(self, view: OutlineView, bounds: tuple[int, int], history_phase: int) -> OutlineFrame:
        progress = self.job.progress.snapshot() if self.job else None
        presentation = OutlinePresentation(
            tab=self.tab, document_tab=self.document_tab, todo_expanded=self.todo_expanded,
            draft=self.draft, readers=self.readers, reply=self.reply, request_edit=self.request_edit,
            picker=self.picker, previous_edit=self.previous_edit, previous_status=self.previous_status,
            scroll=self.scroll, selected_todo=self.selected_todo, reveal_todo=self.reveal_todo,
            history_warning=self.history_warning, warnings=self._warnings(view),
            mutable=self._mutable(view), pending=self.job is not None,
            selected_section=self.selected_section, reveal_section=self.reveal_section,
            target_scope=(self.job.focus if self.job and view.structure.structured
                          else self._local_focus(view, include_deferred=True)),
            evaluating=self._evaluating(view), locked=self._locked(view),
            pending_label=self._pending_label(view), operation_label=self._operation_label(view),
            elapsed=progress["elapsed_seconds"] if progress else 0,
            motion_step=self._motion_step(), transcript=tuple(self.transcript),
            dialogue=self._visible_dialogue(), queued_review=self._queued_review is not None,
            comparison_previous=self.comparison_id is not None and self.comparison_revision is None,
            feedback_proposal_id=self.job.proposal_id if self.job else None,
            submitted=self.job.sent if self.job else None,
            accepted=self.job.progress.accepted if self.job else False,
            reasoning_observed=progress["reasoning_observed"] if progress else False,
            activity=progress["activity"] if progress else None,
            reasoning_summary=progress["reasoning_summary"] if progress else "",
            interrupting=self.interrupting, guide_viewport=self._guide_viewport, first_response=self._first_response,
            reference_count=self._reference_count,
            history_pending=self._history_pending, history_phase=history_phase,
            history_problem=self._history_problem,
            history_anchor=self._history_anchor if not self._history_pending else None,
        )
        return presentation.paint(view, bounds, self.theme, self.host.color_enabled())

    def _open(self, view: OutlineView) -> None:
        """Initial evaluation belongs to opening a chosen source, never to painting/editing."""
        if view.recovery == "conflict":
            self._set_pane("recovered")
            return
        try:
            if view.can_preview and not view.preview_open and not view.structure.blank:
                view = self.help.open_preview(view.revision, **_expected(view))
            self._set_pane("draft" if view.preview_open else "guide")
            if self._history_pending:
                self._initial_evaluation_revision = view.revision
            elif view.needs_initial_evaluation and not view.work_paused:
                self._reevaluate(view, initial=True)
        except ValueError as error:
            self.notice = display_notice(str(error))

    def _set_pane(self, pane: str) -> None:
        self.tab = pane
        if pane in _DOCUMENT_PANES:
            self.document_tab = pane
        if pane == "sections":
            self.reveal_section = True
        if pane == "todo":
            self.todo_expanded = True

    def _synchronize(self, view: OutlineView) -> None:
        if view.text != self.draft.text:
            self.draft = TextInput(view.text, min(self.draft.cursor, len(view.text)))
        for name, text in (("original", view.original), ("conversion", view.conversion_original),
                           ("recovered", view.recovered_text)):
            if text is not None and (name not in self.readers or self.readers[name].text != text):
                self.readers[name] = TextInput(text)
        if view.proposed_edit is not None and view.proposed_edit != self.previous_edit:
            self.previous_edit = view.proposed_edit
            self.previous_status = "이전 제안"
        if self.comparison_id is not None and (
            not any(record.id == self.comparison_id for record in view.proposal_history)
            or self.comparison_revision is not None and (
                view.proposed_edit is None or view.proposed_edit.id != self.comparison_id
                or view.revision != self.comparison_revision
            )
        ):
            self.comparison_id = None
            self.comparison_revision = None
            self.readers.pop("before", None)
            self.readers.pop("after", None)
            if self.document_tab in ("before", "after"):
                self.document_tab = "draft"
            if self.tab in ("before", "after"):
                self.tab = "draft"
        if view.guidance != self.last_guidance:
            self.last_guidance = view.guidance
            if not self._history_pending and (
                self._guide_viewport is None or self.scroll.get("guide", 0) >= self._guide_viewport[1]
            ):
                self.scroll["guide"] = 1_000_000
        if self.selected_todo not in {todo.id for todo in view.todos}:
            self.selected_todo = view.current_todo_id or view.recommended_todo_id or (
                view.todos[0].id if view.todos else None
            )
            self.reveal_todo = True
        if view.structure.structured:
            keys = tuple(state.section for state in view.section_states)
            if self.requested_section not in keys:
                self.requested_section = None
            if self.caret_requested and self.tab != "sections":
                key = view.structure.scope_at(self.draft.cursor)
                if key != self.selected_section:
                    self.selected_section = key
                    self.scroll["guide"] = 0
                    self.reveal_section = True
            if self.selected_section not in keys:
                self.selected_section = view.current_section if view.current_section in keys else next(iter(keys), None)
                self.reveal_section = True
        else:
            self.selected_section = None
            self.requested_section = None
            self.caret_requested = False

    def _evaluating(self, view: OutlineView) -> bool:
        return view.evaluating or (self.job is not None and self.job.evaluating)

    def _locked(self, view: OutlineView) -> bool:
        return self._evaluating(view) or view.writing or (self.job is not None and self.job.writing)

    def _mutable(self, view: OutlineView) -> bool:
        return view.recovery != "conflict" and not self._locked(view)

    def _warnings(self, view: OutlineView) -> list[str]:
        messages = []
        locked = self._locked(view)
        for notice in (self.notice, view.notice):
            notice = display_notice(notice or "")
            if notice and notice not in messages and not (locked and notice.startswith("플롯 상태: ")):
                messages.append(notice)
        for item in view.persistence_notices:
            if self._defer_history and item.code in ("history_incomplete", "history_unavailable"):
                continue
            label = {"checkpoint": "임시 작업", "saved_review": "저장된 검토", "recovery": "복구"}[item.area]
            messages.append(f"{label}: {item.message}")
        return messages

    def _input(self, event: str, frame: OutlineFrame) -> None:
        if event == "idle":
            return
        if self._history_pending and event.startswith(("key\t", "text\t", "line\t", "pointer\t")):
            # An active author keeps the draft and reading position when History arrives.
            self._initial_evaluation_revision = None
        pointer = event.startswith("pointer\t")
        target = self._pointer(event, frame) if pointer else frame.keys.get(event)
        if not pointer:
            self.pressed = None
        view = self.help.view()
        if self.job is not None and self.picker is None and (target == "interrupt" or event == "key\tinterrupt"):
            self._interrupt()
            return
        if _revisions(view) != _revisions(frame.view):
            self.pressed = None
            if self.picker is not None:
                self.picker = None
                self.notice = "개요가 변경되었습니다. 동작을 다시 여세요."
                return
            # Background guidance can change review state while the author types.
            # Qualify buffer edits by draft revision and keep the local reply.
            if (pointer or target is not None or view.revision != frame.view.revision
                    or self.tab not in ("draft", "guide")
                    or not (event.startswith(("text\t", "line\t")) or event in _CHANGE_EVENTS)):
                return
        try:
            if target is not None and target.startswith("field:"):
                pane = target.removeprefix("field:")
                if (pane == "draft" and self._locked(view)) or (
                    pane == "guide" and (self._history_pending or self.job is not None or view.work_paused)
                ):
                    return
                if pane != "reason":
                    self._set_pane(pane)
                _, _, column, row, _ = event.split("\t")
                frame.move_caret(pane, int(column), int(row))
                if pane == "draft":
                    self._track_caret(view)
            elif target is not None:
                self._activate(target, view)
            elif pointer:
                return
            elif self.picker is not None:
                self._picker_input(event, view)
            elif event in ("key\tinterrupt", "key\tescape"):
                self._close(view)
            elif event in ("key\ttab", "key\tshift_tab"):
                self._cycle_focus(frame, view, backwards=event == "key\tshift_tab")
            elif self.tab == "guide":
                if event == "key\tenter":
                    self._send(view)
                elif event in ("key\tpage_up", "key\tpage_down"):
                    step = max(1, min(4, frame.line_heights.get("guide", 4)))
                    self._scroll_pane("guide", step if event.endswith("down") else -step)
                elif not self._history_pending and self.job is None and self._mutable(view) and not view.work_paused:
                    _edit_field(self.reply, event, writable=True, multiline=False)
            elif self.tab == "todo":
                if event in ("key\tup", "key\tdown"):
                    self._move_todo(view, 1 if event.endswith("down") else -1)
                elif event == "key\tenter":
                    self._open_todo_actions(view)
                elif event in ("key\tpage_up", "key\tpage_down"):
                    self._scroll_pane("todo", 4 if event.endswith("down") else -4)
            elif self.tab == "sections" and view.structure.structured:
                if event in ("key\tup", "key\tdown"):
                    self._move_section(view, 1 if event.endswith("down") else -1)
                elif event == "key\tenter":
                    self._guide_section(view)
                elif event in ("key\tpage_up", "key\tpage_down"):
                    self._scroll_pane("sections", 4 if event.endswith("down") else -4)
            elif self.tab == "draft":
                self._draft_input(event, view)
            elif self.tab in self.readers:
                _edit_field(self.readers[self.tab], event, writable=False, multiline=True)
            elif event in ("key\tup", "key\tdown", "key\tpage_up", "key\tpage_down"):
                amount = 4 if "page_" in event else 1
                self._scroll_pane(self.tab, amount if event.endswith("down") else -amount)
        except (ValueError, OSError, RuntimeError) as error:
            self.notice = display_notice(str(error))

    def _cycle_focus(self, frame: OutlineFrame, view: OutlineView, *, backwards: bool) -> None:
        if view.recovery == "conflict":
            panes = ["recovered", "original"]
        elif frame.width >= 97 and frame.bounds[1] >= 20:
            panes = (["todo"] if self.todo_expanded else []) + [self.document_tab, "guide"]
        else:
            panes = ["draft", "guide", "todo", "original", "context"]
            if self.tab not in panes:
                panes.insert(0, self.tab)
        index = panes.index(self.tab) if self.tab in panes else 0
        self._set_pane(panes[(index + (-1 if backwards else 1)) % len(panes)])

    def _pointer(self, event: str, frame: OutlineFrame) -> str | None:
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            self.pressed = None
            return None
        _, button, x, y, edge = parts
        if button in {"64", "65"}:
            if self.picker is not None:
                return "picker_scroll:" + ("-1" if button == "64" else "1")
            pane = frame.pane_at(int(x), int(y))
            return f"scroll:{pane}:{-1 if button == '64' else 1}" if pane else None
        target = frame.event_target(int(x), int(y))
        if button == "0" and edge == "M":
            self.pressed = (frame.bounds, _revisions(frame.view), target) if target is not None else None
        elif button == "0" and edge == "m":
            previous, self.pressed = self.pressed, None
            return target if previous == (frame.bounds, _revisions(frame.view), target) else None
        return None


    def _scroll_pane(self, pane: str, amount: int) -> None:
        if pane == "draft" and self._locked(self.help.view()):
            return
        value = self.draft if pane == "draft" else self.readers.get(pane)
        if value is not None:
            value.move(("page_" if abs(amount) > 1 else "") + ("down" if amount > 0 else "up"))
            if pane == self.tab == "draft":
                self.requested_section = None
                self.caret_requested = True
        else:
            offset = self.scroll.get(pane, 0)
            if pane == "guide" and self._history_pending and self._guide_viewport is not None:
                _, tail = self._guide_viewport
                offset = min(offset, tail)
                updated = max(0, min(tail, offset + amount))
                if offset != updated:
                    self._history_scrolled = True
                    self._history_anchor = next((
                        (record_id, updated - start)
                        for record_id, start in reversed(self._history_record_rows.items()) if start <= updated
                    ), None)
                self.scroll[pane] = updated
            else:
                self.scroll[pane] = max(0, offset + amount)

    def _draft_input(self, event: str, view: OutlineView) -> None:
        if self._locked(view):
            return
        writable = self._mutable(view) and view.preview_open
        cursor = self.draft.cursor
        _edit_field(self.draft, event, writable=writable, multiline=True)
        if self.draft.cursor != cursor or self.draft.text != view.text:
            self._track_caret(view)
        if self.draft.text != view.text:
            # Core validates the draft revision. State-only evaluation changes must
            # not reject characters typed into the same document.
            try:
                self.help.edit(view.revision, self.draft.text)
            except ValueError:
                self.draft = TextInput(view.text, min(self.draft.cursor, len(view.text)))
                raise
            self.notice = None

    def _picker_input(self, event: str, view: OutlineView) -> None:
        picker = self.picker
        assert picker is not None
        if event in ("key\tescape", "key\tinterrupt"):
            self.picker = None
        elif picker.reason is not None:
            if event in ("key\tenter", "key\tf9"):
                self._submit_reason(view)
            else:
                _edit_field(picker.reason, event, writable=True, multiline=False)
        elif event in ("key\tup", "key\tdown", "key\tpage_up", "key\tpage_down") and picker.choices:
            step = {"key\tup": -1, "key\tdown": 1, "key\tpage_up": -4, "key\tpage_down": 4}[event]
            picker.focus = max(0, min(len(picker.choices) - 1, picker.focus + step))
        elif event in ("key\tenter", "text\t ") and picker.choices:
            self._choose(view)

    def _move_todo(self, view: OutlineView, direction: int) -> None:
        ids = [todo.id for todo in ordered_todos(view)]
        if ids:
            index = ids.index(self.selected_todo) if self.selected_todo in ids else 0
            self.selected_todo = ids[min(len(ids) - 1, max(0, index + direction))]
            self.reveal_todo = True

    def _track_caret(self, view: OutlineView) -> None:
        if not view.structure.structured:
            return
        self.requested_section = None
        self.caret_requested = True
        if self.draft.text == view.text:
            key = view.structure.scope_at(self.draft.cursor)
            if key != self.selected_section:
                self.selected_section = key
                self.scroll["guide"] = 0
                self.reveal_section = True

    def _select_section(self, key: str, view: OutlineView) -> None:
        if key not in {state.section for state in view.section_states}:
            return
        self.selected_section = key
        self.requested_section = key
        self.caret_requested = False
        self.reveal_section = True
        self.scroll["guide"] = 0

    def _move_section(self, view: OutlineView, direction: int) -> None:
        keys = [state.section for state in view.section_states]
        if keys:
            index = keys.index(self.selected_section) if self.selected_section in keys else 0
            self._select_section(keys[min(len(keys) - 1, max(0, index + direction))], view)

    def _guide_section(self, view: OutlineView) -> None:
        key = self.selected_section
        if key is None:
            return
        self._select_section(key, view)
        target = view.structure.target(key) or view.structure.section(key)
        if target is not None and target.start is not None and not self._locked(view):
            self.draft.cursor = target.start
            self.draft.anchor = None
        self._set_pane("guide")

    def _open_todo_actions(self, view: OutlineView) -> None:
        choices = todo_actions(
            view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None,
        )
        if choices:
            self.picker = OutlinePicker("actions", "할 일 작업", choices, view)

    def _activate(self, target: str, view: OutlineView) -> None:
        if target.startswith("choice:"):
            assert self.picker is not None
            self.picker.focus = int(target.removeprefix("choice:"))
            self._choose(view)
        elif target == "choose":
            self._choose(view)
        elif target == "submit_answers":
            self._place_answers(view)
        elif target == "submit_reason":
            self._submit_reason(view)
        elif target == "close":
            self._close(view)
        elif target == "interrupt":
            self._interrupt()
        elif target == "send":
            self._send(view)
        elif target == "actions":
            self._actions(view)
        elif target == "references":
            self._choose_references(view)
        elif target.startswith("picker_scroll:") and self.picker is not None:
            self.picker.focus = min(max(0, len(self.picker.choices) - 1),
                                    max(0, self.picker.focus + int(target.rsplit(":", 1)[1])))
        elif target.startswith("scroll:"):
            _, pane, amount = target.split(":")
            self._scroll_pane(pane, int(amount))
        elif target.startswith("focus:"):
            self._set_pane(target.removeprefix("focus:"))
        elif target.startswith("section:") and view.structure.structured:
            self._set_pane("sections")
            self._select_section(target.removeprefix("section:"), view)
        elif target.startswith("todo:"):
            self.selected_todo = target.removeprefix("todo:")
            self._set_pane("todo")
            self.reveal_todo = True
        elif target == "toggle_todo":
            if self.todo_expanded:
                self.todo_expanded = False
                self.tab = self.document_tab
            else:
                self._set_pane("todo")
        elif target == "collapse_todo":
            self.todo_expanded = False
            if self.tab == "todo":
                self.tab = self.document_tab
        elif target in _DOCUMENT_PANES or target in ("guide", "todo"):
            if target == "draft" and not view.preview_open and self._mutable(view) and view.can_preview:
                self._open_draft(view)
            else:
                self._set_pane(target)
        else:
            self._choose_action(target, view)

    def _interrupt(self) -> None:
        self._queued_review = None
        job = self.job
        if job is not None and not job.future.done() and not self.interrupting:
            self.interrupting = True
            self.worker.interrupt(job.future)

    def _close(self, view: OutlineView) -> None:
        if self.picker is not None:
            self.picker = None
        elif self.job is not None or self._locked(view):
            self.suspended = True
        else:
            self.help.leave(*_revisions(view))
            self.finished = True

    def _local_focus(self, view: OutlineView, *, include_deferred: bool = False) -> str | None:
        if not view.structure.structured:
            return None
        # A chosen status row can be unwritten or explicitly held. Only
        # default caret-derived work skips inherited deferral.
        if self.requested_section is not None:
            return self.requested_section
        if self.caret_requested and view.preview_open and self.draft.text == view.text:
            key = view.structure.scope_at(self.draft.cursor)
            if key is not None and (include_deferred or not view.structure.is_deferred(key)):
                return key
        return None

    def _focus(self, view: OutlineView, *, include_deferred: bool = False) -> str | None:
        local = self._local_focus(view, include_deferred=include_deferred)
        if local is not None:
            return local
        active = view.structure.scope_at(self.draft.cursor) if view.preview_open and self.tab == "draft" else None
        if active is None:
            active = view.current_section
        if active is None and view.guidance is not None and view.guidance.focus is not None:
            active = view.guidance.focus.section
        return active if active is not None and (include_deferred or not view.structure.is_deferred(active)) else None

    def _deferral_target(self, view: OutlineView) -> str | None:
        key = self._focus(view, include_deferred=True)
        if key in (None, "overall") or not view.structure.is_deferred(key):
            return key
        # Resuming a child cannot remove its parent's explicit hold. Follow
        # the current target hierarchy to the actual stored deferral.
        parents = {state.section: state.parent for state in view.section_states}
        while key is not None and key not in view.structure.deferred:
            key = parents.get(key)
        return key

    def _choose_references(self, view: OutlineView) -> None:
        if self._reference_inventory is None or view.recovery == "conflict":
            return
        read_only = self.job is not None or not self._mutable(view)
        statuses = {item.selection.reference: item.status for item in self.help.reference_selections()}
        original = tuple(statuses)
        self._reference_count = len(original)
        available = () if read_only else self._reference_inventory()
        available_paths = frozenset(reference.path for reference in available)
        selected = original
        reselect: set[ArtifactReference] = set()
        expected_versions: dict[ArtifactReference, str] = {}
        focus = None
        note = ""
        form = InlineAdvice(_OutlineReferenceHost(self), lambda: None, lambda: "")
        state_labels = {"reselect": "재선택 필요", "unavailable": "접근 불가"}
        while True:
            entries = {str(index): reference for index, reference in enumerate(
                dict.fromkeys((*selected, *original, *available))
            )}
            choices = tuple((identity, reference.path) for identity, reference in entries.items())
            marked = frozenset(identity for identity, reference in entries.items() if reference in selected)
            initial = next((identity for identity, reference in entries.items() if reference == focus), None)
            secondary = {}
            compact = {}
            for identity, reference in entries.items():
                condition = state_labels.get(statuses.get(reference))
                scope = ", ".join(filter(None, (condition, _reference_range_label(reference))))
                secondary[identity] = scope
                compact[identity] = f"{scope}: {reference.path.rsplit('/', 1)[-1]}"
            result = form.ranged_references(
                choices, marked, MAX_REFERENCE_COUNT, initial=initial, secondary=secondary, compact_labels=compact,
                range_rows=frozenset(identity for identity, ref in entries.items() if ref.path in available_paths),
                read_only=read_only, note=note,
            )
            if result is None or read_only:
                return
            focus = entries.get(result.focus)
            selected = tuple(reference for identity, reference in entries.items() if identity in result.selected)
            note = ""
            if result.action == "use":
                try:
                    self.help.replace_reference_selections(
                        *_revisions(view), selected,
                        reselect=tuple(reference for reference in selected if reference in reselect),
                        expected_versions={reference: expected_versions[reference]
                                           for reference in selected if reference in expected_versions},
                    )
                except OutlineError as error:
                    self.notice = display_notice(str(error))
                    return
                self._reference_count = len(selected)
                self.notice = None
                return
            if focus is None:
                continue
            metadata = self.help.reference_source_metadata(focus.path)
            if metadata is None:
                note = "저장된 참고 자료에 접근할 수 없습니다."
                continue
            source_sha, line_count = metadata
            adding = result.action == "add_range"
            previous = focus.line_range
            scope = form.reference_scope(
                focus.path, source_sha, line_count,
                current=(previous.start, previous.end) if previous is not None and not adding else None,
                adding=adding,
            )
            if scope is None:
                continue
            start, end = scope
            new = ArtifactReference(focus.path, None if start is None else ArtifactLineRange(start, end))
            retained = tuple(reference for reference in selected if adding or reference != focus)
            updated = tuple(dict.fromkeys((*retained, new)))
            if len(updated) > MAX_REFERENCE_COUNT:
                note = f"참고 자료를 {MAX_REFERENCE_COUNT}개까지 선택할 수 있습니다."
                continue
            if new.line_range is not None:
                expected_versions[new] = source_sha
                if new in original:
                    reselect.add(new)
            statuses[new] = "ready"
            selected, focus = updated, new

    def _actions(self, view: OutlineView) -> None:
        if view.recovery == "conflict":
            choices = (("recovered", "이전 임시 초안 보기"), ("original", "현재 원본 보기"),
                       ("recovery:resume", "이전 초안 재개"), ("recovery:current", "최신 버전으로 시작"),
                       ("recovery:cancel", "취소"))
            self.picker = OutlinePicker("actions", "개요 원본 선택", choices, view)
            return
        choices: list[tuple[str, str]] = []
        can_ask = self.job is None and not self._history_pending and not view.work_paused
        if self.job is not None and not self.interrupting:
            choices.append(("interrupt", "플롯 요청 중단"))
        if self._reference_inventory is not None:
            choices.append(("references", "참고 자료 선택"))
        if self.job is not None and not self.interrupting:
            if not view.work_paused and not self._evaluating(view) and not self.job.writing and self._queued_review is None:
                choices.append(("reevaluate", "현재 작업 후 전체 재평가"))
        if self._queued_review is not None:
            choices.append(("cancel_queued_review", "예약 평가 취소"))
        if self._mutable(view):
            if view.work_paused and self.job is None:
                choices.append(("resume_work", "작업 재개"))
            elif not view.work_paused:
                choices.append(("finish_work", "작업 마치기"))
                if can_ask:
                    choices.append(("confirm_completion", "완료 확인"))
        if view.can_preview and not view.preview_open and self._mutable(view):
            choices.append(("open_draft", "초안 열기"))
        if can_ask and self._mutable(view):
            if view.preview_open and view.answers and view.preset is not None and not view.structure.problems:
                choices.append(("answers", "답변 추가"))
            choices.extend((("ask", "플롯에 질문"), ("reevaluate", "재평가")))
            if view.feedback_pending:
                choices.append(("follow_up", "다시 검토"))
            if view.preview_open:
                choices.append(("request_edit", "편집 요청"))
            if not view.structure.blank and (view.preset is None or view.structure.problems):
                choices.append(("convert", "개요 변환"))
        if self._mutable(view):
            if view.proposed_edit is not None and self.job is None and not view.work_paused:
                choices.extend((("apply_edit", "제안 적용"), ("preview_edit", "변경 전/후 미리보기")))
                if can_ask:
                    choices.append(("discuss", "추가 논의"))
                choices.append(("reject_edit", "제안 거절"))
            if view.switch_suggestion is not None:
                if can_ask:
                    choices.append(("switch", "유형 변경"))
                choices.append(("decline", "현재 유형 유지"))
            if view.structure.blank and view.can_preview:
                choices.append(("preset", "유형 선택"))
            focus = self._deferral_target(view)
            if view.preview_open and view.preset is not None and focus not in (None, "overall"):
                action = "재개" if focus in view.structure.deferred else "보류"
                label = section_name(focus, view) if view.structure.structured else "항목"
                choices.append(("defer", f"{action} {label}"))
            selected_optional = self._focus(view, include_deferred=True)
            optional = view.optional_action(selected_optional) if selected_optional is not None else None
            if optional == "omit_optional":
                choices.append(("omit_optional_scope", "선택적 집필 생략"))
            elif optional == "reopen":
                choices.append(("reopen_optional_scope", "선택적 집필 다시 열기"))
            if view.preview_open:
                choices.append(("apply", "편집기에 적용"))
            if self.tab == "todo":
                choices.extend(todo_actions(
                    view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None,
                ))
        choices.extend((("todo", "항목과 할 일"), ("sections", "항목 상태"),
                        ("context", "작업 맥락"), ("original", "시작 개요")))
        if self.tab == "context" and can_ask:
            choices.append(("correct_context", "플롯으로 맥락 수정"))
        if view.working_context.ideas and self._mutable(view):
            choices.append(("ideas", "아이디어 결정"))
        if view.proposal_history:
            choices.append(("proposals", "작성안 기록"))
        columns, rows = self.host.terminal_size()
        if columns >= 100 and rows >= 20:
            choices.append(("collapse_todo", "할 일 목록 숨기기") if self.todo_expanded else ("todo", "할 일 목록 표시"))
        if view.conversion_original is not None:
            choices.append(("conversion", "변환 전 보기"))
        if self.comparison_id is not None:
            choices.extend((("before", "변경 전 보기"), ("after", "변경 후 보기")))
        if self._warnings(view) or self.history_warning:
            choices.append(("warnings", "경고"))
        if any(item.retryable for item in view.persistence_notices) and not self._locked(view):
            choices.append(("retry", "임시 작업 다시 저장"))
        if self._mutable(view):
            choices.append(("discard", "임시 작업 폐기"))
        self.picker = OutlinePicker("actions", "개요 작업", tuple(choices), view)

    def _choose(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or not picker.choices:
            return
        self._check_picker(picker, view)
        choice = picker.choices[picker.focus][0]
        if picker.kind == "answers":
            if choice in picker.marked:
                picker.marked.remove(choice)
            else:
                picker.marked.add(choice)
            return
        self.picker = None
        if picker.kind == "actions":
            self._activate(choice, view)
        elif picker.kind in ("preset", "convert"):
            preset = OutlinePreset(choice)
            if picker.kind == "preset":
                self.help.open_preview(view.revision, preset, **_expected(view))
                self._set_pane("draft")
            elif self._mutable(view):
                if not view.preview_open:
                    view = self.help.open_preview(view.revision, **_expected(view))
                self._set_pane("draft")
                self._launch("convert", view, lambda: self.help.transform(view.revision, preset, **_expected(view)),
                             writing=True)
        elif picker.kind == "proposal_preset" and choice != "cancel":
            self._accept_proposal(view, preset=OutlinePreset(choice))
        elif picker.kind == "reject_reason":
            if choice == "custom":
                self.picker = OutlinePicker("reject_custom", "제안 거절 사유", (), view,
                                            reason=TextInput(multiline=False), proposal_id=picker.proposal_id)
            elif choice != "cancel":
                self._reject_proposal(view, picker.proposal_id, None if choice == "skip" else choice)
        elif picker.kind == "discussion":
            if choice == "topic":
                self.picker = OutlinePicker("discussion_topic", "추가 논의 주제", (), view,
                                            reason=TextInput(multiline=False), proposal_id=picker.proposal_id)
            elif choice == "start":
                self._discuss(view, picker.proposal_id, None)
        elif picker.kind == "discard" and choice == "discard":
            self.help.discard(view.revision, **_expected(view))
            self.finished = True

    def _check_picker(self, picker: OutlinePicker, view: OutlineView) -> None:
        if _revisions(picker.view) != _revisions(view):
            self.picker = None
            raise OutlineError("개요가 변경되었습니다. 동작을 다시 여세요.")

    def _open_draft(self, view: OutlineView) -> None:
        if view.structure.blank and view.preset is None:
            self._choose_action("preset", view)
        else:
            self.help.open_preview(view.revision, **_expected(view))
            self._set_pane("draft")

    def _choose_action(self, choice: str, view: OutlineView) -> None:
        if self._locked(view) and choice not in (*_DOCUMENT_PANES, "todo", "collapse_todo", "cancel_queued_review",
                                               "proposals") and not choice.startswith(("compare_proposal:", "proposal_record:")):
            return
        if choice.startswith("recovery:"):
            result = self.help.resolve_recovery(*_revisions(view), choice.removeprefix("recovery:"),
                                                self.current_buffer())
            if result is None:
                self.finished = True
            else:
                self.selected_section = self.requested_section = None
                self.caret_requested = False
                self.reveal_section = True
                self._history_pending = self._defer_history and self.help.history_state == "pending"
                self._history_scrolled = False
                self._history_anchor = None
                self._history_record_rows = {}
                self._history_problem = None
                self.dialogue = self._history_reader() if self._history_reader and not self._defer_history else ()
                self._live_responses.clear()
                if self._reference_inventory is not None:
                    self._reference_count = len(self.help.reference_selections())
                self.transcript.clear()
                self.previous_edit = result.proposed_edit
                self._open(result)
        elif choice == "open_draft":
            if self._mutable(view):
                self._open_draft(view)
        elif choice == "answers":
            items = tuple((answer.id, ("적용됨: " if answer.applied else "") + answer.text) for answer in view.answers)
            default = view.default_answer_id
            focus = next((index for index, (identity, _) in enumerate(items) if identity == default), 0)
            self.picker = OutlinePicker("answers", "답변 추가", items, view, focus, {default} if default else set())
        elif choice in ("preset", "convert"):
            items = tuple((preset.value, status_label(preset.value)) for preset in OutlinePreset)
            suggested = view.preset_suggestion.preset if view.preset_suggestion else view.preset
            focus = next((index for index, (identity, _) in enumerate(items) if identity == suggested), 0)
            self.picker = OutlinePicker(choice, "개요 변환" if choice == "convert" else "유형 선택", items, view, focus)
        elif choice == "ask" and not view.work_paused:
            focus = self._focus(view)
            self._set_pane("guide")
            self._launch("guide", view, lambda: self.help.guide(view.revision, focus=focus, **_expected(view)), focus=focus)
        elif choice == "reevaluate" and not view.work_paused:
            self._reevaluate(view)
        elif choice == "cancel_queued_review":
            self._queued_review = None
            self.notice = "예약한 전체 개요 재평가를 취소했습니다."
        elif choice == "finish_work" and not view.work_paused and self._mutable(view):
            self.help.finish_work(*_revisions(view))
            self._interrupt()
            self._set_pane("guide")
            self.notice = "작업을 마쳤습니다. 필요할 때 다시 시작할 수 있습니다."
        elif choice == "resume_work" and view.work_paused and self.job is None:
            asyncio.run(self.help.resume_work(*_revisions(view)))
            self._set_pane("guide")
            self.notice = "작업을 재개했습니다."
        elif choice == "confirm_completion" and self.job is None and not view.work_paused:
            if view.evaluation_state == "current":
                checked = asyncio.run(self.help.confirm_completion(*_revisions(view)))
                self.notice = "완료 상태를 확인했습니다." if checked.complete else "남은 작업 상태를 확인하세요."
            else:
                self._launch("confirm_completion", view, lambda: self.help.confirm_completion(*_revisions(view)))
        elif choice == "proposals":
            choices = tuple((f"proposal_record:{record.id}", f"{record.edit.message} ({record.status})")
                            for record in reversed(view.proposal_history))
            self.picker = OutlinePicker("actions", "작성안 기록", choices, view)
        elif choice.startswith("proposal_record:"):
            identity = choice.removeprefix("proposal_record:")
            if any(record.id == identity for record in view.proposal_history):
                actions = [(f"compare_proposal:{identity}", "미리보기")]
                if self.job is None and not self._history_pending and not view.work_paused:
                    actions.append((f"discuss_proposal:{identity}", "추가 논의"))
                    if any(record.proposal_id == identity for record in view.pending_feedback):
                        actions.append((f"retry_feedback:{identity}", "다시 검토"))
                self.picker = OutlinePicker("actions", "작성안 작업", tuple(actions), view)
        elif choice == "ideas" or choice.startswith("idea:"):
            if choice == "ideas":
                choices = tuple((f"idea:{idea.id}", idea.text) for idea in view.working_context.ideas)
                self.picker = OutlinePicker("actions", "아이디어 선택", choices, view)
            else:
                identity = choice.removeprefix("idea:")
                actions = idea_actions(view, identity)
                if actions:
                    self.picker = OutlinePicker("actions", "아이디어 결정", actions, view)
        elif choice.startswith("idea_decision:") and self._mutable(view):
            _, identity, action = choice.split(":", 2)
            if choice in dict(idea_actions(view, identity)):
                self.picker = OutlinePicker("idea_reason", "아이디어 결정", (), view,
                                            reason=TextInput(multiline=False), idea_id=identity, decision=action)
        elif choice in ("request_edit", "correct_context") and (
            self.job is None and not self._history_pending and not view.work_paused
        ):
            if view.structure.structured and choice == "request_edit":
                self.requested_section = self._focus(view)
                self.caret_requested = False
            if choice == "correct_context":
                self.requested_section = None
                self.caret_requested = False
            self._set_pane("guide")
            self.request_edit = choice == "request_edit"
        elif choice == "discuss" or choice.startswith("discuss_proposal:"):
            if self.job is None and not self._history_pending and not view.work_paused:
                identity = view.proposed_edit.id if choice == "discuss" and view.proposed_edit else choice.removeprefix("discuss_proposal:")
                if any(record.id == identity for record in view.proposal_history):
                    self.picker = OutlinePicker("discussion", "추가 논의", (
                        ("start", "주제 없이 시작"), ("topic", "주제 직접 입력"), ("cancel", "취소"),
                    ), view, proposal_id=identity)
        elif choice == "follow_up":
            self._start_feedback(view)
        elif choice == "apply_edit":
            if self.job is None and self._mutable(view):
                self._accept_proposal(view)
        elif choice == "preview_edit" or choice.startswith("compare_proposal:"):
            identity = view.proposed_edit.id if choice == "preview_edit" and view.proposed_edit else choice.removeprefix("compare_proposal:")
            self._compare_proposal(view, identity)
        elif choice.startswith("retry_feedback:") and self.job is None:
            self._start_feedback(view, choice.removeprefix("retry_feedback:"))
        elif choice == "reject_edit" and self.job is None and view.proposed_edit is not None and not view.work_paused:
            self.picker = OutlinePicker("reject_reason", "제안 거절 사유", (
                ("skip", "사유 없이 거절"),
                ("창작 방향과 다름", "창작 방향과 다름"),
                ("문안 또는 표현 수정 필요", "문안 또는 표현 수정 필요"),
                ("범위·구조가 적절하지 않음", "범위 또는 구조가 적절하지 않음"),
                ("custom", "사유 직접 입력"), ("cancel", "취소"),
            ), view, proposal_id=view.proposed_edit.id)
        elif choice in ("switch", "decline") and view.switch_suggestion is not None:
            suggestion = view.switch_suggestion
            assert suggestion.id is not None
            if choice == "switch":
                self._launch("convert", view, lambda: self.help.transform(
                    view.revision, suggestion.preset, suggestion.id, **_expected(view),
                ), writing=True)
            else:
                self.help.decline_transform(view.revision, suggestion.id, **_expected(view))
        elif choice == "defer":
            focus = self._deferral_target(view)
            if focus not in (None, "overall"):
                held = focus in view.structure.deferred
                self.help.defer(view.revision, focus, not held, **_expected(view))
                name = section_name(focus, view) if view.structure.structured else "항목"
                self.notice = name + (" 재개됨." if held else " 보류됨.")
        elif choice in ("omit_optional_scope", "reopen_optional_scope") and self._mutable(view):
            focus = self._focus(view, include_deferred=True)
            action = "omit_optional" if choice == "omit_optional_scope" else "reopen"
            if focus is not None and view.optional_action(focus) == action:
                self.help.decide_optional(*_revisions(view), focus, action)
                self.notice = ("선택적 집필을 생략했습니다." if action == "omit_optional"
                               else "선택적 집필을 다시 열었습니다.")
        elif choice.startswith("start_recommended:") and self.job is None and not view.work_paused:
            identity = choice.removeprefix("start_recommended:")
            if identity == view.recommended_todo_id and "start" in view.actions_for_todo(identity):
                self.selected_todo = identity
                self.reveal_todo = True
                self._todo_action("todo_start", view)
        elif choice.startswith("todo_"):
            self._todo_action(choice, view)
        elif choice == "retry":
            self.help.retry_checkpoint(*_revisions(view))
        elif choice == "discard":
            self.picker = OutlinePicker("discard", "임시 작업을 폐기할까요?",
                                  (("cancel", "임시 작업 유지"), ("discard", "임시 작업 폐기")), view)
        elif choice == "apply" and view.preview_open and self._mutable(view):
            self.result = self.help.apply_to_editor(view.revision, self.current_buffer(), **_expected(view))
            self.finished = True

    def _compare_proposal(self, view: OutlineView, identity: str) -> None:
        record = next((item for item in view.proposal_history if item.id == identity), None)
        if view.proposed_edit is not None and view.proposed_edit.id == identity:
            before = view.text
            after = self.help.preview_edit(*_revisions(view), identity)
            self.comparison_revision = view.revision
        elif record is not None:
            before = record.edit.original
            after = record.edit.replacement
            self.comparison_revision = None
        else:
            return
        self.comparison_id = identity
        self.readers["before"], self.readers["after"] = TextInput(before), TextInput(after)
        self._set_pane("before")

    def _discuss(self, view: OutlineView, identity: str | None, topic: str | None) -> None:
        if identity is None or view.work_paused or not any(record.id == identity for record in view.proposal_history):
            return
        self._set_pane("guide")
        self.request_edit = False
        self._launch("discuss", view, lambda: self.help.discuss(
            *_revisions(view), topic=topic, proposal_id=identity,
        ), sent=topic)

    def _reject_proposal(self, view: OutlineView, identity: str | None, reason: str | None) -> None:
        if (view.work_paused or self.job is not None or view.proposed_edit is None
                or view.proposed_edit.id != identity):
            return
        rejected = self.help.reject_edit(*_revisions(view), identity, reason=reason)
        self.previous_status = "제안 거절됨"
        self._start_feedback(rejected, identity)
        self.notice = "제안을 거절했습니다. 초안을 유지했습니다."

    def _accept_proposal(self, view: OutlineView, *, preset: OutlinePreset | None = None) -> None:
        proposal = view.proposed_edit
        if proposal is None or view.work_paused:
            return
        if proposal.preset is not None and view.preset != proposal.preset and preset is None:
            self.picker = OutlinePicker("proposal_preset", "제안 유형 선택",
                                  ((proposal.preset.value, f"사용: {status_label(proposal.preset.value)}"),
                                   ("cancel", "취소")), view)
            return
        # Verify source before opening a preview; a chosen preset can advance
        # the draft and requalify this exact proposal.
        self.help.preview_edit(*_revisions(view), proposal.id)
        if not view.preview_open or preset is not None:
            view = self.help.open_preview(view.revision, preset, **_expected(view))
        if view.proposed_edit is None or view.proposed_edit.id != proposal.id:
            raise OutlineError("제안이 변경되었습니다. 새 제안을 요청하세요.")
        applied = self.help.apply_edit(view.revision, proposal.id, **_expected(view))
        self.previous_status = "적용된 제안"
        self.document_tab = "draft"
        self._start_feedback(applied, proposal.id)
        self.notice = "임시 초안에 제안을 적용했습니다."

    def _start_feedback(self, view: OutlineView, proposal_id: str | None = None) -> None:
        if self.job is not None or view.work_paused:
            return
        if proposal_id is None and view.feedback is not None:
            proposal_id = view.feedback.proposal_id
        if proposal_id is not None and any(record.proposal_id == proposal_id for record in view.pending_feedback):
            self._set_pane("guide")
            self._launch("follow_up", view, lambda: self.help.follow_up(
                *_revisions(view), proposal_id=proposal_id,
            ), proposal_id=proposal_id)

    def _todo_action(self, choice: str, view: OutlineView) -> None:
        todo = selected_todo(view, self.selected_todo)
        available = todo_actions(view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None)
        if todo is None or choice not in {target for target, _ in available}:
            return
        action = choice.removeprefix("todo_")
        if action == "start":
            self._set_pane("guide")
            self._launch("todo", view, lambda: self.help.start_todo(*_revisions(view), todo.id), focus=todo.scope)
        else:
            label = dict(available)[choice]
            self.picker = OutlinePicker("reason", f"{label} 할 일", (), view, reason=TextInput(multiline=False),
                                  todo_id=todo.id, decision=action)

    def _submit_reason(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or picker.reason is None:
            return
        self._check_picker(picker, view)
        reason = picker.reason.text.strip() or None
        self.picker = None
        if picker.kind == "reject_custom":
            self._reject_proposal(view, picker.proposal_id, reason)
        elif picker.kind == "discussion_topic":
            self._discuss(view, picker.proposal_id, reason)
        elif picker.kind == "idea_reason" and picker.idea_id and picker.decision:
            self.help.decide_idea(*_revisions(view), picker.idea_id, picker.decision, reason)
            self.notice = None
        elif picker.todo_id and picker.decision:
            self.help.decide_todo(*_revisions(view), picker.todo_id, picker.decision, reason)
            self.notice = None

    def _reevaluate(
        self, view: OutlineView, *, initial: bool = False, execution_context: _ExecutionContext | None = None,
    ) -> None:
        if self.job is not None:
            if not view.work_paused and not self._evaluating(view) and not self.job.writing and self._queued_review is None:
                self._queued_review = view.evaluation_attempt, self.help.capture_plot_execution()
                self.notice = "현재 작업 후 전체 개요를 재평가합니다."
            return
        self._launch("initial" if initial else "reevaluate", view, lambda: self.help.reevaluate(*_revisions(view)),
                     execution_context=execution_context)

    def _send(self, view: OutlineView) -> None:
        text = self.reply.text
        if self._history_pending or self.job is not None or view.work_paused or not text.strip() or not self._mutable(view):
            return
        if self.request_edit:
            focus = self._focus(view) if view.structure.structured else None
            target = {"focus": focus} if focus is not None else {}
            self._launch("edit", view, lambda: self.help.propose_edit(
                view.revision, text, **target, **_expected(view),
            ), sent=text, focus=focus)
        else:
            focus = self._local_focus(view)
            target = {"focus": focus} if focus is not None else {}
            self._launch("guide", view, lambda: self.help.guide(
                view.revision, text, **target, **_expected(view),
            ), sent=text, focus=focus)

    def _place_answers(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or picker.kind != "answers" or not picker.marked or self.job is not None:
            return
        self._check_picker(picker, view)
        selected = tuple(answer.id for answer in picker.view.answers if answer.id in picker.marked)
        self.picker = None
        self._launch("placement", view, lambda: self.help.add_answers(view.revision, selected, **_expected(view)),
                     writing=True)

    def _launch(
        self, action: str, view: OutlineView, operation: Callable[[], Coroutine[Any, Any, OutlineView]], *,
        writing: bool = False, sent: str | None = None, focus: str | None = None, proposal_id: str | None = None,
        execution_context: _ExecutionContext | None = None,
    ) -> None:
        if self._history_pending or self.job is not None or view.work_paused or not self._mutable(view):
            return
        context = self.help.capture_plot_execution() if execution_context is None else execution_context
        self.notice = None
        self.history_warning = ""
        self._on_history_warning("")
        progress = RequestProgress()
        responses: list[tuple[str, OutlineGuidance]] = []

        async def perform() -> OutlineView:
            with context(), progress.observe(), self.help.capture_plot_responses(responses):
                return await operation()

        evaluating = action in ("reevaluate", "initial", "confirm_completion")
        self.interrupting = False
        self.job = _Job(
            self.worker.submit(perform), action, writing, evaluating, progress, sent,
            len(view.answers), focus, proposal_id, responses,
        )
        if view.structure.structured and action in ("guide", "edit", "todo"):
            self.requested_section = None
            self.caret_requested = False
        if sent is not None and action != "discuss":
            self.reply = TextInput(multiline=False)
        self.picker = None
        self.scroll["guide"] = 1_000_000

    def _retain_plot_responses(
        self, responses: tuple[tuple[str, OutlineGuidance], ...] | list[tuple[str, OutlineGuidance]], *,
        sent: str | None = None, accepted: bool = False,
    ) -> None:
        """Keep the authorized body or fresher metadata if passive capture lost it."""
        if not responses:
            return
        recorded = {turn.get("id"): turn for turn in self.dialogue}
        if any(guidance.response_record_id in recorded and recorded[guidance.response_record_id].get("text")
               for _, guidance in responses):
            sent = None
        for phase, guidance in responses:
            if guidance.response_id is None:
                continue
            live = plot_response_payload(phase, guidance)
            exact = recorded.get(guidance.response_record_id)
            if (exact and exact.get("state") == "completed" and exact.get("response") == live["response"]
                    and exact.get("response_metadata") == live["response_metadata"]):
                continue
            if exact is None and sent is not None:
                live.update(text=sent, accepted=accepted)
                sent = None
            self._live_responses[guidance.response_id] = live

    def _visible_dialogue(self) -> tuple[dict[str, object], ...]:
        if not self._live_responses:
            return self.dialogue
        by_record = {item["record_id"]: item for item in self._live_responses.values() if item["record_id"] is not None}
        projected = []
        for recorded in self.dialogue:
            live = by_record.pop(recorded.get("id"), None)
            if live is None:
                projected.append(recorded)
                continue
            payload = dict(recorded)
            current = live["response_metadata"]
            previous = recorded.get("response_metadata")
            if isinstance(current, dict):
                payload["response_metadata"] = {
                    key: previous.get(key, value) if value == "미확인" and isinstance(previous, dict) else value
                    for key, value in current.items()
                }
            payload.update(
                message=live["message"], question=live["question"], response=live["response"],
                response_id=live["response_id"], state="completed",
            )
            projected.append(payload)
        for live in self._live_responses.values():
            record_id = live["record_id"]
            if record_id is None or record_id in by_record:
                projected.append({**live, "id": record_id, "state": "completed"})
        return tuple(projected)

    def _settle(self) -> None:
        job = self.job
        if job is None or not job.future.done():
            return
        self.job = None
        self.interrupting = False
        job.progress.close()
        failed = False
        selection_failed = False
        try:
            job.future.result()
        except (CancelledError, asyncio.CancelledError):
            self.notice = "플롯 요청 중단. 편집 내용을 유지했습니다."
            failed = True
        except OutlineSelectionUnavailable as error:
            self.notice = display_notice(str(error))
            failed = True
            selection_failed = True
        except (ValueError, OSError, RuntimeError) as error:
            self.notice = display_notice(str(error))
            failed = True
        else:
            if job.writing and self.tab == "guide":
                self._set_pane("draft")
            if job.action == "edit":
                self.request_edit = False
        finally:
            take = getattr(self.help, "take_history_warnings", None)
            self.history_warning = warning_text(take()) if callable(take) else ""
            self._on_history_warning(self.history_warning)
        updated_dialogue = self._history_reader() if self._history_reader is not None else ()
        history_advanced = bool(updated_dialogue) and updated_dialogue != self.dialogue
        if updated_dialogue:
            self.dialogue = updated_dialogue
        self._retain_plot_responses(job.responses, sent=job.sent, accepted=job.progress.accepted)
        if job.sent is not None:
            if not history_advanced and not job.responses:
                self.transcript.append(("나: 전송됨" if job.progress.accepted else "나: 미확인", job.sent))
            answer_retained = not self.help.closed and len(self.help.view().answers) > job.answer_count
            if failed and not job.progress.accepted and not answer_retained and (job.action != "discuss" or not self.reply.text):
                # A guide can already have recorded the author's answer even
                # when the provider never confirms receipt. Keep the recorded
                # answer in the transcript without prompting a duplicate.
                self.reply = TextInput(job.sent, multiline=False)
        if failed and not history_advanced:
            self.transcript.append(("플롯: 요청 실패", self.notice or "요청 실패."))
        elif not failed and not history_advanced and not job.responses and not self.help.closed and job.action != "placement":
            guidance = self._guidance_text(self.help.view())
            if guidance:
                self.transcript.append(("플롯", guidance))
        if not failed and job.responses:
            self._first_response = job.responses[-1][1].response_id
        elif self._guide_viewport is None or self.scroll.get("guide", 0) >= self._guide_viewport[1]:
            self.scroll["guide"] = 1_000_000
        queued, self._queued_review = self._queued_review, None
        if queued is not None and not selection_failed and not self.help.closed:
            attempt, execution_context = queued
            view = self.help.view()
            if view.evaluation_attempt == attempt and not view.work_paused:
                self._reevaluate(view, execution_context=execution_context)


_CHANGE_EVENTS = frozenset(f"key\t{key}" for key in ("backspace", "delete", "enter", "ctrl_u", "ctrl_k", "ctrl_w"))


def _edit_field(value: TextInput, event: str, *, writable: bool, multiline: bool) -> None:
    kind, _, argument = event.partition("\t")
    move = argument.removeprefix("shift_")
    if kind == "key" and move in _Move:
        value.move(move, selecting=argument.startswith("shift_"))
    elif writable:
        if kind in {"text", "line"}:
            value.replace_selection(argument if multiline else argument.replace("\r", " ").replace("\n", " "))
        elif kind == "key" and argument in {"backspace", "delete"}:
            value.delete(argument == "backspace")
        elif kind == "key" and argument in {"ctrl_u", "ctrl_k", "ctrl_w"}:
            value.delete_line_part(argument)
        elif kind == "key" and argument == "enter" and multiline:
            value.newline()


def run_outline_help(
    host: EditorTerminal, theme: MenuTheme, help_: OutlineHelp, current_buffer: Callable[[], str], *,
    on_history_warning: Callable[[str], None] | None = None,
) -> str | None:
    """Return an approved replacement through the existing editor buffer owner."""
    screen = OutlineTerminalSession(help_, current_buffer, on_history_warning)
    try:
        return screen.run(host, theme)
    finally:
        screen.close()
