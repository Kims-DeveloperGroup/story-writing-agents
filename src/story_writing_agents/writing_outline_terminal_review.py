"""Review status, TODO navigation/detail, and context presentation for Outline Help."""

from __future__ import annotations

from .writing_outline import (
    OutlineSectionState, OutlineTodo, OutlineTodoEvidence, OutlineTodoStatus, OutlineView, OutlineWritingStatus,
    scope_label,
)
from .writing_ui_text import (
    display_notice, idea_author_evidence, outline_recommendation_text, outline_todo_text, status_label as ui_status_label,
)
from .writing_outline_terminal_layout import OutlineFrame, OutlineLine, OutlinePane, wrapped


_STATUS_LABELS = {
    OutlineWritingStatus.EVALUATION_NEEDED: "평가 필요",
    OutlineWritingStatus.IN_PROGRESS: "진행 중",
    OutlineWritingStatus.REQUIRED_DEFERRED: "필수 작업 보류",
    OutlineWritingStatus.REQUIRED_MET: "필수 충족 · 개선 가능",
    OutlineWritingStatus.COMPLETE: "완료",
}


def section_name(key: str | None, view: OutlineView | None = None) -> str:
    if key and view is not None and (view.structure.structured or "/" in key):
        label = next((state.label for state in view.section_states if state.section == key), None)
        return label or scope_label(key)
    return scope_label(key, structured=False) if key else "전체"


_FRESHNESS_LABELS = {
    "current": "최신 평가", "previous": "유효한 이전 평가", "stale": "평가 만료",
    "missing": "평가 없음", "insufficient": "평가 미완료",
}
_IDEA_LABELS = {
    "pending": "탐색 중", "focused": "집중 논의 중", "confirmed": "확정",
    "deferred": "보류", "rejected": "거절",
}


def idea_actions(view: OutlineView, identity: str) -> tuple[tuple[str, str], ...]:
    idea = next((item for item in view.working_context.ideas if item.id == identity), None)
    if idea is None:
        return ()
    options = {
        "pending": ("focus", "confirm", "defer", "reject"),
        "focused": ("confirm", "defer", "reject", "reopen"),
        "confirmed": ("reopen", "defer", "reject"),
        "deferred": ("reopen",),
        "rejected": ("reopen",),
    }
    labels = {"focus": "집중 논의", "confirm": "확정", "defer": "보류", "reject": "거절", "reopen": "다시 탐색"}
    return tuple((f"idea_decision:{identity}:{action}", labels[action]) for action in options[idea.status])


def evaluation_label(view: OutlineView) -> str:
    return "전체 평가 · " + _FRESHNESS_LABELS.get(view.evaluation_state, view.evaluation_state)


def status_label(view: OutlineView) -> str:
    status = _STATUS_LABELS[view.status]
    if view.evaluation_state == "insufficient":
        return "평가 미완료 · 평가 필요"
    if view.evaluation_state == "stale":
        return status + " · 이전 검토"
    return status


def work_label(view: OutlineView, *, compact: bool = False) -> str:
    if view.recovery == "conflict":
        return "원본 변경됨 · 초안 선택"
    if view.work_paused:
        return "작업 마침 · 임시 초안 유지"
    if any(item.area == "checkpoint" for item in view.persistence_notices):
        return "임시 초안 저장 실패 · 편집기에서 저장"
    if view.recovery == "unavailable":
        return "복구 미완료 · 편집기에서 저장"
    if view.restored_work:
        return "초안 복원됨 · 편집기에서 저장" if compact else "임시 초안 복원됨 · 편집기에서 저장"
    return "임시 초안 유지됨 · 편집기에서 저장" if view.preview_open else "임시 초안 · 편집기에서 저장"


def section_summary(state: OutlineSectionState, *, compact: bool = False, held: bool = False) -> str:
    counts = state.counts
    content = "미작성" if state.content_status in ("missing", "empty") else {
        OutlineWritingStatus.EVALUATION_NEEDED: "평가 필요",
        OutlineWritingStatus.IN_PROGRESS: "진행 중",
        OutlineWritingStatus.REQUIRED_DEFERRED: "보류",
        OutlineWritingStatus.REQUIRED_MET: "필수 충족",
        OutlineWritingStatus.COMPLETE: "완료",
    }[state.status]
    remaining = (("R", counts.required_remaining), ("I", counts.improvement_remaining),
                 ("H", counts.deferred_remaining))
    name = state.label or section_name(state.section)
    suffix = " ".join(f"{label}{count}" for label, count in remaining if count or not compact)
    freshness = _FRESHNESS_LABELS.get(state.review_state, state.review_state)
    if state.need is not None:
        need = "조건부 필수" if state.need == "conditional" else ui_status_label(state.need)
        details = (need, "작성됨" if state.content_status == "present" else "", content,
                   "보류" if held and content != "보류" else "",
                   "필수 내용 미충족" if state.actual_required_unmet else "",
                   "기록 불완전" if state.local_incomplete else "", freshness, suffix)
        return name + " · " + " · ".join(part for part in details if part)
    if compact:
        return " ".join(part for part in (name, content, suffix, freshness) if part)
    return f"{name}: {content} · {freshness} · {suffix}"


def selected_todo(view: OutlineView, identity: str | None) -> OutlineTodo | None:
    return next((todo for todo in view.todos if todo.id == identity), None)


def todo_text(view: OutlineView, todo: OutlineTodo) -> tuple[str, str]:
    return outline_todo_text(
        todo.id, todo.issue_key, todo.scope, section_name(todo.scope, view), todo.task, todo.reason,
        legacy_section_status=(view.structure.structural_status(todo.scope)
                               if not view.structure.structured and view.evaluation_state == "current" else None),
    )


def recommendation_text(view: OutlineView, todo: OutlineTodo, display_reason: str) -> str | None:
    reason = view.recommendation_reason
    if view.review.recommended_todo_id == todo.id and view.review.recommendation_reason:
        return reason
    return outline_recommendation_text(reason, todo.reason, display_reason)


def todo_actions(view: OutlineView, identity: str | None, *, mutable: bool, pending: bool) -> tuple[tuple[str, str], ...]:
    todo = selected_todo(view, identity)
    if todo is None or not mutable:
        return ()
    labels = {
        "start": "시작", "complete": "완료", "defer": "보류", "exclude": "제외",
        "reopen": "다시 열기", "keep_detail": "세부 내용 유지", "omit_optional": "선택 사항 생략",
    }
    return tuple(
        ("todo_" + action, labels[action]) for action in view.actions_for_todo(todo.id)
        if action != "start" or not pending and not view.work_paused
    )


def _todo_groups(view: OutlineView) -> dict[str, list[OutlineTodo]]:
    scopes = tuple(dict.fromkeys(("overall", *(state.section for state in view.section_states),
                                  *(todo.scope for todo in view.todos))))
    grouped: dict[str, list[OutlineTodo]] = {scope: [] for scope in scopes}
    for todo in view.todos:
        grouped[todo.scope].append(todo)
    return grouped


def ordered_todos(view: OutlineView) -> tuple[OutlineTodo, ...]:
    return tuple(todo for group in _todo_groups(view).values() for todo in group)


def _group_summary(todos: list[OutlineTodo], statuses: dict[str, OutlineTodoStatus]) -> str:
    remaining = [todo for todo in todos if statuses[todo.id] in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED)]
    required = sum(todo.importance == "required" for todo in remaining)
    improvement = len(remaining) - required
    held = sum(statuses[todo.id] is OutlineTodoStatus.DEFERRED for todo in remaining)
    counts = " ".join(f"{label}{value}" for label, value in (("R", required), ("I", improvement)) if value)
    if not remaining:
        return "남은 항목 없음"
    if held == len(remaining):
        return counts + "개 보류"
    return counts + (f" H{held}" if held else "")


def _evidence_lines(view: OutlineView, evidence: OutlineTodoEvidence, width: int) -> list[OutlineLine]:
    if isinstance(evidence, str):
        return wrapped(f"근거: {evidence}", width)
    lines = []
    for item in evidence or ():
        lines += wrapped(f"근거 · {section_name(item.section, view)}: {item.quote}", width)
    return lines


def paint_todos(frame: OutlineFrame, pane: OutlinePane, *, identity: str | None, focused: bool,
                scroll: dict[str, int], reveal: bool, mutable: bool, pending: bool) -> None:
    view = frame.view
    frame.heading(pane, "항목과 할 일", focused=focused)
    lines: list[OutlineLine] = []
    statuses = dict(view.todo_statuses)
    groups = _todo_groups(view)
    previous_scope = None
    for todo in (todo for group in groups.values() for todo in group):
        if todo.scope != previous_scope:
            label = f"{section_name(todo.scope, view)} · {_group_summary(groups[todo.scope], statuses)}"
            lines += wrapped(label, pane.width, ink="muted")
            previous_scope = todo.scope
        status = statuses[todo.id]
        selected = todo.id == identity
        marker = ">" if selected else " "
        importance = "R" if todo.importance == "required" else "I"
        task, reason = todo_text(view, todo)
        label = f"{marker} {importance} {task}"
        lines += wrapped(label, pane.width, target=f"todo:{todo.id}", ink="accent" if selected else "ink")
        status_text = "보류됨" if status is OutlineTodoStatus.DEFERRED else ui_status_label(status.value)
        roles = [label for present, label in ((selected, "선택"), (todo.id == view.current_todo_id, "현재"),
                                              (todo.id == view.recommended_todo_id, "추천")) if present]
        lines += wrapped("  " + " · ".join((status_text, *roles)), pane.width, target=f"todo:{todo.id}", ink="muted")
        if selected:
            work_type = "창작 결정" if todo.work_type == "decision" else "작성"
            lines += wrapped(f"중요도: {ui_status_label(todo.importance)} · {work_type}\n사유: {reason}", pane.width)
            for issue_key in todo.prerequisite_issue_keys:
                prerequisite = next((item for item in view.todos if item.issue_key == issue_key), None)
                if prerequisite is not None:
                    prerequisite_task, _ = todo_text(view, prerequisite)
                    lines += wrapped(f"선행 결정 · {prerequisite_task} · {ui_status_label(statuses[prerequisite.id].value)}",
                                     pane.width, target=f"todo:{prerequisite.id}")
            if todo.scope_excess:
                lines += wrapped("범위 초과" + (" · 세부 내용 유지 승인" if todo.author_decision and todo.author_decision.action == "keep_detail" else ""),
                                 pane.width, ink="warning")
            if todo.id == view.recommended_todo_id and view.recommendation_reason:
                lines += wrapped(f"추천 이유: {recommendation_text(view, todo, reason)}", pane.width)
            lines += _evidence_lines(view, todo.evidence, pane.width)
            if todo.related_sections:
                lines += wrapped("관련: " + ", ".join(section_name(key, view) for key in todo.related_sections), pane.width)
            decision = todo.author_decision
            lines += wrapped("작성자: " + (f"{ui_status_label(decision.action)} · {decision.reason or '사유 없음'}"
                                            if decision else "결정 없음"), pane.width)
            if todo.decision_history:
                lines += wrapped("이전 결정", pane.width, ink="muted")
                for prior in todo.decision_history:
                    lines += wrapped(f"{ui_status_label(prior.action)} · {prior.reason or '사유 없음'}", pane.width, ink="muted")
            if todo.reopen_suggestion:
                lines += wrapped(f"재검토: {todo.reopen_suggestion.reason}", pane.width, ink="warning")
                lines += _evidence_lines(view, todo.reopen_suggestion.evidence, pane.width)
            available = todo_actions(view, identity, mutable=mutable, pending=pending)
            actions = tuple((target, f"[{label}]") for target, label in available)
            lines.extend(OutlineLine(actions=actions[index:index + 2]) for index in range(0, len(actions), 2))
            lines.append(OutlineLine())
    if not lines:
        lines = wrapped("할 일 없음." if view.evaluation_state != "current" else "남은 할 일 없음.", pane.width)
    frame.paint_lines(OutlinePane("todo", pane.left, pane.top + 1, pane.width, pane.bottom), lines, scroll,
                      reveal=f"todo:{identity}" if reveal else None)


def paint_information(frame: OutlineFrame, pane: OutlinePane, *, focused: bool, scroll: dict[str, int],
                      warnings: list[str], history_warning: str, selected_section: str | None = None,
                      reveal_section: bool = False, mutable: bool = False, pending: bool = False) -> None:
    view = frame.view
    if pane.name == "context":
        frame.heading(pane, "작업 맥락", focused=focused)
        context = view.working_context
        lines = wrapped(f"의도: {context.intent or '미정'}", pane.width)
        for idea in context.ideas:
            lines += wrapped(f"{_IDEA_LABELS[idea.status]} · {idea.text}", pane.width, ink="accent")
            if idea.source_scope:
                lines += wrapped(f"대상 · {section_name(idea.source_scope, view)}", pane.width)
            lines += wrapped(f"사유: {idea.reason}", pane.width)
            if idea.author_evidence:
                lines += wrapped(f"작성자 근거: {idea_author_evidence(idea.author_evidence, idea.id)}", pane.width)
            if idea.history:
                lines += wrapped("이전 결정", pane.width, ink="muted")
                for prior in idea.history:
                    lines += wrapped(f"{_IDEA_LABELS[prior.status]} · {prior.text}\n{prior.reason}", pane.width)
                    if prior.author_evidence:
                        lines += wrapped(idea_author_evidence(prior.author_evidence, idea.id), pane.width, ink="muted")
            if mutable:
                lines.append(OutlineLine(actions=((f"idea:{idea.id}", "[아이디어 결정]"),)))
            lines.append(OutlineLine())
        for question in context.open_questions:
            lines += wrapped(f"미해결 질문: {question}", pane.width)
        lines += wrapped(f"다음 방향: {context.next_direction or '미정'}", pane.width)
        if mutable and not pending and not view.work_paused:
            lines.append(OutlineLine(actions=(("correct_context", "[플롯으로 수정]"),)))
    elif pane.name == "sections":
        if view.structure.structured:
            _paint_structured_sections(frame, pane, focused=focused, scroll=scroll,
                                       selected=selected_section, reveal=reveal_section)
            return
        frame.heading(pane, "항목 상태 · 읽기 전용", focused=focused)
        parts = [status_label(view), evaluation_label(view)]
        if view.evaluated_sha256:
            parts.append(f"평가 자료: {view.evaluated_sha256}")
        if view.review.evaluation:
            parts.append(view.review.evaluation.detail_observation)
        assessments = {item.section: item for item in view.assessment}
        for state in view.section_states:
            parts.append(section_summary(state))
            item = assessments.get(state.section)
            if state.reviewed_revision is not None:
                parts.append(f"검토 시점 · 작업 리비전 {state.reviewed_revision}")
            if state.review_reason:
                parts.append(display_notice(state.review_reason))
            if item:
                parts.append(item.reason)
                if item.evidence:
                    parts.append(f"근거: {item.evidence}")
        lines = [line for part in parts for line in wrapped(part, pane.width)]
    else:
        frame.heading(pane, "경고", focused=focused)
        parts = list(warnings)
        if history_warning:
            parts.append(history_warning)
        lines = [line for part in parts for line in wrapped(part, pane.width, ink="warning")]
        if any(item.retryable for item in view.persistence_notices):
            lines.append(OutlineLine(actions=(("retry", "[임시 작업 다시 저장]"),)))
    frame.paint_lines(OutlinePane(pane.name, pane.left, pane.top + 1, pane.width, pane.bottom), lines, scroll)


def _paint_structured_sections(frame: OutlineFrame, pane: OutlinePane, *, focused: bool,
                               scroll: dict[str, int], selected: str | None, reveal: bool) -> None:
    view = frame.view
    frame.heading(pane, "항목 상태 · ↑↓ / Enter", focused=focused)
    lines = wrapped(evaluation_label(view), pane.width, ink="muted")
    assessments = {item.section: item for item in view.assessment}
    statuses = dict(view.todo_statuses)
    for state in view.section_states:
        active = state.section == selected
        target = f"section:{state.section}"
        label = section_summary(state, held=view.structure.is_deferred(state.section))
        lines += wrapped(("> " if active else "  ") + label, pane.width, target=target,
                         ink="accent" if active else "ink")
        if state.section == "overall":
            if view.evaluation_state == "stale":
                lines += wrapped("현재 원문 또는 검토 조건이 변경되어 전체 평가 갱신이 필요합니다.", pane.width, ink="warning")
            if view.evaluated_sha256:
                lines += wrapped(f"평가 자료: {view.evaluated_sha256}", pane.width)
            if view.review.evaluation:
                lines += wrapped(view.review.evaluation.detail_observation, pane.width)
        if active:
            if state.reviewed_revision is not None:
                lines += wrapped(f"검토 시점 · 작업 리비전 {state.reviewed_revision}", pane.width)
            if state.reviewed_sha256 and state.section != "overall":
                lines += wrapped(f"검토 자료 · {state.reviewed_sha256}", pane.width, ink="muted")
            if state.review_reason:
                lines += wrapped(display_notice(state.review_reason), pane.width, ink="warning")
            if view.optional_action(state.section) == "reopen":
                lines += wrapped("의도적으로 생략됨. 동작에서 선택적 집필을 다시 여세요.", pane.width)
            assessment = assessments.get(state.section)
            if state.rule and (assessment is None or not assessment.reason.startswith(state.rule)):
                lines += wrapped(f"규칙: {state.rule}", pane.width)
            if assessment:
                lines += wrapped(assessment.reason, pane.width)
                if assessment.evidence:
                    lines += wrapped(f"근거: {assessment.evidence}", pane.width)
            related = (
                todo for todo in view.todos
                if statuses[todo.id] in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED)
                and (todo.scope == state.section or todo.id in state.related_todo_ids)
            )
            for todo in related:
                task, _ = todo_text(view, todo)
                lines += wrapped(f"할 일 · {section_name(todo.scope, view)} · {task}", pane.width,
                                 target=f"todo:{todo.id}", ink="muted")
            lines.append(OutlineLine())
    frame.paint_lines(OutlinePane("sections", pane.left, pane.top + 1, pane.width, pane.bottom),
                      lines, scroll, reveal=f"section:{selected}" if reveal else None)
