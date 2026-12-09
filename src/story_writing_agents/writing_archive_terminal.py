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
from .interactive_terminal.action_shortcuts import ActionShortcutInput, ActionShortcuts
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
        ui.show(f"Enter a whole number between 1 and {maximum}.")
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
        status = "Archived" if item.status.value == "archived" else "Recorded"
        if event["requires_inspection"]:
            status = "Requires inspection"
        lines.append(f"Original event ID {event['event_id']} · {status}")
        lines.extend(field["text"] for field in event["fields"])
        lines.append("")
    return tuple(lines) or ("No archived records in this transcript range.",)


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
        reserved = _width(f"{prefix}[  {badge} ]")
        if not 0 <= row < self.height or stop - column <= reserved:
            return
        text = f"{prefix}[ {_clip(label, stop - column - reserved)} {badge} ]"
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
        button = f"{'>' if action == focused else ' '}[ {label} {bindings.label(key)} ]"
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
    frame.text(0, 2, f"Story / {root.name} · v2 archive", width, tone=_SURFACE)
    frame.text(4, 1, "ARCHIVED WORKSPACE", 24, tone=_ACCENT)
    frame.text(6, 1, str(root), 24, tone=_SIDEBAR)
    frame.text(8, 1, "SESSIONS", 24, tone=_ACCENT)
    frame.text(9, 1, f"> {session}", 24, tone=_SIDEBAR)
    frame.text(3, 27, title, width)
    frame.text(3, width - 16, "Read only", width, tone=_ACCENT)
    frame.text(7, 27, detail, width)
    range_start = 26
    back_label = "Back to conversations"
    range_width = _width(f"> [ {range_label} {frame.shortcuts.label()} ]")
    back_width = _width(f"> [ {back_label} Esc ]")
    range_end = min(width - back_width, max(50, range_start + range_width + 1))
    frame.button(9, range_start, range_end, range_label, None, "range")
    frame.button(9, range_end, width, back_label, "Esc", "back")
    for index, line in enumerate(content[offset:offset + page]):
        frame.text(index + 11, 27, line, width)
    if offset > 0:
        frame.button(height - 3, 26, 46, "Previous", "PgUp", "previous")
    if offset + page < len(content):
        frame.button(height - 3, 46, 67, "Next", "PgDn", "next")
    frame.text(height - 2, 2, "Tab/Arrows  Focus     Enter  Activate     Esc  Back", width, tone=_SURFACE)
    frame.text(height - 1, 2, "Schema v2 · Read-only source · Original event IDs and sequences", width, tone=_SURFACE)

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
        shortcut_input = ActionShortcutInput[str]()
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
                primary = (("Range", None, "range"),) if range_label else ()
                back_label = "Back to conversations" if range_label and width >= 36 else "Back"
                navigation = (*primary, (back_label, "Esc", "back"))
                paging = (("Previous", "PgUp", "previous"), ("Next", "PgDn", "next"))
                max_buttons, _, _ = _buttons((*navigation, *paging), width, focus)
                heading = (
                    *_wrapped(("Story / Archive  [READ ONLY]", title), width),
                    *(_wrapped((range_label,), width) if range_label else ()),
                )
                page = height - len(heading) - len(max_buttons) - 1
                if page < 1:
                    rows, relative_hits, bindings = _buttons((("Back", "Esc", "back"),), width, "back")
                    frame = (_wrapped(("Enlarge the window",), width)[0], *rows)[:height]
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
                shortcut_input.cancel()
                pressed = None
                if event == "key\tescape":
                    return
                continue

            handled, action = shortcut_input.resolve(event, bindings, scope=(geometry, offset))
            if handled and action is None:
                pressed = None
                continue
            if not handled and event == "key\tescape":
                return
            if not handled and event.startswith("pointer\t"):
                kind, hit = _pointer_target(event, hits)
                if kind == "M":
                    pressed = hit
                    if hit is not None:
                        focus = hit
                    continue
                if kind == "m" and hit == pressed:
                    action = hit
            elif not handled and event in {"key\ttab", "key\tshift_tab", "key\tup", "key\tdown"} and visible:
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
                title, (Choice("range", "Transcript range"), Choice("back", "Back")), theme=theme,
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
        frame.text(0, 2, f"Story / {self.root.name} · Archive", 42, tone=_SURFACE)
        frame.button(0, 42, 55, "Help", "F1", "help")
        if can_settings:
            frame.button(0, 55, 76, "Settings", None, "settings")
        if can_switch:
            workspace_left = width - _width(f"  [ Workspace {frame.shortcuts.label()} ]")
            frame.button(0 if workspace_left >= 76 else 1, workspace_left, width, "Workspace", None, "workspace")
        frame.text(3, 1, "ARCHIVED WORKSPACE", 24, tone=_ACCENT)
        frame.text(6, 1, str(self.root), 24, tone=_SIDEBAR)
        frame.text(10, 2, "Sessions", 24, tone=_SIDEBAR)
        session_limit = min(max(1, (height - 16) // 2), ActionShortcuts.capacity // 2)
        active_index = sessions.index(self.session) if self.session in sessions else 0
        session_start = max(0, min(active_index, len(sessions) - session_limit))
        for index, identifier in enumerate(sessions[session_start:session_start + session_limit]):
            marker = "> " if identifier == self.session else ""
            frame.button(12 + index * 2, 1, 24, marker + identifier, None, f"session:{identifier}")
        if len(sessions) > session_limit:
            frame.button(height - 5, 1, 24, "Other session", None, "session")

        frame.text(4, 27, "Archived conversations   READ ONLY", width)
        frame.button(6, 26, 46, "Export…", None, "export")
        if can_copy:
            frame.button(6, 46, 73, "Copy Markdown…", None, "copy")
        frame.button(8, 26, 60, self.query or "Find a conversation…", None, "find")
        toggle = "[x]" if self.include_archived else "[ ]"
        frame.button(8, 60, width, f"{toggle} Include archived", "Space", "include")
        frame.button(10, 26, 54, "Search records", None, "search")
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
            status = "Archived" if item.status.value == "archived" else f"{total} {'event' if total == 1 else 'events'}"
            frame.text(
                top + 3, 29, f"{item.session_id} / {item.conversation_id}  ·  {status}", width - 4, tone=_SURFACE,
            )
            frame.button(top + 4, width - 32, width - 3, "Open transcript", None, f"conversation:{_identifier(item)}")
        if not conversations:
            frame.text(14, 29, "No archived conversations match.", width - 4)
        if page > 0:
            frame.button(height - 6, 26, 48, "Previous", "PgUp", "page-up")
        if page < final:
            frame.button(height - 6, 48, 69, "Next", "PgDn", "page-down")
        if can_switch:
            frame.button(height - 5, 26, 59, "Back to v3 workspace", "Esc", "workspace")
        frame.button(height - 5, width - 20, width, "Quit", None, "quit")
        frame.text(height - 2, 2, "Tab/Arrows  Focus     Enter  Activate     Esc  Back", width, tone=_SURFACE)
        frame.text(height - 1, 2, "Original v2 records are read only", width, tone=_SURFACE)
        return page

    def _compact_archive(
        self, frame: _ArchiveFrame, conversations: tuple[ConversationArchiveConversation, ...], more: bool, *,
        can_copy: bool, can_switch: bool, can_settings: bool,
    ) -> None:
        width = frame.width
        frame.text(0, 1, "Archive · Actions" if more else "Archive · Conversations", width)
        if more:
            frame.button(2, 1, width, "Export…", None, "export")
            if can_copy:
                frame.button(3, 1, width, "Copy Markdown…", None, "copy")
            frame.button(4, 1, width, "Other session", None, "session")
            if can_settings:
                frame.button(5, 1, width, "Settings", None, "settings")
            frame.button(6, 1, width, "Help", "F1", "help")
            frame.button(7, 1, width, "Previous", "PgUp", "previous")
            frame.button(8, 1, width, "Back", "Esc", "previous")
            frame.button(9, 1, width, "Quit", None, "quit")
        else:
            if conversations:
                item = conversations[0]
                frame.text(2, 1, _identifier(item), width)
                action = f"conversation:{_identifier(item)}" if len(conversations) == 1 else "conversations"
                frame.button(4, 1, width, "Open transcript", None, action)
            else:
                frame.text(4, 1, "No matching conversations.", width)
            frame.button(5, 1, width, self.query or "Find a conversation…", None, "find")
            toggle = "[x]" if self.include_archived else "[ ]"
            frame.button(6, 1, width, f"{toggle} Include archived", "Space", "include")
            frame.button(7, 1, width, "Search records", None, "search")
            frame.button(8, 1, width, "More actions", "PgDn", "more")
            if can_switch:
                frame.button(9, 1, width, "Back to v3 workspace", "Esc", "workspace")
            else:
                frame.button(9, 1, width, "Quit", "Esc", "quit")
        if self.notice:
            frame.text(10, 1, self.notice, width, tone=_ACCENT)
        frame.text(frame.height - 1, 1, "READ ONLY · Original v2 records", width)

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
            shortcut_input = ActionShortcutInput[str]()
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
                    shortcut_input.cancel()
                    pressed = None
                    continue

                handled, action = shortcut_input.resolve(event, frame.shortcuts, scope=(geometry, page, more))
                if handled and action is None:
                    pressed = None
                    continue
                if not handled and event.startswith("pointer\t"):
                    kind, hit = _pointer_target(event, frame.hits)
                    if kind == "M":
                        pressed = hit
                        if hit is not None:
                            focus = hit
                        continue
                    if kind == "m" and hit == pressed:
                        action = hit
                elif not handled and event in {"key\ttab", "key\tshift_tab", "key\tup", "key\tdown",
                                               "key\tleft", "key\tright"}:
                    step = -1 if event in {"key\tshift_tab", "key\tup", "key\tleft"} else 1
                    focus = frame.actions[(frame.actions.index(focus) + step) % len(frame.actions)]
                elif event == "key\tenter":
                    action = focus
                elif not handled and event == "key\tescape":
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
            "Archived sessions",
            (*(Choice(f"session:{item.session_id}", item.session_id) for item in sessions), Choice("back", "Back")),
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
                "all": "All records", "from": f"From · {value}", "last": f"Last {value} {'event' if value == 1 else 'events'}",
            }[mode]
            action = _show_archive_view(
                self.ui, self.theme, "Conversation transcript",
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
                f"Transcript range · {_identifier(item)}",
                (
                    Choice("all", "All records"),
                    Choice("last", f"Show last {count} {'event' if count == 1 else 'events'}"),
                    Choice("from", f"Read from sequence {start}"),
                    Choice("count", f"Count · {count}"),
                    Choice("start", f"Start at sequence · {start}"),
                    Choice("back", "Back"),
                ),
                shortcuts={"last": "F2", "from": "F3"},
            )
            match choice:
                case "all" | "last" | "from":
                    return choice, count, start
                case "count":
                    entered = _number(self.ui, "Transcript count", count)
                    if entered is not None:
                        count = entered
                case "start":
                    entered = _number(self.ui, "Start at sequence", start)
                    if entered is not None:
                        start = entered
                case _:
                    return None

    def record_search(self) -> None:
        query = self.ui.ask("Search saved records")
        if query is None:
            return
        if not query.strip():
            raise ValueError("Enter a word or phrase to search saved records.")
        limit = _number(self.ui, "Maximum record matches (1–200)", self.search_limit, maximum=200)
        if limit is None:
            return
        matches = search_archive(self.root, query.strip(), limit=limit)
        self.search_limit = limit
        while True:
            choice = self.choose(
                f"Search records · {len(matches)} matches" if matches else "No archived records match",
                (
                    *(Choice(str(index), f"#{record['sequence']} · {record['session']}/{record['conversation']}")
                      for index, record in enumerate(matches)),
                    Choice("back", "Back to conversations"),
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
                raise ValueError("The matched conversation is unavailable.")
            self.open_transcript(item, from_sequence=match["sequence"])

    def export(self) -> None:
        destination = self.ui.ask("New archive export path")
        if not destination:
            return
        path = Path(destination)
        if not path.name or path.name in {".", ".."}:
            raise ValueError("Choose a destination file outside the archived workspace.")
        try:
            path = path.parent.resolve(strict=True) / path.name
        except RuntimeError as error:
            raise ValueError("Use an existing physical destination directory.") from error
        details = f"Source archive · {self.root.absolute()}\nDestination · {path}"
        if self.ui.confirm("Confirm archive export", details, "Export archive", "e", theme=self.theme):
            receipt = export_archive(self.root, path)
            _show_archive_view(
                self.ui, self.theme, "Archive exported", str(receipt["path"]),
                (f"{receipt['bytes']} bytes", f"SHA-256 {receipt['sha256']}"),
            )

    def help(self) -> None:
        _show_archive_view(
            self.ui, self.theme, "Archive help", "Original v2 records are read only.",
            (
                "Click or use Tab and arrows to select an action. Press Enter to activate.",
                "Find filters conversation titles. Search records matches the saved event text.",
                "Open transcript to read original events. Range uses their original sequence numbers.",
                "Export creates a new file. Copy Markdown opens a separate v3 destination confirmation.",
            ),
        )


def run_archive_terminal(
    root: Path, ui: _Terminal, *, theme: MenuTheme = MenuTheme.LIGHT,
    copy: Callable[[Path, _Terminal], None] | None = None,
    open_workspace: Callable[[Path, _Terminal], Path | None] | None = None,
    open_settings: Callable[[MenuTheme], MenuTheme] | None = None,
) -> int | Path:
    """Run read-only archive controls until exit or a workspace selection."""
    ui.show("v2 Story archive · Read only")
    ui.show(f"Workspace: {root}")
    menu = _ArchiveMenu(root, ui, theme)
    workspace = (Choice("workspace", "Back to v3 workspace"),) if open_workspace is not None else ()
    copy_choice = (Choice("copy", "Copy Markdown…"),) if copy is not None else ()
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
                "Archive · Conversations [READ ONLY]",
                (
                    *(Choice(key, f"{_identifier(item)} · {item.subject}") for key, item in by_id.items()),
                    Choice("find", menu.query or "Find a conversation…"),
                    Choice("include", f"{toggle} Include archived"),
                    Choice("search", "Search records"),
                    Choice("actions", "More actions"),
                    Choice("help", "Help"),
                    *((Choice("settings", "Settings"),) if open_settings is not None else ()),
                    *workspace,
                    Choice("quit", "Quit"),
                ),
                shortcuts={"help": "F1"}, space_select=True,
            )
        if action is None or action == "quit":
            return 0
        menu.notice = ""
        try:
            if action == "actions":
                action = menu.choose(
                    "Archive · Actions [READ ONLY]",
                    (Choice("export", "Export…"), *copy_choice, Choice("session", "Other session"),
                     Choice("back", "Back")),
                )
            if action == "conversations":
                action = menu.choose(
                    f"Archived conversations · {menu.session or 'All sessions'}",
                    (*(Choice(key, f"{item.conversation_id} · {item.subject}") for key, item in by_id.items()),
                     Choice("back", "Back")),
                )
            if action in by_id:
                menu.open_transcript(by_id[action])
            elif action == "find":
                value = ui.ask("Find a conversation · blank clears the filter")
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
