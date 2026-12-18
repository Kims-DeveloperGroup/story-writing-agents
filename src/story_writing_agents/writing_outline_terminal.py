"""Borrow the Terminal for one Overall Outline Help workflow."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import CancelledError, Future
from dataclasses import dataclass, field
from threading import Event, Thread
from typing import TYPE_CHECKING, Any

from terminal_text_input import TextInput, input_text_units

from .interactive_terminal import MenuTheme
from .writing_editor_advice_panel import history_warning_lines, split_cells
from .writing_editor_canvas import EditorCanvas, cells, clean
from .writing_outline import OutlineError, OutlineGuidance, OutlineHelp, OutlinePreset, OutlineView
from .writing_history_presentation import warning_text

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorTerminal


_Move = frozenset(("left", "right", "up", "down", "home", "end", "page_up", "page_down", "ctrl_a", "ctrl_e"))
_TABS = (("guide", "Guide", "F2"), ("draft", "Draft", "F3"), ("original", "Original", "F4"))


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
    sent: str | None = None
    answer_count: int = 0


@dataclass(slots=True)
class _Picker:
    kind: str
    title: str
    choices: tuple[tuple[str, str], ...]
    view: OutlineView
    focus: int = 0
    marked: set[str] = field(default_factory=set)


@dataclass(slots=True)
class _Frame:
    canvas: EditorCanvas
    bounds: tuple[int, int]
    view: OutlineView
    keys: dict[str, str] = field(default_factory=dict)
    cursor: tuple[int, int] | None = None
    field: tuple[TextInput, int] | None = None

    @property
    def width(self) -> int:
        return max(0, self.canvas.width - 2)

    def control(
        self, row: int, left: int, label: str, target: str, key: str = "", *,
        enabled: bool = True, selected: bool = False, compact_key: bool = False,
    ) -> int:
        caption = label
        if key:
            caption += f" {key}" if compact_key else f" <{key}>"
        width = min(cells(caption), self.canvas.width - left - 1)
        if width < 1:
            return left
        tone = "accent" if selected else "ink" if enabled else "muted"
        self.canvas.put(row, left, caption, width, ink=tone, bold=selected)
        if enabled:
            self.canvas.hit(row, left, width, target)
            if key and cells(caption) <= width:
                self.keys[f"key\t{key.lower()}"] = target
        return left + width + 1

    def event_target(self, column: int, row: int) -> str | None:
        return next((target for start, end, target in self.canvas.hits.get(row, ()) if start <= column < end), None)


class _OutlineScreen:
    """Project current core state into one Guide, Draft or Original pane."""

    def __init__(
        self, host: EditorTerminal, theme: MenuTheme, help_: OutlineHelp, current_buffer: Callable[[], str],
        on_history_warning: Callable[[str], None] | None = None,
    ) -> None:
        self.host, self.theme, self.help = host, theme, help_
        self.current_buffer = current_buffer
        self._on_history_warning = on_history_warning or (lambda _text: None)
        self.history_warning = ""
        view = self.help.view()
        self.tab = "guide"
        self.draft = TextInput(view.text)
        self.original = TextInput(view.original)
        self.before_conversion = False
        self.reply = TextInput(multiline=False)
        self.request_edit = False
        self.picker: _Picker | None = None
        self.opinion: OutlineGuidance | None = view.guidance
        self.previous_edit = view.proposed_edit
        self.scroll = 0
        self.notice: str | None = None
        self.pressed: tuple[tuple[int, int], str] | None = None
        self.result: str | None = None
        self.finished = False
        self.worker = _PlotWorker()
        self.job: _Job | None = None

    def run(self) -> str | None:
        try:
            view = self.help.view()
            if not view.structure.blank:
                self._ask(view)
            while not self.finished:
                self._settle()
                view = self.help.view()
                self._synchronize(view)
                frame = self._paint(view)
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
            self.worker.close()
        return self.result

    def _synchronize(self, view: OutlineView) -> None:
        if view.text != self.draft.text:
            self.draft = TextInput(view.text, min(self.draft.cursor, len(view.text)))
        original = view.conversion_original if self.before_conversion else view.original
        if original is not None and original != self.original.text:
            self.original = TextInput(original)
        if view.proposed_edit is not None:
            self.previous_edit = view.proposed_edit
        if view.guidance is not None and view.guidance != self.opinion:
            self.opinion = view.guidance
            self.scroll = 0

    def _locked(self, view: OutlineView) -> bool:
        job = self.job
        return view.writing or (job is not None and job.writing and view.revision == job.revision)

    def _status(self, view: OutlineView) -> str:
        if self._locked(view):
            return "Plot is updating the outline. Editing resumes when it finishes."
        if self.job is not None:
            return "Plot is preparing guidance…"
        if self.notice is not None:
            return self.notice
        if self.tab == "original":
            return "Before conversion · Read only" if self.before_conversion else "Starting outline · Read only"
        if self.tab == "draft" and view.preset is not None:
            suggestion = view.preset_suggestion
            label = f"Preset · {view.preset.value.title()}"
            return f"{label} · {suggestion.reason}" if suggestion and suggestion.preset == view.preset else label
        return ""

    def _paint(self, view: OutlineView) -> _Frame:
        columns, rows = self.host.terminal_size()
        canvas = EditorCanvas(max(1, columns - 1), rows, self.theme, self.host.color_enabled())
        frame = _Frame(canvas, (columns, rows), view)
        if rows < 9 or columns < 34:
            canvas.put(0, 0, "Outline help")
            canvas.put(1, 0, "Resize for outline help · Esc to leave")
            frame.keys["key\tescape"] = "close"
            return frame
        width = frame.width
        canvas.put(1, 1, "Outline help", width, ink="accent", bold=True)
        left = 1
        for tab, label, key in _TABS:
            selected = tab == self.tab
            if selected and not canvas.color:
                label = f"[{label}]"
            left = frame.control(
                2, left, label, tab, key,
                enabled=self.picker is None and (tab != "draft" or view.can_preview),
                selected=selected, compact_key=not canvas.color and columns < 56,
            )
        status = self._status(view)
        status_lines = split_cells(clean(status), width, wrap_words=True)[:2] if status else ()
        for row, line in enumerate(status_lines, 3):
            canvas.put(row, 1, line, width, ink="warning" if self._locked(view) or self.notice else "muted")
        top = 4 + max(0, len(status_lines) - 1)
        if self.history_warning:
            warnings = history_warning_lines(self.history_warning, width, max_rows=2 if rows >= 16 else 1)
            for line in warnings:
                canvas.put(top, 1, line, width, ink="warning")
                top += 1
        footer = rows - 2
        if self.picker is not None:
            self._paint_picker(frame, top, footer)
        elif self.tab == "guide":
            self._paint_guide(frame, view, top, footer)
        else:
            self._paint_text(frame, view, top, footer)
        return frame

    def _paint_guide(self, frame: _Frame, view: OutlineView, top: int, footer: int) -> None:
        canvas, width = frame.canvas, frame.width
        label_row = footer - 2
        field_row = footer - 1
        content = []
        if self.opinion is not None:
            content.extend((self.opinion.message, self.opinion.question or ""))
        elif view.structure.blank:
            content.append("Write a line about your idea to get started.")
        if view.preset_suggestion is not None:
            item = view.preset_suggestion
            content.append(f"Suggested preset · {item.preset.value.title()}\n{item.reason}")
        if view.switch_suggestion is not None:
            item = view.switch_suggestion
            content.append(f"Change preset · {item.preset.value.title()}\n{item.reason}")
        if view.proposed_edit is not None:
            item = view.proposed_edit
            content.extend(("Current text", item.original, "Proposed text", item.replacement))
        elif self.previous_edit is not None:
            item = self.previous_edit
            content.extend(("Previous suggestion", "Original text", item.original, "Proposed text", item.replacement))
        lines = [
            piece
            for part in content if part
            for line in part.splitlines()
            for piece in (split_cells(clean(line), width, wrap_words=True) or [""])
        ]
        height = max(1, label_row - top)
        self.scroll = min(self.scroll, max(0, len(lines) - height))
        for row, line in enumerate(lines[self.scroll:self.scroll + height], top):
            if row < label_row:
                canvas.put(row, 1, line, width)
        if len(lines) > height:
            canvas.put(label_row, max(1, canvas.width - 12), "PgUp / PgDn", 11, ink="muted")
        canvas.put(label_row, 1, "Request edit" if self.request_edit else "Reply", width, ink="muted")
        canvas.fill(1, field_row, width, 1, "surface")
        visible = self.reply.render(width, 1, native_caret=True)
        canvas.put(field_row, 1, visible.rows[0], width)
        canvas.hit(field_row, 1, width, "field")
        frame.field = (self.reply, field_row)
        if visible.cursor is not None:
            frame.cursor = (field_row, 1 + visible.cursor[1])
        left = frame.control(footer, 1, "Actions", "actions", "F8")
        left = frame.control(
            footer, left, "Send", "send", "F9", enabled=self.job is None and bool(self.reply.text.strip()),
        )
        frame.control(footer, left, "Back", "close", "Esc")

    def _paint_text(self, frame: _Frame, view: OutlineView, top: int, footer: int) -> None:
        draft = self.tab == "draft"
        value = self.draft if draft else self.original
        height = max(1, footer - top)
        width = frame.width
        visible = value.render(width, height, native_caret=True)
        for row, line in enumerate(visible.rows, top):
            frame.canvas.put(row, 1, line, width)
            frame.canvas.hit(row, 1, width, "field")
        frame.field = (value, top)
        editable = draft and not self._locked(view)
        if editable and visible.cursor is not None:
            frame.cursor = (top + visible.cursor[0], 1 + visible.cursor[1])
        left = frame.control(footer, 1, "Actions", "actions", "F8")
        if editable:
            label = "Apply to editor" if frame.bounds[0] >= 56 else "Apply"
            left = frame.control(footer, left, label, "apply", "F9")
        frame.control(footer, left, "Back", "close", "Esc")

    def _paint_picker(self, frame: _Frame, top: int, footer: int) -> None:
        picker = self.picker
        assert picker is not None
        width = frame.width
        frame.canvas.put(top, 1, picker.title, width, ink="accent", bold=True)
        height = max(1, footer - top - 1)
        first = min(max(0, picker.focus - height + 1), max(0, len(picker.choices) - height))
        for index, (identity, label) in enumerate(picker.choices[first:first + height], first):
            marker = "> " if index == picker.focus else "  "
            if picker.kind == "answers":
                marker += "[x] " if identity in picker.marked else "[ ] "
            frame.control(top + 1 + index - first, 1, marker + clean(label), f"choice:{index}",
                          selected=index == picker.focus)
        left = 1
        if picker.kind == "answers":
            left = frame.control(footer, left, "Add", "submit_answers", "F9", enabled=bool(picker.marked))
        if picker.choices:
            left = frame.control(footer, left, "Select", "choose", "Enter")
        frame.control(footer, left, "Back", "close", "Esc")

    def _input(self, event: str, frame: _Frame) -> None:
        pointer = event.startswith("pointer\t")
        target = self._pointer(event, frame) if pointer else frame.keys.get(event)
        if not pointer and event != "idle":
            self.pressed = None
        view = self.help.view()
        if view.revision != frame.view.revision:
            # A write may finish while the Terminal is waiting for input.
            # Commands from the earlier paint cannot use the new revision.
            self.pressed = None
            self.picker = None
            return
        try:
            if target == "field":
                self._move_caret(event, frame)
            elif target is not None:
                self._activate(target, frame.view)
            elif self.picker is not None:
                self._picker_input(event, view)
            elif event in ("key\tinterrupt", "key\tescape"):
                self._activate("close", view)
            elif event in ("key\ttab", "key\tshift_tab"):
                available = [tab for tab, _, _ in _TABS if tab != "draft" or view.can_preview]
                delta = -1 if event == "key\tshift_tab" else 1
                self._activate(available[(available.index(self.tab) + delta) % len(available)], view)
            elif self.tab == "guide":
                if event == "key\tenter":
                    self._activate("send", view)
                elif event in ("key\tpage_up", "key\tpage_down"):
                    self.scroll = max(0, self.scroll + (4 if event.endswith("down") else -4))
                else:
                    _edit_field(self.reply, event, writable=True, multiline=False)
            elif self.tab == "original":
                _edit_field(self.original, event, writable=False, multiline=True)
            else:
                self._draft_input(event, view)
        except ValueError as error:
            self.notice = str(error)

    def _pointer(self, event: str, frame: _Frame) -> str | None:
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            self.pressed = None
            return None
        _, button, x, y, edge = parts
        if button in {"64", "65"}:
            return "scroll_up" if button == "64" else "scroll_down"
        target = frame.event_target(int(x), int(y))
        if button == "0" and edge == "M":
            self.pressed = (frame.bounds, target) if target is not None else None
        elif button == "0" and edge == "m":
            previous, self.pressed = self.pressed, None
            return target if previous == (frame.bounds, target) else None
        return None

    def _move_caret(self, event: str, frame: _Frame) -> None:
        if frame.field is None:
            return
        field, top = frame.field
        _, _, x, y, _ = event.split("\t")
        row, column = int(y) - 1, int(x) - 2
        viewport = field.viewport_state()
        lines = field.lines()
        start, end, _ = lines[min(len(lines) - 1, viewport.first_line + row - top)]
        target = max(0, column + viewport.horizontal)
        if frame.cursor is not None and row == frame.cursor[0] and int(x) - 1 > frame.cursor[1]:
            target -= 1
        offset, used = end, 0
        for unit in input_text_units(field.text[start:end]):
            grapheme = field.text[start + unit.start:start + unit.end]
            span = 4 if grapheme == "\t" else cells(clean(grapheme))
            if used + span > target:
                offset = start + unit.start
                break
            used += span
        field.cursor = offset
        field.anchor = None


    def _draft_input(self, event: str, view: OutlineView) -> None:
        locked = self._locked(view)
        if locked and (event.startswith(("text\t", "line\t")) or event in _CHANGE_EVENTS):
            self.notice = "Plot is updating the outline. Editing resumes when it finishes."
            return
        _edit_field(self.draft, event, writable=not locked, multiline=True)
        if self.draft.text != view.text:
            self.help.edit(view.revision, self.draft.text)
            self.notice = None

    def _picker_input(self, event: str, view: OutlineView) -> None:
        picker = self.picker
        assert picker is not None
        if event in ("key\tescape", "key\tinterrupt"):
            self.picker = None
        elif event in ("key\tup", "key\tdown", "key\tpage_up", "key\tpage_down") and picker.choices:
            step = {"key\tup": -1, "key\tdown": 1, "key\tpage_up": -4, "key\tpage_down": 4}[event]
            picker.focus = max(0, min(len(picker.choices) - 1, picker.focus + step))
        elif event in ("key\tenter", "text\t ") and picker.choices:
            self._activate("choose", view)

    def _activate(self, target: str, view: OutlineView) -> None:
        if target.startswith("choice:"):
            assert self.picker is not None
            self.picker.focus = int(target.removeprefix("choice:"))
            self._choose(view)
        elif target == "choose":
            self._choose(view)
        elif target == "submit_answers":
            self._place_answers(view)
        elif target == "close":
            self._close(view)
        elif target == "send":
            self._send(view)
        elif target == "actions":
            self._actions(view)
        elif target == "apply":
            if not self._locked(view):
                self.result = self.help.apply_to_editor(view.revision, self.current_buffer())
                self.finished = True
        elif target.startswith("scroll_"):
            direction = 1 if target.endswith("down") else -1
            if self.picker is not None and self.picker.choices:
                self.picker.focus = min(len(self.picker.choices) - 1, max(0, self.picker.focus + direction))
            elif self.tab == "guide":
                self.scroll = max(0, self.scroll + direction)
            else:
                (self.draft if self.tab == "draft" else self.original).move("down" if direction > 0 else "up")
        elif target in {"guide", "draft", "original"}:
            if target == "draft" and not view.preview_open:
                if self._locked(view):
                    return
                if view.structure.blank:
                    self._choose_action("preset", view)
                    return
                self.help.open_preview(view.revision)
            self.tab = target

    def _close(self, view: OutlineView) -> None:
        if self.picker is not None:
            self.picker = None
        elif self.request_edit:
            self.request_edit = False
            self.reply = TextInput(multiline=False)
        elif not self._locked(view):
            self.help.discard(view.revision)
            self.finished = True

    def _focus(self, view: OutlineView, *, include_deferred: bool = False) -> str | None:
        active = None
        if view.preview_open:
            position = self.draft.cursor
            active = next((
                section.key for section in view.structure.sections
                if section.start <= position < section.end or position == len(view.text) == section.end
            ), None)
        if active is None and self.opinion is not None and self.opinion.focus is not None:
            active = self.opinion.focus.section
        return active if include_deferred or active not in view.structure.deferred else None

    def _actions(self, view: OutlineView) -> None:
        choices: list[tuple[str, str]] = []
        if view.can_preview and not view.preview_open:
            choices.append(("draft", "Open draft"))
        if self.job is None:
            if view.preview_open and view.answers and view.preset is not None and not view.structure.problems:
                choices.append(("answers", "Add answers"))
            choices.append(("ask", "Ask Plot"))
            if view.preview_open:
                choices.append(("request_edit", "Request edit"))
            if not view.structure.blank and (view.preset is None or view.structure.problems):
                choices.append(("convert", "Convert outline"))
        if not self._locked(view):
            if view.proposed_edit is not None:
                choices.append(("apply_edit", "Apply edit"))
            if view.switch_suggestion is not None:
                if self.job is None:
                    choices.append(("switch", "Change preset"))
                choices.append(("decline", "Keep current preset"))
            if view.structure.blank and view.can_preview:
                choices.append(("preset", "Choose preset"))
            focus = self._focus(view, include_deferred=True)
            if view.preview_open and view.preset is not None and focus is not None:
                choices.append(("defer", "Resume section" if focus in view.structure.deferred else "Defer section"))
            if view.preview_open:
                choices.append(("apply", "Apply to editor"))
        if view.conversion_original is not None:
            choices.append(("comparison", "Show starting outline" if self.before_conversion else "Show before conversion"))
        if choices:
            self.picker = _Picker("actions", "Outline actions", tuple(choices), view)

    def _choose(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or not picker.choices:
            return
        if picker.view.revision != view.revision:
            self.picker = None
            raise OutlineError("The outline changed. Open the action again.")
        choice = picker.choices[picker.focus][0]
        if picker.kind == "answers":
            if choice in picker.marked:
                picker.marked.remove(choice)
            else:
                picker.marked.add(choice)
        elif picker.kind == "actions":
            self.picker = None
            self._choose_action(choice, picker.view)
        elif picker.kind in {"preset", "convert"}:
            self.picker = None
            preset = OutlinePreset(choice)
            if picker.kind == "preset":
                self.help.open_preview(view.revision, preset)
                self.tab = "draft"
            elif not self._locked(view):
                if not view.preview_open:
                    view = self.help.open_preview(view.revision)
                self.tab = "draft"
                self._launch("convert", view, lambda: self.help.transform(view.revision, preset), writing=True)

    def _choose_action(self, choice: str, view: OutlineView) -> None:
        if choice == "answers":
            items = tuple((answer.id, ("Applied · " if answer.applied else "") + answer.text) for answer in view.answers)
            default = view.default_answer_id
            focus = next((index for index, (identity, _) in enumerate(items) if identity == default), 0)
            self.picker = _Picker("answers", "Add answers", items, view, focus, {default} if default else set())
        elif choice in ("preset", "convert"):
            items = tuple((preset.value, preset.value.title()) for preset in OutlinePreset)
            suggested = view.preset_suggestion.preset if view.preset_suggestion else view.preset
            focus = next((index for index, (identity, _) in enumerate(items) if identity == suggested), 0)
            self.picker = _Picker(
                choice, "Convert outline" if choice == "convert" else "Choose preset", items, view, focus,
            )
        elif choice == "ask":
            self.tab = "guide"
            self._ask(view)
        elif choice == "request_edit":
            self.tab, self.request_edit = "guide", True
            self.reply = TextInput(multiline=False)
        elif choice == "apply_edit" and view.proposed_edit is not None:
            self.help.apply_edit(view.revision, view.proposed_edit.id)
            self.tab = "draft"
        elif choice in {"switch", "decline"} and view.switch_suggestion is not None:
            suggestion = view.switch_suggestion
            assert suggestion.id is not None
            if choice == "switch":
                self._launch("convert", view, lambda: self.help.transform(
                    view.revision, suggestion.preset, suggestion.id,
                ), writing=True)
            else:
                self.help.decline_transform(view.revision, suggestion.id)
        elif choice == "defer":
            focus = self._focus(view, include_deferred=True)
            if focus is not None:
                self.help.defer(view.revision, focus, focus not in view.structure.deferred)
                self.notice = "Section deferred." if focus not in view.structure.deferred else "Section resumed."
        elif choice == "comparison":
            self.tab = "original"
            self.before_conversion = not self.before_conversion
        else:
            self._activate(choice, view)

    def _ask(self, view: OutlineView) -> None:
        focus = self._focus(view)
        self._launch("guide", view, lambda: self.help.guide(view.revision, focus=focus))

    def _send(self, view: OutlineView) -> None:
        text = self.reply.text
        if self.job is not None or not text.strip():
            return
        if self.request_edit:
            self._launch("edit", view, lambda: self.help.propose_edit(view.revision, text), sent=text)
        else:
            self._launch("guide", view, lambda: self.help.guide(view.revision, text), sent=text)

    def _place_answers(self, view: OutlineView) -> None:
        picker = self.picker
        if picker is None or picker.kind != "answers" or not picker.marked or self.job is not None:
            return
        selected = tuple(answer.id for answer in picker.view.answers if answer.id in picker.marked)
        self.picker = None
        if picker.view.revision != view.revision:
            raise OutlineError("The outline changed. Select the answers again.")
        self._launch("placement", view, lambda: self.help.add_answers(view.revision, selected), writing=True)

    def _launch(
        self, action: str, view: OutlineView, operation: Callable[[], Coroutine[Any, Any, OutlineView]], *,
        writing: bool = False, sent: str | None = None,
    ) -> None:
        if self.job is not None:
            return
        self.notice = None
        self.history_warning = ""
        self._on_history_warning("")
        self.job = _Job(self.worker.submit(operation), action, view.revision, writing, sent, len(view.answers))

    def _settle(self) -> None:
        job = self.job
        if job is None or not job.future.done():
            return
        self.job = None
        try:
            job.future.result()
        except (CancelledError, asyncio.CancelledError):
            self.notice = "Plot request interrupted. Edits kept."
        except ValueError as error:
            self.notice = str(error)
        else:
            if job.writing and self.tab == "guide":
                self.tab = "draft"
            if self.reply.text == job.sent:
                self.reply = TextInput(multiline=False)
            if job.action == "edit":
                self.request_edit = False
        finally:
            take = getattr(self.help, "take_history_warnings", None)
            self.history_warning = warning_text(take()) if callable(take) else ""
            self._on_history_warning(self.history_warning)
        if job.action == "guide" and job.sent is not None and self.reply.text == job.sent:
            if len(self.help.view().answers) > job.answer_count:
                self.reply = TextInput(multiline=False)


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
    return _OutlineScreen(host, theme, help_, current_buffer, on_history_warning).run()
