"""Immutable guide review values and reconciliation against the actual draft."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
import re
import unicodedata
from uuid import uuid4

from ._catalog import PRESET_SECTIONS, SECTIONS, section_need
from ._document import (
    SECTION_TITLES, OutlinePreset, OutlineStructure, required_sections, scope_label,
    placeholder_field_value, substantive_evidence, within_scope,
)


ISSUE_KEY_PATTERN = r"^[ A-Za-z0-9_.-]*[A-Za-z0-9][ A-Za-z0-9_.-]*\z"
_ISSUE_KEY = re.compile(ISSUE_KEY_PATTERN.removesuffix(r"\z") + r"\Z")


def valid_issue_key(value: str) -> bool:
    return len(value) <= 160 and _ISSUE_KEY.fullmatch(value) is not None


class OutlineWritingStatus(StrEnum):
    EVALUATION_NEEDED = "evaluation_needed"
    IN_PROGRESS = "in_progress"
    REQUIRED_DEFERRED = "required_deferred"
    REQUIRED_MET = "required_met"
    COMPLETE = "complete"


class OutlineTodoStatus(StrEnum):
    OPEN = "open"
    COMPLETED = "completed"
    DEFERRED = "deferred"
    EXCLUDED = "excluded"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True, slots=True)
class OutlineAssessment:
    section: str
    satisfied: bool
    reason: str = field(repr=False)
    evidence: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class OutlineEvaluation:
    outline_sha256: str
    preset: OutlinePreset | None
    sections: tuple[OutlineAssessment, ...]
    overall_observation: str


@dataclass(frozen=True, slots=True)
class OutlineTodoDecision:
    action: str
    reason: str | None


MAX_TODO_EVIDENCE_QUOTES = len(SECTION_TITLES)
MAX_TODO_QUOTE_LENGTH = 1000


@dataclass(frozen=True, slots=True)
class OutlineEvidenceQuote:
    section: str
    quote: str


OutlineTodoEvidence = str | tuple[OutlineEvidenceQuote, ...] | None


@dataclass(frozen=True, slots=True)
class OutlineTodoReconsideration:
    reason: str
    evidence: OutlineTodoEvidence


@dataclass(frozen=True, slots=True)
class OutlineTodo:
    id: str
    issue_key: str
    scope: str
    related_sections: tuple[str, ...]
    task: str
    importance: str
    reason: str
    evidence: OutlineTodoEvidence
    resolved: bool = False
    author_decision: OutlineTodoDecision | None = None
    reopen_suggestion: OutlineTodoReconsideration | None = None
    withdrawn: bool = False

    @property
    def author_protected(self) -> bool:
        return self.author_decision is not None and self.author_decision.action != "reopen"

    @property
    def status(self) -> OutlineTodoStatus:
        decision = self.author_decision
        if decision is not None and decision.action != "reopen":
            return OutlineTodoStatus(decision.action)
        if self.withdrawn:
            return OutlineTodoStatus.WITHDRAWN
        return OutlineTodoStatus.COMPLETED if self.resolved else OutlineTodoStatus.OPEN


@dataclass(frozen=True, slots=True)
class OutlineIdea:
    id: str
    text: str
    status: str
    reason: str
    author_evidence: str | None


@dataclass(frozen=True, slots=True)
class OutlineWorkingContext:
    intent: str | None = None
    ideas: tuple[OutlineIdea, ...] = ()
    open_questions: tuple[str, ...] = ()
    next_direction: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineReviewState:
    evaluation: OutlineEvaluation | None = None
    todos: tuple[OutlineTodo, ...] = ()
    working_context: OutlineWorkingContext = field(default_factory=OutlineWorkingContext)
    current_todo_id: str | None = None
    recommended_todo_id: str | None = None
    evaluation_needs_refresh: bool = False
    current_section: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineTodoCounts:
    required_remaining: int
    improvement_remaining: int
    deferred_remaining: int


@dataclass(frozen=True, slots=True)
class OutlineSectionState:
    section: str
    required: bool
    content_status: str
    status: OutlineWritingStatus
    counts: OutlineTodoCounts
    related_todo_ids: tuple[str, ...] = ()
    label: str | None = None
    need: str | None = None
    parent: str | None = None
    rule: str | None = None
    actual_required_unmet: bool = False


def evaluation_keys(structure: OutlineStructure) -> tuple[str, ...]:
    required = PRESET_SECTIONS.get(structure.preset, ()) if structure.structured else required_sections(structure)
    return tuple(dict.fromkeys((*required, *(section.key for section in structure.sections))))


def scope_keys(structure: OutlineStructure) -> tuple[str, ...]:
    if not structure.structured:
        return tuple(SECTION_TITLES)
    return tuple(dict.fromkeys((*evaluation_keys(structure), *(target.key for target in structure.targets))))


def is_current_scope(scope: str, structure: OutlineStructure) -> bool:
    return scope == "overall" or scope in scope_keys(structure)


def structural_todo_scope(identity: str) -> str | None:
    if not identity.startswith("structure:"):
        return None
    return identity.removeprefix("structure:").removeprefix("raw:")


def todo_status(todo: OutlineTodo, structure: OutlineStructure) -> OutlineTodoStatus:
    if structure.structured and not is_current_scope(todo.scope, structure):
        return OutlineTodoStatus.WITHDRAWN
    status = todo.status
    if (status is OutlineTodoStatus.OPEN and structure.is_deferred(todo.scope)
            and (todo.author_decision is None or todo.author_decision.action != "reopen")):
        return OutlineTodoStatus.DEFERRED
    return status


def _actual_required(todos: tuple[OutlineTodo, ...], structure: OutlineStructure) -> tuple[OutlineTodo, ...]:
    if not structure.structured:
        return ()
    return tuple(
        todo for todo in todos if todo.importance == "required" and not todo.resolved and not todo.withdrawn
        and is_current_scope(todo.scope, structure)
    )


def _actual_held(todo: OutlineTodo, structure: OutlineStructure) -> bool:
    if todo.author_decision is not None:
        if todo.author_decision.action == "deferred":
            return True
        if todo.author_decision.action == "reopen":
            return False
    return structure.is_deferred(todo.scope)


def _mechanical_unmet(structure: OutlineStructure, scope: str) -> tuple[str, ...]:
    if not structure.structured:
        return ()
    missing = (
        item.key for item in structure.targets if item.required and not item.has_content
        and item.kind in ("field", "group") and within_scope(item.key, scope)
    )
    return tuple(dict.fromkeys((*missing, *(("overall",) if scope == "overall" and structure.problems else ()))))


def review_status(
    todos: tuple[OutlineTodo, ...], structure: OutlineStructure, *, current: bool, scope: str = "overall",
) -> tuple[OutlineWritingStatus, OutlineTodoCounts]:
    remaining = tuple((todo, todo_status(todo, structure)) for todo in todos
                      if todo_status(todo, structure) in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED))
    required = sum(todo.importance == "required" for todo, _ in remaining)
    improvement = len(remaining) - required
    deferred = sum(status is OutlineTodoStatus.DEFERRED for _, status in remaining)
    counts = OutlineTodoCounts(required, improvement, deferred)
    actual = _actual_required(todos, structure)
    direct = _mechanical_unmet(structure, scope)
    held = {todo.scope for todo in actual if _actual_held(todo, structure)}
    if not current:
        status = OutlineWritingStatus.EVALUATION_NEEDED
    elif (any(todo.importance == "required" and state is OutlineTodoStatus.OPEN for todo, state in remaining)
          or any(not _actual_held(todo, structure) for todo in actual)
          or any(key not in held and not structure.is_deferred(key) for key in direct)):
        status = OutlineWritingStatus.IN_PROGRESS
    elif required or actual or direct:
        status = OutlineWritingStatus.REQUIRED_DEFERRED
    elif improvement:
        status = OutlineWritingStatus.REQUIRED_MET
    else:
        status = OutlineWritingStatus.COMPLETE
    return status, counts


def section_states(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool,
) -> tuple[OutlineSectionState, ...]:
    required = required_sections(structure)
    if structure.structured:
        return _structured_states(review, structure, current=current)
    selected = (review.current_section,) if review.current_section in SECTION_TITLES else ()
    keys = tuple(dict.fromkeys((*evaluation_keys(structure), *selected, *(
        key for todo in review.todos for key in (todo.scope, *todo.related_sections) if key in SECTION_TITLES
    ))))
    result = []
    for key in keys:
        status, counts = review_status(
            tuple(todo for todo in review.todos if todo.scope == key), structure, current=current,
        )
        section = structure.section(key)
        content = "missing" if section is None else "present" if section.has_content else "empty"
        related = tuple(todo.id for todo in review.todos if todo.scope == "overall" and key in todo.related_sections)
        result.append(OutlineSectionState(key, key in required, content, status, counts, related))
    return tuple(result)


def _structured_states(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool,
) -> tuple[OutlineSectionState, ...]:
    ordered = []
    for section in evaluation_keys(structure):
        ordered.append(section)
        ordered.extend(target.key for target in structure.targets if target.key.startswith(section + "/"))
    overall_status, overall_counts = review_status(review.todos, structure, current=current)
    result = [OutlineSectionState(
        "overall", True, "present" if any(section.has_content for section in structure.sections) else "empty",
        overall_status, overall_counts, (), scope_label("overall"), "required", None,
        "전체 개요의 실제 필수 충족과 내용 사이의 일관성을 확인합니다.",
        bool(_actual_required(review.todos, structure) or _mechanical_unmet(structure, "overall")),
    )]
    for key in ordered:
        target = structure.target(key)
        field_or_group = target is not None
        own = tuple(todo for todo in review.todos if todo.scope != "overall" and within_scope(todo.scope, key))
        status, counts = review_status(own, structure, current=current, scope=key)
        related = tuple(todo.id for todo in review.todos if not within_scope(todo.scope, key)
                        and any(within_scope(scope, key) for scope in todo.related_sections))
        rule = SECTIONS.get(key)
        if field_or_group:
            need, required = target.need, target.required
            content = "present" if target.has_content else "empty" if target.start is not None else "missing"
            parent, purpose = target.parent, target.rule
        else:
            need = section_need(structure.preset, rule) if rule else "optional"
            required = need == "required"
            section = structure.section(key)
            content = "missing" if section is None else "present" if section.has_content else "empty"
            parent, purpose = None, rule.purpose if rule else None
        actual = bool(_actual_required(own, structure) or _mechanical_unmet(structure, key))
        result.append(OutlineSectionState(
            key, required, content, status, counts, related, scope_label(key), need, parent, purpose, actual,
        ))
    return tuple(result)


def projected_assessments(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool,
) -> tuple[OutlineAssessment, ...]:
    existing = () if review.evaluation is None else review.evaluation.sections
    if not structure.structured:
        return existing
    states = {item.section: item for item in _structured_states(review, structure, current=current)}
    result = [
        replace(item, satisfied=False, reason=item.reason + " 필수 하위 내용이나 확인이 남아 있습니다.")
        if current and item.section in states and states[item.section].actual_required_unmet else item
        for item in existing
    ]
    actual = {todo.id for todo in _actual_required(review.todos, structure)}
    for target in structure.targets:
        state = states[target.key]
        related = tuple(
            todo for todo in review.todos if within_scope(todo.scope, target.key) and (
                todo_status(todo, structure) in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED)
                or todo.id in actual
            )
        )
        reason = target.rule
        if not current:
            reason += " 최신 평가가 필요합니다."
        elif state.actual_required_unmet:
            reason += " 필수 내용 또는 확인이 남아 있습니다."
        elif not target.has_content:
            if target.need == "conditional":
                reason += " 현재 전체 평가에서 적용 조건이 확인되지 않았습니다."
            elif target.need == "optional":
                reason += " 미작성 선택 정보입니다."
            else:
                reason += " 필수 내용이 작성되지 않았습니다."
        if related:
            reason += " " + " ".join(todo.reason for todo in related[:3])
        satisfied = current and target.has_content and not state.actual_required_unmet
        result.append(OutlineAssessment(target.key, satisfied, reason, target.text or None))
    return tuple(result)


def decide_todo(
    review: OutlineReviewState, todo_id: str, action: str, reason: str | None,
) -> OutlineReviewState:
    if action not in ("completed", "deferred", "excluded", "reopen"):
        raise ValueError("Choose a valid outline TODO decision.")
    found = next((todo for todo in review.todos if todo.id == todo_id), None)
    if found is None:
        raise ValueError("Choose a known outline TODO.")
    if found.withdrawn and action != "reopen":
        raise ValueError("Reopen the withdrawn outline TODO before making another decision.")
    changed = replace(found, author_decision=OutlineTodoDecision(action, reason),
                      resolved=False if action == "reopen" else found.resolved,
                      withdrawn=False, reopen_suggestion=None)
    return replace(
        review, todos=tuple(changed if todo.id == todo_id else todo for todo in review.todos),
        current_todo_id=None if action != "reopen" and review.current_todo_id == todo_id else review.current_todo_id,
        recommended_todo_id=None if action != "reopen" and review.recommended_todo_id == todo_id else review.recommended_todo_id,
    )


def review_payload(review: OutlineReviewState | None) -> dict[str, object] | None:
    if review is None:
        return None
    payload = asdict(review)
    # Only the Plot request omits the legacy default to conserve its byte budget.
    for todo in payload["todos"]:
        if not todo["withdrawn"]:
            del todo["withdrawn"]
    return payload


def _normalize(value: str) -> str:
    return " ".join(re.split(r"[\s_-]+", unicodedata.normalize("NFKC", value).casefold())).strip(" .")


def _evidence_quotes(evidence: OutlineTodoEvidence) -> frozenset[str]:
    if isinstance(evidence, str):
        return frozenset((_normalize(evidence),))
    return frozenset(_normalize(item.quote) for item in evidence or ())


def _same_evidence(first: OutlineTodoEvidence, second: OutlineTodoEvidence) -> bool:
    if first is None or second is None:
        return False
    if isinstance(first, str) or isinstance(second, str):
        return _evidence_quotes(first) == _evidence_quotes(second)
    return (
        {(item.section, _normalize(item.quote)) for item in first}
        == {(item.section, _normalize(item.quote)) for item in second}
    )


def _same_issue(first: OutlineTodo, second: OutlineTodo, structure: OutlineStructure) -> bool:
    if first.scope == second.scope and _normalize(first.issue_key) == _normalize(second.issue_key):
        return True
    related = set(first.related_sections) == set(second.related_sections)
    if (first.scope == second.scope or related) and _normalize(first.task) == _normalize(second.task):
        return True
    # Several missing subjects can share the same evidence and reason in a repeat group.
    target = structure.target(first.scope)
    return (
        first.scope == second.scope and related
        and (target is None or target.kind != "group")
        and _same_evidence(first.evidence, second.evidence)
        and _normalize(first.reason) == _normalize(second.reason)
    )


def _judge_sections(
    structure: OutlineStructure, items: dict[str, dict[str, object]],
) -> tuple[OutlineAssessment, ...]:
    result = []
    for key in evaluation_keys(structure):
        item = items[key]
        evidence = item["evidence"]
        section = structure.section(key)
        if evidence is not None and (not evidence.strip() or section is None or evidence not in section.text):
            raise ValueError("Plot cited outline evidence outside the assessed section.")
        present = structure.structural_status(key) == "present"
        if item["satisfied"] and (
            not present or evidence is None or not substantive_evidence(section.text, evidence)
        ):
            raise ValueError("Plot marked an unwritten section as satisfied.")
        result.append(OutlineAssessment(key, item["satisfied"], item["reason"], evidence))
    return tuple(result)


def related_sections(
    scope: str, sections: Iterable[str], evidence: OutlineTodoEvidence = None,
) -> tuple[str, ...]:
    quoted = tuple(item.section for item in evidence) if isinstance(evidence, tuple) else ()
    return tuple(dict.fromkeys((*sections, *((scope,) if scope != "overall" else ()), *quoted)))


def _todo_evidence(
    value: object, structure: OutlineStructure, draft: str, related: tuple[str, ...] | None,
) -> OutlineTodoEvidence:
    if value is None:
        return None
    if type(value) is str:
        if structure.structured:
            raise ValueError("Use named exact scope quotes or null for structured TODO evidence.")
        if not value.strip() or value not in draft:
            raise ValueError("Plot cited TODO evidence outside the current outline.")
        return value
    if type(value) is not list or not 1 <= len(value) <= MAX_TODO_EVIDENCE_QUOTES:
        raise ValueError("Plot returned an invalid outline TODO evidence list.")
    result = []
    for item in value:
        if type(item) is not dict or item.keys() != {"section", "quote"}:
            raise ValueError("Plot returned an invalid outline TODO evidence quote.")
        key, quote = item["section"], item["quote"]
        if type(key) is not str or key not in scope_keys(structure):
            raise ValueError("Plot cited TODO evidence with an invalid section key.")
        if related is not None and key not in related and not (
            structure.structured and any(within_scope(key, parent) for parent in related)
        ):
            raise ValueError("Plot cited TODO evidence outside the related outline targets.")
        source = structure.scope_text(key)
        if (type(quote) is not str or not quote.strip() or len(quote) > MAX_TODO_QUOTE_LENGTH
                or source is None or quote not in source):
            raise ValueError("Plot cited TODO evidence outside the named section.")
        result.append(OutlineEvidenceQuote(key, quote))
    return tuple(result)


def _new_todo(item: dict[str, object], structure: OutlineStructure, draft: str) -> OutlineTodo:
    scope = item["scope"]
    if not is_current_scope(scope, structure) or any(key not in scope_keys(structure) for key in item["related_sections"]):
        raise ValueError("Plot returned a TODO for an unknown outline target.")
    evidence = _todo_evidence(item["evidence"], structure, draft, None)
    related = related_sections(scope, item["related_sections"], evidence)
    if not valid_issue_key(item["issue_key"]) or not all(item[key].strip() for key in ("task", "reason")):
        raise ValueError("Plot returned an empty outline task.")
    return OutlineTodo(uuid4().hex, _normalize(item["issue_key"]), scope, related,
                       item["task"], item["importance"], item["reason"], evidence)


def _structural_todos(
    structure: OutlineStructure, assessments: tuple[OutlineAssessment, ...],
    semantic: tuple[OutlineTodo, ...],
) -> tuple[OutlineTodo, ...]:
    todos = []
    if structure.problems:
        todos.append(OutlineTodo("structure:overall", "structure", "overall", (),
                                 "Correct the outline structure.", "required",
                                 "\n".join(structure.problems), None))
    if structure.structured:
        return (*todos, *_structured_todos(structure, assessments, semantic))
    required = required_sections(structure)
    for assessment in assessments:
        key = assessment.section
        if key not in required:
            continue
        section = structure.section(key)
        status = structure.structural_status(key)
        semantic_task = any(
            todo.scope == key and todo.importance == "required" and not todo.resolved and not todo.withdrawn
            for todo in semantic
        )
        if section is None or not section.has_content or (not assessment.satisfied and not semantic_task):
            task = f"Develop {SECTION_TITLES[key]}."
            reason = assessment.reason if status in ("present", "deferred") else f"Required section is {status}."
            todos.append(OutlineTodo(f"structure:{key}", "required_section", key, (key,),
                                     task, "required", reason, assessment.evidence))
    return tuple(todos)


def _structured_todos(
    structure: OutlineStructure, assessments: tuple[OutlineAssessment, ...],
    semantic: tuple[OutlineTodo, ...],
) -> tuple[OutlineTodo, ...]:
    tasks = []
    for target in structure.targets:
        if not target.required and target.key in ("work/f:title_status", "work/f:main_genre") and (
            target.start is not None and target.text and not target.has_content
            and not placeholder_field_value(target.text)
        ):
            tasks.append(OutlineTodo(
                f"structure:{target.key}", "invalid_field", target.key, (target.key,),
                f"Review {target.label}.", "improvement", target.rule, None,
            ))
            continue
        if not target.required or target.has_content or target.kind not in ("field", "group"):
            continue
        if any(todo.scope == target.key and todo.importance == "required"
               and not todo.resolved and not todo.withdrawn for todo in semantic):
            continue
        tasks.append(OutlineTodo(
            f"structure:{target.key}", "required_field" if target.kind == "field" else "required_record",
            target.key, (target.key,), f"Develop {target.label}.", "required", target.rule, None,
        ))
    for scope in dict.fromkeys(item.scope for item in structure.unclassified):
        tasks.append(OutlineTodo(
            f"structure:raw:{scope}", "unclassified_content", scope, (scope,) if scope != "overall" else (),
            f"Review unclassified material in {scope_label(scope)}.", "improvement",
            "Unclassified material does not fulfill any field. Place relevant facts into fields, then review "
            "the material and decide whether to retain, remove or condense it.",
            None,
        ))
    for assessment in assessments:
        if assessment.section not in required_sections(structure) or assessment.satisfied:
            continue
        if any(within_scope(todo.scope, assessment.section) and todo.importance == "required"
               and not todo.resolved and not todo.withdrawn for todo in (*tasks, *semantic)):
            continue
        tasks.append(OutlineTodo(
            f"structure:{assessment.section}", "required_section", assessment.section, (assessment.section,),
            f"Develop {scope_label(assessment.section)}.", "required", assessment.reason, assessment.evidence,
        ))
    return tuple(tasks)


def _reconcile_semantic(
    todo: OutlineTodo, judgment: dict[str, object], structure: OutlineStructure, draft: str,
) -> OutlineTodo:
    disposition = judgment["disposition"]
    if todo.author_protected and disposition in ("corrected", "withdrawn"):
        raise ValueError("Plot must propose reconsideration of an author-decided outline TODO.")
    evidence = _todo_evidence(
        judgment["evidence"], structure, draft, None if disposition == "corrected" else todo.related_sections,
    )
    reason = judgment["reason"]
    base = replace(
        todo, reason=reason, evidence=evidence,
        related_sections=related_sections(todo.scope, todo.related_sections, evidence)
        if structure.structured else todo.related_sections,
    )
    suggestion = todo.reopen_suggestion
    if disposition == "reconsider" and todo.author_decision is not None:
        suggestion = OutlineTodoReconsideration(reason, evidence)
    if disposition == "corrected":
        if any(key not in scope_keys(structure) for key in judgment["related_sections"]):
            raise ValueError("Plot returned an unknown related outline target.")
        base = replace(base, task=judgment["task"], importance=judgment["importance"],
                       related_sections=related_sections(todo.scope, judgment["related_sections"], evidence))
    withdrawn = disposition == "withdrawn" or (todo.withdrawn and disposition == "reconsider")
    if disposition in ("corrected", "withdrawn"):
        suggestion = None
    return replace(base, resolved=disposition == "resolved", withdrawn=withdrawn, reopen_suggestion=suggestion)


def _reconcile(
    previous: tuple[OutlineTodo, ...], dispositions: dict[str, dict[str, object]],
    new: tuple[OutlineTodo, ...], structure: OutlineStructure,
    assessments: tuple[OutlineAssessment, ...], draft: str,
) -> tuple[OutlineTodo, ...]:
    semantic = {
        todo.id: _reconcile_semantic(todo, dispositions[todo.id], structure, draft)
        for todo in previous if not todo.id.startswith("structure:") and (
            not structure.structured or is_current_scope(todo.scope, structure)
        )
    }
    # Evaluate structure against the updated semantic work, including corrected
    # importance and withdrawal, before projecting app-owned structural TODOs.
    by_structure = {todo.id: todo for todo in _structural_todos(
        structure, assessments, (*semantic.values(), *new),
    )}
    result = []
    for todo in previous:
        if structure.structured and not is_current_scope(todo.scope, structure):
            result.append(todo)
            continue
        if structure.structured and todo.id.startswith("structure:"):
            observed = by_structure.pop(todo.id, None)
            base = todo if observed is None else replace(observed, author_decision=todo.author_decision)
            result.append(replace(base, resolved=observed is None, reopen_suggestion=todo.reopen_suggestion))
            continue
        judgment = dispositions[todo.id]
        if not todo.id.startswith("structure:"):
            changed = semantic[todo.id]
            if judgment["disposition"] == "corrected" and any(
                other.id != todo.id and _same_issue(changed, other, structure)
                for other in (*previous, *semantic.values())
            ):
                raise ValueError("Plot corrected an outline TODO into a duplicate identity.")
            result.append(changed)
            continue
        if judgment["evidence"] is not None or judgment["disposition"] not in ("continuing", "resolved", "reconsider"):
            raise ValueError("Plot cannot change app-owned structural TODO judgments.")
        observed = by_structure.pop(todo.id, None)
        base = todo if observed is None else replace(observed, author_decision=todo.author_decision)
        suggestion = todo.reopen_suggestion
        if judgment["disposition"] == "reconsider" and todo.author_decision is not None:
            suggestion = OutlineTodoReconsideration(judgment["reason"], None)
        result.append(replace(base, resolved=observed is None, reopen_suggestion=suggestion))
    result.extend(by_structure.values())
    for todo in new:
        if any(_same_issue(todo, prior, structure) for prior in (*previous, *result)):
            raise ValueError("Plot duplicated an existing TODO instead of reconciling its identity.")
        result.append(todo)
    return tuple(result)


_UNCERTAIN = re.compile(
    r"\b(?:maybe|perhaps|possibly|might|could|consider(?:ing)?|wonder(?:ing)?|hypothetic(?:al|ally)|"
    r"if|not sure|undecided|unsure)\b|아마|일지도|할지도|고민|검토 중|미정|모르겠|어떨까|할까요|일까요",
    re.IGNORECASE,
)

def _explicit_author_evidence(evidence: str, author_text: str) -> bool:
    """Reject uncertainty in the containing statement, including sliced quotes."""
    start = author_text.find(evidence)
    while start >= 0:
        end = start + len(evidence)
        before = max(author_text.rfind(mark, 0, start) for mark in (".", "!", "?", "\n", "。", "！", "？")) + 1
        marks = (".", "!", "?", "\n", "。", "！", "？")
        after = end - 1 if evidence.endswith(marks) else min(
            (index for mark in marks if (index := author_text.find(mark, end)) >= 0),
            default=len(author_text) - 1,
        )
        statement = author_text[before:after + 1]
        if not _UNCERTAIN.search(statement) and not any(mark in statement for mark in ("?", "？")):
            return True
        start = author_text.find(evidence, start + 1)
    return False


def _update_context(
    previous: OutlineWorkingContext, updates: dict[str, object], author_text: str | None,
) -> OutlineWorkingContext:
    ideas = {idea.id: idea for idea in previous.ideas}
    existing = updates["existing_ideas"]
    if type(existing) is not dict or existing.keys() != ideas.keys():
        raise ValueError("Plot did not account for the existing working-context identities.")
    additions = updates["ideas"]
    if any(type(item) is not dict or item.get("idea_id") is not None for item in additions):
        raise ValueError("Plot may create new ideas only with a null identity.")
    changes = (
        *((identity, item) for identity, item in existing.items() if item is not None),
        *((None, item) for item in additions),
    )
    for prior_id, item in changes:
        fields = {"text", "reason", "status", "author_evidence"}
        if prior_id is None:
            fields.add("idea_id")
        if type(item) is not dict or item.keys() != fields:
            raise ValueError("Plot returned an invalid working-context update.")
        previous_idea = ideas.get(prior_id)
        if not item["text"].strip() or not item["reason"].strip():
            raise ValueError("Plot returned empty working-context text.")
        if any(identity != prior_id and _normalize(item["text"]) == _normalize(idea.text)
               for identity, idea in ideas.items()):
            raise ValueError("Plot duplicated a working-context idea instead of updating its identity.")
        status, evidence = item["status"], item["author_evidence"]
        if evidence is not None and (not evidence.strip() or evidence not in (author_text or "")):
            raise ValueError("Plot cited an author decision outside the current author input.")
        if previous_idea is not None and previous_idea.status in ("confirmed", "rejected") and evidence is None:
            raise ValueError("Plot changed an author decision without author evidence.")
        if status in ("confirmed", "rejected") and (
            evidence is None or not _explicit_author_evidence(evidence, author_text or "")
        ):
            raise ValueError("Plot must identify an explicit, certain author decision before confirming or rejecting an idea.")
        identity = prior_id or uuid4().hex
        if previous_idea is not None and evidence is None:
            evidence = previous_idea.author_evidence
        ideas[identity] = OutlineIdea(identity, item["text"], status, item["reason"], evidence)
    questions = tuple(dict.fromkeys(updates["open_questions"]))
    if author_text is None:
        questions = tuple(dict.fromkeys((*previous.open_questions, *questions)))
    return OutlineWorkingContext(
        updates["intent"] if updates["intent"] is not None and (author_text is not None or previous.intent is None)
        else previous.intent,
        tuple(ideas.values()), questions,
        updates["next_direction"] if updates["next_direction"] is not None else previous.next_direction,
    )


def _eligible_work(review: OutlineReviewState, structure: OutlineStructure) -> tuple[OutlineTodo, ...]:
    return tuple(
        todo for todo in review.todos
        if todo_status(todo, structure) is OutlineTodoStatus.OPEN
        and (review.current_section is None or (
            within_scope(todo.scope, review.current_section) if structure.structured else todo.scope == review.current_section
        ))
    )


def recommended_todo(review: OutlineReviewState, structure: OutlineStructure) -> str | None:
    eligible = _eligible_work(review, structure)
    if any(todo.id == review.current_todo_id for todo in eligible):
        return review.current_todo_id
    required = tuple(todo for todo in eligible if todo.importance == "required")
    general = required or eligible
    if any(todo.id == review.recommended_todo_id for todo in general):
        return review.recommended_todo_id
    return general[0].id if general else None


def navigate_work(
    review: OutlineReviewState, structure: OutlineStructure, requested_section: str | None,
    recommended: str | None,
) -> OutlineReviewState:
    section = review.current_section if requested_section is None else requested_section
    if structure.structured and section is not None and not is_current_scope(section, structure):
        section = None
    selected = replace(review, current_section=section, recommended_todo_id=recommended)
    eligible = _eligible_work(selected, structure)
    if not any(todo.id == selected.current_todo_id for todo in eligible):
        selected = replace(selected, current_todo_id=None)
        if section is not None:
            selected = replace(selected, current_todo_id=recommended_todo(selected, structure))
    return replace(selected, recommended_todo_id=recommended_todo(selected, structure))


def update_review(
    previous: OutlineReviewState, structure: OutlineStructure, draft: str,
    reply: dict[str, object], author_text: str | None, *, requested_focus: str | None = None,
) -> OutlineReviewState:
    """Stage an entire guide response before changing any current review."""
    context = _update_context(previous.working_context, reply["context_updates"], author_text)
    evaluation = reply["evaluation"]
    # An explicit section selection wins. In dialogue Plot can recognize a
    # new author-directed focus; context from prior work is kept separately.
    requested_section = requested_focus
    if requested_section is None and author_text is not None:
        requested_section = reply["focus"]
    if evaluation["coverage"] != "complete" or structure.preset is None:
        retained = replace(previous, working_context=context, evaluation_needs_refresh=True)
        return navigate_work(retained, structure, requested_section, previous.recommended_todo_id)
    assessments = _judge_sections(structure, reply["assessment"])
    if (
        structure.structured and previous.evaluation is not None
        and previous.evaluation.outline_sha256 == sha256(draft.encode("utf-8")).hexdigest()
    ):
        for todo in previous.todos:
            disposition = reply["todo_dispositions"].get(todo.id)
            if (
                disposition is not None and disposition["disposition"] == "resolved"
                and todo.importance == "required" and not todo.resolved and not todo.withdrawn
            ):
                raise ValueError("An unresolved required outline issue cannot be resolved without a draft change. "
                                 "Correct an inaccurate judgment or retain the missing work.")
    new = tuple(_new_todo(item, structure, draft) for item in reply["new_todos"])
    todos = _reconcile(previous.todos, reply["todo_dispositions"], new, structure, assessments, draft)
    assessed = replace(
        previous,
        evaluation=OutlineEvaluation(sha256(draft.encode("utf-8")).hexdigest(), structure.preset,
                                     assessments, evaluation["overall_observation"]),
        todos=todos, working_context=context, evaluation_needs_refresh=False,
    )
    if (structure.structured and requested_focus is None and author_text is None and reply["focus"] is not None
            and not _eligible_work(assessed, structure)):
        requested_section = reply["focus"]
    return navigate_work(assessed, structure, requested_section, reply["recommended_todo_id"])
