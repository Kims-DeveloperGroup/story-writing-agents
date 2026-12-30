"""Short-lived terminal Advice forms painted inside an existing editor borrow."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .writing_advice_requests import AdviceRequestSnapshot
from .writing_response_metadata import ResponseMetadata

from terminal_text_input import TextInput

from .interactive_terminal import sanitize_terminal_text
from .writing_editor_advice_panel import (
    AdviceBounds,
    AdvicePanel,
    AdviceTranscript,
    ResponseFooterRow,
    advice_text_rows,
    cell_width,
    history_warning_lines,
    ready_advice,
    split_cells, waiting_advice,
)

__all__ = ["AdviceBounds", "AdvicePanel", "InlineAdvice", "ready_advice"]


_CANCEL = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")
_CURSOR = {"left", "right", "home", "end", "ctrl_a", "ctrl_e"}
_NAVIGATE = {
    "key\ttab": 1, "key\tshift_tab": -1, "key\tdown": 1, "key\tup": -1,
}
_FIELD_LIMIT = 8192
_RANGE = re.compile(r"([1-9][0-9]{0,8})(?:\s*[-–:]\s*([1-9][0-9]{0,8}))?")


class AdviceHost(Protocol):
    """Presentation capability lent by the current editor chrome."""

    def advice_bounds(self) -> AdviceBounds: ...

    def present_advice(self, panel: AdvicePanel, bounds: AdviceBounds) -> bool: ...

    def read_advice_event(self, bounds: AdviceBounds) -> str | None: ...

    def suspend_advice(self) -> str | None: ...


@dataclass(frozen=True, slots=True)
class _PromptAction:
    label: str
    key: str
    detail: Callable[[], str]
    run: Callable[[], None]


@dataclass(frozen=True, slots=True)
class ReferenceChoice:
    action: str
    focus: str | None
    selected: frozenset[str]


@dataclass(slots=True)
class _ReferencePicker:
    range_rows: frozenset[str]
    read_only: bool
    focus: str | None = None


class InlineAdvice:
    """Render one Advice surface at a time; nested forms keep their exact local state."""

    def __init__(self, host: AdviceHost, references: Callable[[], None], summary: Callable[[], str],
                 *, specialist: Callable[[], str] | None = None, confirm_scope: bool = False,
                 more_context: Callable[[], tuple[str, str]] | None = None,
                 more_provider: Callable[[], str] | None = None) -> None:
        self._host = host
        self._references = references
        self._summary = summary
        self._specialist = specialist
        self._confirm_scope = confirm_scope
        self._more_context = more_context
        self._more_provider = more_provider

    def progress(self, title: str, detail: str, *, working: bool = False) -> None:
        for _ in range(2):
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds)
            top = panel.heading(title)
            col = int(not bounds.compact)
            lines = split_cells(detail, bounds.width - col) if detail else []
            if working:
                lines = lines[:max(0, bounds.height - top - 1)]
            for row, line in enumerate(lines, top):
                panel.line(row, line, col=col, role="muted" if working else "ink")
            if working:
                panel.line(top + len(lines), "작업 중…", col=col, role="accent-strong")
            if self._host.present_advice(panel, bounds):
                return

    def _event(self, panel: AdvicePanel, *, typing: bool = False, refresh_on_idle: bool = False) -> tuple[str | None, str | None]:
        if not self._host.present_advice(panel, panel.bounds):
            return "idle", None
        while True:
            event = self._host.read_advice_event(panel.bounds)
            if event in _CANCEL:
                return event, None
            if event == "resize":
                return "idle", None
            if event == "idle" or event.startswith("pointer\t"):
                if self._host.advice_bounds() != panel.bounds:
                    return "idle", None
                if event == "idle":
                    if refresh_on_idle:
                        return event, None
                    continue
            if not event.startswith("pointer\t"):
                target = panel.target(event, typing=typing)
                if event == "key\tf7" or target == "advice" or (event == "key\tenter" and panel.focus == "advice"):
                    return self._host.suspend_advice(), None
                return event, target

            parts = event.split("\t")
            if len(parts) != 5 or not all(p.isascii() and p.isdigit() for p in parts[1:4]):
                continue
            code, col, row = map(int, parts[1:4])
            col, row = col - 1, row - 1
            hit = panel.hit(row, col)
            before = panel.hover, panel.pressed
            if code in (64, 65):
                panel.pressed = None
                if 0 <= row < panel.bounds.height and 0 <= col < panel.bounds.width:
                    return ("key\tpage_up" if code == 64 else "key\tpage_down"), None
            elif code in (32, 33, 34, 35) and parts[4] == "M":
                panel.hover = hit
                if code != 32 or hit != panel.pressed:
                    panel.pressed = None
            elif code == 0 and parts[4] == "M":
                panel.hover = panel.pressed = hit
            elif code == 0 and parts[4] == "m":
                pressed, panel.pressed = panel.pressed, None
                panel.hover = hit
                if pressed is not None and hit == pressed:
                    if hit == "advice":
                        return self._host.suspend_advice(), None
                    return event, hit
            else:
                panel.pressed = None
            if before != (panel.hover, panel.pressed) and not self._host.present_advice(panel, panel.bounds):
                return "idle", None

    def request_timeline(
        self, requests: Callable[[], tuple[AdviceRequestSnapshot, ...]], specialist: str,
        *, saved_history: str | AdviceTranscript = "", reduced_motion: bool = False,
    ) -> str | None:
        scroll = 0
        focus = "back"
        while True:
            snapshots = requests()
            if not snapshots:
                return None
            panel, scroll = waiting_advice(
                self._host.advice_bounds(), snapshots, specialist=specialist, scroll=scroll,
                detail=True, saved_history=saved_history, reduced_motion=reduced_motion, focus=focus,
            )
            event, target = self._event(panel, refresh_on_idle=True)
            if event in _CANCEL or target == "back":
                return None
            if event == "key\tenter":
                target = focus
            if event in _NAVIGATE:
                focus = _move(_focus_order(panel), focus, _NAVIGATE[event])
            if target == "request earlier" or event == "key\tpage_up":
                scroll += 4
            elif target == "request later" or event == "key\tpage_down":
                scroll = max(0, scroll - 4)
            elif target in {"request decision", "request interrupt", "request response",
                            "request sign in", "request code"}:
                return target

    def choose(
        self, title: str, choices: tuple[tuple[str, str], ...], *, initial: str | None = None,
        disabled: frozenset[str] = frozenset(),
        keys: dict[str, str] | None = None, note: str = "",
        secondary: dict[str, str] | None = None, compact_labels: dict[str, str] | None = None,
        history_warning: str = "", response_metadata: ResponseMetadata | None = None,
    ) -> str | None:
        if title == "에이전트 메뉴":
            order = {"history": 0, "conversations": 1, "auth": 2}
            choices = tuple(sorted(choices, key=lambda entry: order.get(entry[0], len(order))))
        keys = keys or {}
        return self._choices(
            title, choices, initial, disabled, keys, None, 0, note, secondary, compact_labels, history_warning,
            response_metadata=response_metadata,
        )

    def references(
        self, choices: tuple[tuple[str, str], ...], selected: frozenset[str], limit: int,
    ) -> frozenset[str] | None:
        marked = set(selected)
        result = self._choices("참고 자료 선택", choices, None, frozenset(), {}, marked, limit, "")
        return frozenset(marked) if result == "use" else None

    def ranged_references(
        self, choices: tuple[tuple[str, str], ...], selected: frozenset[str], limit: int, *,
        initial: str | None = None, secondary: dict[str, str], compact_labels: dict[str, str],
        range_rows: frozenset[str], read_only: bool, note: str = "",
    ) -> ReferenceChoice | None:
        """Borrow the existing marked picker with two scoped row actions."""
        picker = _ReferencePicker(range_rows, read_only)
        marked = set(selected)
        if read_only:
            note = "진행 중 (보기만 가능)"
        result = self._choices("참고 자료 선택", choices, initial, frozenset(), {}, marked, limit, note,
                               secondary, compact_labels, reference_picker=picker)
        return ReferenceChoice(result, picker.focus, frozenset(marked)) if result is not None else None

    def _choices(
        self, title: str, choices: tuple[tuple[str, str], ...], initial: str | None,
        disabled: frozenset[str], keys: dict[str, str], marked: set[str] | None, limit: int, note: str,
        secondary: dict[str, str] | None = None, compact_labels: dict[str, str] | None = None,
        history_warning: str = "", *, reference_picker: _ReferencePicker | None = None,
        response_metadata: ResponseMetadata | None = None,
    ) -> str | None:
        names = dict(choices)
        allowed = tuple(identity for identity in names if identity not in disabled)
        focus = initial if initial in allowed else next(iter(allowed), "use" if marked is not None else "back")
        implicit_focus = True
        first = note_first = 0
        previous_bounds = None
        read_only = reference_picker is not None and reference_picker.read_only
        range_actions = reference_picker is not None and not read_only
        while True:
            bounds = self._host.advice_bounds()
            if reference_picker is not None and focus in names:
                reference_picker.focus = focus
            panel = AdvicePanel(bounds, focus, implicit_focus=implicit_focus)
            h, w = bounds.height, bounds.width
            compact, tall = bounds.short, not bounds.short and h >= 24
            start = panel.heading("더 보기" if title == "에이전트 메뉴" else title, outline=reference_picker is not None)
            footer_h, submit_y, back_y = _footer(bounds)
            if tall and (title == "전문가" or marked is not None):
                button_h, stride = 4, 5
            elif tall:
                button_h, stride = 3, 4
            elif not compact:
                button_h, stride = 2, 3
            else:
                button_h, stride = 1, 2 if compact and title == "전문가" else 1
            top = start + int(tall or compact or title == "전문가" or marked is not None)
            if title == "전문가" and not compact:
                panel.line(start, "전문가를 선택하세요", col=1, role="muted")
            if marked is not None and not compact:
                panel.line(start, "저장된 파일 선택", col=1, role="muted")
            if compact and title == "에이전트 메뉴" and h >= 10:
                status, latest = self._more_context() if self._more_context else ("미확인", "")
                provider = self._more_provider() if self._more_provider else "Codex"
                panel.line(2, "제공자: " + provider + " (" + status + ")", role="muted")
                panel.line(4, "최근 응답: " + (latest or "응답 없음"), role="muted")
                top = 5
            bottom = submit_y - 1 - int(range_actions) if marked is not None else back_y
            if history_warning:
                col = int(not compact)
                warnings = history_warning_lines(history_warning, w - col, max_rows=2 if tall else 1)
                for offset, line in enumerate(warnings):
                    panel.line(start + offset, line, col=col, role="warning")
                top = max(top, start + len(warnings))
            note_text = (note, response_metadata) if response_metadata is not None else note
            note_lines = advice_text_rows(note_text, w - int(not compact)) if note_text else []
            note_count = min(4, len(note_lines), max(0, bottom - top - button_h - 1))
            for i, line in enumerate(note_lines[note_first:note_first + note_count]):
                panel.content_line(top + i, line, col=int(not compact))
            top += note_count
            available = bottom - top
            count = max(1, min(panel.keys.capacity, (available - button_h) // stride + 1))
            paged = len(choices) > count or bool(note_lines and note_count < len(note_lines))
            if paged:
                available -= 1
                count = max(1, min(panel.keys.capacity, (available - button_h) // stride + 1))
            if bounds != previous_bounds and focus in names:
                offset = tuple(names).index(focus)
                if not first <= offset < first + count:
                    first = offset // count * count
            previous_bounds = bounds
            first = min(first, max(0, len(choices) - count))
            for i, (identity, label) in enumerate(choices[first:first + count]):
                checked = identity in marked if marked is not None else None
                selected = identity == initial or (not compact and marked is not None and (checked or focus == identity))
                subtitle = secondary.get(identity) if secondary else None
                if button_h == 1 and compact_labels is not None:
                    label = compact_labels.get(identity, label)
                multi = subtitle is not None and button_h >= 2
                row = top + i * stride
                panel.button(row, label, identity, keys.get(identity), enabled=identity not in disabled,
                             selected=selected, checked=checked, height=button_h, label_row=0 if multi else None,
                             key_row=0 if multi else 2 if button_h == 4 else 1 if button_h == 2 else None)
                if multi:
                    lines = subtitle.splitlines()
                    narrow_side = not bounds.short and w < 26
                    if narrow_side and len(lines) == 1 and cell_width(lines[0]) > w and button_h > 2:
                        original = lines[0]
                        lines = split_cells(original, w - 2, wrap_words=True)
                        if len(lines) > button_h - 1:
                            lines = split_cells(original, w, wrap_words=True)
                    for offset, line in enumerate(lines[:button_h - 1], 1):
                        col = int(not bounds.compact) + 2
                        width = max(1, w - int(not bounds.compact) - 4)
                        if narrow_side and cell_width(line) > width:
                            # Reclaim only the padding needed to keep the history category readable.
                            col = min(1, max(0, w - cell_width(line)))
                            width = max(w - 2, min(cell_width(line), w - col))
                        panel.line(row + offset, line, col=col, width=width,
                                   role="selected" if selected else "paper")
            if marked is not None:
                preferred_y = 16 if tall else 4 if compact else submit_y - 1
                count_y = min(submit_y - 1, max(preferred_y, top + (min(count, len(choices)) - 1) * stride + button_h))
                if paged:
                    count_y = submit_y - 1
                panel.line(count_y, f"{len(marked)} 선택됨", col=int(not compact), role="muted")
                label = "참고 자료 변경 불가" if read_only else "참고 자료 사용"
                panel.button(submit_y, label, "use", None if read_only else "F9", enabled=not read_only,
                             height=footer_h, primary=True)
            can_range = range_actions and reference_picker.focus in reference_picker.range_rows
            can_add_range = can_range and len(marked) < limit
            if range_actions:
                left = int(not bounds.compact)
                half = (w - left - 1) // 2
                panel.button(submit_y - 2, "범위 변경", "change_range", "F4", column=left, width=half,
                             enabled=can_range)
                panel.button(submit_y - 2, "범위 추가", "add_range", "F5", column=left + half + 1, width=half,
                             enabled=can_add_range)
            can_next_note = bool(note_count and note_first + note_count < len(note_lines))
            can_next = can_next_note or first + count < len(choices)
            can_prev = bool(note_first or first)
            if paged:
                _page_buttons(panel, bottom - 1, can_prev, can_next)
            panel.button(back_y, "뒤로", "back", "Esc", height=footer_h)
            event, target = self._event(panel)
            if event == "key\tenter" or marked is not None and event == "text\t ":
                target = focus
            if event in _CANCEL or target == "back":
                return None
            if can_next and (event == "key\tpage_down" or target == "next"):
                if can_next_note:
                    note_first = min(note_first + note_count, len(note_lines) - note_count)
                else:
                    first = min(first + count, len(choices) - count)
                    focus = next((s for s, _ in choices[first:first + count] if s in allowed), "back")
                    implicit_focus = False
                continue
            if can_prev and (event == "key\tpage_up" or target == "prev"):
                if first:
                    first = max(0, first - count)
                    focus = next((s for s, _ in choices[first:first + count] if s in allowed), "back")
                    implicit_focus = False
                else:
                    note_first = max(0, note_first - note_count)
                continue
            if event in _NAVIGATE:
                implicit_focus = False
                extras = tuple(identity for identity in _focus_order(panel) if identity not in names)
                stops = (*allowed, *extras)
                focus = _move(stops, focus, _NAVIGATE[event])
                if focus in names:
                    offset = tuple(names).index(focus)
                    if not first <= offset < first + count:
                        first = offset
                continue
            if (target == "change_range" and can_range) or (target == "add_range" and can_add_range):
                return target
            if target == "use" and not read_only:
                return target
            if target in allowed and not read_only:
                if marked is None:
                    return target
                focus = target
                if target in marked:
                    marked.remove(target)
                elif len(marked) < limit:
                    marked.add(target)

    def prompt(
        self, title: str, *, default: str | None, field: str | None, submit: str, references: bool,
        secret: bool = False,
    ) -> str | None:
        action = _PromptAction("참고 자료 선택", "F6", self._summary, self._references) if references else None
        return self._form(title, default=default, field=field, submit=submit, action=action, secret=secret)

    def new_conversation(
        self, specialists: tuple[tuple[str, str], ...], selected: str | None,
    ) -> tuple[str, str] | None:
        labels = dict(specialists)
        specialist = selected if selected in labels else None

        def choose_specialist() -> None:
            nonlocal specialist
            replacement = self.choose("전문가", specialists, initial=specialist)
            if replacement is not None:
                specialist = replacement

        action = _PromptAction("전문가", "F3", lambda: labels.get(specialist, "전문가 선택"), choose_specialist)
        title = self._form("새 대화", default=None, field="제목", submit="생성", action=action,
                           ready=lambda: specialist is not None)
        return (title, specialist) if title is not None and specialist is not None else None

    def _form(
        self, title: str, *, default: str | None, field: str | None, submit: str, action: _PromptAction | None,
        ready: Callable[[], bool] = lambda: True, secret: bool = False,
    ) -> str | None:
        initial = (default or "").replace("\r", " ").replace("\n", " ")
        value = TextInput(initial, len(initial), multiline=False)
        focus = "field"
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus)
            compact, tall = bounds.short, not bounds.short and bounds.height >= 24
            details = panel.heading(title)
            footer_h, submit_y, back_y = _footer(bounds)
            if not bounds.compact and self._specialist:
                panel.line(details, self._specialist(), col=1, role="accent")
            field_y = 3 if bounds.bottom else 2 if compact else details + (3 if tall else 2)
            field_h = 3 if tall else 1
            panel.line(field_y - 1, (field or "입력") if compact else (field or "입력").upper(),
                       col=int(not compact), role="muted" if compact else "caption")
            left, inset = (0, 0) if compact else (1, 1)
            width = max(1, bounds.width - left - inset * 2)
            for i in range(field_h):
                panel.line(field_y + i, " " * (bounds.width - left), col=left, role="paper")
                panel.controls.append((field_y + i, left, bounds.width - left, "field"))
            visible = value.render(width * field_h, 1, native_caret=True)
            displayed = "".join(" " if character == " " else "•" for character in visible.rows[0]) if secret else visible.rows[0]
            lines = split_cells(displayed, width)
            for i, line in enumerate(lines[:field_h]):
                panel.line(field_y + i, line, col=left + inset, role="paper", width=width)
            if focus == "field" and visible.cursor is not None:
                col, row = visible.cursor[1], 0
                for line in lines[:-1]:
                    if col < cell_width(line):
                        break
                    col -= cell_width(line)
                    row += 1
                if row < field_h and 0 <= field_y + row < bounds.height:
                    panel.cursor = field_y + row, left + inset + min(width - 1, col)
            if action is not None:
                if bounds.bottom:
                    action_y = field_y + field_h
                else:
                    action_y = 4 if compact else 14 if tall else max(field_y + field_h, submit_y - 4)
                action_h = 3 if tall else 1
                panel.button(action_y, action.label, "assist", action.key,
                             height=action_h, label_row=1 if tall else 0, key_row=2 if tall else 0)
                panel.line(action_y + action_h, action.detail(), col=int(not compact), role="muted")
            may_submit = ready() and bool(value.text.strip())
            panel.button(submit_y, submit, "submit", "F9", enabled=may_submit, height=footer_h, primary=True)
            panel.button(back_y, "뒤로", "back", "Esc", height=footer_h)
            event, target = self._event(panel, typing=focus == "field")
            if event == "key\tenter":
                target = "submit" if focus == "field" else focus
            if event in _CANCEL or target == "back":
                return None
            if action is not None and (target == "assist" or event == f"key\t{action.key.lower()}"):
                action.run()
                continue
            if target == "submit" and may_submit:
                return value.text
            if target == "field":
                focus = "field"
            elif event in ("key\ttab", "key\tshift_tab"):
                focus = _move(_focus_order(panel), focus, _NAVIGATE[event])
            elif focus == "field" and event is not None:
                _edit(value, event)

    def reference_scope(
        self, path: str, revision: str, line_count: int, *,
        current: tuple[int, int] | None = None, adding: bool = False,
    ) -> tuple[int | None, int | None] | None:
        return self.review_scope(
            path, revision, references=False, validate_range=lambda start, end: end <= line_count,
            line_count=line_count, source_label=path.rsplit("/", 1)[-1],
            reference=True, current=current, adding=adding,
        )

    def review_scope(
        self, path: str, revision: str, *, references: bool, validate_range: Callable[[int, int], bool],
        line_count: int | None = None, source_label: str | None = None, reference: bool = False,
        current: tuple[int, int] | None = None, adding: bool = False,
    ) -> tuple[int | None, int | None] | None:
        limits = "" if line_count is None else f"1–{line_count}" if line_count else "저장된 줄 없음"
        ranged = current is not None or adding
        value = TextInput(f"{current[0]}–{current[1]}" if current is not None else "", multiline=False)
        focus = "field" if ranged else "whole"
        implicit_focus = True
        while True:
            bounds = self._host.advice_bounds()
            compact, tall = bounds.short, not bounds.short and bounds.height >= 24
            panel = AdvicePanel(bounds, focus, implicit_focus=implicit_focus)
            top = panel.heading("참고 자료 범위" if reference else "저장본 검토", outline=reference)
            footer_h, submit_y, back_y = _footer(bounds)
            col = int(not compact)
            filename = path.rsplit("/", 1)[-1]
            source = filename.removesuffix(".md").replace("_", " ").replace("-", " ")
            source = source_label or source[:1].upper() + source[1:]
            expanded = bounds.bottom or compact and bounds.height >= 10
            if expanded:
                panel.line(2, "저장된 원본: " + source, role="muted")
                panel.line(4, "선택한 줄 범위" if ranged else "전체 저장본", role="ink")
            else:
                panel.line(top, "저장됨 " + source, col=col, role="muted")
            if compact:
                whole_y, range_y, refs_y = (5, 5, submit_y - 1) if expanded else (2, 3, submit_y - 1)
            elif tall:
                whole_y, range_y, refs_y = (8, 10, 16) if ranged else (10, 13, 16)
                if not ranged:
                    panel.line(9, "검토 범위", col=col, role="caption")
            else:
                whole_y, range_y, refs_y = top + 1, top + 3, submit_y - 2
            slot = 1 if compact else 2
            if expanded:
                half = (bounds.width - 1) // 2
                panel.button(whole_y, "전체", "whole", "1", width=half, selected=not ranged)
                panel.button(range_y, "줄", "range", "2", column=half + 1, selected=ranged)
            else:
                panel.button(whole_y, "전체 저장본", "whole", "1", selected=not ranged,
                             height=slot, label_row=0, key_row=slot - 1)
                panel.button(range_y, "선택한 줄 범위", "range", "2", selected=ranged,
                             height=slot, label_row=0, key_row=slot - 1)
            match = _RANGE.fullmatch(value.text.strip())
            start = int(match[1]) if match else None
            end = int(match[2] or match[1]) if match else None
            valid = start is not None and end is not None and start <= end and validate_range(start, end)
            if ranged:
                field_y = 3 if expanded else range_y + slot
                caption = "줄: "
                x = col + cell_width(caption)
                width = max(1, bounds.width - x)
                rendered = value.render(width, 1, native_caret=True)
                panel.line(field_y, caption + rendered.rows[0], col=col, role="paper")
                panel.controls.append((field_y, col, bounds.width - col, "field"))
                if focus == "field" and rendered.cursor is not None and field_y < bounds.height:
                    panel.cursor = field_y, min(bounds.width - 1, x + rendered.cursor[1])
                if reference and not valid:
                    if not line_count:
                        error = "저장된 줄이 없습니다."
                    elif start is not None and end is not None and start > end:
                        error = "끝 줄을 시작 줄 이상으로."
                    elif match:
                        error = f"{limits} 안에서 줄을 선택하세요."
                    else:
                        error = "줄 범위를 숫자로 입력하세요."
                    panel.line(4 if expanded else field_y + 1, error, col=col, role="warning")
                elif expanded and value.text and not valid:
                    panel.line(4, f"유효 범위: {limits}" if limits else "유효한 줄 범위를 입력하세요", role="warning")
                elif value.text and not valid:
                    message = ("유효 범위: " + limits) if compact else "저장된 줄에서 유효한 범위를 선택하세요."
                    for i, line in enumerate(split_cells(message, bounds.width - col)[:max(0, refs_y - field_y - 1)]):
                        panel.line(field_y + 1 + i, line, col=col, role="disabled")
                elif reference and expanded and limits:
                    panel.line(4, "저장된 줄 " + limits, role="muted")
                elif limits and not expanded:
                    panel.line(field_y + 1, "저장된 줄 " + limits, col=col, role="muted")
            if references:
                if not tall and not compact and bounds.width < 29:
                    panel.button(refs_y, "참고 자료 선택", "refs", "F6", height=2, label_row=0, key_row=1)
                else:
                    panel.button(refs_y, "참고 자료 선택", "refs", "F6", height=slot, label_row=0, key_row=slot - 1)
            confirm = self._confirm_scope and not bounds.compact and not reference
            invalid_reference = reference and ranged and not valid
            submit = "계속" if confirm else "저장본 검토"
            if reference:
                submit = "범위 적용 불가" if invalid_reference else "범위 적용"
            panel.button(submit_y, submit, "review", None if invalid_reference else "F9",
                         enabled=not ranged or valid, height=footer_h, primary=True)
            panel.button(back_y, "취소" if compact else "뒤로", "back", "Esc", height=footer_h)
            event, target = self._event(panel, typing=focus == "field")
            if event in _CANCEL or target == "back":
                return None
            if references and (target == "refs" or event == "key\tf6"):
                self._references()
                continue
            if event == "key\tenter":
                target = "review" if focus == "field" else focus
            if target == "review" and (not ranged or valid):
                result = (start, end) if ranged else (None, None)
                if confirm:
                    scope = f"저장된 줄 {start}–{end}" if ranged else "전체 파일"
                    if not self._confirm_saved(source, revision, scope):
                        return None
                return result
            if target == "whole":
                ranged, focus = False, "whole"
            elif target == "range":
                ranged, focus = True, "field"
            elif target == "field":
                focus = "field"
            elif event in ("key\ttab", "key\tshift_tab"):
                focus = _move(_focus_order(panel), focus, _NAVIGATE[event])
                implicit_focus = False
            elif focus == "field" and event is not None:
                _edit(value, event)

    def _confirm_saved(self, source: str, revision: str, scope: str) -> bool:
        focus = "back"
        implicit_focus = True
        while True:
            bounds = self._host.advice_bounds()
            panel = AdvicePanel(bounds, focus, implicit_focus=implicit_focus)
            top = panel.heading("저장본 검토")
            footer_h, submit_y, back_y = _footer(bounds)
            col = int(not bounds.compact)
            start = top if bounds.short else top + 1
            step = 1 if bounds.short else 2
            panel.line(start, "저장본", col=col, role="accent" if bounds.compact else "heading")
            panel.line(start + step, scope, col=col, role="ink" if bounds.compact else "muted")
            panel.line(start + step * 2, source, col=col)
            panel.line(start + step * 2 + 1, revision[:12], col=col, role="muted")
            panel.button(submit_y, "저장본 검토", "confirm", "F9", height=footer_h, primary=True)
            panel.button(back_y, "취소", "back", "Esc", height=footer_h)
            event, target = self._event(panel)
            if event == "key\tenter":
                target = focus
            if event in _CANCEL or target == "back":
                return False
            if target == "confirm":
                return True
            if event in _NAVIGATE:
                focus = _move(_focus_order(panel), focus, _NAVIGATE[event])
                implicit_focus = False

    def review_comparison(self, path: str, prior: str | None, current: str, confirm: str) -> bool:
        title = "저장본 비교 검토" if prior is not None else "저장된 버전 검토"
        snapshots = (path, prior, current) if prior is not None else (path, current)
        return self.page(title, "\n".join(snapshots), confirm, references=True)

    def page(
        self, title: str, text: str | AdviceTranscript, confirm: str | None = None, *,
        references: bool = False, history_warning: str = "",
    ) -> bool:
        first = 0
        focus = "back"
        previous = None
        lines: list[str | ResponseFooterRow] = []
        wrapped_width = None
        while True:
            bounds = self._host.advice_bounds()
            if confirm is not None and previous != bounds:
                first = 0
            previous = bounds
            panel = AdvicePanel(bounds, focus)
            start = top = panel.heading(title)
            footer_h, submit_y, back_y = _footer(bounds)
            col = int(not bounds.compact)
            if not bounds.compact and bounds.height >= 24:
                top += 2
            width = max(1, bounds.width - col)
            if history_warning:
                warnings = history_warning_lines(history_warning, width, max_rows=2 if not bounds.compact and bounds.height >= 24 else 1)
                for offset, line in enumerate(warnings):
                    panel.line(start + offset, line, col=col, role="warning")
                top = max(top, start + len(warnings))
            if width != wrapped_width:
                lines = advice_text_rows(text, width)
                wrapped_width = width
            refs_height = 2 if not bounds.compact and bounds.width < 29 else 1
            end = submit_y
            if references:
                end -= refs_height
                panel.button(end, "참고 자료 선택", "refs", "F6",
                             height=refs_height, label_row=0, key_row=refs_height - 1)
            paged = len(lines) > end - top
            span = max(1, end - top - int(paged))
            first = min(first, max(0, len(lines) - span))
            for i, line in enumerate(lines[first:first + span]):
                panel.content_line(top + i, line, col=col)
            more = first + span < len(lines)
            if paged:
                _page_buttons(panel, end - 1, first > 0, more)
            if confirm:
                panel.button(submit_y, confirm, "confirm", "F9", height=footer_h, primary=True, enabled=not more)
            panel.button(back_y, "취소" if confirm else "뒤로", "back", "Esc", height=footer_h)
            event, target = self._event(panel)
            if event == "key\tenter":
                target = focus
            if event in _CANCEL or target == "back":
                return False
            if event in _NAVIGATE:
                focus = _move(_focus_order(panel), focus, _NAVIGATE[event])
            if references and (target == "refs" or event == "key\tf6"):
                self._references()
            elif confirm and not more and target == "confirm":
                return True
            elif more and (target == "next" or event == "key\tpage_down"):
                first += span
            elif first and (target == "prev" or event == "key\tpage_up"):
                first = max(0, first - span)


def _footer(bounds: AdviceBounds) -> tuple[int, int, int]:
    height = 3 if not bounds.compact and bounds.height >= 24 else 1
    back = bounds.height - height
    submit = back - height - int(bounds.compact and bounds.height >= 8)
    return height, submit, back


def _move(stops: tuple[str, ...], current: str, delta: int) -> str:
    if not stops:
        return current
    if current not in stops:
        return stops[0]
    return stops[(stops.index(current) + delta) % len(stops)]


def _focus_order(panel: AdvicePanel) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name for _, _, _, name in panel.controls))


def _page_buttons(panel: AdvicePanel, row: int, prev: bool, next_page: bool) -> None:
    left = int(not panel.bounds.compact)
    width = panel.bounds.width - left
    if prev and next_page:
        first = (width - 1) // 2
        panel.button(row, "이전" if width >= 29 else "↑", "prev", "PgUp", column=left, width=first)
        panel.button(row, "다음" if width >= 29 else "↓", "next", "PgDn", column=left + first + 1)
    elif prev:
        panel.button(row, "이전", "prev", "PgUp")
    elif next_page:
        panel.button(row, "다음", "next", "PgDn")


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
