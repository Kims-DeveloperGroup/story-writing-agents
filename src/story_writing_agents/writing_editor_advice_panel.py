"""Cell geometry shared by the editor's Advice rail and its inline forms."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from time import monotonic

from terminal_text_input import editor_display_width, input_text_units

from .interactive_terminal import sanitize_terminal_text
from .interactive_terminal.action_shortcuts import ActionShortcuts
from .writing_advice_requests import AdviceRequestSnapshot
from .writing_commands import AskSpecialist
from .writing_editor_canvas import EditorCanvas
from .writing_history_presentation import WARNING_LABELS, warning_text
from .writing_response_metadata import ResponseMetadata
from .writing_ui_text import command_message, progress_label, response_metadata_payload, role_label, status_label


def cell_width(text: str) -> int:
    if text.isascii() and text.isprintable():
        return len(text)
    return editor_display_width(text, joined_emoji=False)


def _glyphs(text: str) -> Iterator[tuple[str, int]]:
    if text.isascii():
        yield from ((char, 1) for char in text)
        return
    pending, size = "", 0
    for unit in input_text_units(text):
        glyph = unit.display
        advance = cell_width(glyph)
        joined = cell_width(pending + glyph)
        if pending and (not advance or joined != size + advance):
            pending, size = pending + glyph, joined
        else:
            if pending:
                yield pending, size
            pending, size = glyph, advance
    if pending:
        yield pending, size


def split_cells(text: str, width: int, *, wrap_words: bool = False) -> list[str]:
    """Wrap text at terminal cells without splitting the two columns of a wide glyph."""
    width = max(1, width)
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        used = 0
        for char, size in _glyphs(paragraph):
            if size > width:
                char, size = "?", 1
            if used + size > width:
                if wrap_words and char == " ":
                    lines.append(line.rstrip())
                    line, used = "", 0
                    continue
                if wrap_words and " " in line.rstrip():
                    completed, _, remainder = line.rpartition(" ")
                    lines.append(completed.rstrip())
                    line, used = remainder, cell_width(remainder)
                else:
                    lines.append(line)
                    line, used = "", 0
            line += char
            used += size
        lines.append(line)
    return lines


@dataclass(frozen=True, slots=True)
class ResponseUsageFooter:
    """A usage-only footer for a completed response in the History transcript."""

    metadata: Mapping[str, object]


AdviceTranscript = tuple[str | ResponseMetadata | ResponseUsageFooter, ...]


@dataclass(frozen=True, slots=True)
class ResponseFooterRow:
    """One measured terminal row of semantic footer runs."""

    runs: tuple[tuple[str, str], ...]

    @property
    def text(self) -> str:
        return "".join(text for text, _ in self.runs)

    def paint(self, canvas: EditorCanvas, row: int, col: int = 0) -> None:
        for text, ink in self.runs:
            canvas.put(row, col, text, ink=ink)
            col += cell_width(text)


def response_footer_rows(
    metadata: Mapping[str, object], width: int, *, usage_only: bool = False,
) -> list[ResponseFooterRow]:
    """Align response usage and execution details within the usable terminal cells."""

    def value(name: str) -> str:
        text = metadata.get(name)
        return sanitize_terminal_text(text).replace("\n", " ") if isinstance(text, str) and text else "미확인"

    def aligned(*runs: tuple[str, str]) -> ResponseFooterRow:
        used = sum(cell_width(text) for text, _ in runs)
        return ResponseFooterRow(((" " * (width - used), "muted"), *runs))

    width = max(1, width - 1)
    identity = f"{value('model')}/{value('effort')}"
    duration = value("elapsed")
    execution = f"{identity}  {duration}"
    execution_lines = [execution] if cell_width(execution) <= width else [
        *split_cells(identity, width), *split_cells(duration, width),
    ]
    if not usage_only and "input_tokens" not in metadata and "output_tokens" not in metadata:
        return [aligned((line, "muted")) for line in execution_lines]

    inputs = f"(입력) {value('input_tokens')}"
    outputs = f"-> (출력) {value('output_tokens')}"
    usage = f"{inputs} {outputs}"
    rows = [ResponseFooterRow((("─" * width, "line"),))]
    if not usage_only and cell_width(f"{usage} │ {execution}") <= width:
        rows.append(aligned((usage, "usage"), (" │ ", "line"), (execution, "muted")))
        return rows
    usage_lines = [usage] if cell_width(usage) <= width else [
        *split_cells(inputs, width), *split_cells(outputs, width),
    ]
    if not usage_only:
        rows.extend(aligned((line, "muted")) for line in execution_lines)
    rows.extend(aligned((line, "usage")) for line in usage_lines)
    return rows


def response_footer_lines(metadata: Mapping[str, object], width: int) -> list[str]:
    """Return right-aligned footer copy without the painted divider."""
    return [row.text for row in response_footer_rows(metadata, width) if row.runs[0][1] != "line"]


def advice_text_rows(
    text: str | AdviceTranscript, width: int, *, wrap_words: bool = False,
) -> list[str | ResponseFooterRow]:
    """Wrap a transcript while retaining footer segments for the renderer."""
    blocks = (text,) if isinstance(text, str) else text
    rows: list[str | ResponseFooterRow] = []
    for block in blocks:
        if isinstance(block, str):
            rows.extend(split_cells(sanitize_terminal_text(block), width, wrap_words=wrap_words))
        elif isinstance(block, ResponseUsageFooter):
            rows.extend(response_footer_rows(block.metadata, width, usage_only=True))
        else:
            rows.extend(response_footer_rows(response_metadata_payload(block), width))
    return rows


def history_warning_lines(warning: str, width: int, *, max_rows: int = 1) -> list[str]:
    """Keep both recording warning meanings readable in the narrow Advice surface."""
    if not warning:
        return []
    states = [state for state, label in WARNING_LABELS.items() if label in warning]
    if not states:
        return split_cells("! " + sanitize_terminal_text(warning), width, wrap_words=True)
    full = [line for state in states for line in split_cells(f"! {WARNING_LABELS[state]}", width, wrap_words=True)]
    if len(full) <= max_rows:
        return full
    short = {"unavailable": "이력 사용 불가", "incomplete": "이력 불완전"}
    return [line for state in states for line in split_cells(f"! {short[state]}", width, wrap_words=True)]


def reasoning_summary_lines(summary: str, width: int, rows: int) -> list[str]:
    """Keep the most recent plain-text lines within the waiting area."""
    if not summary.strip() or rows <= 0 or width < 12:
        return []
    prefix = "요약: "
    lines = split_cells(summary.strip(), width - cell_width(prefix) - 1, wrap_words=True)
    latest = lines[-rows:]
    omitted = len(lines) > rows or summary.startswith("…")
    latest[0] = prefix + ("…" if omitted and not latest[0].startswith("…") else "") + latest[0]
    return latest


def clip_cells(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if cell_width(text) <= width:
        return text
    parts = []
    used = 0
    for glyph, size in _glyphs(text):
        if used + size >= width:
            break
        parts.append(glyph)
        used += size
    return "".join(parts) + "…"


@dataclass(frozen=True, slots=True)
class AdviceBounds:
    """Zero-based physical origin and visible dimensions, with a reserved terminal right margin."""

    left: int
    top: int
    width: int
    height: int
    compact: bool = False
    bottom: bool = False

    @property
    def short(self) -> bool:
        return self.compact or self.bottom

    @property
    def hide_width(self) -> int:
        """Keep room for the eight-cell agent title on the narrow side rail."""
        return 11 if not self.short and self.width < 26 else 13

    @property
    def hide_label(self) -> str:
        return "접기" if self.hide_width == 11 else "숨기기"

    @property
    def position_column(self) -> int:
        return self.width - self.hide_width - 4

    @property
    def title_column(self) -> int:
        return 0 if self.compact or self.position_column == 8 else 1


@dataclass(frozen=True, slots=True)
class _Button:
    row: int
    col: int
    width: int
    height: int
    label_row: int
    identity: str


def _pointer_face(base: str, mark: str) -> str:
    """Keep a button label and its shortcut distinct across the full pointer target."""
    key = base in {"key", "secondary-key", "selected-key", "primary-key", "primary-bold-key"}
    bold = base in {"strong-paper", "primary", "primary-bold-key"}
    if mark == "!":
        return "primary-key" if key and not bold else "pressed"
    if key:
        return "focus" if bold else "selected-key"
    return "hover-strong" if bold else "selected-ink"


class AdvicePanel:
    """Painted cells and their hit targets use the same bounds, including blank padding."""

    def __init__(self, bounds: AdviceBounds, focus: str | None = None, *, implicit_focus: bool = False) -> None:
        self.bounds = bounds
        self.focus = focus
        self._implicit_focus = implicit_focus
        self.hover: str | None = None
        self.pressed: str | None = None
        self.cursor: tuple[int, int] | None = None
        self.controls: list[tuple[int, int, int, str]] = []
        self.keys = ActionShortcuts[str]()
        self._buttons: list[_Button] = []
        self._plane = [[(" ", "ink")] * bounds.width for _ in range(bounds.height)]

    def line(self, row: int, text: str, *, col: int = 0, role: str = "ink", width: int | None = None) -> None:
        if not 0 <= row < self.bounds.height or not 0 <= col < self.bounds.width:
            return
        available = self.bounds.width - col
        if width is not None:
            available = min(width, available)
        value = sanitize_terminal_text(text).replace("\n", " ")
        cells = self._plane[row]
        origin = col
        for char, size in _glyphs(clip_cells(value, available)):
            if col + size > origin + available:
                break
            if not size:
                if col > origin:
                    prev = col - 1
                    while prev > origin and cells[prev][0] == "":
                        prev -= 1
                    cells[prev] = (cells[prev][0] + char, role)
                continue
            cells[col] = char, role
            for offset in range(1, size):
                cells[col + offset] = "", role
            col += size

    def content_line(
        self, row: int, line: str | ResponseFooterRow, *, col: int = 0, role: str = "ink",
    ) -> None:
        if isinstance(line, str):
            self.line(row, line, col=col, role=role)
            return
        for text, ink in line.runs:
            self.line(row, text, col=col, role="rule" if ink == "line" else ink)
            col += cell_width(text)

    def button(
        self, row: int, name: str, identity: str, key: str | None = None, *,
        column: int | None = None, width: int | None = None, height: int = 1,
        checked: bool | None = None, enabled: bool = True, primary: bool = False,
        selected: bool = False, label_row: int | None = None, key_row: int | None = None,
        disclosure: bool = False, brackets: bool | None = None, primary_key_bold: bool = True,
        key_at_edge: bool = False,
    ) -> None:
        column = int(not self.bounds.compact) if column is None else column
        available = self.bounds.width - column
        width = available if width is None else min(available, width)
        if row < 0 or row + height > self.bounds.height or column < 0 or width < 4 or height <= 0:
            return
        badge = self.keys.label(key) if enabled else key
        keycap = f"<{badge}>" if badge is not None else ""
        name = sanitize_terminal_text(name).replace("\n", " ")
        if checked is not None:
            name = f"[{'x' if checked else ' '}] {name}"
        if label_row is None:
            label_row = (height - 1) // 2
        if key_row is None:
            key_row = label_row
        pad = 2
        bracket = self.bounds.compact and checked is None if brackets is None else brackets
        if key_row == label_row and width < cell_width(name) + len(keycap) + 5:
            pad = 1
            bracket = bracket and width >= cell_width(name) + len(keycap) + 3
        elif key_row != label_row and width < cell_width(name) + 2 * pad:
            pad = 1
        key_x = width - (0 if key_at_edge else pad) - len(keycap) - (3 if disclosure else 0)
        name_width = key_x - pad - 1 if key_row == label_row and keycap else width - pad * 2
        if name_width < 1 or key_x < 0:
            return
        style = "secondary" if identity == "back" and not self.bounds.compact else "paper"
        if not enabled:
            style = "disabled"
        elif primary:
            style = "primary"
        elif selected:
            style = "focus" if self.bounds.compact else "selected-ink" if checked is not None else "selected"
        for y in range(row, row + height):
            self._plane[y][column:column + width] = [(" ", style)] * width
        if bracket:
            self.line(row + label_row, "[", col=column, role=style)
            self.line(row + label_row, "]", col=column + width - 1, role=style)
        label_role = style
        if identity == "ask" and not self.bounds.compact and style == "paper":
            label_role = "strong-paper"
        elif style == "disabled" and primary and not primary_key_bold:
            label_role = "disabled-strong"
        self.line(row + label_row, name, col=column + pad, role=label_role, width=name_width)
        if selected and self.bounds.compact and checked is None and keycap:
            marker = key_x - 2
            if marker >= pad + cell_width(name) and marker > pad:
                self.line(row + label_row, "*", col=column + marker, role=style)
        if keycap:
            key_roles = {
                "paper": "key", "secondary": "secondary-key", "selected": "selected-key", "selected-ink": "selected-key",
                "primary": "primary-bold-key" if primary_key_bold else "primary-key",
            }
            self.line(row + key_row, keycap, col=column + key_x,
                      role=key_roles.get(style, style))
        if disclosure:
            self.line(row + key_row, "▾", col=column + width - 3,
                      role="strong-paper" if style == "paper" else style)
        if enabled:
            self.keys.bind(identity, key)
            self._buttons.append(_Button(row, column, width, height, label_row, identity))
            self.controls.extend((y, column, width, identity) for y in range(row, row + height))

    def segments(self, row: int, *, color: bool = False) -> tuple[tuple[int, str, str], ...]:
        cells = self._plane[row].copy()
        margin = []
        show_focus = not self._implicit_focus or self.bounds.compact or not color
        for button in self._buttons:
            if not button.row <= row < button.row + button.height:
                continue
            if button.identity == self.pressed:
                role, mark = "pressed", "!"
            elif button.identity == self.hover:
                role, mark = "focus", "+"
            elif button.identity == self.focus and show_focus:
                role, mark = "focus", ">"
            else:
                continue
            for index in range(button.col, button.col + button.width):
                char, base = cells[index]
                face = _pointer_face(base, mark) if not self.bounds.compact and mark != ">" else role
                cells[index] = char, face
            if row == button.row + button.label_row:
                x = button.col
                if self.bounds.compact and cells[x][0] == "[":
                    x -= 1
                if x >= 0:
                    cells[x] = mark, role
                elif self.bounds.left > 0:
                    margin.append((x, mark, role))
        segments = margin
        start = 0
        for end in range(1, len(cells) + 1):
            # A highlight can start on the continuation of a wide glyph.
            # Keep that cell in the same segment as the glyph's first cell.
            if end == len(cells) or (cells[end][0] and cells[end][1] != cells[start][1]):
                segments.append((start, "".join(char for char, _ in cells[start:end]), cells[start][1]))
                start = end
        return tuple(segments)

    def target(self, event: str | None, *, typing: bool = False) -> str | None:
        return self.keys.resolve(event, allow_text=not typing)

    def hit(self, row: int, col: int) -> str | None:
        return next((key for y, x, span, key in self.controls if row == y and x <= col < x + span), None)

    def heading(self, title: str, *, outline: bool = False) -> int:
        """Draw the form header and return the first available detail row."""
        h, w = self.bounds.height, self.bounds.width
        if self.bounds.bottom:
            self.line(0, title, col=1, role="heading", width=self.bounds.position_column - 2)
            self.button(0, self.bounds.hide_label, "advice", "F7", column=self.bounds.position_column + 4, width=self.bounds.hide_width)
            return 1
        if self.bounds.compact or h < 10:
            self.line(0, title, role="heading")
            return 1
        self.line(1, "플롯" if outline else "에이전트", col=self.bounds.title_column, role="heading", width=8)
        if not outline:
            self.button(0, self.bounds.hide_label, "advice", "F7", column=self.bounds.position_column + 4,
                        width=self.bounds.hide_width, height=3)
        self.line(4, title, col=1, role="heading")
        self.line(5, "─" * max(0, w - 1), col=1, role="rule")
        return 7

    @property
    def rows(self) -> list[str]:
        return ["".join(value for _, value, _ in self.segments(row)).rstrip() for row in range(self.bounds.height)]


def paint_advice_panel(canvas: EditorCanvas, panel: AdvicePanel) -> None:
    bounds = panel.bounds
    styles = {
        "ink": ("ink", "side"), "muted": ("muted", "side"), "usage": ("usage", "side"),
        "rule": ("line", "side"), "edge": ("edge", "side"),
        "accent": ("accent", "side"), "accent-strong": ("accent", "side"),
        "paper": ("ink", "paper"), "key": ("accent", "paper"),
        "strong-paper": ("ink", "paper"), "secondary": ("ink", "surface"), "secondary-key": ("accent", "surface"),
        "primary": ("white", "accent"), "primary-key": ("white", "accent"), "primary-bold-key": ("white", "accent"),
        "selected": ("accent", "accentSoft"), "selected-key": ("accent", "accentSoft"),
        "selected-ink": ("ink", "accentSoft"), "hover-strong": ("ink", "accentSoft"),
        "pressed": ("white", "accent"), "focus": ("accent", "accentSoft"),
        "disabled": ("subtle", "surface"), "disabled-strong": ("subtle", "surface"), "status": ("success", "successSoft"),
        "heading": ("ink", "side"), "caption": ("muted", "side"), "warning": ("warning", "side"),
    }
    bold_roles = {"primary", "primary-bold-key", "pressed", "focus", "status", "heading", "caption",
                  "strong-paper", "disabled-strong", "hover-strong", "accent-strong"}
    for row in range(bounds.height):
        for col, text, role in panel.segments(row, color=canvas.color):
            ink, bg = styles.get(role, styles["ink"])
            canvas.put(bounds.top + row, bounds.left + col, text, ink=ink, surface=bg,
                       bold=role in bold_roles)
    for row, col, width, name in panel.controls:
        canvas.hit(bounds.top + row, bounds.left + col, width, name)


def ready_advice(
    bounds: AdviceBounds, *, specialist: str, can_review: bool, reference_summary: str,
    latest: str | None, provider: str, provider_status: str, focus: str | None = None,
    hover: str | None = None, pressed: str | None = None, latest_specialist: str | None = None,
    history_warning: str = "",
) -> AdvicePanel:
    """Render the active editor's real specialist, saved revision, references and provider."""
    panel = AdvicePanel(bounds, focus)
    panel.hover, panel.pressed = hover, pressed
    w, h = bounds.width, bounds.height
    specialist = role_label(specialist) if specialist else "전문가 선택"
    latest_specialist = role_label(latest_specialist) if latest_specialist else None
    latest = sanitize_terminal_text(latest or "").replace("\n", " ")
    if bounds.compact:
        if w >= 32 and h >= 10:
            panel.line(0, "─" * w, role="edge")
        panel.line(0, "에이전트", role="heading")
        panel.button(0, "숨기기", "advice", "F7", column=max(8, w - 13), width=13)
        panel.button(1, specialist, "specialist", "F3")
        first = min(12, max(8, w // 3))
        panel.button(2, "질문", "ask", "F4", column=0, width=first)
        panel.button(2, "저장본 검토", "review", "F5", column=first + 2, enabled=can_review, primary=True)
        # Saved documents can yield the final row to the frame. When a warning
        # takes the extra row, Back remains visible within that lower edge.
        bordered = w >= 32 and h >= 10
        ref = 3 if bordered and can_review else 4
        if not can_review:
            panel.line(3, "먼저 저장", role="warning")
        panel.button(ref, "참고 자료 선택", "references", "F6")
        panel.line(ref + 1, reference_summary, role="muted")
        more = ref + 2
        panel.button(more, "더 보기", "advice tools", "Ctrl+O")
        warnings = history_warning_lines(history_warning, w)
        if warnings:
            for offset, line in enumerate(warnings[:2]):
                panel.line(more + 1 + offset, line, role="warning")
        else:
            panel.line(more + 1, "최근 응답 · " + (latest or "응답 없음"), role="muted")
        if len(warnings) <= 1:
            panel.line(more + 2, " · ".join(filter(None, ("제공자", provider, provider_status))), role="muted")
        if h >= 10:
            panel.button(h - (2 if bordered and can_review else 1), "뒤로", "advice", "Esc")
        return panel

    if bounds.bottom:
        _ready_bottom(panel, specialist, can_review, reference_summary, latest, latest_specialist, provider, provider_status, history_warning)
        return panel

    # Keep all sections reachable on the shorter wide host, while preserving the
    # four-row priority actions at the approved 100-column, 30-row viewport.
    tall = h >= 25
    panel.line(0, "─" * w, role="edge")
    panel.line(0, "에이전트", col=bounds.title_column, role="heading", width=8)
    panel.button(0, bounds.hide_label, "advice", "F7", column=bounds.position_column + 4, width=bounds.hide_width)
    if tall:
        panel.line(1, "─" * (w - 2), col=1, role="rule")
    panel.line(2, "전문가", col=1, role="caption")
    panel.button(3, specialist, "specialist", "F3", height=4 if tall else 2,
                 label_row=1 if tall else 0, key_row=2 if tall else 1, disclosure=True)
    # Leave room for the latest response above the provider on the shortest side pane.
    short_side = int(h < 19)
    top = 8 if tall else 6 - short_side
    button_height = 4 if tall else 2
    priority = {"height": button_height, "label_row": 1 if tall else 0, "key_row": 2 if tall else 1}
    panel.button(top, "질문", "ask", "F4", width=7, **priority)
    panel.button(top, "저장본 검토", "review", "F5", column=9, enabled=can_review, primary=True,
                 primary_key_bold=False, **priority)
    if not can_review:
        panel.line(top + button_height, "먼저 저장", col=1, role="warning")
    elif tall:
        panel.line(top + button_height, "─" * (w - 2), col=1, role="rule")
    ref = 13 if tall else 9 - short_side
    panel.button(ref, "참고 자료 선택", "references", "F6", height=2, label_row=0, key_row=1)
    panel.line(ref + 2, reference_summary, col=1, role="muted")
    panel.button(ref + 3, "더 보기", "advice tools", "Ctrl+O")
    panel.line(ref + 4, "─" * (w - 1), col=1, role="rule")
    history_row = ref + 5
    panel.line(history_row, "최근 응답", col=1, role="caption")
    if history_warning:
        first = history_row + int(history_row + 2 < h - 3)
        count = min(2, max(1, h - 3 - first))
        warnings = history_warning_lines(history_warning, w - 1, max_rows=count)
        for offset, line in enumerate(warnings[:count]):
            panel.line(first + offset, line, col=1, role="warning")
        remaining = first + min(count, len(warnings))
        if latest and remaining < h - 3:
            panel.line(remaining, "최신 · " + latest, col=1)
    elif latest:
        # On a short rail the attribution doubles as the section heading, leaving
        # at least one row for the answer above the provider divider.
        author_row = history_row + 1 if history_row + 2 < h - 3 else history_row
        label = "최신 · " + latest_specialist if latest_specialist else "최신"
        panel.line(author_row, label + " " * max(0, w - 1 - cell_width(label)), col=1, role="accent-strong")
        first = author_row + 1
        for offset, line in enumerate(split_cells(latest, w - 1, wrap_words=True)[:max(0, h - 3 - first)]):
            panel.line(first + offset, line, col=1)
    else:
        panel.line(ref + 6, "이 편집기에서는" if tall else "응답 없음", col=1, role="muted")
        if tall:
            panel.line(ref + 7, "응답 없음.", col=1, role="muted")
    panel.line(h - 3, "─" * (w - 1), col=1, role="rule")
    panel.line(h - 2, "제공자", col=1, role="caption")
    provider = clip_cells(sanitize_terminal_text(provider), 11)
    panel.line(h - 1, provider, col=1, role="heading")
    if provider_status:
        first = 1 + cell_width(provider) + 1
        status = clip_cells(sanitize_terminal_text(provider_status), max(1, w - first - 1))
        role = "status" if provider_status.casefold() == "로그인됨" else "muted"
        col = max(first, w - cell_width(status) - 1)
        panel.line(h - 1, status + " " if role == "status" else status, col=col, role=role)
    return panel


def _ready_bottom(
    panel: AdvicePanel, specialist: str, can_review: bool, reference_summary: str,
    latest: str, latest_specialist: str | None, provider: str, provider_status: str, history_warning: str = "",
) -> None:
    width = panel.bounds.width
    actions = width // 3 + 2
    history = width * 2 // 3 + 3
    panel.line(0, "에이전트", col=1, role="heading")
    panel.button(0, panel.bounds.hide_label, "advice", "F7", column=panel.bounds.position_column + 4, width=panel.bounds.hide_width)
    panel.line(2, "전문가", col=1, role="caption")
    panel.button(3, specialist, "specialist", "F3", width=actions - 2, height=2,
                 label_row=0, key_row=1, disclosure=True)
    panel.button(6, "참고 자료 선택", "references", "F6", width=actions - 2)
    panel.line(7, reference_summary, col=1, width=actions - 2, role="muted")
    panel.button(3, "질문", "ask", "F4", column=actions, width=8, height=2, label_row=0, key_row=1)
    panel.button(3, "저장본 검토", "review", "F5", column=actions + 8, width=history - actions - 9,
                 height=2, label_row=0, key_row=1, enabled=can_review, primary=True)
    if not can_review:
        panel.line(5, "먼저 저장", col=actions, width=history - actions - 1, role="warning")
    panel.button(6, "더 보기", "advice tools", "Ctrl+O", column=actions, width=history - actions - 1)
    for row in range(2, panel.bounds.height - 1):
        panel.line(row, "│", col=history - 1, role="rule")
    panel.line(2, "최근 응답", col=history, role="caption")
    if history_warning:
        warnings = history_warning_lines(history_warning, width - history, max_rows=2)[:2]
        for row, line in enumerate(warnings, 3):
            panel.line(row, line, col=history, role="warning")
        if latest and 3 + len(warnings) < 6:
            panel.line(3 + len(warnings), "최신 · " + latest, col=history, role="muted")
    elif latest:
        label = "최신 · " + latest_specialist if latest_specialist else "최신"
        panel.line(3, label, col=history, role="accent")
        for row, line in enumerate(split_cells(latest, width - history, wrap_words=True)[:2], 4):
            panel.line(row, line, col=history, role="muted")
    else:
        panel.line(3, "응답 없음", col=history, role="muted")
    panel.line(6, "제공자", col=history, role="caption")
    panel.line(7, provider, col=history, role="heading")
    if provider_status:
        col = history + cell_width(provider) + 2
        role = "status" if provider_status.casefold() == "로그인됨" else "muted"
        panel.line(7, provider_status, col=col, role=role)



_ACTIVE_REQUEST_STATES = frozenset({"sending", "waiting", "awaiting_decision"})


def request_active(request: AdviceRequestSnapshot) -> bool:
    return request.state in _ACTIVE_REQUEST_STATES


def request_lines(requests: tuple[AdviceRequestSnapshot, ...], width: int) -> list[tuple[str | ResponseFooterRow, str]]:
    """Project immutable submissions and their verified response in chronological order."""
    lines: list[tuple[str | ResponseFooterRow, str]] = []
    for request in requests:
        arguments = request.arguments
        status = "전송됨" if request.accepted else {
            "awaiting_decision": "결정 대기 중", "waiting": "대기 중", "sending": "전송 중",
        }.get(request.state, "미확인")
        body = arguments.question if isinstance(arguments, AskSpecialist) else f"저장본 검토 · {arguments.target.path}"
        if not isinstance(arguments, AskSpecialist) and arguments.target.line_range is not None:
            bounds = arguments.target.line_range
            body += f" · 줄 {bounds.start}–{bounds.end}"
        lines.extend((line, "muted") for line in split_cells(f"나 · {status}", width, wrap_words=True))
        lines.extend((line, "ink") for line in split_cells(body, width, wrap_words=True))
        if request.authentication is not None and request.authentication.status == "authenticated":
            lines.extend((line, "muted") for line in split_cells("Google 로그인을 완료했습니다.", width))
        lead = request.lead_explanation
        if lead is not None:
            lines.extend((line, "heading") for line in split_cells("총괄 설명", width))
            lines.extend((line, "ink") for line in split_cells(lead.response_text, width, wrap_words=True))
            rendered = response_metadata_payload(lead.response_metadata)
            lines.extend((line, "muted") for line in response_footer_rows(rendered, width))
        outcome = request.outcome
        if outcome is not None and not request_active(request):
            warning = warning_text(outcome.history_warnings)
            if warning:
                lines.extend((line, "warning") for line in history_warning_lines(warning, width, max_rows=2))
            text = (outcome.advice.response_text if outcome.advice is not None
                    else command_message(outcome.result.message or request.error, outcome.result.status))
            if text:
                heading = "에이전트 응답" if request.state == "completed" else "에이전트 사용 불가"
                lines.extend((line, "heading") for line in split_cells(heading, width))
                lines.extend((line, "ink") for line in split_cells(text, width, wrap_words=True))
                if request.state == "completed" and (outcome.advice is not None or outcome.recorded_advice is not None):
                    rendered = response_metadata_payload(outcome.response_metadata)
                    lines.extend((line, "muted") for line in response_footer_rows(rendered, width))
        elif request.error and not request_active(request):
            lines.extend((line, "warning") for line in split_cells(command_message(request.error, request.state), width, wrap_words=True))
        lines.append(("", "ink"))
    return lines


def request_fingerprint(requests: tuple[AdviceRequestSnapshot, ...], *, reduced_motion: bool) -> tuple[object, ...]:
    """Repaint only when a request changes or its visible pending animation advances."""
    return (*requests, int(monotonic() * 5) if requests and request_active(requests[-1]) and not reduced_motion else None)


def waiting_advice(
    bounds: AdviceBounds, requests: tuple[AdviceRequestSnapshot, ...], *, specialist: str,
    scroll: int = 0, reduced_motion: bool = False, detail: bool = False, saved_history: str | AdviceTranscript = "",
    can_review: bool = True, focus: str | None = None,
) -> tuple[AdvicePanel, int]:
    """Keep the request status fixed below scrollable chronological content."""
    panel = AdvicePanel(bounds, focus)
    w, h = bounds.width, bounds.height
    col = int(not bounds.compact)
    latest = requests[-1]
    active = request_active(latest)
    active_label = "전송 중" if not latest.accepted else "응답 대기 중"
    if latest.state == "awaiting_decision":
        active_label = "검토 결정 필요"
    auth_status = latest.authentication.status if latest.authentication is not None else None
    if auth_status == "required":
        active_label = "Google 로그인 필요"
    elif auth_status == "signing_in":
        active_label = "Google 로그인 진행 중"
    elif auth_status == "code_required":
        active_label = "Google 인증 코드 필요"
    elif auth_status == "authenticated":
        active_label = "Google 로그인 완료"
    if isinstance(latest.arguments, AskSpecialist):
        operation = "질문"
    else:
        operation = "저장본 검토"
    panel.line(0, "에이전트", col=bounds.title_column, role="heading")
    if detail:
        panel.button(0, "뒤로", "back", "Esc", column=max(col, w - bounds.hide_width),
                     width=min(w, bounds.hide_width), key_at_edge=bounds.hide_width == 11)
        panel.line(1, specialist if active else "에이전트 응답", col=col, role="accent")
        top = 2
    else:
        panel.button(0, bounds.hide_label, "advice", "F7", column=max(col, w - bounds.hide_width), width=min(w, bounds.hide_width))
        panel.button(1, specialist, "specialist", "F3")
        if w < 42:
            half = max(9, (w - col) // 2)
            panel.button(2, "질문", "ask", None if active else "F4", column=col, width=half, enabled=not active)
            panel.button(2, "검토", "review", None if active else "F5", column=col + half,
                         enabled=not active and can_review)
            if bounds.compact and active:
                # At 38×12 the fixed two-row transcript is more useful than
                # a duplicate set of disabled input actions.
                panel.button(2, "더 보기", "advice tools", "Ctrl+O", column=col)
                top = 3
            elif h >= 9:
                panel.button(3, "더 보기", "advice tools", "Ctrl+O", column=col)
                top = 4
                if h >= 14:
                    panel.button(4, "참고 자료 선택", "references", "F6", height=2, label_row=0, key_row=1)
                    top = 6
            else:
                top = 3
        else:
            segment = max(9, w // 3)
            panel.button(2, "질문", "ask", "F4", column=col, width=segment, enabled=not active)
            panel.button(2, "검토", "review", "F5", column=col + segment, width=segment, enabled=not active and can_review)
            panel.button(2, "더 보기", "advice tools", "Ctrl+O", column=col + segment * 2)
            top = 3
            if h >= 15:
                panel.button(3, "참고 자료 선택", "references", "F6")
                top = 4
    compact_frame = bounds.compact and w >= 32 and h >= 10
    footer = h - 2 if compact_frame else h - 1
    reserved = 3 if h >= 10 else 2
    summary = reasoning_summary_lines(
        latest.reasoning_summary if active and latest.state == "waiting" else "",
        w - col, max(0, min(3, footer - top - reserved - 1)),
    )
    bottom = max(top, footer - reserved - len(summary))
    lines = [(line, "ink") for line in advice_text_rows(saved_history, w - col, wrap_words=True)] if saved_history else []
    lines += request_lines(requests, max(1, w - col))
    if lines and not lines[-1][0]:
        lines.pop()
    # Reserve one row for scrolling controls when available.
    scroll_controls = not compact_frame or h >= 13
    span = max(1, bottom - top - int(scroll_controls))
    scroll = min(max(0, scroll), max(0, len(lines) - span))
    first = max(0, len(lines) - span - scroll)
    for row, (line, role) in enumerate(lines[first:first + span], top):
        panel.content_line(row, line, col=col, role=role)
    if scroll_controls and bottom > top:
        panel.button(bottom - 1, "이전", "request earlier", "PgUp", column=col,
                     width=max(9, w // 2 - col), enabled=first > 0)
        panel.button(bottom - 1, "다음", "request later", "PgDn", column=max(col, w // 2),
                     enabled=scroll > 0)
    if active:
        step = None if reduced_motion else int(monotonic() * 5)
        spinner = "·" if step is None else "|/-\\"[step % 4]
        minutes, seconds = divmod(latest.elapsed_seconds, 60)
        # Fit the state and elapsed time even in the 25-cell side dock.
        panel.line(bottom, active_label, col=col, role="accent-strong")
        if footer - bottom >= 2:
            panel.line(bottom + 1, f"{spinner} {minutes}:{seconds:02d} · {operation}", col=col, role="accent")
        if footer - bottom >= 3:
            panel.line(bottom + 2, progress_label(latest.activity) or (
                "추론 확인됨" if latest.reasoning_observed else "답변까지 입력 잠김"
            ) if latest.state == "waiting" else "답변까지 입력 잠김", col=col, role="disabled")
        for row, line in enumerate(summary, bottom + reserved):
            panel.line(row, line, col=col, role="muted")
        if latest.state == "awaiting_decision":
            panel.button(footer, "경고 검토", "request decision", "F9")
        elif auth_status in {"required", "code_required"}:
            first = max(10, w // 2)
            panel.button(footer, "로그인" if auth_status == "required" else "코드 입력",
                         "request sign in" if auth_status == "required" else "request code", "F9", width=first)
            panel.button(footer, "취소", "request interrupt", column=min(w - 4, first + col))
        else:
            first = max(10, w // 2)
            panel.button(footer, "전송 불가" if w < 30 else "전송 잠김", "send", enabled=False, width=first)
            panel.button(footer, "중단", "request interrupt",
                         column=min(w - 4, first + col))
    else:
        status = command_message(latest.error, latest.state) or status_label(latest.state)
        panel.line(bottom, status, col=col, role="muted")
        if footer - bottom >= 2 and latest.state == "completed":
            panel.button(bottom + 1, "응답 읽기", "request response")
        if not detail:
            panel.button(footer, "요청 이력", "request open")
        else:
            panel.button(footer, "뒤로", "back", "Esc")
    return panel, scroll
