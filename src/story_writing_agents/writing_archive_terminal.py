"""Navigate saved v2 conversations in the read-only Story terminal."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from itertools import groupby
from pathlib import Path
from typing import Protocol

from terminal_text_input import editor_display_width

from .conversation_storage.archive import ConversationArchiveConversation
from .conversation_storage.v2_archive_reader import read_v2_archive
from .conversations import project_collaboration_readable_history
from .errors import StoryWritingAgentsError
from .interactive_terminal import (
    Choice,
    ExternalViewUnavailableError,
    InteractiveExternalViewer,
    InteractiveTerminal,
    MenuTheme,
    sanitize_terminal_text,
)
from .interactive_terminal.action_shortcuts import ActionShortcuts
from .writing_archive import archive_record, export_archive, search_archive


class _Terminal(Protocol):
    @property
    def terminal(self) -> InteractiveTerminal: ...

    def show(self, message: str) -> None: ...

    def ask(self, label: str) -> str | None: ...

    def choose(
        self, title: str, choices: tuple[Choice, ...], *,
        theme: MenuTheme, selected_id: str | None = None, space_select: bool = False,
        shortcuts: Mapping[str, str] | None = None,
    ) -> str | None: ...

    def confirm(
        self, title: str, text: str, choice: str, shortcut: str, *, theme: MenuTheme,
    ) -> bool: ...


def _identifier(item: ConversationArchiveConversation) -> str:
    return f"{item.session_id}/{item.conversation_id}"


def _number(ui: _Terminal, prompt: str, default: int, *, maximum: int = 999_999_999_999_999_999) -> int | None:
    while (value := ui.ask(prompt)) is not None:
        if not value:
            return default
        if value.isascii() and value.isdigit() and len(value) <= 18 and 1 <= int(value) <= maximum:
            return int(value)
        ui.show(f"1부터 다음 수까지의 정수를 입력하세요: {maximum}.")
    return None


def _transcript_lines(
    item: ConversationArchiveConversation, mode: str, value: int,
) -> tuple[str, ...]:
    records = project_collaboration_readable_history(item.events)
    if mode == "from":
        records = tuple(record for record in records if record.sequence >= value)
    elif mode == "last":
        records = records[-value:]

    lines: list[str] = []
    for record in records:
        event = archive_record(record)
        sender = event["sender"]["agent"] or event["sender"]["kind"]
        lines.append(f"#{event['sequence']}  {sender} · {event['kind'].replace('_', ' ')}")
        status = "보관됨" if item.status.value == "archived" else "기록됨"
        if event["requires_inspection"]:
            status = "검사 필요"
        lines.append(f"원본 이벤트 ID {event['event_id']} · {status}")
        lines.extend(field["text"] for field in event["fields"])
        lines.append("")
    return tuple(lines) or ("이 범위의 보관된 대화 기록 없음.",)


def _width(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def _wrapped(lines: tuple[str, ...], width: int) -> tuple[str, ...]:
    rows: list[str] = []
    for value in lines:
        for line in sanitize_terminal_text(value).split("\n"):
            start = cells = 0
            for index, character in enumerate(line):
                size = _width(character)
                if cells + size > width:
                    if index > start:
                        rows.append(line[start:index])
                    start, cells = index, 0
                cells += size
            rows.append(line[start:])
    return tuple(rows)



def _clip(text: str, width: int) -> str:
    line = sanitize_terminal_text(text).replace("\n", " ")
    if _width(line) <= width:
        return line
    cells = _width("…")
    for index, character in enumerate(line):
        cells += _width(character)
        if cells > width:
            return line[:index] + "…"
    return line


# The terminal projects the approved canvas, sidebar, card, and focus surfaces
# through the same ANSI slots as the workspace lobby.
_CANVAS, _SIDEBAR, _SURFACE, _ACCENT, _FOCUS = range(5)
_ARCHIVE_COLORS = {
    MenuTheme.LIGHT: ((17, 254), (17, 255), (17, 231), (25, 255), (231, 25)),
    MenuTheme.DARK: ((252, 233), (252, 234), (252, 235), (81, 234), (16, 81)),
}


class _ArchiveFrame:
    def __init__(self, width: int, height: int, focus: str) -> None:
        self.width = width
        self.height = height
        self.focus = focus
        self.hits: dict[tuple[int, int], str] = {}
        self.shortcuts = ActionShortcuts[str]()
        self.actions: list[str] = []
        self.cells = [[(" ", _CANVAS)] * width for _ in range(height)]

    def fill(self, row: int, start: int, end: int, tone: int) -> None:
        self.cells[row][start:end] = [(" ", tone)] * (end - start)

    def text(self, row: int, column: int, value: str, stop: int, *, tone: int = _CANVAS) -> None:
        value = _clip(value, stop - column)
        previous = column
        for character in value:
            cells = _width(character)
            if cells == 0:
                text, previous_tone = self.cells[row][previous]
                if text.strip():
                    self.cells[row][previous] = (text + character, previous_tone)
                continue
            self.cells[row][column:column + cells] = [(character, tone), *(("", tone),) * (cells - 1)]
            previous = column
            column += cells

    def button(self, row: int, column: int, stop: int, label: str, key: str | None, action: str) -> None:
        prefix = "> " if self.focus == action else "  "
        badge = self.shortcuts.label(key)
        reserved = _width(prefix + ActionShortcuts.caption("", badge))
        if not 0 <= row < self.height or stop - column <= reserved:
            return
        text = prefix + ActionShortcuts.caption(_clip(label, stop - column - reserved), badge)
        self.text(row, column, text, stop, tone=_FOCUS if self.focus == action else _SURFACE)
        self.actions.append(action)
        for cell in range(column + 1, column + _width(text) + 1):
            self.hits[row + 1, cell] = action
        self.shortcuts.bind(action, key)

    def render(self, theme: MenuTheme, *, color: bool) -> str:
        if not color:
            return "\n".join("".join(text for text, _ in row).rstrip() for row in self.cells)
        palette = _ARCHIVE_COLORS[theme]
        rows = []
        for row in self.cells:
            segments = []
            for tone, group in groupby(row, key=lambda cell: cell[1]):
                text = "".join(text for text, _ in group)
                if text:
                    foreground, background = palette[tone]
                    segments.append(f"\x1b[38;5;{foreground};48;5;{background}m{text}\x1b[0m")
            rows.append("".join(segments))
        return "\n".join(rows)


def _pointer_target(event: str, hits: Mapping[tuple[int, int], str]) -> tuple[str, str | None]:
    report = event.split("\t")
    if (len(report) == 5 and report[1] == "0" and report[2].isascii()
            and report[2].isdigit() and report[3].isascii() and report[3].isdigit()
            and len(report[2]) <= 8 and len(report[3]) <= 8):
        return report[4], hits.get((int(report[3]), int(report[2])))
    return "", None


def _buttons(
    actions: tuple[tuple[str, str | None, str], ...], width: int, focused: str,
) -> tuple[list[str], dict[tuple[int, int], str], ActionShortcuts[str]]:
    rows: list[str] = []
    hits: dict[tuple[int, int], str] = {}
    bindings = ActionShortcuts[str]()
    row = ""
    for label, key, action in actions:
        button = ("> " if action == focused else "  ") + ActionShortcuts.caption(label, bindings.label(key))
        cells = _width(button)
        if cells > width:
            continue
        if row and _width(row) + cells > width:
            rows.append(row)
            row = ""
        column = _width(row)
        for cell in range(column + 1, column + cells + 1):
            hits[len(rows) + 1, cell] = action
        row += button
        bindings.bind(action, key)
    if row:
        rows.append(row)
    return rows, hits, bindings



def _wide_transcript(
    frame: _ArchiveFrame, root: Path, title: str, detail: str, range_label: str, session: str,
    content: tuple[str, ...], offset: int, page: int,
) -> None:
    width, height = frame.width, frame.height
    for row in (0, 1, height - 2, height - 1):
        frame.fill(row, 0, width, _SURFACE)
    for row in range(2, height - 2):
        frame.fill(row, 0, 24, _SIDEBAR)
    frame.text(0, 2, f"Story / {root.name} · v2 보관함", width, tone=_SURFACE)
    frame.text(4, 1, "보관된 워크스페이스", 24, tone=_ACCENT)
    frame.text(6, 1, str(root), 24, tone=_SIDEBAR)
    frame.text(8, 1, "세션", 24, tone=_ACCENT)
    frame.text(9, 1, f"> {session}", 24, tone=_SIDEBAR)
    frame.text(3, 27, title, width)
    frame.text(3, width - 16, "읽기 전용", width, tone=_ACCENT)
    frame.text(7, 27, detail, width)
    range_start = 26
    back_label = "대화로 돌아가기"
    range_width = 2 + _width(ActionShortcuts.caption(range_label, frame.shortcuts.label()))
    back_width = 2 + _width(ActionShortcuts.caption(back_label, "Esc"))
    range_end = min(width - back_width, max(50, range_start + range_width + 1))
    frame.button(9, range_start, range_end, range_label, None, "range")
    frame.button(9, range_end, width, back_label, "Esc", "back")
    for index, line in enumerate(content[offset:offset + page]):
        frame.text(index + 11, 27, line, width)
    if offset > 0:
        frame.button(height - 3, 26, 46, "이전", "PgUp", "previous")
    if offset + page < len(content):
        frame.button(height - 3, 46, 67, "다음", "PgDn", "next")
    frame.text(height - 2, 2, "Tab/방향키 초점   Enter 실행   Esc 뒤로", width, tone=_SURFACE)
    frame.text(height - 1, 2, "스키마 v2 · 읽기 전용 원본 · 원본 이벤트 ID와 순서", width, tone=_SURFACE)

def _show_archive_view(
    ui: _Terminal, theme: MenuTheme, title: str, detail: str, lines: tuple[str, ...], *,
    range_label: str | None = None, archive_root: Path | None = None, session: str | None = None,
) -> str:
    """Show supplied read-only content with cell-aware pages and shared click/key targets."""
    result = "back"

    def visit(host) -> None:
        nonlocal result
        geometry = (0, 0)
        content: tuple[str, ...] = ()
        offset = 0
        focus = "range" if range_label else "back"
        pressed: str | None = None
        presented: tuple[tuple[int, int], str] | None = None
        while True:
            columns, height = host.terminal_size()
            width = max(1, columns - 1)
            wide = archive_root is not None and range_label is not None and columns >= 95 and height >= 24
            if (columns, height) != geometry:
                geometry = (columns, height)
                content = _wrapped(lines if wide else (detail, *lines), width - 27 if wide else width)
                pressed = None

            if wide and archive_root is not None and range_label is not None and session is not None:
                page = height - 14
                offset = min(offset, max(len(content) - 1, 0))
                surface = _ArchiveFrame(width, height, focus)
                _wide_transcript(surface, archive_root, title, detail, range_label, session, content, offset, page)
                visible, hits, bindings = tuple(surface.actions), surface.hits, surface.shortcuts
                if focus not in visible:
                    focus = "range"
                    continue
                painted = surface.render(theme, color=host.color_enabled())
            else:
                primary = (("범위", None, "range"),) if range_label else ()
                back_label = "대화로 돌아가기" if range_label and width >= 36 else "뒤로"
                navigation = (*primary, (back_label, "Esc", "back"))
                paging = (("이전", "PgUp", "previous"), ("다음", "PgDn", "next"))
                max_buttons, _, _ = _buttons((*navigation, *paging), width, focus)
                heading = (
                    *_wrapped(("Story / 보관함 [읽기 전용]", title), width),
                    *(_wrapped((range_label,), width) if range_label else ()),
                )
                page = height - len(heading) - len(max_buttons) - 1
                if page < 1:
                    rows, relative_hits, bindings = _buttons((("뒤로", "Esc", "back"),), width, "back")
                    frame = (_wrapped(("창을 넓혀 주세요",), width)[0], *rows)[:height]
                    hits = {(row + 1, column): action for (row, column), action in relative_hits.items()
                            if row < height}
                    visible = ("back",) if hits else ()
                else:
                    offset = min(offset, max(len(content) - 1, 0))
                    end = min(offset + page, len(content))
                    controls = navigation
                    if offset > 0:
                        controls += (paging[0],)
                    if end < len(content):
                        controls += (paging[1],)
                    visible = tuple(action for _, _, action in controls)
                    if focus not in visible:
                        focus = "back"
                    rows, relative_hits, bindings = _buttons(controls, width, focus)
                    body = content[offset:end] + ("",) * (page - (end - offset))
                    prefix_height = len(heading) + len(body)
                    hits = {
                        (row + prefix_height, column): action
                        for (row, column), action in relative_hits.items()
                    }
                    visible = tuple(action for action in visible if action in hits.values())
                    footer = _wrapped((f"{offset + 1}–{end}/{len(content)} · Tab · Enter",), width)[0]
                    frame = (*heading, *body, *rows, footer)

                if host.color_enabled():
                    rendered = tuple(theme.style(line.ljust(len(line) + width - _width(line))) for line in frame)
                else:
                    rendered = frame
                painted = "\n".join(rendered)
            if presented != (geometry, painted):
                host.present(painted)
                presented = (geometry, painted)
            event = host.read_event()
            if event in {None, "key\teof"}:
                return
            if event == "key\tinterrupt":
                raise KeyboardInterrupt
            if host.terminal_size() != geometry:
                pressed = None
                if event == "key\tescape":
                    return
                continue

            action = bindings.resolve(event)
            if event == "key\tescape":
                return
            if event.startswith("pointer\t"):
                kind, hit = _pointer_target(event, hits)
                if kind == "M":
                    pressed = hit
                    if hit is not None:
                        focus = hit
                    continue
                if kind == "m" and hit == pressed:
                    action = hit
            elif event in {"key\ttab", "key\tshift_tab", "key\tup", "key\tdown"} and visible:
                step = -1 if event in {"key\tshift_tab", "key\tup"} else 1
                position = visible.index(focus) if focus in visible else -1
                focus = visible[(position + step) % len(visible)]
            elif event == "key\tenter" and focus in visible:
                action = focus
            pressed = None
            if action in {"range", "back"}:
                result = action
                return
            if action == "previous":
                offset = max(0, offset - page)
            elif action == "next":
                offset += page

    try:
        InteractiveExternalViewer(ui.terminal).open(visit, pointer_events=True)
    except ExternalViewUnavailableError:
        for line in (title, detail, *lines):
            ui.show(line)
        if range_label:
            return ui.choose(
                title, (Choice("range", "대화 기록 범위"), Choice("back", "뒤로")), theme=theme,
            ) or "back"
    return result


class _ArchiveMenu:
    def __init__(self, root: Path, ui: _Terminal, theme: MenuTheme) -> None:
        self.root = root
        self.ui = ui
        self.theme = theme
        self.session: str | None = None
        self.include_archived = False
        self.query = ""
        self.search_limit = 50
        self.focus: str | None = None
        self.page = 0
        self.actions_page = False
        self.notice = ""

    def choose(
        self, title: str, choices: tuple[Choice, ...], *, selected: str | None = None,
        shortcuts: Mapping[str, str] | None = None, space_select: bool = False,
    ) -> str | None:
        return self.ui.choose(
            title, choices, theme=self.theme, selected_id=selected, shortcuts=shortcuts, space_select=space_select,
        )

    def inventory(self) -> tuple[tuple[str, ...], tuple[ConversationArchiveConversation, ...]]:
        sessions = read_v2_archive(self.root).sessions
        identities = tuple(item.session_id for item in sessions)
        current = next((item for item in sessions if item.session_id == self.session), None)
        if current is None:
            current = sessions[0] if sessions else None
        if current is None:
            return identities, ()
        self.session = current.session_id
        query = self.query.casefold()
        conversations = tuple(
            item for item in current.conversations
            if (self.include_archived or item.status.value != "archived")
            and query in f"{_identifier(item)} · {item.subject} · {item.status.value}".casefold()
        )
        return identities, conversations

    def _wide_archive(
        self, frame: _ArchiveFrame, sessions: tuple[str, ...],
        conversations: tuple[ConversationArchiveConversation, ...], page: int, *,
        can_copy: bool, can_switch: bool, can_settings: bool,
    ) -> int:
        width, height = frame.width, frame.height
        for row in (0, 1, height - 2, height - 1):
            frame.fill(row, 0, width, _SURFACE)
        for row in range(2, height - 2):
            frame.fill(row, 0, 24, _SIDEBAR)
        frame.text(0, 2, f"Story / {self.root.name} · 보관함", 42, tone=_SURFACE)
        frame.button(0, 42, 55, "도움말", "F1", "help")
        if can_settings:
            frame.button(0, 55, 76, "설정", None, "settings")
        if can_switch:
            workspace_left = width - 2 - _width(ActionShortcuts.caption("워크스페이스", frame.shortcuts.label()))
            frame.button(0 if workspace_left >= 76 else 1, workspace_left, width, "워크스페이스", None, "workspace")
        frame.text(3, 1, "보관된 워크스페이스", 24, tone=_ACCENT)
        frame.text(6, 1, str(self.root), 24, tone=_SIDEBAR)
        frame.text(10, 2, "세션", 24, tone=_SIDEBAR)
        session_limit = min(max(1, (height - 16) // 2), ActionShortcuts.capacity // 2)
        active_index = sessions.index(self.session) if self.session in sessions else 0
        session_start = max(0, min(active_index, len(sessions) - session_limit))
        for index, identifier in enumerate(sessions[session_start:session_start + session_limit]):
            marker = "> " if identifier == self.session else ""
            frame.button(12 + index * 2, 1, 24, marker + identifier, None, f"session:{identifier}")
        if len(sessions) > session_limit:
            frame.button(height - 5, 1, 24, "다른 세션", None, "session")

        frame.text(4, 27, "보관된 대화   읽기 전용", width)
        frame.button(6, 26, 46, "내보내기…", None, "export")
        if can_copy:
            frame.button(6, 46, 73, "Markdown 복사…", None, "copy")
        frame.button(8, 26, 60, self.query or "대화 찾기…", None, "find")
        toggle = "[x]" if self.include_archived else "[ ]"
        frame.button(8, 60, width, f"{toggle} 보관된 대화 포함", "Space", "include")
        frame.button(10, 26, 54, "기록 검색", None, "search")
        if self.notice:
            frame.text(12, 27, self.notice, width, tone=_ACCENT)

        per_page = min(max(1, (height - 18) // 6), frame.shortcuts.remaining - 1)
        final = max(0, (len(conversations) - 1) // per_page)
        page = min(page, final)
        for index, item in enumerate(conversations[page * per_page:(page + 1) * per_page]):
            top = 13 + index * 6
            for row in range(top, top + 6):
                frame.fill(row, 27, width - 3, _SURFACE)
            frame.text(top + 1, 29, item.subject or item.conversation_id, width - 4, tone=_SURFACE)
            total = len(item.events)
            status = "보관됨" if item.status.value == "archived" else f"이벤트 {total}개"
            frame.text(
                top + 3, 29, f"{item.session_id} / {item.conversation_id}  ·  {status}", width - 4, tone=_SURFACE,
            )
            frame.button(top + 4, width - 32, width - 3, "대화 기록 열기", None, f"conversation:{_identifier(item)}")
        if not conversations:
            frame.text(14, 29, "일치하는 보관된 대화 없음.", width - 4)
        if page > 0:
            frame.button(height - 6, 26, 48, "이전", "PgUp", "page-up")
        if page < final:
            frame.button(height - 6, 48, 69, "다음", "PgDn", "page-down")
        if can_switch:
            frame.button(height - 5, 26, 59, "v3 워크스페이스로 돌아가기", "Esc", "workspace")
        frame.button(height - 5, width - 20, width, "종료", None, "quit")
        frame.text(height - 2, 2, "Tab/방향키 초점   Enter 실행   Esc 뒤로", width, tone=_SURFACE)
        frame.text(height - 1, 2, "v2 원본 기록은 읽기 전용입니다.", width, tone=_SURFACE)
        return page

    def _compact_archive(
        self, frame: _ArchiveFrame, conversations: tuple[ConversationArchiveConversation, ...], more: bool, *,
        can_copy: bool, can_switch: bool, can_settings: bool,
    ) -> None:
        width = frame.width
        frame.text(0, 1, "보관함 · 동작" if more else "보관함 · 대화", width)
        if more:
            frame.button(2, 1, width, "내보내기…", None, "export")
            if can_copy:
                frame.button(3, 1, width, "Markdown 복사…", None, "copy")
            frame.button(4, 1, width, "다른 세션", None, "session")
            if can_settings:
                frame.button(5, 1, width, "설정", None, "settings")
            frame.button(6, 1, width, "도움말", "F1", "help")
            frame.button(7, 1, width, "이전", "PgUp", "previous")
            frame.button(8, 1, width, "뒤로", "Esc", "previous")
            frame.button(9, 1, width, "종료", None, "quit")
        else:
            if conversations:
                item = conversations[0]
                frame.text(2, 1, _identifier(item), width)
                action = f"conversation:{_identifier(item)}" if len(conversations) == 1 else "conversations"
                frame.button(4, 1, width, "대화 기록 열기", None, action)
            else:
                frame.text(4, 1, "일치하는 대화 없음.", width)
            frame.button(5, 1, width, self.query or "대화 찾기…", None, "find")
            toggle = "[x]" if self.include_archived else "[ ]"
            frame.button(6, 1, width, f"{toggle} 보관된 대화 포함", "Space", "include")
            frame.button(7, 1, width, "기록 검색", None, "search")
            frame.button(8, 1, width, "동작 더 보기", "PgDn", "more")
            if can_switch:
                frame.button(9, 1, width, "v3 워크스페이스로 돌아가기", "Esc", "workspace")
            else:
                frame.button(9, 1, width, "종료", "Esc", "quit")
        if self.notice:
            frame.text(10, 1, self.notice, width, tone=_ACCENT)
        frame.text(frame.height - 1, 1, "읽기 전용 · v2 원본 기록", width)

    def home(
        self, sessions: tuple[str, ...], conversations: tuple[ConversationArchiveConversation, ...], *,
        can_copy: bool, can_switch: bool, can_settings: bool,
    ) -> str | None:
        result: str | None = None

        def visit(host) -> None:
            nonlocal result
            geometry = (0, 0)
            page, more = self.page, self.actions_page
            initial = f"conversation:{_identifier(conversations[0])}" if conversations else "find"
            focus = self.focus or initial
            pressed: str | None = None
            presented: tuple[tuple[int, int], str] | None = None
            while True:
                current = host.terminal_size()
                if geometry != current:
                    geometry = current
                    pressed = None
                columns, height = current
                if columns < 33 or height < 12:
                    result = "fallback"
                    return
                frame = _ArchiveFrame(columns - 1, height, focus)
                if columns >= 95 and height >= 24:
                    page = self._wide_archive(
                        frame, sessions, conversations, page,
                        can_copy=can_copy, can_switch=can_switch, can_settings=can_settings,
                    )
                else:
                    self._compact_archive(
                        frame, conversations, more,
                        can_copy=can_copy, can_switch=can_switch, can_settings=can_settings,
                    )
                if focus not in frame.actions:
                    focus = frame.actions[0]
                    continue
                painted = frame.render(self.theme, color=host.color_enabled())
                if presented != (geometry, painted):
                    host.present(painted)
                    presented = (geometry, painted)
                event = host.read_event()
                if event in {None, "key\teof"}:
                    return
                if event == "key\tinterrupt":
                    raise KeyboardInterrupt
                if geometry != host.terminal_size():
                    pressed = None
                    continue

                action = frame.shortcuts.resolve(event)
                if event.startswith("pointer\t"):
                    kind, hit = _pointer_target(event, frame.hits)
                    if kind == "M":
                        pressed = hit
                        if hit is not None:
                            focus = hit
                        continue
                    if kind == "m" and hit == pressed:
                        action = hit
                elif event in {"key\ttab", "key\tshift_tab", "key\tup", "key\tdown",
                                               "key\tleft", "key\tright"}:
                    step = -1 if event in {"key\tshift_tab", "key\tup", "key\tleft"} else 1
                    focus = frame.actions[(frame.actions.index(focus) + step) % len(frame.actions)]
                elif event == "key\tenter":
                    action = focus
                elif event == "key\tescape" and action is None:
                    return

                pressed = None
                match action:
                    case "page-up":
                        page -= 1
                        focus = "find"
                    case "page-down":
                        page += 1
                        focus = "find"
                    case "more":
                        more, focus = True, "export"
                    case "previous":
                        more, focus = False, "more"
                    case str():
                        self.focus, self.page, self.actions_page = action, page, more
                        result = action
                        return

        try:
            InteractiveExternalViewer(self.ui.terminal).open(visit, pointer_events=True)
        except ExternalViewUnavailableError:
            return "fallback"
        return result

    def select_session(self) -> None:
        sessions = read_v2_archive(self.root).sessions
        replacement = self.choose(
            "보관된 세션",
            (*(Choice(f"session:{item.session_id}", item.session_id) for item in sessions), Choice("back", "뒤로")),
            selected=f"session:{self.session}" if any(item.session_id == self.session for item in sessions) else None,
        )
        if replacement and replacement.startswith("session:"):
            self.session = replacement.removeprefix("session:")

    def open_transcript(self, item: ConversationArchiveConversation, *, from_sequence: int | None = None) -> None:
        mode, value = ("from", from_sequence) if from_sequence is not None else ("all", 1)
        count = 1
        start = from_sequence if from_sequence is not None else (item.events[0].sequence if item.events else 1)
        while True:
            label = {
                "all": "모든 기록", "from": f"시작 · {value}", "last": f"마지막 이벤트 {value}개",
            }[mode]
            action = _show_archive_view(
                self.ui, self.theme, "대화 기록",
                f"{_identifier(item)} · {item.subject}",
                _transcript_lines(item, mode, value), range_label=label,
                archive_root=self.root, session=item.session_id,
            )
            if action != "range":
                return
            selected = self.select_range(item, count, start)
            if selected is not None:
                mode, count, start = selected
                value = start if mode == "from" else count

    def select_range(
        self, item: ConversationArchiveConversation, count: int, start: int,
    ) -> tuple[str, int, int] | None:
        while True:
            choice = self.choose(
                f"대화 기록 범위 · {_identifier(item)}",
                (
                    Choice("all", "모든 기록"),
                    Choice("last", f"마지막부터 표시 이벤트 {count}개"),
                    Choice("from", f"다음 순서부터 읽기 {start}"),
                    Choice("count", f"개수 · {count}"),
                    Choice("start", f"시작 순서 · {start}"),
                    Choice("back", "뒤로"),
                ),
                shortcuts={"last": "F2", "from": "F3"},
            )
            match choice:
                case "all" | "last" | "from":
                    return choice, count, start
                case "count":
                    entered = _number(self.ui, "대화 기록 개수", count)
                    if entered is not None:
                        count = entered
                case "start":
                    entered = _number(self.ui, "시작 순서", start)
                    if entered is not None:
                        start = entered
                case _:
                    return None

    def record_search(self) -> None:
        query = self.ui.ask("저장된 기록 검색")
        if query is None:
            return
        if not query.strip():
            raise ValueError("저장된 기록에서 검색할 단어나 구문을 입력하세요.")
        limit = _number(self.ui, "최대 검색 결과 수(1–200)", self.search_limit, maximum=200)
        if limit is None:
            return
        matches = search_archive(self.root, query.strip(), limit=limit)
        self.search_limit = limit
        while True:
            choice = self.choose(
                f"기록 검색 · {len(matches)}개 일치" if matches else "일치하는 보관 기록 없음",
                (
                    *(Choice(str(index), f"#{record['sequence']} · {record['session']}/{record['conversation']}")
                      for index, record in enumerate(matches)),
                    Choice("back", "대화로 돌아가기"),
                ),
            )
            if choice is None or choice == "back":
                return
            match = matches[int(choice)]
            sessions = read_v2_archive(self.root).sessions
            item = next(
                (item for session in sessions if session.session_id == match["session"]
                 for item in session.conversations if item.conversation_id == match["conversation"]),
                None,
            )
            if item is None:
                raise ValueError("일치하는 대화를 사용할 수 없습니다.")
            self.open_transcript(item, from_sequence=match["sequence"])

    def export(self) -> None:
        destination = self.ui.ask("새 보관함 내보내기 경로")
        if not destination:
            return
        path = Path(destination)
        if not path.name or path.name in {".", ".."}:
            raise ValueError("보관된 워크스페이스 외부의 대상 파일을 선택하세요.")
        try:
            path = path.parent.resolve(strict=True) / path.name
        except RuntimeError as error:
            raise ValueError("실제로 존재하는 대상 디렉터리를 사용하세요.") from error
        details = f"원본 보관함 · {self.root.absolute()}\n대상 · {path}"
        if self.ui.confirm("보관함 내보내기 확인", details, "보관함 내보내기", "e", theme=self.theme):
            receipt = export_archive(self.root, path)
            _show_archive_view(
                self.ui, self.theme, "보관함 내보내기 완료", str(receipt["path"]),
                (f"{receipt['bytes']}바이트", f"SHA-256 {receipt['sha256']}"),
            )

    def help(self) -> None:
        _show_archive_view(
            self.ui, self.theme, "보관함 도움말", "v2 원본 기록은 읽기 전용입니다.",
            (
                "클릭하거나 Tab과 방향키로 동작을 선택하세요. Enter로 실행합니다.",
                "대화 찾기는 제목을 검색합니다. 기록 검색은 저장된 이벤트 텍스트를 검색합니다.",
                "대화 기록을 열어 원본 이벤트를 읽으세요. 범위는 원본 순서 번호를 사용합니다.",
                "내보내기는 새 파일을 생성합니다. Markdown 복사는 별도 v3 대상 확인 화면을 엽니다.",
            ),
        )


def run_archive_terminal(
    root: Path, ui: _Terminal, *, theme: MenuTheme = MenuTheme.LIGHT,
    copy: Callable[[Path, _Terminal], None] | None = None,
    open_workspace: Callable[[Path, _Terminal], Path | None] | None = None,
    open_settings: Callable[[MenuTheme], MenuTheme] | None = None,
) -> int | Path:
    """Run read-only archive controls until exit or a workspace selection."""
    ui.show("Story v2 보관함 · 읽기 전용")
    ui.show(f"워크스페이스: {root}")
    menu = _ArchiveMenu(root, ui, theme)
    workspace = (Choice("workspace", "v3 워크스페이스로 돌아가기"),) if open_workspace is not None else ()
    copy_choice = (Choice("copy", "Markdown 복사…"),) if copy is not None else ()
    while True:
        try:
            sessions, conversations = menu.inventory()
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            menu.notice = str(error)
            sessions, conversations = (), ()
        by_id = {f"conversation:{_identifier(item)}": item for item in conversations}
        action = menu.home(
            sessions, conversations, can_copy=copy is not None,
            can_switch=open_workspace is not None, can_settings=open_settings is not None,
        )
        if action == "fallback":
            if menu.notice:
                ui.show(menu.notice)
            toggle = "[x]" if menu.include_archived else "[ ]"
            action = menu.choose(
                "보관함 · 대화 [읽기 전용]",
                (
                    *(Choice(key, f"{_identifier(item)} · {item.subject}") for key, item in by_id.items()),
                    Choice("find", menu.query or "대화 찾기…"),
                    Choice("include", f"{toggle} 보관된 대화 포함"),
                    Choice("search", "기록 검색"),
                    Choice("actions", "동작 더 보기"),
                    Choice("help", "도움말"),
                    *((Choice("settings", "설정"),) if open_settings is not None else ()),
                    *workspace,
                    Choice("quit", "종료"),
                ),
                shortcuts={"help": "F1"}, space_select=True,
            )
        if action is None or action == "quit":
            return 0
        menu.notice = ""
        try:
            if action == "actions":
                action = menu.choose(
                    "보관함 · 동작 [읽기 전용]",
                    (Choice("export", "내보내기…"), *copy_choice, Choice("session", "다른 세션"),
                     Choice("back", "뒤로")),
                )
            if action == "conversations":
                action = menu.choose(
                    f"보관된 대화 · {menu.session or '모든 세션'}",
                    (*(Choice(key, f"{item.conversation_id} · {item.subject}") for key, item in by_id.items()),
                     Choice("back", "뒤로")),
                )
            if action in by_id:
                menu.open_transcript(by_id[action])
            elif action == "find":
                value = ui.ask("대화 찾기 · 빈 값으로 필터 해제")
                if value is not None:
                    menu.query = value.strip()
            elif action == "include":
                menu.include_archived = not menu.include_archived
            elif action == "search":
                menu.record_search()
            elif action == "export":
                menu.export()
            elif action == "settings" and open_settings is not None:
                menu.theme = open_settings(menu.theme)
            elif action == "copy" and copy is not None:
                copy(root, ui)
            elif action == "session":
                menu.select_session()
            elif action and action.startswith("session:"):
                destination_session = action.removeprefix("session:")
                if destination_session in sessions:
                    menu.session = destination_session
            elif action == "help":
                menu.help()
            elif action == "workspace" and open_workspace is not None:
                selected = open_workspace(root, ui)
                if selected is not None:
                    return selected
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            menu.notice = str(error)
