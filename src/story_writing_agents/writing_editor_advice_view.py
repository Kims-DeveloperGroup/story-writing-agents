"""Short-lived terminal Advice forms painted inside an existing editor borrow."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from terminal_text_input import TextInput, editor_display_width

from .interactive_terminal import sanitize_terminal_text
from .interactive_terminal.action_shortcuts import ActionShortcuts


_CANCEL = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")
_CURSOR = {"left", "right", "home", "end", "ctrl_a", "ctrl_e"}
_NAVIGATE = {
    "key\ttab": 1, "key\tshift_tab": -1, "key\tdown": 1, "key\tup": -1,
}
_FIELD_LIMIT = 8192
_RANGE = re.compile(r"([1-9][0-9]{0,8})(?:\s*[-–:]\s*([1-9][0-9]{0,8}))?")


def _cells(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _split(text: str, width: int) -> list[str]:
    output: list[str] = []
    for paragraph in text.split("\n"):
        start = used = 0
        for index, char in enumerate(paragraph):
            size = _cells(char)
            if used + size > width:
                if index > start:
                    output.append(paragraph[start:index])
                start, used = index, 0
            if size > width:
                output.append("?")
                start = index + 1
            else:
                used += size
        output.append(paragraph[start:])
    return output


def _cap(text: str, width: int) -> str:
    if width < 1:
        return ""
    if _cells(text) <= width:
        return text
    return _split(text, width - 1)[0] + "…" if width > 1 else "…"


@dataclass(frozen=True, slots=True)
class AdviceBounds:
    left: int
    top: int
    width: int
    height: int


class AdviceHost(Protocol):
    """Presentation capability lent by the current editor chrome."""

    def advice_bounds(self) -> AdviceBounds: ...

    def present_advice(self, panel: AdvicePanel, bounds: AdviceBounds) -> bool: ...

    def read_advice_event(self, bounds: AdviceBounds) -> str | None: ...


class AdvicePanel:
    """Map only painted rows and captions to this panel's focus and hit targets."""

    def __init__(self, bounds: AdviceBounds, focus: str | None = None) -> None:
        self.bounds = bounds
        self.rows = [""] * bounds.height
        self.cursor: tuple[int, int] | None = None
        self.focus = focus
        self.controls: list[tuple[int, int, int, str]] = []
        self.keys = ActionShortcuts[str]()

    def line(self, row: int, text: str) -> None:
        if 0 <= row < self.bounds.height:
            self.rows[row] = _cap(sanitize_terminal_text(text).replace("\n", " "), self.bounds.width)

    def button(
        self, row: int, name: str, identity: str, key: str | None = None, *, enabled: bool = True, column: int = 0,
        checked: bool | None = None, wrap_key: bool = False,
    ) -> None:
        if not 0 <= row < self.bounds.height:
            return
        badge = self.keys.label(key) if enabled else key
        marker = ">" if identity == self.focus else ""
        overhang = _cells(marker + (ActionShortcuts.caption("", badge) if checked is None else f"[ ]  <{badge}>"))
        room = self.bounds.width - column - overhang
        if room < 1 or column < _cells(self.rows[row]):
            return
        name = sanitize_terminal_text(name).replace("\n", " ")
        if wrap_key and enabled and badge is not None and room < _cells(name) and row + 1 < self.bounds.height:
            face = _cap(marker + ActionShortcuts.caption(name), self.bounds.width)
            cap = f"<{badge}>"
            self.line(row, face)
            self.line(row + 1, cap)
            self.controls.extend(((row, 0, _cells(face), identity), (row + 1, 0, _cells(cap), identity)))
            self.keys.bind(identity, key)
            return
        name = _cap(name, room)
        face = marker + (ActionShortcuts.caption(name, badge) if checked is None else f"[{'x' if checked else ' '}] {name} <{badge}>")
        if not enabled:
            face = _cap(face + " unavailable", self.bounds.width - column)
        if column:
            self.rows[row] += " " * (column - _cells(self.rows[row]))
        self.rows[row] += face
        if enabled:
            self.controls.append((row, column, _cells(face), identity))
            self.keys.bind(identity, key)

    def target(self, event: str | None, *, typing: bool = False) -> str | None:
        return self.keys.resolve(event, allow_text=not typing)


@dataclass(frozen=True, slots=True)
class _PromptAction:
    label: str
    key: str
    detail: Callable[[], str]
    run: Callable[[], None]


class InlineAdvice:
    """Render one Advice surface at a time; nested forms keep their exact local state."""

    def __init__(self, host: AdviceHost, references: Callable[[], None], summary: Callable[[], str]) -> None:
        self._host = host
        self._references = references
        self._summary = summary

    def progress(self, title: str, detail: str) -> None:
        bounds = self._host.advice_bounds()
        panel = AdvicePanel(bounds)
        panel.line(0, title)
        for row, line in enumerate(_split(detail, max(1, bounds.width))[:max(0, bounds.height - 1)], 1):
            panel.line(row, line)
        self._host.present_advice(panel, bounds)

    def _event(self, panel: AdvicePanel, *, typing: bool = False) -> tuple[str | None, str | None]:
        if not self._host.present_advice(panel, panel.bounds):
            return "idle", None
        pressed: str | None = None
        while True:
            event = self._host.read_advice_event(panel.bounds)
            if event in _CANCEL:
                return event, None
            if event == "idle":
                return event, None
            target = panel.target(event, typing=typing)
            if event is not None and event.startswith("pointer\t"):
                if self._host.advice_bounds() != panel.bounds:
                    return "idle", None
                parts = event.split("\t")
                if len(parts) != 5 or parts[1] != "0" or not (parts[2].isdigit() and parts[3].isdigit()):
                    pressed = None
                    continue
                column, row = int(parts[2]), int(parts[3])
                hit = next((name for y, x, length, name in panel.controls
                            if row == y + 1 and x < column <= x + length), None)
                if parts[4] == "M":
                    pressed = hit
                elif parts[4] == "m":
                    if hit is not None and hit == pressed:
                        return event, hit
                    pressed = None
                continue
            return event, target

    def choose(
        self, title: str, choices: tuple[tuple[str, str], ...], *, initial: str | None = None,
        disabled: frozenset[str] = frozenset(),
        keys: dict[str, str] | None = None, note: str = "",
    ) -> str | None:
        keys = keys or {}
        return self._choices(title, choices, initial, disabled, keys, None, 0, note)

    def references(
        self, choices: tuple[tuple[str, str], ...], selected: frozenset[str], limit: int,
    ) -> frozenset[str] | None:
        marked = set(selected)
        result = self._choices("Choose references", choices, None, frozenset(), {}, marked, limit, "")
        return frozenset(marked) if result == "use" else None

    def _choices(
        self, title: str, choices: tuple[tuple[str, str], ...], initial: str | None,
        disabled: frozenset[str], keys: dict[str, str], marked: set[str] | None, limit: int, note: str,
    ) -> str | None:
        names = dict(choices)
        allowed = tuple(identity for identity in names if identity not in disabled)
        focus = initial if initial in allowed else next(iter(allowed), None)
        if focus is None and marked is None:
            focus = "back"
        index = note_index = 0
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus)
            total = len(choices)
            footer = bounds.height - (2 if marked is not None else 1)
            note_lines = _split(sanitize_terminal_text(note), bounds.width) if note else []
            wrap_key = title == "Specialist" and any(_cells(label) + 7 > bounds.width for _, label in choices)
            slot = 2 if wrap_key else 1
            note_count = min(4, len(note_lines), max(0, footer - 1 - slot * min(total, 2)))
            top = 1 + note_count
            count = max(1, (footer - top) // slot)
            side_pagers = bounds.width >= 35
            note_paged = note_count > 0 and len(note_lines) > note_count
            if (total > count or note_paged) and not side_pagers:
                if count > 1:
                    count -= 1
                elif note_count > 1:
                    note_count -= 1
                    top -= 1
            index = min(index, max(0, total - count))
            note_index = min(note_index, max(0, len(note_lines) - note_count))
            panel.line(0, f"{title} · {len(marked)}" if marked is not None else title)
            for row, line in enumerate(note_lines[note_index:note_index + note_count], 1):
                panel.line(row, line)
            for offset, (identity, label) in enumerate(choices[index:index + count]):
                enabled = identity not in disabled
                checked = identity in marked if marked is not None else None
                panel.button(top + offset * slot, label, identity, keys.get(identity), enabled=enabled,
                             checked=checked, wrap_key=wrap_key)
            if marked is not None:
                panel.button(footer, "Use references", "use", "F9")
            panel.button(bounds.height - 1, "Back", "back", "Esc")
            page_first, page_span, page_total = (
                (note_index, note_count, len(note_lines)) if note_paged else (index, count, total)
            )
            can_next = page_first + page_span < page_total
            can_prev = page_first > 0
            if can_next:
                panel.button(footer if side_pagers else footer - 1, "Next", "next", "PgDn",
                             column=23 if side_pagers else 0)
            if can_prev and (side_pagers or not can_next):
                panel.button(bounds.height - 1 if side_pagers else footer - 1, "Prev", "prev", "PgUp",
                             column=14 if side_pagers else 0)

            event, target = self._event(panel)
            if event in _CANCEL or target == "back":
                return None
            next_page = can_next and (target == "next" or event == "key\tpage_down")
            prev_page = can_prev and (target == "prev" or event == "key\tpage_up")
            if next_page or prev_page:
                offset = max(0, page_first + (page_span if next_page else -page_span))
                if note_paged:
                    note_index = offset
                else:
                    index = min(offset, max(0, total - count))
                    focus = next((identity for identity, _ in choices[index:index + count] if identity in allowed), "back")
                continue
            if event in _NAVIGATE:
                stops = (*allowed, *(("use",) if marked is not None else ()), "back")
                focus = stops[(stops.index(focus) + _NAVIGATE[event]) % len(stops)] if focus in stops else stops[0]
                if focus in names:
                    offset = tuple(names).index(focus)
                    if not index <= offset < index + count:
                        index = offset
                continue
            if event == "key\tenter" or marked is not None and event == "text\t ":
                target = focus
            if target == "use" or target == "back":
                return target if target == "use" else None
            if target in allowed:
                if marked is None:
                    return target
                focus = target
                if target in marked:
                    marked.remove(target)
                elif len(marked) < limit:
                    marked.add(target)

    def prompt(
        self, title: str, *, default: str | None, field: str | None, submit: str, references: bool,
    ) -> str | None:
        action = _PromptAction("References", "F6", self._summary, self._references) if references else None
        return self._form(title, default=default, field=field, submit=submit, action=action)

    def new_conversation(
        self, specialists: tuple[tuple[str, str], ...], selected: str | None,
    ) -> tuple[str, str] | None:
        labels = dict(specialists)
        specialist = selected if selected in labels else None

        def choose_specialist() -> None:
            nonlocal specialist
            replacement = self.choose("Specialist", specialists, initial=specialist)
            if replacement is not None:
                specialist = replacement

        action = _PromptAction("Specialist", "F3", lambda: labels.get(specialist, "Choose a specialist"), choose_specialist)
        title = self._form("New conversation", default=None, field="Title", submit="Create", action=action,
                           ready=lambda: specialist is not None)
        return (title, specialist) if title is not None and specialist is not None else None

    def _form(
        self, title: str, *, default: str | None, field: str | None, submit: str, action: _PromptAction | None,
        ready: Callable[[], bool] = lambda: True,
    ) -> str | None:
        initial = (default or "").replace("\r", " ").replace("\n", " ")
        value = TextInput(initial, len(initial), multiline=False)
        focus = "field"
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus)
            compact = bounds.height < 10
            panel.line(0, title)
            field_row, field_height = (1, 1) if compact else (3, 3)
            if not compact:
                panel.line(2, field or "Input")
            visible = value.render(max(1, bounds.width * field_height), 1, native_caret=True)
            lines = _split(visible.rows[0], max(1, bounds.width))
            for index, line in enumerate(lines[:field_height], field_row):
                panel.line(index, line)
                panel.controls.append((index, 0, bounds.width, "field"))
            if focus == "field" and visible.cursor is not None and bounds.width > 0:
                column = visible.cursor[1]
                row = 0
                while row < len(lines) - 1 and column >= _cells(lines[row]):
                    column -= _cells(lines[row])
                    row += 1
                if field_row + row < bounds.height and row < field_height:
                    panel.cursor = field_row + row, min(bounds.width - 1, column)
            submit_row = bounds.height - 2 if compact else field_row + field_height + (4 if action else 1)
            if action is not None:
                if not compact:
                    panel.line(submit_row - 3, action.detail())
                    panel.button(submit_row - 1, action.label, "assist", action.key)
                elif action.key == "F6":
                    panel.line(submit_row - 1, action.detail())
                else:
                    panel.button(submit_row - 1, action.label, "assist", action.key)
            may_submit = ready() and bool(value.text.strip())
            panel.button(submit_row, submit, "submit", "F9", enabled=may_submit)
            panel.button(bounds.height - 1, "Back", "back", "Esc")
            event, target = self._event(panel, typing=focus == "field")
            if event in _CANCEL or target == "back":
                return None
            if action is not None and (target == "assist" or event == f"key\t{action.key.lower()}"):
                action.run()
                continue
            if event == "key\tenter":
                target = "submit" if focus == "field" else focus
            if target == "submit" and may_submit:
                return value.text
            if target == "field":
                focus = "field"
            elif event in ("key\ttab", "key\tshift_tab"):
                stops = tuple(dict.fromkeys(identity for _, _, _, identity in panel.controls))
                if stops:
                    focus = stops[(stops.index(focus) + _NAVIGATE[event]) % len(stops)] if focus in stops else stops[0]
            elif focus == "field" and event is not None:
                _edit(value, event)

    def review_scope(
        self, path: str, revision: str, *, references: bool, validate_range: Callable[[int, int], bool],
        line_count: int | None = None,
    ) -> tuple[int | None, int | None] | None:
        limits = "" if line_count is None else f"1–{line_count}" if line_count else "No saved lines"
        ranged = False
        value = TextInput(multiline=False)
        focus = "whole"
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus)
            compact = bounds.height < 10
            shallow = bounds.height < 15
            title = "Review saved document"
            panel.line(0, f"{title} · {revision[:7]}" if compact else title)
            if compact:
                row = 1
                if not ranged and limits:
                    panel.line(2, f"Saved lines {limits}" if line_count else limits)
            else:
                for row, line in enumerate(_split(path, max(1, bounds.width))[:1 if shallow else 2], 1):
                    panel.line(row, line)
                panel.line(2 if shallow else 3, "Saved rev " + revision[:7])
                row = 3 if shallow else 5
            whole_label = ("* " if not ranged else "") + ("Whole" if compact else "Whole saved file")
            range_label = ("* " if ranged else "") + ("Range" if compact else "Saved line range")
            panel.button(row, whole_label, "whole", "1")
            panel.button(row if compact else row + 1, range_label, "range", "2", column=15 if compact else 0)
            if ranged:
                field_row = row + (1 if compact else 2 if shallow else 3)
                field_col = 7
                limit_space = _cells(limits) + 2 if compact and limits and bounds.width > 20 else 0
                field_width = max(1, bounds.width - field_col - limit_space)
                rendered = value.render(field_width, 1, native_caret=True)
                field_text = "Lines: " + rendered.rows[0]
                if limit_space:
                    field_text += " " * max(1, bounds.width - _cells(field_text) - _cells(limits)) + limits
                panel.line(field_row, field_text)
                panel.controls.append((field_row, field_col, field_width, "field"))
                if focus == "field" and rendered.cursor is not None:
                    panel.cursor = field_row, field_col + rendered.cursor[1]
            match = _RANGE.fullmatch(value.text.strip())
            start = int(match[1]) if match is not None else None
            end = int(match[2] or match[1]) if match is not None else None
            valid = start is not None and end is not None and start <= end and validate_range(start, end)
            if not compact:
                panel.line(bounds.height - 5, self._summary() if references else "")
                if references:
                    panel.button(bounds.height - 4, "References", "refs", "F6")
                if ranged and value.text and not valid:
                    message = "Select a valid, bounded range of saved document lines."
                    lines = _split(message, bounds.width)
                    rows = (row for row in range(field_row + 1, bounds.height - 2)
                            if row != bounds.height - 4)
                    for row, line in zip(rows, lines):
                        panel.line(row, line)
            label = "Review" if not compact or not ranged or valid else "Enter valid range"
            panel.button(bounds.height - 2, label, "review", "F9", enabled=not ranged or valid)
            panel.button(bounds.height - 1, "Back", "back", "Esc")
            event, target = self._event(panel, typing=focus == "field")
            if event in _CANCEL or target == "back":
                return None
            if references and (target == "refs" or event == "key\tf6"):
                self._references()
                continue
            if event == "key\tenter" and focus not in {"field", "review"}:
                target = focus
            if target == "review" or event == "key\tenter" and focus in {"review", "field"}:
                if not ranged:
                    return None, None
                if valid:
                    return start, end
            if target == "whole":
                ranged, focus = False, "whole"
            elif target == "range":
                ranged, focus = True, "field"
            elif target == "field":
                focus = "field"
            elif event in ("key\ttab", "key\tshift_tab"):
                stops = tuple(dict.fromkeys(identity for _, _, _, identity in panel.controls))
                if stops:
                    focus = stops[(stops.index(focus) + _NAVIGATE[event]) % len(stops)] if focus in stops else stops[0]
            elif focus == "field" and event is not None:
                _edit(value, event)

    def review_comparison(self, path: str, prior: str | None, current: str, confirm: str) -> bool:
        title = "Review saved comparison" if prior is not None else "Review saved revision"
        snapshots = tuple(line for line in (prior, current) if line is not None)
        focus = "back"
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus)
            compact = bounds.height < 10
            lines = [line for snapshot in snapshots for line in _split(snapshot, bounds.width)]
            footer = bounds.height - 2
            if footer <= len(lines):
                return self.page(title, "\n".join((path, *snapshots)), confirm, references=True)
            panel.line(0, title)
            row = 1
            if not compact:
                for line in _split(path, bounds.width)[:max(0, footer - len(lines) - 2)]:
                    panel.line(row, line)
                    row += 1
            for line in lines:
                panel.line(row, line)
                row += 1
            if not compact:
                panel.button(footer - 1, "References", "refs", "F6")
            panel.button(footer, confirm, "confirm", "F9")
            panel.button(bounds.height - 1, "Back", "back", "Esc")
            event, target = self._event(panel)
            if event in _CANCEL or target == "back":
                return False
            if target == "refs" or event == "key\tf6":
                self._references()
                continue
            if event in _NAVIGATE:
                stops = tuple(identity for _, _, _, identity in panel.controls)
                if stops:
                    focus = stops[(stops.index(focus) + _NAVIGATE[event]) % len(stops)] if focus in stops else stops[0]
            if event == "key\tenter":
                target = focus
            if target == "confirm":
                return True
            if target == "back":
                return False

    def page(
        self, title: str, text: str, confirm: str | None = None, *, references: bool = False,
    ) -> bool:
        first = 0
        focus = "back"
        previous = None
        while True:
            bounds = self._host.advice_bounds()
            if confirm is not None and previous != bounds:
                first = 0
            previous = bounds
            panel = AdvicePanel(bounds, focus)
            panel.line(0, title)
            lines = _split(sanitize_terminal_text(text), max(1, bounds.width))
            span = max(1, bounds.height - (4 if references else 3))
            first = min(first, max(0, len(lines) - span))
            for row, line in enumerate(lines[first:first + span], 1):
                panel.line(row, line)
            end = first + span
            if references:
                panel.button(bounds.height - 3, "References", "refs", "F6")
            if end < len(lines):
                panel.button(bounds.height - 2, "Next", "next", "PgDn")
            elif confirm is not None:
                panel.button(bounds.height - 2, confirm, "confirm", "F9")
            elif first > 0:
                panel.button(bounds.height - 2, "Previous", "prev", "PgUp")
            panel.button(bounds.height - 1, "Back" if confirm is None else "Cancel", "back", "Esc")
            event, target = self._event(panel)
            if event in _CANCEL or target == "back":
                return False
            if event in _NAVIGATE:
                stops = tuple(identity for _, _, _, identity in panel.controls)
                if stops:
                    focus = stops[(stops.index(focus) + _NAVIGATE[event]) % len(stops)] if focus in stops else stops[0]
            if event == "key\tenter":
                target = focus
            if references and (target == "refs" or event == "key\tf6"):
                self._references()
                continue
            if confirm is not None and end >= len(lines) and target == "confirm":
                return True
            if target == "back":
                return False
            if end < len(lines) and (target == "next" or event == "key\tpage_down"):
                first += span
            elif first and (target == "prev" or event == "key\tpage_up"):
                first = max(0, first - span)


def _edit(value: TextInput, event: str) -> None:
    kind, _, argument = event.partition("\t")
    if kind == "text" and len(value.text) < _FIELD_LIMIT:
        value.replace_selection(argument)
    elif kind == "key" and argument.removeprefix("shift_") in _CURSOR:
        value.move(argument.removeprefix("shift_"), selecting=argument.startswith("shift_"))
    elif kind == "key" and argument in {"backspace", "delete"}:
        value.delete(argument == "backspace")
    elif kind == "key" and argument in {"ctrl_u", "ctrl_k", "ctrl_w"}:
        value.delete_line_part(argument)
