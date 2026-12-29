"""Paint Story controls around the borrowed Markdown editor and its read-only views."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, TypeVar

from terminal_text_input import document_line_count, editor_display_width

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
    SemanticRole,
    sanitize_terminal_text,
)
from .interactive_terminal.action_shortcuts import ActionShortcuts
from .writing_ui_text import status_label
from .writing_editor_advice_panel import (
    AdviceBounds, AdvicePanel, AdviceTranscript, ResponseFooterRow, advice_text_rows, history_warning_lines,
    paint_advice_panel, ready_advice, request_fingerprint, waiting_advice,
)
from .writing_advice_requests import AdviceRequestSnapshot
from .writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
from .writing_command_terminal import run_file_command, run_file_command_on_host
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_editor_advice_view import InlineAdvice
from .writing_response_metadata import ResponseMetadata
from .writing_editor_canvas import EditorCanvas, clean, clip_excerpt
from .writing_editor_documents import DocumentRail
from .writing_editor_dropdown import (
    MENU_NAMES, MenuBounds, menu_edge, menu_has_frame, menu_headings, menu_row, read_dropdown,
)
from .writing_lobby_view import (
    WritingWaitScreen, paint_writing_wait, run_writing_wait, run_writing_wait_on_host,
)
from .writing_outline_terminal import OutlineTerminalSession
from .writing_outline_terminal_view import paint_outline_wait

if TYPE_CHECKING:
    from terminal_markdown_editor import Advice, EditorSession, EditorTerminal



_WaitResult = TypeVar("_WaitResult")


def _editor_wait_paint(
    background: EditorCanvas, size: tuple[int, int], theme: MenuTheme, color: bool,
    title: str, detail: str, step: int | None, summary: str = "",
) -> str:
    columns, rows = size
    canvas = background.resized(max(1, columns - 1), rows, theme, color)

    def cover(x: int, y: int, width: int, height: int) -> None:
        canvas.fill(x, y, width, height, "paper")

    def put(row: int, col: int, value: str, ink: str, width: int | None) -> None:
        canvas.put(row, col, clean(value), width, ink=ink, bold=ink == "accent")

    paint_writing_wait(canvas.width, canvas.height, size, title, detail, step, cover=cover, put=put, summary=summary)
    return canvas.render()


class EditorAction(StrEnum):
    ACTIONS = "editor actions"
    DOCUMENT = "document"
    BROWSE = "browse documents"
    TOOLS = "tools"
    OUTLINE_HELP = "outline help"
    SOURCE = "source"
    EDIT = "edit"
    NEW = "new"
    RENAME = "rename"
    DELETE = "delete"
    HISTORY = "history"
    CONVERSATIONS = "conversations"
    HELP = "help"
    SETTINGS = "settings"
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
    REQUEST_OPEN = "request open"
    REQUEST_RESPONSE = "request response"
    REQUEST_INTERRUPT = "request interrupt"
    REQUEST_DECISION = "request decision"
    REQUEST_SIGN_IN = "request sign in"
    REQUEST_CODE = "request code"
    REQUEST_EARLIER = "request earlier"
    REQUEST_LATER = "request later"
    ADVICE_POSITION = "advice position"
    RESIZE_ADVICE = "resize advice"
    COMMIT = "commit"
    EXIT = "exit"
    QUIT = "quit"
    EXIT_CONFIRMED = "exit confirmed"


@dataclass(frozen=True, slots=True)
class DocumentSelection:
    mode: str
    path: str | None = None


_COMMAND_KEYS = {
    "key\tctrl_g": EditorAction.DOCUMENT,
    "key\tctrl_r": EditorAction.TOOLS,
    "key\tctrl_x": EditorAction.ACTIONS,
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
    "key\tctrl_p": EditorAction.ADVICE_POSITION,
    "key\tctrl_s": EditorAction.SAVE,
    "key\tctrl_q": EditorAction.EXIT,
    "key\tinterrupt": EditorAction.EXIT,
}
_RAIL_COLUMNS = 25
_ADVICE_COLUMNS = 26
_ADVICE_ROWS = 11
_MIN_ADVICE_ROWS = 10
_MIN_MANUSCRIPT_COLUMNS = 38
_MIN_MANUSCRIPT_ROWS = 3
_ADVICE_DIVIDER = "resize advice divider"
_ADVICE_POSITION_MENU = "에이전트 위치"
_WIDE_COLUMNS = 96
_WIDE_ROWS = 24
_FIRST_WIDE_TEXT_ROW = 9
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
    EditorAction.REQUEST_OPEN, EditorAction.REQUEST_RESPONSE, EditorAction.REQUEST_INTERRUPT, EditorAction.REQUEST_DECISION,
    EditorAction.REQUEST_SIGN_IN, EditorAction.REQUEST_CODE,
})
_SUSPENDED_EDITS = frozenset({
    "left", "right", "up", "down", "home", "end", "page_up", "page_down", "backspace", "delete",
    "ctrl_a", "ctrl_e", "ctrl_u", "ctrl_k", "ctrl_w", "enter", "tab",
})
_EDITOR_MENUS = (EditorAction.ACTIONS, EditorAction.DOCUMENT, EditorAction.TOOLS)
_MENU_ACTIONS = dict(zip(MENU_NAMES, _EDITOR_MENUS))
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
    EditorAction.DOCUMENT: "문서",
    EditorAction.BROWSE: "문서 탐색",
    EditorAction.TOOLS: "도구",
    EditorAction.OUTLINE_HELP: "개요 도움말",
    EditorAction.SOURCE: "원본",
    EditorAction.EDIT: "편집",
    EditorAction.CONVERSATIONS: "대화",
    EditorAction.HELP: "도움말",
    EditorAction.SETTINGS: "설정",
    EditorAction.PREVIEW: "미리보기",
    EditorAction.FOCUS: "집중 모드",
    EditorAction.SAVE: "저장",
    EditorAction.SPECIALIST: "전문가",
    EditorAction.ASK: "질문",
    EditorAction.ADVICE: "에이전트",
    EditorAction.REQUEST_OPEN: "요청 이력",
    EditorAction.REQUEST_RESPONSE: "응답 읽기",
    EditorAction.REQUEST_INTERRUPT: "중단",
    EditorAction.REQUEST_DECISION: "경고 검토",
    EditorAction.REQUEST_SIGN_IN: "로그인",
    EditorAction.REQUEST_CODE: "코드 입력",
    EditorAction.REQUEST_EARLIER: "이전 요청",
    EditorAction.REQUEST_LATER: "다음 요청",
    EditorAction.ADVICE_POSITION: "에이전트 위치",
    EditorAction.RESIZE_ADVICE: "에이전트 크기 조절",
    EditorAction.EXIT_CONFIRMED: "편집기 닫기",
    EditorAction.ACTIONS: "파일 메뉴",
    EditorAction.ADVICE_TOOLS: "에이전트",
    EditorAction.SESSIONS: "집필 세션",
    EditorAction.NEW: "+ 새로 만들기",
    EditorAction.RENAME: "원고 이름 변경",
    EditorAction.DELETE: "원고 삭제",
    EditorAction.REVIEW: "저장본 검토",
    EditorAction.REFERENCES: "참고 자료 선택",
    EditorAction.HISTORY: "이력",
    EditorAction.COMMIT: "변경 사항 검토",
    EditorAction.EXIT: "편집기 닫기",
    EditorAction.QUIT: "Story 종료",
    EditorAction.AUTH: "로그인 상태",
    EditorAction.PAUSE: "세션 일시 중지",
}
_NAVIGATION_ACTIONS = frozenset({
    EditorAction.HELP, EditorAction.SETTINGS, EditorAction.SESSIONS,
    EditorAction.AUTH, EditorAction.PAUSE, EditorAction.QUIT,
})
_FOCUS_STEPS = {
    "key\ttab": 1, "key\tshift_tab": -1, "key\tup": -1, "key\tdown": 1,
    "key\tleft": -1, "key\tright": 1,
}


def _action_label(action: EditorAction, focused: bool, can_review: bool) -> str:
    if action is EditorAction.REVIEW and not can_review:
        return "검토 · 먼저 저장"
    if action is EditorAction.FOCUS and focused:
        return "집중 모드 종료"
    return _LABELS[action]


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


def _paint_response_footer(row: ResponseFooterRow, width: int, theme: MenuTheme, surface: str) -> str:
    canvas = EditorCanvas(width, 1, theme, True)
    canvas.fill(0, 0, width, 1, surface)
    row.paint(canvas, 0)
    return canvas.render()


def _themed_rows(rows: Iterable[str | ResponseFooterRow], width: int, theme: MenuTheme, color: bool) -> str:
    if not color:
        return "\n".join(row if isinstance(row, str) else row.text for row in rows)
    surface = "side" if theme is MenuTheme.DARK else "surface"
    return "\n".join(
        theme.style(_pad(row, width)) if isinstance(row, str) else _paint_response_footer(row, width, theme, surface)
        for row in rows
    )


class _AdviceDock(StrEnum):
    RIGHT = "right"
    LEFT = "left"
    BOTTOM = "bottom"


_ADVICE_DOCK_GLYPHS = {
    _AdviceDock.RIGHT: "◨",
    _AdviceDock.LEFT: "◧",
    _AdviceDock.BOTTOM: "⬓",
}


@dataclass(slots=True)
class _AdvicePlacement:
    dock: _AdviceDock = _AdviceDock.RIGHT
    columns: int = _ADVICE_COLUMNS
    rows: int = _ADVICE_ROWS

    @property
    def extent(self) -> int:
        return self.rows if self.dock is _AdviceDock.BOTTOM else self.columns

    @extent.setter
    def extent(self, cells: int) -> None:
        if self.dock is _AdviceDock.BOTTOM:
            self.rows = cells
        else:
            self.columns = cells


@dataclass(frozen=True, slots=True)
class _AdviceDrag:
    screen: tuple[int, int]
    anchor: int
    extent: int


@dataclass(frozen=True, slots=True)
class _EditorLayout:
    physical: tuple[int, int]
    left: int
    right: int
    first: int
    last: int
    wide: bool
    gutter: int
    dock: _AdviceDock
    extent: int
    advice: AdviceBounds | None

    @property
    def paper_left(self) -> int:
        return self.left + (self.extent if self.dock is _AdviceDock.LEFT else 0)

    @property
    def bottom(self) -> bool:
        return self.advice is not None and self.dock is _AdviceDock.BOTTOM

    @property
    def divider(self) -> tuple[int, int, int, int] | None:
        if self.advice is None:
            return None
        columns, height = self.physical
        if self.bottom:
            return self.left, self.last, columns - self.left - 2, 1
        x = self.paper_left - 1 if self.dock is _AdviceDock.LEFT else columns - self.right - 1
        return x, 5, 1, height - 8

    @property
    def text_start(self) -> int:
        return self.paper_left + (3 if self.wide else 2)

    @property
    def text_stop(self) -> int:
        columns, _ = self.physical
        return max(self.text_start + 1, columns - self.right - (3 if self.wide else 2))

    @property
    def pane_size(self) -> tuple[int, int]:
        pane_columns = self.text_stop - self.text_start + self.gutter + 1
        # The pinned editor frame has a title, a status line and two or three
        # shortcut lines. Reserve its complete writing region inside our own chrome.
        overhead = 4 if pane_columns >= 46 else 5
        return pane_columns, max(1, self.last - self.first) + overhead


class _EditorChrome:
    """Paint terminal sections around the retained editor's native writing viewport."""

    def __init__(
        self, host: EditorTerminal, theme: MenuTheme, state: EditorSession, *,
        focused: bool, advice_open: bool, manuscripts: tuple[str, ...],
        navigation: bool, workspace: str, session: str, placement: _AdvicePlacement,
        retained: WritingWaitScreen,
        select_menu: Callable[["_EditorChrome", EditorAction], EditorAction | DocumentSelection | None],
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False,
        run_advice: Callable[["_EditorChrome", EditorAction], None] | None = None,
        on_advice_visibility: Callable[[bool], None] | None = None,
        authorize_suspended_close: Callable[[], bool] | None = None,
        dirty_paths: frozenset[str] = frozenset(), reference_summary: Callable[[], str] | None = None,
        provider_status: Callable[[], str] | None = None,
        provider_info: Callable[[str | None], tuple[str, str]] | None = None, documents_visited: bool = False,
        history_warning: Callable[[], str] | None = None,
        requests: Callable[[], tuple[AdviceRequestSnapshot, ...]] | None = None,
        outline_status: Callable[[], tuple[str, int, bool, str | None, str] | None] | None = None,
    ) -> None:
        self._host = host
        self._retained = retained
        self._theme = theme
        self._state = state
        self._advice = state.advice
        self._focused = focused
        self._editing_source = editing_source
        self._advice_open = advice_open
        self._placement = placement
        self._advice_drag: _AdviceDrag | None = None
        self._keyboard_resize: int | None = None
        self._inline_menu = False
        self._shown_advice: AdvicePanel | None = None
        self._navigation = navigation
        self._workspace = workspace
        self._session = session
        self._select_menu = select_menu
        self._observe_edit = observe_edit
        self._run_advice = run_advice
        self._on_advice_visibility = on_advice_visibility
        self._authorize_suspended_close = authorize_suspended_close
        paths = manuscripts
        if state.document.mode == "manuscript" and state.document.path and state.document.path not in paths:
            paths = (*paths, state.document.path)
        self._documents = DocumentRail(((m.value, m.label) for m in state.modes), paths, state.document.path)
        self.documents_visited = documents_visited
        self._documents_open = False
        self._compact_advice = False
        self._dirty_paths = dirty_paths
        self._references = reference_summary or (lambda: "선택한 참고 자료 없음")
        self._provider_status = provider_status or (lambda: "미확인")
        self._provider_info = provider_info or (lambda _: ("Codex", self._provider_status()))
        self._history_warning = history_warning or (lambda: "")
        self._requests = requests or (lambda: ())
        self._outline_status = outline_status or (lambda: None)
        self._request_scroll = 0
        self._request_latest: str | None = None
        self._last_status: object = None
        preference = getattr(host, "reduced_motion", None)
        self._reduced_motion = bool(callable(preference) and preference() is not False)
        self._hover: str | None = None
        self._advice_hits: _Hits = {}
        self._sized_text: str | None = None
        self._gutter = 0
        self._draft_repaint = False
        self._size: tuple[int, int] | None = None
        self._hits: _Hits = {}
        self._bindings = ActionShortcuts[str]()
        self._frame: tuple[str, tuple[int, int], tuple[int, int] | None] | None = None
        self._control: str | None = None
        self._pressed: tuple[str, tuple[int, int] | None] | None = None
        self.deferred_action: EditorAction | DocumentSelection | None = None
        self.action: EditorAction | DocumentSelection | None = None

    @staticmethod
    def _is_wide(size: tuple[int, int]) -> bool:
        return size[0] >= _WIDE_COLUMNS and size[1] >= _WIDE_ROWS

    def _layout(self, size: tuple[int, int]) -> _EditorLayout:
        columns, height = size
        wide = self._is_wide(size)
        left = _RAIL_COLUMNS if wide and (not self._focused or self._documents_open) else 0
        first = _FIRST_WIDE_TEXT_ROW if wide else min(6 if menu_has_frame(size) else 5, max(0, height - 2))
        last = max(first + 1, height - 3)
        dock = self._placement.dock
        advice = None
        extent = right = 0
        if wide and not self._focused and self._advice_open:
            extent = self._bounded_extent(size, self._placement.extent)
            if dock is _AdviceDock.BOTTOM:
                last = height - 2 - extent
                advice = AdviceBounds(left, last + 1, columns - left - 2, extent - 1, bottom=True)
            elif dock is _AdviceDock.LEFT:
                # The full-width Close editor row sits below the left Advice pane.
                advice = AdviceBounds(left, 4, extent - 1, height - 6)
            else:
                right = extent
                advice = AdviceBounds(columns - right, 4, right - 3, height - 5)
        text = self._state.buffer.text
        if text is not self._sized_text:
            self._sized_text = text
            self._gutter = len(str(document_line_count(text))) + 2
        return _EditorLayout(
            size, left, right, first, last, wide, 0 if self._editing_source else self._gutter, dock, extent, advice,
        )

    def _bounded_extent(self, size: tuple[int, int], extent: int) -> int:
        columns, rows = size
        if self._placement.dock is _AdviceDock.BOTTOM:
            return max(_MIN_ADVICE_ROWS, min(extent, rows - 2 - _FIRST_WIDE_TEXT_ROW - _MIN_MANUSCRIPT_ROWS))
        return max(_ADVICE_COLUMNS, min(extent, columns - _RAIL_COLUMNS - _MIN_MANUSCRIPT_COLUMNS))

    def terminal_size(self) -> tuple[int, int]:
        return self._layout(self._host.terminal_size()).pane_size

    def color_enabled(self) -> bool:
        # Story supplies the palette after the borrowed plain-text frame is acknowledged.
        return False

    def present(self, frame: str) -> None:
        self.present_editor_frame(frame, size=self.terminal_size(), cursor=None)

    def _paint_layout(
        self, frame: str, layout: _EditorLayout, *, cursor: tuple[int, int] | None,
        menu: tuple[MenuBounds, list[str]] | None = None, inline: AdvicePanel | None = None,
        active_menu: str | None = None,
    ) -> tuple[EditorCanvas, ActionShortcuts[str], tuple[int, int] | None]:
        columns, height = layout.physical
        canvas = EditorCanvas(max(1, columns - 1), height, self._theme, self._host.color_enabled())
        width = canvas.width
        bindings = ActionShortcuts[str]()
        state = self._state
        saved = "수정됨" if state.dirty else "저장됨" if state.revision else "초안"
        current = self._documents.by_target.get("open:" + state.document.path)
        name = current.label if current else clean(state.document.title or state.document.path)
        compact = not layout.wide
        compact_docs = compact and self._documents_open and menu is None
        compact_advice = compact and menu is None and not compact_docs and (
            inline is not None or self._compact_advice and not self._focused
        )
        body = not compact_docs and not compact_advice
        framed_menu = menu_has_frame(layout.physical)
        paper_x = layout.paper_left
        end = columns - layout.right if layout.right else width
        center, text_stop = layout.text_start, layout.text_stop
        inset = 2 if layout.wide else 1
        canvas.fill(paper_x, inset, end - paper_x, max(0, height - 2 * inset), "surface")
        if layout.left:
            canvas.fill(0, 2, layout.left, max(0, height - 4), "side")
        if layout.advice is not None:
            bounds = layout.advice
            canvas.fill(bounds.left, bounds.top, bounds.width, bounds.height, "side")
            if layout.right:
                canvas.fill(end, 3, width - end, max(0, height - 4), "side")

        # Dividers occupy their own cells. Draw them before controls and text so
        # responsive notices can still use the status row.
        if layout.wide:
            footer = height - 3
            for row in range(5, footer):
                canvas.put(row, 0, "│", ink="edge")
                canvas.put(row, width - 1, "│", ink="edge")
                if layout.left:
                    canvas.put(row, layout.left - 1, "│", ink="edge")
                if layout.right:
                    canvas.put(row, end - 1, "│", ink="edge")
            canvas.put(4, 0, "┌" + "─" * (width - 2) + "┐", ink="edge")
            canvas.put(footer, 0, "└" + "─" * (end - 2) + ("┤" if layout.right else "┘"), ink="edge")
            if layout.left:
                canvas.put(4, layout.left - 1, "┬", ink="edge")
                canvas.put(footer, layout.left - 1, "┴", ink="edge")
            if layout.advice is not None and layout.dock is _AdviceDock.LEFT:
                canvas.put(4, paper_x - 1, "┬", ink="edge")
                canvas.put(footer, paper_x - 1, "┴", ink="edge")
            if layout.right:
                canvas.put(4, end - 1, "┬", ink="edge")
                for row in range(footer, height - 1):
                    canvas.put(row, width - 1, "│", ink="edge")
                canvas.put(footer + 1, end - 1, "│", ink="edge")
                canvas.put(height - 1, end - 1, "└" + "─" * (width - end - 1) + "┘", ink="edge")
        elif body and height >= 10:
            top = 4
            bottom = height - (1 if framed_menu else 2)
            canvas.put(top, 0, "┌" + "─" * max(0, width - 2) + "┐", ink="edge")
            for row in range(top + 1, bottom):
                canvas.put(row, 0, "│", ink="edge")
                canvas.put(row, width - 1, "│", ink="edge")
            canvas.put(bottom, 0, "└" + "─" * max(0, width - 2) + "┘", ink="edge")
            if framed_menu:
                canvas.put(height - 2, 0, "├" + "─" * (width - 2) + "┤", ink="line")
        elif compact_docs or compact_advice:
            for row in range(2, height):
                canvas.put(row, 0, "│", ink="edge")
                canvas.put(row, width - 1, "│", ink="edge")
            if framed_menu and compact_advice and inline is None and self._can_review:
                canvas.put(height - 2, 0, "├─", ink="edge")
                canvas.put(height - 2, width - 2, "─┤", ink="edge")
        title = self._workspace if layout.wide and self._workspace else name
        if self._editing_source and compact:
            title = "Markdown 원본"
        status_col = min(29, width - 10) if layout.wide else max(1, width - _cells(saved) - 2)
        canvas.put(0, 1, "Story / " + title, status_col - 2, bold=True)
        fill = "warningSoft" if state.dirty else "successSoft"
        canvas.fill(status_col, 0, _cells(saved) + 2, 1, fill)
        canvas.put(0, status_col + 1, saved, ink="warning" if state.dirty else "success", bold=True)

        def control(x: int, y: int, w: int, h: int, action: EditorAction, label: str, *, pad: int = 2,
                    bounds: bool = False, surface: str = "paper", key_ink: str = "accent") -> None:
            key = _EDITOR_SHORTCUTS[action]
            canvas.button(x, y, w, h, label, key, action.value, state=self._mark(action.value),
                          pad=pad, bounds=bounds, surface=surface, key_ink=key_ink)
            bindings.bind(action.value, key)

        # Focused compact panels use their first two rows for the document and its excerpt.
        # On returning to the editor, restore the same anchored menu bar.
        if layout.wide or body:
            bar_row = menu_row(layout.physical)
            canvas.fill(0, bar_row, width, 1, "surface")
            active = active_menu or next(
                (name for name, action in _MENU_ACTIONS.items() if self._control == action), None,
            )
            headings = menu_headings(columns, active)
            if framed_menu and headings:
                left = headings[0].column - 1
                canvas.put(bar_row - 1, left, menu_edge(headings, top=True), ink="muted")
                canvas.put(bar_row + 1, left, menu_edge(headings, top=False), ink="muted")
                canvas.put(bar_row, left, "│", ink="muted")
            for heading in headings:
                identity = _MENU_ACTIONS[heading.name].value
                mark = self._mark(identity)
                face = (mark or heading.face[0]) + heading.face[1:]
                selected = bool(mark) or heading.name == active
                surface = "accentSoft" if selected else "surface"
                # Keep shortcuts at normal weight even when the menu name has focus.
                ink = "accent" if selected else "ink"
                label_length = len(heading.label) + 1
                label_width = _cells(face[:label_length])
                canvas.put(bar_row, heading.column, face[:label_length], ink=ink, surface=surface, bold=True)
                trailing = face[label_length:]
                canvas.put(bar_row, heading.column + label_width, trailing, ink=ink, surface=surface)
                if framed_menu or heading != headings[-1]:
                    canvas.put(bar_row, heading.column + _cells(face), "│",
                               ink="muted" if heading == headings[-1] else "divider")
                canvas.hit(bar_row, heading.column, _cells(face), identity)
                bindings.bind(identity, heading.key)
            if layout.wide or height >= 8:
                save_width = _cells(ActionShortcuts.caption("저장", _EDITOR_SHORTCUTS[EditorAction.SAVE]))
                save_x, save_y = (width - save_width, bar_row) if layout.wide else (2 if framed_menu else 1, height - 3)
                control(save_x, save_y, save_width, 1, EditorAction.SAVE, "[저장]", pad=0, surface="surface",
                        key_ink="ink")
            if layout.wide and layout.advice is None:
                control(max(paper_x + 1, end - 24), 4, 23, 2, EditorAction.ADVICE, "[에이전트 표시]")
            elif compact and height >= 8:
                control(2 if framed_menu else 1, 5 if framed_menu else 3, min(23, width - 2), 1, EditorAction.ADVICE, "에이전트 표시", bounds=True)

        dirty = set(self._dirty_paths)
        if state.dirty:
            dirty.add(state.document.path)
        else:
            dirty.discard(state.document.path)
        if layout.left or compact_docs:
            self._documents.paint(canvas, compact=compact, session=self._session, active=state.document.path,
                                  dirty=dirty, navigating=self._documents_open, hover=self._hover,
                                  pressed=self._pressed[0] if self._pressed else None)

        original = frame.split("\n")
        shifted = None
        if body:
            label = "문서 · " + (name if compact else clean(state.document.path) or name)
            row = (4 if compact else 0) if framed_menu else 2
            path_start = status_col + _cells(saved) + 4 if layout.wide else 2 if framed_menu else 1
            path_width = min(width - path_start - 1, _cells(label) + len(" <Shift+Tab>"))
            canvas.button(path_start, row, path_width, 1, label, "Shift+Tab", EditorAction.BROWSE.value,
                          pad=0, state=self._mark(EditorAction.BROWSE.value), surface="paper" if layout.wide else "surface",
                          ink="muted", key_ink="ink", bold=True)
        elif compact:
            # The compact overlay always leaves a real source line in view, including a pending draft.
            excerpt = state.buffer.text[:2048].splitlines()
            context = next((line.strip() for line in excerpt if line.strip() and not line.startswith("#")), "")
            if not context:
                context = next((line.lstrip("# ").strip() for line in excerpt if line.strip()), name)
            canvas.put(1, 1, clip_excerpt(clean(context), width - 1), width - 1, ink="muted")
        if body and height >= 5:
            for index, line in enumerate(original[1:1 + max(1, layout.last - layout.first)]):
                removed = 0
                heading = False
                caret = cursor[1] if cursor and cursor[0] == index + 1 else None
                if not self._editing_source:
                    prefix = _LINE_GUTTER.match(line)
                    removed = prefix.end() if prefix is not None else 0
                    # Retain the native marked-text slot when the caret is inside
                    # the Markdown heading prefix that the writing view hides.
                    if caret in (removed, removed + 1):
                        i = caret - removed
                        content = line[removed:]
                        if content[i:i + 1] == " " and (content[:i] + content[i + 1:]).startswith("# "):
                            line = line[:removed] + "#  " + content[3:]
                    if line[removed:].startswith("# "):
                        removed += 2
                        heading = True
                row = layout.first + index
                if caret is not None:
                    shifted = (row, min(text_stop - 1, center + max(0, caret - removed)))
                canvas.put(row, center, line[removed:], text_stop - center, bold=heading)
                canvas.hit(row, center, text_stop - center, _DRAFT)
        outline_status = self._outline_status()
        if body and outline_status is not None:
            title, elapsed, _, activity, summary = outline_status
            paint_outline_wait(canvas, center, layout.first, text_stop - center, layout.last - layout.first,
                               title, elapsed, None if self._reduced_motion else int(monotonic() * 5),
                               activity=activity, summary=summary)
            shifted = None
        if (layout.advice is not None or compact_advice) and not compact_docs:
            bounds = layout.advice or self._compact_advice_bounds(layout.physical)
            requests = self._requests() if inline is None else ()
            specialist = next((opt.label for opt in state.specialists if opt.value == state.specialist), "")
            if requests:
                if requests[-1].request_id != self._request_latest:
                    self._request_latest, self._request_scroll = requests[-1].request_id, 0
                panel, self._request_scroll = waiting_advice(
                    bounds, requests, specialist=specialist, can_review=self._can_review,
                    scroll=self._request_scroll, reduced_motion=self._reduced_motion, focus=self._control,
                )
            else:
                provider_name, provider_status = self._provider_info(self._state.specialist)
                panel = inline if inline is not None else ready_advice(
                    bounds, specialist=specialist,
                    can_review=self._can_review, reference_summary=self._references(), latest=self._advice.text if self._advice else None,
                    latest_specialist=self._advice.specialist if self._advice else None,
                    provider=provider_name, provider_status=provider_status, focus=self._control, hover=self._hover,
                    pressed=self._pressed[0] if self._pressed else None, history_warning=self._history_warning(),
                )
            paint_advice_panel(canvas, panel)
            if layout.advice is not None:
                inline_header_back = any(row == 0 and identity == "back" for row, _, _, identity in panel.controls)
                self._paint_advice_position(
                    canvas, bounds, layout.dock, inline is not None and not inline_header_back, active_menu,
                )
            if inline is None:
                for action in _EDITOR_SHORTCUTS:
                    if any(control[3] == action.value for control in panel.controls):
                        bindings.bind(action.value, _EDITOR_SHORTCUTS[action])

        if body and height >= 3:
            if layout.wide:
                canvas.put(height - 2, 0, "─" * (end - 1) + ("┤" if layout.right else "─"), ink="line")
                control(1, height - 2, 28, 1, EditorAction.EXIT, "[편집기 닫기]", surface="surface")
                status = f"{name}  ·  {saved}  ·  UTF-8  ·  {'Markdown 원본' if self._editing_source else 'Markdown'}"
                canvas.put(height - 1, 1, status, end - 2, ink="muted")
            else:
                control(2 if framed_menu else 1, height - 1, min(25, width - 2), 1, EditorAction.EXIT, "편집기 닫기", bounds=True)
        if body and inline is None:
            history_warning = self._history_warning() if layout.advice is None else ""
            status_message = (history_warning_lines(history_warning, max(1, text_stop - center))[0]
                              if history_warning else state.message)
            if status_message:
                canvas.put(height - (3 if layout.wide else 2), center, clean(status_message), text_stop - center,
                           ink="warning" if history_warning else "muted", surface="surface")
        if (divider := layout.divider) is not None:
            self._paint_advice_divider(canvas, layout, divider)

        if (compact_docs or compact_advice) and framed_menu:
            # In the focused 12-row panels, the title is part of the upper edge.
            # The outer two columns are separate from all button hit rectangles.
            canvas.put(2, 0, "┌─", ink="edge")
            canvas.put(2, width - 2, "─┐", ink="edge")
            canvas.put(height - 1, 0, "└─", ink="edge")
            canvas.put(height - 1, width - 2, "─┘", ink="edge")
            if inline is None and (compact_docs or self._can_review):
                canvas.put(height - 1, 0, "└" + "─" * (width - 2) + "┘", ink="edge")
        if menu is not None:
            box, menu_rows = menu
            # Clear underlying wide glyphs even where only one half meets the popup.
            canvas.fill(box.left, box.top, box.width, box.height, "surface")
            footer_rows = 1 if active_menu == _ADVICE_POSITION_MENU else 2
            for index, line in enumerate(menu_rows):
                row = box.top + index
                canvas.put(row, box.left, line, box.width, ink="muted")
                if 0 < index < box.height - footer_rows:
                    focused = line.startswith("│ >")
                    ink = "accent" if focused else "ink"
                    surface = "accentSoft" if focused else "surface"
                    content = line[1:-1]
                    canvas.put(row, box.left + 1, content, ink=ink, surface=surface, bold=focused)
                    if content.rstrip().endswith(">"):
                        label, _, cap = content.rpartition("<")
                        canvas.put(row, box.left + 1 + _cells(label), "<" + cap, ink=ink, surface=surface)

        return canvas, bindings, shifted if self._control is None and not self._documents_open else None

    def _paint_advice_position(
        self, canvas: EditorCanvas, bounds: AdviceBounds, dock: _AdviceDock, inline: bool, active_menu: str | None,
    ) -> None:
        row = bounds.top + int(inline and not bounds.bottom)
        column = bounds.left + bounds.position_column
        identity = EditorAction.ADVICE_POSITION.value
        active = self._mark(identity) or active_menu == _ADVICE_POSITION_MENU
        canvas.put(row, column, f"[{_ADVICE_DOCK_GLYPHS[dock]}▾]", 4, ink="ink",
                   surface="accentSoft" if active else "side", bold=True)
        canvas.hit(row, column, 4, identity)

    def _paint_advice_divider(
        self, canvas: EditorCanvas, layout: _EditorLayout, divider: tuple[int, int, int, int],
    ) -> None:
        x, y, width, height = divider
        active = self._keyboard_resize is not None or self._advice_drag is not None
        grip = "accent" if active else "ink"
        if layout.bottom:
            canvas.put(y, x, "─" * width, ink="edge")
            canvas.put(y, x - 1, "├", ink="edge")
            canvas.put(y, x + width, "┤", ink="edge")
            canvas.put(y, x + width // 2 - 1, "═══", ink=grip)
            canvas.hit(y, x, width, _ADVICE_DIVIDER)
        else:
            for row in range(y, y + height):
                marked = abs(row - (y + height // 2)) <= 1
                canvas.put(row, x, "┃" if marked else "│", ink=grip if marked else "edge")
                canvas.hit(row, x, 1, _ADVICE_DIVIDER)
        if self._keyboard_resize is not None:
            status = canvas.height - 2
            axes = "↑/↓ 높이" if layout.bottom else "←/→ 너비"
            canvas.fill(0, status, canvas.width, 1, "accentSoft")
            canvas.put(status, 1, f"에이전트 크기 조절  {axes}   Enter 완료   Esc 취소",
                       ink="accent", surface="accentSoft")

    def _mark(self, identity: str) -> str:
        if self._pressed and self._pressed[0] == identity:
            return "!"
        if self._hover == identity:
            return "+"
        return ">" if self._control == identity else ""

    def present_editor_frame(
        self, frame: str, *, size: tuple[int, int], cursor: tuple[int, int] | None, cache: bool = True,
    ) -> bool:
        physical = self._host.terminal_size()
        layout = self._layout(physical)
        if layout.pane_size != size:
            return False
        if physical != self._size:
            self._reset_pointer()
            self._size, self._hits = None, {}
        canvas, bindings, shifted = self._paint_layout(frame, layout, cursor=cursor)
        if not self._present_canvas(canvas, physical, shifted):
            return False
        self._size, self._hits, self._bindings = physical, canvas.hits, bindings
        if cache:
            self._frame = frame, size, cursor
            self._draft_repaint = False
        return True

    def _present_canvas(
        self, canvas: EditorCanvas, physical: tuple[int, int], cursor: tuple[int, int] | None,
        *, retain: bool = True,
    ) -> bool:
        painted = canvas.render()
        native = getattr(self._host, "present_editor_frame", None)
        if callable(native):
            if not native(painted, size=physical, cursor=cursor):
                return False
        else:
            self._host.present(painted)
            if self._host.terminal_size() != physical:
                return False
        if retain:
            self._retained.remember(partial(_editor_wait_paint, canvas))
        return True

    def wait(self, title: str, detail: str, operation: Callable[[], _WaitResult]) -> _WaitResult:
        self._reset_pointer()
        self._advice_hits.clear()
        return run_writing_wait_on_host(self._host, self._theme, title, detail, operation, retained=self._retained)

    def file_command(
        self, requests: WritingCommandRequests, snapshot: WritingCommandRequestSnapshot,
    ) -> AdvisoryCommandOutcome:
        self._reset_pointer()
        self._advice_hits.clear()
        return run_file_command_on_host(self._host, self._theme, requests, snapshot)

    def read_event(self) -> str | None:
        event = self._host.read_event()
        if event == "idle":
            outline = self._outline_status()
            status = (
                request_fingerprint(self._requests(), reduced_motion=self._reduced_motion),
                outline, int(monotonic() * 5) if outline and not self._reduced_motion else None,
            )
            if status != self._last_status:
                old = self._last_status
                self._last_status = status
                if old is not None or status != ((None,), None, None):
                    self._restore_editor_frame()
        physical = self._host.terminal_size()
        is_pointer = event is not None and event.startswith("pointer\t")
        stale = physical != self._size
        if stale:
            self._reset_pointer()
            if self._frame is not None and (is_pointer or event in _FOCUS_STEPS or event == "idle"):
                frame, size, cursor = self._frame
                if self.terminal_size() == size:
                    self.present_editor_frame(frame, size=size, cursor=cursor)
                return "idle"
        if not stale or self._keyboard_resize is not None:
            resized = self._read_resize(event, self._layout(physical), self._hits)
            if resized is not None:
                if resized:
                    self._restore_editor_frame()
                return "key\tunknown" if resized else "idle"
        selected = None if stale else self._bindings.resolve(event, allow_text=False)
        if selected is not None:
            self._pressed = None
        elif is_pointer:
            selected = self._click(event)
            if selected is None:
                return "idle"
        elif event == "key\tshift_tab" and self._control is None:
            selected = EditorAction.BROWSE
        elif self._control is not None and event in _FOCUS_STEPS:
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
        if selected and self._is_document_control(selected):
            chosen = self._document_control(selected)
            if chosen is not None:
                self.action = chosen
                return None
            return "idle"
        layout = self._layout(physical)
        action = EditorAction(selected) if selected else _COMMAND_KEYS.get(event)
        if not layout.wide and self._compact_advice and event == "key\tescape":
            action = EditorAction.ADVICE
        if self._requests() and event in ("key\tpage_up", "key\tpage_down") and (
            self._compact_advice or self._control in (EditorAction.REQUEST_EARLIER.value, EditorAction.REQUEST_LATER.value)
        ):
            action = EditorAction.REQUEST_EARLIER if event == "key\tpage_up" else EditorAction.REQUEST_LATER
        elif not layout.wide and self._compact_advice and action is None and event not in (None, "key\teof"):
            if event in _FOCUS_STEPS:
                self._move_focus(event)
            return "idle"
        elif event == "key\tpage_down" and not layout.wide:
            action = EditorAction.TOOLS
        if action is None:
            if self._outline_status() is not None and event not in (None, "idle", "key\teof"):
                return "idle"
            if self._control is not None and event not in (None, "key\teof"):
                return "idle"
            if self._observe_edit is not None:
                self._observe_edit(event)
            return event
        if action in (EditorAction.REQUEST_EARLIER, EditorAction.REQUEST_LATER):
            self._request_scroll = max(0, self._request_scroll + (4 if action is EditorAction.REQUEST_EARLIER else -4))
            self._restore_editor_frame()
            return "idle"
        if self._outline_status() is not None and action in (EditorAction.SAVE, EditorAction.EDIT, EditorAction.SOURCE):
            return "idle"
        if action is EditorAction.REVIEW and not self._can_review:
            return "idle"
        if action is EditorAction.ADVICE:
            self._set_advice_visible(not (layout.advice is not None if layout.wide else self._compact_advice))
            self._restore_editor_frame()
            return "key\tunknown"
        if action is EditorAction.SAVE and not any(
            identity == EditorAction.SAVE.value for row in self._hits.values() for _, _, identity in row
        ):
            return "idle"
        if action in _NAVIGATION_ACTIONS and not self._navigation:
            return "idle"
        if action is EditorAction.BROWSE or action in _EDITOR_MENUS:
            self._reset_pointer()
            action = self._navigate(action)
            if self.deferred_action is not None:
                self.action = self.deferred_action
                return None
            if action is None:
                self._restore_editor_frame()
                return "idle"
        if action in (EditorAction.ADVICE_POSITION, EditorAction.RESIZE_ADVICE):
            if action is EditorAction.ADVICE_POSITION:
                self._choose_advice_position(layout)
            else:
                self._start_advice_resize()
            self._restore_editor_frame()
            return "key\tunknown"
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
        self._shown_advice = None
        if self.deferred_action is None:
            self._restore_editor_frame()

    def _set_advice_visible(self, visible: bool) -> None:
        self._reset_pointer()
        # Opening the wide rail leaves the writer's compact view unchanged.
        if not visible or not self._layout(self._host.terminal_size()).wide:
            self._compact_advice = visible
        if self._advice_open == visible and (not visible or not self._focused):
            return
        self._advice_open = visible
        if visible:
            self._focused = False
        if self._on_advice_visibility is not None:
            self._on_advice_visibility(visible)

    def cache_advice(self, advice: Advice | None) -> None:
        self._advice = advice

    def advice_context(self) -> tuple[str, str]:
        return self._provider_info(self._state.specialist)[1], self._advice.text if self._advice else ""

    def advice_provider(self) -> str:
        return self._provider_info(self._state.specialist)[0]

    @staticmethod
    def _compact_advice_bounds(size: tuple[int, int]) -> AdviceBounds:
        columns, rows = size
        return AdviceBounds(2, 2, max(1, columns - 5), max(1, rows - 2), compact=True)

    def advice_bounds(self) -> AdviceBounds:
        layout = self._layout(self._host.terminal_size())
        return layout.advice or self._compact_advice_bounds(layout.physical)

    def _choose_advice_position(self, layout: _EditorLayout) -> None:
        bounds = layout.advice
        if bounds is None or self._host.terminal_size() != layout.physical:
            return
        self._reset_pointer()
        row = bounds.top + int(self._inline_menu and not bounds.bottom)
        left = bounds.left + max(0, bounds.position_column - 8)
        positions = tuple(_AdviceDock)
        current = positions.index(layout.dock)
        choice = read_dropdown(
            self._host, _ADVICE_POSITION_MENU, [(status_label(dock.value), True, None) for dock in positions],
            self.present_menu, current=current, initial=current, anchor=(left, row + 1),
        )
        if isinstance(choice, int) and self._host.terminal_size() == layout.physical:
            self._placement.dock = positions[choice]

    def _start_advice_resize(self) -> None:
        if self._layout(self._host.terminal_size()).advice is not None:
            self._keyboard_resize = self._placement.extent
            self._reset_pointer()

    def _resize_extent(self, layout: _EditorLayout, extent: int) -> None:
        bounded = self._bounded_extent(layout.physical, extent)
        if bounded != layout.extent:
            self._placement.extent = bounded

    def _read_resize(self, event: str | None, layout: _EditorLayout, hits: _Hits) -> bool | None:
        """Return whether consumed resize input needs a redraw, or None to route it normally."""
        if self._keyboard_resize is not None:
            if event in (None, "key\teof", "key\tinterrupt", "key\tctrl_q"):
                self._placement.extent = self._keyboard_resize
                self._keyboard_resize = None
                return None
            if event in ("key\tescape", "key\tenter") or layout.advice is None:
                if event != "key\tenter" or layout.advice is None:
                    self._placement.extent = self._keyboard_resize
                self._keyboard_resize = None
                return True
            if layout.bottom:
                grow, shrink = "key\tup", "key\tdown"
            elif layout.dock is _AdviceDock.LEFT:
                grow, shrink = "key\tright", "key\tleft"
            else:
                grow, shrink = "key\tleft", "key\tright"
            if event in (grow, shrink):
                self._resize_extent(layout, layout.extent + (1 if event == grow else -1))
                return True
            return False
        if event is None or not event.startswith("pointer\t"):
            if event != "idle":
                self._advice_drag = None
            return None
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            return None
        _, code, x, y, phase = parts
        col, row = int(x), int(y)
        target = self._at(hits, col, row)
        if layout.advice is None:
            self._advice_drag = None
            return None
        coordinate = row if layout.bottom else col
        drag = self._advice_drag
        if drag is not None:
            if drag.screen != layout.physical or (code, phase) not in {("32", "M"), ("0", "m")}:
                self._advice_drag = None
            else:
                offset = coordinate - drag.anchor
                extent = drag.extent + (offset if layout.dock is _AdviceDock.LEFT else -offset)
                self._resize_extent(layout, extent)
                if phase == "m":
                    self._advice_drag = None
            return True
        if target != _ADVICE_DIVIDER:
            return None
        repaint = self._pressed is not None or self._hover is not None
        self._pressed = self._hover = None
        self._pointer_shape("hand2")
        if code == "0" and phase == "M":
            self._advice_drag = _AdviceDrag(layout.physical, coordinate, layout.extent)
            return True
        return repaint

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
        physical = self._host.terminal_size()
        layout = self._layout(physical)
        if (layout.advice or self._compact_advice_bounds(physical)) != bounds:
            return False
        frame, editor_cursor = self._advice_base(layout)
        canvas, _, _ = self._paint_layout(frame, layout, cursor=editor_cursor, inline=panel)
        cursor = None if panel.cursor is None else (bounds.top + panel.cursor[0], bounds.left + panel.cursor[1])
        if not self._present_canvas(canvas, physical, cursor):
            return False
        self._advice_hits = canvas.hits
        self._shown_advice = panel
        return True

    def read_advice_event(self, bounds: AdviceBounds) -> str | None:
        if self.deferred_action is not None:
            return "key\teof"
        if self.advice_bounds() != bounds:
            self._reset_pointer()
            self._advice_hits.clear()
            return "resize"
        event = self._host.read_event()
        if self.advice_bounds() != bounds:
            self._reset_pointer()
            self._advice_hits.clear()
            # A key or text event already read still belongs to this open form.
            if event is not None and (event == "idle" or event.startswith("pointer\t")):
                return "resize"
            return event
        layout = self._layout(self._host.terminal_size())
        resized = self._read_resize(event, layout, self._advice_hits)
        if resized is not None:
            return "resize" if resized else "idle"
        menu = _COMMAND_KEYS.get(event)
        if menu is EditorAction.TOOLS or menu is EditorAction.ADVICE_POSITION:
            if not bounds.compact:
                self._open_inline_menu(menu, layout)
                return "resize"
            return "idle"
        if event is None or not event.startswith("pointer\t"):
            return event
        parts = event.split("\t")
        if len(parts) != 5 or not (parts[2].isdigit() and parts[3].isdigit()):
            return "key\tunknown"
        absolute_x, absolute_y = int(parts[2]), int(parts[3])
        target = self._at(self._advice_hits, absolute_x, absolute_y)
        if not bounds.compact and target in (EditorAction.TOOLS.value, EditorAction.ADVICE_POSITION.value):
            if self._shown_advice is not None:
                self._shown_advice.pressed = None
            if parts[1] == "0" and parts[4] == "M":
                self._pressed = (target, layout.physical)
            elif parts[1] == "0" and parts[4] == "m" and self._pressed == (target, layout.physical):
                self._open_inline_menu(EditorAction(target), layout)
                return "resize"
            else:
                self._pressed = None
            self._pointer_shape("hand2")
            return "idle"
        self._pressed = None
        if parts[1] in {"32", "33", "34", "35"}:
            self._pointer_shape("xterm" if target in {_DRAFT, "field"} else "hand2" if target else "")
        parts[2:4] = str(absolute_x - bounds.left), str(absolute_y - bounds.top)
        if int(parts[2]) < 1 or int(parts[3]) < 1:
            parts[2:4] = "0", "0"
        return "\t".join(parts)

    def _open_inline_menu(self, menu: EditorAction, layout: _EditorLayout) -> None:
        self._reset_pointer()
        self._inline_menu = True
        try:
            if menu is EditorAction.ADVICE_POSITION:
                self._choose_advice_position(layout)
            elif self._navigate(EditorAction.TOOLS) is EditorAction.RESIZE_ADVICE:
                self._start_advice_resize()
        finally:
            self._inline_menu = False

    def suspend_advice(self) -> str | None:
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
            elif event == "key\tshift_tab" and self._control is None:
                selected = EditorAction.BROWSE
            elif self._control is not None and event in _FOCUS_STEPS:
                self._move_focus(event)
                continue
            elif self._control is not None and event == "key\tenter":
                selected = self._control
            self._pressed = None
            if selected == _DRAFT or event == "key\tescape":
                self._control = None
                continue
            if selected and self._is_document_control(selected):
                self._apply_suspended_action(self._document_control(selected))
                continue
            action = EditorAction(selected) if selected else _COMMAND_KEYS.get(event)
            if action is EditorAction.ADVICE:
                self._set_advice_visible(True)
                return "resize"
            if action is EditorAction.BROWSE or action in _EDITOR_MENUS:
                try:
                    action = self._navigate(action)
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
                if self._outline_status() is not None:
                    continue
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

    def present_menu(
        self, physical: tuple[int, int], box: MenuBounds, rows: list[str], active: str,
    ) -> bool:
        if self._frame is None or physical != self._host.terminal_size():
            return False
        layout = self._layout(physical)
        frame, _ = self._advice_base(layout)
        inline = self._shown_advice if self._inline_menu else None
        if inline is not None and inline.bounds != layout.advice:
            # A menu can outlive the form's last physical frame during a window resize.
            # Keep the form state in its existing event loop and paint it on return.
            inline = None
        canvas, _, _ = self._paint_layout(
            frame, layout, cursor=None, menu=(box, rows), inline=inline, active_menu=active,
        )
        # A menu can close directly into an operation on the retained editor.
        return self._present_canvas(canvas, physical, None, retain=False)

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
            if identity != _ADVICE_DIVIDER
        ))
        if controls:
            # Shift+Tab leaves the draft; regular Tab remains indentation in it.
            current = self._control or _DRAFT
            index = controls.index(current) if current in controls else 0
            control = controls[(index + _FOCUS_STEPS[event]) % len(controls)]
            self._focus(None if control == _DRAFT else control)

    @staticmethod
    def _at(hits: _Hits, column: int, row: int) -> str | None:
        return next((name for x, end, name in hits.get(row, ()) if x <= column < end), None)

    def _pointer_shape(self, name: str) -> None:
        set_shape = getattr(self._host, "set_pointer_shape", None)
        if callable(set_shape):
            set_shape(name)

    def _reset_pointer(self) -> None:
        self._pressed = None
        self._hover = None
        self._advice_drag = None
        self._pointer_shape("")

    def _click(self, event: str) -> str | None:
        fields = event.split("\t")
        if len(fields) != 5 or not fields[2].isdigit() or not fields[3].isdigit():
            self._reset_pointer()
            return None
        code, col, row, phase = fields[1], int(fields[2]), int(fields[3]), fields[4]
        target = self._at(self._hits, col, row)
        previous = self._hover, self._pressed
        chosen = None
        if code in {"64", "65"}:
            self._pressed = None
            area = self._documents.scroll_area
            layout = self._layout(self._host.terminal_size())
            advice = layout.advice or (self._compact_advice_bounds(layout.physical) if self._compact_advice else None)
            if advice and self._requests() and advice.left <= col - 1 < advice.left + advice.width and advice.top <= row - 1 < advice.top + advice.height:
                self._request_scroll = max(0, self._request_scroll + (4 if code == "64" else -4))
                self._restore_editor_frame()
                return None
            visible = self._documents_open or layout.left
            if phase == "M" and area and visible and area[0] <= col - 1 <= area[2] and area[1] <= row - 1 < area[3]:
                self._documents.page(-1 if code == "64" else 1, compact=not self._layout(self._host.terminal_size()).wide,
                                     wheel=True)
                self._hover = None
                self._restore_editor_frame()
            return None
        if code in {"32", "33", "34", "35"} and phase == "M":
            self._hover = target
            if self._pressed and (code != "32" or target != self._pressed[0]):
                self._pressed = None
        elif code == "0" and phase == "M":
            self._hover = target
            self._pressed = (target, self._size) if target is not None else None
        elif code == "0" and phase == "m":
            if target is not None and self._pressed == (target, self._size):
                chosen = target
            self._pressed, self._hover = None, target
        else:
            self._pressed = None
        self._pointer_shape("xterm" if target == _DRAFT else "hand2" if target else "")
        if (self._hover, self._pressed) != previous and self._frame is not None:
            self._restore_editor_frame()
        return chosen

    @staticmethod
    def _is_document_control(target: str) -> bool:
        return target.startswith(("open:", "documents-"))

    def _document_control(self, target: str) -> DocumentSelection | None:
        doc = self._documents.by_target.get(target)
        if doc is not None:
            if doc.path == self._state.document.path:
                return None
            return DocumentSelection(doc.mode, doc.path if doc.mode == "manuscript" else None)
        if target in {"documents-prev", "documents-next"}:
            self._documents.page(1 if target == "documents-next" else -1,
                                 compact=not self._layout(self._host.terminal_size()).wide)
            self._reset_pointer()
            self._restore_editor_frame()
        return None

    def _navigate(self, action: EditorAction) -> EditorAction | DocumentSelection | None:
        if action is EditorAction.BROWSE:
            result = self.choose_document()
            if not isinstance(result, EditorAction) or result not in _EDITOR_MENUS:
                return result
            action = result
        return self._select_menu(self, action)

    def choose_document(self) -> EditorAction | DocumentSelection | None:
        if not self._documents.documents:
            return None
        self._documents_open = True
        self._reset_pointer()
        self._control = None
        previous = self._documents.start, self._documents.compact_first, self._documents.focus
        self._documents.focus = next(
            (i for i, doc in enumerate(self._documents.documents) if doc.path == self._state.document.path), 0,
        )
        compact = not self._layout(self._host.terminal_size()).wide
        if compact and not self.documents_visited and self._documents.focus == len(self._documents.core):
            self._documents.focus = 0
        self.documents_visited = True
        self._documents.locate(compact=compact)
        try:
            while True:
                size = self._host.terminal_size()
                compact = not self._layout(size).wide
                self._restore_editor_frame()
                event = self._host.read_event()
                if size != self._host.terminal_size():
                    self._reset_pointer()
                    if event == "idle" or (event is not None and event.startswith("pointer\t")):
                        continue
                if event in _STOP:
                    return None
                menu = _COMMAND_KEYS.get(event)
                if menu in _EDITOR_MENUS:
                    return menu
                kind, _, key = event.partition("\t")
                if kind == "pointer":
                    target = self._click(event)
                elif kind == "text":
                    target = self._documents.visible_keys.get(key.upper())
                elif key in {"up", "down", "tab", "shift_tab", "home", "end"}:
                    self._documents.move(key, compact=compact)
                    self._reset_pointer()
                    continue
                elif key in {"page_up", "page_down"}:
                    target = "documents-prev" if key == "page_up" else "documents-next"
                elif key == "enter":
                    target = self._documents.documents[self._documents.focus].target
                elif key == "f7":
                    target = EditorAction.ADVICE
                else:
                    continue
                if target == EditorAction.ADVICE:
                    self._set_advice_visible(not (self._compact_advice if compact else self._layout(size).right))
                    if compact:
                        return None
                    continue
                if target in {"documents-back", EditorAction.BROWSE, _DRAFT}:
                    return None
                if target is not None and not self._is_document_control(target):
                    return EditorAction(target)
                if target is not None:
                    selected = self._document_control(target)
                    if selected or target.startswith("open:"):
                        return selected
        finally:
            self._documents.start, self._documents.compact_first, self._documents.focus = previous
            self._documents_open = False
            self._reset_pointer()

    def close_view(self) -> None:
        self._host.close_view()


class WritingEditorView:
    """Run one editor borrow at a time, plus short-lived menus and pagers."""

    def __init__(
        self, terminal: InteractiveTerminal, theme: MenuTheme, *, can_commit: bool,
        navigation: bool = False, workspace: str = "", session: str = "",
        retained: WritingWaitScreen | None = None,
    ) -> None:
        self._terminal_session = terminal
        self._retained = retained if retained is not None else WritingWaitScreen(workspace)
        self._inline_chrome: _EditorChrome | None = None
        self._terminal = InteractiveExternalViewer(terminal)
        self._picker = InteractiveChoiceMenu(terminal)
        self._prompt = InteractivePromptInput(terminal)
        self._theme = theme
        self._can_commit = can_commit
        self._navigation = navigation
        self._workspace = sanitize_terminal_text(workspace).replace("\n", " ")
        self._session = session
        self._inline: InlineAdvice | None = None
        self._provider_status = "미확인"
        self._provider_statuses: dict[str, str] = {}
        self._advice_provider_resolver: Callable[[str], str | None] | None = None
        self._advice_auth_specialist: str | None = None
        self._documents_visited = False
        self._advice_placement = _AdvicePlacement()

    def set_provider_status(self, label: str) -> None:
        self._provider_status = clean(label)

    def set_advice_provider_status(self, provider: str, label: str) -> None:
        if provider in ("codex", "antigravity"):
            self._provider_statuses[provider] = clean(label)

    def set_advice_provider_resolver(self, resolver: Callable[[str], str | None] | None) -> None:
        self._advice_provider_resolver = resolver

    def advice_provider_for(self, agent: str | None) -> str | None:
        if agent is None or self._advice_provider_resolver is None:
            return None
        try:
            provider = self._advice_provider_resolver(agent)
        except (OSError, RuntimeError, ValueError):
            return None
        return provider if provider in ("codex", "antigravity") else None

    def _advice_provider_info(self, agent: str | None) -> tuple[str, str]:
        if self._advice_provider_resolver is None:
            return "Codex", self._provider_status
        provider = self.advice_provider_for(agent)
        if provider is None:
            return "미확인", "미확인"
        return ("Codex" if provider == "codex" else "AGY", self._provider_statuses.get(provider, "미확인"))

    @property
    def advice_auth_specialist(self) -> str | None:
        """Identify the specialist whose existing authentication action is open."""
        return self._advice_auth_specialist

    def set_advice_auth_specialist(self, agent: str | None) -> None:
        self._advice_auth_specialist = agent

    def set_theme(self, theme: MenuTheme) -> None:
        self._theme = theme

    def edit(
        self, run: Callable[[EditorTerminal], None], *, state: EditorSession, focused: bool,
        advice_open: bool = True, manuscripts: tuple[str, ...] | Callable[[], tuple[str, ...]] = (),
        observe_edit: Callable[[str | None], None] | None = None,
        editing_source: bool = False, can_manage_files: bool | Callable[[], bool] = False,
        run_advice: Callable[[EditorAction], Advice | None] | None = None,
        reference_summary: Callable[[], str] | None = None,
        on_advice_visibility: Callable[[bool], None] | None = None,
        has_conversations: bool = False,
        history_warning: Callable[[], str] | None = None,
        authorize_suspended_close: Callable[[], bool] | None = None,
        dirty_paths: frozenset[str] = frozenset(),
        has_outline_help: bool = False,
        requests: Callable[[], tuple[AdviceRequestSnapshot, ...]] | None = None,
        outline_status: Callable[[], tuple[str, int, bool, str | None, str] | None] | None = None,
    ) -> EditorAction | DocumentSelection | None:
        action = None

        def visit(host: EditorTerminal) -> None:
            nonlocal action
            if callable(manuscripts):
                paths = run_writing_wait_on_host(
                    host, self._theme, "문서 불러오는 중…", self._session, manuscripts, retained=self._retained,
                )
            else:
                paths = manuscripts
            set_caret = getattr(host, "set_editor_caret", None)
            if callable(set_caret):
                set_caret(_EDITOR_CARET_COLORS[self._theme])
            def select_menu(chrome: _EditorChrome, menu: EditorAction) -> EditorAction | DocumentSelection | None:
                name = MENU_NAMES[_EDITOR_MENUS.index(menu)]
                manuscript_list = False
                initial = None
                while True:
                    base_tools_count = None
                    if chrome._inline_menu and name != "Tools":
                        return None
                    if name == "Documents":
                        modes = state.modes
                        documents = paths if manuscript_list else tuple(mode.label for mode in modes)
                        identities = paths if manuscript_list else tuple(mode.value for mode in modes)
                        current_value = state.document.path if manuscript_list else state.document.mode
                        current = identities.index(current_value) if current_value in identities else None
                        choices = [(label, True, None) for label in documents]
                    else:
                        _, actions = self._action_choices(
                            _MENU_ACTIONS[name], focused=focused, can_review=state.revision is not None,
                            has_advice=False, advice_open=advice_open,
                            can_manage_files=can_manage_files() if callable(can_manage_files)
                            else can_manage_files and not state.dirty,
                        )
                        current = None
                        if name == "Tools":
                            if has_outline_help:
                                actions.append((EditorAction.OUTLINE_HELP, "전체 개요 작성", True))
                            base_tools_count = len(actions)
                            if chrome._inline_menu:
                                actions = [(action, label, False) for action, label, _ in actions]
                            actions.append((EditorAction.RESIZE_ADVICE, "에이전트 크기 조절",
                                            chrome._advice_open and not chrome._focused))
                        choices = _menu_buttons(actions)
                    default_index = initial if initial is not None else current if name == "Documents" else None

                    def visible_count(size: tuple[int, int]) -> int:
                        if base_tools_count is not None and not chrome._is_wide(size):
                            return base_tools_count
                        return len(choices)

                    result = read_dropdown(
                        host, name, choices, chrome.present_menu, current=current,
                        initial=default_index, submenu=manuscript_list, visible_count=visible_count,
                    )
                    if isinstance(result, str):
                        name, manuscript_list, initial = result, False, None
                        continue
                    if result is None:
                        return None
                    if name == "Documents":
                        if manuscript_list:
                            return DocumentSelection("manuscript", paths[result])
                        mode = modes[result].value
                        if mode != "manuscript" or not paths:
                            return DocumentSelection(mode)
                        manuscript_list, initial = True, None
                        continue
                    selected = actions[result][0]
                    if selected is not EditorAction.ADVICE_TOOLS or run_advice is None:
                        return selected
                    chrome.run_advice(selected)
                    if chrome.deferred_action is not None:
                        return None
                    initial = result

            def run_inline(chrome: _EditorChrome, action: EditorAction) -> None:
                if run_advice is None:
                    return
                def invoke(target: EditorAction) -> None:
                    chrome.cache_advice(run_advice(target))

                inline = InlineAdvice(
                    chrome, lambda: invoke(EditorAction.REFERENCES),
                    reference_summary or (lambda: "선택한 참고 자료 없음"),
                    specialist=lambda: next((item.label for item in state.specialists if item.value == state.specialist), ""),
                    confirm_scope=action is EditorAction.REVIEW, more_context=chrome.advice_context,
                    more_provider=chrome.advice_provider,
                )
                previous, self._inline = self._inline, inline
                previous_chrome, self._inline_chrome = self._inline_chrome, chrome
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
                    while choice := inline.choose("에이전트 메뉴", more, initial=selected):
                        invoke(EditorAction(choice))
                        selected = choice
                finally:
                    self._inline = previous
                    self._inline_chrome = previous_chrome

            chrome = _EditorChrome(
                host, self._theme, state, focused=focused,
                advice_open=advice_open, manuscripts=paths, navigation=self._navigation,
                workspace=self._workspace, session=self._session, placement=self._advice_placement,
                retained=self._retained,
                observe_edit=observe_edit, editing_source=editing_source, select_menu=select_menu,
                run_advice=run_inline if run_advice is not None else None, on_advice_visibility=on_advice_visibility,
                authorize_suspended_close=authorize_suspended_close,
                dirty_paths=dirty_paths, reference_summary=reference_summary, provider_status=lambda: self._provider_status,
                provider_info=self._advice_provider_info,
                documents_visited=self._documents_visited, history_warning=history_warning,
                requests=requests, outline_status=outline_status,
            )
            try:
                run(chrome)
            finally:
                self._documents_visited = chrome.documents_visited
                if observe_edit is not None:
                    observe_edit(None)
            action = chrome.action

        self._terminal.open(visit, editor_keys=True, pointer_events=True, pointer_motion=True)
        return action


    def outline_help(self, screen: OutlineTerminalSession) -> str | None:
        """Borrow the Terminal for the retained outline presentation."""
        replacement = None

        def visit(host: EditorTerminal) -> None:
            nonlocal replacement
            set_caret = getattr(host, "set_editor_caret", None)
            if callable(set_caret):
                set_caret(_EDITOR_CARET_COLORS[self._theme])
            replacement = screen.run(host, self._theme)

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return replacement

    def request_timeline(
        self, requests: Callable[[], tuple[AdviceRequestSnapshot, ...]], specialist: str, *, saved_history: str | AdviceTranscript = "",
    ) -> str | None:
        if self._inline is None:
            return None
        return self._inline.request_timeline(
            requests, specialist, saved_history=saved_history,
            reduced_motion=self._inline_chrome._reduced_motion if self._inline_chrome is not None else False,
        )

    def choose(
        self, title: str, options: Iterable[tuple[str, str]], *,
        selected: str | None = None, highlighted: str | None = None, toggle: bool = False,
        disabled: frozenset[str] = frozenset(), pointer_pages: bool = False, note: str = "",
        shortcuts: dict[str, str] | None = None,
        secondary: dict[str, str] | None = None, compact_labels: dict[str, str] | None = None,
        history_warning: str = "", response_metadata: ResponseMetadata | None = None,
    ) -> str | None:
        if self._inline is not None:
            return self._inline.choose(
                title, tuple(options), initial=highlighted or selected, disabled=disabled, note=note, keys=shortcuts,
                secondary=secondary, compact_labels=compact_labels, history_warning=history_warning,
                response_metadata=response_metadata,
            )
        if history_warning or response_metadata is not None:
            self.page(title, (note, response_metadata) if response_metadata is not None else note,
                      history_warning=history_warning)
        display_options = tuple((identity, f"{label} · {secondary[identity]}" if secondary and identity in secondary else label)
                                for identity, label in options)
        choices = tuple(Choice(identity, label, enabled=identity not in disabled) for identity, label in display_options)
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
                title = "원고 작업"
                actions = (EditorAction.NEW,)
                if can_manage_files:
                    actions += (EditorAction.RENAME, EditorAction.DELETE)
                actions += (EditorAction.COMMIT, EditorAction.PAUSE, EditorAction.EXIT, EditorAction.QUIT)
            case EditorAction.ADVICE_TOOLS:
                title = "편집기 · 에이전트"
                actions = (
                    EditorAction.SPECIALIST, EditorAction.ASK, EditorAction.REVIEW,
                    EditorAction.REFERENCES, EditorAction.AUTH, EditorAction.HISTORY, EditorAction.ADVICE,
                )
                if has_conversations:
                    actions += (EditorAction.CONVERSATIONS,)
            case _:
                title = "편집기 · 도구"
                actions = (
                    EditorAction.SOURCE, EditorAction.PREVIEW, EditorAction.FOCUS, EditorAction.EDIT,
                    EditorAction.ADVICE_TOOLS, EditorAction.HELP, EditorAction.SETTINGS,
                    EditorAction.SESSIONS,
                )
        options = [
            (action, (
                ("에이전트 숨기기" if advice_open and not focused else "에이전트 표시")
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
        submit: str = "계속", references: bool = False, secret: bool = False,
    ) -> str | None:
        if self._inline is not None:
            return self._inline.prompt(label, default=default, field=field, submit=submit, references=references,
                                       **({"secret": True} if secret else {}))
        if secret:
            return None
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
            choices = (("done", "완료"), *((identity, ("[x] " if identity in marked else "[ ] ") + label)
                                            for identity, label in options))
            focus = self.choose("참고 자료", choices, highlighted=focus, toggle=True)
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
        line_count: int | None = None, source_label: str | None = None,
    ) -> tuple[int | None, int | None] | None:
        if self._inline is None:
            return None
        return self._inline.review_scope(
            path, revision, references=references, validate_range=validate_range, line_count=line_count,
            source_label=source_label,
        )

    def review_comparison(self, path: str, prior: str | None, current: str, confirm: str = "저장본 검토") -> bool:
        if self._inline is not None:
            return self._inline.review_comparison(path, prior, current, confirm)
        lines = "\n".join(line for line in (path, prior, current) if line is not None)
        return self.page("저장된 버전 검토", lines, confirm=confirm)

    def progress(self, title: str, detail: str = "") -> bool:
        if self._inline is None:
            return False
        self._inline.progress(title, detail)
        return True

    def wait(self, title: str, detail: str, operation: Callable[[], _WaitResult]) -> _WaitResult:
        """Present progress during a command and return before any following prompt."""
        if self._inline_chrome is not None:
            return self._inline_chrome.wait(title, detail, operation)
        return run_writing_wait(
            self._terminal_session, self._theme, title, detail, operation, retained=self._retained,
        )

    def file_command(
        self, requests: WritingCommandRequests, snapshot: WritingCommandRequestSnapshot,
    ) -> AdvisoryCommandOutcome:
        """Present one file request on the current borrow, including initial open."""
        if self._inline_chrome is not None:
            return self._inline_chrome.file_command(requests, snapshot)
        return run_file_command(self._terminal_session, self._theme, requests, snapshot)

    def new_conversation(
        self, specialists: tuple[tuple[str, str], ...], selected: str | None,
    ) -> tuple[str, str] | None:
        if self._inline is not None:
            return self._inline.new_conversation(specialists, selected)
        title = self.prompt("대화 제목")
        if title is None:
            return None
        specialist = self.choose("전문가", specialists, selected=selected)
        return (title, specialist) if specialist is not None else None

    def conversation(
        self,
        listing: tuple[tuple[str, str, str], ...],
        *,
        selected: str | None,
        open_history: bool,
        title: str,
        specialist: str,
        history: str | AdviceTranscript,
        actions: tuple[tuple[str, str], ...],
        history_warning: str = "",
        saved_turn_warning: str = "",
    ) -> str | None:
        if self._inline is not None:
            if selected is None or not open_history:
                options = (*((identity, name) for identity, name, _ in listing), ("new", "새 대화"))
                return self._inline.choose("대화", options, initial=selected, history_warning=history_warning)
            options = (*actions, ("history", "저장된 대화"), ("list", "대화"))
            while choice := self._inline.choose(title, options, note=specialist, history_warning=history_warning):
                if choice != "history":
                    return choice
                self._inline.page("저장된 대화", history, history_warning=saved_turn_warning)
            return None
        choice = None

        def visit(host: EditorTerminal) -> None:
            nonlocal choice
            choice = _read_conversations(host, self._theme, listing, selected, open_history, title,
                                         specialist, history, actions, history_warning=history_warning)

        self._terminal.open(visit, editor_keys=True, pointer_events=True)
        return choice

    def page(self, title: str, text: str | AdviceTranscript, *, confirm: str | None = None, references: bool = False,
             history_warning: str = "") -> bool:
        if self._inline is not None:
            return self._inline.page(title, text, confirm, references=references, history_warning=history_warning)
        approved = False

        def visit(host: EditorTerminal) -> None:
            nonlocal approved
            approved = _read_page(host, title, text, self._theme, confirm, history_warning=history_warning)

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
    history: str | AdviceTranscript,
    actions: tuple[tuple[str, str], ...],
    *, history_warning: str = "",
) -> str | None:
    ids = tuple(item[0] for item in listing)
    labels = {identity: (sanitize_terminal_text(name).replace("\n", " "), agent) for identity, name, agent in listing}
    title = sanitize_terminal_text(title).replace("\n", " ")
    focus = ""
    pressed = None
    first: int | None = None
    old_size = None
    transcript: list[str | ResponseFooterRow] = []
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
            span_width = max(1, right_width)
            transcript = (_wrap(sanitize_terminal_text(history), span_width) if isinstance(history, str)
                          else advice_text_rows(history, span_width))
            old_size = size
        warnings = history_warning_lines(history_warning, width, max_rows=2 if height >= 24 else 1)
        body_height = max(1, height - 3 - len(warnings))
        hits: _Hits = {}
        left_rows: list[tuple[str | ResponseFooterRow, bool]] = [("", False)] * body_height
        right_rows: list[tuple[str | ResponseFooterRow, bool]] = [("", False)] * body_height

        def put(
            row: int, column: int, text: str | ResponseFooterRow, span: int, target: str | None = None,
            *, focused: bool = False,
        ) -> None:
            if not 0 <= row < body_height or span <= 0:
                return
            panel = right_rows if column or not show_listing else left_rows
            if isinstance(text, ResponseFooterRow):
                panel[row] = text, False
                return
            text = _clip(text, span)
            count = _cells(text)
            panel[row] = text, focused
            if target is not None and text:
                hits.setdefault(row + 2 + len(warnings), []).append((column + 1, column + count + 1, target))

        def button(
            row: int, column: int, label: str, span: int, target: str, *, show_focus: bool = True,
        ) -> None:
            focused = target == focus and show_focus
            key = " <Enter>" if focused else ""
            prefix = "> " if focused else "  "
            put(row, column, f"{prefix}[{label}]{key}", span, target, focused=focused)

        if show_listing:
            put(0, 0, "대화", left_width)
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
                button(new_row, 0, "대화 열기", left_width, target, show_focus=target == selected)
                new_row += 1
            button(new_row, 0, "새 대화", left_width, "new")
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
        header = "에이전트 / 대화" if show_listing else title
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
        footer_options = [("back", ("> " if focus == "back" else "") + "[뒤로] <Esc>")]
        if first:
            footer_options.append(("previous", "[이전] <PgUp>"))
        if first is not None and first < last:
            footer_options.append(("next", "[다음] <PgDn>"))
        if show_listing:
            navigation = "[이동] <Up/Down>   [선택] <Enter>" if wide else "[이동] <Up/Down>"
            footer_options.insert(0, ("move", navigation))
        buttons, button_hits = _buttons(footer_options, width)
        footer_start = max(2, height - len(buttons) + 1)
        for row, targets in button_hits.items():
            hits[footer_start + row - 1] = targets
        frame = [
            _themed_rows([_clip(header, width)], width, theme, color),
            *(_warning_row(line, width, theme, color) for line in warnings),
            *rows[:footer_start - 2 - len(warnings)],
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
    row: tuple[str | ResponseFooterRow, bool], width: int, theme: MenuTheme, color: bool, *, sidebar: bool,
) -> str:
    text, focused = row
    if isinstance(text, ResponseFooterRow):
        if not color:
            return _pad(text.text, width)
        surface = ("side" if theme is MenuTheme.DARK else "surface") if sidebar else "paper"
        return _paint_response_footer(text, width, theme, surface)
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
) -> int | None:
    enabled = {index for index, (_, active, _) in enumerate(options) if active}
    back_index = len(options)
    enabled.add(back_index)
    offsets = sorted(enabled)
    focus = offsets[0]
    pressed = None
    previous = None
    while True:
        size = host.terminal_size()
        columns, height = size
        width = max(1, columns - 1)
        top = [_clip(title, width), ""]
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
            if active and length <= width and height >= 5:
                hits[len(top) + len(buttons)] = [(3, length + 1, str(number))]
                bindings.bind(str(number), key)
        back = ("> " if focus == back_index else "  ") + ActionShortcuts.caption("뒤로", "Esc")
        if _cells(back) <= width and height >= 5:
            hits[len(top) + len(buttons) + 1] = [(3, _cells(back) + 1, "back")]
            bindings.bind("back", "Esc")
        previous_choice = max((index for index in offsets if index < start), default=None)
        next_choice = next((index for index in offsets if stop <= index < back_index), None)
        pages = []
        if previous_choice is not None:
            pages.append(("prev", ActionShortcuts.caption("이전", "PgUp")))
        if next_choice is not None:
            pages.append(("next", ActionShortcuts.caption("다음", "PgDn")))
        page_rows, page_hits = _buttons(pages, width)
        footer = _clip("Tab/방향키 초점 · Enter 실행", width)
        if page_rows and height >= 5:
            footer = page_rows[0]
            hits[len(top) + len(buttons) + 2] = page_hits[1]
            for _, _, identity in page_hits[1]:
                bindings.bind(identity, "PgUp" if identity == "prev" else "PgDn")
        frame = [*top, *buttons, _clip(back, width), footer]
        current = size, focus
        if current != previous:
            pressed = None
            host.present(_themed_rows(frame[:height], width, theme, host.color_enabled()))
            previous = current
        event = host.read_event()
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


def _warning_row(line: str, width: int, theme: MenuTheme, color: bool) -> str:
    return theme.style(_pad(line, width), role=SemanticRole.WARNING) if color else line


def _read_page(
    host: EditorTerminal, title: str, text: str | AdviceTranscript, theme: MenuTheme, confirm: str | None,
    *, history_warning: str = "",
) -> bool:
    title = sanitize_terminal_text(title).replace("\n", " ")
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
            rows = _wrap(sanitize_terminal_text(text), width) if isinstance(text, str) else advice_text_rows(text, width)
            first, selected_ignore = 0, False
            pressed = None

        # Reserve rows for the title, recording warning, page status, and buttons.
        warnings = history_warning_lines(history_warning, width, max_rows=2 if height >= 24 else 1)
        page_size = max(1, height - 4 - len(warnings))
        rest = first + page_size < len(rows)
        bindings = ActionShortcuts[str]()
        approve_key = bindings.label()
        approval_visible = (
            confirm is not None and height >= 5 and not rest
            and width >= 2 + _cells(ActionShortcuts.caption(confirm, approve_key))
        )
        back = ActionShortcuts.caption("취소" if confirm else "뒤로", "Esc")
        if approval_visible and not selected_ignore:
            back = "> " + back
        options = [("back", back)]
        if first:
            options.append(("previous", ActionShortcuts.caption("이전", "PgUp")))
        if rest:
            options.append(("next", ActionShortcuts.caption("다음", "PgDn")))
        if approval_visible:
            face = ActionShortcuts.caption(confirm, approve_key)
            options.append(("approve", ("> " if selected_ignore else "") + face))
        buttons, button_hits = _buttons(options, width)
        header = _wrap(title, width)[0]
        count = f"페이지 {first // page_size + 1}/{(len(rows) + page_size - 1) // page_size}"
        if approval_visible:
            count += " · Tab, Enter 또는 클릭"
        elif rest or first:
            count += " · ←/→ 또는 클릭"
        body = rows[first:first + page_size]
        if height < 5 or len(buttons) > 2:
            button_hits = {}
            approval_visible = False
            frame = [header, *body, "터미널 크기 조절 또는 Esc"][:max(1, height - len(warnings))]
        else:
            buttons_at = len(body) + 2 + len(warnings)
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
            host.present("\n".join((_themed_rows(frame[:1], width, theme, color),
                                    *(_warning_row(line, width, theme, color) for line in warnings),
                                    _themed_rows(frame[1:], width, theme, color))))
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
