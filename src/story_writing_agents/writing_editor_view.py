"""Paint Story controls around the borrowed Markdown editor and its read-only views."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from terminal_text_input import editor_display_width

from .interactive_terminal import (
    Choice,
    ControlOutcomeKind,
    ExternalViewUnavailableError,
    InteractiveChoiceMenu,
    InteractiveExternalViewer,
    InteractivePromptInput,
    InteractiveTerminal,
    MenuTheme,
    Prompt,
    sanitize_terminal_text,
)
from .interactive_terminal.action_shortcuts import ActionShortcuts
from .writing_editor_advice_view import AdviceBounds, AdvicePanel, InlineAdvice

if TYPE_CHECKING:
    from terminal_markdown_editor import Advice, EditorSession, EditorTerminal


class EditorAction(StrEnum):
    ACTIONS = "editor actions"
    DOCUMENT = "document"
    TOOLS = "tools"
    SOURCE = "source"
    EDIT = "edit"
    NEW = "new"
    RENAME = "rename"
    DELETE = "delete"
    HISTORY = "history"
    CONVERSATIONS = "conversations"
    HELP = "help"
    SETTINGS = "settings"
    WORKSPACE = "workspace"
    SESSIONS = "sessions"
    AUTH = "auth"
    PAUSE = "pause"
    PREVIEW = "preview"
    FOCUS = "focus"
    SAVE = "save"
    SPECIALIST = "specialist"
    REFERENCES = "references"
    ASK = "ask"
    REVIEW = "review"
    ADVICE = "advice"
    ADVICE_TOOLS = "advice tools"
    COMMIT = "commit"
    EXIT = "exit"
    EXIT_CONFIRMED = "exit confirmed"


@dataclass(frozen=True, slots=True)
class DocumentSelection:
    mode: str
    path: str | None = None


_COMMAND_KEYS = {
    "key\tf1": EditorAction.HELP,
    "key\tf2": EditorAction.DOCUMENT,
    "key\tf3": EditorAction.SPECIALIST,
    "key\tf4": EditorAction.ASK,
    "key\tf5": EditorAction.REVIEW,
    "key\tf6": EditorAction.REFERENCES,
    "key\tf7": EditorAction.ADVICE,
    "key\tf8": EditorAction.TOOLS,
    "key\tf9": EditorAction.SAVE,
    "key\tf10": EditorAction.ACTIONS,
    "key\tctrl_o": EditorAction.ADVICE_TOOLS,
    "key\tctrl_s": EditorAction.SAVE,
    "key\tctrl_q": EditorAction.EXIT,
    "key\tinterrupt": EditorAction.EXIT,
}
_RAIL_COLUMNS = 25
_ADVICE_COLUMNS = 26
_WIDE_COLUMNS = 96
_WIDE_ROWS = 24
_DRAFT = "draft"
_EDITOR_CARET_COLORS = {MenuTheme.LIGHT: "#005FAF", MenuTheme.DARK: "#5FD7FF"}
_STOP = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")
_LINE_GUTTER = re.compile(r"^ *[0-9]+ [> ]")
_EDITOR_SHORTCUTS = {
    EditorAction.DOCUMENT: "Ctrl+G",
    EditorAction.TOOLS: "Ctrl+R",
    EditorAction.ACTIONS: "Ctrl+X",
    EditorAction.SAVE: "Ctrl+S",
    EditorAction.EXIT: "Ctrl+Q",
    EditorAction.SPECIALIST: "F3",
    EditorAction.ASK: "F4",
    EditorAction.REVIEW: "F5",
    EditorAction.REFERENCES: "F6",
    EditorAction.ADVICE: "F7",
    EditorAction.ADVICE_TOOLS: "Ctrl+O",
}
_ADVICE_ACTIONS = frozenset({
    EditorAction.SPECIALIST, EditorAction.ASK, EditorAction.REVIEW, EditorAction.REFERENCES,
    EditorAction.ADVICE_TOOLS, EditorAction.AUTH, EditorAction.HISTORY, EditorAction.CONVERSATIONS,
})
_SUSPENDED_EDITS = frozenset({
    "left", "right", "up", "down", "home", "end", "page_up", "page_down", "backspace", "delete",
    "ctrl_a", "ctrl_e", "ctrl_u", "ctrl_k", "ctrl_w", "enter", "tab",
})
_EDITOR_MENUS = (EditorAction.DOCUMENT, EditorAction.TOOLS, EditorAction.ACTIONS)
_MENU_SHORTCUTS = {
    EditorAction.HELP: "F1",
    EditorAction.SPECIALIST: "F3",
    EditorAction.ASK: "F4",
    EditorAction.REVIEW: "F5",
    EditorAction.REFERENCES: "F6",
    EditorAction.ADVICE: "F7",
    EditorAction.EXIT: "Ctrl+Q",
}
_LABELS = {
    EditorAction.ACTIONS: "File menu",
    EditorAction.ADVICE_TOOLS: "Advice",
    EditorAction.SESSIONS: "Writing session",
    EditorAction.NEW: "+ New",
    EditorAction.RENAME: "Rename manuscript",
    EditorAction.DELETE: "Delete manuscript",
    EditorAction.REVIEW: "Review saved",
    EditorAction.REFERENCES: "Choose references",
    EditorAction.HISTORY: "Advice history",
    EditorAction.COMMIT: "Review saved changes",
    EditorAction.EXIT: "Close editor",
    EditorAction.AUTH: "Sign-in status",
    EditorAction.PAUSE: "Pause session",
}
_NAVIGATION_ACTIONS = frozenset({
    EditorAction.HELP, EditorAction.SETTINGS, EditorAction.WORKSPACE,
    EditorAction.SESSIONS, EditorAction.AUTH, EditorAction.PAUSE,
})
_FOCUS_STEPS = {
    "key\ttab": 1, "key\tshift_tab": -1, "key\tup": -1, "key\tdown": 1,
    "key\tleft": -1, "key\tright": 1,
}


def _action_label(action: EditorAction, focused: bool, can_review: bool) -> str:
    if action is EditorAction.REVIEW and not can_review:
        return "Review · Save first"
    if action is EditorAction.FOCUS and focused:
        return "Exit focus mode"
    return _LABELS.get(action, action.value.title())


# Hit regions use half-open, one-based terminal column coordinates.
_HitRow = list[tuple[int, int, str]]
_Hits = dict[int, _HitRow]


def _cells(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _clip(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if _cells(text) <= width:
        return text
    used = 1
    for index, character in enumerate(text):
        used += _cells(character)
        if used > width:
            return text[:index] + "…"
    return text


@dataclass(frozen=True, slots=True)
class _MenuBox:
    left: int
    top: int
    width: int
    height: int

    @classmethod
    def centered(cls, columns: int, rows: int) -> _MenuBox:
        width, height = min(54, max(1, columns - 6)), min(16, max(1, rows - 4))
        return cls((columns - 1 - width) // 2, (rows - height) // 2, width, height)

    @property
    def interior(self) -> tuple[int, int]:
        return max(1, self.width - 2), max(1, self.height - 2)


def _buttons(choices: Iterable[tuple[str, str]], width: int) -> tuple[list[str], _Hits]:
    rows: list[str] = []
    hits: _Hits = {}
    row = ""
    for identity, button in choices:
        length = _cells(button)
        if length > width:
            continue
        separator = " " if row else ""
        previous = _cells(row)
        if previous + len(separator) + length > width:
            rows.append(row)
            row, separator, previous = "", "", 0
        start = previous + len(separator) + 1
        hits.setdefault(len(rows) + 1, []).append((start, start + length, identity))
        row += separator + button
    if row:
        rows.append(row)
    return rows, hits


def _pointer(event: str, hits: _Hits) -> tuple[str, str] | None:
    pieces = event.split("\t")
    if len(pieces) != 5 or pieces[:2] != ["pointer", "0"] or pieces[4] not in {"M", "m"}:
        return None
    try:
        column, row = int(pieces[2]), int(pieces[3])
    except ValueError:
        return None
    target = next((identity for first, end, identity in hits.get(row, ()) if first <= column < end), None)
    return (pieces[4], target) if target is not None else None


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - editor_display_width(text, joined_emoji=False))


def _themed_rows(rows: Iterable[str], width: int, theme: MenuTheme, color: bool) -> str:
    if not color:
        return "\n".join(rows)
    return "\n".join(
        theme.style(_pad(row, width))
        for row in rows
    )


@dataclass(frozen=True, slots=True)
class _EditorLayout:
    physical: tuple[int, int]
    left: int
    right: int
    first: int
    last: int
    wide: bool

    @property
    def pane_size(self) -> tuple[int, int]:
        columns, _ = self.physical
        pane_columns = max(1, columns - self.left - self.right - (2 if self.wide else 1))
        # The pinned editor frame has a title, a status line and two or three
        # shortcut lines. Reserve its complete writing region inside our own chrome.
        overhead = 4 if pane_columns >= 46 else 5
        return pane_columns, max(1, self.last - self.first) + overhead


class _EditorChrome:
    """Paint terminal sections around the retained editor's native writing viewport."""

    def __init__(
        self, host: EditorTerminal, theme: MenuTheme, state: EditorSession, *,
        focused: bool, advice_open: bool, manuscripts: tuple[str, ...],
        navigation: bool, workspace: str, session: str,
        select_menu: Callable[["_EditorChrome", EditorAction], EditorAction | DocumentSelection | None],
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False,
        run_advice: Callable[["_EditorChrome", EditorAction], None] | None = None,
        on_advice_visibility: Callable[[bool], None] | None = None,
        authorize_suspended_close: Callable[[], bool] | None = None,
    ) -> None:
        self._host = host
        self._theme = theme
        self._state = state
        self._advice = state.advice
        self._focused = focused
        self._editing_source = editing_source
        self._advice_open = advice_open
        self._manuscripts = manuscripts
        self._navigation = navigation
        self._workspace = workspace
        self._session = session
        self._select_menu = select_menu
        self._observe_edit = observe_edit
        self._run_advice = run_advice
        self._on_advice_visibility = on_advice_visibility
        self._authorize_suspended_close = authorize_suspended_close
        self._advice_hits: _Hits = {}
        self._advice_press = None
        self._draft_repaint = False
        self._size: tuple[int, int] | None = None
        self._hits: _Hits = {}
        self._bindings = ActionShortcuts[str]()
        self._frame: tuple[str, tuple[int, int], tuple[int, int] | None] | None = None
        self._control: str | None = None
        self._pressed: tuple[str, tuple[int, int] | None] | None = None
        self.deferred_action: EditorAction | DocumentSelection | None = None
        self.action: EditorAction | DocumentSelection | None = None

    def _layout(self, size: tuple[int, int]) -> _EditorLayout:
        columns, height = size
        wide = columns >= _WIDE_COLUMNS and height >= _WIDE_ROWS
        left = _RAIL_COLUMNS if wide and not self._focused else 0
        right = _ADVICE_COLUMNS if wide and not self._focused and self._advice_open else 0
        compact_advice = columns >= 38 and height >= 12 and self._advice_open and not self._focused
        first = 10 if wide else min(5 if compact_advice else 4, max(0, height - 2))
        footer_rows = 4 if wide or compact_advice and self._run_advice is not None else 3
        last = max(first + 1, height - footer_rows)
        return _EditorLayout(size, left, right, first, last, wide)

    def terminal_size(self) -> tuple[int, int]:
        return self._layout(self._host.terminal_size()).pane_size

    def color_enabled(self) -> bool:
        # Story supplies the palette after the borrowed plain-text frame is acknowledged.
        return False

    def present(self, frame: str) -> None:
        self.present_editor_frame(frame, size=self.terminal_size(), cursor=None)

    def _paint_layout(
        self, frame: str, layout: _EditorLayout, *, cursor: tuple[int, int] | None,
        menu: tuple[_MenuBox, list[str]] | None = None,
        inline_advice: bool = False,
    ) -> tuple[str, _Hits, ActionShortcuts[str], tuple[int, int] | None]:
        columns, height = layout.physical
        width = max(1, columns - 1)
        rows: list[list[tuple[int, str, bool]]] = [[] for _ in range(height)]
        hits: _Hits = {}
        bindings = ActionShortcuts[str]()

        def put(row: int, column: int, text: str, *, selected: bool = False) -> None:
            if 0 <= row < height and column < width and text:
                rows[row].append((column, text, selected))

        def button(
            row: int, column: int, action: EditorAction, label: str, available: int, *, compact: bool = False,
        ) -> int:
            enabled = action is not EditorAction.REVIEW or self._can_review
            focused = self._control == action
            key = _EDITOR_SHORTCUTS[action]
            prefix = (">" if compact else "> ") if focused else ""
            label_room = available - _cells(prefix + ActionShortcuts.caption("", key))
            if label_room < 1 or not 0 <= row < height:
                return 0
            face = prefix + ActionShortcuts.caption(_clip(label, label_room), key)
            length = _cells(face)
            put(row, column, face, selected=focused)
            if enabled:
                hits.setdefault(row + 1, []).append((column + 1, column + length + 1, action.value))
                bindings.bind(action.value, key)
            return length + 1

        def pair(
            row: int, column: int, edge: int,
            first: tuple[EditorAction, str], second: tuple[EditorAction, str],
        ) -> None:
            second_width = _cells(ActionShortcuts.caption(second[1], _EDITOR_SHORTCUTS[second[0]]))
            if self._control == second[0]:
                second_width += 2
            first_minimum = 2 + _cells(ActionShortcuts.caption("", _EDITOR_SHORTCUTS[first[0]]))
            if self._control == first[0]:
                first_minimum += 2
            if edge - column >= first_minimum + second_width:
                column += button(row, column, *first, edge - column - second_width - 1)
            button(row, column, *second, edge - column)

        state = self._state
        saved = "Modified" if state.dirty else "Saved" if state.revision else "Draft"
        name = sanitize_terminal_text(state.document.title or state.document.path).replace("\n", " ")
        original = frame.split("\n")
        format_name = "Markdown source" if self._editing_source else "Markdown"
        title_name = self._workspace if layout.wide and self._workspace else name
        if self._editing_source and not layout.wide:
            title_name = format_name
        put(0, 1, _clip(f"Story / {title_name}   {saved}", width - 1))
        if inline_advice and not layout.wide:
            put(1, 1, _clip(sanitize_terminal_text(state.document.path).replace("\n", " "), width - 1))

        center = layout.left + (2 if layout.wide else 1)
        edge = width - layout.right
        show_advice = self._advice_open and not self._focused
        if layout.wide:
            pair(3, center - 1, edge, (EditorAction.DOCUMENT, "Documents"), (EditorAction.TOOLS, "Tools"))
            pair(5, center - 1, edge, (EditorAction.ACTIONS, "File menu"), (EditorAction.SAVE, "Save"))
            if not layout.right:
                button(7, center - 1, EditorAction.ADVICE, "Show advice", edge - center + 1)
        else:
            left = 1 if columns >= 36 else 0
            pair(2, left, width, (EditorAction.DOCUMENT, "Docs"), (EditorAction.SAVE, "Save"))
            if height >= 8:
                pair(height - 3, left, width, (EditorAction.ACTIONS, "File"), (EditorAction.TOOLS, "Tools"))
                if show_advice and columns >= 38 and height >= 12:
                    first = button(3, 0, EditorAction.ADVICE, "Hide advice", width, compact=True)
                    button(3, first, EditorAction.SPECIALIST, "Specialist", width - first, compact=True)
                    column = 0
                    for action, label in ((EditorAction.ASK, "Ask"), (EditorAction.REVIEW, "Review"),
                                          (EditorAction.REFERENCES, "Refs")):
                        column += button(4, column, action, label, width - column, compact=True)
                else:
                    label = "Hide advice" if show_advice else "Show advice"
                    button(3, left, EditorAction.ADVICE, label, width - left)
                if show_advice and not inline_advice and self._run_advice is not None and height >= 12:
                    button(height - 4, left, EditorAction.ADVICE_TOOLS, "More", width - left)

        if layout.left:
            sidebar_width = layout.left - 2
            put(3, 1, "DOCUMENTS")
            session = sanitize_terminal_text(self._session).replace("\n", " ") or "Writing session"
            put(5, 1, _clip(session, sidebar_width))
            core = (mode for mode in state.modes if mode.value != "manuscript")
            for index, mode in enumerate(core):
                marker = "> " if mode.value == state.document.mode else "  "
                put(8 + index * 2, 1, _clip(marker + mode.label, sidebar_width))
            paths = self._manuscripts
            if state.document.mode == "manuscript" and state.document.path not in paths:
                paths = (*paths, state.document.path)
            if len(paths) > 2 and state.document.path in paths[2:]:
                selected = paths.index(state.document.path)
                paths = paths[selected - 1:selected + 1]
            for index, path in enumerate(paths[:2]):
                row = 18 + index * 2
                if row >= height - 4:
                    break
                path_label = sanitize_terminal_text(path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ").title())
                marker = "> " if path == state.document.path else "  "
                put(row, 1, _clip(marker + path_label, sidebar_width))

        if layout.right:
            advice_column = columns - layout.right + 1
            available = width - advice_column
            if self._run_advice is not None:
                put(2, advice_column, "ADVICE")
            if inline_advice:
                size = _cells(ActionShortcuts.caption("Hide", "F7"))
                button(2, width - size, EditorAction.ADVICE, "Hide", size)
            else:
                button(3, advice_column, EditorAction.ADVICE, "Hide advice", available)
                button(5, advice_column, EditorAction.SPECIALIST, "Specialist", available)
                specialist = next((item.label for item in state.specialists if item.value == state.specialist), "")
                put(6, advice_column, _clip(specialist, available))
                button(8, advice_column, EditorAction.ASK, "Ask", available)
                button(9, advice_column, EditorAction.REVIEW, "Review saved", available)
                button(10, advice_column, EditorAction.REFERENCES, "Choose references", available)
                if not self._can_review:
                    put(11, advice_column, "Save first to review")
                if self._run_advice is not None:
                    button(12, advice_column, EditorAction.ADVICE_TOOLS, "More", available)
                if self._advice is None:
                    put(15, advice_column, "No advice yet")
                else:
                    lines = _wrap(sanitize_terminal_text(self._advice.text), available)[:3]
                    for index, line in enumerate(lines, 15):
                        put(index, advice_column, line)
                if self._navigation and self._run_advice is None:
                    put(height - 6, advice_column, "Codex")
            if self._run_advice is not None:
                lines = _wrap(sanitize_terminal_text(state.document.path), max(1, available))[:2]
                for row, line in enumerate(lines, height - 6):
                    put(row, advice_column, line)

        shifted = None
        if height >= 5:
            for index, line in enumerate(original[1:1 + max(1, layout.last - layout.first)]):
                removed = 0
                if not self._editing_source:
                    prefix = _LINE_GUTTER.match(line)
                    removed = prefix.end() if prefix is not None else 0
                    if line[removed:].startswith("# "):
                        removed += 2
                column = center
                candidate = line[removed:]
                if cursor is not None and cursor[0] == index + 1 and column < edge:
                    shifted = (layout.first + index, min(edge - 1, center + max(0, cursor[1] - removed)))
                row = layout.first + index
                put(row, column, _clip(candidate, edge - column))
                if row < height and column < edge:
                    hits.setdefault(row + 1, []).append((column + 1, edge + 1, _DRAFT))
        if height >= 3:
            close_row = height - 2 if layout.wide else height - 1
            button(close_row, 1, EditorAction.EXIT, "Close editor", width - 1)
            if layout.wide:
                status = f"{name}  ·  {saved}  ·  UTF-8  ·  {format_name}"
                put(height - 1, 1, _clip(status, width - 1))
        # The source footer includes exact revision information and any host result.
        # Display it when actionable, without putting it in the manuscript buffer.
        if state.message and not inline_advice:
            message_row = height - (3 if layout.wide else 2)
            put(message_row, 2, _clip(sanitize_terminal_text(state.message).replace("\n", " "), width - 2))

        output = []
        color = self._host.color_enabled()
        for index, row in enumerate(rows):
            menu_left = None
            if menu is not None:
                box, menu_rows = menu
                relative = index - box.top
                if 0 <= relative < len(menu_rows):
                    right = box.left + box.width
                    row = [(start, text, selected) for start, text, selected in row
                           if start + _cells(text) <= box.left or start >= right]
                    menu_left = box.left
                    value = menu_rows[relative]
                    focused = value.startswith(">" if inline_advice else "|> ")
                    row.append((box.left, value, focused))
            parts: list[str] = []
            offset = 0
            edges = ((layout.left, width - layout.right, width) if 2 <= index < height - 3 else (width,))

            def paint(text: str, start: int, selected: bool = False) -> None:
                if not color:
                    parts.append(text)
                elif start == menu_left:
                    parts.append(self._theme.style(text, focused=selected))
                elif selected:
                    parts.append(self._theme.style(text, focused=True))
                elif start < layout.left or start >= width - layout.right or index < 2 or index >= height - 3:
                    ink, surface = (252, 234) if self._theme is MenuTheme.DARK else (17, 255)
                    parts.append(f"\x1b[38;5;{ink};48;5;{surface}m{text}\x1b[0m")
                else:
                    ink, surface = (252, 233) if self._theme is MenuTheme.DARK else (17, 231)
                    parts.append(f"\x1b[38;5;{ink};48;5;{surface}m{text}\x1b[0m")

            for column, value, selected in sorted(row):
                if column < offset:
                    continue
                for limit in sorted({*(limit for limit in edges if offset < limit < column), column}):
                    if limit > offset:
                        paint(" " * (limit - offset), offset)
                        offset = limit
                paint(value, column, selected)
                offset = column + _cells(value)
            for limit in (limit for limit in sorted(set(edges)) if limit > offset):
                paint(" " * (limit - offset), offset)
                offset = limit
            line = "".join(parts)
            output.append(line if color else line.rstrip())
        return "\n".join(output), hits, bindings, shifted if self._control is None else None

    def present_editor_frame(
        self, frame: str, *, size: tuple[int, int], cursor: tuple[int, int] | None, cache: bool = True,
    ) -> bool:
        physical = self._host.terminal_size()
        layout = self._layout(physical)
        if layout.pane_size != size:
            return False
        if physical != self._size:
            self._pressed = None
            self._size, self._hits = None, {}
        painted, hits, bindings, shifted = self._paint_layout(frame, layout, cursor=cursor)
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            if not native(painted, size=physical, cursor=shifted):
                return False
        else:
            self._host.present(painted)
            if self._host.terminal_size() != physical:
                return False
        self._size, self._hits, self._bindings = physical, hits, bindings
        if cache:
            self._frame = frame, size, cursor
            self._draft_repaint = False
        return True

    def read_event(self) -> str | None:
        event = self._host.read_event()
        physical = self._host.terminal_size()
        is_pointer = event is not None and event.startswith("pointer\t")
        stale = physical != self._size
        if stale:
            self._pressed = None
            if self._frame is not None and (is_pointer or event in _FOCUS_STEPS or event == "idle"):
                frame, size, cursor = self._frame
                if self.terminal_size() == size:
                    self.present_editor_frame(frame, size=size, cursor=cursor)
                return "idle"
        selected = None if stale else self._bindings.resolve(event, allow_text=False)
        if selected is not None:
            self._pressed = None
        elif is_pointer:
            selected = self._click(event)
            if selected is None:
                return "idle"
        elif event == "key\tshift_tab" or self._control is not None and event in _FOCUS_STEPS:
            self._move_focus(event)
            return "idle"
        elif self._control is not None and event == "key\tenter":
            selected = self._control
        elif self._control is not None and (event == "key\tescape" or (event or "").startswith("text\t")):
            self._focus(None)
            if event == "key\tescape":
                return "idle"
        if selected == _DRAFT:
            self._focus(None)
            return "idle"
        layout = self._layout(physical)
        action = EditorAction(selected) if selected else _COMMAND_KEYS.get(event)
        if event == "key\tpage_down" and not layout.wide:
            action = EditorAction.TOOLS
        if action is None:
            if self._control is not None and event not in (None, "key\teof"):
                return "idle"
            if self._observe_edit is not None:
                self._observe_edit(event)
            return event
        if action is EditorAction.REVIEW and not self._can_review:
            return "idle"
        if action is EditorAction.ADVICE and self._run_advice is not None:
            self._set_advice_visible(not (self._advice_open and not self._focused))
            self._restore_editor_frame()
            return "key\tunknown"
        if action is EditorAction.SAVE and not any(
            identity == EditorAction.SAVE.value for row in self._hits.values() for _, _, identity in row
        ):
            return "idle"
        if action in _NAVIGATION_ACTIONS and not self._navigation:
            return "idle"
        if action in _EDITOR_MENUS:
            self._pressed = None
            action = self._select_menu(self, action)
            if self.deferred_action is not None:
                self.action = self.deferred_action
                return None
            if action is None:
                self._restore_editor_frame()
                return "idle"
        if action is EditorAction.SAVE and self._run_advice is not None and self._advice_open and not self._focused:
            self._run_advice(self, action)
            self._draft_repaint = True
            self._restore_editor_frame()
            return "key\tunknown"
        if action in _ADVICE_ACTIONS and self._run_advice is not None:
            self.run_advice(action)
            if self.deferred_action is not None:
                self.action = self.deferred_action
                return None
            return "key\tunknown"
        self.action = action
        return None

    def run_advice(self, action: EditorAction) -> None:
        if self._run_advice is None:
            return
        self._set_advice_visible(True)
        self._pressed = None
        self._run_advice(self, action)
        self._advice_hits = {}
        self._advice_press = None
        if self.deferred_action is None:
            self._restore_editor_frame()

    def _set_advice_visible(self, visible: bool) -> None:
        if self._advice_open == visible and (not visible or not self._focused):
            return
        self._advice_open = visible
        if visible:
            self._focused = False
        if self._on_advice_visibility is not None:
            self._on_advice_visibility(visible)

    def cache_advice(self, advice: Advice | None) -> None:
        self._advice = advice

    def advice_bounds(self) -> AdviceBounds:
        layout = self._layout(self._host.terminal_size())
        columns, height = layout.physical
        if layout.right:
            return AdviceBounds(columns - layout.right + 1, 4, layout.right - 2, height - 12)
        top = min(6, max(4, height - 5))
        return AdviceBounds(1, top, max(1, columns - 2), max(1, height - top - 1))

    def _advice_base(self, layout: _EditorLayout) -> tuple[str, tuple[int, int] | None]:
        if self._frame is not None and not self._draft_repaint:
            frame, size, cursor = self._frame
            if size == layout.pane_size:
                return frame, cursor
        # Only the draft rows are needed; the chrome owns the surrounding labels.
        buffer = self._state.buffer
        previous = buffer.viewport_state()
        try:
            width = max(1, layout.pane_size[0] - 1)
            writing = buffer.render(width, max(1, layout.last - layout.first), native_caret=True, line_numbers=True)
            cursor = None if writing.cursor is None else (writing.cursor[0] + 1, writing.cursor[1])
            return "\n" + "\n".join(writing.rows), cursor
        finally:
            buffer.restore_viewport(previous)

    def present_advice(self, panel: AdvicePanel, bounds: AdviceBounds) -> bool:
        if self.advice_bounds() != bounds:
            return False
        physical = self._host.terminal_size()
        layout = self._layout(physical)
        frame, _ = self._advice_base(layout)
        box = _MenuBox(bounds.left, bounds.top, bounds.width, bounds.height)
        rows = [_pad(line, bounds.width) for line in panel.rows]
        painted, hits, _, _ = self._paint_layout(frame, layout, cursor=None, menu=(box, rows), inline_advice=True)
        self._advice_hits = hits
        cursor = None if panel.cursor is None else (bounds.top + panel.cursor[0], bounds.left + panel.cursor[1])
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            return native(painted, size=physical, cursor=cursor)
        self._host.present(painted)
        return physical == self._host.terminal_size()

    def read_advice_event(self, bounds: AdviceBounds) -> str | None:
        if self.deferred_action is not None:
            return "key\teof"
        event = self._host.read_event()
        if self.advice_bounds() != bounds:
            self._advice_press = None
            if event is not None and event.startswith("pointer\t"):
                return "idle"
        if event == "key\tf7":
            return self._suspend_advice()
        if event is None or not event.startswith("pointer\t"):
            return event
        hit = _pointer(event, self._advice_hits)
        if hit is not None and hit[1] in {EditorAction.ADVICE, EditorAction.SPECIALIST, EditorAction.REFERENCES}:
            phase, identity = hit
            if phase == "M":
                self._advice_press = bounds, identity
                return "idle"
            if self._advice_press == (bounds, identity):
                self._advice_press = None
                if identity == EditorAction.ADVICE:
                    return self._suspend_advice()
                return "key\t" + _EDITOR_SHORTCUTS[EditorAction(identity)].lower()
        self._advice_press = None
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            return "key\tunknown"
        parts[2:4] = str(int(parts[2]) - bounds.left), str(int(parts[3]) - bounds.top)
        if int(parts[2]) < 1 or int(parts[3]) < 1:
            parts[2:4] = "0", "0"
        return "\t".join(parts)

    def _suspend_advice(self) -> str | None:
        self._set_advice_visible(False)
        control, self._control = self._control, None
        self._pressed = None
        try:
            return self._read_suspended_advice()
        finally:
            self._control = control
            self._pressed = None

    def _read_suspended_advice(self) -> str | None:
        while self.deferred_action is None:
            size = self._host.terminal_size()
            layout = self._layout(size)
            frame, cursor = self._advice_base(layout)
            if not self.present_editor_frame(frame, size=layout.pane_size, cursor=cursor, cache=False):
                continue
            event = self._host.read_event()
            if event in (None, "key\teof", "key\tinterrupt"):
                return event
            if self._host.terminal_size() != size:
                self._pressed = None
                if event.startswith("pointer\t"):
                    continue
            selected = self._bindings.resolve(event, allow_text=False)
            if event.startswith("pointer\t"):
                selected = self._click(event)
                if selected is None:
                    continue
            elif event == "key\tshift_tab" or self._control is not None and event in _FOCUS_STEPS:
                self._move_focus(event)
                continue
            elif self._control is not None and event == "key\tenter":
                selected = self._control
            self._pressed = None
            if selected == _DRAFT or event == "key\tescape":
                self._control = None
                continue
            action = EditorAction(selected) if selected else _COMMAND_KEYS.get(event)
            if action is EditorAction.ADVICE:
                self._set_advice_visible(True)
                return "idle"
            if action in _EDITOR_MENUS:
                try:
                    action = self._select_menu(self, action)
                finally:
                    self._set_advice_visible(False)
                if isinstance(action, DocumentSelection) and action.mode == self._state.document.mode and (
                    action.path is None or action.path == self._state.document.path
                ):
                    continue
                self._apply_suspended_action(action)
                continue
            if action in (EditorAction.SAVE, EditorAction.EXIT):
                self._apply_suspended_action(action)
                continue
            kind, _, key = event.partition("\t")
            if kind == "text" or (kind == "key" and key.removeprefix("shift_") in _SUSPENDED_EDITS):
                self._control = None
                if self._observe_edit is not None:
                    self._observe_edit(event)
                self._state.handle_event(event)
                self._draft_repaint = True
        return "key\teof"

    def _apply_suspended_action(self, action: EditorAction | DocumentSelection | None) -> None:
        if action is None:
            return
        if action is EditorAction.EXIT and self._authorize_suspended_close is not None:
            self._set_advice_visible(True)
            try:
                if self._authorize_suspended_close():
                    self.deferred_action = EditorAction.EXIT_CONFIRMED
            finally:
                self._set_advice_visible(False)
            return
        if action in (EditorAction.SAVE, EditorAction.PREVIEW, EditorAction.EDIT) and self._run_advice is not None:
            self._set_advice_visible(True)
            try:
                self._run_advice(self, action)
            finally:
                self._set_advice_visible(False)
                self._draft_repaint = True
            return
        # Context changes must unwind the retained form before the editor dispatches them.
        self.deferred_action = action

    @property
    def _can_review(self) -> bool:
        return self._state.revision is not None

    def read_menu_event(self, size: tuple[int, int]) -> str | None:
        event = self._host.read_event()
        if event is None or not event.startswith("pointer\t"):
            return event
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            return "key\tunknown"
        box = _MenuBox.centered(*size)
        column, row = int(parts[2]) - box.left - 1, int(parts[3]) - box.top - 1
        width, height = box.interior
        if not (1 <= column <= width and 1 <= row <= height):
            column, row = 0, 0
        parts[2:4] = str(column), str(row)
        return "\t".join(parts)

    def present_menu(self, lines: list[str], physical: tuple[int, int]) -> bool:
        if self._frame is None or physical != self._host.terminal_size():
            return False
        layout = self._layout(physical)
        frame, _ = self._advice_base(layout)
        box = _MenuBox.centered(*physical)
        width, height = box.interior
        if box.width < 14 or box.height < 7:
            rows = [_clip("Resize or Esc", box.width)]
        else:
            horizontal = "+" + "-" * width + "+"
            body = [f"|{_pad(_clip(line, width), width)}|" for line in lines[:height]]
            body.extend("|" + " " * width + "|" for _ in range(height - len(body)))
            rows = [horizontal, *body, horizontal]
        painted, _, _, _ = self._paint_layout(frame, layout, cursor=None, menu=(box, rows))
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            return native(painted, size=physical, cursor=None)
        self._host.present(painted)
        return physical == self._host.terminal_size()

    def _restore_editor_frame(self) -> None:
        layout = self._layout(self._host.terminal_size())
        frame, cursor = self._advice_base(layout)
        self.present_editor_frame(frame, size=layout.pane_size, cursor=cursor, cache=False)

    def _focus(self, control: str | None) -> None:
        self._control = control
        self._pressed = None
        if self._frame is not None:
            self._restore_editor_frame()

    def _move_focus(self, event: str) -> None:
        controls = tuple(dict.fromkeys(
            identity for row in sorted(self._hits) for _, _, identity in sorted(self._hits[row])
        ))
        if controls:
            # Shift+Tab leaves the draft; regular Tab remains indentation in it.
            current = self._control or _DRAFT
            index = controls.index(current) if current in controls else 0
            control = controls[(index + _FOCUS_STEPS[event]) % len(controls)]
            self._focus(None if control == _DRAFT else control)

    def _click(self, event: str) -> str | None:
        hit = _pointer(event, self._hits)
        if hit is not None and hit[0] == "M":
            self._pressed = hit[1], self._size
            return None
        selected = hit[1] if hit is not None and self._pressed == (hit[1], self._size) else None
        self._pressed = None
        return selected

    def close_view(self) -> None:
        self._host.close_view()


class WritingEditorView:
    """Run one editor borrow at a time, plus short-lived menus and pagers."""

    def __init__(
        self, terminal: InteractiveTerminal, theme: MenuTheme, *, can_commit: bool,
        navigation: bool = False, workspace: str = "", session: str = "",
    ) -> None:
        self._terminal = InteractiveExternalViewer(terminal)
        self._picker = InteractiveChoiceMenu(terminal)
        self._prompt = InteractivePromptInput(terminal)
        self._theme = theme
        self._can_commit = can_commit
        self._navigation = navigation
        self._workspace = sanitize_terminal_text(workspace).replace("\n", " ")
        self._session = session
        self._inline: InlineAdvice | None = None

    def set_theme(self, theme: MenuTheme) -> None:
        self._theme = theme

    def edit(
        self, run: Callable[[EditorTerminal], None], *, state: EditorSession, focused: bool,
        advice_open: bool = True, manuscripts: tuple[str, ...] = (),
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False, can_manage_files: bool = False,
        run_advice: Callable[[EditorAction], Advice | None] | None = None,
        reference_summary: Callable[[], str] | None = None,
        on_advice_visibility: Callable[[bool], None] | None = None,
        has_conversations: bool = False,
        authorize_suspended_close: Callable[[], bool] | None = None,
    ) -> EditorAction | DocumentSelection | None:
        action = None

        def visit(host: EditorTerminal) -> None:
            nonlocal action
            set_caret = getattr(host, "set_editor_caret", None)
            if callable(set_caret):
                set_caret(_EDITOR_CARET_COLORS[self._theme])
            def select_menu(chrome: _EditorChrome, menu: EditorAction) -> EditorAction | DocumentSelection | None:
                if menu is EditorAction.DOCUMENT:
                    return self._select_document(host, chrome, state, manuscripts)
                title, options = self._action_choices(
                    menu, focused=focused, can_review=state.revision is not None,
                    has_advice=False, advice_open=advice_open, can_manage_files=can_manage_files and not state.dirty,
                )
                initial = None
                while True:
                    selection = _read_actions(host, title, _menu_buttons(options), self._theme, chrome=chrome, initial=initial)
                    if selection is None:
                        return None
                    selected = options[selection][0]
                    if selected is not EditorAction.ADVICE_TOOLS or run_advice is None:
                        return selected
                    chrome.run_advice(selected)
                    if chrome.deferred_action is not None:
                        return None
                    initial = selection

            def run_inline(chrome: _EditorChrome, action: EditorAction) -> None:
                if run_advice is None:
                    return
                def invoke(target: EditorAction) -> None:
                    chrome.cache_advice(run_advice(target))

                inline = InlineAdvice(
                    chrome, lambda: invoke(EditorAction.REFERENCES),
                    reference_summary or (lambda: "No references selected"),
                )
                previous, self._inline = self._inline, inline
                try:
                    if action is not EditorAction.ADVICE_TOOLS:
                        invoke(action)
                        return
                    _, options = self._action_choices(
                        action, focused=False, can_review=state.revision is not None,
                        has_advice=True, advice_open=True, has_conversations=has_conversations,
                    )
                    more = tuple((option.value, label) for option, label, _ in options
                                 if option in (EditorAction.HISTORY, EditorAction.CONVERSATIONS, EditorAction.AUTH))
                    selected = None
                    while choice := inline.choose("More Advice", more, initial=selected):
                        invoke(EditorAction(choice))
                        selected = choice
                finally:
                    self._inline = previous

            chrome = _EditorChrome(
                host, self._theme, state, focused=focused,
                advice_open=advice_open, manuscripts=manuscripts, navigation=self._navigation,
                workspace=self._workspace, session=self._session,
                observe_edit=observe_edit, editing_source=editing_source, select_menu=select_menu,
                run_advice=run_inline if run_advice is not None else None, on_advice_visibility=on_advice_visibility,
                authorize_suspended_close=authorize_suspended_close,
            )
            try:
                run(chrome)
            finally:
                if observe_edit is not None:
                    observe_edit(None)
            action = chrome.action

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return action

    def _select_document(
        self, host: EditorTerminal, chrome: _EditorChrome, state: EditorSession, manuscripts: tuple[str, ...],
    ) -> DocumentSelection | None:
        modes = state.modes
        if not modes:
            return None
        current = next((i for i, mode in enumerate(modes) if mode.value == state.document.mode), 0)
        selection = _read_actions(
            host, "Writing mode", [(mode.label, True, None) for mode in modes], self._theme,
            chrome=chrome, initial=current,
        )
        if selection is None:
            return None
        mode = modes[selection].value
        if mode != "manuscript" or not manuscripts:
            return DocumentSelection(mode)
        current = next((i for i, path in enumerate(manuscripts) if path == state.document.path), 0)
        selection = _read_actions(
            host, "Choose manuscript", [(path, True, None) for path in manuscripts], self._theme,
            chrome=chrome, initial=current,
        )
        return DocumentSelection(mode, manuscripts[selection]) if selection is not None else None

    def choose(
        self, title: str, options: Iterable[tuple[str, str]], *,
        selected: str | None = None, highlighted: str | None = None, toggle: bool = False,
        disabled: frozenset[str] = frozenset(), pointer_pages: bool = False, note: str = "",
        shortcuts: dict[str, str] | None = None,
    ) -> str | None:
        if self._inline is not None:
            return self._inline.choose(
                title, tuple(options), initial=highlighted or selected, disabled=disabled, note=note, keys=shortcuts,
            )
        choices = tuple(Choice(identity, label, enabled=identity not in disabled) for identity, label in options)
        if not choices:
            return None
        outcome = self._picker.read(
            title, choices, theme=self._theme, selected_id=selected, highlighted_id=highlighted,
            space_select=toggle, pointer_pages=pointer_pages, show_shortcuts=True,
        )
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def _action_choices(
        self, menu: EditorAction, *, focused: bool, can_review: bool, has_advice: bool,
        advice_open: bool = False, can_manage_files: bool = False, has_conversations: bool = False,
    ) -> tuple[str, list[tuple[EditorAction, str, bool]]]:
        match menu:
            case EditorAction.ACTIONS:
                title = "Manuscript actions"
                actions = (EditorAction.NEW,)
                if can_manage_files:
                    actions += (EditorAction.RENAME, EditorAction.DELETE)
                actions += (EditorAction.COMMIT, EditorAction.PAUSE, EditorAction.EXIT)
            case EditorAction.ADVICE_TOOLS:
                title = "Editor · Advice"
                actions = (
                    EditorAction.SPECIALIST, EditorAction.ASK, EditorAction.REVIEW,
                    EditorAction.REFERENCES, EditorAction.AUTH, EditorAction.HISTORY, EditorAction.ADVICE,
                )
                if has_conversations:
                    actions += (EditorAction.CONVERSATIONS,)
            case _:
                title = "Editor · Tools"
                actions = (
                    EditorAction.SOURCE, EditorAction.PREVIEW, EditorAction.FOCUS, EditorAction.EDIT,
                    EditorAction.ADVICE_TOOLS, EditorAction.HELP, EditorAction.SETTINGS,
                    EditorAction.WORKSPACE, EditorAction.SESSIONS,
                )
        options = [
            (action, (
                ("Hide advice" if advice_open and not focused else "Show advice")
                if action is EditorAction.ADVICE else _action_label(action, focused, can_review)
            ), action is not EditorAction.REVIEW or can_review)
            for action in actions
            if (action not in _NAVIGATION_ACTIONS or self._navigation)
            and (action is not EditorAction.HISTORY or has_advice)
            and (action is not EditorAction.COMMIT or self._can_commit)
        ]
        return title, options

    def actions(
        self, menu: EditorAction, *, focused: bool, can_review: bool, has_advice: bool,
        advice_open: bool = False, can_manage_files: bool = False, has_conversations: bool = False,
    ) -> EditorAction | None:
        title, options = self._action_choices(
            menu, focused=focused, can_review=can_review, has_advice=has_advice,
            advice_open=advice_open, can_manage_files=can_manage_files, has_conversations=has_conversations,
        )
        choice = None

        def visit(host: EditorTerminal) -> None:
            nonlocal choice
            selection = _read_actions(host, title, _menu_buttons(options), self._theme)
            if selection is not None:
                choice = options[selection][0]

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return choice

    def prompt(
        self, label: str, *, default: str | None = None, field: str | None = None,
        submit: str = "Continue", references: bool = False,
    ) -> str | None:
        if self._inline is not None:
            return self._inline.prompt(label, default=default, field=field, submit=submit, references=references)
        outcome = self._prompt.read_prompt(Prompt(label, default=default))
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def references(
        self, options: tuple[tuple[str, str], ...], *, selected: frozenset[str], limit: int,
    ) -> frozenset[str] | None:
        if self._inline is not None:
            return self._inline.references(options, selected, limit)
        marked = set(selected)
        focus = None
        while True:
            choices = (("done", "Done"), *((identity, ("[x] " if identity in marked else "[ ] ") + label)
                                            for identity, label in options))
            focus = self.choose("Reference sources", choices, highlighted=focus, toggle=True)
            if focus is None:
                return None
            if focus == "done":
                return frozenset(marked)
            if focus in marked:
                marked.remove(focus)
            elif len(marked) < limit:
                marked.add(focus)

    def review_scope(
        self, path: str, revision: str, *, references: bool = True,
        validate_range: Callable[[int, int], bool] = lambda start, end: True,
        line_count: int | None = None,
    ) -> tuple[int | None, int | None] | None:
        if self._inline is None:
            return None
        return self._inline.review_scope(
            path, revision, references=references, validate_range=validate_range, line_count=line_count,
        )

    def review_comparison(self, path: str, prior: str | None, current: str, confirm: str = "Review saved") -> bool:
        if self._inline is not None:
            return self._inline.review_comparison(path, prior, current, confirm)
        lines = "\n".join(line for line in (path, prior, current) if line is not None)
        return self.page("Review saved revision", lines, confirm=confirm)

    def progress(self, title: str, detail: str = "") -> bool:
        if self._inline is None:
            return False
        self._inline.progress(title, detail)
        return True

    def new_conversation(
        self, specialists: tuple[tuple[str, str], ...], selected: str | None,
    ) -> tuple[str, str] | None:
        if self._inline is not None:
            return self._inline.new_conversation(specialists, selected)
        title = self.prompt("Conversation title")
        if title is None:
            return None
        specialist = self.choose("Specialist", specialists, selected=selected)
        return (title, specialist) if specialist is not None else None

    def conversation(
        self,
        listing: tuple[tuple[str, str, str], ...],
        *,
        selected: str | None,
        open_history: bool,
        title: str,
        specialist: str,
        history: str,
        actions: tuple[tuple[str, str], ...],
    ) -> str | None:
        if self._inline is not None:
            if selected is None or not open_history:
                options = (*((identity, name) for identity, name, _ in listing), ("new", "New conversation"))
                return self._inline.choose("Conversations", options, initial=selected)
            options = (*actions, ("history", "Saved turns"), ("list", "Conversations"))
            while choice := self._inline.choose(title, options, note=specialist):
                if choice != "history":
                    return choice
                self._inline.page("Saved turns", history)
            return None
        choice = None

        def visit(host: EditorTerminal) -> None:
            nonlocal choice
            choice = _read_conversations(host, self._theme, listing, selected, open_history, title,
                                         specialist, history, actions)

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return choice

    def page(self, title: str, text: str, *, confirm: str | None = None, references: bool = False) -> bool:
        if self._inline is not None:
            return self._inline.page(title, text, confirm, references=references)
        approved = False

        def visit(host: EditorTerminal) -> None:
            nonlocal approved
            approved = _read_page(host, title, text, self._theme, confirm)

        try:
            self._terminal.open(visit, pointer_events=True)
        except ExternalViewUnavailableError:
            return False
        return approved


def _menu_buttons(options: list[tuple[EditorAction, str, bool]]) -> list[tuple[str, bool, str | None]]:
    return [(label, active, _MENU_SHORTCUTS.get(action)) for action, label, active in options]


def _read_conversations(
    host: EditorTerminal,
    theme: MenuTheme,
    listing: tuple[tuple[str, str, str], ...],
    selected: str | None,
    open_history: bool,
    title: str,
    specialist: str,
    history: str,
    actions: tuple[tuple[str, str], ...],
) -> str | None:
    ids = tuple(item[0] for item in listing)
    labels = {identity: (sanitize_terminal_text(name).replace("\n", " "), agent) for identity, name, agent in listing}
    title = sanitize_terminal_text(title).replace("\n", " ")
    history = sanitize_terminal_text(history)
    focus = ""
    pressed = None
    first: int | None = None
    old_size = None
    transcript: list[str] = []
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        wide = columns >= _WIDE_COLUMNS and height >= _WIDE_ROWS
        show_history = selected is not None and (wide or open_history)
        show_listing = wide or not show_history
        controls = (*ids, "new") if show_listing else ()
        if show_history:
            controls += tuple(action for action, _ in actions)
        controls += ("back",)
        if focus not in controls:
            focus = actions[0][0] if show_history and actions else selected if show_listing and selected else controls[0]
        left_width = 31 if wide else width
        right_start = left_width + 2 if wide else 0
        right_width = width - right_start
        if size != old_size:
            first, pressed = None, None
            transcript = _wrap(history, max(1, right_width))
            old_size = size
        body_height = max(1, height - 3)
        hits: _Hits = {}
        left_rows = [("", False)] * body_height
        right_rows = [("", False)] * body_height

        def put(
            row: int, column: int, text: str, span: int, target: str | None = None,
            *, focused: bool = False,
        ) -> None:
            if not 0 <= row < body_height or span <= 0:
                return
            text = _clip(text, span)
            count = _cells(text)
            panel = right_rows if column or not show_listing else left_rows
            panel[row] = text, focused
            if target is not None and text:
                hits.setdefault(row + 2, []).append((column + 1, column + count + 1, target))

        def button(
            row: int, column: int, label: str, span: int, target: str, *, show_focus: bool = True,
        ) -> None:
            focused = target == focus and show_focus
            key = " <Enter>" if focused else ""
            prefix = "> " if focused else "  "
            put(row, column, f"{prefix}[{label}]{key}", span, target, focused=focused)

        if show_listing:
            put(0, 0, "CONVERSATIONS", left_width)
            show_open = not wide and bool(ids) and body_height >= 6
            limit = max(1, (body_height - (3 if show_open else 2)) // 2)
            visible_from = 0 if focus not in ids else max(0, ids.index(focus) - limit + 1)
            if focus == "new":
                visible_from = max(0, len(ids) - limit)
            for index, identity in enumerate(ids[visible_from:visible_from + limit]):
                name, agent = labels[identity]
                focused = focus == identity and not (show_open and selected == identity)
                marker = "> " if focused else "* " if selected == identity else "  "
                row = index * 2 + 1
                put(row, 0, marker + name, left_width, identity, focused=focused)
                put(row + 1, 0, "  " + agent, left_width, identity)
            new_row = min(len(ids[visible_from:visible_from + limit]) * 2 + 1, body_height - 1)
            if show_open:
                target = focus if focus in ids else ids[visible_from]
                button(new_row, 0, "Open conversation", left_width, target, show_focus=target == selected)
                new_row += 1
            button(new_row, 0, "New conversation", left_width, "new")
        if show_history:
            put(0, right_start, title, right_width)
            put(1, right_start, specialist, right_width)
            action_row = max(2, body_height - len(actions))
            span = max(1, action_row - 3)
            last = max(0, len(transcript) - span)
            first = last if first is None else min(first, last)
            for row, line in enumerate(transcript[first:first + span], 3):
                put(row, right_start, line, right_width)
            for row, (identity, label) in enumerate(actions, action_row):
                button(row, right_start, label, right_width, identity)
        else:
            span = last = 0
        header = "Advice / Conversations" if show_listing else title
        color = host.color_enabled()
        if wide:
            rows = [
                _conversation_panel(left, right_start, theme, color, sidebar=True)
                + _conversation_panel(right, right_width, theme, color, sidebar=False)
                for left, right in zip(left_rows, right_rows)
            ]
        elif show_listing:
            rows = [_conversation_panel(row, width, theme, color, sidebar=False) for row in left_rows]
        else:
            rows = [_conversation_panel(row, width, theme, color, sidebar=False) for row in right_rows]
        if show_history and not show_listing:
            rows = rows[1:] + [""]
            hits = {row - 1: targets for row, targets in hits.items()}
        footer_options = [("back", ("> " if focus == "back" else "") + "[Back] <Esc>")]
        if first:
            footer_options.append(("previous", "[Previous] <PgUp>"))
        if first is not None and first < last:
            footer_options.append(("next", "[Next] <PgDn>"))
        if show_listing:
            navigation = "[Move] <Up/Down>   [Select] <Enter>" if wide else "[Move] <Up/Down>"
            footer_options.insert(0, ("move", navigation))
        buttons, button_hits = _buttons(footer_options, width)
        footer_start = max(2, height - len(buttons) + 1)
        for row, targets in button_hits.items():
            hits[footer_start + row - 1] = targets
        frame = [
            _themed_rows([_clip(header, width)], width, theme, color),
            *rows[:footer_start - 2],
            _themed_rows(buttons, width, theme, color),
        ]
        host.present("\n".join(frame))
        event = host.read_event()
        if event in _STOP:
            return "list" if event == "key\tescape" and show_history and not show_listing else None
        if size != host.terminal_size():
            pressed = None
            continue
        hit = focus if event == "key\tenter" else None
        if event is not None and event.startswith("pointer\t"):
            pointer = _pointer(event, hits)
            if pointer is not None and pointer[0] == "M":
                pressed = pointer[1]
                continue
            if pointer is not None and pointer[1] == pressed:
                hit = pointer[1]
            pressed = None
        if hit == "back":
            return "list" if show_history and not show_listing else None
        if hit == "previous" or event == "key\tpage_up":
            first = max(0, (first or 0) - span)
        elif hit == "next" or event == "key\tpage_down":
            first = min(last, (first or 0) + span)
        elif hit is not None and hit != "move":
            return hit
        elif event in _FOCUS_STEPS:
            focus = controls[(controls.index(focus) + _FOCUS_STEPS[event]) % len(controls)]


def _conversation_panel(
    row: tuple[str, bool], width: int, theme: MenuTheme, color: bool, *, sidebar: bool,
) -> str:
    text, focused = row
    if not color:
        return _pad(text, width)
    ink, surface = (252, 234 if sidebar else 233) if theme is MenuTheme.DARK else (17, 255 if sidebar else 231)

    def background(value: str) -> str:
        return f"\x1b[38;5;{ink};48;5;{surface}m{value}\x1b[0m"

    if focused:
        return theme.style(text, focused=True) + background(" " * max(0, width - _cells(text)))
    return background(_pad(text, width))


def _read_actions(
    host: EditorTerminal, title: str, options: list[tuple[str, bool, str | None]], theme: MenuTheme,
    *, chrome: _EditorChrome | None = None, initial: int | None = None,
) -> int | None:
    enabled = {index for index, (_, active, _) in enumerate(options) if active}
    back_index = len(options)
    enabled.add(back_index)
    offsets = sorted(enabled)
    focus = initial if initial in enabled else offsets[0]
    pressed = None
    previous = None
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        overlay_visible = True
        if chrome is not None:
            box = _MenuBox.centered(columns, height)
            width, height = box.interior
            overlay_visible = box.width >= 14 and box.height >= 7
        top = [_clip(title, width)]
        if chrome is None or height >= 10:
            top.append("")
        space = max(1, height - len(top) - 2)
        start = min((focus // space) * space, max(0, back_index - space))
        stop = min(start + space, back_index)
        hits: _Hits = {}
        bindings = ActionShortcuts[str]()
        buttons = []
        for number in range(start, stop):
            label, active, key = options[number]
            badge = bindings.label(key) if active else key
            prefix = "> " if number == focus else "  "
            label = _clip(label, width - _cells(prefix + ActionShortcuts.caption("", badge)))
            face = prefix + ActionShortcuts.caption(label, badge)
            length = _cells(face)
            buttons.append(face if length <= width else "")
            if active and length <= width and height >= 5 and overlay_visible:
                hits[len(top) + len(buttons)] = [(3, length + 1, str(number))]
                bindings.bind(str(number), key)
        back = ("> " if focus == back_index else "  ") + ActionShortcuts.caption("Back", "Esc")
        if _cells(back) <= width and height >= 5 and overlay_visible:
            hits[len(top) + len(buttons) + 1] = [(3, _cells(back) + 1, "back")]
            bindings.bind("back", "Esc")
        previous_choice = max((index for index in offsets if index < start), default=None)
        next_choice = next((index for index in offsets if stop <= index < back_index), None)
        pages = []
        if previous_choice is not None:
            pages.append(("prev", ActionShortcuts.caption("Prev", "PgUp")))
        if next_choice is not None:
            pages.append(("next", ActionShortcuts.caption("Next", "PgDn")))
        page_rows, page_hits = _buttons(pages, width)
        footer = _clip("Tab/Arrows · Enter" if chrome else "Tab/Arrows Focus · Enter Activate", width)
        if page_rows and height >= 5 and overlay_visible:
            footer = page_rows[0]
            hits[len(top) + len(buttons) + 2] = page_hits[1]
            for _, _, identity in page_hits[1]:
                bindings.bind(identity, "PgUp" if identity == "prev" else "PgDn")
        frame = [*top, *buttons, _clip(back, width), footer]
        current = size, focus
        if current != previous:
            pressed = None
            if chrome is None:
                host.present(_themed_rows(frame[:height], width, theme, host.color_enabled()))
            elif not chrome.present_menu(frame, size):
                continue
            previous = current
        event = host.read_event() if chrome is None else chrome.read_menu_event(size)
        if host.terminal_size() != size:
            pressed = None
            if event in _STOP:
                return None
            continue
        target = bindings.resolve(event)
        if target is not None:
            pressed = None
        elif event in _STOP:
            return None
        elif event is not None and event.startswith("pointer\t"):
            pointer = _pointer(event, hits)
            if pointer is not None and pointer[0] == "M":
                pressed = pointer[1]
                continue
            if pointer is not None and pointer[1] == pressed:
                target = pointer[1]
            pressed = None
        elif event in _FOCUS_STEPS:
            step = _FOCUS_STEPS[event]
            focus = offsets[(offsets.index(focus) + step) % len(offsets)]
        elif event == "key\tenter":
            active = "back" if focus == back_index else str(focus)
            if any(active == value for row in hits.values() for _, _, value in row):
                target = active
        if target == "back":
            return None
        if target == "prev" and previous_choice is not None:
            focus = previous_choice
        elif target == "next" and next_choice is not None:
            focus = next_choice
        elif target is not None:
            return int(target)


def _wrap(text: str, width: int) -> list[str]:
    rows: list[str] = []
    for line in text.split("\n"):
        start = cells = 0
        for index, char in enumerate(line):
            size = editor_display_width(char, joined_emoji=False)
            if cells + size > width and index > start:
                rows.append(line[start:index])
                start, cells = index, 0
            if size > width:
                rows.append("?")
                start, cells = index + 1, 0
            else:
                cells += size
        rows.append(line[start:])
    return rows


def _read_page(
    host: EditorTerminal, title: str, text: str, theme: MenuTheme, confirm: str | None,
) -> bool:
    title = sanitize_terminal_text(title).replace("\n", " ")
    text = sanitize_terminal_text(text)
    observed_size = None
    painted_page = None
    first = 0
    selected_ignore = False
    pressed = None
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        if size != observed_size:
            observed_size = size
            rows = _wrap(text, width)
            first, selected_ignore = 0, False
            pressed = None

        # Reserve rows for the title, page status, and up to two rows of buttons.
        page_size = max(1, height - 4)
        rest = first + page_size < len(rows)
        bindings = ActionShortcuts[str]()
        approve_key = bindings.label()
        approval_visible = (
            confirm is not None and height >= 5 and not rest
            and width >= 2 + _cells(ActionShortcuts.caption(confirm, approve_key))
        )
        back = ActionShortcuts.caption("Cancel" if confirm else "Back", "Esc")
        if approval_visible and not selected_ignore:
            back = "> " + back
        options = [("back", back)]
        if first:
            options.append(("previous", ActionShortcuts.caption("Prev", "PgUp")))
        if rest:
            options.append(("next", ActionShortcuts.caption("Next", "PgDn")))
        if approval_visible:
            face = ActionShortcuts.caption(confirm, approve_key)
            options.append(("approve", ("> " if selected_ignore else "") + face))
        buttons, button_hits = _buttons(options, width)
        header = _wrap(title, width)[0]
        count = f"Page {first // page_size + 1}/{(len(rows) + page_size - 1) // page_size}"
        if approval_visible:
            count += " · Tab, Enter or click"
        elif rest or first:
            count += " · Left/Right or click"
        body = rows[first:first + page_size]
        if height < 5 or len(buttons) > 2:
            button_hits = {}
            approval_visible = False
            frame = [header, *body, "Resize terminal or Esc"][:height]
        else:
            buttons_at = len(body) + 2
            button_hits = {row + buttons_at: hits for row, hits in button_hits.items()}
            keys = {"back": "Esc", "previous": "PgUp", "next": "PgDn"}
            for hits in button_hits.values():
                for _, _, identity in hits:
                    bindings.bind(identity, keys.get(identity))
            frame = [header, *body, _wrap(count, width)[0], *buttons]
        color = host.color_enabled()
        page = (size, first, selected_ignore, color)
        if painted_page != page:
            pressed = None
            host.present(_themed_rows(frame, width, theme, color))
            painted_page = page
        event = host.read_event()
        if host.terminal_size() != size:
            pressed = None
            if event in _STOP:
                return False
            continue
        if event in _STOP:
            return False
        hit = bindings.resolve(event)
        if event is not None and event.startswith("pointer\t"):
            pointer = _pointer(event, button_hits)
            if pointer is not None and pointer[0] == "M":
                pressed = pointer[1]
                continue
            if pointer is not None and pointer[1] == pressed:
                hit = pointer[1]
        pressed = None
        if hit == "back":
            return False
        if hit == "approve" or (event == "key\tenter" and approval_visible and selected_ignore):
            return True
        if event == "key\tenter":
            return False
        if event in ("key\ttab", "key\tshift_tab") and approval_visible:
            selected_ignore = not selected_ignore
        elif (hit == "next" or event in ("key\tright", "key\tdown", "key\tpage_down")) and rest:
            first += page_size
        elif (hit == "previous" or event in ("key\tleft", "key\tup", "key\tpage_up")) and first:
            first -= page_size
            selected_ignore = False
