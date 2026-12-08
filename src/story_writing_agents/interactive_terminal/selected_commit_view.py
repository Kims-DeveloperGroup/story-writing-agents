"""Read selected Commit choices and paginated text through Story's raw view."""

from __future__ import annotations

from ._choice_menu import MenuTheme
from ._core import InteractiveExternalViewer, InteractiveTerminal
from ._external_view import ExternalViewerHost
from ._model import display_character_width, sanitize_terminal_text


_CANCEL = {None, "key\tescape", "key\tinterrupt", "key\teof"}
_MIN_COLUMNS = 30
_MIN_ROWS = 9


class SelectedCommitView:
    """Keep selection and reviewed pages local to the borrowed terminal."""

    def __init__(self, terminal: InteractiveTerminal, *, theme: MenuTheme | None = None) -> None:
        self._view = InteractiveExternalViewer(terminal)
        self._theme = theme

    def select(self, groups: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
        selected: set[int] = set()
        focus = 0
        accepted = False

        def open_picker(view: ExternalViewerHost) -> None:
            nonlocal accepted, focus
            while True:
                width, rows = view.terminal_size()
                actions = (
                    ("Previous", "key\tup"),
                    ("Unmark" if focus in selected else "Mark", "text\t "),
                    ("Next", "key\tdown"),
                    ("Continue", "key\tenter" if selected else None),
                    ("Cancel", "key\tescape"),
                )
                buttons, hits = _buttons(actions, width - 1)
                contents = _lines("\n".join(groups[focus]), width - 1) if groups and width >= _MIN_COLUMNS else ()
                readable = (
                    width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                    and 0 < len(contents) <= rows - 4 - len(buttons)
                )
                if not groups:
                    frame = ("Select saved files", "No saved changes.", "Esc return")
                elif not readable:
                    frame = ("Select saved files", "Resize to read the exact paths.", "Esc cancel")
                else:
                    frame = (
                        "Select saved files",
                        f"{focus + 1}/{len(groups)} · {'[x] Marked' if focus in selected else '[ ] Unmarked'}",
                        *contents,
                        f"{len(selected)} {'group' if len(selected) == 1 else 'groups'} marked",
                        *buttons,
                        "↑↓ move · Space mark · Enter continue",
                    )
                button_start = 3 + len(contents)
                self._present(view, frame, (width, rows), button_start if readable else len(frame))
                event = view.read_event()
                if event in _CANCEL or not groups:
                    return
                if view.terminal_size() != (width, rows):
                    continue
                if readable:
                    event = _button_event(event, hits, button_start)
                if event in _CANCEL:
                    return
                if event == "key\tup":
                    focus = max(0, focus - 1)
                elif event == "key\tdown":
                    focus = min(len(groups) - 1, focus + 1)
                elif readable and event == "text\t ":
                    selected.symmetric_difference_update({focus})
                elif readable and selected and event == "key\tenter":
                    accepted = True
                    return

        self._view.open(open_picker, pointer_events=True)
        if not accepted:
            return ()
        return tuple(path for index, group in enumerate(groups) if index in selected for path in group)

    def confirm(self, title: str, text: str, choice: str, shortcut: str) -> bool:
        accepted = False
        controls = (
            ("Previous", "key\tpage_up"),
            ("Next", "key\tpage_down"),
            ("Cancel", "key\tescape"),
        )
        confirm_action = (choice, f"text\t{shortcut}")

        def open_reader(view: ExternalViewerHost) -> None:
            nonlocal accepted
            geometry = (0, 0)
            offset = 0
            content: tuple[str, ...] = ()
            window = 1
            while True:
                width, rows = view.terminal_size()
                supported = width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                if geometry != (width, rows):
                    geometry, offset = (width, rows), 0
                    content = _lines(text, width - 1) if supported else ()
                    all_buttons, _ = _buttons((*controls, confirm_action), width - 1)
                    window = max(1, rows - 3 - len(all_buttons))
                end = min(len(content), offset + window)
                complete = supported and end == len(content)
                visible_actions = (*controls, confirm_action) if complete else controls
                buttons, hits = _buttons(visible_actions, width - 1)
                frame = (
                    title,
                    *content[offset:end],
                    f"Lines {offset + 1}–{end} / {len(content)}",
                    *buttons,
                    f"{shortcut.upper()} {choice} · Esc cancel" if complete else "PgDn next · Esc cancel",
                ) if supported else (title, "Resize to read the full text.", "Esc cancel")
                button_start = 2 + end - offset
                self._present(view, frame, geometry, button_start if supported else len(frame))
                event = view.read_event()
                if event in _CANCEL:
                    return
                if not supported or view.terminal_size() != geometry:
                    continue
                event = _button_event(event, hits, button_start)
                if event in _CANCEL:
                    return
                if complete and event == confirm_action[1]:
                    accepted = True
                    return
                if event in {"key\tpage_down", "key\tdown"}:
                    offset = min(offset + (window if event == "key\tpage_down" else 1), max(0, len(content) - window))
                elif event in {"key\tpage_up", "key\tup"}:
                    offset = max(0, offset - (window if event == "key\tpage_up" else 1))

        self._view.open(open_reader, pointer_events=True)
        return accepted

    def _present(
        self, view: ExternalViewerHost, frame: tuple[str, ...], geometry: tuple[int, int], button_start: int,
    ) -> None:
        width, rows = geometry
        lines = _safe_frame(frame, width - 1, rows)
        if self._theme is not None and view.color_enabled():
            lines = tuple(
                self._theme.style(line, focused=index >= button_start)
                for index, line in enumerate(lines)
            )
        view.present("\n".join(lines))


def _buttons(
    actions: tuple[tuple[str, str | None], ...], width: int,
) -> tuple[tuple[str, ...], tuple[tuple[int, int, int, str], ...]]:
    lines = [""]
    hits = []
    for label, event in actions:
        button = f"[{label}]"
        if len(button) > width:
            continue
        if lines[-1] and len(lines[-1]) + len(button) + 1 > width:
            lines.append("")
        column = len(lines[-1]) + (2 if lines[-1] else 1)
        separator = " " if lines[-1] else ""
        lines[-1] += separator + button
        if event is not None:
            hits.append((len(lines), column, column + len(button) - 1, event))
    return tuple(lines), tuple(hits)


def _button_event(
    event: str | None, hits: tuple[tuple[int, int, int, str], ...], preceding_rows: int,
) -> str | None:
    if event is None or not event.startswith("pointer\t"):
        return event
    parts = event.split("\t")
    if len(parts) != 5 or parts[1] != "0" or parts[4] != "M":
        return event
    try:
        column, row = int(parts[2]), int(parts[3]) - preceding_rows
    except ValueError:
        return event
    return next(
        (action for line, start, end, action in hits if row == line and start <= column <= end),
        event,
    )


def _safe_frame(lines: tuple[str, ...], width: int, rows: int) -> tuple[str, ...]:
    return tuple(_lines(line, max(1, width))[0] for line in lines[:max(1, rows)])


def _lines(text: str, width: int) -> tuple[str, ...]:
    result = []
    for original in sanitize_terminal_text(text).split("\n"):
        line: list[str] = []
        columns = 0
        for character in original:
            size = display_character_width(character)
            if columns + size > width and line:
                result.append("".join(line))
                line, columns = [], 0
            line.append(character)
            columns += size
        result.append("".join(line))
    return tuple(result)
