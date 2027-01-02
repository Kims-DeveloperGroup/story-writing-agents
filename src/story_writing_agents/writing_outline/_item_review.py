"""Plan and reconcile version-qualified review of named outline items."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

from ._catalog import FIELD_SPEC_REVISION
from ._document import OutlineStructure, scope_label, substantive_evidence, within_scope
from ._references import text_digest
from ._review_display import OutlineReviewJudgment
from ._review import (
    OutlineItemReview, OutlineItemReviewFinding, OutlineItemReviewResult,
    OutlineReviewState, OutlineScopeReview, OutlineTodo, evaluation_rule_current, omitted_optional_scopes,
    scope_is_omitted, scope_keys, scope_version, scope_versions, todo_status, update_review, validate_scope_assessments,
    OutlineTodoStatus,
)


@dataclass(frozen=True, slots=True)
class ItemReviewPlan:
    scopes: tuple[str, ...]
    current: tuple[str, ...]
    current_todo_id: str | None
    relationship_required: bool
    basis: tuple[tuple[str, str], ...]
    retained_relationship: bool = False


def _roots(scopes: Iterable[str]) -> tuple[str, ...]:
    keys = tuple(dict.fromkeys(scopes))
    return tuple(key for key in keys if not any(key != parent and within_scope(key, parent) for parent in keys))


def _under(scope: str, roots: Iterable[str]) -> bool:
    return any(within_scope(scope, root) for root in roots)


def _overlap(scopes: Iterable[str], roots: tuple[str, ...]) -> bool:
    return any(within_scope(key, root) or within_scope(root, key) for key in scopes for root in roots)


def _reviewable(review: OutlineReviewState, structure: OutlineStructure) -> tuple[str, ...]:
    omitted = omitted_optional_scopes(review.todos, structure)
    return tuple(key for key in scope_keys(structure) if not (
        structure.is_deferred(key) or scope_is_omitted(key, omitted)
    ))


def assessment_scopes(structure: OutlineStructure, scope: str) -> tuple[str, ...]:
    return tuple(key for key in scope_keys(structure) if within_scope(key, scope) and (
        (target := structure.target(key)) is None or target.kind not in ("group", "fixed_group")
    ))


def _unclassified_text(structure: OutlineStructure, text: str) -> dict[str, tuple[str, ...]]:
    fragments: dict[str, list[str]] = {}
    for item in structure.unclassified:
        fragments.setdefault(item.scope, []).append(text[item.start:item.end].strip())
    return {scope: tuple(parts) for scope, parts in fragments.items()}


def changed_items(
    before: OutlineStructure, after: OutlineStructure, before_text: str, after_text: str,
) -> tuple[str, ...]:
    """Use the changed logical item and keep aggregate targets for membership changes."""
    if after.preset is None:
        return ()
    keys = scope_keys(after)
    if not after.structured:
        return tuple(key for key in keys if before.scope_text(key) != after.scope_text(key))

    # An individual field is an item. Adding or removing a record alters its
    # parent's membership, and modifying non-field prose belongs to its section.
    old = {item.key: item for item in before.targets}
    new = {item.key: item for item in after.targets}
    old_notes = _unclassified_text(before, before_text)
    new_notes = _unclassified_text(after, after_text)
    roots = [scope for scope in keys if old_notes.get(scope) != new_notes.get(scope)]
    for key, record in new.items():
        if record.kind == "record" and key not in old and record.start is not None:
            roots.append(key)
    for key, record in old.items():
        if record.kind == "record" and key not in new and record.parent in keys:
            roots.append(record.parent)
    for key, target in new.items():
        if target.kind == "group":
            prior_members = tuple(item.key for item in before.targets
                                  if item.kind == "record" and item.parent == key)
            members = tuple(item.key for item in after.targets
                            if item.kind == "record" and item.parent == key)
            if prior_members != members and set(prior_members) == set(members):
                roots.append(key)
        elif target.kind == "field" and before.scope_text(key) != after.scope_text(key):
            roots.append(key)
    for key in keys:
        if key not in new and not _overlap((key,), tuple(roots)) and before.scope_text(key) != after.scope_text(key):
            roots.append(key)
    return _roots(roots)


def track_item_changes(
    review: OutlineReviewState, before: OutlineStructure, after: OutlineStructure, before_text: str, after_text: str,
) -> OutlineReviewState:
    available = scope_keys(after)
    pending = tuple(key for key in review.changed_items if key in available)
    changes = changed_items(before, after, before_text, after_text)
    return require_item_review(replace(review, changed_items=pending), changes)


def require_item_review(review: OutlineReviewState, scopes: tuple[str, ...]) -> OutlineReviewState:
    return replace(review, changed_items=_roots((*review.changed_items, *scopes)))


def _versions_match(structure: OutlineStructure, sources: tuple[tuple[str, str], ...]) -> bool:
    return all(scope_version(structure, key) == digest for key, digest in sources)


def _valid_assessments(
    review: OutlineReviewState, structure: OutlineStructure,
) -> dict[str, OutlineScopeReview]:
    return {item.assessment.section: item for item in review.scope_reviews
            if item.rule_version == FIELD_SPEC_REVISION and item.invalidated_reason is None
            and _versions_match(structure, item.source_versions)}


def _complete(review: OutlineReviewState, structure: OutlineStructure, scope: str) -> bool:
    available = tuple(entry for entry in _reviewable(review, structure) if within_scope(entry, scope))
    complete_assessments = tuple(key for key in assessment_scopes(structure, scope) if key in available)
    if not complete_assessments:
        return False
    valid = _valid_assessments(review, structure)
    if not set(complete_assessments) <= valid.keys():
        return False
    evaluation = review.evaluation
    if evaluation is not None and evaluation_rule_current(evaluation, structure) and all(
        valid[key].outline_sha256 == evaluation.outline_sha256 for key in complete_assessments
    ):
        return True
    return any(result.rule_version == FIELD_SPEC_REVISION and any(
        row.coverage == "complete" and within_scope(scope, row.scope) and _versions_match(structure, row.source_versions)
        for row in result.items
    ) for result in reversed(review.item_review_results))


def _todo_scopes(todo: OutlineTodo) -> tuple[str, ...]:
    return _roots(key for key in (todo.scope, *todo.related_sections) if key != "overall")


def current_review_scopes(
    review: OutlineReviewState, structure: OutlineStructure, todo_id: str | None,
) -> tuple[str, ...]:
    todo = next((item for item in review.todos if item.id == todo_id), None)
    if todo is None:
        return ()
    available = _reviewable(review, structure)
    return tuple(key for key in _todo_scopes(todo) if key in available)


def _last_relationship(
    review: OutlineReviewState, current: tuple[str, ...], identity: str | None, basis: tuple[tuple[str, str], ...],
) -> OutlineItemReviewResult | None:
    return next((item for item in reversed(review.item_review_results)
                 if item.current_todo_id == identity and item.current == current and item.relationship is not None
                 and item.rule_version == FIELD_SPEC_REVISION and item.basis == basis), None)


def _relationship_decision_version(review: OutlineReviewState, current: tuple[str, ...]) -> str:
    context = review.working_context
    ideas = tuple(sorted(
        (idea.id, idea.status, idea.text, idea.source_scope, idea.author_evidence)
        for idea in context.ideas if idea.status in ("confirmed", "rejected")
        and (idea.source_scope is None or _overlap((idea.source_scope,), current))
    ))
    decisions = tuple(sorted(
        (todo.id, todo.author_decision.action, todo.author_decision.reason)
        for todo in review.todos if todo.author_decision is not None
        and _overlap((todo.scope, *todo.related_sections), current)
    ))
    return text_digest(repr((context.intent, ideas, decisions)))


def retained_applied_relationship(todo: OutlineTodo, structure: OutlineStructure, review: OutlineReviewState) -> bool:
    """Reuse only the exact current relationship on a verified decision basis."""
    current = current_review_scopes(review, structure, todo.id)
    if len(current) < 2 or current != _todo_scopes(todo):
        return False
    latest = _last_relationship(review, current, todo.id, scope_versions(structure, current))
    return bool(latest is not None and latest.relationship.coverage == "complete"
                and latest.decision_version == _relationship_decision_version(review, current))


def pending_item_review(
    review: OutlineReviewState, structure: OutlineStructure,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if not review.changed_items and not review.item_review_results:
        return (), ()
    available = _reviewable(review, structure)
    current = current_review_scopes(review, structure, review.current_todo_id)
    candidates = tuple(dict.fromkeys((
        *review.changed_items,
        *(row.scope for result in review.item_review_results for row in result.items
          if row.coverage == "complete"),
    )))
    changed = _roots(key for key in candidates if key in available and not _complete(review, structure, key))
    last = _last_relationship(review, current, review.current_todo_id, scope_versions(structure, current))
    unfinished_relationship = last is not None and last.relationship.coverage == "insufficient"
    return changed, current if unfinished_relationship or _overlap(changed, current) else ()


def plan_item_review(
    review: OutlineReviewState, structure: OutlineStructure, mode: str, *,
    applied: tuple[str, ...] = (), todo_id: str | None = None, retry_applied: bool = False,
    retry_relationship: bool = False,
) -> ItemReviewPlan:
    selected = todo_id if applied else review.current_todo_id
    current = current_review_scopes(review, structure, selected)
    changed, eligible = pending_item_review(review, structure)
    basis = scope_versions(structure, current)
    last = _last_relationship(review, current, selected, basis)
    retry = last is not None and last.relationship.coverage == "insufficient"
    if applied:
        roots = _roots(key for key in (*applied, *current) if not retry_applied or not _complete(review, structure, key))
    elif mode == "current":
        roots = _roots(root for root in eligible if not retry or not _complete(review, structure, root))
    else:
        roots = _roots(root for root in changed if not _complete(review, structure, root))
    used = _reviewable(review, structure)
    requested = tuple(key for key in roots if key in used)
    relationship = len(current) > 1 and bool(
        applied or mode == "current" and eligible or mode == "changed" and _overlap(requested, current)
    )
    relationship_current = last is not None and last.relationship.coverage == "complete"
    retained_relationship = relationship and retry_relationship and relationship_current
    if relationship_current and (retained_relationship or not applied and not requested):
        relationship = False
    return ItemReviewPlan(requested, current, selected, relationship, basis, retained_relationship)


def item_review_covers_work(
    result: OutlineItemReviewResult, todo: OutlineTodo, *, retained_relationship: bool = False,
) -> bool:
    """Require the accepted scope and relationship findings for one exact task."""
    if result.current_todo_id != todo.id:
        return False
    targets = _todo_scopes(todo)
    if not targets:
        return False
    if todo.scope == "overall" or len(targets) > 1:
        assessed = result.relationship is not None and result.relationship.coverage == "complete"
        combined = retained_relationship and any(item.coverage == "complete" for item in result.items)
        return (assessed or combined) and all(_under(target, result.current) for target in targets)
    return any(item.coverage == "complete" and _under(targets[0], (item.scope,)) for item in result.items)


def applied_review_complete(
    review: OutlineReviewState, structure: OutlineStructure, applied: tuple[str, ...], todo_id: str | None,
) -> bool:
    if not applied or not all(_complete(review, structure, scope) for scope in applied):
        return False
    current = current_review_scopes(review, structure, todo_id)
    if len(current) < 2:
        return True
    last = _last_relationship(review, current, todo_id, scope_versions(structure, current))
    return last is not None and last.relationship.coverage == "complete"


def item_assessment_requirements(
    review: OutlineReviewState, structure: OutlineStructure, plan: ItemReviewPlan,
) -> dict[str, tuple[str, ...]]:
    used = _reviewable(review, structure)
    return {scope: tuple(key for key in assessment_scopes(structure, scope) if key in used) for scope in plan.scopes}


def item_todo_requirements(
    review: OutlineReviewState, structure: OutlineStructure, plan: ItemReviewPlan,
) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    omitted = omitted_optional_scopes(review.todos, structure)
    open_tasks = tuple(todo for todo in review.todos if not (
        todo.author_protected or todo.optional_omission or todo.scope_excess or todo.id.startswith("structure:")
    ) and todo_status(todo, structure, omitted=omitted) is OutlineTodoStatus.OPEN)
    required: dict[str, tuple[str, ...]] = {}
    for scope in plan.scopes:
        required[scope] = tuple(todo.id for todo in open_tasks if todo.scope != "overall" and (
            (targets := _todo_scopes(todo)) and all(within_scope(key, scope) for key in targets)
        ))
    relationship = tuple(todo.id for todo in open_tasks if plan.relationship_required
                         and todo.id == plan.current_todo_id and (
                             len(_todo_scopes(todo)) > 1 or todo.scope == "overall"
                         ))
    return required, relationship


def _wire_evidence_scopes(judgment: dict) -> tuple[str, ...]:
    evidence = judgment.get("evidence")
    return tuple(entry["section"] for entry in evidence if isinstance(entry, dict)) if isinstance(evidence, list) else ()


def _resolution_evidence(
    judgment: dict, targets: tuple[str, ...], structure: OutlineStructure,
) -> bool:
    if judgment["disposition"] != "resolved":
        return True
    evidence = judgment.get("evidence")
    if isinstance(evidence, list):
        confirmed = {entry["section"] for entry in evidence if isinstance(entry, dict)
                     and substantive_evidence(structure.scope_text(entry["section"]) or "", entry["quote"])}
        return all(any(within_scope(scope, target) for scope in confirmed) for target in targets)
    if len(targets) == 1 and isinstance(evidence, str):
        return substantive_evidence(structure.scope_text(targets[0]) or "", evidence)
    return False


def reconcile_item_review(
    review: OutlineReviewState, structure: OutlineStructure, draft: str, reply: dict,
    plan: ItemReviewPlan, *, revision: int, result_id: str, original_todos: list[dict],
    capture_relationship_decisions: bool = False,
) -> tuple[OutlineReviewState, OutlineItemReviewResult, frozenset[str]]:
    requirements = item_assessment_requirements(review, structure, plan)
    allowed = {key for scopes in requirements.values() for key in scopes}
    context = (*plan.scopes, *(plan.current if plan.relationship_required else ()))
    admitted_scopes = frozenset(key for key in scope_keys(structure) if _under(key, context))
    by_scope: dict[str, dict] = {}
    rejected_sources = set()
    for row in reply["scope_assessments"]:
        scope = row["section"]
        if scope in allowed:
            if scope in by_scope or any(entry["section"] not in admitted_scopes for entry in row["related_evidence"]):
                rejected_sources.add(scope)
            by_scope[scope] = row
    rows = [row for key, row in by_scope.items() if key not in rejected_sources]
    admitted, skipped = validate_scope_assessments(rows, structure, draft, partial=True, revision=revision)
    accepted = {item.assessment.section: item for item in admitted if not any(
        related in rejected_sources for related, _ in item.source_versions
    )}
    skipped = {*skipped, *rejected_sources}
    findings = []
    for scope in plan.scopes:
        outcome = reply["item_reviews"][scope]
        required = requirements[scope]
        adequate = bool(required) and set(required) <= accepted.keys() and not skipped.intersection(required)
        claimed = outcome["coverage"] == "complete"
        coverage = "complete" if adequate and claimed else "insufficient"
        summary = outcome["summary"] if adequate or not claimed else "항목 전체에 대한 판정 근거를 확인하지 못했습니다."
        sources = tuple(dict.fromkeys((scope, *(key for match in required if match in accepted
                                              for key, _ in accepted[match].source_versions))))
        findings.append(OutlineItemReview(scope, coverage, summary, scope_versions(structure, sources)))
    known = {todo.id: todo for todo in review.todos}
    decisions = reply["todo_dispositions"]
    task_requirements, relationship_tasks = item_todo_requirements(review, structure, plan)

    def checked_tasks(keys: tuple[str, ...], scopes: tuple[str, ...]) -> bool:
        for key in keys:
            todo, row = known[key], decisions.get(key)
            if row is None or not _resolution_evidence(row, _todo_scopes(todo), structure) or any(
                target not in admitted_scopes or not _under(target, scopes)
                for target in (*row.get("related_sections", ()), *_wire_evidence_scopes(row))
            ):
                return False
        return True

    rejected = {item.scope for item in findings if item.coverage == "complete"
                and not checked_tasks(task_requirements[item.scope], (item.scope,))}
    reject_relationship = plan.relationship_required and not checked_tasks(relationship_tasks, plan.current)
    relationship = None
    while True:
        complete = tuple(item.scope for item in findings if item.coverage == "complete" and item.scope not in rejected)
        if plan.relationship_required:
            outcome = reply["relationship_review"]
            covered = not reject_relationship and all(_under(key, complete) or (
                not _under(key, plan.scopes) and _complete(review, structure, key)
            ) for key in plan.current)
            coverage = outcome["coverage"] if covered else "insufficient"
            summary = outcome["summary"] if covered else "관련 항목이나 작업에 확인이 필요한 근거가 남아 있습니다."
            relationship = OutlineItemReviewFinding(coverage, summary)

        judgments = {}
        for key, row in decisions.items():
            todo = known.get(key)
            if not row or todo is None or todo.author_protected or todo.scope_excess or todo.optional_omission:
                continue
            targets = _todo_scopes(todo)
            sources = (*row.get("related_sections", ()), *_wire_evidence_scopes(row))
            if any(scope not in admitted_scopes for scope in sources):
                continue
            if not targets or not _resolution_evidence(row, targets, structure):
                continue
            if todo.scope == "overall" or len(targets) > 1:
                if key != plan.current_todo_id or relationship is None or relationship.coverage != "complete":
                    continue
                if not all(_under(scope, plan.current) for scope in (*targets, *sources)):
                    continue
            elif not all(_under(scope, complete) for scope in (*targets, *sources)):
                continue
            judgments[key] = row
        new = []
        for row in reply["new_todos"]:
            sources = (*row["related_sections"], *_wire_evidence_scopes(row))
            if any(key not in admitted_scopes for key in sources):
                continue
            if row["scope"] == "overall":
                if (relationship is not None and relationship.coverage == "complete" and len(row["related_sections"]) > 1
                        and all(_under(key, plan.current)
                                for key in (*row["related_sections"], *_wire_evidence_scopes(row)))):
                    new.append(row)
            elif row["scope"] in admitted_scopes and all(_under(key, complete)
                                                         for key in (row["scope"], *sources)):
                new.append(row)
        filtered = {
            **reply, "focus": None, "work_transition": None, "affected_scopes": [], "recommendation": None,
            "review_recommendation": review.review_recommendation,
            "scope_assessments": [row for row in rows if row["section"] in accepted and _under(row["section"], complete)],
            "new_todos": new, "todo_dispositions": judgments,
            "context_updates": {
                "intent": None, "ideas": [], "existing_ideas": dict.fromkeys(idea.id for idea in review.working_context.ideas),
                "open_questions": [], "next_direction": None,
            },
        }
        updated, insufficient = update_review(review, structure, draft, filtered, None, revision=revision)
        invalid = set(insufficient)
        incomplete = {scope for scope in complete if _overlap(invalid - {"overall"}, (scope,))}
        invalid_relationship = relationship is not None and relationship.coverage == "complete" and (
            "overall" in invalid or _overlap(invalid, plan.current)
        )
        if not incomplete and not invalid_relationship:
            break
        rejected.update(incomplete)
        reject_relationship |= invalid_relationship
    for index, item in enumerate(findings):
        if item.scope in rejected:
            findings[index] = replace(
                item, coverage="insufficient", summary="관련 작업의 검토 결과나 근거를 확인하지 못했습니다.",
            )
        elif item.coverage == "complete":
            findings[index] = replace(item, assessments=OutlineReviewJudgment.accepted_batch(
                tuple(accepted[key].assessment for key in requirements[item.scope]), structure,
            ))
    relationship_complete = relationship is not None and relationship.coverage == "complete"
    closed_current = review.current_todo_id == plan.current_todo_id and updated.current_todo_id is None
    # Reuse only a qualified earlier relationship for completion attribution.
    # The new card and provider request retain only their own findings.
    combined_completion = closed_current and plan.retained_relationship and bool(complete)
    work_key = None
    if plan.current_todo_id and (relationship_complete or combined_completion or _overlap(complete, plan.current)):
        work_key = "todo:" + plan.current_todo_id
    elif (plan.current_todo_id is None and review.current_section not in (None, "overall")
          and _under(review.current_section, complete)):
        work_key = "scope:" + review.current_section
    completed_task = None
    if closed_current and plan.current_todo_id:
        updated = replace(updated, current_section=None)
        todo = next((item for item in updated.todos if item.id == plan.current_todo_id), None)
        if (work_key is not None and todo is not None and todo_status(todo, structure) is OutlineTodoStatus.COMPLETED
                and (relationship_complete or combined_completion or len(targets := _todo_scopes(todo)) == 1
                     and todo.scope != "overall" and _under(targets[0], complete))):
            completed_task = (scope_label(todo.scope, structured=structure.structured)
                              if todo.id.startswith("structure:") else todo.task)
    message = reply["message"] if complete or relationship_complete else (
        "검토를 완료하지 못했습니다. 근거가 확인되지 않은 항목을 다시 검토할 수 있습니다."
    )
    decision_version = _relationship_decision_version(review, plan.current) if (
        capture_relationship_decisions and relationship is not None
    ) else None
    result = OutlineItemReviewResult(result_id, message, tuple(findings), plan.current, plan.current_todo_id,
                                    relationship, plan.basis, FIELD_SPEC_REVISION, work_key=work_key,
                                    completed_task=completed_task, decision_version=decision_version)
    premises = {key for item in reply["dependencies"] for key in item["requires"]}
    unavailable = {
        key for key in premises if key.startswith("idea:") or key in ("context_updates", "review_recommendation")
    }
    unavailable.update(f"assessment:{row['section']}" for row in reply["scope_assessments"]
                       if row not in filtered["scope_assessments"])
    unavailable.update(f"todo:{key}" for key, row in decisions.items() if row is not None and key not in judgments)
    unavailable.update(f"new_todo:{index}" for index, row in enumerate(original_todos)
                       if any(row is offered for offered in reply["new_todos"]) and all(row is not task for task in new))
    unavailable.update(f"item_review:{item.scope}" for item in findings
                       if reply["item_reviews"][item.scope]["coverage"] == "complete" and item.coverage != "complete")
    if relationship is not None and reply["relationship_review"]["coverage"] == "complete" and relationship.coverage != "complete":
        unavailable.add("relationship_review")
    return replace(updated, item_review_results=(*review.item_review_results, result)), result, frozenset(unavailable & premises)
