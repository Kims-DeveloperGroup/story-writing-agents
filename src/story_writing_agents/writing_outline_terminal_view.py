"""Responsive composition of the Terminal outline, Plot and review panes."""

from __future__ import annotations

from dataclasses import dataclass

from terminal_text_input import TextInput

from .interactive_terminal import MenuTheme
from .writing_editor_advice_panel import history_warning_lines, reasoning_summary_lines, split_cells
from .writing_editor_canvas import EditorCanvas, cells, clean
from .writing_outline import OutlineEdit, OutlineView
from .writing_outline_terminal_layout import OutlineFrame, OutlineLine, OutlinePane, OutlinePicker, wrapped
from .writing_outline_terminal_review import (
    paint_information, paint_todos, section_name, section_summary, status_label, work_label,
)


_TABS = (("draft", "Outline", "F3"), ("guide", "Plot", "F2"), ("todo", "TODO", "F6"),
         ("original", "Original", "F4"))


@dataclass(frozen=True, slots=True)
class OutlinePresentation:
    """One frame's borrowed UI state; domain state is supplied by OutlineView."""

    tab: str
    document_tab: str
    todo_expanded: bool
    draft: TextInput
    readers: dict[str, TextInput]
    reply: TextInput
    request_edit: bool
    picker: OutlinePicker | None
    previous_edit: OutlineEdit | None
    previous_status: str
    scroll: dict[str, int]
    selected_todo: str | None
    reveal_todo: bool
    history_warning: str
    warnings: list[str]
    mutable: bool
    pending: bool
    selected_section: str | None = None
    reveal_section: bool = False
    target_scope: str | None = None
    evaluating: bool = False
    locked: bool = False
    pending_label: str = ""
    operation_label: str = ""
    elapsed: int = 0
    motion_step: int | None = None
    transcript: tuple[tuple[str, str], ...] = ()
    submitted: str | None = None
    accepted: bool = False
    reasoning_observed: bool = False
    interrupting: bool = False
    activity: str | None = None
    reasoning_summary: str = ""
    guide_viewport: tuple[int, int] | None = None

    def paint(self, view: OutlineView, bounds: tuple[int, int], theme: MenuTheme, color: bool) -> OutlineFrame:
        columns, rows = bounds
        canvas = EditorCanvas(max(1, columns - 1), rows, theme, color)
        frame = OutlineFrame(canvas, (columns, rows), view)
        if rows < 9 or columns < 34:
            canvas.put(0, 0, "Outline help")
            canvas.put(1, 0, "Resize for outline help · Esc to leave")
            frame.keys["key\tescape"] = "close"
            return frame
        wide = frame.width >= 97 and rows >= 20
        footer = rows - 2
        canvas.put(0, 1, "Outline help · Global outline", frame.width, ink="accent", bold=True)
        canvas.put(1, 1, status_label(view), frame.width, bold=True)
        counts = view.counts
        counts_text = f"Required {counts.required_remaining}  Improve {counts.improvement_remaining}  Held {counts.deferred_remaining}"
        if view.structure.structured and view.actual_required_unmet:
            counts_text = counts_text + " · Required content unmet" if wide else (
                f"Required {counts.required_remaining} I{counts.improvement_remaining} H{counts.deferred_remaining} · Content unmet"
            )
        canvas.put(2, 1, counts_text, frame.width, ink="muted")
        self._paint_tabs(frame, wide)
        top = self._paint_status(frame, wide)
        if self.picker is not None:
            frame.paint_picker(self.picker, top, footer)
            return frame
        if view.recovery == "conflict":
            self._paint_recovery(frame, top, footer, wide)
        elif wide:
            plot_left = 1 + frame.width - 35
            outline_left = 23 if self.todo_expanded else 1
            if self.todo_expanded:
                self._paint_pane(frame, OutlinePane("todo", 1, top, 21, footer))
            for divider in (22, plot_left - 1) if self.todo_expanded else (plot_left - 1,):
                for row in range(top, footer):
                    canvas.put(row, divider, "│", 1, ink="divider")
            self._paint_pane(frame, OutlinePane(self.document_tab, outline_left, top, plot_left - outline_left - 1, footer))
            self._paint_pane(frame, OutlinePane("guide", plot_left, top, 35, footer))
        else:
            self._paint_pane(frame, OutlinePane(self.tab, 1, top, frame.width, footer))
        self._paint_footer(frame, wide)
        return frame

    def _paint_tabs(self, frame: OutlineFrame, wide: bool) -> None:
        conflict = frame.view.recovery == "conflict"
        if conflict:
            tabs = (("recovered", "Recovered", "F3"), ("original", "Current", "F4"))
        elif wide:
            tabs = _TABS
        else:
            tabs = _TABS[:2] + (_TABS[3],) if self.tab == "original" else _TABS[:3]
        left = 1
        for target, label, key in tabs:
            selected = self.tab == target
            if selected:
                label = f"[{label}]"
            action = "toggle_todo" if wide and target == "todo" else target
            left = frame.control(3, left, label, action, key, selected=selected,
                                 enabled=self.picker is None, compact_key=not wide)
        if self.picker is None:
            frame.keys["key\tf4"] = "original"
            if not conflict:
                frame.keys.update({"key\tf2": "guide", "key\tf3": "draft",
                                   "key\tf6": "toggle_todo" if wide else "todo"})
                if not self.pending:
                    frame.keys["key\tf5"] = "ask"

    def _paint_status(self, frame: OutlineFrame, wide: bool) -> int:
        view = frame.view
        canvas, width = frame.canvas, frame.width
        top = 4
        warnings = self.warnings
        history = history_warning_lines(self.history_warning, width, max_rows=1)
        maximum = max(top, frame.bounds[1] - 6)
        if top < maximum and (wide or view.restored_work or view.recovery != "ready"):
            label = work_label(view, compact=not wide)
            if wide and view.preset is not None:
                label += f" · Preset · {view.preset.value.title()}"
            canvas.put(top, 1, label, width, ink="muted")
            top += 1
        if top < maximum and warnings:
            canvas.put(top, 1, "! " + clean(warnings[0]), width, ink="warning")
            top += 1
        if top < maximum and history:
            canvas.put(top, 1, history[0], width, ink="warning")
            top += 1
        # Full messages, including additional independent storage warnings, are available in Actions.
        return top

    def _paint_footer(self, frame: OutlineFrame, wide: bool) -> None:
        view = frame.view
        footer = frame.bounds[1] - 2
        compact = not wide
        left = frame.control(footer, 1, "[Actions]", "actions", "F8", compact_key=compact)
        can_apply = view.preview_open and self.mutable
        if wide and self.locked:
            left = frame.control(footer, left, "[Apply unavailable]", "apply", enabled=False)
        elif wide:
            left = frame.control(footer, left, "[Apply to editor]", "apply", "F9", enabled=can_apply)
        elif can_apply and self.tab == "draft":
            left = frame.control(footer, left, "[Apply]", "apply", "F9", compact_key=True)
        frame.control(footer, left, "[Close]", "close", "Esc", compact_key=compact)
        frame.keys.update({"key\tf8": "actions", "key\tescape": "close"})
        if can_apply:
            frame.keys["key\tf9"] = "apply"
        elif self.tab == "guide" and self.mutable and not self.pending:
            frame.keys["key\tf9"] = "send"
        caption = "Tab / Shift+Tab focus · PgUp / PgDn scroll" if wide else "PgUp/PgDn · Tab to switch focus"
        frame.canvas.put(footer + 1, 1, caption, frame.width, ink="muted")

    def _paint_pane(self, frame: OutlineFrame, pane: OutlinePane) -> None:
        frame.panes.append(pane)
        if pane.name == "guide":
            self._paint_guide(frame, pane)
        elif pane.name == "todo":
            paint_todos(frame, pane, identity=self.selected_todo, focused=self.tab == pane.name,
                        scroll=self.scroll, reveal=self.reveal_todo, mutable=self.mutable, pending=self.pending)
        elif pane.name in ("context", "sections", "warnings"):
            paint_information(frame, pane, focused=self.tab == pane.name, scroll=self.scroll,
                              warnings=self.warnings, history_warning=self.history_warning,
                              selected_section=self.selected_section, reveal_section=self.reveal_section)
        else:
            self._paint_text(frame, pane)

    def _plot_lines(self, view: OutlineView, width: int) -> list[OutlineLine]:
        lines: list[OutlineLine] = []
        for author, text in self.transcript:
            lines += wrapped(author, width, ink="accent" if author == "Plot" else "muted")
            lines += wrapped(text, width)
            lines.append(OutlineLine())
        if self.submitted is None and not self.transcript and view.guidance is not None:
            lines += wrapped(view.guidance.message, width)
            if view.guidance.question:
                lines += wrapped(view.guidance.question, width)
        elif self.submitted is None and not self.transcript and view.structure.blank:
            lines += wrapped("Write a line about your idea\nto get started.", width)
        for suggestion, label in ((view.preset_suggestion, "Suggested preset"), (view.switch_suggestion, "Change preset")):
            if suggestion is not None:
                lines += wrapped(f"{label} · {suggestion.preset.value.title()}\n{suggestion.reason}", width)
        item = view.proposed_edit
        active = item is not None
        if item is None:
            item = self.previous_edit
        if item is not None:
            heading = "Suggested edit" if active else self.previous_status
            if not active and heading == "Previous suggestion" and item.basis_sha256 != view.draft_sha256:
                heading = "Stale suggestion · Request a new proposal"
            lines += [OutlineLine()]
            lines += wrapped(f"{heading} · {section_name(item.section, view)}", width, ink="accent" if active else "muted")
            lines += wrapped(item.message, width, ink="muted")
            if item.original:
                lines += wrapped("Current text", width, ink="muted")
                lines += wrapped(item.original, width)
            lines += wrapped("Proposed text", width, ink="muted")
            lines += wrapped(item.replacement, width)
            if active and self.mutable and not self.pending:
                lines += [OutlineLine(actions=(("apply_edit", "[Apply suggestion]"), ("preview_edit", "[Preview]"))),
                          OutlineLine(actions=(("discuss", "[Discuss further]"), ("reject_edit", "[Reject]")))]
        if self.submitted is not None:
            lines.append(OutlineLine())
            lines += wrapped("You · Sent" if self.accepted else "You · Sending", width, ink="muted")
            lines += wrapped(self.submitted, width)
        return lines

    def _paint_guide(self, frame: OutlineFrame, pane: OutlinePane) -> None:
        view = frame.view
        focus = self.target_scope or view.current_section or (
            view.guidance.focus.section if view.guidance and view.guidance.focus else None
        )
        heading = "Plot" if view.structure.structured or not focus else f"Plot · {section_name(focus, view)}"
        frame.heading(pane, heading, focused=self.tab == pane.name)
        field_row = pane.bottom - 2
        body_bottom = field_row
        lines = self._plot_lines(view, pane.width)
        if view.structure.structured and focus:
            lines = wrapped(f"Target · {section_name(focus, view)}", pane.width, ink="accent") + lines
        if self.pending:
            # The composer keeps the status visible while earlier turns scroll.
            evaluating_in_view = self.evaluating and any(visible.name == "draft" for visible in frame.panes)
            hidden_evaluation = self.evaluating and not evaluating_in_view
            height = pane.bottom - pane.top
            if hidden_evaluation:
                rows = 4 if height >= 8 else 3 if height >= 6 else 2
            else:
                rows = 3 if height >= 7 else 2
            summary = reasoning_summary_lines(
                self.reasoning_summary, pane.width, max(0, min(3, height - rows - 2)),
            )
            body_bottom = max(pane.top + 1, pane.bottom - rows - len(summary))
            frame.paint_lines(OutlinePane("guide", pane.left, pane.top + 1, pane.width, body_bottom),
                              lines, self.scroll, previous_viewport=self.guide_viewport)
            for row in range(body_bottom, pane.bottom):
                frame.canvas.fill(pane.left, row, pane.width, 1, "surface")
            if hidden_evaluation:
                self._paint_hidden_evaluation(frame, pane, body_bottom, rows, summary)
                return
            indicator = "" if evaluating_in_view else waiting_spinner(self.motion_step) + " "
            frame.canvas.put(body_bottom, pane.left, indicator + self.pending_label,
                             pane.width, ink="accent", bold=True)
            if rows == 3:
                frame.canvas.put(body_bottom + 1, pane.left, "Input locked until reply", pane.width, ink="muted")
            for row, line in enumerate(summary, body_bottom + rows - 1):
                frame.canvas.put(row, pane.left, line, pane.width, ink="muted")
            frame.control(pane.bottom - 1, pane.left, "[Send] Locked", "send", enabled=False, right=pane.right)
            return
        if field_row - pane.top >= 5:
            body_bottom -= 1
            frame.canvas.put(body_bottom, pane.left, "Request edit" if self.request_edit else "Reply to Plot",
                             pane.width, ink="muted")
        frame.paint_lines(OutlinePane("guide", pane.left, pane.top + 1, pane.width, body_bottom), lines, self.scroll)
        if field_row <= pane.top:
            return
        frame.paint_field(OutlinePane("guide", pane.left, field_row, pane.width, field_row + 1), self.reply,
                          editable=self.mutable and not self.pending, focused=self.tab == pane.name, surface=True)
        frame.control(field_row + 1, pane.left, "[Send]", "send", right=pane.right,
                      enabled=self.mutable and not self.pending and bool(self.reply.text.strip()))

    def _paint_hidden_evaluation(
        self, frame: OutlineFrame, pane: OutlinePane, top: int, rows: int, summary: list[str],
    ) -> None:
        minutes, seconds = divmod(self.elapsed, 60)
        prefix = f"{waiting_spinner(self.motion_step)} {minutes}:{seconds:02d} · "
        title = self.operation_label
        if cells(prefix + title) > pane.width:
            title = title.replace(" overall", "")
        frame.canvas.put(top, pane.left, prefix + title, pane.width, ink="accent", bold=True)
        status = "Input locked until reply"
        if self.interrupting:
            status = "Interrupting Plot request…"
        elif self.submitted is not None and not self.accepted:
            status = "Sending to Plot"
        elif self.activity:
            status = self.activity
        elif self.reasoning_observed:
            status = "Reasoning observed"
        if rows >= 3:
            frame.canvas.put(top + 1, pane.left, status, pane.width, ink="muted")
        if rows >= 4 and status != "Input locked until reply":
            frame.canvas.put(top + 2, pane.left, "Input locked until reply", pane.width, ink="muted")
        for row, line in enumerate(summary, top + rows - 1):
            frame.canvas.put(row, pane.left, line, pane.width, ink="muted")
        frame.control(pane.bottom - 1, pane.left, "[Send] Locked · Editing locked", "send",
                      enabled=False, right=pane.right)

    def _paint_text(self, frame: OutlineFrame, pane: OutlinePane) -> None:
        view = frame.view
        names = {"draft": "Working outline", "original": "Starting outline · Read only",
                 "conversion": "Before conversion · Read only", "before": "Before · Read only",
                 "after": "After · Read only", "recovered": "Previous temporary draft · Read only"}
        name = "Current original · Read only" if pane.name == "original" and view.recovery == "conflict" else names[pane.name]
        compact_draft = pane.name == "draft" and frame.bounds[0] < 100
        if not compact_draft:
            frame.heading(pane, name, focused=self.tab == pane.name)
        top = pane.top if compact_draft else pane.top + 1
        if pane.name == "draft":
            available = max(0, min(4 if pane.width >= 39 else 2, pane.bottom - top - 2))
            summaries = [
                section_summary(state, compact=True, held=view.structure.is_deferred(state.section))
                for state in view.section_states
                if not view.structure.structured or (state.parent is None and state.section != "overall")
            ]
            if available and summaries:
                if pane.width < 39:
                    summaries = split_cells(" · ".join(summaries), pane.width, wrap_words=True)
                shown = summaries[:available]
                for row, label in enumerate(shown, top):
                    frame.canvas.put(row, pane.left, label, pane.width, ink="muted")
                    frame.canvas.hit(row, pane.left, pane.width, "sections")
                top += len(shown)
                if pane.width >= 39 and top + 1 < pane.bottom:
                    top += 1
        elif pane.name in ("before", "after"):
            left = frame.control(top, pane.left, "[Before]", "before", selected=pane.name == "before", right=pane.right)
            frame.control(top, left, "[After]", "after", selected=pane.name == "after", right=pane.right)
            top += 1
        if pane.name == "draft" and not view.preview_open:
            if view.can_preview:
                frame.control(top, pane.left, "[Open draft]", "open_draft", enabled=self.mutable, right=pane.right)
                top += 1
            elif view.structure.blank:
                frame.canvas.put(top, pane.left, "Start with Plot (F2).", pane.width, ink="muted")
                top += 1
        value = self.draft if pane.name == "draft" else self.readers.get(pane.name)
        if value is not None and top < pane.bottom:
            editable = pane.name == "draft" and view.preview_open and self.mutable
            if pane.name == "draft" and self.locked:
                viewport = value.viewport_state()
                try:
                    visible = value.render(pane.width, pane.bottom - top, native_caret=True)
                finally:
                    value.restore_viewport(viewport)
                for row, line in enumerate(visible.rows, top):
                    frame.canvas.put(row, pane.left, line, pane.width, ink="muted", surface="surface")
            else:
                frame.paint_field(OutlinePane(pane.name, pane.left, top, pane.width, pane.bottom), value,
                                  editable=editable, focused=self.tab == pane.name)
        if pane.name == "draft" and self.locked:
            paint_outline_wait(frame.canvas, pane.left, pane.top, pane.width, pane.bottom - pane.top,
                               self.operation_label, self.elapsed, self.motion_step,
                               activity=self.activity, summary=self.reasoning_summary)

    def _paint_recovery(self, frame: OutlineFrame, top: int, footer: int, wide: bool) -> None:
        name = "original" if self.tab == "original" else "recovered"
        left = 1
        if wide:
            for target, label in (("resume", "[Resume previous draft]"), ("current", "[Start latest]"),
                                  ("cancel", "[Cancel]")):
                left = frame.control(top, left, label, "recovery:" + target)
            top += 1
        self._paint_pane(frame, OutlinePane(name, 1, top, frame.width, footer))



def waiting_spinner(step: int | None) -> str:
    return "·" if step is None else "|/-\\"[step % 4]


def paint_outline_wait(
    canvas: EditorCanvas, left: int, top: int, width: int, height: int,
    title: str, elapsed: int, motion_step: int | None,
    *, activity: str | None = None, summary: str = "",
) -> None:
    """Paint a centered progress card within only the locked draft area."""
    if width <= 0 or height <= 0:
        return
    # Preserve underlying text with subdued cells and remove the locked targets.
    for row in range(top, min(canvas.height, top + height)):
        for column in range(left, min(canvas.width, left + width)):
            value, _, _, _ = canvas.rows[row][column]
            canvas.rows[row][column] = (value, "muted", "surface", False)
        hits = canvas.hits.get(row + 1)
        if hits is not None:
            canvas.hits[row + 1] = [hit for hit in hits if hit[1] <= left + 1 or hit[0] >= left + width + 1]
    wide = canvas.width >= 97 and canvas.height >= 20
    columns = min(44 if wide and width >= 44 else 37 if wide else 33, width)
    base_rows = 7 if wide else 5
    extra = reasoning_summary_lines(summary, max(1, columns - 4), max(0, min(3, height - base_rows)))
    rows = min(base_rows + len(extra), height)
    x = left + max(0, (width - columns) // 2)
    y = top + max(0, (height - rows) // 2)
    canvas.fill(x, y, columns, rows, "paper")
    minutes, seconds = divmod(elapsed, 60)
    content = (f"{waiting_spinner(motion_step)} {title}", f"Editing locked · {minutes}:{seconds:02d}",
               *((activity,) if activity else ()), *extra)
    border = rows >= 4 and columns >= 6
    if border:
        canvas.put(y, x, "┌" + "─" * (columns - 2) + "┐", columns, ink="edge")
        canvas.put(y + rows - 1, x, "└" + "─" * (columns - 2) + "┘", columns, ink="edge")
        for row in range(y + 1, y + rows - 1):
            canvas.put(row, x, "│", 1, ink="edge")
            canvas.put(row, x + columns - 1, "│", 1, ink="edge")
    margin = (2 if wide else 1) if border else 0
    for index, label in enumerate(content[:max(1, rows - 2 if border else rows)]):
        inner = max(1, columns - 2 * margin)
        line_x = x + margin + max(0, (inner - cells(label)) // 2)
        text_top = y + max(int(border), (rows - len(content)) // 2)
        canvas.put(text_top + index, line_x, label, inner, ink="accent" if index == 0 else "muted", bold=index == 0)
