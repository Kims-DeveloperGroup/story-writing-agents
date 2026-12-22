"""Paint the Story workspace lobby and transition waits on a borrowed terminal view."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from itertools import groupby
from os.path import commonprefix
from pathlib import Path
from textwrap import wrap
from threading import Event, Thread
from typing import TYPE_CHECKING, TypeVar

from terminal_text_input import TextInput, editor_display_width

from .interactive_terminal import (
    ExternalViewUnavailableError,
    InteractiveExternalViewer,
    InteractiveSemanticOutput,
    InteractiveTerminal,
    MenuTheme,
    Notice,
    sanitize_terminal_text,
)
from .interactive_terminal.action_shortcuts import ActionShortcuts
from .writing_request_progress import RequestProgress

if TYPE_CHECKING:
    from .interactive_terminal._external_view import ExternalViewerHost


@dataclass(frozen=True, slots=True)
class LobbySession:
    identity: str
    state: str
    ready: bool
    details: str = ""


@dataclass(frozen=True, slots=True)
class LobbySelection:
    action: str
    session_id: str | None = None
    first: int = 0
    workspace_path: Path | None = None


@dataclass(frozen=True, slots=True)
class LobbySettings:
    language: str
    progress: bool
    timeout_seconds: int = 60


@dataclass(frozen=True, slots=True)
class _Control:
    selection: LobbySelection
    row: int
    column: int
    width: int


@dataclass(slots=True)
class _Cell:
    text: str = " "
    ink: str = "ink"
    surface: str = "canvas"


_INK = {
    MenuTheme.LIGHT: {"ink": 17, "muted": 60, "accent": 26, "ready": 23, "warning": 89, "focus": 26},
    MenuTheme.DARK: {"ink": 255, "muted": 249, "accent": 111, "ready": 115, "warning": 222, "focus": 117},
}
_SURFACE = {
    MenuTheme.LIGHT: {"canvas": 231, "side": 255, "paper": 255, "focus": 189},
    MenuTheme.DARK: {"canvas": 233, "side": 234, "paper": 234, "focus": 24},
}
_NAVIGATION = {
    "key\ttab": 1, "key\tshift_tab": -1, "key\tup": -1, "key\tdown": 1,
    "key\tleft": -1, "key\tright": 1,
}


def _cells(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _workspace_path(root: Path, width: int) -> str:
    try:
        path = "~/" + str(root.relative_to(Path.home()))
    except ValueError:
        path = str(root)
    path = sanitize_terminal_text(path).replace("\n", " ")
    if _cells(path) <= width:
        return path
    occupied = _cells("…")
    for index in range(len(path) - 1, -1, -1):
        occupied += _cells(path[index])
        if occupied > width:
            return "…" + path[index + 1:]
    return path


class _Frame:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.controls: list[_Control] = []
        self.shortcuts = ActionShortcuts[LobbySelection]()
        self._rows = [[_Cell() for _ in range(width)] for _ in range(height)]

    def fill(self, row: int, first: int, last: int, surface: str) -> None:
        for cell in self._rows[row][first:last]:
            cell.surface = surface

    def overlay(self, x: int, y: int, width: int, height: int) -> None:
        edge = x + width
        for control in self.controls:
            if y <= control.row < y + height and control.column < edge and x < control.column + control.width:
                for cell in self._rows[control.row][control.column:control.column + control.width]:
                    cell.text = " "
        self.controls.clear()
        self.shortcuts = ActionShortcuts[LobbySelection]()
        for row in self._rows[y:y + height]:
            left = x
            while left > 0 and row[left].text == "":
                left -= 1
            right = edge
            while right < self.width and row[right].text == "":
                right += 1
            row[left:right] = [_Cell(surface="paper") for _ in range(right - left)]
            if x < 4:
                for cell in (*row[:x], *row[edge:]):
                    cell.text = " "
        border = "+" + "-" * (width - 2) + "+"
        self.text(y, x, border)
        for row in range(y + 1, y + height - 1):
            self.text(row, x, "|")
            self.text(row, edge - 1, "|")
        self.text(y + height - 1, x, border)

    def text(self, row: int, column: int, value: str, ink: str = "ink", *, stop: int | None = None) -> None:
        if not 0 <= row < self.height or not 0 <= column < self.width:
            return
        edge = self.width if stop is None else min(self.width, stop)
        cells = self._rows[row]
        previous = None
        for character in sanitize_terminal_text(value).replace("\n", " "):
            width = _cells(character)
            if width == 0:
                if previous is not None:
                    previous.text += character
                continue
            if column + width > edge:
                break
            previous = cells[column]
            previous.text, previous.ink = character, ink
            for continuation in cells[column + 1:column + width]:
                continuation.text = ""
            column += width

    def control(
        self, row: int, column: int, label: str, action: str, session_id: str | None = None, *,
        key: str | None = None, toggle: bool = False, workspace_path: Path | None = None,
    ) -> None:
        badge = self.shortcuts.label(key)
        face = f"{label} <{badge}>" if toggle else ActionShortcuts.caption(label, badge)
        width = _cells(face)
        if not 0 <= row < self.height or column < 1 or column + width > self.width:
            return
        target = LobbySelection(action, session_id, workspace_path=workspace_path)
        self.text(row, column, face)
        self.controls.append(_Control(target, row, column, width))
        self.shortcuts.bind(target, key)

    def button(
        self, row: int, column: int, label: str, action: str, key: str | None = None, *,
        edge: int | None = None, session_id: str | None = None, workspace_path: Path | None = None,
    ) -> None:
        badge = self.shortcuts.label(key)
        available = (self.width if edge is None else edge) - column - _cells(ActionShortcuts.caption("", badge))
        if available < 1:
            return
        text, _ = _display_prefix(label, available)
        self.control(row, column, text, action, session_id, key=key, workspace_path=workspace_path)

    def right_buttons(
        self, row: int, edge: int, controls: tuple[tuple[str, str, str | None], ...], *, gap: int = 1,
    ) -> None:
        widths = tuple(_cells(ActionShortcuts.caption(label, self.shortcuts.label(key))) for label, _, key in controls)
        column = edge - sum(widths) - gap * (len(controls) - 1)
        for (label, action, key), width in zip(controls, widths):
            self.button(row, column, label, action, key)
            column += width + gap

    def paint(self, theme: MenuTheme, focus: LobbySelection | None, *, color: bool, fill_focus: bool = True) -> str:
        for control in self.controls:
            if control.selection != focus:
                continue
            row, column = control.row, control.column
            before = min(2, column)
            place = next((column - n for n in range(before, 0, -1)
                          if all(cell.text == " " for cell in self._rows[row][column - n:column])), None)
            if place is not None:
                self.text(row, place, ">", "focus")
            if color:
                first = column if place is None else place
                for cell in self._rows[row][first:column + control.width]:
                    cell.ink = "focus"
                    if fill_focus:
                        cell.surface = "focus"
            break
        if not color:
            return "\n".join("".join(cell.text for cell in row).rstrip() for row in self._rows)

        def style(group: tuple[str, str], cells: Iterator[_Cell]) -> str:
            ink, surface = group
            text = "".join(cell.text for cell in cells)
            return f"\x1b[38;5;{_INK[theme][ink]};48;5;{_SURFACE[theme][surface]}m{text}"

        return "\n".join(
            "".join(style(group, cells) for group, cells in groupby(row, key=lambda cell: (cell.ink, cell.surface)))
            + "\x1b[0m"
            for row in self._rows
        )

    def click(self, event: str, pressed: LobbySelection | None) -> tuple[LobbySelection | None, LobbySelection | None]:
        fields = event.split("\t")
        if len(fields) != 5 or fields[:2] != ["pointer", "0"] or fields[-1] not in {"M", "m"}:
            return None, None
        try:
            column, row = (int(value) - 1 for value in fields[2:4])
        except ValueError:
            return None, None
        target = next(
            (control.selection for control in self.controls
             if control.row == row and control.column <= column < control.column + control.width),
            None,
        )
        if fields[-1] == "M":
            return target, None
        return None, target if target == pressed else None


def _pager(
    frame: _Frame, row: int, left: int, edge: int, page: int, pages: int, *, compact: bool,
) -> None:
    if pages < 2:
        return
    if not compact:
        frame.text(row, left, f"{page + 1} of {pages}", "muted")
    buttons = []
    if page:
        buttons.append(("Prev", "previous", "PgUp"))
    if page + 1 < pages:
        buttons.append(("Next", "next", "PgDn"))
    frame.right_buttons(row, edge, tuple(buttons))


def _card(frame: _Frame, session: LobbySession, row: int, left: int, edge: int, *, compact: bool) -> None:
    if compact:
        status = f" · {session.state}"
        if session.ready:
            badge = frame.shortcuts.label()
            name, _ = _display_prefix(session.identity, edge - left - _cells(status) - _cells(ActionShortcuts.caption("", badge)))
            frame.button(row, left, name + status, "open", edge=edge, session_id=session.identity)
        else:
            name, _ = _display_prefix(session.identity, max(1, edge - left - _cells(status)))
            frame.text(row, left, name + status, "warning", stop=edge)
        return
    for y in range(row, row + 6):
        frame.fill(y, left, edge, "paper")
    frame.text(row + 1, left + 2, session.identity, stop=edge - 1)
    button_left = edge - 25
    frame.text(row + 3, left + 2, session.state, "ready" if session.ready else "warning",
               stop=button_left - 2 if session.ready else edge - 1)
    if session.ready:
        frame.button(row + 3, button_left, "Open session", "open", session_id=session.identity)


def _wide(
    frame: _Frame, root: Path, sessions: tuple[LobbySession, ...], page: int, pages: int, notice: str | None,
    *, has_recent: bool = False,
) -> None:
    width, height = frame.width, frame.height
    split = max(31, (width + 1) // 3)
    left, edge = split + 3, width - 3
    for row in (0, 1, height - 2, height - 1):
        frame.fill(row, 0, width, "paper")
    frame.text(0, 2, "Story  /  Workspace lobby")
    navigation_row = 0 if width >= 86 else 1
    frame.right_buttons(navigation_row, width - 1, (
        ("Help", "help", "F1"), ("Settings", "settings", None), ("Quit Story", "quit", None),
    ))
    if notice:
        frame.text(navigation_row + 1, 2, notice, "warning")
    for row in range(2, height - 2):
        frame.fill(row, 0, split, "side")
    frame.text(3, 1, "LOCAL WORKSPACE", "accent")
    frame.text(5 if has_recent else 6, 2, root.name or str(root), stop=split - 1)
    frame.text(6 if has_recent else 9, 2, _workspace_path(root, split - 3), "muted", stop=split - 1)
    frame.text(7 if has_recent else 11, 2, "Story v3 workspace", "muted")
    frame.button(9 if has_recent else 14, 2, "Inspect workspace", "inspect", edge=split - 1)
    frame.text(4, left, "Writing sessions")
    frame.right_buttons(4 if edge - left >= 42 else 5, edge + 1, (("+ New session", "new", None),))
    frame.text(6, left, "Open a local session to continue writing.", "muted", stop=edge)
    if not sessions:
        frame.text(10, left + 2, "No writing sessions yet.", "muted", stop=edge)
    for index, session in enumerate(sessions):
        _card(frame, session, 9 + index * 8, left, edge, compact=False)
    _pager(frame, height - 6, left, edge, page, pages, compact=False)
    frame.button(height - 5, left, "Browse v2 archive", "archive", edge=edge)
    for row, label, action in (
        (16, "Open workspace", "open-workspace"),
        (17, "Initialize workspace", "initialize"),
        (18, "Codex sign-in status", "auth"),
        (19, "Inspect Commit status", "commit-status"),
    ):
        frame.button(row - 6 if has_recent else row, 2, label, action, edge=split - 1)
    frame.text(height - 2, 2, "Tab/Arrows  Focus     Enter  Activate     Esc  Quit", "muted")
    frame.text(height - 1, 2, "Local workspaces and sessions", "muted")
    frame.text(height - 1, max(35, width - 28), "Codex optional", "muted")


def _compact(
    frame: _Frame, root: Path, sessions: tuple[LobbySession, ...], page: int, pages: int, notice: str | None,
    *, has_recent: bool = False,
) -> None:
    width, height = frame.width, frame.height
    frame.text(0, 1, "Story / Workspace lobby")
    if height < 12 or width < 31:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return
    frame.text(1, 1, root.name or str(root))
    frame.text(2, 1, _workspace_path(root, width - 2), "muted")
    if notice:
        frame.text(3, 1, notice, "warning")
    if sessions:
        _card(frame, sessions[0], 4, 3, width - 1, compact=True)
    else:
        frame.text(4, 1, "No writing sessions yet.", "muted")
    full_labels = width >= 37
    right = 21 if full_labels else 18
    for row, left_button, right_button in (
        (5, ("+ New session" if full_labels else "+ New", "new", None), ("Help", "help", "F1")),
        (6, ("Quit Story", "quit", None), ("Settings" if width >= 32 else "Prefs", "settings", None)),
        (7, ("Open folder" if full_labels else "Open", "open-workspace", None),
         ("Inspect" if width >= 31 else "Info", "inspect", None)),
        (8, ("Initialize", "initialize", None), ("Archive" if width >= 31 else "V2", "archive", None)),
        (9, ("Commit status" if full_labels else "Commit", "commit-status", None), ("Codex", "auth", None)),
    ):
        frame.button(row, 1, *left_button, edge=right - 1)
        frame.button(row, right, *right_button)
    _pager(frame, 10, 1, width, page, pages, compact=True)
    if has_recent:
        if width >= 37:
            frame.button(0, 25, "Recent", "recent-panel")
        elif notice:
            frame.text(0, 1, " " * (width - 1))
            frame.text(0, 1, "Workspace lobby")
            frame.button(0, 17, "Recent", "recent-panel")
        else:
            frame.button(3, 1, "Recent workspaces", "recent-panel")
    frame.text(height - 1, 1, "Tab/Arrows · Enter · Esc", "muted")


@dataclass(frozen=True, slots=True)
class _RecentPage:
    first: int
    per_page: int
    detail_row: int
    detail_rows: int
    left: int
    edge: int


def _recent_captions(entries: tuple[Path, ...], width: int) -> dict[Path, str]:
    captions = {path: _workspace_path(path, width) for path in entries}
    for path, label in tuple(captions.items()):
        collisions = tuple(other for other in entries if other != path and _workspace_path(other, width) == label)
        if not collisions:
            continue
        value = str(path)
        difference = max(len(commonprefix((value, str(other)))) for other in collisions)
        leaf = _workspace_path(Path(path.name or str(path)), max(3, width // 2))
        available = width - _cells(leaf) - 3
        start = max(value.rfind("/", 0, difference + 1) + 1, difference - max(1, available // 3))
        fragment, _ = _display_prefix(value[start:], available)
        captions[path] = f"…{fragment}…/{leaf}"
    # A distinguishing component can still coincide for exceptionally long paths.
    # Give those rows stable positions as well as the inspectable focused path.
    duplicates = {label for label in captions.values() if tuple(captions.values()).count(label) > 1}
    for index, path in enumerate(entries, 1):
        if captions[path] in duplicates:
            prefix = f"{index} · "
            label, _ = _display_prefix(captions[path], width - _cells(prefix))
            captions[path] = prefix + label
    return captions


def _recent_rows(
    frame: _Frame, root: Path | None, entries: tuple[Path, ...], first: int, *, wide: bool,
    panel_start: int = 3,
) -> _RecentPage:
    if wide:
        left, edge = 2, max(31, (frame.width + 1) // 3) - 1
        start, bottom, detail_rows = 16, frame.height - 2, 2
        frame.text(15, left, "RECENT WORKSPACES", "accent")
    else:
        left, edge = 1, frame.width - 1
        start, bottom, detail_rows = panel_start, frame.height - 1, 3
    available = bottom - start - detail_rows
    per_page = max(1, available - (len(entries) > available))
    pages = max(1, (len(entries) + per_page - 1) // per_page)
    page = min(max(first, 0) // per_page, pages - 1)
    first = page * per_page
    capacity = edge - left - _cells(ActionShortcuts.caption("", "1"))
    captions = _recent_captions(entries, capacity)
    for row, path in enumerate(entries[first:first + per_page], start):
        if path == root:
            caption = "Current · "
            frame.text(row, left, caption + _workspace_path(path, edge - left - _cells(caption)), "ready", stop=edge)
        else:
            frame.button(row, left, captions[path], "open-recent", edge=edge, workspace_path=path)
    if pages > 1:
        row = bottom - detail_rows - 1
        if page:
            frame.button(row, left, "Prev", "recent-previous", None if wide else "PgUp", edge=edge)
        if page + 1 < pages:
            frame.button(row, edge - 13, "Next", "recent-next", None if wide else "PgDn", edge=edge)
    return _RecentPage(first, per_page, bottom - detail_rows, detail_rows, left, edge)


def _recent_panel(
    size: tuple[int, int], root: Path, entries: tuple[Path, ...], first: int, notice: str | None,
    *, unselected: bool = False,
) -> tuple[_Frame, _RecentPage | None]:
    frame = _new_frame(size)
    frame.text(0, 1, "Story / Workspace lobby" if unselected else "Story / Recent workspaces")
    if frame.width < 30 or frame.height < 12:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return frame, None
    if unselected:
        frame.button(1, 1, "Open folder" if frame.width >= 32 else "Open", "open-workspace")
        frame.button(1, 19 if frame.width >= 32 else 16, "Quit", "quit", "Esc")
        frame.button(2, 1, "Initialize workspace", "initialize")
        frame.text(3, 1, notice or _workspace_path(root, frame.width - 2), "warning" if notice else "muted")
        frame.text(4, 1, "RECENT WORKSPACES", "accent")
        page = _recent_rows(frame, None, entries, first, wide=False, panel_start=5)
    else:
        frame.button(1, 1, "Back to sessions", "recent-back", "Esc")
        if notice:
            frame.text(2, 1, notice, "warning")
        page = _recent_rows(frame, root, entries, first, wide=False)
    frame.text(frame.height - 1, 1, "Tab/Arrows · Enter · Esc", "muted")
    return frame, page


def _path_lines(path: Path, width: int) -> tuple[str, ...]:
    value = sanitize_terminal_text(str(path)).replace("\n", " ")
    lines: list[str] = []
    current, used = "", 0
    for character in value:
        columns = _cells(character)
        if used + columns > width:
            lines.append(current)
            current, used = "", 0
        current += character
        used += columns
    lines.append(current)
    return tuple(lines)


def _recent_detail(frame: _Frame, page: _RecentPage, focus: LobbySelection | None, offset: int) -> int:
    if focus is None or focus.workspace_path is None:
        return 1
    lines = _path_lines(focus.workspace_path, page.edge - page.left)
    visible = page.detail_rows - 1
    pages = max(1, (len(lines) + visible - 1) // visible)
    offset = min(max(0, offset), pages - 1)
    for index, line in enumerate(lines[offset * visible:(offset + 1) * visible]):
        frame.text(page.detail_row + index, page.left, line, "muted", stop=page.edge)
    if pages > 1:
        frame.text(page.detail_row + visible, page.left, f"←/→ Path {offset + 1}/{pages}", "muted", stop=page.edge)
    return pages


def _new_frame(size: tuple[int, int]) -> _Frame:
    columns, rows = size
    return _Frame(max(0, min(columns - 1, 240)), max(1, min(rows, 100)))


_WaitResult = TypeVar("_WaitResult")
_WaitPaint = Callable[[tuple[int, int], MenuTheme, bool, str, str, int | None, str], str]


class WritingWaitScreen:
    """Retain the current acknowledged screen for one Story terminal session."""

    def __init__(self, workspace: str = "") -> None:
        self.workspace = workspace
        self._background: _WaitPaint | None = None

    def remember(self, background: _WaitPaint) -> None:
        self._background = background

    def painter(self) -> _WaitPaint:
        if self._background is not None:
            return self._background

        def initial(
            size: tuple[int, int], theme: MenuTheme, color: bool, title: str, detail: str, step: int | None,
            summary: str = "",
        ) -> str:
            frame = _new_frame(size)
            frame.text(0, 1, "Story / Workspace lobby")
            if self.workspace:
                frame.text(2, 1, self.workspace, "muted")
            return _lobby_wait_paint(frame, size, theme, color, title, detail, step, summary)

        return initial


def paint_writing_wait(
    width: int, height: int, size: tuple[int, int], title: str, detail: str, step: int | None,
    *, cover: Callable[[int, int, int, int], None],
    put: Callable[[int, int, str, str, int | None], None],
    summary: str = "",
) -> None:
    """Stand out from the retained screen using the same cell geometry in both views."""
    columns, rows = size
    wide = columns >= 74 and rows >= 23
    panel_width, panel_height = min(width, 44 if wide else 32), 7 if wide else 6
    summary_rows: list[str] = []
    if summary.strip() and panel_width >= 20:
        # CJK and emoji may use two cells per glyph; use the native width when
        # selecting a conservative wrap for each paragraph.
        text_width = max(1, panel_width - 4 - len("Summary: …"))
        lines = [
            line for paragraph in summary.strip().split("\n")
            for line in wrap(paragraph, width=max(1, text_width // (
                1 if editor_display_width(paragraph, joined_emoji=False) <= len(paragraph) else 2
            ))) or [""]
        ]
        available = max(0, min(3 if wide else 2, height - panel_height))
        if available and lines:
            summary_rows = lines[-available:]
            marker = "…" if len(lines) > available and not summary_rows[0].startswith("…") else ""
            summary_rows[0] = "Summary: " + marker + summary_rows[0]
            panel_height += len(summary_rows)
    if panel_width < 20 or height < panel_height:
        cover(0, 0, width, min(height, 2))
        put(0, 0, title, "ink", width)
        put(1, 0, "━" * min(8, width), "accent", width)
        return

    left = min(width - panel_width, (columns - panel_width) // 2)
    top = (height - panel_height) // 2
    cover(left, top, panel_width, panel_height)
    rule = "─" * (panel_width - 2)
    put(top, left, "┌" + rule + "┐", "ink", None)
    for row in range(top + 1, top + panel_height - 1):
        put(row, left, "│", "ink", None)
        put(row, left + panel_width - 1, "│", "ink", None)
    put(top + panel_height - 1, left, "└" + rule + "┘", "ink", None)
    text_left, text_width = left + 2, panel_width - 4
    put(top + 1, text_left, title, "ink", text_width)
    put(top + 2, text_left, detail, "muted", text_width)
    for row, line in enumerate(summary_rows, top + 3):
        put(row, text_left, line, "muted", text_width)
    bar_row = top + panel_height - 2
    segment = min(text_width, 12 if wide else 8)
    travel = text_width - segment
    position = travel // 2 if step is None else step % (2 * travel) if travel else 0
    offset = min(position, 2 * travel - position)
    put(bar_row, text_left, "─" * text_width, "muted", None)
    put(bar_row, text_left + offset, "━" * segment, "accent", None)


def _lobby_wait_paint(
    background: _Frame, size: tuple[int, int], theme: MenuTheme, color: bool,
    title: str, detail: str, step: int | None, summary: str = "",
) -> str:
    frame = _new_frame(size)
    for row, old in zip(frame._rows, background._rows):
        width = min(len(row), len(old))
        # Never retain the first half of a glyph falling off a resized screen.
        while width > 0 and width < len(old) and not old[width].text:
            width -= 1
        row[:width] = [_Cell(cell.text, cell.ink, cell.surface) for cell in old[:width]]

    def cover(x: int, y: int, width: int, height: int) -> None:
        edge = x + width
        for row in frame._rows[y:y + height]:
            left, right = x, edge
            while left > 0 and not row[left].text:
                left -= 1
            while right < frame.width and not row[right].text:
                right += 1
            for column in range(left, right):
                row[column] = _Cell(surface="paper" if x <= column < edge else row[column].surface)

    def put(row: int, col: int, value: str, ink: str, width: int | None) -> None:
        frame.text(row, col, value, ink, stop=col + width if width is not None else None)

    paint_writing_wait(frame.width, frame.height, size, title, detail, step, cover=cover, put=put, summary=summary)
    return frame.paint(theme, None, color=color)


def run_writing_wait_on_host(
    host: ExternalViewerHost, theme: MenuTheme, title: str, detail: str,
    operation: Callable[[], _WaitResult], *, retained: WritingWaitScreen,
) -> _WaitResult:
    """Animate the retained screen while the synchronous command owns its own work."""
    paint = retained.painter()
    stopped = Event()
    motion_preference = getattr(host, "reduced_motion", None)
    still = callable(motion_preference) and motion_preference() is not False
    drawn_size: tuple[int, int] | None = None
    drawn_title: str | None = None
    drawn_summary: str | None = None
    progress = RequestProgress() if title == "Waiting for advice" else None
    present_editor_frame = getattr(host, "present_editor_frame", None)

    def draw(step: int | None) -> bool:
        nonlocal drawn_size, drawn_title, drawn_summary
        size = host.terminal_size()
        label = progress.label(title) if progress is not None else title
        summary = progress.snapshot()["reasoning_summary"] if progress is not None else ""
        if step is None and size == drawn_size and label == drawn_title and summary == drawn_summary:
            return True
        frame = paint(size, theme, host.color_enabled(), label, detail, step, summary)
        if callable(present_editor_frame):
            # The borrowed editor retains acknowledged rows, so a stable tick writes
            # only the moving bar instead of flooding the terminal with full frames.
            if not present_editor_frame(frame, size=size, cursor=None):
                return False
        else:
            host.present(frame)
        drawn_size, drawn_title, drawn_summary = size, label, summary
        return True

    def animate() -> None:
        step = 3
        while not stopped.wait(0.16):
            try:
                draw(None if still else step)
            except ExternalViewUnavailableError:
                # An unobservable intermediate window size can recover at the next tick.
                continue
            except Exception:
                # Presentation must not replace or retry the authoritative command result.
                return
            step += 3

    try:
        first_step = None if still else 0
        if not draw(first_step):
            draw(first_step)
    except (ExternalViewUnavailableError, OSError):
        # The borrowed host can recover its geometry or output on a later tick.
        pass
    animator = Thread(target=animate, name="story-terminal-wait", daemon=True)
    try:
        animator.start()
        if progress is not None:
            with progress.observe():
                return operation()
        return operation()
    finally:
        stopped.set()
        if animator.ident is not None:
            animator.join()
        discard_input = getattr(host, "discard_pending_input", None)
        if callable(discard_input):
            try:
                discard_input()
            except OSError:
                # A closing terminal cannot discard queued input; the result is still valid.
                pass


def run_writing_wait(
    terminal: InteractiveTerminal, theme: MenuTheme, title: str, detail: str,
    operation: Callable[[], _WaitResult], *, fallback_notice: bool = True,
    retained: WritingWaitScreen | None = None,
) -> _WaitResult:
    """Borrow a transient view for work begun between Story screens."""
    result: tuple[_WaitResult] | None = None
    started = False
    screen = retained if retained is not None else WritingWaitScreen()

    def perform() -> _WaitResult:
        nonlocal started
        started = True
        return operation()

    def visit(host: ExternalViewerHost) -> None:
        nonlocal result
        result = (run_writing_wait_on_host(host, theme, title, detail, perform, retained=screen),)

    try:
        InteractiveExternalViewer(terminal).open(
            visit, transient_only=True, editor_keys=True, pointer_events=True,
        )
    except ExternalViewUnavailableError:
        if started:
            raise
        if fallback_notice:
            InteractiveSemanticOutput(terminal).write_component(Notice(title))
        return operation()
    assert result is not None
    return result[0]


def _layout(
    size: tuple[int, int], root: Path, sessions: tuple[LobbySession, ...], first: int, notice: str | None,
    *, has_recent: bool = False,
) -> tuple[_Frame, int, int]:
    frame = _new_frame(size)
    wide = frame.width >= 74 and frame.height >= 23
    per_page = 1 + (frame.height - 22) // 8 if wide else 1
    pages = max(1, (len(sessions) + per_page - 1) // per_page)
    page = min(max(first, 0) // per_page, pages - 1)
    start = page * per_page
    draw = _wide if wide else _compact
    draw(frame, root, sessions[start:start + per_page], page, pages, notice, has_recent=has_recent)
    return frame, start, per_page


def _default_focus(selections: list[LobbySelection], *, empty: bool) -> LobbySelection | None:
    action = "new" if empty else "open"
    return next((selection for selection in selections if selection.action == action), None)


def _move_focus(selections: list[LobbySelection], focus: LobbySelection | None, event: str) -> LobbySelection:
    step = _NAVIGATION[event]
    index = selections.index(focus) if focus in selections else (-1 if step == 1 else 0)
    return selections[(index + step) % len(selections)]


_NAME_MOVEMENT = frozenset({"left", "right", "home", "end", "ctrl_a", "ctrl_e"})
_NAME_LIMIT = 8192


def _edit_session_name(name: TextInput, event: str) -> bool:
    kind, _, value = event.partition("\t")
    if kind == "text" and len(name.text) < _NAME_LIMIT:
        name.replace_selection(value)
    elif kind == "key" and value.removeprefix("shift_") in _NAME_MOVEMENT:
        name.move(value.removeprefix("shift_"), selecting=value.startswith("shift_"))
    elif kind == "key" and value in {"backspace", "delete"}:
        name.delete(value == "backspace")
    elif kind == "key" and value in {"ctrl_u", "ctrl_k", "ctrl_w"}:
        name.delete_line_part(value)
    else:
        return False
    return True


def _read_session_name(
    host: ExternalViewerHost, theme: MenuTheme, background: Callable[[tuple[int, int]], _Frame],
    retained: WritingWaitScreen | None,
) -> str | None:
    name = TextInput(multiline=False)
    field, cancel, create = (LobbySelection(action) for action in ("field", "cancel", "create"))
    focus = field
    pressed = None
    drawn_size = None
    while True:
        size = host.terminal_size()
        if drawn_size != size:
            frame = background(size)
            width = min(54, max(0, size[0] - 6), frame.width)
            height = 7
            left, top = (frame.width - width) // 2, (frame.height - height) // 2
            supported = width >= 31 and top >= 1
            field_row = top + 3
            if supported:
                frame.overlay(left, top, width, height)
                frame.text(top + 1, left + 1, "New session")
                frame.text(top + 2, left + 1, "Session name")
                value = name.render(width - 4, 1).rows[0] if focus == field else name.text
                frame.text(field_row, left + 1, "[", "accent")
                frame.text(field_row, left + 2, value, stop=left + width - 2)
                frame.text(field_row, left + width - 2, "]", "accent")
                frame.button(top + 5, left + 1, "Cancel", "cancel", "Esc")
                if name.text.strip():
                    frame.button(top + 5, left + 16, "Create", "create", "F9")
                else:
                    frame.text(top + 5, left + 16, ActionShortcuts.caption("Create", "F9"), "muted")
            else:
                frame.controls.clear()
                frame.shortcuts = ActionShortcuts[LobbySelection]()
                frame.text(1, 1, "New session · Resize or Esc", "warning")
            host.present(frame.paint(theme, focus, color=host.color_enabled()))
            if retained is not None and host.terminal_size() == size:
                retained.remember(partial(_lobby_wait_paint, frame))
            drawn_size, pressed = size, None
        event = host.read_event()
        if event in (None, "key\teof", "key\tescape"):
            return None
        if event == "key\tinterrupt":
            raise KeyboardInterrupt
        if host.terminal_size() != drawn_size or not supported:
            continue
        pressed, clicked = frame.click(event, pressed)
        pieces = event.split("\t")
        if len(pieces) == 5 and pieces[:2] == ["pointer", "0"] and pieces[4] == "m":
            if pieces[3] == str(field_row + 1) and pieces[2].isdigit() and left + 1 < int(pieces[2]) <= left + width - 1:
                focus, drawn_size = field, None
                continue
        choice = clicked or frame.shortcuts.resolve(event, allow_text=False)
        if event == "key\tenter":
            choice = create if focus == field and name.text.strip() else focus
        if choice == cancel:
            return None
        if choice == create and name.text.strip():
            return name.text
        if event in ("key\ttab", "key\tshift_tab"):
            controls = (field, cancel, create) if name.text.strip() else (field, cancel)
            focus = _move_focus(list(controls), focus, event)
            drawn_size = None
        elif focus == field and event is not None and _edit_session_name(name, event):
            drawn_size = None


def run_lobby(
    terminal: InteractiveTerminal, *, root: Path, sessions: tuple[LobbySession, ...],
    theme: MenuTheme, notice: str | None = None, first: int = 0,
    retained: WritingWaitScreen | None = None, recent_workspaces: tuple[Path, ...] = (),
    unselected: bool = False,
) -> LobbySelection:
    """Return the exact visible selection while the terminal owns the screen and input."""
    selected = LobbySelection("quit", first=first)

    def visit(host) -> None:
        nonlocal selected, first
        focus = None
        pressed = None
        redraw = True
        painted_size = None
        recent_first = 0
        compact_recent = False
        detail_offset = 0
        detail_pages = 1
        recent_page: _RecentPage | None = None
        focus_recent = False
        while True:
            size = host.terminal_size()
            if redraw or size != painted_size:
                pressed = None
                wide = size[0] - 1 >= 74 and size[1] >= 23
                if wide:
                    compact_recent = False
                if compact_recent or unselected:
                    frame, recent_page = _recent_panel(size, root, recent_workspaces, recent_first, notice, unselected=unselected)
                else:
                    frame, first, per_page = _layout(size, root, sessions, first, notice, has_recent=bool(recent_workspaces))
                    recent_page = _recent_rows(frame, root, recent_workspaces, recent_first, wide=True) if wide and recent_workspaces else None
                selections = [control.selection for control in frame.controls]
                if focus not in selections:
                    focus = (next((selection for selection in selections if selection.action == "open-recent"), selections[0] if selections else None)
                             if compact_recent or unselected or focus_recent else _default_focus(selections, empty=not sessions))
                    detail_offset = 0
                focus_recent = False
                if recent_page is not None:
                    recent_first = recent_page.first
                    detail_pages = _recent_detail(frame, recent_page, focus, detail_offset)
                    detail_offset = min(detail_offset, detail_pages - 1)
                else:
                    detail_pages = 1
                host.present(frame.paint(theme, focus, color=host.color_enabled()))
                if retained is not None and host.terminal_size() == size:
                    retained.remember(partial(_lobby_wait_paint, frame))
                painted_size, redraw = size, False
            event = host.read_event()
            if event in (None, "key\teof"):
                return
            if event == "key\tinterrupt":
                raise KeyboardInterrupt
            if event == "key\tescape":
                if compact_recent:
                    compact_recent, focus, redraw = False, LobbySelection("recent-panel"), True
                    continue
                selected = LobbySelection("quit", first=first)
                return
            if host.terminal_size() != painted_size:
                redraw = True
                continue

            pressed, clicked = frame.click(event, pressed)
            choice = clicked or frame.shortcuts.resolve(event)
            if event == "key\tenter":
                choice = focus
            if choice is not None:
                if choice.action in ("recent-panel", "recent-back"):
                    compact_recent = choice.action == "recent-panel"
                    focus, detail_offset, redraw = (None if compact_recent else LobbySelection("recent-panel")), 0, True
                    continue
                if choice.action in ("recent-previous", "recent-next") and recent_page is not None:
                    offset = recent_page.per_page if choice.action == "recent-next" else -recent_page.per_page
                    recent_first, focus, detail_offset, redraw = recent_first + offset, None, 0, True
                    focus_recent = True
                    continue
                if choice.action == "new":
                    def background(size: tuple[int, int]) -> _Frame:
                        screen, _, _ = _layout(size, root, sessions, first, notice, has_recent=bool(recent_workspaces))
                        if screen.width >= 74 and screen.height >= 23 and recent_workspaces:
                            _recent_rows(screen, root, recent_workspaces, recent_first, wide=True)
                        return screen
                    name = _read_session_name(host, theme, background, retained)
                    if name is None:
                        redraw = True
                        continue
                    selected = LobbySelection("new", name, first)
                    return
                if choice.action not in ("previous", "next"):
                    selected = LobbySelection(choice.action, choice.session_id, first, choice.workspace_path)
                    return
                offset = per_page if choice.action == "next" else -per_page
                if 0 <= first + offset < len(sessions):
                    first, focus, redraw = first + offset, None, True
                continue

            if focus is not None and focus.workspace_path is not None and detail_pages > 1 and event in ("key\tleft", "key\tright"):
                step = 1 if event == "key\tright" else -1
                detail_offset, redraw = (detail_offset + step) % detail_pages, True
                continue
            if selections and event in _NAVIGATION:
                focus, detail_offset, redraw = _move_focus(selections, focus, event), 0, True

    InteractiveExternalViewer(terminal).open(visit, pointer_events=True)
    return selected


def _display_prefix(value: str, limit: int) -> tuple[str, int]:
    if limit <= 0:
        return "", 0
    value = sanitize_terminal_text(value).replace("\n", " ")
    length = _cells(value)
    if length <= limit:
        return value, length
    used = 0
    for index, character in enumerate(value):
        width = _cells(character)
        if used + width >= limit:
            return value[:index] + "…", used + 1
        used += width
    return value, used


def _theme_controls(frame: _Frame, row: int, light: int, dark: int, theme: MenuTheme) -> None:
    for label, column, option in (("Light", light, MenuTheme.LIGHT), ("Dark", dark, MenuTheme.DARK)):
        marker = "x" if theme is option else " "
        frame.control(row, column, f"[{marker}] {label}", option.value, toggle=True)


def _settings_progress(frame: _Frame, row: int, column: int, enabled: bool) -> None:
    marker = "x" if enabled else " "
    label = "Keep shell advice progress"
    badge = frame.shortcuts.label("Space")
    if column + _cells(f"[{marker}] {label} <{badge}>") > frame.width:
        label = "Shell advice progress"
    frame.control(row, column, f"[{marker}] {label}", "progress", key="Space", toggle=True)


def _settings_panel(
    frame: _Frame, settings: LobbySettings, theme: MenuTheme, notice: str | None,
) -> None:
    width, height = frame.width, frame.height
    for row in (0, 1, height - 2, height - 1):
        frame.fill(row, 0, width, "paper")
    for row in range(3, height - 3):
        frame.fill(row, 5, width - 4, "paper")
    heading = "Appearance dark" if theme is MenuTheme.DARK else "Advice preferences"
    frame.text(0, 2, f"Story  /  {heading}")
    frame.text(4, 7, "Settings")
    if notice:
        frame.text(5, 7, notice, "warning", stop=width - 6)
    frame.text(6, 7, "Advice overrides apply until Story closes.", "muted")
    frame.button(8, 7, "Agent settings", "agents", edge=width - 6)
    frame.text(9, 7, "REPLY LANGUAGE", "muted")
    frame.button(10, 7, settings.language, "language", edge=width - 6)
    frame.button(11, 7, f"Response timeout · {settings.timeout_seconds} s", "timeout", edge=width - 6)
    _settings_progress(frame, 12, 7, settings.progress)
    frame.text(13, 7, "The editor always shows progress while it waits for advice.", "muted")
    frame.text(14, 7, "Appearance")
    _theme_controls(frame, 14, 19, 36, theme)
    frame.button(15, 7, "Codex sign-in status", "auth")
    frame.button(15, 39, "Done", "done", "Esc")
    frame.text(height - 2, 2, "Tab/Arrows  Focus   Enter  Activate   Shortcut shown beside each action", "muted")
    frame.text(height - 1, 2, "Story v3  ·  iTerm2 and macOS Terminal.app", "muted")


def _settings_compact(frame: _Frame, settings: LobbySettings, theme: MenuTheme, notice: str | None) -> None:
    frame.text(0, 1, "Story / Settings")
    if frame.height < 12 or frame.width < 34:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return
    frame.text(1, 1, "Advice overrides apply until", "muted")
    frame.text(2, 1, "Story closes.", "muted")
    frame.button(3, 1, "Agent settings", "agents", edge=frame.width - 1)
    frame.text(4, 1, "REPLY LANGUAGE", "muted")
    frame.button(4, 16, settings.language, "language", edge=frame.width - 1)
    timeout = f"Response timeout · {settings.timeout_seconds} s"
    badge = frame.shortcuts.label()
    if _cells(ActionShortcuts.caption(timeout, badge)) > frame.width - 2:
        timeout = f"Timeout · {settings.timeout_seconds} s"
        if _cells(ActionShortcuts.caption(timeout, badge)) > frame.width - 2:
            timeout = f"Timeout {settings.timeout_seconds} s"
    frame.button(5, 1, timeout, "timeout", edge=frame.width - 1)
    _settings_progress(frame, 6, 1, settings.progress)
    frame.text(7, 1, "Appearance")
    _theme_controls(frame, 8, 1, min(20, frame.width - 15), theme)
    done_left = frame.width - 12
    auth_label = "Codex sign-in" if frame.width >= 37 else "Sign-in"
    frame.button(9, 1, auth_label, "auth", edge=done_left)
    frame.button(9, done_left, "Done", "done", "Esc")
    if notice:
        frame.text(10, 1, notice, "warning")
    frame.text(frame.height - 1, 1, "Tab/Arrows · Enter · Esc", "muted")


def run_lobby_settings(
    terminal: InteractiveTerminal, *, root: Path, sessions: tuple[LobbySession, ...],
    settings: LobbySettings, theme: MenuTheme, notice: str | None = None,
    focus: str | None = None, first: int = 0,
) -> str:
    """Show local settings and return one action to the CLI owner."""
    selected = "done"

    def visit(host) -> None:
        nonlocal selected
        focused = LobbySelection(focus or theme.value)
        pressed = None
        painted_size = None
        redraw = True
        while True:
            size = host.terminal_size()
            if redraw or size != painted_size:
                pressed = None
                frame = _new_frame(size)
                color = host.color_enabled()
                if frame.width >= 74 and frame.height >= 23:
                    _settings_panel(frame, settings, theme, notice)
                else:
                    _settings_compact(frame, settings, theme, notice)
                choices = [control.selection for control in frame.controls]
                host.present(frame.paint(theme, focused, color=color))
                painted_size, redraw = size, False
            event = host.read_event()
            if event in (None, "key\teof", "key\tescape"):
                return
            if event == "key\tinterrupt":
                raise KeyboardInterrupt
            if host.terminal_size() != painted_size:
                redraw = True
                continue
            pressed, clicked = frame.click(event, pressed)
            choice = clicked or frame.shortcuts.resolve(event)
            if event == "key\tenter" and focused in choices:
                choice = focused
            if choice is not None:
                selected = choice.action
                return
            if choices and event in _NAVIGATION:
                focused, redraw = _move_focus(choices, focused, event), True

    InteractiveExternalViewer(terminal).open(visit, pointer_events=True)
    return selected


def _quit_frame(size: tuple[int, int], focus: LobbySelection) -> _Frame:
    frame = _new_frame(size)
    width, height = frame.width, frame.height
    message = "Save any drafts you want to keep before closing the workspace."
    wide = width >= 74 and height >= 23
    frame.text(0, 2 if wide else 1, "Story  /  Quit Story?" if wide else "Quit Story?")
    if width < 23 or height < 9:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return frame

    if not wide:
        lines = wrap(message, width=width - 4)
        for row, line in enumerate(lines, 2):
            frame.text(row, 1, line, "muted")
        button_row = max(height - 4, 3 + len(lines))
        frame.button(button_row, 3 if focus.action == "cancel" else 1, "Cancel", "cancel", "Esc")
        frame.button(button_row + 1, 3 if focus.action == "quit" else 1, "Quit Story", "quit")
        return frame

    panel_width, panel_height = min(90, width - 9), min(24, height - 6)
    panel_left, panel_top = (width + 1 - panel_width) // 2, (height - panel_height) // 2
    for row in (0, 1, height - 2, height - 1):
        frame.fill(row, 0, width, "paper")
    for row in range(panel_top, panel_top + panel_height):
        frame.fill(row, panel_left, panel_left + panel_width, "paper")
    left = panel_left + 2
    frame.text(panel_top + 1, left, "Quit Story?")
    for row, line in enumerate(wrap(message, width=panel_width - 4), panel_top + 4):
        frame.text(row, left, line, "muted")
    button_row = panel_top + panel_height - 10
    frame.button(button_row, left + 2, "Cancel", "cancel", "Esc")
    frame.button(button_row, left + 17, "Quit Story", "quit")
    frame.text(height - 2, 2, "Tab/Arrows  Focus   Enter  Activate   Shortcut shown beside each action", "muted")
    frame.text(height - 1, 2, "Story v3  ·  iTerm2 and macOS Terminal.app", "muted")
    return frame


def confirm_story_quit(terminal: InteractiveTerminal, *, theme: MenuTheme) -> bool:
    """Ask whether to close Story without changing a saved document."""
    confirmed = False

    def visit(host) -> None:
        nonlocal confirmed
        focus = LobbySelection("cancel")
        pressed = None
        painted_size = None
        while True:
            size = host.terminal_size()
            if size != painted_size:
                frame = _quit_frame(size, focus)
                choices = [control.selection for control in frame.controls]
                pressed = None
                host.present(frame.paint(theme, focus, color=host.color_enabled(), fill_focus=False))
                painted_size = size
            event = host.read_event()
            if event in (None, "key\teof", "key\tescape"):
                return
            if event == "key\tinterrupt":
                raise KeyboardInterrupt
            if host.terminal_size() != painted_size:
                pressed = None
                painted_size = None
                continue
            if event == "idle":
                continue
            pressed, clicked = frame.click(event, pressed)
            choice = clicked or frame.shortcuts.resolve(event)
            if event == "key\tenter" and focus in choices:
                choice = focus
            if choice is not None:
                confirmed = choice.action == "quit"
                return
            if choices and event in _NAVIGATION:
                focus = _move_focus(choices, focus, event)
                painted_size = None

    InteractiveExternalViewer(terminal).open(visit, pointer_events=True)
    return confirmed
