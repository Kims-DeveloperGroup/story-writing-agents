"""Review status, TODO navigation/detail, and context presentation for Outline Help."""

from __future__ import annotations

from .writing_outline import (
    OutlineSectionState, OutlineTodo, OutlineTodoEvidence, OutlineTodoStatus, OutlineView, OutlineWritingStatus,
)
from .writing_outline_terminal_layout import OutlineFrame, OutlineLine, OutlinePane, wrapped


_STATUS_LABELS = {
    OutlineWritingStatus.EVALUATION_NEEDED: "Evaluation needed",
    OutlineWritingStatus.IN_PROGRESS: "In progress",
    OutlineWritingStatus.REQUIRED_DEFERRED: "Required work held",
    OutlineWritingStatus.REQUIRED_MET: "Required met · Improvements possible",
    OutlineWritingStatus.COMPLETE: "Complete",
}


def section_name(key: str | None) -> str:
    return key.replace("_", " ").title() if key else "Overall"


def status_label(view: OutlineView) -> str:
    status = _STATUS_LABELS[view.status]
    if view.evaluation_state == "insufficient":
        return "Evaluation incomplete · Evaluation needed"
    if view.evaluation_state == "stale":
        return status + " · Stale review"
    return status


def work_label(view: OutlineView, *, compact: bool = False) -> str:
    if view.recovery == "conflict":
        return "Source changed · Choose a draft"
    if any(item.area == "checkpoint" for item in view.persistence_notices):
        return "Temporary draft storage failed · Save in editor"
    if view.recovery == "unavailable":
        return "Recovery incomplete · Save in editor"
    if view.restored_work:
        return "Restored draft · Save in editor" if compact else "Restored temporary draft · Save in editor"
    return "Temporary draft kept · Save in editor" if view.preview_open else "Temporary draft · Save in editor"


def section_summary(state: OutlineSectionState, *, compact: bool = False) -> str:
    counts = state.counts
    content = "unwritten" if state.content_status in ("missing", "empty") else {
        OutlineWritingStatus.EVALUATION_NEEDED: "evaluate",
        OutlineWritingStatus.IN_PROGRESS: "in progress",
        OutlineWritingStatus.REQUIRED_DEFERRED: "held",
        OutlineWritingStatus.REQUIRED_MET: "met",
        OutlineWritingStatus.COMPLETE: "complete",
    }[state.status]
    remaining = (("R", counts.required_remaining), ("I", counts.improvement_remaining),
                 ("H", counts.deferred_remaining))
    if compact:
        suffix = " ".join(f"{label}{count}" for label, count in remaining if count)
        return " ".join(part for part in (section_name(state.section), content, suffix) if part)
    return f"{section_name(state.section)}: {content} · " + " ".join(
        f"{label}{count}" for label, count in remaining
    )


def selected_todo(view: OutlineView, identity: str | None) -> OutlineTodo | None:
    return next((todo for todo in view.todos if todo.id == identity), None)


def todo_actions(view: OutlineView, identity: str | None, *, mutable: bool, pending: bool) -> tuple[tuple[str, str], ...]:
    todo = selected_todo(view, identity)
    if todo is None or not mutable:
        return ()
    status = dict(view.todo_statuses)[todo.id]
    if status is OutlineTodoStatus.OPEN:
        choices = [("todo_complete", "Complete"), ("todo_defer", "Hold"), ("todo_exclude", "Exclude")]
        if not pending:
            choices.insert(0, ("todo_start", "Start"))
        return tuple(choices)
    return (("todo_reopen", "Reopen"),)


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
        return "0 left"
    if held == len(remaining):
        return counts + " held"
    return counts + (f" H{held}" if held else "")


def _evidence_lines(evidence: OutlineTodoEvidence, width: int) -> list[OutlineLine]:
    if isinstance(evidence, str):
        return wrapped(f"Evidence: {evidence}", width)
    lines = []
    for item in evidence or ():
        lines += wrapped(f"Evidence · {section_name(item.section)}: {item.quote}", width)
    return lines


def paint_todos(frame: OutlineFrame, pane: OutlinePane, *, identity: str | None, focused: bool,
                scroll: dict[str, int], reveal: bool, mutable: bool, pending: bool) -> None:
    view = frame.view
    frame.heading(pane, "Items and TODOs", focused=focused)
    lines: list[OutlineLine] = []
    statuses = dict(view.todo_statuses)
    groups = _todo_groups(view)
    previous_scope = None
    for todo in (todo for group in groups.values() for todo in group):
        if todo.scope != previous_scope:
            label = f"{section_name(todo.scope)} · {_group_summary(groups[todo.scope], statuses)}"
            lines += wrapped(label, pane.width, ink="muted")
            previous_scope = todo.scope
        status = statuses[todo.id]
        selected = todo.id == identity
        marker = ">" if selected else " "
        importance = "R" if todo.importance == "required" else "I"
        current = " · Current" if todo.id == view.current_todo_id else (
            " · Next" if todo.id == view.recommended_todo_id else ""
        )
        label = f"{marker} {importance} {todo.task}"
        lines += wrapped(label, pane.width, target=f"todo:{todo.id}", ink="accent" if selected else "ink")
        status_text = "Held" if status is OutlineTodoStatus.DEFERRED else status.value.title()
        lines += wrapped(f"  {status_text}{current}", pane.width, target=f"todo:{todo.id}", ink="muted")
        if selected:
            lines += wrapped(f"Importance: {todo.importance}\nReason: {todo.reason}", pane.width)
            lines += _evidence_lines(todo.evidence, pane.width)
            if todo.related_sections:
                lines += wrapped("Related: " + ", ".join(map(section_name, todo.related_sections)), pane.width)
            decision = todo.author_decision
            lines += wrapped("Writer: " + (f"{decision.action} · {decision.reason or 'No reason'}"
                                            if decision else "No decision"), pane.width)
            if todo.reopen_suggestion:
                lines += wrapped(f"Reconsider: {todo.reopen_suggestion.reason}", pane.width, ink="warning")
                lines += _evidence_lines(todo.reopen_suggestion.evidence, pane.width)
            available = todo_actions(view, identity, mutable=mutable, pending=pending)
            actions = tuple((target, f"[{label}]") for target, label in available)
            lines.extend(OutlineLine(actions=actions[index:index + 2]) for index in range(0, len(actions), 2))
            lines.append(OutlineLine())
    if not lines:
        lines = wrapped("No TODOs yet." if view.evaluation_state != "current" else "No remaining TODOs.", pane.width)
    frame.paint_lines(OutlinePane("todo", pane.left, pane.top + 1, pane.width, pane.bottom), lines, scroll,
                      reveal=f"todo:{identity}" if reveal else None)


def paint_information(frame: OutlineFrame, pane: OutlinePane, *, focused: bool, scroll: dict[str, int],
                      warnings: list[str], history_warning: str) -> None:
    view = frame.view
    if pane.name == "context":
        frame.heading(pane, "Working context · Read only", focused=focused)
        context = view.working_context
        parts = [f"Intent: {context.intent or 'Undecided'}"]
        for idea in context.ideas:
            parts.append(f"{idea.status.title()}: {idea.text}\nReason: {idea.reason}")
            if idea.author_evidence:
                parts.append(f"Author evidence: {idea.author_evidence}")
        parts.extend(f"Open question: {question}" for question in context.open_questions)
        parts.append(f"Next direction: {context.next_direction or 'Undecided'}")
        lines = [line for part in parts for line in wrapped(part, pane.width)]
        lines.append(OutlineLine(actions=(("correct_context", "[Correct with Plot]"),)))
    elif pane.name == "sections":
        frame.heading(pane, "Section status · Read only", focused=focused)
        parts = [status_label(view)]
        if view.evaluated_sha256:
            parts.append(f"Evaluation source: {view.evaluated_sha256}")
        if view.review.evaluation:
            parts.append(view.review.evaluation.overall_observation)
        assessments = {item.section: item for item in view.assessment}
        for state in view.section_states:
            parts.append(section_summary(state))
            item = assessments.get(state.section)
            if item:
                parts.append(item.reason)
                if item.evidence:
                    parts.append(f"Evidence: {item.evidence}")
        lines = [line for part in parts for line in wrapped(part, pane.width)]
    else:
        frame.heading(pane, "Warnings", focused=focused)
        parts = list(warnings)
        if history_warning:
            parts.append(history_warning)
        lines = [line for part in parts for line in wrapped(part, pane.width, ink="warning")]
        if any(item.retryable for item in view.persistence_notices):
            lines.append(OutlineLine(actions=(("retry", "[Retry checkpoint]"),)))
    frame.paint_lines(OutlinePane(pane.name, pane.left, pane.top + 1, pane.width, pane.bottom), lines, scroll)
