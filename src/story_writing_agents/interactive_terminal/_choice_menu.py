"""Present the shared picker control on a transient, clickable terminal screen."""

from dataclasses import replace
from enum import StrEnum

from ._controls import initialize_picker, project_picker_viewport, transition_picker
from ._core import InteractiveExternalViewer, InteractivePickerInput, InteractiveTerminal
from ._external_view import ExternalViewerHost, ExternalViewUnavailableError
from ._model import (
    Choice,
    ControlOutcome,
    ControlOutcomeKind,
    KeyEvent,
    KeyKind,
    Picker,
    PickerControlState,
    Prompt,
    SemanticRole,
    display_character_width,
    sanitize_terminal_text,
)


class MenuTheme(StrEnum):
    """Select the semantic foreground, background, and focus palette."""

    LIGHT = "light"
    DARK = "dark"

    def style(self, text: str, *, focused: bool = False, role: SemanticRole = SemanticRole.DEFAULT) -> str:
        """Apply the menu palette to one already sanitized line."""
        normal, highlight = _PALETTES[self]
        foreground = highlight if focused else _ROLE_PALETTES[self].get(role, normal)
        return f"\x1b[38;5;{foreground}m{text}\x1b[0m"


_PALETTES = {
    MenuTheme.LIGHT: ("17;48;5;255", "15;48;5;25"),
    MenuTheme.DARK: ("252;48;5;234", "16;48;5;81"),
}
_ROLE_PALETTES = {
    MenuTheme.LIGHT: {
        SemanticRole.SUCCESS: "23;48;5;255", SemanticRole.ERROR: "125;48;5;255",
        SemanticRole.WARNING: "60;48;5;255",
    },
    MenuTheme.DARK: {
        SemanticRole.SUCCESS: "115;48;5;235", SemanticRole.ERROR: "211;48;5;236",
        SemanticRole.WARNING: "222;48;5;236",
    },
}
_KEYS = {
    "key\tup": KeyKind.UP,
    "key\tdown": KeyKind.DOWN,
    "key\tshift_tab": KeyKind.UP,
    "key\ttab": KeyKind.DOWN,
    "key\tenter": KeyKind.ENTER,
    "key\tescape": KeyKind.ESCAPE,
    "key\tinterrupt": KeyKind.INTERRUPT,
    "key\teof": KeyKind.EOF,
    None: KeyKind.EOF,
}


def _visible_text(text: str, width: int) -> tuple[str, int, bool]:
    line = sanitize_terminal_text(text).replace("\n", " ")
    used = 0
    for index, character in enumerate(line):
        cells = display_character_width(character)
        if used + cells > width:
            return line[:index], used, False
        used += cells
    return line, used, True


# Hits use half-open, one-based column ranges. A page hit moves focus without committing.
_MenuTarget = tuple[Choice, bool]
_MenuHits = dict[int, list[tuple[int, int, _MenuTarget]]]


def _menu_page(
    state: PickerControlState, height: int, *, pointer_pages: bool,
) -> tuple[tuple[Choice, ...], tuple[tuple[str, Choice], ...]]:
    choices = state.picker.choices
    if not pointer_pages or height < 4:
        viewport = project_picker_viewport(state)
        return choices[viewport.start:viewport.stop], ()
    if len(choices) <= height - 2:
        return choices, ()

    # Reserve a separate navigation row only when all actions cannot fit.
    limit = height - 3
    highlighted = next((
        index for index, choice in enumerate(choices)
        if choice.identity == state.picker.highlighted_id
    ), 0)
    start = (highlighted // limit) * limit
    stop = start + limit
    links: list[tuple[str, Choice]] = []
    previous = next((choice for choice in reversed(choices[:start]) if choice.enabled), None)
    following = next((choice for choice in choices[stop:] if choice.enabled), None)
    if previous is not None:
        links.append(("[Prev page]", previous))
    if following is not None:
        links.append(("[Next page]", following))
    return choices[start:stop], tuple(links)


def _visible_choice(identity: str | None, hit_rows: _MenuHits) -> bool:
    return any(
        choice.identity == identity and not page
        for hits in hit_rows.values() for _, _, (choice, page) in hits
    )


def _render_menu(
    state: PickerControlState, geometry: tuple[int, int],
    theme: MenuTheme, *, color_enabled: bool, pointer_pages: bool,
) -> tuple[str, _MenuHits]:
    columns, height = geometry
    width = columns - 1
    choices, page_links = _menu_page(state, height, pointer_pages=pointer_pages)
    picker = state.picker
    painted: list[str] = []
    hit_rows: _MenuHits = {}

    def add(text: str, *, focus: bool = False) -> tuple[int, bool]:
        line, cells, complete = _visible_text(text, width)
        if color_enabled and width > 0:
            line = theme.style(line.ljust(len(line) + width - cells), focused=focus)
        painted.append(line)
        return cells, complete

    add(picker.prompt.name)
    if height < 3:
        if height == 2:
            add("Resize terminal or Esc")
        return "\n".join(painted), hit_rows
    for row, choice in enumerate(choices, 2):
        focus = picker.highlighted_id == choice.identity
        selection = ""
        if picker.selected_id is not None:
            selection = "[x] " if picker.selected_id == choice.identity else "[ ] "
        prefix = ">" if focus else " "
        unavailable = "" if choice.enabled else " (unavailable)"
        cells, complete = add(f"{prefix} {selection}{choice.label}{unavailable}", focus=focus)
        if choice.enabled and complete:
            hit_rows[row] = [(1, cells + 1, (choice, False))]
    if page_links:
        row = len(painted) + 1
        column = 1
        for label, choice in page_links:
            end = column + len(label)
            if end <= width + 1:
                hit_rows.setdefault(row, []).append((column, end, (choice, True)))
            column = end + 2
        add("  ".join(label for label, _ in page_links))
    highlighted = picker.highlighted_id
    if highlighted is not None and not _visible_choice(highlighted, hit_rows):
        add("Widen terminal to select, or Esc")
    else:
        add("Click or arrows/Tab, Enter, Esc")
    return "\n".join(painted), hit_rows


def _hit_choice(event: str, hit_rows: _MenuHits) -> tuple[str, _MenuTarget] | None:
    parts = event.split("\t")
    if len(parts) != 5 or parts[:2] != ["pointer", "0"] or parts[-1] not in {"M", "m"}:
        return None
    try:
        column, row = int(parts[2]), int(parts[3])
    except ValueError:
        return None
    for start, end, target in hit_rows.get(row, ()):
        if start <= column < end:
            return parts[-1], target
    return None


def _run_menu(
    host: ExternalViewerHost, picker: Picker, theme: MenuTheme, *, space_select: bool, pointer_pages: bool,
) -> ControlOutcome:
    state = initialize_picker(picker)
    size: tuple[int, int] | None = None
    hit_rows: _MenuHits = {}
    pressed: _MenuTarget | None = None
    while True:
        observed = host.terminal_size()
        if size != observed:
            pressed = None
            limit = min(9, max(1, observed[1] - 2))
            state = replace(state, picker=replace(state.picker, visible_choice_limit=limit))
            frame, hit_rows = _render_menu(
                state, observed, theme, color_enabled=host.color_enabled(), pointer_pages=pointer_pages,
            )
            host.present(frame)
            size = observed

        event = host.read_event()
        key = KeyKind.ENTER if space_select and event == "text\t " else _KEYS.get(event)
        if key not in {KeyKind.ESCAPE, KeyKind.EOF, KeyKind.INTERRUPT} and host.terminal_size() != size:
            size = None
            continue
        if event is not None and event.startswith("pointer\t"):
            hit = _hit_choice(event, hit_rows)
            if pointer_pages:
                if hit is not None and hit[0] == "M":
                    pressed = hit[1]
                    continue
                target = hit[1] if hit is not None and hit[1] == pressed else None
                pressed = None
            else:
                target = hit[1] if hit is not None and hit[0] == "M" else None
            if target is not None:
                choice, page = target
                state = replace(state, picker=replace(state.picker, highlighted_id=choice.identity))
                if page:
                    size = None
                    continue
                key = KeyKind.ENTER
        if key is None:
            continue
        pressed = None
        if key is KeyKind.ENTER and not _visible_choice(state.picker.highlighted_id, hit_rows):
            continue
        updated, outcome = transition_picker(state, KeyEvent(key))
        if outcome is not None:
            return outcome
        if updated != state:
            state = updated
            size = None


class InteractiveChoiceMenu:
    """Run a pointer-capable menu or its existing numbered line fallback."""

    def __init__(self, terminal: InteractiveTerminal) -> None:
        self._viewer = InteractiveExternalViewer(terminal)
        self._fallback = InteractivePickerInput(terminal)

    def read(
        self, title: str, choices: tuple[Choice, ...], *,
        theme: MenuTheme, selected_id: str | None = None, highlighted_id: str | None = None,
        space_select: bool = False, pointer_pages: bool = False,
    ) -> ControlOutcome:
        prompt = Prompt(title)
        focus = selected_id if highlighted_id is None else highlighted_id
        picker = Picker(prompt, choices, highlighted_id=focus, selected_id=selected_id)
        outcome = ControlOutcome(ControlOutcomeKind.CANCEL)

        def visit(host: ExternalViewerHost) -> None:
            nonlocal outcome
            outcome = _run_menu(host, picker, theme, space_select=space_select, pointer_pages=pointer_pages)

        try:
            self._viewer.open(visit, pointer_events=True)
        except ExternalViewUnavailableError:
            return self._fallback.read_picker(
                prompt, choices, highlighted_id=focus, selected_id=selected_id,
            )
        return outcome
