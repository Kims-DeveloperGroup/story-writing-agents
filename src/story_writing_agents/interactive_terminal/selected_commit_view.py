"""Read selected Commit choices and paginated text through Story's raw view."""

from __future__ import annotations

from collections.abc import Mapping

from ._choice_menu import MenuTheme
from ._core import InteractiveExternalViewer, InteractiveTerminal
from ._external_view import ExternalViewerHost
from ._model import SemanticRole, display_character_width, sanitize_terminal_text
from .action_shortcuts import ActionShortcuts


_CANCEL = {None, "key\tescape", "key\tinterrupt", "key\teof"}
_MIN_COLUMNS = 30
_MIN_ROWS = 9


class SelectedCommitView:
    """Keep selection and reviewed pages local to the borrowed terminal."""

    def __init__(self, terminal: InteractiveTerminal, *, theme: MenuTheme | None = None) -> None:
        self._view = InteractiveExternalViewer(terminal)
        self._theme = theme

    def select(
        self, groups: tuple[tuple[str, ...], ...], *, states: Mapping[str, str] | None = None,
        show_shortcuts: bool = False,
    ) -> tuple[str, ...]:
        selected: set[int] = set()
        focus = 0
        accepted = False
        states = states or {}

        def open_picker(view: ExternalViewerHost) -> None:
            nonlocal accepted, focus
            pressed: str | None = None
            while True:
                width, rows = view.terminal_size()
                bindings = ActionShortcuts[str]()
                continue_key = bindings.bind("key\tenter") if show_shortcuts and selected else None
                actions = (
                    ("이전", "key\tup"),
                    ("선택 해제" if focus in selected else "선택", "text\t "),
                    ("다음", "key\tdown"),
                    ("계속", "key\tenter" if selected else None),
                    ("취소", "key\tescape"),
                )
                shortcuts = None
                if show_shortcuts:
                    shortcuts = {"key\tup": "↑", "text\t ": "Space", "key\tdown": "↓", "key\tescape": "Esc"}
                    if continue_key:
                        shortcuts["key\tenter"] = continue_key
                buttons, hits = _buttons(actions, width - 1, shortcuts=shortcuts)
                wide = width >= 80 and rows >= 24
                title = ("저장된 파일 선택", "", "─" * (width - 1),
                         "커밋 메시지 · 파일 선택 후 입력", "",
                         _state_column("  저장된 변경", "상태")) if wide else ("저장된 파일 선택",)
                available = 12 if wide else rows - len(title) - 2 - len(buttons)
                visible, path_hits = _file_rows(
                    groups, states, selected, focus, width, available, wide=wide,
                    bindings=bindings if show_shortcuts else None,
                )
                readable = bool(visible) and width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                if not groups:
                    frame = ("저장된 파일 선택", "저장된 변경 없음.", "Esc 뒤로")
                elif not readable:
                    frame = ("저장된 파일 선택", "정확한 경로를 보려면 창을 넓혀 주세요.", "Esc 취소")
                else:
                    count = f"{len(selected)}개 그룹 선택됨"
                    shortcuts = "↑↓ 이동 · Space 선택 · Enter 계속 · Esc 취소"
                    if wide:
                        frame = (*title, *visible, *([""] * (available - len(visible))), count,
                                 *buttons, "", "", "─" * (width - 1), shortcuts)
                    else:
                        frame = (*title, *visible, count, *buttons, shortcuts)
                button_start = len(title) + (available if wide else len(visible)) + 1
                self._present(
                    view, frame, (width, rows), button_start if readable else len(frame),
                    focus_rows=tuple(len(title) + index for index, line in enumerate(visible) if line.startswith(" > "))
                    if readable else (),
                )
                event = view.read_event()
                if not groups:
                    return
                if view.terminal_size() != (width, rows):
                    pressed = None
                    if event in _CANCEL:
                        return
                    continue
                if readable:
                    event = bindings.resolve(event) or event
                if event in _CANCEL:
                    return
                if readable and event.startswith("pointer\t"):
                    release = show_shortcuts and event.endswith("\tm")
                    clicked = _button_event(event, path_hits, len(title), release=release)
                    if clicked == event:
                        clicked = _button_event(event, hits, button_start, release=release)
                    if show_shortcuts:
                        if not release:
                            pressed = clicked if event.endswith("\tM") and clicked != event else None
                            continue
                        if clicked != pressed:
                            pressed = None
                            continue
                    event = clicked
                if event is not None and event.startswith("group:"):
                    focus = int(event.removeprefix("group:"))
                    event = "text\t "
                pressed = None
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

    def confirm(
        self, title: str, text: str, choice: str, shortcut: str, *, diff: str | None = None,
        show_shortcuts: bool = False, back_label: str = "취소",
    ) -> bool:
        accepted = False
        controls = (("이전", "key\tpage_up"), ("다음", "key\tpage_down"), (back_label, "key\tescape"))
        key = "key\tf9" if shortcut == "F9" else f"text\t{shortcut}"
        confirm_action = choice, key
        shortcuts = {"key\tpage_up": "PgUp", "key\tpage_down": "PgDn", "key\tescape": "Esc", key: shortcut.upper()}

        def open_reader(view: ExternalViewerHost) -> None:
            nonlocal accepted
            geometry = (0, 0)
            offset = 0
            content: tuple[str, ...] = ()
            roles: tuple[SemanticRole, ...] = ()
            focus: str | None = None
            pressed: str | None = None
            window = 1
            while True:
                width, rows = view.terminal_size()
                supported = width >= _MIN_COLUMNS and rows >= _MIN_ROWS
                if geometry != (width, rows):
                    geometry, offset, focus = (width, rows), 0, None
                    pressed = None
                    content, roles = _reader_content(text, diff, width - 1) if supported else ((), ())
                    all_buttons, _ = _buttons(
                        (*controls, confirm_action), width - 1, focus="key\tescape",
                        shortcuts=shortcuts if show_shortcuts else None,
                    )
                    window = max(1, rows - 4 - len(all_buttons))
                end = min(len(content), offset + window)
                complete = supported and end == len(content)
                visible_actions = (*controls, confirm_action) if complete else controls
                if focus not in {event for _, event in visible_actions}:
                    focus = None
                buttons, hits = _buttons(
                    visible_actions, width - 1, focus=focus or "key\tescape",
                    shortcuts=shortcuts if show_shortcuts else None,
                )
                frame = (
                    title,
                    *content[offset:end],
                    f"줄 {offset + 1}–{end} / {len(content)}",
                    *buttons,
                    "Tab 초점 · Enter 실행",
                    f"{shortcut.upper()} {choice} · Esc 취소" if complete else "PgDn 다음 · Esc 취소",
                ) if supported else (title, "전체 내용을 읽으려면 창을 넓혀 주세요.", "Esc 취소")
                button_start = 2 + end - offset
                self._present(
                    view, frame, geometry, button_start if supported else len(frame),
                    roles=roles[offset:end],
                )
                event = view.read_event()
                if event in _CANCEL:
                    return
                if not supported or view.terminal_size() != geometry:
                    pressed = None
                    continue
                if show_shortcuts and event.startswith("pointer\t"):
                    if event.endswith("\tM"):
                        pressed = _button_event(event, hits, button_start)
                        continue
                    released = _button_event(event, hits, button_start, release=True)
                    if pressed is None or pressed != released:
                        pressed = None
                        continue
                    event = released
                pressed = None
                if event in {"key\ttab", "key\tshift_tab"}:
                    destinations = tuple(action for _, action in visible_actions if action is not None)
                    current = destinations.index(focus or "key\tescape")
                    step = 1 if event == "key\ttab" else -1
                    focus = destinations[(current + step) % len(destinations)]
                    continue
                if event == "key\tenter":
                    event = focus or "key\tescape"
                else:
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
        *, roles: tuple[SemanticRole, ...] = (), focus_rows: tuple[int, ...] = (),
    ) -> None:
        width, rows = geometry
        lines = _safe_frame(frame, width - 1, rows)
        if self._theme is not None and view.color_enabled():
            lines = tuple(
                self._theme.style(
                    line, focused=index in focus_rows or (index >= button_start and ">[" in line),
                    role=roles[index - 1] if 1 <= index <= len(roles) else SemanticRole.DEFAULT,
                )
                for index, line in enumerate(lines)
            )
        view.present("\n".join(lines))


def _cell_width(text: str) -> int:
    return sum(display_character_width(character) for character in text)


def _state_column(label: str, state: str) -> str:
    return f"{label}{' ' * (65 - _cell_width(label))}{state}"


def _file_rows(
    groups: tuple[tuple[str, ...], ...], states: Mapping[str, str], selected: set[int], focus: int,
    width: int, available: int, *, wide: bool, bindings: ActionShortcuts[str] | None = None,
) -> tuple[tuple[str, ...], tuple[tuple[int, int, int, str], ...]]:
    if not groups or width < _MIN_COLUMNS or available < 1:
        return (), ()
    rendered = []
    badge = bindings.label() if bindings is not None else ""
    for index, group in enumerate(groups):
        marker = ">" if index == focus else " "
        checked = "[x]" if index in selected else "[ ]"
        lines = []
        for path_number, path in enumerate(group):
            prefix = f" {marker} {checked} " + (f"<{badge}> " if badge and path_number == 0 else "")
            first, *rest = _lines(path, (65 if wide else width - 1) - _cell_width(prefix))
            label = prefix + first
            lines.append(_state_column(label, states.get(path, "")) if wide else label)
            lines.extend(f"{' ' * _cell_width(prefix)}{line}" for line in rest)
        rendered.append(lines)
    remaining = available - len(rendered[focus])
    if remaining < 0:
        return (), ()
    start = stop = focus
    capacity = bindings.remaining if bindings is not None else len(groups)
    while start > 0 and stop - start + 1 < capacity and len(rendered[start - 1]) <= remaining:
        start -= 1
        remaining -= len(rendered[start])
    while stop + 1 < len(rendered) and stop - start + 1 < capacity and len(rendered[stop + 1]) <= remaining:
        stop += 1
        remaining -= len(rendered[stop])
    visible = []
    hits = []
    for index in range(start, stop + 1):
        target = f"group:{index}"
        key = bindings.bind(target) if bindings is not None else ""
        for number, line in enumerate(rendered[index]):
            if key and number == 0:
                line = line.replace(f"<{badge}>", f"<{key}>", 1)
            visible.append(line)
            cells = _cell_width(line.rstrip())
            hits.append((len(visible), 2, cells, target))
    return tuple(visible), tuple(hits)


def _reader_content(text: str, diff: str | None, width: int) -> tuple[tuple[str, ...], tuple[SemanticRole, ...]]:
    lines = list(_lines(text, width))
    roles = [SemanticRole.WARNING if diff is None else SemanticRole.DEFAULT] * len(lines)
    if diff is not None:
        for raw in diff.split("\n"):
            rows = _lines(raw, width)
            role = SemanticRole.DEFAULT
            if raw.startswith("+") and not raw.startswith("+++ "):
                role = SemanticRole.SUCCESS
            elif raw.startswith("-") and not raw.startswith("--- "):
                role = SemanticRole.ERROR
            lines.extend(rows)
            roles.extend([role] * len(rows))
    return tuple(lines), tuple(roles)


def _buttons(
    actions: tuple[tuple[str, str | None], ...], width: int, *, focus: str | None = None,
    shortcuts: Mapping[str, str] | None = None,
) -> tuple[tuple[str, ...], tuple[tuple[int, int, int, str], ...]]:
    lines = [""]
    hits = []
    for label, event in actions:
        marker = "" if focus is None else ">" if focus == event else " "
        key = shortcuts.get(event) if shortcuts is not None and event is not None else None
        button = marker + ActionShortcuts.caption(label, key)
        button_width = _cell_width(button)
        if button_width > width:
            continue
        line_width = _cell_width(lines[-1])
        if lines[-1] and line_width + button_width + 1 > width:
            lines.append("")
            line_width = 0
        column = line_width + (2 if lines[-1] else 1)
        separator = " " if lines[-1] else ""
        lines[-1] += separator + button
        if event is not None:
            hits.append((len(lines), column, column + button_width - 1, event))
    return tuple(lines), tuple(hits)


def _button_event(
    event: str | None, hits: tuple[tuple[int, int, int, str], ...], preceding_rows: int, *, release: bool = False,
) -> str | None:
    if event is None or not event.startswith("pointer\t"):
        return event
    parts = event.split("\t")
    if len(parts) != 5 or parts[1] != "0" or parts[4] != ("m" if release else "M"):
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
    width = max(0, width)
    visible = (_lines(line, max(1, width))[0] for line in lines[:max(1, rows)])
    return tuple(line if _cell_width(line) <= width else "" for line in visible)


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
