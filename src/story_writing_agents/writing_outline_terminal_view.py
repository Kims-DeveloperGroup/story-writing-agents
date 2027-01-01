"""Responsive composition of the Terminal outline, Plot and review panes."""

from __future__ import annotations

from dataclasses import dataclass, replace

from terminal_text_input import TextInput

from .interactive_terminal import MenuTheme
from .writing_editor_advice_panel import history_warning_lines, reasoning_summary_lines, response_footer_rows, split_cells
from .writing_editor_canvas import EditorCanvas, cells, clean
from .writing_outline import OutlineEdit, OutlineView
from .writing_ui_text import progress_label, response_metadata_payload, status_label as ui_status_label
from .writing_outline_terminal_layout import OutlineFrame, OutlineLine, OutlinePane, OutlinePicker, wrapped
from .writing_outline_terminal_review import (
    evaluation_label, paint_information, paint_todos, section_name, section_summary, selected_todo, status_label, work_label,
)


_TABS = (("draft", "개요", "F3"), ("guide", "플롯", "F2"), ("todo", "할 일", "F6"),
         ("original", "원본", "F4"))
RESTORED_OUTLINE_START = "restored-outline-start"


def _independent_review_label(turn: dict[str, object]) -> str | None:
    if turn.get("state") != "completed" or turn.get("plot_accepted") is not True:
        return None
    if turn.get("work_key") == "evaluation" or turn.get("review"):
        return "플롯: 전체 개요 평가"
    if turn.get("work_key") == "item-review":
        return "플롯: 항목 검토"
    return None


def _history_shapes(phase: int, *, wide: bool) -> list[OutlineLine]:
    if not wide:
        offset = (3, 11, 19)[phase]
        return [OutlineLine("." * offset + "::::" + "." * (21 - offset), ink="muted")]
    lines = []
    for group, lengths in enumerate(((7, 29, 20), (5, 22, 16), (7, 26, 18))):
        if group:
            lines.append(OutlineLine())
        for row, length in enumerate(lengths):
            offset = 2 if group == 1 and row == 0 else 3
            shape = "." * length
            if group == phase:
                shape = shape[:offset] + ":::" + shape[offset + 3:]
            lines.append(OutlineLine((" " * 7 if group == 1 else "") + shape, ink="muted"))
    return lines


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
    first_response: str | None = None
    dialogue: tuple[dict[str, object], ...] = ()
    queued_review: bool = False
    comparison_previous: bool = False
    feedback_proposal_id: str | None = None
    reference_count: int | None = None
    history_pending: bool = False
    history_phase: int = 0
    history_problem: str | None = None
    history_anchor: tuple[str, int] | None = None

    @property
    def _composer_available(self) -> bool:
        return self.mutable and not self.pending and not self.history_pending

    def paint(self, view: OutlineView, bounds: tuple[int, int], theme: MenuTheme, color: bool) -> OutlineFrame:
        columns, rows = bounds
        canvas = EditorCanvas(max(1, columns - 1), rows, theme, color)
        frame = OutlineFrame(canvas, (columns, rows), view)
        if rows < 9 or columns < 34:
            canvas.put(0, 0, "개요 도움말")
            canvas.put(1, 0, "개요 도움말 표시를 위해 창을 확대하세요. Esc로 종료")
            frame.keys["key\tescape"] = "close"
            return frame
        wide = frame.width >= 97 and rows >= 20
        footer = rows - 2
        canvas.put(0, 1, "개요 도움말: 전체 개요", frame.width, ink="accent", bold=True)
        status = status_label(view)
        if view.work_paused:
            status = "작업 마침. " + status
        canvas.put(1, 1, status, frame.width, bold=True)
        counts = view.counts
        counts_text = f"필수 {counts.required_remaining}  개선 {counts.improvement_remaining}  보류 {counts.deferred_remaining}"
        if wide:
            counts_text += ", " + evaluation_label(view)
        if view.structure.structured and view.actual_required_unmet:
            counts_text = counts_text + ", 필수 내용 미충족" if wide else (
                f"필수 {counts.required_remaining} I{counts.improvement_remaining} H{counts.deferred_remaining}, 내용 미충족"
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
            plot = OutlinePane("guide", plot_left, top, 35, footer)
            outline_left = 23 if self.todo_expanded else 1
            if self.todo_expanded:
                current = selected_todo(view, view.current_todo_id)
                visible = current is not None and self._current_work_title(plot, current.task)[1]
                self._paint_pane(frame, OutlinePane("todo", 1, top, 21, footer),
                                 current_work_visible=visible)
            for divider in (22, plot_left - 1) if self.todo_expanded else (plot_left - 1,):
                for row in range(top, footer):
                    canvas.put(row, divider, "│", 1, ink="divider")
            self._paint_pane(frame, OutlinePane(self.document_tab, outline_left, top, plot_left - outline_left - 1, footer))
            self._paint_pane(frame, plot)
        else:
            self._paint_pane(frame, OutlinePane(self.tab, 1, top, frame.width, footer))
        self._paint_footer(frame, wide)
        return frame

    def _paint_tabs(self, frame: OutlineFrame, wide: bool) -> None:
        conflict = frame.view.recovery == "conflict"
        if conflict:
            tabs = (("recovered", "복구됨", "F3"), ("original", "현재", "F4"))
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
                if not self.pending and not self.history_pending and not frame.view.work_paused:
                    frame.keys["key\tf5"] = "ask"

    def _paint_status(self, frame: OutlineFrame, wide: bool) -> int:
        view = frame.view
        canvas, width = frame.canvas, frame.width
        top = 4
        warnings = self.warnings
        history = history_warning_lines(self.history_warning, width, max_rows=1)
        compact_history = self.history_pending and not wide and self.tab == "guide" and self.picker is None
        # Keep room for the history status, a confirmed line, and the motion band.
        reserved = 8 if compact_history else 7 if self.history_pending and not wide else 6
        maximum = max(top, frame.bounds[1] - reserved)
        if top < maximum and (wide or view.restored_work or view.recovery != "ready"):
            label = work_label(view, compact=not wide)
            if wide and view.preset is not None:
                label += f" (유형: {ui_status_label(view.preset.value)})"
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
        left = frame.control(footer, 1, "[동작]", "actions", "F8", compact_key=compact)
        can_apply = view.preview_open and self.mutable
        if wide and self.locked:
            left = frame.control(footer, left, "[적용 불가]", "apply", enabled=False)
        elif wide:
            left = frame.control(footer, left, "[편집기에 적용]", "apply", "F9", enabled=can_apply)
        elif can_apply and self.tab == "draft":
            left = frame.control(footer, left, "[적용]", "apply", "F9", compact_key=True)
        frame.control(footer, left, "[닫기]", "close", "Esc", compact_key=compact)
        frame.keys.update({"key\tf8": "actions", "key\tescape": "close"})
        if can_apply:
            frame.keys["key\tf9"] = "apply"
        elif self.tab == "guide" and self._composer_available and not view.work_paused:
            frame.keys["key\tf9"] = "send"
        caption = "Tab / Shift+Tab 초점 전환, PgUp / PgDn 스크롤" if wide else "PgUp/PgDn 스크롤, Tab 초점 전환"
        frame.canvas.put(footer + 1, 1, caption, frame.width, ink="muted")

    def _paint_pane(self, frame: OutlineFrame, pane: OutlinePane, *, current_work_visible: bool = False) -> None:
        frame.panes.append(pane)
        if pane.name == "guide":
            self._paint_guide(frame, pane)
        elif pane.name == "todo":
            paint_todos(frame, pane, identity=self.selected_todo, focused=self.tab == pane.name,
                        scroll=self.scroll, reveal=self.reveal_todo, mutable=self.mutable, pending=self.pending,
                        current_work_visible=current_work_visible)
        elif pane.name in ("context", "sections", "warnings"):
            paint_information(frame, pane, focused=self.tab == pane.name, scroll=self.scroll,
                              warnings=self.warnings, history_warning=self.history_warning,
                              selected_section=self.selected_section, reveal_section=self.reveal_section,
                              mutable=self.mutable, pending=self.pending)
        else:
            self._paint_text(frame, pane)

    def _proposal_lines(self, view: OutlineView, width: int, item: OutlineEdit, status: str, *,
                        reason: str | None = None, linked: bool = False) -> list[OutlineLine]:
        active = view.proposed_edit is not None and view.proposed_edit.id == item.id
        # Status and processing capabilities are core facts. A retained card can
        # be pending in another work item while the current candidate differs.
        heading = "편집 제안" if active else {
            "pending": "이전 제안", "applied": "적용된 제안", "rejected": "제안 거절됨",
            "superseded": "대체된 제안", "expired": "만료된 제안",
        }.get(status, status)
        lines = wrapped(f"{heading}: {section_name(item.section, view)}", width, ink="accent" if active else "muted")
        if not linked:
            lines += wrapped("대화 기록 연결 확인 불가", width, ink="muted")
        lines += wrapped(item.message, width, ink="muted")
        if reason:
            lines += wrapped(f"처리 사유: {reason}", width, ink="muted")
        if item.original:
            lines += wrapped("현재 텍스트" if active else "당시 원문", width, ink="muted")
            lines += wrapped(item.original, width)
        elif not active:
            lines += wrapped("당시 원문 없음", width, ink="muted")
        lines += wrapped("제안된 텍스트", width, ink="muted")
        lines += wrapped(item.replacement, width)
        compare = "preview_edit" if active else f"compare_proposal:{item.id}"
        if active and self.mutable and not self.pending and not view.work_paused:
            lines += [OutlineLine(actions=(("apply_edit", "[제안 적용]"), (compare, "[미리보기]"))),
                      OutlineLine(actions=(("discuss", "[추가 논의]"), ("reject_edit", "[거절]")))]
        else:
            actions = [(compare, "[미리보기]")]
            if self.mutable and not self.pending and not view.work_paused:
                actions.append((f"discuss_proposal:{item.id}", "[추가 논의]"))
            lines.append(OutlineLine(actions=tuple(actions)))
        feedback = next((record for record in view.pending_feedback if record.proposal_id == item.id), None)
        if feedback is not None:
            label = "검토 실패 또는 미완료" if feedback.state == "failed" else (
                "후속 검토 중" if self.feedback_proposal_id == item.id else "후속 검토 대기"
            )
            lines += wrapped(label, width, ink="warning" if feedback.state == "failed" else "muted")
            if self.mutable and not self.pending and not view.work_paused:
                lines.append(OutlineLine(actions=((f"retry_feedback:{item.id}", "[다시 검토]"),)))
        if status in ("expired", "superseded") and not active:
            lines += wrapped("현재 작업에서 새 제안 요청", width, ink="muted")
        return lines

    def _plot_lines(self, view: OutlineView, width: int, record_rows: dict[str, int]) -> list[OutlineLine]:
        lines: list[OutlineLine] = []
        records = {record.id: record for record in view.proposal_history}
        shown: set[str] = set()
        feedback_shown: set[str] = set()
        guidance = view.guidance
        shown_guidance = False
        latest_start = None
        for turn in self.dialogue:
            first_line = len(lines)
            action = turn.get("action")
            action_proposal_id = turn.get("action_proposal_id")
            if action in ("applied", "rejected"):
                record = records.get(action_proposal_id) if isinstance(action_proposal_id, str) else None
                if record is not None:
                    if record.id in feedback_shown:
                        label = "나: 후속 검토 재시도"
                    else:
                        label = "나: 제안 적용" if action == "applied" else "나: 제안 거절"
                    feedback_shown.add(record.id)
                    lines += wrapped(label + f" ({section_name(record.edit.section, view)})", width, ink="muted")
                    if record.reason:
                        lines += wrapped(record.reason, width)
            elif action in ("start", "discuss"):
                label = "나: 작업 시작" if action == "start" else "나: 추가 논의"
                record = records.get(action_proposal_id) if isinstance(action_proposal_id, str) else None
                if record is not None:
                    label += f" ({section_name(record.edit.section, view)})"
                lines += wrapped(label, width, ink="muted")
            author = turn.get("text")
            if isinstance(author, str) and author:
                lines += wrapped("나: 전송됨" if turn.get("accepted") else "나: 미확인", width, ink="muted")
                lines += wrapped(author, width)
            message, question = turn.get("message"), turn.get("question")
            if guidance is not None and (message or question) and (
                guidance.response_id is not None and turn.get("response_id") == guidance.response_id
                or guidance.response_record_id is not None and turn.get("id") == guidance.response_record_id
            ):
                shown_guidance = True
                if view.discussion_restored:
                    lines += wrapped("이전 논의 이어가기", width, ink="muted")
            identity = turn.get("response_id") or turn.get("id")
            start = identity if turn.get("state") == "completed" and isinstance(identity, str) else None
            review_label = _independent_review_label(turn)
            if isinstance(message, str) and message:
                label = review_label or (
                    "플롯: 전체 개요 평가" if turn.get("phase") == "outline_review" else
                    "플롯: 후속 검토" if action in ("applied", "rejected") else "플롯"
                )
                lines += wrapped(label, width, ink="accent", response_start=start)
                lines += wrapped(message, width)
                start = None
            if isinstance(question, str) and question:
                lines += wrapped("플롯: 질문", width, ink="accent", response_start=start)
                lines += wrapped(question, width)
            elif not message and review_label:
                lines += wrapped(review_label, width, ink="accent")
            proposal_id = turn.get("proposal_id")
            if not self.history_pending and isinstance(proposal_id, str) and proposal_id in records:
                record = records[proposal_id]
                shown.add(record.id)
                lines += self._proposal_lines(view, width, record.edit, record.status, reason=record.reason, linked=True)
            metadata = turn.get("response_metadata")
            if isinstance(metadata, dict) and turn.get("state") == "completed" and (message or question):
                lines.extend(OutlineLine(row.text, footer=row) for row in response_footer_rows(metadata, width))
            if turn.get("state") in ("failed", "cancelled", "interrupted"):
                lines += wrapped("플롯: 요청 " + ui_status_label(str(turn["state"])), width, ink="warning")
                if isinstance(turn.get("error"), str):
                    lines += wrapped(turn["error"], width, ink="warning")
            if len(lines) != first_line:
                record_id = turn.get("id")
                if isinstance(record_id, str) and (self.history_pending or self.history_anchor is not None):
                    record_rows[record_id] = first_line
                latest_start = first_line
                lines.append(OutlineLine())
        if latest_start is not None and self.first_response == RESTORED_OUTLINE_START:
            lines[latest_start] = replace(lines[latest_start], response_start=RESTORED_OUTLINE_START)
        for author, message in self.transcript:
            lines += wrapped(author, width, ink="accent" if author == "플롯" else "muted")
            lines += wrapped(message, width)
            lines.append(OutlineLine())
        if self.submitted is None and guidance is not None and not shown_guidance and (
            view.discussion_restored or not self.transcript and not self.dialogue
        ):
            if view.discussion_restored:
                lines += wrapped("이전 논의 이어가기", width, ink="muted")
            lines += wrapped(guidance.message, width, response_start=guidance.response_id)
            if guidance.question:
                lines += wrapped(guidance.question, width)
            if guidance.response_metadata is not None:
                metadata = response_metadata_payload(guidance.response_metadata)
                lines.extend(OutlineLine(row.text, footer=row) for row in response_footer_rows(metadata, width))
        elif (
            not self.history_pending and self.submitted is None and not self.transcript
            and not self.dialogue and view.structure.blank
        ):
            lines += wrapped("아이디어를 한 줄 입력해\n시작하세요.", width)
        if self.history_pending:
            return lines
        for suggestion, label in ((view.preset_suggestion, "추천 유형"), (view.switch_suggestion, "유형 변경")):
            if suggestion is not None:
                lines += wrapped(f"{label}: {ui_status_label(suggestion.preset.value)}\n{suggestion.reason}", width)
        for record in view.proposal_history:
            if record.id not in shown:
                lines.append(OutlineLine())
                lines += self._proposal_lines(view, width, record.edit, record.status, reason=record.reason)
        if not records:
            item = view.proposed_edit or self.previous_edit
            if item is not None:
                lines += self._proposal_lines(view, width, item, self.previous_status)
        if self.submitted is not None:
            lines.append(OutlineLine())
            lines += wrapped("나: 전송됨" if self.accepted else "나: 전송 중", width, ink="muted")
            lines += wrapped(self.submitted, width)
        return lines

    def _current_work_title(self, pane: OutlinePane, task: str) -> tuple[list[OutlineLine], bool]:
        lines = wrapped(f"현재 작업: {task}", pane.width)
        capacity = max(0, min(pane.bottom - pane.top - 3, 1 if self.pending else 2))
        return lines[:capacity], len(lines) <= capacity

    def _paint_guide(self, frame: OutlineFrame, pane: OutlinePane) -> None:
        view = frame.view
        focus = self.target_scope or view.current_section or (
            view.guidance.focus.section if view.guidance and view.guidance.focus else None
        )
        current = selected_todo(view, view.current_todo_id) if not view.work_paused else None
        recommended = next((todo for todo in view.todos if todo.id == view.recommended_todo_id), None)
        field_row = pane.bottom - 2
        body_bottom = field_row
        record_rows = frame.guide_record_rows
        lines = self._plot_lines(view, pane.width, record_rows)
        header_rows = 0
        if recommended is not None and not self.history_pending:
            lines += wrapped(f"추천: {recommended.task} ({section_name(recommended.scope, view)})", pane.width, ink="muted")
            if view.recommendation_reason:
                lines += wrapped(view.recommendation_reason, pane.width)
            if self.mutable and not self.pending and not view.work_paused and "start" in view.actions_for_todo(recommended.id):
                lines.append(OutlineLine(actions=((f"start_recommended:{recommended.id}", "[추천 작업 시작]"),)))
        history_status = "이전 대화를 불러오는 중" if self.history_pending else self.history_problem
        title, _ = self._current_work_title(pane, current.task) if current else ([], False)
        wide = frame.width >= 97 and frame.bounds[1] >= 20
        reserved = 2 + (not wide or bool(lines)) if self.history_pending else 1 + bool(self.history_problem)
        task_in_heading = (
            current is not None and not wide and not self.pending
            and (not title or field_row - pane.top - 1 - len(title) < reserved)
        )
        heading = "플롯"
        if current is not None:
            heading = current.task if task_in_heading else f"플롯: {section_name(current.scope, view)}"
        elif focus:
            heading = f"플롯: {section_name(focus, view)}"
        if view.work_paused:
            heading += " (작업 마침)"
        frame.heading(pane, heading, focused=self.tab == pane.name)
        if title and not task_in_heading:
            # Keep current work available even when older dialogue is scrolled.
            for offset, line in enumerate(title, start=1):
                frame.canvas.put(pane.top + offset, pane.left, line.text, pane.width, ink="muted")
            pane = OutlinePane(pane.name, pane.left, pane.top + len(title), pane.width, pane.bottom)
        elif current is None and focus and not self.history_pending:
            header = wrapped(f"대상: {section_name(focus, view)}", pane.width, ink="accent")
            header_rows = len(header)
            lines = header + lines
        if self.queued_review:
            lines += wrapped("현재 작업 후 전체 재평가 예약", pane.width, ink="muted")
            lines.append(OutlineLine(actions=(("cancel_queued_review", "[예약 평가 취소]"),)))
        if view.work_paused and not self.pending:
            lines += [OutlineLine(actions=(("resume_work", "[작업 재개]"),))]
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
                              lines, self.scroll, previous_viewport=self.guide_viewport, first_response=self.first_response)
            for row in range(body_bottom, pane.bottom):
                frame.canvas.fill(pane.left, row, pane.width, 1, "surface")
            if hidden_evaluation:
                self._paint_hidden_evaluation(frame, pane, body_bottom, rows, summary)
                return
            indicator = "" if evaluating_in_view else waiting_spinner(self.motion_step) + " "
            frame.canvas.put(body_bottom, pane.left, indicator + self.pending_label,
                             pane.width, ink="accent", bold=True)
            if rows == 3:
                frame.canvas.put(body_bottom + 1, pane.left, "답변까지 입력 잠김", pane.width, ink="muted")
            for row, line in enumerate(summary, body_bottom + rows - 1):
                frame.canvas.put(row, pane.left, line, pane.width, ink="muted")
            self._composer_controls(frame, pane, pane.bottom - 1, "[보내기] 잠김", send_enabled=False)
            return
        body_top = pane.top + 1
        if history_status is not None and body_top < field_row:
            frame.canvas.put(body_top, pane.left, history_status, pane.width,
                             ink="accent" if self.history_pending else "warning")
            body_top += 1
            if self.history_pending:
                shapes = _history_shapes(self.history_phase, wide=wide)
                space = max(0, body_bottom - body_top - bool(lines))
                skeleton = shapes[:space]
                skeleton_top = body_bottom - len(skeleton) if lines or not wide else body_top
                for row, line in enumerate(skeleton, skeleton_top):
                    frame.canvas.put(row, pane.left, line.text, pane.width, ink=line.ink)
                body_bottom = skeleton_top
        elif field_row - pane.top >= 5:
            body_bottom -= 1
            frame.canvas.put(body_bottom, pane.left, "작업 마침" if view.work_paused else "편집 요청" if self.request_edit else "플롯에 답변",
                             pane.width, ink="muted")
        if self.history_anchor is not None:
            record_id, offset = self.history_anchor
            if record_id in record_rows:
                self.scroll["guide"] = header_rows + record_rows[record_id] + offset
        frame.paint_lines(OutlinePane("guide", pane.left, body_top, pane.width, body_bottom),
                          lines, self.scroll, first_response=self.first_response)
        if self.first_response == RESTORED_OUTLINE_START and not any(
            line.response_start == RESTORED_OUTLINE_START for line in lines
        ):
            frame.shown_response_start = RESTORED_OUTLINE_START
        if field_row <= pane.top:
            return
        composer_enabled = self._composer_available and not view.work_paused
        frame.paint_field(OutlinePane("guide", pane.left, field_row, pane.width, field_row + 1), self.reply,
                          editable=composer_enabled, focused=self.tab == pane.name, surface=True)
        send = "[보내기] 잠김" if self.history_pending else "[보내기]"
        self._composer_controls(frame, pane, field_row + 1, send,
                                send_enabled=composer_enabled and bool(self.reply.text.strip()))

    def _composer_controls(
        self, frame: OutlineFrame, pane: OutlinePane, row: int, send: str, *, send_enabled: bool,
    ) -> None:
        left = frame.control(row, pane.left, send, "send", right=pane.right, enabled=send_enabled)
        if self.reference_count is not None:
            frame.control(row, left, f"[참고 자료 {self.reference_count}개]", "references", right=pane.right)

    def _paint_hidden_evaluation(
        self, frame: OutlineFrame, pane: OutlinePane, top: int, rows: int, summary: list[str],
    ) -> None:
        minutes, seconds = divmod(self.elapsed, 60)
        prefix = f"{waiting_spinner(self.motion_step)} 경과 {minutes}:{seconds:02d} "
        title = self.operation_label
        if self.reference_count is not None and rows < 3:
            title = "평가 중: 편집 잠김"
        if cells(prefix + title) > pane.width:
            title = title.replace(" 전체", "")
        frame.canvas.put(top, pane.left, prefix + title, pane.width, ink="accent", bold=True)
        status = "답변까지 입력 잠김"
        if self.interrupting:
            status = "플롯 요청 중단 중…"
        elif self.submitted is not None and not self.accepted:
            status = "플롯에 전송 중"
        elif self.activity:
            status = progress_label(self.activity)
        elif self.reasoning_observed:
            status = "추론 확인됨"
        if rows >= 3:
            detail = f"편집 잠김: {status}" if self.reference_count is not None else status
            frame.canvas.put(top + 1, pane.left, detail, pane.width, ink="muted")
        if rows >= 4 and status != "답변까지 입력 잠김":
            frame.canvas.put(top + 2, pane.left, "답변까지 입력 잠김", pane.width, ink="muted")
        for row, line in enumerate(summary, top + rows - 1):
            frame.canvas.put(row, pane.left, line, pane.width, ink="muted")
        send = "[보내기] 잠김 (편집 잠김)" if self.reference_count is None else "[보내기] 잠김"
        self._composer_controls(frame, pane, pane.bottom - 1, send, send_enabled=False)

    def _paint_text(self, frame: OutlineFrame, pane: OutlinePane) -> None:
        view = frame.view
        names = {"draft": "작업 개요", "original": "시작 개요 (읽기 전용)",
                 "conversion": "변환 전 (읽기 전용)", "before": "변경 전 (읽기 전용)",
                 "after": "변경 후 (읽기 전용)", "recovered": "이전 임시 초안 (읽기 전용)"}
        name = "현재 원본 (읽기 전용)" if pane.name == "original" and view.recovery == "conflict" else names[pane.name]
        compact_draft = pane.name == "draft" and frame.bounds[0] < 100
        if pane.name in ("before", "after") and self.comparison_previous:
            name = "당시 원문 (읽기 전용)" if pane.name == "before" else "이전 문안 (읽기 전용)"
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
                    summaries = split_cells(", ".join(summaries), pane.width, wrap_words=True)
                shown = summaries[:available]
                for row, label in enumerate(shown, top):
                    frame.canvas.put(row, pane.left, label, pane.width, ink="muted")
                    frame.canvas.hit(row, pane.left, pane.width, "sections")
                top += len(shown)
                if pane.width >= 39 and top + 1 < pane.bottom:
                    top += 1
        elif pane.name in ("before", "after"):
            left = frame.control(top, pane.left, "[이전]", "before", selected=pane.name == "before", right=pane.right)
            frame.control(top, left, "[이후]", "after", selected=pane.name == "after", right=pane.right)
            top += 1
        if pane.name == "draft" and not view.preview_open:
            if view.can_preview:
                frame.control(top, pane.left, "[초안 열기]", "open_draft", enabled=self.mutable, right=pane.right)
                top += 1
            elif view.structure.blank:
                frame.canvas.put(top, pane.left, "플롯과 시작하세요(F2).", pane.width, ink="muted")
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
            for target, label in (("resume", "[이전 초안 재개]"), ("current", "[최신 버전으로 시작]"),
                                  ("cancel", "[취소]")):
                left = frame.control(top, left, label, "recovery:" + target)
            top += 1
        self._paint_pane(frame, OutlinePane(name, 1, top, frame.width, footer))



def waiting_spinner(step: int | None) -> str:
    return "" if step is None else "|/-\\"[step % 4]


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
    content = (f"{waiting_spinner(motion_step)} {title}", f"편집 잠김 (경과 {minutes}:{seconds:02d})",
               *((progress_label(activity),) if activity else ()), *extra)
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
