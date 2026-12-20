"""Borrow the Terminal for one Overall Outline Help workflow."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import CancelledError, Future
from dataclasses import dataclass
from threading import Event, Thread
from time import monotonic
from typing import TYPE_CHECKING, Any

from terminal_text_input import TextInput

from .interactive_terminal import MenuTheme
from .writing_outline import OutlineError, OutlineHelp, OutlinePreset, OutlineView
from .writing_history_presentation import warning_text
from .writing_outline_terminal_layout import OutlineFrame, OutlinePicker
from .writing_outline_terminal_review import ordered_todos, selected_todo, todo_actions
from .writing_outline_terminal_view import OutlinePresentation
from .writing_request_progress import RequestProgress

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorTerminal


_Move = frozenset(("left", "right", "up", "down", "home", "end", "page_up", "page_down", "ctrl_a", "ctrl_e"))
_DOCUMENT_PANES = frozenset(("draft", "original", "conversion", "before", "after", "recovered",
                             "context", "sections", "warnings"))


class _PlotWorker:
    """Own a private event loop for Plot while the Terminal owns input and paint."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._ready = Event()

    def submit(self, operation: Callable[[], Coroutine[Any, Any, OutlineView]]) -> Future[OutlineView]:
        if self._thread is None:
            self._thread = Thread(target=self._run, name="story-outline-help")
            self._thread.start()
            self._ready.wait()
        if self._loop is None:
            raise OutlineError("Plot outline help could not start.")
        return asyncio.run_coroutine_threadsafe(operation(), self._loop)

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
    revision: int
    writing: bool
    progress: RequestProgress
    sent: str | None = None
    answer_count: int = 0


def _revisions(view: OutlineView) -> tuple[int, int]:
    return view.revision, view.state_revision


def _expected(view: OutlineView) -> dict[str, int]:
    return {"state_revision": view.state_revision}


class OutlineTerminalSession:
    """Own responsive guide presentation, focus, and revision-qualified user actions."""

    def __init__(
        self, help_: OutlineHelp, current_buffer: Callable[[], str],
        on_history_warning: Callable[[str], None] | None = None, *,
        transcript: tuple[tuple[str, str], ...] = (),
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
        self.previous_status = "Previous suggestion"
        self.comparison_id: str | None = None
        self.comparison_revision: int | None = None
        self.scroll: dict[str, int] = {}
        self.selected_todo: str | None = None
        self.reveal_todo = True
        self.notice: str | None = None
        self.pressed: tuple[tuple[int, int], tuple[int, int], str] | None = None
        self.result: str | None = None
        self.finished = False
        self.worker = _PlotWorker()
        self.job: _Job | None = None
        self.last_guidance = view.guidance
        self.transcript: list[tuple[str, str]] = list(transcript)
        self._opened = False
        self.suspended = False
        self.host: EditorTerminal
        self.theme: MenuTheme
        if not transcript and view.guidance is not None:
            for answer in view.answers:
                self.transcript.append(("You · Sent", answer.text))
            self.transcript.append(("Plot", self._guidance_text(view)))

    @staticmethod
    def _guidance_text(view: OutlineView) -> str:
        guidance = view.guidance
        return "\n".join(filter(None, (guidance.message, guidance.question))) if guidance else ""

    def close(self) -> None:
        if self.job is not None:
            self.job.progress.close()
        self.worker.close()
        self.help.close()

    def status(self) -> tuple[str, int, bool] | None:
        """Describe an active mutation lock without borrowing a Terminal."""
        self._settle()
        if self.help.closed:
            return None
        view = self.help.view()
        if not self._locked(view):
            return None
        job = self.job
        elapsed = job.progress.snapshot()["elapsed_seconds"] if job is not None else 0
        return (self._operation_label(view), elapsed, self._evaluating(view))

    def _operation_label(self, view: OutlineView) -> str:
        action = self.job.action if self.job is not None else ""
        if self._evaluating(view):
            return "Reevaluating overall outline" if action == "reevaluate" else "Evaluating overall outline"
        return {
            "convert": "Converting outline", "placement": "Adding answers", "edit": "Preparing an edit",
        }.get(action, "Waiting for Plot")

    def _pending_label(self, view: OutlineView) -> str:
        job = self.job
        if job is None:
            return ""
        progress = job.progress.snapshot()
        minutes, seconds = divmod(progress["elapsed_seconds"], 60)
        label = self._operation_label(view)
        if job.sent is not None and not job.progress.accepted:
            label = "Sending to Plot"
        elif progress["reasoning_observed"]:
            label = "Reasoning observed"
        elif self._evaluating(view):
            label = "Evaluating outline"
        return f"{minutes}:{seconds:02d} · {label}"

    def _motion_step(self) -> int | None:
        preference = getattr(self.host, "reduced_motion", None)
        return None if callable(preference) and preference() is not False else int(monotonic() * 5)

    def run(self, host: EditorTerminal, theme: MenuTheme) -> str | None:
        self.host, self.theme = host, theme
        self.suspended = False
        self.pressed = None
        try:
            if not self._opened:
                self._open(self.help.view())
                self._opened = True
            while not self.finished and not self.suspended:
                self._settle()
                view = self.help.view()
                self._synchronize(view)
                progress = self.job.progress.snapshot() if self.job else None
                presentation = OutlinePresentation(
                    tab=self.tab, document_tab=self.document_tab, todo_expanded=self.todo_expanded,
                    draft=self.draft, readers=self.readers, reply=self.reply, request_edit=self.request_edit,
                    picker=self.picker, previous_edit=self.previous_edit, previous_status=self.previous_status,
                    scroll=self.scroll, selected_todo=self.selected_todo, reveal_todo=self.reveal_todo,
                    history_warning=self.history_warning, warnings=self._warnings(view),
                    mutable=self._mutable(view), pending=self.job is not None,
                    evaluating=self._evaluating(view), locked=self._locked(view),
                    pending_label=self._pending_label(view), operation_label=self._operation_label(view),
                    elapsed=progress["elapsed_seconds"] if progress else 0,
                    motion_step=self._motion_step(), transcript=tuple(self.transcript),
                    submitted=self.job.sent if self.job else None,
                    accepted=self.job.progress.accepted if self.job else False,
                    reasoning_observed=progress["reasoning_observed"] if progress else False,
                )
                frame = presentation.paint(view, self.host.terminal_size(), self.theme, self.host.color_enabled())
                if any(pane.name == "todo" for pane in frame.panes):
                    self.reveal_todo = False
                present = getattr(self.host, "present_editor_frame", None)
                if callable(present):
                    if not present(frame.canvas.render(), size=frame.bounds, cursor=frame.cursor):
                        self.pressed = None
                        continue
                else:
                    self.host.present(frame.canvas.render())
                event = self.host.read_event()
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

    def _open(self, view: OutlineView) -> None:
        """Initial evaluation belongs to opening a chosen source, never to painting/editing."""
        if view.recovery == "conflict":
            self._set_pane("recovered")
            return
        try:
            if view.can_preview and not view.preview_open and not view.structure.blank:
                view = self.help.open_preview(view.revision, **_expected(view))
            self._set_pane("draft" if view.preview_open else "guide")
            if view.needs_initial_evaluation:
                self._reevaluate(view, initial=True)
        except ValueError as error:
            self.notice = str(error)

    def _set_pane(self, pane: str) -> None:
        self.tab = pane
        if pane in _DOCUMENT_PANES:
            self.document_tab = pane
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
            self.previous_status = "Previous suggestion"
        if self.comparison_id is not None and (
            view.proposed_edit is None or view.proposed_edit.id != self.comparison_id
            or view.revision != self.comparison_revision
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
            self.scroll["guide"] = 1_000_000
        if self.selected_todo not in {todo.id for todo in view.todos}:
            self.selected_todo = view.current_todo_id or view.recommended_todo_id or (
                view.todos[0].id if view.todos else None
            )
            self.reveal_todo = True

    def _evaluating(self, view: OutlineView) -> bool:
        return view.evaluating or (self.job is not None and self.job.action in {"guide", "reevaluate", "initial", "todo"})

    def _locked(self, view: OutlineView) -> bool:
        return self._evaluating(view) or view.writing or (self.job is not None and self.job.writing)

    def _mutable(self, view: OutlineView) -> bool:
        return view.recovery != "conflict" and not self._locked(view)

    def _warnings(self, view: OutlineView) -> list[str]:
        messages = []
        locked = self._locked(view)
        for notice in (self.notice, view.notice):
            if notice and notice not in messages and not (locked and notice.startswith("Plot is ")):
                messages.append(notice)
        for item in view.persistence_notices:
            label = {"checkpoint": "Temporary work", "saved_review": "Saved review", "recovery": "Recovery"}[item.area]
            messages.append(f"{label}: {item.message}")
        return messages

    def _input(self, event: str, frame: OutlineFrame) -> None:
        if event == "idle":
            return
        pointer = event.startswith("pointer\t")
        target = self._pointer(event, frame) if pointer else frame.keys.get(event)
        if not pointer:
            self.pressed = None
        view = self.help.view()
        if _revisions(view) != _revisions(frame.view):
            self.pressed = None
            if self.picker is not None:
                self.picker = None
                self.notice = "The outline changed. Open the action again."
                return
            # Background guidance can change review state while the author types.
            # Qualify buffer edits by draft revision and keep the local reply.
            if (pointer or target is not None or view.revision != frame.view.revision
                    or self.tab not in ("draft", "guide")
                    or not (event.startswith(("text\t", "line\t")) or event in _CHANGE_EVENTS)):
                return
        try:
            if event == "key\tinterrupt" and self.job is not None:
                self._interrupt()
                return
            if target is not None and target.startswith("field:"):
                pane = target.removeprefix("field:")
                if (pane == "draft" and self._locked(view)) or (pane == "guide" and self.job is not None):
                    return
                if pane != "reason":
                    self._set_pane(pane)
                _, _, column, row, _ = event.split("\t")
                frame.move_caret(pane, int(column), int(row))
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
                elif self.job is None:
                    _edit_field(self.reply, event, writable=view.recovery != "conflict", multiline=False)
            elif self.tab == "todo":
                if event in ("key\tup", "key\tdown"):
                    self._move_todo(view, 1 if event.endswith("down") else -1)
                elif event == "key\tenter":
                    self._open_todo_actions(view)
                elif event in ("key\tpage_up", "key\tpage_down"):
                    self._scroll_pane("todo", 4 if event.endswith("down") else -4)
            elif self.tab == "draft":
                self._draft_input(event, view)
            elif self.tab in self.readers:
                _edit_field(self.readers[self.tab], event, writable=False, multiline=True)
            elif event in ("key\tup", "key\tdown", "key\tpage_up", "key\tpage_down"):
                amount = 4 if "page_" in event else 1
                self._scroll_pane(self.tab, amount if event.endswith("down") else -amount)
        except (ValueError, OSError, RuntimeError) as error:
            self.notice = str(error)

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
        else:
            self.scroll[pane] = max(0, self.scroll.get(pane, 0) + amount)

    def _draft_input(self, event: str, view: OutlineView) -> None:
        if self._locked(view):
            return
        writable = self._mutable(view) and view.preview_open
        _edit_field(self.draft, event, writable=writable, multiline=True)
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

    def _open_todo_actions(self, view: OutlineView) -> None:
        choices = todo_actions(
            view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None,
        )
        if choices:
            self.picker = OutlinePicker("actions", "TODO actions", choices, view)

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
        elif target == "send":
            self._send(view)
        elif target == "actions":
            self._actions(view)
        elif target.startswith("picker_scroll:") and self.picker is not None:
            self.picker.focus = min(max(0, len(self.picker.choices) - 1),
                                    max(0, self.picker.focus + int(target.rsplit(":", 1)[1])))
        elif target.startswith("scroll:"):
            _, pane, amount = target.split(":")
            self._scroll_pane(pane, int(amount))
        elif target.startswith("focus:"):
            self._set_pane(target.removeprefix("focus:"))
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

    def _close(self, view: OutlineView) -> None:
        if self.picker is not None:
            self.picker = None
        elif self.job is not None or self._locked(view):
            self.suspended = True
        else:
            self.help.leave(*_revisions(view))
            self.finished = True

    def _focus(self, view: OutlineView, *, include_deferred: bool = False) -> str | None:
        active = None
        if view.preview_open and self.tab == "draft":
            position = self.draft.cursor
            active = next((
                section.key for section in view.structure.sections
                if section.start <= position < section.end or position == len(view.text) == section.end
            ), None)
        if active is None:
            active = view.current_section
        if active is None and view.guidance is not None and view.guidance.focus is not None:
            active = view.guidance.focus.section
        return active if include_deferred or active not in view.structure.deferred else None

    def _actions(self, view: OutlineView) -> None:
        if view.recovery == "conflict":
            choices = (("recovered", "View previous temporary draft"), ("original", "View current original"),
                       ("recovery:resume", "Resume previous draft"), ("recovery:current", "Start latest"),
                       ("recovery:cancel", "Cancel"))
            self.picker = OutlinePicker("actions", "Choose outline source", choices, view)
            return
        choices: list[tuple[str, str]] = []
        if view.can_preview and not view.preview_open and self._mutable(view):
            choices.append(("open_draft", "Open draft"))
        if self.job is None and self._mutable(view):
            if view.preview_open and view.answers and view.preset is not None and not view.structure.problems:
                choices.append(("answers", "Add answers"))
            choices.extend((("ask", "Ask Plot"), ("reevaluate", "Reevaluate")))
            if view.preview_open:
                choices.append(("request_edit", "Request edit"))
            if not view.structure.blank and (view.preset is None or view.structure.problems):
                choices.append(("convert", "Convert outline"))
        if self._mutable(view):
            if view.proposed_edit is not None:
                choices.extend((("apply_edit", "Apply suggestion"), ("preview_edit", "Preview Before/After"),
                                ("discuss", "Discuss further"), ("reject_edit", "Reject suggestion")))
            if view.switch_suggestion is not None:
                if self.job is None:
                    choices.append(("switch", "Change preset"))
                choices.append(("decline", "Keep current preset"))
            if view.structure.blank and view.can_preview:
                choices.append(("preset", "Choose preset"))
            focus = self._focus(view, include_deferred=True)
            if view.preview_open and view.preset is not None and focus not in (None, "overall"):
                choices.append(("defer", "Resume section" if focus in view.structure.deferred else "Defer section"))
            if view.preview_open:
                choices.append(("apply", "Apply to editor"))
            if self.tab == "todo":
                choices.extend(todo_actions(
                    view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None,
                ))
        choices.extend((("todo", "Items and TODOs"), ("sections", "Section status"),
                        ("context", "Working context"), ("original", "Starting outline")))
        if self.tab == "context" and self.job is None:
            choices.append(("correct_context", "Correct context with Plot"))
        columns, rows = self.host.terminal_size()
        if columns >= 100 and rows >= 20:
            choices.append(("collapse_todo", "Hide TODO rail") if self.todo_expanded else ("todo", "Show TODO rail"))
        if view.conversion_original is not None:
            choices.append(("conversion", "Show before conversion"))
        if self.comparison_id is not None:
            choices.extend((("before", "Show Before"), ("after", "Show After")))
        if self._warnings(view) or self.history_warning:
            choices.append(("warnings", "Warnings"))
        if any(item.retryable for item in view.persistence_notices) and not self._locked(view):
            choices.append(("retry", "Retry checkpoint"))
        if self._mutable(view):
            choices.append(("discard", "Discard temporary work"))
        self.picker = OutlinePicker("actions", "Outline actions", tuple(choices), view)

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
        elif picker.kind == "discard" and choice == "discard":
            self.help.discard(view.revision, **_expected(view))
            self.finished = True

    def _check_picker(self, picker: OutlinePicker, view: OutlineView) -> None:
        if _revisions(picker.view) != _revisions(view):
            self.picker = None
            raise OutlineError("The outline changed. Open the action again.")

    def _open_draft(self, view: OutlineView) -> None:
        if view.structure.blank and view.preset is None:
            self._choose_action("preset", view)
        else:
            self.help.open_preview(view.revision, **_expected(view))
            self._set_pane("draft")

    def _choose_action(self, choice: str, view: OutlineView) -> None:
        if self._locked(view) and choice not in (*_DOCUMENT_PANES, "todo", "collapse_todo"):
            return
        if choice.startswith("recovery:"):
            result = self.help.resolve_recovery(*_revisions(view), choice.removeprefix("recovery:"),
                                                self.current_buffer())
            if result is None:
                self.finished = True
            else:
                self._open(result)
        elif choice == "open_draft":
            if self._mutable(view):
                self._open_draft(view)
        elif choice == "answers":
            items = tuple((answer.id, ("Applied · " if answer.applied else "") + answer.text) for answer in view.answers)
            default = view.default_answer_id
            focus = next((index for index, (identity, _) in enumerate(items) if identity == default), 0)
            self.picker = OutlinePicker("answers", "Add answers", items, view, focus, {default} if default else set())
        elif choice in ("preset", "convert"):
            items = tuple((preset.value, preset.value.title()) for preset in OutlinePreset)
            suggested = view.preset_suggestion.preset if view.preset_suggestion else view.preset
            focus = next((index for index, (identity, _) in enumerate(items) if identity == suggested), 0)
            self.picker = OutlinePicker(choice, "Convert outline" if choice == "convert" else "Choose preset", items, view, focus)
        elif choice == "ask":
            focus = self._focus(view)
            self._set_pane("guide")
            self._launch("guide", view, lambda: self.help.guide(view.revision, focus=focus, **_expected(view)))
        elif choice == "reevaluate":
            self._reevaluate(view)
        elif choice in ("request_edit", "discuss", "correct_context") and self.job is None:
            self._set_pane("guide")
            self.request_edit = choice == "request_edit"
        elif choice == "apply_edit":
            if self._mutable(view):
                self._accept_proposal(view)
        elif choice == "preview_edit" and view.proposed_edit is not None:
            proposal = view.proposed_edit
            after = self.help.preview_edit(*_revisions(view), proposal.id)
            self.comparison_id, self.comparison_revision = proposal.id, view.revision
            self.readers["before"], self.readers["after"] = TextInput(view.text), TextInput(after)
            self._set_pane("before")
        elif choice == "reject_edit" and view.proposed_edit is not None:
            self.help.reject_edit(*_revisions(view), view.proposed_edit.id)
            self.previous_status = "Rejected suggestion"
            self.notice = "Suggestion rejected. Draft kept."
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
            focus = self._focus(view, include_deferred=True)
            if focus not in (None, "overall"):
                self.help.defer(view.revision, focus, focus not in view.structure.deferred, **_expected(view))
                self.notice = "Section deferred." if focus not in view.structure.deferred else "Section resumed."
        elif choice.startswith("todo_"):
            self._todo_action(choice, view)
        elif choice == "retry":
            self.help.retry_checkpoint(*_revisions(view))
        elif choice == "discard":
            self.picker = OutlinePicker("discard", "Discard temporary work?",
                                  (("cancel", "Keep temporary work"), ("discard", "Discard temporary work")), view)
        elif choice == "apply" and view.preview_open and self._mutable(view):
            self.result = self.help.apply_to_editor(view.revision, self.current_buffer(), **_expected(view))
            self.finished = True

    def _accept_proposal(self, view: OutlineView, *, preset: OutlinePreset | None = None) -> None:
        proposal = view.proposed_edit
        if proposal is None:
            return
        if proposal.preset is not None and view.preset != proposal.preset and preset is None:
            self.picker = OutlinePicker("proposal_preset", "Choose proposal preset",
                                  ((proposal.preset.value, f"Use {proposal.preset.value.title()}"),
                                   ("cancel", "Cancel")), view)
            return
        # Verify source before opening a preview; a chosen preset can advance
        # the draft and requalify this exact proposal.
        self.help.preview_edit(*_revisions(view), proposal.id)
        if not view.preview_open or preset is not None:
            view = self.help.open_preview(view.revision, preset, **_expected(view))
        if view.proposed_edit is None or view.proposed_edit.id != proposal.id:
            raise OutlineError("The suggestion changed. Request a new proposal.")
        self.help.apply_edit(view.revision, proposal.id, **_expected(view))
        self.previous_status = "Applied suggestion"
        self.notice = "Suggestion applied to temporary draft."
        self._set_pane("draft")

    def _todo_action(self, choice: str, view: OutlineView) -> None:
        todo = selected_todo(view, self.selected_todo)
        available = todo_actions(view, self.selected_todo, mutable=self._mutable(view), pending=self.job is not None)
        if todo is None or choice not in {target for target, _ in available}:
            return
        action = choice.removeprefix("todo_")
        if action == "start":
            self._set_pane("guide")
            self._launch("todo", view, lambda: self.help.start_todo(*_revisions(view), todo.id))
        else:
            label = "Hold" if action == "defer" else action.title()
            self.picker = OutlinePicker("reason", f"{label} TODO", (), view, reason=TextInput(multiline=False),
                                  todo_id=todo.id, decision=action)

    def _submit_reason(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or picker.reason is None or picker.todo_id is None or picker.decision is None:
            return
        self._check_picker(picker, view)
        reason = picker.reason.text.strip() or None
        self.help.decide_todo(*_revisions(view), picker.todo_id, picker.decision, reason)
        self.picker = None
        self.notice = None

    def _reevaluate(self, view: OutlineView, *, initial: bool = False) -> None:
        self._launch("initial" if initial else "reevaluate", view, lambda: self.help.reevaluate(*_revisions(view)))

    def _send(self, view: OutlineView) -> None:
        text = self.reply.text
        if self.job is not None or not text.strip() or not self._mutable(view):
            return
        if self.request_edit:
            self._launch("edit", view, lambda: self.help.propose_edit(view.revision, text, **_expected(view)), sent=text)
        else:
            self._launch("guide", view, lambda: self.help.guide(view.revision, text, **_expected(view)), sent=text)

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
        writing: bool = False, sent: str | None = None,
    ) -> None:
        if self.job is not None or not self._mutable(view):
            return
        self.notice = None
        self.history_warning = ""
        self._on_history_warning("")
        progress = RequestProgress()

        async def perform() -> OutlineView:
            with progress.observe():
                return await operation()

        self.job = _Job(self.worker.submit(perform), action, view.revision, writing, progress, sent, len(view.answers))
        if sent is not None:
            self.reply = TextInput(multiline=False)
        self.picker = None
        self.scroll["guide"] = 1_000_000

    def _interrupt(self) -> None:
        if self.job is None:
            return
        self.job.future.cancel()
        self.worker.close()
        self.worker = _PlotWorker()
        self._settle()

    def _settle(self) -> None:
        job = self.job
        if job is None or not job.future.done():
            return
        self.job = None
        job.progress.close()
        failed = False
        try:
            job.future.result()
        except (CancelledError, asyncio.CancelledError):
            self.notice = "Plot request interrupted. Edits kept."
            failed = True
        except (ValueError, OSError, RuntimeError) as error:
            self.notice = str(error)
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
        if job.sent is not None:
            self.transcript.append(("You · Sent" if job.progress.accepted or not failed else "You · Unconfirmed", job.sent))
            if failed and not job.progress.accepted:
                self.reply = TextInput(job.sent, multiline=False)
        if failed:
            self.transcript.append(("Plot · Request ended", self.notice or "Request failed."))
        elif not self.help.closed and job.action != "placement":
            guidance = self._guidance_text(self.help.view())
            if guidance:
                self.transcript.append(("Plot", guidance))
        self.scroll["guide"] = 1_000_000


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
