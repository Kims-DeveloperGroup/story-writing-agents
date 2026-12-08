"""Paint Story controls around the borrowed Markdown editor and its read-only views."""

from __future__ import annotations

from collections.abc import Callable, Iterable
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
    from terminal_markdown_editor import EditorTerminal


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
    EXIT = "exit"


_COMMAND_KEYS = {
    "key\tf2": EditorAction.DOCUMENT,
    "key\tf3": EditorAction.SPECIALIST,
    "key\tf4": EditorAction.ASK,
    "key\tf5": EditorAction.REVIEW,
    "key\tf6": EditorAction.REFERENCES,
    "key\tf7": EditorAction.ADVICE,
    "key\tf8": EditorAction.ACTIONS,
    "key\tf9": EditorAction.SAVE,
    "key\tctrl_s": EditorAction.SAVE,
    "key\tctrl_q": EditorAction.EXIT,
    "key\tinterrupt": EditorAction.EXIT,
}
_STOP = (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q")


def _action_label(action: EditorAction, focused: bool) -> str:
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


def _themed_rows(rows: Iterable[str], width: int, theme: MenuTheme, color: bool) -> str:
    if not color:
        return "\n".join(rows)
    return "\n".join(
        theme.style(row + " " * max(0, width - editor_display_width(row, joined_emoji=False)))
        for row in rows
    )


class _EditorChrome:
    """Adapt the pinned editor frame without owning its body, cursor, or buffer."""

    def __init__(self, host: EditorTerminal, theme: MenuTheme, *, focused: bool) -> None:
        self._host = host
        self._theme = theme
        self._focused = focused
        self._size: tuple[int, int] | None = None
        self._hits: _Hits = {}
        self.action: EditorAction | None = None

    def _toolbar(self, size: tuple[int, int]) -> tuple[list[str], _Hits]:
        columns, height = size
        if height < 5:
            return [], {}
        actions = tuple(
            (action.value, "Actions F8" if action is EditorAction.ACTIONS else _action_label(action, self._focused))
            for action in EditorAction
        )
        rows, hits = _buttons(actions, columns - 1)
        if len(rows) > min(2, height - 4) or sum(map(len, hits.values())) != len(actions):
            return _buttons(((EditorAction.ACTIONS.value, "Actions F8"),), columns - 1)
        return rows, hits

    def terminal_size(self) -> tuple[int, int]:
        size = self._host.terminal_size()
        return size[0], size[1] - len(self._toolbar(size)[0])

    def color_enabled(self) -> bool:
        # The wrapper applies the Story palette to the finished plain editor frame.
        return False

    def present(self, frame: str) -> None:
        self.present_editor_frame(frame, size=self.terminal_size(), cursor=None)

    def present_editor_frame(
        self, frame: str, *, size: tuple[int, int], cursor: tuple[int, int] | None,
    ) -> bool:
        self._size, self._hits = None, {}
        physical = self._host.terminal_size()
        toolbar, hits = self._toolbar(physical)
        if (physical[0], physical[1] - len(toolbar)) != size:
            return False
        lines = (toolbar + frame.split("\n"))[:physical[1]]
        lines.extend([""] * (physical[1] - len(lines)))
        painted = _themed_rows(lines, max(1, physical[0] - 1), self._theme, self._host.color_enabled())
        shifted = (cursor[0] + len(toolbar), cursor[1]) if cursor is not None else None
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            if not native(painted, size=physical, cursor=shifted):
                return False
        else:
            self._host.present(painted)
            if self._host.terminal_size() != physical:
                return False
        self._size, self._hits = physical, hits
        return True

    def read_event(self) -> str | None:
        event = self._host.read_event()
        action = _COMMAND_KEYS.get(event)
        if event is not None and event.startswith("pointer\t"):
            if self._host.terminal_size() != self._size:
                return "idle"
            hit = _hit(event, self._hits)
            if hit is None:
                return "idle"
            action = EditorAction(hit)
        if action is None:
            return event
        self.action = action
        # Ending this borrowed view lets Story open menus or dispatch after raw cleanup.
        return None

    def close_view(self) -> None:
        self._host.close_view()


class WritingEditorView:
    """Run one editor borrow at a time, plus short-lived menus and pagers."""

    def __init__(self, terminal: InteractiveTerminal, theme: MenuTheme) -> None:
        self._terminal = InteractiveExternalViewer(terminal)
        self._picker = InteractiveChoiceMenu(terminal)
        self._prompt = InteractivePromptInput(terminal)
        self._theme = theme

    def edit(self, run: Callable[[EditorTerminal], None], *, focused: bool) -> EditorAction | None:
        action = None

        def visit(host: EditorTerminal) -> None:
            nonlocal action
            chrome = _EditorChrome(host, self._theme, focused=focused)
            run(chrome)
            action = chrome.action

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return action

    def choose(
        self, title: str, options: Iterable[tuple[str, str]], *,
        selected: str | None = None, highlighted: str | None = None,
    ) -> str | None:
        choices = tuple(Choice(identity, label) for identity, label in options)
        if not choices:
            return None
        outcome = self._picker.read(
            title, choices, theme=self._theme, selected_id=selected, highlighted_id=highlighted,
        )
        return outcome.text if outcome.kind is ControlOutcomeKind.COMMIT else None

    def actions(self, *, focused: bool) -> EditorAction | None:
        choice = self.choose("Editor actions", (
            (action.value, _action_label(action, focused)) for action in EditorAction if action is not EditorAction.ACTIONS
        ))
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
