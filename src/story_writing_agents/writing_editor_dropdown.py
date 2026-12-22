"""Cell-aligned menu bar and dropdowns on a borrowed Story terminal."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from terminal_text_input import editor_display_width

from .interactive_terminal import sanitize_terminal_text
from .interactive_terminal.action_shortcuts import ActionShortcuts

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorTerminal


MENU_NAMES = ("File", "Documents", "Tools")
_MENU_LABELS = ("파일", "문서", "도구")
_CONTROL_KEYS = ("Ctrl+X", "Ctrl+G", "Ctrl+R")
_FUNCTION_KEYS = ("F10", "F2", "F8")


@dataclass(frozen=True, slots=True)
class MenuHeading:
    name: str
    column: int
    face: str
    key: str
    label: str


def menu_has_frame(size: tuple[int, int]) -> bool:
    columns, rows = size
    return columns >= 37 and rows >= 12


def menu_row(size: tuple[int, int]) -> int:
    return 2 if menu_has_frame(size) else 1


def menu_headings(columns: int, active: str | None) -> list[MenuHeading]:
    """Return adjoining label regions; the cell between them is a neutral divider."""
    compact = columns < 64
    keys = _FUNCTION_KEYS if compact else _CONTROL_KEYS
    column = (2 if compact else 3) if columns >= 37 else 0
    result = []
    for name, label, key in zip(MENU_NAMES, _MENU_LABELS, keys):
        badge = (" " + key if compact else f" <{key}>") if columns >= 34 else ""
        face = (">" if name == active else " ") + label + badge
        if column + _width(face) <= columns - 1:
            result.append(MenuHeading(name, column, face, key, label))
        column += _width(face) + 1
    return result


def menu_edge(headings: list[MenuHeading], *, top: bool) -> str:
    horizontal = ("┌", "┬", "┐") if top else ("└", "┴", "┘")
    segments = ["─" * _width(item.face) for item in headings]
    return horizontal[0] + horizontal[1].join(segments) + horizontal[2]


@dataclass(frozen=True, slots=True)
class MenuBounds:
    left: int
    top: int
    width: int
    height: int


def _width(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _fit(text: str, width: int) -> str:
    if _width(text) > width:
        used = 0
        for index, character in enumerate(text):
            used += _width(character)
            if used > width - _width("…"):
                text = text[:index] + "…"
                break
    return text + " " * (width - _width(text))


def _pointer_target(
    x: int, y: int, heading_row: int, bounds: MenuBounds, headings: list[MenuHeading], enabled: list[int],
    start: int, stop: int, count: int,
) -> str | None:
    if headings:
        left = headings[0].column - 1
        right = headings[-1].column + _width(headings[-1].face)
        if left <= x <= right:
            if y == heading_row:
                return next((h.name for h in headings if h.column <= x < h.column + _width(h.face)), None)
            if bounds.top > heading_row + 1 and y in (heading_row - 1, heading_row + 1):
                return None
    if not (bounds.left <= x < bounds.left + bounds.width and bounds.top <= y < bounds.top + bounds.height):
        return "outside"
    if x in (bounds.left, bounds.left + bounds.width - 1):
        return None
    index = start + y - bounds.top - 1
    if start <= index < stop and index in enabled:
        return str(index)
    if y == bounds.top + bounds.height - 2:
        if start == 0 and stop == count:
            return "back"
        if stop == count or start > 0 and x < bounds.left + 7:
            return "prev"
        return "next"
    return None


def read_dropdown(
    host: EditorTerminal,
    menu: str,
    options: Sequence[tuple[str, bool, str | None]],
    present: Callable[[tuple[int, int], MenuBounds, list[str], str], bool],
    *,
    current: int | None = None,
    initial: int | None = None,
    submenu: bool = False,
    visible_count: Callable[[tuple[int, int]], int] | None = None,
    anchor: tuple[int, int] | None = None,
) -> str | int | None:
    """Read a menu bar dropdown or a standalone dropdown at a physical anchor."""
    standalone = anchor is not None
    anchor_size = host.terminal_size() if standalone else None
    focus = initial
    labels = [sanitize_terminal_text(label).replace("\n", " ") for label, _, _ in options]
    widths = [_width(label) + len(key or "1") + 9 for label, _, key in options]
    menu_keys = ActionShortcuts[str]()
    for name, control, function in zip(MENU_NAMES, _CONTROL_KEYS, _FUNCTION_KEYS):
        menu_keys.bind(name, control)
        menu_keys.bind(name, function)
    pressed = None
    painted = None
    pending_key = None
    while True:
        size = host.terminal_size()
        if anchor_size is not None and size != anchor_size:
            return None
        columns, height = size
        count = visible_count(size) if visible_count is not None else len(options)
        enabled = [index for index, (_, active, _) in enumerate(options[:count]) if active]
        if not enabled:
            return None
        if focus not in enabled:
            focus = enabled[0]
        show_current = current is not None and current < count
        widest = max(widths[:count]) + int(show_current)
        headings = [] if standalone else menu_headings(columns, menu)
        row = menu_row(size)
        top = row + (2 if menu_has_frame(size) else 1)
        heading = next((item for item in headings if item.name == menu), None)
        left = heading.column - 1 if heading else 0
        if anchor is not None:
            left, top = anchor
        width = min(max(1, columns - 1), max(17, min(52, widest)))
        left = max(0, min(left, columns - 1 - width))
        interior = max(1, width - 2)
        capacity = max(1, min(ActionShortcuts.capacity, height - top - 3))
        if columns <= 40 and count > capacity:
            capacity = min(capacity, 5)
        start = focus // capacity * capacity
        stop = min(count, start + capacity)
        bindings = ActionShortcuts[str]()
        rows = ["┌" + "─" * interior + "┐"]
        for index in range(start, stop):
            label, active, key = options[index]
            badge = bindings.bind(str(index), key) if active and not standalone else None
            marker = ">" if index == focus else " "
            marked = ("*" if index == current else " ") if show_current else ""
            suffix = " <" + badge + ">" if badge else ""
            label_width = max(1, interior - 4 - len(marked) - len(suffix))
            line = " " + marker + marked + " " + _fit(label, label_width) + suffix + " "
            rows.append("│" + _fit(line, interior) + "│")
        pages = (count + capacity - 1) // capacity
        footer = "Esc 뒤로" if submenu else "Esc 닫기"
        if pages > 1:
            nav = "/".join(key for key, show in (("PgUp", start > 0), ("PgDn", stop < count)) if show)
            footer = nav + "  " + str(start // capacity + 1) + "/" + str(pages)
        if not standalone or pages > 1:
            rows.append("│" + _fit(" " + footer, interior) + "│")
        rows.append("└" + "─" * interior + "┘")
        bounds = MenuBounds(left, top, width, len(rows))
        geometry = size, focus
        usable = width >= 8 and height >= top + 4
        if painted != geometry:
            pressed = None
            if not usable:
                bounds = MenuBounds(0, min(top, max(0, height - 1)), max(1, columns - 1), 1)
                rows = [_fit("Esc 닫기", bounds.width)]
            if not present(size, bounds, rows, menu):
                continue
            painted = geometry
        event = pending_key if pending_key is not None else host.read_event()
        pending_key = None
        if event is None or event in ("key\teof", "key\tinterrupt"):
            return None
        if event == "key\tescape":
            return "Documents" if submenu else None
        if host.terminal_size() != size:
            if standalone:
                return None
            painted = pressed = None
            # Hit coordinates belong to the old frame. Interpret a key on the repainted menu.
            if event.startswith(("key\t", "text\t")):
                pending_key = event
            continue
        next_menu = None if standalone else menu_keys.resolve(event, allow_text=False)
        if not standalone and event in ("key\tleft", "key\tright"):
            direction = -1 if event == "key\tleft" else 1
            return MENU_NAMES[(MENU_NAMES.index(menu) + direction) % len(MENU_NAMES)]
        if next_menu is not None:
            return next_menu if next_menu != menu else None
        if not usable:
            continue
        target = bindings.resolve(event)
        if not event.startswith("pointer\t") and event != "idle":
            pressed = None
        if event.startswith("pointer\t"):
            pieces = event.split("\t")
            if len(pieces) != 5 or not (pieces[2].isdigit() and pieces[3].isdigit()):
                continue
            x, y = int(pieces[2]) - 1, int(pieces[3]) - 1
            if pieces[1] in {"32", "33", "34", "35"} and pieces[4] == "M":
                pointer = _pointer_target(x, y, row, bounds, headings, enabled, start, stop, count)
                if pieces[1] != "32" or pointer != pressed:
                    pressed = None
                continue
            if pieces[1] in {"64", "65"} and pieces[4] == "M":
                pressed = None
                event = "key\tup" if pieces[1] == "64" else "key\tdown"
            elif pieces[1] == "0" and pieces[4] in {"M", "m"}:
                pointer = _pointer_target(x, y, row, bounds, headings, enabled, start, stop, count)
                if pieces[4] == "M":
                    pressed = pointer
                    continue
                target = pointer if pressed == pointer else None
                pressed = None
                if target in MENU_NAMES:
                    return None if target == menu else target
                if target == "outside":
                    return None
                if target == "back":
                    return "Documents" if submenu else None
        if target is not None and target.isdigit():
            return int(target)
        if event == "key\tenter":
            return focus
        if event in ("key\tup", "key\tshift_tab", "key\tdown", "key\ttab"):
            step = -1 if event in ("key\tup", "key\tshift_tab") else 1
            focus = enabled[(enabled.index(focus) + step) % len(enabled)]
        elif event == "key\thome":
            focus = enabled[0]
        elif event == "key\tend":
            focus = enabled[-1]
        elif event == "key\tpage_down" or target == "next":
            focus = next((i for i in enabled if i >= stop), focus)
        elif event == "key\tpage_up" or target == "prev":
            focus = next((i for i in enabled if max(0, start - capacity) <= i < start), focus)
