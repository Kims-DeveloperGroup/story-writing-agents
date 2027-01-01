"""Cell-bounded frames, fields and modal controls for Terminal Outline Help."""

from __future__ import annotations

from dataclasses import dataclass, field

from terminal_text_input import TextInput, input_text_units

from .writing_editor_advice_panel import ResponseFooterRow, split_cells
from .writing_editor_canvas import EditorCanvas, cells, clean
from .writing_outline import OutlineView


@dataclass(slots=True)
class OutlinePicker:
    kind: str
    title: str
    choices: tuple[tuple[str, str], ...]
    view: OutlineView
    focus: int = 0
    marked: set[str] = field(default_factory=set)
    reason: TextInput | None = None
    todo_id: str | None = None
    decision: str | None = None
    proposal_id: str | None = None
    idea_id: str | None = None


@dataclass(frozen=True, slots=True)
class OutlinePane:
    name: str
    left: int
    top: int
    width: int
    bottom: int

    @property
    def right(self) -> int:
        return self.left + self.width


@dataclass(frozen=True, slots=True)
class OutlineField:
    value: TextInput
    pane: str
    left: int
    top: int
    cursor: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class OutlineLine:
    text: str = ""
    target: str | None = None
    ink: str = "ink"
    actions: tuple[tuple[str, str], ...] = ()
    response_start: str | None = None
    footer: ResponseFooterRow | None = None


@dataclass(slots=True)
class OutlineFrame:
    canvas: EditorCanvas
    bounds: tuple[int, int]
    view: OutlineView
    keys: dict[str, str] = field(default_factory=dict)
    cursor: tuple[int, int] | None = None
    fields: dict[str, OutlineField] = field(default_factory=dict)
    panes: list[OutlinePane] = field(default_factory=list)
    line_heights: dict[str, int] = field(default_factory=dict)
    line_tails: dict[str, int] = field(default_factory=dict)
    shown_response_start: str | None = None
    guide_record_rows: dict[str, int] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return max(0, self.canvas.width - 2)

    def control(
        self, row: int, left: int, label: str, target: str, key: str = "", *,
        enabled: bool = True, selected: bool = False, compact_key: bool = False,
        right: int | None = None,
    ) -> int:
        caption = label + (f" {key}" if compact_key else f" <{key}>") if key else label
        width = cells(caption)
        boundary = self.canvas.width - 1 if right is None else right
        if not (0 <= row < self.canvas.height and left + width <= boundary):
            return left
        tone = "accent" if selected else "ink" if enabled else "muted"
        self.canvas.put(row, left, caption, width, ink=tone, bold=selected)
        if enabled:
            self.canvas.hit(row, left, width, target)
            if key:
                self.keys[f"key\t{key.lower()}"] = target
        return left + width + 1

    def event_target(self, column: int, row: int) -> str | None:
        return next((target for start, end, target in self.canvas.hits.get(row, ()) if start <= column < end), None)

    def pane_at(self, column: int, row: int) -> str | None:
        return next((pane.name for pane in self.panes
                     if pane.left <= column - 1 < pane.right and pane.top <= row - 1 < pane.bottom), None)

    def heading(self, pane: OutlinePane, text: str, *, focused: bool) -> None:
        self.canvas.put(pane.top, pane.left, text, pane.width,
                         ink="accent" if focused else "ink", bold=True)
        self.canvas.hit(pane.top, pane.left, pane.width, "focus:" + pane.name)

    def paint_lines(self, pane: OutlinePane, lines: list[OutlineLine], scroll: dict[str, int], *,
                    reveal: str | None = None, previous_viewport: tuple[int, int] | None = None,
                    first_response: str | None = None) -> None:
        height = max(0, pane.bottom - pane.top)
        tail = max(0, len(lines) - height)
        self.line_heights[pane.name] = height
        self.line_tails[pane.name] = tail
        offset = scroll.get(pane.name, 0)
        # Keep a tail-following reader at the newest line when pending
        # summary rows change the viewport, without moving an earlier scroll.
        if previous_viewport is not None:
            previous_height, previous_tail = previous_viewport
            if height != previous_height and offset >= previous_tail:
                offset = tail
        offset = max(0, min(offset, tail))
        if reveal:
            index = next((i for i, line in enumerate(lines) if line.target == reveal), None)
            if index is not None and not offset <= index < offset + height:
                offset = max(0, min(index, len(lines) - height))
        if first_response is not None and height:
            start = next((i for i, line in enumerate(lines) if line.response_start == first_response), None)
            if start is not None:
                offset = min(start, tail)
                self.shown_response_start = first_response
        scroll[pane.name] = offset
        for row, line in enumerate(lines[offset:offset + height], pane.top):
            if line.actions:
                left = pane.left
                for target, label in line.actions:
                    left = self.control(row, left, label, target, right=pane.right)
            elif line.footer is not None:
                line.footer.paint(self.canvas, row, pane.left)
            else:
                self.canvas.put(row, pane.left, line.text, pane.width, ink=line.ink)
                if line.target is not None:
                    self.canvas.hit(row, pane.left, pane.width, line.target)

    def paint_field(self, pane: OutlinePane, value: TextInput, *, editable: bool,
                    focused: bool, surface: bool = False) -> None:
        height = pane.bottom - pane.top
        if surface:
            self.canvas.fill(pane.left, pane.top, pane.width, height, "surface")
        if height <= 0:
            return
        visible = value.render(pane.width, height, native_caret=True)
        for row, line in enumerate(visible.rows, pane.top):
            self.canvas.put(row, pane.left, line, pane.width)
            self.canvas.hit(row, pane.left, pane.width, "field:" + pane.name)
        self.fields[pane.name] = OutlineField(value, pane.name, pane.left, pane.top, visible.cursor)
        if focused and editable and visible.cursor is not None:
            self.cursor = (pane.top + visible.cursor[0], pane.left + visible.cursor[1])

    def paint_picker(self, picker: OutlinePicker, top: int, footer: int) -> None:
        self.canvas.put(top, 1, picker.title, self.width, ink="accent", bold=True)
        if picker.reason is not None:
            self.canvas.put(top + 1, 1, "논의 주제" if picker.kind == "discussion_topic" else "사유(선택)",
                            self.width, ink="muted")
            self.paint_field(OutlinePane("reason", 1, top + 2, self.width, top + 3), picker.reason,
                              editable=True, focused=True, surface=True)
            left = self.control(footer, 1, "확인", "submit_reason", "F9")
            self.control(footer, left, "뒤로", "close", "Esc")
        else:
            height = max(1, footer - top - 1)
            first = min(max(0, picker.focus - height + 1), max(0, len(picker.choices) - height))
            for index, (identity, label) in enumerate(picker.choices[first:first + height], first):
                marker = "> " if index == picker.focus else "  "
                if picker.kind == "answers":
                    marker += "[x] " if identity in picker.marked else "[ ] "
                row = top + 1 + index - first
                self.canvas.put(row, 1, marker + clean(label), self.width,
                                 ink="accent" if index == picker.focus else "ink", bold=index == picker.focus)
                self.canvas.hit(row, 1, self.width, f"choice:{index}")
            left = 1
            if picker.kind == "answers":
                left = self.control(footer, left, "추가", "submit_answers", "F9", enabled=bool(picker.marked))
            if picker.choices:
                left = self.control(footer, left, "선택", "choose", "Enter")
            self.control(footer, left, "뒤로", "close", "Esc")
        self.keys["key\tescape"] = "close"

    def move_caret(self, pane: str, column: int, row: int) -> None:
        field = self.fields.get(pane)
        if field is None:
            return
        row, column = row - 1, column - 1 - field.left
        value = field.value
        viewport = value.viewport_state()
        lines = value.lines()
        start, end, _ = lines[min(len(lines) - 1, viewport.first_line + max(0, row - field.top))]
        target = max(0, column + viewport.horizontal)
        if field.cursor is not None and row - field.top == field.cursor[0] and column > field.cursor[1]:
            target = max(0, target - 1)
        offset, used = end, 0
        for unit in input_text_units(value.text[start:end]):
            grapheme = value.text[start + unit.start:start + unit.end]
            span = 4 if grapheme == "\t" else cells(clean(grapheme))
            if used + span > target:
                offset = start + unit.start
                break
            used += span
        value.cursor = offset
        value.anchor = None


def wrapped(
    text: str, width: int, *, target: str | None = None, ink: str = "ink", response_start: str | None = None,
) -> list[OutlineLine]:
    parts = (part for line in text.split("\n") for part in split_cells(clean(line), width, wrap_words=True))
    return [
        OutlineLine(part, target, ink, response_start=response_start if index == 0 else None)
        for index, part in enumerate(parts)
    ]
