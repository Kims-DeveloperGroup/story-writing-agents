"""Paint the Story workspace lobby on a borrowed terminal view."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from terminal_text_input import editor_display_width

from .interactive_terminal import InteractiveExternalViewer, InteractiveTerminal, MenuTheme, sanitize_terminal_text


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


@dataclass(frozen=True, slots=True)
class LobbySettings:
    model: str
    language: str
    progress: bool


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
    MenuTheme.LIGHT: {"ink": 17, "muted": 60, "line": 146, "accent": 25, "ready": 23,
                      "warning": 89, "focus": 231, "dim": 244},
    MenuTheme.DARK: {"ink": 252, "muted": 248, "line": 60, "accent": 81, "ready": 115,
                     "warning": 222, "focus": 16, "dim": 242},
}
_SURFACE = {
    MenuTheme.LIGHT: {"canvas": 254, "side": 255, "paper": 231, "focus": 25,
                      "dim_canvas": 251, "dim_side": 252, "dim_paper": 253},
    MenuTheme.DARK: {"canvas": 233, "side": 234, "paper": 235, "focus": 81,
                     "dim_canvas": 232, "dim_side": 233, "dim_paper": 234},
}


def _cells(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _workspace_path(root: Path, width: int) -> str:
    path = sanitize_terminal_text(str(root)).replace("\n", " ")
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
        self._rows = [[_Cell() for _ in range(width)] for _ in range(height)]

    def fill(self, row: int, first: int, last: int, surface: str) -> None:
        for cell in self._rows[row][first:last]:
            cell.surface = surface

    def dim(self) -> None:
        self.controls.clear()
        for row in self._rows:
            for cell in row:
                cell.ink = "dim"
                cell.surface = "dim_" + cell.surface

    def cover(self, top: int, left: int, bottom: int, right: int) -> None:
        for cells in self._rows[top:bottom]:
            # Clear either half of a wide background character at the panel edge.
            if left and cells[left].text == "":
                cells[left - 1].text = " "
            if right < self.width and cells[right].text == "":
                cells[right].text = " "
            cells[left:right] = [_Cell(surface="paper") for _ in range(left, right)]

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

    def control(self, row: int, column: int, label: str, action: str, session_id: str | None = None) -> None:
        width = _cells(label)
        if not 0 <= row < self.height or column < 1 or column + width > self.width:
            return
        self.text(row, column, label, "accent")
        self.fill(row, column, column + width, "paper")
        self.controls.append(_Control(LobbySelection(action, session_id), row, column, width))

    def right_controls(self, row: int, edge: int, controls: tuple[tuple[str, str], ...]) -> None:
        column = edge - sum(len(label) for label, _ in controls) - 2 * (len(controls) - 1)
        for label, action in controls:
            self.control(row, column, label, action)
            column += len(label) + 2

    def paint(self, theme: MenuTheme, focus: LobbySelection | None, *, color: bool) -> str:
        for control in self.controls:
            if control.selection != focus:
                continue
            row, column = control.row, control.column
            if color:
                for cell in self._rows[row][column:column + control.width]:
                    cell.ink, cell.surface = "focus", "focus"
            else:
                self.text(row, column - 1, ">")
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

    def click(self, event: str) -> LobbySelection | None:
        fields = event.split("\t")
        if len(fields) != 5 or fields[:2] != ["pointer", "0"] or fields[-1] != "M":
            return None
        try:
            column, row = (int(value) - 1 for value in fields[2:4])
        except ValueError:
            return None
        return next(
            (control.selection for control in self.controls
             if control.row == row and control.column <= column < control.column + control.width),
            None,
        )


def _pager(frame: _Frame, row: int, start: int, edge: int, page: int, pages: int, *, compact: bool) -> None:
    if pages < 2:
        return
    frame.text(row, start, f"{page + 1} of {pages}", "muted")
    if compact and frame.width >= 36:
        hint = "↑↓" if 0 < page < pages - 1 else "↑↓ sessions"
        frame.text(row, start + 9, hint, "muted")
    buttons = []
    if page:
        buttons.append(("[Prev]", "previous"))
    if page + 1 < pages:
        buttons.append(("[Next]", "next"))
    frame.right_controls(row, edge, tuple(buttons))


def _card(frame: _Frame, session: LobbySession, row: int, left: int, edge: int, *, compact: bool) -> None:
    bottom = row + (3 if compact else 5)
    for y in range(row, bottom):
        frame.fill(y, left, edge, "paper")
    if not compact:
        inner = edge - left - 2
        frame.text(row, left, "┌" + "─" * inner + "┐", "line")
        frame.text(bottom - 1, left, "└" + "─" * inner + "┘", "line")
        for y in range(row + 1, bottom - 1):
            frame.text(y, left, "│", "line")
            frame.text(y, edge - 1, "│", "line")
    name_row = row if compact else row + 1
    offset = left + (1 if compact else 2)
    frame.text(name_row, offset, session.identity, stop=edge - 1)
    if not compact:
        frame.text(row + 2, offset, session.details, "muted", stop=edge - 1)
    status_row = row + (1 if compact else 3)
    button = "[Open session]"
    button_x = edge - len(button) - 1
    frame.text(status_row, offset, session.state, "ready" if session.ready else "warning",
               stop=button_x - 1 if session.ready else edge - 1)
    if session.ready:
        frame.control(status_row, button_x, button, "open", session.identity)


def _wide(frame: _Frame, root: Path, sessions: tuple[LobbySession, ...], page: int, pages: int, notice: str | None) -> None:
    width, height = frame.width, frame.height
    split = (width + 1) * 2 // 5
    left, edge = split + 4, width - 2
    frame.fill(0, 0, width, "paper")
    frame.fill(1, 0, width, "paper")
    frame.text(0, 2, "Story")
    frame.text(0, 10, "Workspace lobby", "muted")
    frame.right_controls(0, width, (("[Help]", "help"), ("[Settings]", "settings"), ("[Workspace]", "workspace")))
    if notice:
        frame.text(1, 2, notice, "warning")
    frame.text(2, 0, "─" * width, "line")
    for row in range(3, height - 1):
        frame.fill(row, 0, split, "side")
        frame.text(row, split, "│", "line")
    frame.text(5, 3, "LOCAL WORKSPACE", "accent")
    frame.text(8, 3, root.name or str(root), stop=split - 2)
    frame.text(12, 3, "─" * (split - 8), "line")
    frame.text(14, 3, _workspace_path(root, split - 5), "muted", stop=split - 2)
    frame.text(16, 3, "Story v3 workspace", "muted")
    frame.control(19, 3, "[Inspect workspace]", "inspect")
    frame.text(5, left, "Writing sessions")
    frame.right_controls(5, edge, (("[+ New session]", "new"),))
    frame.text(7, left, "Open a local session to continue writing.", "muted", stop=edge)
    if not sessions:
        frame.text(11, left, "No writing sessions yet.", "muted", stop=edge)
    for index, session in enumerate(sessions):
        _card(frame, session, 10 + index * 7, left, edge, compact=False)
    _pager(frame, height - 7, left, edge, page, pages, compact=False)
    frame.text(height - 6, left, "─" * (edge - left), "line")
    frame.control(height - 4, left + 1, "[Browse v2 archive]", "archive")
    frame.text(height - 2, 0, "─" * width, "line")
    frame.fill(height - 1, 0, width, "side")
    frame.text(height - 1, 2, "Local workspaces and sessions", "muted")
    footer = "Codex is optional for writing"
    frame.text(height - 1, width - len(footer) - 1, footer, "muted")


def _compact(frame: _Frame, root: Path, sessions: tuple[LobbySession, ...], page: int, pages: int, notice: str | None) -> None:
    width, height = frame.width, frame.height
    frame.fill(0, 0, width, "paper")
    frame.text(0, 1, "Story  /  Workspace lobby")
    if height < 2:
        return
    frame.fill(1, 0, width, "paper")
    frame.text(1, 1, root.name or str(root), "muted")
    if height < 12 or width < 31:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return

    frame.text(2, 1 if notice else 0, notice or "─" * width, "warning" if notice else "line")
    frame.text(3, 1, "Writing sessions")
    frame.right_controls(3, width - 1, (("[+ New]", "new"),))
    if sessions:
        _card(frame, sessions[0], 5, 1, width - 1, compact=True)
    else:
        frame.text(5, 2, "No writing sessions yet.", "muted")
    _pager(frame, height - 4, 2, width - 3, page, pages, compact=True)
    columns = (2, 16, 29) if width >= 37 else (1, 12, 24)
    nav = (("[Settings]", "settings"), ("[Workspace]", "workspace"), ("[Help]", "help"))
    for column, (label, action) in zip(columns, nav, strict=True):
        frame.control(height - 3, column, label, action)
    frame.fill(height - 1, 0, width, "side")
    frame.text(height - 1, 1, "Tab Focus   Enter Open   Esc Back", "muted")


def _layout(
    size: tuple[int, int], root: Path, sessions: tuple[LobbySession, ...], first: int, notice: str | None,
) -> tuple[_Frame, int, int]:
    columns, rows = size
    frame = _Frame(max(0, min(columns - 1, 240)), max(1, min(rows, 100)))
    wide = frame.width >= 74 and frame.height >= 23
    per_page = max(1, (frame.height - 15) // 7) if wide else 1
    pages = max(1, (len(sessions) + per_page - 1) // per_page)
    page = min(max(first, 0) // per_page, pages - 1)
    start = page * per_page
    draw = _wide if wide else _compact
    draw(frame, root, sessions[start:start + per_page], page, pages, notice)
    return frame, start, per_page


def _default_focus(selections: list[LobbySelection], *, empty: bool) -> LobbySelection | None:
    action = "new" if empty else "open"
    return next((selection for selection in selections if selection.action == action), None)


def run_lobby(
    terminal: InteractiveTerminal, *, root: Path, sessions: tuple[LobbySession, ...],
    theme: MenuTheme, notice: str | None = None, first: int = 0,
) -> LobbySelection:
    """Return the exact visible selection while the terminal owns the screen and input."""
    selected = LobbySelection("quit", first=first)

    def visit(host) -> None:
        nonlocal selected, first
        focus = None
        redraw = True
        painted_size = None
        while True:
            size = host.terminal_size()
            if redraw or size != painted_size:
                frame, first, per_page = _layout(size, root, sessions, first, notice)
                selections = [control.selection for control in frame.controls]
                if focus not in selections:
                    focus = _default_focus(selections, empty=not sessions)
                host.present(frame.paint(theme, focus, color=host.color_enabled()))
                painted_size, redraw = size, False
            event = host.read_event()
            if event in (None, "key\teof"):
                return
            if event == "key\tinterrupt":
                raise KeyboardInterrupt
            if event == "key\tescape":
                selected = LobbySelection("commands", first=first)
                return
            if host.terminal_size() != painted_size:
                redraw = True
                continue

            choice = frame.click(event)
            if event == "key\tenter":
                choice = focus
            if choice is None and event in ("key\tup", "key\tdown") and per_page == 1:
                choice = LobbySelection("previous" if event.endswith("up") else "next")
            if choice is None and event in ("key\tpage_up", "key\tpage_down"):
                choice = LobbySelection("previous" if event.endswith("up") else "next")
            if choice is not None:
                if choice.action not in ("previous", "next"):
                    selected = LobbySelection(choice.action, choice.session_id, first)
                    return
                offset = per_page if choice.action == "next" else -per_page
                if 0 <= first + offset < len(sessions):
                    first, focus, redraw = first + offset, None, True
                continue

            if selections and event in ("key\ttab", "key\tshift_tab", "key\tup", "key\tdown",
                                         "key\tleft", "key\tright"):
                step = -1 if event in ("key\tshift_tab", "key\tup", "key\tleft") else 1
                index = selections.index(focus) if focus in selections else (-1 if step == 1 else 0)
                focus, redraw = selections[(index + step) % len(selections)], True

    InteractiveExternalViewer(terminal).open(visit, pointer_events=True)
    return selected


def _display_prefix(value: str, limit: int) -> tuple[str, int]:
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


def _settings_selector(frame: _Frame, row: int, column: int, edge: int, value: str, action: str) -> None:
    span = edge - column
    if span < 5:
        return
    text, cells = _display_prefix(value, span - 4)
    frame.control(row, column, "[" + text + " " * (span - cells - 3) + "▾]", action)


def _theme_controls(frame: _Frame, row: int, light: int, dark: int, theme: MenuTheme) -> None:
    for label, column, option in (("Light", light, MenuTheme.LIGHT), ("Dark", dark, MenuTheme.DARK)):
        marker = "x" if theme is option else " "
        frame.control(row, column, f"[{marker}] {label}", option.value)


def _settings_panel(
    frame: _Frame, settings: LobbySettings, theme: MenuTheme, notice: str | None,
) -> None:
    frame.dim()
    left = (frame.width + 1 - 52) // 2
    top = (frame.height - 18) // 2
    right, bottom = left + 52, top + 18
    content, edge = left + 3, right - 3
    frame.cover(top, left, bottom, right)
    frame.text(top, left, "┌" + "─" * 50 + "┐", "line")
    frame.text(bottom - 1, left, "└" + "─" * 50 + "┘", "line")
    for row in range(top + 1, bottom - 1):
        frame.text(row, left, "│", "line")
        frame.text(row, right - 1, "│", "line")
    frame.text(top + 1, content, "Settings")
    if notice:
        frame.text(top + 2, content, notice, "warning", stop=edge)
    frame.text(top + 3, content, "Advice overrides apply until Story closes.", "muted")
    frame.text(top + 5, content, "CODEX MODEL", "muted")
    _settings_selector(frame, top + 6, content, edge, settings.model, "model")
    frame.text(top + 8, content, "REPLY LANGUAGE", "muted")
    _settings_selector(frame, top + 9, content, edge, settings.language, "language")
    frame.text(top + 11, content, "─" * (edge - content), "line")
    marker = "x" if settings.progress else " "
    frame.control(top + 12, content, f"Keep shell advice progress     [{marker}]", "progress")
    frame.text(top + 13, content, "The editor always shows waiting progress.", "muted")
    frame.text(top + 14, content, "Appearance")
    _theme_controls(frame, top + 14, right - 23, right - 11, theme)
    frame.control(top + 16, content, "[Codex sign-in status]", "auth")
    frame.control(top + 16, edge - 6, "[Done]", "done")


def _settings_compact(frame: _Frame, settings: LobbySettings, theme: MenuTheme, notice: str | None) -> None:
    frame.cover(0, 0, frame.height, frame.width)
    frame.controls.clear()
    frame.text(0, 1, "Settings")
    if frame.height < 12 or frame.width < 34:
        frame.text(2, 1, "Resize window or Esc", "warning")
        return
    frame.text(1, 1, "Advice overrides apply until", "muted")
    frame.text(2, 1, "Story closes.", "muted")
    frame.text(3, 1, "CODEX MODEL", "muted")
    _settings_selector(frame, 3, 16, frame.width - 1, settings.model, "model")
    frame.text(4, 1, "REPLY LANGUAGE", "muted")
    _settings_selector(frame, 4, 16, frame.width - 1, settings.language, "language")
    marker = "x" if settings.progress else " "
    frame.control(5, 1, f"Keep shell advice progress  [{marker}]", "progress")
    frame.text(6, 1, "The editor always shows progress", "muted")
    frame.text(7, 1, "while it waits for advice.", "muted")
    frame.text(8, 1, "Appearance")
    _theme_controls(frame, 8, 14, 26, theme)
    frame.control(9, 1, "[Codex sign-in status]", "auth")
    frame.control(9, frame.width - 7, "[Done]", "done")
    if notice:
        frame.text(10, 1, notice, "warning")
    frame.fill(frame.height - 1, 0, frame.width, "side")
    frame.text(frame.height - 1, 1, "Tab Focus   Enter Apply  Esc Back", "muted")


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
        painted_size = None
        redraw = True
        while True:
            size = host.terminal_size()
            if redraw or size != painted_size:
                frame, _, _ = _layout(size, root, sessions, first, None)
                color = host.color_enabled()
                if frame.width >= 74 and frame.height >= 23:
                    if not color:
                        frame.text(1, 2, "NO_COLOR · host colors in use", "muted")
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
            choice = frame.click(event)
            if focused in choices and (event == "key\tenter" or event == "text\t "):
                choice = focused
            if choice is not None:
                selected = choice.action
                return
            if choices and event in ("key\ttab", "key\tshift_tab", "key\tup", "key\tdown",
                                     "key\tleft", "key\tright"):
                step = -1 if event in ("key\tshift_tab", "key\tup", "key\tleft") else 1
                index = choices.index(focused) if focused in choices else (-1 if step == 1 else 0)
                focused, redraw = choices[(index + step) % len(choices)], True

    InteractiveExternalViewer(terminal).open(visit, pointer_events=True)
    return selected
