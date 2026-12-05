"""Read selected Commit choices and paginated text through Story's raw view."""

from __future__ import annotations

from ._core import InteractiveExternalViewer, InteractiveTerminal
from ._external_view import ExternalViewerHost
from ._model import display_character_width, sanitize_terminal_text


_CANCEL = {None, "key	escape", "key	interrupt", "key	eof"}
_MIN_COLUMNS = 30
_MIN_ROWS = 9


class SelectedCommitView:
    """Keep selection and reviewed pages local to the borrowed terminal."""

    def __init__(self, terminal: InteractiveTerminal) -> None:
        self._view = InteractiveExternalViewer(terminal)

    def select(self, groups: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
        selected: set[int] = set()
        focus = 0
        accepted = False

        def open_picker(view: ExternalViewerHost) -> None:
            nonlocal accepted, focus
            while True:
                width, rows = view.terminal_size()
                contents = _lines("\n".join(groups[focus]), width) if groups and width >= _MIN_COLUMNS else ()
                readable = 0 < len(contents) <= rows - 4 and width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                if not groups:
                    frame = ("Select saved files", "No saved changes.", "Esc return")
                elif not readable:
                    frame = ("Select saved files", "Resize to read the exact paths.", "Esc cancel")
                else:
                    frame = (
                        "Select saved files",
                        f"{focus + 1}/{len(groups)} · {'Marked' if focus in selected else 'Unmarked'}",
                        *contents,
                        f"{len(selected)} {'group' if len(selected) == 1 else 'groups'} marked",
                        "↑↓ choose · Space mark · Enter next",
                    )
                view.present("\n".join(_safe_frame(frame, width, rows)))
                event = view.read_event()
                if event in _CANCEL or not groups:
                    return
                if view.terminal_size() != (width, rows):
                    continue
                if event == "key	up":
                    focus = max(0, focus - 1)
                elif event == "key	down":
                    focus = min(len(groups) - 1, focus + 1)
                elif readable and event == "text	 ":
                    selected.symmetric_difference_update({focus})
                elif readable and selected and event == "key	enter":
                    accepted = True
                    return

        self._view.open(open_picker, transient_only=True)
        if not accepted:
            return ()
        return tuple(path for index, group in enumerate(groups) if index in selected for path in group)

    def confirm(self, title: str, text: str, choice: str, shortcut: str) -> bool:
        accepted = False

        def open_reader(view: ExternalViewerHost) -> None:
            nonlocal accepted
            geometry = (0, 0)
            offset = 0
            content: tuple[str, ...] = ()
            while True:
                width, rows = view.terminal_size()
                supported = width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                if geometry != (width, rows):
                    geometry, offset = (width, rows), 0
                    content = _lines(text, width) if supported else ()
                window = max(1, rows - 3)
                end = min(len(content), offset + window)
                complete = supported and end == len(content)
                frame = (
                    title,
                    *content[offset:end],
                    f"Lines {offset + 1}–{end} / {len(content)}",
                    f"{shortcut.upper()} {choice} · Esc cancel" if complete else "PgDn next · Esc cancel",
                ) if supported else (title, "Resize to read the full text.", "Esc cancel")
                view.present("\n".join(_safe_frame(frame, width, rows)))
                event = view.read_event()
                if event in _CANCEL:
                    return
                if not supported or view.terminal_size() != geometry:
                    continue
                if complete and event == f"text\t{shortcut}":
                    accepted = True
                    return
                if event in {"key	page_down", "key	down"}:
                    offset = min(offset + (window if event == "key	page_down" else 1), max(0, len(content) - window))
                elif event in {"key	page_up", "key	up"}:
                    offset = max(0, offset - (window if event == "key	page_up" else 1))

        self._view.open(open_reader, transient_only=True)
        return accepted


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
