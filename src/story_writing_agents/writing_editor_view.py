"""Paint Story controls around the borrowed Markdown editor and its read-only views."""

from __future__ import annotations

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

if TYPE_CHECKING:
    from terminal_markdown_editor import EditorSession, EditorTerminal


class EditorAction(StrEnum):
    ACTIONS = "editor actions"
    DOCUMENT = "document"
    PREVIEW = "preview"
    FOCUS = "focus"
    SAVE = "save"
    SPECIALIST = "specialist"
    REFERENCES = "references"
    ASK = "ask"
    REVIEW = "review"
    ADVICE = "advice"
    COMMIT = "commit"
    EXIT = "exit"


@dataclass(frozen=True, slots=True)
class DocumentSelection:
    mode: str


_COMMAND_KEYS = {
    "key\tf2": EditorAction.DOCUMENT,
    "key\tf3": EditorAction.SPECIALIST,
    "key\tf4": EditorAction.ASK,
    "key\tf5": EditorAction.REVIEW,
    "key\tf6": EditorAction.REFERENCES,
    "key\tf7": EditorAction.ADVICE,
    "key\tf8": EditorAction.ACTIONS,
    "key\tf9": EditorAction.SAVE,
    "key\tf10": EditorAction.ACTIONS,
    "key\tctrl_s": EditorAction.SAVE,
    "key\tctrl_q": EditorAction.EXIT,
    "key\tinterrupt": EditorAction.EXIT,
}
_RAIL_COLUMNS = 21
_RAIL_MINIMUM_COLUMNS = 72
_RAIL_MINIMUM_ROWS = 14
_DOCUMENT_HIT = "document:"
_STOP = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")


def _action_label(action: EditorAction, focused: bool, can_review: bool) -> str:
    if action is EditorAction.REVIEW and not can_review:
        return "Review unavailable"
    if action is EditorAction.FOCUS and focused:
        return "Leave focus"
    return action.value.title()


# Hit regions use half-open, one-based terminal column coordinates.
_HitRow = list[tuple[int, int, str]]
_Hits = dict[int, _HitRow]


def _buttons(choices: Iterable[tuple[str, str]], width: int) -> tuple[list[str], _Hits]:
    rows: list[str] = []
    hits: _Hits = {}
    row = ""
    for identity, label in choices:
        button = f"[{label}]"
        if len(button) > width:
            continue
        prefix = " " if row else ""
        if len(row) + len(prefix) + len(button) > width:
            rows.append(row)
            row, prefix = "", ""
        start = len(row) + len(prefix) + 1
        hits.setdefault(len(rows) + 1, []).append((start, start + len(button), identity))
        row += prefix + button
    if row:
        rows.append(row)
    return rows, hits


def _hit(event: str | None, hits: _Hits) -> str | None:
    if event is None:
        return None
    pieces = event.split("\t")
    if len(pieces) != 5 or pieces[:2] != ["pointer", "0"] or pieces[4] != "M":
        return None
    try:
        column, row = int(pieces[2]), int(pieces[3])
    except ValueError:
        return None
    return next((identity for start, stop, identity in hits.get(row, ()) if start <= column < stop), None)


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
    toolbar: list[str]
    headers: list[str]
    footer: list[str]
    rail_columns: int

    @property
    def pane_size(self) -> tuple[int, int]:
        columns, height = self.physical
        return columns - self.rail_columns, height - len(self.toolbar) - len(self.headers) - len(self.footer)


class _EditorChrome:
    """Place Story controls outside the pinned editor's body and cursor geometry."""

    def __init__(
        self, host: EditorTerminal, theme: MenuTheme, state: EditorSession, *,
        focused: bool, can_commit: bool,
    ) -> None:
        self._host = host
        self._theme = theme
        self._state = state
        self._focused = focused
        self._can_commit = can_commit
        self._size: tuple[int, int] | None = None
        self._hits: _Hits = {}
        self._frame: tuple[str, tuple[int, int], tuple[int, int] | None] | None = None
        self.action: EditorAction | DocumentSelection | None = None

    def _toolbar(self, size: tuple[int, int]) -> tuple[list[str], _Hits]:
        columns, height = size
        if height < 5:
            return [], {}
        can_review = self._state.revision is not None
        actions = tuple(
            (action.value, "Actions F10" if action is EditorAction.ACTIONS else
             _action_label(action, self._focused, can_review))
            for action in EditorAction if action is not EditorAction.COMMIT or self._can_commit
        )
        rows, hits = _buttons(actions, columns - 1)
        if len(rows) > min(2, height - 4) or sum(map(len, hits.values())) != len(actions):
            return _buttons(((EditorAction.ACTIONS.value, "Actions F10"),), columns - 1)
        if not can_review:
            hits = {row: [hit for hit in targets if hit[2] != EditorAction.REVIEW.value]
                    for row, targets in hits.items()}
        return rows, hits

    def _layout(self, size: tuple[int, int], toolbar: list[str]) -> _EditorLayout:
        columns, height = size
        rail_columns = (
            _RAIL_COLUMNS
            if columns >= _RAIL_MINIMUM_COLUMNS and height >= _RAIL_MINIMUM_ROWS and not self._focused
            else 0
        )
        width = max(1, columns - rail_columns - 1)
        headers: list[str] = []
        footer: list[str] = []
        if height - len(toolbar) >= 8:
            path = sanitize_terminal_text(self._state.document.path).replace("\n", " ")
            headers = _wrap(f"MARKDOWN SOURCE · {path or 'Choose a document'}", width)[:2]
            if self._state.revision is None:
                status = "Draft · Save a revision first"
            elif self._state.dirty:
                status = "Draft · Unsaved changes"
            else:
                status = "Saved"
            footer = _wrap(f"Status · {status}", width)[:2]
        return _EditorLayout(size, toolbar, headers, footer, rail_columns)

    def terminal_size(self) -> tuple[int, int]:
        size = self._host.terminal_size()
        toolbar, _ = self._toolbar(size)
        return self._layout(size, toolbar).pane_size

    def color_enabled(self) -> bool:
        # The wrapper applies the Story palette to the finished plain editor frame.
        return False

    def present(self, frame: str) -> None:
        self.present_editor_frame(frame, size=self.terminal_size(), cursor=None)

    def _paint_layout(
        self, frame: str, layout: _EditorLayout, hits: _Hits, *, color: bool,
    ) -> str:
        columns, _ = layout.physical
        toolbar = layout.toolbar
        pane_columns, pane_rows = layout.pane_size
        body = frame.split("\n")[:pane_rows]
        body.extend([""] * (pane_rows - len(body)))
        right = [*layout.headers, *body, *layout.footer]
        if not layout.rail_columns:
            return _themed_rows([*toolbar, *right], max(1, columns - 1), self._theme, color)

        parts = [_themed_rows(toolbar, columns - 1, self._theme, color)] if toolbar else []
        active = self._state.document.mode
        rail = [("DOCUMENTS", False)]
        label_width = layout.rail_columns - 2
        for index, mode in enumerate(self._state.modes, 1):
            selected = mode.value == active
            label = f"{'> ' if selected else '  '}{mode.label}"
            cells = editor_display_width(label)
            if cells <= label_width:
                hits[len(toolbar) + index + 1] = [(1, cells + 1, _DOCUMENT_HIT + mode.value)]
            rail.append((_wrap(label, label_width)[0], selected))

        for index, content in enumerate(right):
            label, selected = rail[index] if index < len(rail) else ("", False)
            left = _pad(label, label_width)
            if color:
                parts.append(
                    self._theme.style(left, focused=selected)
                    + self._theme.style("│ " + _pad(content, pane_columns - 1)),
                )
            else:
                parts.append(left + "│ " + content)
        return "\n".join(parts)

    def present_editor_frame(
        self, frame: str, *, size: tuple[int, int], cursor: tuple[int, int] | None,
    ) -> bool:
        self._size, self._hits = None, {}
        physical = self._host.terminal_size()
        toolbar, hits = self._toolbar(physical)
        layout = self._layout(physical, toolbar)
        if layout.pane_size != size:
            return False
        painted = self._paint_layout(frame, layout, hits, color=self._host.color_enabled())
        offset = len(toolbar) + len(layout.headers)
        shifted = (cursor[0] + offset, cursor[1] + layout.rail_columns) if cursor is not None else None
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            if not native(painted, size=physical, cursor=shifted):
                return False
        else:
            self._host.present(painted)
            if self._host.terminal_size() != physical:
                return False
        self._size, self._hits = physical, hits
        self._frame = frame, size, cursor
        return True

    def read_event(self) -> str | None:
        event = self._host.read_event()
        pointer = event is not None and event.startswith("pointer\t")
        if (pointer or event == "idle") and self._host.terminal_size() != self._size:
            if self._frame is not None:
                frame, size, cursor = self._frame
                if self.terminal_size() == size:
                    # Crossing the rail breakpoint can leave the logical pane size unchanged.
                    self.present_editor_frame(frame, size=size, cursor=cursor)
            return "idle"
        action: EditorAction | DocumentSelection | None = _COMMAND_KEYS.get(event)
        if pointer:
            hit = _hit(event, self._hits)
            if hit is None:
                return "idle"
            action = (
                DocumentSelection(hit.removeprefix(_DOCUMENT_HIT))
                if hit.startswith(_DOCUMENT_HIT) else EditorAction(hit)
            )
        if action is None:
            return event
        if action is EditorAction.REVIEW and self._state.revision is None:
            return "idle"
        self.action = action
        # Ending this borrowed view lets Story open menus or dispatch after raw cleanup.
        return None

    def close_view(self) -> None:
        self._host.close_view()


class WritingEditorView:
    """Run one editor borrow at a time, plus short-lived menus and pagers."""

    def __init__(self, terminal: InteractiveTerminal, theme: MenuTheme, *, can_commit: bool) -> None:
        self._terminal = InteractiveExternalViewer(terminal)
        self._picker = InteractiveChoiceMenu(terminal)
        self._prompt = InteractivePromptInput(terminal)
        self._theme = theme
        self._can_commit = can_commit

    def edit(
        self, run: Callable[[EditorTerminal], None], *, state: EditorSession, focused: bool,
    ) -> EditorAction | DocumentSelection | None:
        action = None

        def visit(host: EditorTerminal) -> None:
            nonlocal action
            chrome = _EditorChrome(host, self._theme, state, focused=focused, can_commit=self._can_commit)
            run(chrome)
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
            space_select=toggle, pointer_pages=pointer_pages,
        )
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def actions(self, *, focused: bool, can_review: bool) -> EditorAction | None:
        options = []
        for action in EditorAction:
            if action is EditorAction.ACTIONS or (action is EditorAction.COMMIT and not self._can_commit):
                continue
            label = _action_label(action, focused, can_review)
            if action is EditorAction.REVIEW and not can_review:
                label = "Review · Save first"
            options.append((action.value, label))
        disabled = frozenset() if can_review else frozenset({EditorAction.REVIEW.value})
        choice = self.choose("Editor actions", options, disabled=disabled, pointer_pages=True)
        return EditorAction(choice) if choice is not None else None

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
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        if size != observed_size:
            observed_size = size
            rows = _wrap(text, width)
            first, selected_ignore = 0, False

        # Reserve rows for the title, page status, and up to two rows of buttons.
        page_size = max(1, height - 4)
        rest = first + page_size < len(rows)
        approval_visible = confirm is not None and height >= 5 and width >= len(confirm) + 4 and not rest
        options = [("back", "Cancel" if confirm else "Back")]
        if first:
            options.append(("previous", "Previous"))
        if rest:
            options.append(("next", "Next"))
        if approval_visible:
            if not selected_ignore:
                options[0] = ("back", "> Cancel")
            options.append(("approve", f"> {confirm}" if selected_ignore else confirm))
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
            frame = [header, *body, _wrap(count, width)[0], *buttons]
        color = host.color_enabled()
        page = (size, first, selected_ignore, color)
        if painted_page != page:
            host.present(_themed_rows(frame, width, theme, color))
            painted_page = page
        event = host.read_event()
        if event in _STOP:
            return False
        if host.terminal_size() != size:
            continue
        hit = _hit(event, button_hits)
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
