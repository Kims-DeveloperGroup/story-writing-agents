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
from .interactive_terminal.action_shortcuts import ActionShortcutInput, ActionShortcuts

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorSession, EditorTerminal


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
    "key\tctrl_s": EditorAction.SAVE,
    "key\tctrl_q": EditorAction.EXIT,
    "key\tinterrupt": EditorAction.EXIT,
}
_RAIL_COLUMNS = 25
_ADVICE_COLUMNS = 26
_WIDE_COLUMNS = 96
_WIDE_ROWS = 24
_DOCUMENT_HIT = "document:"
_DRAFT = "draft"
_EDITOR_CARET_COLORS = {MenuTheme.LIGHT: "#005FAF", MenuTheme.DARK: "#5FD7FF"}
_STOP = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")
_LINE_GUTTER = re.compile(r"^ *[0-9]+ [> ]")
_SHORTCUTS = {
    EditorAction.HELP: "F1",
    EditorAction.DOCUMENT: "F2",
    EditorAction.SPECIALIST: "F3",
    EditorAction.ASK: "F4",
    EditorAction.REVIEW: "F5",
    EditorAction.REFERENCES: "F6",
    EditorAction.ADVICE: "F7",
    EditorAction.TOOLS: "F8",
    EditorAction.SAVE: "F9",
    EditorAction.ACTIONS: "F10",
    EditorAction.EXIT: "Ctrl+Q",
}
_LABELS = {
    EditorAction.ACTIONS: "File menu",
    EditorAction.DOCUMENT: "Documents",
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


def _buttons(choices: Iterable[tuple[str, str]], width: int) -> tuple[list[str], _Hits]:
    rows: list[str] = []
    hits: _Hits = {}
    row = ""
    for identity, label in choices:
        button = f"[ {label} ]"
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
        focused: bool, can_commit: bool, advice_open: bool, manuscripts: tuple[str, ...],
        navigation: bool, workspace: str, session: str,
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False,
    ) -> None:
        self._host = host
        self._theme = theme
        self._state = state
        self._advice = state.advice
        self._focused = focused
        self._editing_source = editing_source
        self._can_commit = can_commit
        self._advice_open = advice_open
        self._manuscripts = manuscripts
        self._navigation = navigation
        self._workspace = workspace
        self._session = session
        self._observe_edit = observe_edit
        self._size: tuple[int, int] | None = None
        self._hits: _Hits = {}
        self._bindings = ActionShortcuts[str]()
        self._shortcut_input = ActionShortcutInput[str]()
        self._frame: tuple[str, tuple[int, int], tuple[int, int] | None] | None = None
        self._control: str | None = None
        self._pressed: tuple[str, tuple[int, int] | None] | None = None
        self.action: EditorAction | DocumentSelection | None = None

    def _layout(self, size: tuple[int, int]) -> _EditorLayout:
        columns, height = size
        wide = columns >= _WIDE_COLUMNS and height >= _WIDE_ROWS
        left = _RAIL_COLUMNS if wide and not self._focused else 0
        right = _ADVICE_COLUMNS if wide and not self._focused and self._advice_open else 0
        first = 10 if wide else min(4, max(0, height - 2))
        footer_rows = 4 if wide else 3
        if wide and self._can_commit:
            footer_rows += 1
        last = max(first + 1, height - footer_rows)
        return _EditorLayout(size, left, right, first, last, wide)

    def terminal_size(self) -> tuple[int, int]:
        return self._layout(self._host.terminal_size()).pane_size

    def color_enabled(self) -> bool:
        # Story supplies the palette after the borrowed plain-text frame is acknowledged.
        return False

    def present(self, frame: str) -> None:
        self.present_editor_frame(frame, size=self.terminal_size(), cursor=None)

    def _label(self, identity: str, *, label: str | None = None) -> str:
        if label is not None:
            return label
        action = EditorAction(identity)
        if action is EditorAction.ADVICE:
            return "Hide advice" if self._advice_open and not self._focused else "Show advice"
        return _action_label(action, self._focused, self._state.revision is not None)

    def _paint_layout(
        self, frame: str, layout: _EditorLayout, *, cursor: tuple[int, int] | None,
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
            row: int, column: int, action: EditorAction | str, available: int,
            *, label: str | None = None, hint: str | None = None, active: bool = False,
        ) -> int:
            identity = str(action)
            if action in _NAVIGATION_ACTIONS and not self._navigation:
                return 0
            if action is EditorAction.COMMIT and not self._can_commit:
                return 0
            enabled = action is not EditorAction.REVIEW or self._state.revision is not None
            focused = self._control == identity or active and self._control is None
            key = hint or _SHORTCUTS.get(action)
            badge = f" {bindings.label(key)}" if enabled else ""
            base = self._label(identity, label=label)
            prefix, suffix = ("> [ ", " ]") if focused else ("[ ", " ]")
            label_room = available - _cells(prefix + badge + suffix)
            if identity.startswith(_DOCUMENT_HIT) and label_room < _cells(base):
                prefix, suffix = prefix.rstrip(), suffix.lstrip()
                label_room += 2
            if label_room < 1:
                return 0
            face = f"{prefix}{_clip(base, label_room)}{badge}{suffix}"
            length = _cells(face)
            if column + length <= width and 0 <= row < height:
                put(row, column, face, selected=focused)
                if enabled:
                    hits.setdefault(row + 1, []).append((column + 1, column + length + 1, identity))
                    bindings.bind(identity, key)
                return length + 1
            return 0

        def buttons(
            row: int, column: int, edge: int, actions: tuple[EditorAction, ...], *, wrap: bool = False,
        ) -> None:
            start = column
            for action in actions:
                badge = bindings.label(_SHORTCUTS.get(action))
                adornment = 7 if self._control == action else 5
                needed = _cells(self._label(action) + badge) + adornment
                if wrap and column != start and needed > edge - column:
                    row += 1
                    column = start
                column += button(row, column, action, edge - column)

        state = self._state
        saved = "Modified" if state.dirty else "Saved" if state.revision else "Draft"
        name = sanitize_terminal_text(state.document.title or state.document.path).replace("\n", " ")
        original = frame.split("\n")
        format_name = "Markdown source" if self._editing_source else "Markdown"
        title_name = self._workspace if layout.wide and self._workspace else name
        if self._editing_source and not layout.wide:
            title_name = format_name
        title = f"Story / {title_name}   {saved}"
        if layout.wide and self._navigation:
            put(0, 2, _clip(f"Story  /  {self._workspace or name}", max(1, width - 55)))
            toolbar = (EditorAction.HELP, EditorAction.SETTINGS, EditorAction.WORKSPACE)
            start = max(28, width - sum(6 + _cells(self._label(item) + bindings.label(_SHORTCUTS.get(item)))
                                        for item in toolbar))
            buttons(0, start, width, toolbar)
        else:
            put(0, 1, _clip(title, width - 1))

        center = layout.left + (2 if layout.wide else 1)
        edge = width - layout.right
        if layout.wide:
            buttons(3, center - 1, edge, (EditorAction.DOCUMENT, EditorAction.SOURCE, EditorAction.PREVIEW), wrap=True)
            buttons(5, center - 1, edge, (EditorAction.FOCUS, EditorAction.EDIT, EditorAction.ACTIONS), wrap=True)
            save_width = _cells(self._label(EditorAction.SAVE) + " " + bindings.label("F9")) + 6
            button(7, edge - save_width, EditorAction.SAVE, save_width, active=True)
            if not layout.right:
                button(7, center - 1, EditorAction.ADVICE, max(1, edge - center - save_width))
            button(height - 5, center - 1, EditorAction.COMMIT, edge - center)
        else:
            buttons(2, 1, width, (EditorAction.DOCUMENT, EditorAction.SAVE))
            if height >= 8:
                advice_end = 1 + button(3, 1, EditorAction.ADVICE, width - 1)
                if self._advice_open and not self._focused:
                    button(3, advice_end, EditorAction.ADVICE_TOOLS, width - advice_end,
                           label="Menu" if width < 39 else "Options")
                place = 1 + button(height - 3, 1, EditorAction.ACTIONS, width - 1)
                button(height - 3, place, EditorAction.TOOLS, width - place, hint="PgDn")

        if layout.left:
            put(3, 1, "DOCUMENTS")
            session = sanitize_terminal_text(self._session).replace("\n", " ") or "Writing session"
            button(5, 1, EditorAction.SESSIONS, layout.left - 1, label=session)
            core = (mode for mode in state.modes if mode.value != "manuscript")
            for index, mode in enumerate(core):
                button(8 + index * 2, 1, _DOCUMENT_HIT + mode.value, layout.left - 1,
                       label=mode.label, active=mode.value == state.document.mode)
            paths = self._manuscripts
            if state.document.mode == "manuscript" and state.document.path not in paths:
                paths = (*paths, state.document.path)
            if len(paths) > 2 and state.document.path in paths[2:]:
                selected = paths.index(state.document.path)
                paths = paths[selected - 1:selected + 1]
            new_row = min(22, height - 6)
            for index, path in enumerate(paths[:2]):
                row = 18 + index * 2
                if row >= new_row:
                    break
                path_label = sanitize_terminal_text(path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ").title())
                button(row, 1, f"{_DOCUMENT_HIT}manuscript:{path}", layout.left - 1,
                       label=path_label, active=path == state.document.path)
            button(new_row, 1, EditorAction.NEW, layout.left - 1)
            button(height - 5, 1, EditorAction.PAUSE, layout.left - 1)

        if layout.right:
            advice_column = columns - layout.right + 1
            available = width - advice_column
            put(3, advice_column, "ADVICE")
            button(5, advice_column, EditorAction.SPECIALIST, available)
            specialist = next((item.label for item in state.specialists if item.value == state.specialist), "")
            put(6, advice_column, _clip(specialist, available))
            button(8, advice_column, EditorAction.ASK, available)
            button(10, advice_column, EditorAction.REVIEW, available)
            button(12, advice_column, EditorAction.REFERENCES, available)
            button(14, advice_column, EditorAction.ADVICE, available)
            advice_end = height - (8 if self._navigation else 2)
            advice_start = min(17, advice_end - 1)
            if self._advice is None:
                put(advice_start, advice_column, "No advice yet")
            else:
                button(advice_start, advice_column, EditorAction.HISTORY, available)
                first_lines = _wrap(sanitize_terminal_text(self._advice.text), max(1, available))[:3]
                for index, line in zip(range(advice_start + 1, advice_end), first_lines):
                    put(index, advice_column, line)
            if self._navigation:
                put(height - 8, advice_column, "Codex")
                button(height - 6, advice_column, EditorAction.AUTH, available)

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
            if layout.wide:
                put(height - 2, 2, _clip("Shift+Tab Controls · Ctrl+Q Close editor", width - 2))
                status = f"{name}  ·  {saved}  ·  UTF-8  ·  {format_name}"
            else:
                status = "Ctrl+Q  Close editor"
            put(height - 1, 1, _clip(status, width - 1))
        # The source footer includes exact revision information and any host result.
        # Display it when actionable, without putting it in the manuscript buffer.
        if state.message:
            message_row = height - (3 if layout.wide else 2)
            put(message_row, 2, _clip(sanitize_terminal_text(state.message).replace("\n", " "), width - 2))

        output = []
        color = self._host.color_enabled()
        for index, row in enumerate(rows):
            parts: list[str] = []
            offset = 0
            edges = ((layout.left, width - layout.right, width) if 2 <= index < height - 3 else (width,))

            def paint(text: str, start: int, selected: bool = False) -> None:
                if not color:
                    parts.append(text)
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
        self, frame: str, *, size: tuple[int, int], cursor: tuple[int, int] | None,
    ) -> bool:
        physical = self._host.terminal_size()
        layout = self._layout(physical)
        if layout.pane_size != size:
            return False
        if physical != self._size:
            self._pressed = None
            self._size, self._hits = None, {}
            self._shortcut_input.cancel()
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
        self._frame = frame, size, cursor
        return True

    def read_event(self) -> str | None:
        event = self._host.read_event()
        physical = self._host.terminal_size()
        is_pointer = event is not None and event.startswith("pointer\t")
        stale = physical != self._size
        if stale:
            self._pressed = None
            self._shortcut_input.cancel()
            if self._frame is not None and (is_pointer or event in _FOCUS_STEPS or event == "idle"):
                frame, size, cursor = self._frame
                if self.terminal_size() == size:
                    self.present_editor_frame(frame, size=size, cursor=cursor)
                return "idle"
        handled, selected = (
            (False, None) if stale else self._shortcut_input.resolve(event, self._bindings, scope=physical)
        )
        if handled:
            self._pressed = None
            if selected is None:
                return "idle"
        elif is_pointer:
            hit = _pointer(event, self._hits)
            if hit is not None and hit[0] == "M":
                self._pressed = hit[1], self._size
                return "idle"
            if hit is not None and self._pressed == (hit[1], self._size):
                selected = hit[1]
            self._pressed = None
            if selected is None:
                return "idle"
        elif event == "key\tshift_tab" or self._control is not None and event in _FOCUS_STEPS:
            controls = tuple(dict.fromkeys(
                identity for row in sorted(self._hits) for _, _, identity in sorted(self._hits[row])
            ))
            if controls:
                # Shift+Tab leaves the draft; regular Tab remains indentation in it.
                current = self._control or _DRAFT
                index = controls.index(current) if current in controls else 0
                self._focus(controls[(index + _FOCUS_STEPS[event]) % len(controls)])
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
        if selected is not None and selected.startswith(_DOCUMENT_HIT):
            mode, _, path = selected.removeprefix(_DOCUMENT_HIT).partition(":")
            self.action = DocumentSelection(mode, path or None)
            return None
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
        if action is EditorAction.REVIEW and self._state.revision is None:
            return "idle"
        if action is EditorAction.SAVE and not any(
            identity == EditorAction.SAVE.value for row in self._hits.values() for _, _, identity in row
        ):
            return "idle"
        if action in _NAVIGATION_ACTIONS and not self._navigation:
            return "idle"
        self.action = action
        return None

    def _focus(self, control: str | None) -> None:
        self._control = control
        self._pressed = None
        if self._frame is not None:
            frame, size, cursor = self._frame
            self.present_editor_frame(frame, size=size, cursor=cursor)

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

    def set_theme(self, theme: MenuTheme) -> None:
        self._theme = theme

    def edit(
        self, run: Callable[[EditorTerminal], None], *, state: EditorSession, focused: bool,
        advice_open: bool = True, manuscripts: tuple[str, ...] = (),
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False,
    ) -> EditorAction | DocumentSelection | None:
        action = None

        def visit(host: EditorTerminal) -> None:
            nonlocal action
            set_caret = getattr(host, "set_editor_caret", None)
            if callable(set_caret):
                set_caret(_EDITOR_CARET_COLORS[self._theme])
            chrome = _EditorChrome(
                host, self._theme, state, focused=focused, can_commit=self._can_commit,
                advice_open=advice_open, manuscripts=manuscripts, navigation=self._navigation,
                workspace=self._workspace, session=self._session,
                observe_edit=observe_edit, editing_source=editing_source,
            )
            try:
                run(chrome)
            finally:
                if observe_edit is not None:
                    observe_edit(None)
            action = chrome.action

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return action

    def choose(
        self, title: str, options: Iterable[tuple[str, str]], *,
        selected: str | None = None, highlighted: str | None = None, toggle: bool = False,
        disabled: frozenset[str] = frozenset(), pointer_pages: bool = False,
    ) -> str | None:
        choices = tuple(Choice(identity, label, enabled=identity not in disabled) for identity, label in options)
        if not choices:
            return None
        outcome = self._picker.read(
            title, choices, theme=self._theme, selected_id=selected, highlighted_id=highlighted,
            space_select=toggle, pointer_pages=pointer_pages, show_shortcuts=True,
        )
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def actions(
        self, menu: EditorAction, *, focused: bool, can_review: bool, has_advice: bool,
        can_manage_files: bool = False,
    ) -> EditorAction | None:
        match menu:
            case EditorAction.ACTIONS:
                title = "Manuscript actions"
                actions = (EditorAction.NEW,)
                if can_manage_files:
                    actions += (EditorAction.RENAME, EditorAction.DELETE)
                actions += (EditorAction.COMMIT, EditorAction.EXIT)
            case EditorAction.ADVICE_TOOLS:
                title = "Editor · Advice"
                actions = (
                    EditorAction.SPECIALIST, EditorAction.ASK, EditorAction.REVIEW,
                    EditorAction.REFERENCES, EditorAction.AUTH, EditorAction.HISTORY, EditorAction.ADVICE,
                )
            case _:
                title = "Editor · Tools"
                actions = (
                    EditorAction.DOCUMENT, EditorAction.SOURCE, EditorAction.PREVIEW, EditorAction.FOCUS,
                    EditorAction.EDIT, EditorAction.ACTIONS, EditorAction.ADVICE, EditorAction.HELP,
                    EditorAction.SETTINGS, EditorAction.WORKSPACE, EditorAction.SESSIONS, EditorAction.PAUSE,
                )
        options = [
            (action, (
                "Hide advice" if menu is EditorAction.ADVICE_TOOLS and action is EditorAction.ADVICE
                else _action_label(action, focused, can_review)
            ), action is not EditorAction.REVIEW or can_review)
            for action in actions
            if (action not in _NAVIGATION_ACTIONS or self._navigation)
            and (action is not EditorAction.HISTORY or has_advice)
            and (action is not EditorAction.COMMIT or self._can_commit)
        ]
        choice = None

        def visit(host: EditorTerminal) -> None:
            nonlocal choice
            choice = _read_actions(host, title, options, self._theme)

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return choice

    def prompt(self, label: str) -> str | None:
        outcome = self._prompt.read_prompt(Prompt(label))
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def page(self, title: str, text: str, *, confirm: str | None = None) -> bool:
        approved = False

        def visit(host: EditorTerminal) -> None:
            nonlocal approved
            approved = _read_page(host, title, text, self._theme, confirm)

        try:
            self._terminal.open(visit, pointer_events=True)
        except ExternalViewUnavailableError:
            return False
        return approved


def _read_actions(
    host: EditorTerminal, title: str, options: list[tuple[EditorAction, str, bool]], theme: MenuTheme,
) -> EditorAction | None:
    enabled = {index for index, (_, _, active) in enumerate(options) if active}
    back_index = len(options)
    enabled.add(back_index)
    offsets = sorted(enabled)
    focus = offsets[0]
    pressed = None
    previous = None
    shortcut_input = ActionShortcutInput[str]()
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        space = max(1, height - 4)
        start = min((focus // space) * space, max(0, back_index - space))
        stop = min(start + space, back_index)
        hits: _Hits = {}
        bindings = ActionShortcuts[str]()
        buttons = []
        for number in range(start, stop):
            action, label, active = options[number]
            key = _SHORTCUTS.get(action)
            badge = f" {bindings.label(key)}" if active else ""
            prefix = "> [" if number == focus else "  ["
            label = _clip(label, width - _cells(badge) - 6)
            face = f"{prefix} {label}{badge} ]"
            length = _cells(face)
            buttons.append(face if length <= width else "")
            if active and length <= width and height >= 5:
                hits[len(buttons) + 2] = [(3, length + 1, str(number))]
                bindings.bind(str(number), key)
        back = "> [ Back Esc ]" if focus == back_index else "  [ Back Esc ]"
        if _cells(back) <= width and height >= 5:
            hits[len(buttons) + 3] = [(3, _cells(back) + 1, str(back_index))]
            bindings.bind(str(back_index), "Esc")
        frame = [
            _clip(title, width), "", *buttons, _clip(back, width),
            _clip("Tab/Arrows Focus · Enter Activate", width),
        ]
        current = size, focus
        if current != previous:
            pressed = None
            host.present(_themed_rows(frame[:height], width, theme, host.color_enabled()))
            previous = current
        event = host.read_event()
        if host.terminal_size() != size:
            shortcut_input.cancel()
            pressed = None
            if event in _STOP:
                return None
            continue
        handled, bound = shortcut_input.resolve(event, bindings, scope=(size, start, stop))
        target = None
        if handled:
            pressed = None
            if bound is None:
                continue
            target = int(bound)
        elif event in _STOP:
            return None
        elif event is not None and event.startswith("pointer\t"):
            pointer = _pointer(event, hits)
            if pointer is not None and pointer[0] == "M":
                pressed = pointer[1]
                continue
            if pointer is not None and pointer[1] == pressed:
                target = int(pointer[1])
            pressed = None
        elif event in _FOCUS_STEPS:
            step = _FOCUS_STEPS[event]
            focus = offsets[(offsets.index(focus) + step) % len(offsets)]
        elif event == "key\tenter" and any(str(focus) == value for row in hits.values() for _, _, value in row):
            target = focus
        elif event == "key\tctrl_s":
            target = next((number for number, (item, _, active) in enumerate(options)
                           if item is EditorAction.SAVE and active and start <= number < stop
                           and any(str(number) == value for row in hits.values() for _, _, value in row)), None)
        if target is not None:
            return None if target == back_index else options[target][0]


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
    shortcut_input = ActionShortcutInput[str]()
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
        approval_visible = confirm is not None and height >= 5 and width >= _cells(confirm) + 13 and not rest
        bindings = ActionShortcuts[str]()
        options = [("back", "Cancel Esc" if confirm else "Back Esc")]
        if first:
            options.append(("previous", "Prev PgUp"))
        if rest:
            options.append(("next", "Next PgDn"))
        if approval_visible:
            if not selected_ignore:
                options[0] = ("back", "> Cancel Esc")
            options.append(("approve", f"{'> ' if selected_ignore else ''}{confirm} {bindings.label()}"))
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
            shortcut_input.cancel()
            pressed = None
            if event in _STOP:
                return False
            continue
        handled, hit = shortcut_input.resolve(event, bindings, scope=(size, first))
        if handled and hit is None:
            pressed = None
            continue
        if not handled and event in _STOP:
            return False
        if not handled and event is not None and event.startswith("pointer\t"):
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
