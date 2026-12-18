"""Immutable guide review values and reconciliation against the actual draft."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
import re
import unicodedata
from uuid import uuid4

from ._document import REQUIRED_SECTIONS, SECTION_TITLES, OutlinePreset, OutlineStructure, substantive_evidence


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


@dataclass(frozen=True, slots=True)
class OutlineTodoReconsideration:
    reason: str
    evidence: str | None


@dataclass(frozen=True, slots=True)
class OutlineTodo:
    id: str
    issue_key: str
    scope: str
    related_sections: tuple[str, ...]
    task: str
    importance: str
    reason: str
    evidence: str | None
    resolved: bool = False
    author_decision: OutlineTodoDecision | None = None
    reopen_suggestion: OutlineTodoReconsideration | None = None

    @property
    def status(self) -> OutlineTodoStatus:
        decision = self.author_decision
        if decision is not None:
            if decision.action == "reopen":
                return OutlineTodoStatus.COMPLETED if self.resolved else OutlineTodoStatus.OPEN
            return OutlineTodoStatus(decision.action)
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


def evaluation_keys(structure: OutlineStructure) -> tuple[str, ...]:
    required = () if structure.preset is None else REQUIRED_SECTIONS[structure.preset]
    return tuple(dict.fromkeys((*required, *(section.key for section in structure.sections))))


def todo_status(todo: OutlineTodo, structure: OutlineStructure) -> OutlineTodoStatus:
    status = todo.status
    if (status is OutlineTodoStatus.OPEN and todo.scope in structure.deferred
            and (todo.author_decision is None or todo.author_decision.action != "reopen")):
        return OutlineTodoStatus.DEFERRED
    return status


def review_status(
    todos: tuple[OutlineTodo, ...], structure: OutlineStructure, *, current: bool,
) -> tuple[OutlineWritingStatus, OutlineTodoCounts]:
    remaining = tuple((todo, todo_status(todo, structure)) for todo in todos
                      if todo_status(todo, structure) in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED))
    required = sum(todo.importance == "required" for todo, _ in remaining)
    improvement = len(remaining) - required
    deferred = sum(status is OutlineTodoStatus.DEFERRED for _, status in remaining)
    counts = OutlineTodoCounts(required, improvement, deferred)
    if not current:
        status = OutlineWritingStatus.EVALUATION_NEEDED
    elif any(todo.importance == "required" and state is OutlineTodoStatus.OPEN for todo, state in remaining):
        status = OutlineWritingStatus.IN_PROGRESS
    elif required:
        status = OutlineWritingStatus.REQUIRED_DEFERRED
    elif improvement:
        status = OutlineWritingStatus.REQUIRED_MET
    else:
        status = OutlineWritingStatus.COMPLETE
    return status, counts


def section_states(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool,
) -> tuple[OutlineSectionState, ...]:
    required = () if structure.preset is None else REQUIRED_SECTIONS[structure.preset]
    selected = (review.current_section,) if review.current_section in SECTION_TITLES else ()
    keys = tuple(dict.fromkeys((*evaluation_keys(structure), *selected, *(
        key for todo in review.todos for key in (todo.scope, *todo.related_sections) if key != "overall"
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


def decide_todo(
    review: OutlineReviewState, todo_id: str, action: str, reason: str | None,
) -> OutlineReviewState:
    if action not in ("completed", "deferred", "excluded", "reopen"):
        raise ValueError("Choose a valid outline TODO decision.")
    found = next((todo for todo in review.todos if todo.id == todo_id), None)
    if found is None:
        raise ValueError("Choose a known outline TODO.")
    changed = replace(found, author_decision=OutlineTodoDecision(action, reason),
                      resolved=False if action == "reopen" else found.resolved, reopen_suggestion=None)
    return replace(
        review, todos=tuple(changed if todo.id == todo_id else todo for todo in review.todos),
        current_todo_id=None if action != "reopen" and review.current_todo_id == todo_id else review.current_todo_id,
        recommended_todo_id=None if action != "reopen" and review.recommended_todo_id == todo_id else review.recommended_todo_id,
    )


def review_payload(review: OutlineReviewState | None) -> dict[str, object] | None:
    return None if review is None else asdict(review)


def _normalize(value: str) -> str:
    return " ".join(re.split(r"[\s_-]+", unicodedata.normalize("NFKC", value).casefold())).strip(" .")


def _same_issue(first: OutlineTodo, second: OutlineTodo) -> bool:
    if first.scope == second.scope and _normalize(first.issue_key) == _normalize(second.issue_key):
        return True
    related = set(first.related_sections) == set(second.related_sections)
    if (first.scope == second.scope or related) and _normalize(first.task) == _normalize(second.task):
        return True
    return (
        first.scope == second.scope and related and first.evidence is not None and second.evidence is not None
        and _normalize(first.evidence) == _normalize(second.evidence)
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


def related_sections(scope: str, sections: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*sections, *((scope,) if scope != "overall" else ()))))


def _new_todo(item: dict[str, object], draft: str) -> OutlineTodo:
    scope = item["scope"]
    related = related_sections(scope, item["related_sections"])
    evidence = item["evidence"]
    if evidence is not None and (not evidence.strip() or evidence not in draft):
        raise ValueError("Plot cited TODO evidence outside the current outline.")
    if not valid_issue_key(item["issue_key"]) or not all(item[key].strip() for key in ("task", "reason")):
        raise ValueError("Plot returned an empty outline task.")
    return OutlineTodo(uuid4().hex, _normalize(item["issue_key"]), scope, related,
                       item["task"], item["importance"], item["reason"], evidence)


def _structural_todos(
    structure: OutlineStructure, assessments: tuple[OutlineAssessment, ...],
    previous: tuple[OutlineTodo, ...], dispositions: dict[str, dict[str, object]],
    new: tuple[OutlineTodo, ...],
) -> tuple[OutlineTodo, ...]:
    todos = []
    if structure.problems:
        todos.append(OutlineTodo("structure:overall", "structure", "overall", (),
                                 "Correct the outline structure.", "required",
                                 "\n".join(structure.problems), None))
    required = () if structure.preset is None else REQUIRED_SECTIONS[structure.preset]
    for assessment in assessments:
        key = assessment.section
        if key not in required:
            continue
        section = structure.section(key)
        status = structure.structural_status(key)
        semantic_task = any(
            todo.scope == key and todo.importance == "required" and not todo.id.startswith("structure:")
            and (todo.id not in dispositions or dispositions[todo.id]["disposition"] != "resolved")
            for todo in (*previous, *new)
        )
        if section is None or not section.has_content or (not assessment.satisfied and not semantic_task):
            task = f"Develop {SECTION_TITLES[key]}."
            reason = assessment.reason if status in ("present", "deferred") else f"Required section is {status}."
            todos.append(OutlineTodo(f"structure:{key}", "required_section", key, (key,),
                                     task, "required", reason, assessment.evidence))
    return tuple(todos)


def _reconcile(
    previous: tuple[OutlineTodo, ...], dispositions: dict[str, dict[str, object]],
    new: tuple[OutlineTodo, ...], structural: tuple[OutlineTodo, ...], draft: str,
) -> tuple[OutlineTodo, ...]:
    by_structure = {todo.id: todo for todo in structural}
    result = []
    for todo in previous:
        judgment = dispositions[todo.id]
        evidence = judgment["evidence"]
        if evidence is not None and (not evidence.strip() or evidence not in draft):
            raise ValueError("Plot cited previous TODO evidence outside the current outline.")
        if todo.id.startswith("structure:"):
            observed = by_structure.pop(todo.id, None)
            resolved = observed is None
            base = todo if observed is None else replace(
                observed, author_decision=todo.author_decision, reopen_suggestion=todo.reopen_suggestion,
            )
        else:
            resolved = judgment["disposition"] == "resolved"
            base = replace(todo, reason=judgment["reason"], evidence=evidence)
        suggestion = todo.reopen_suggestion
        if judgment["disposition"] == "reconsider" and todo.author_decision is not None:
            suggestion = OutlineTodoReconsideration(judgment["reason"], evidence)
        result.append(replace(base, resolved=resolved, reopen_suggestion=suggestion))
    result.extend(by_structure.values())
    for todo in new:
        if any(_same_issue(todo, prior) for prior in (*previous, *result)):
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
        and (review.current_section is None or todo.scope == review.current_section)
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
    new = tuple(_new_todo(item, draft) for item in reply["new_todos"])
    todos = _reconcile(previous.todos, reply["todo_dispositions"], new,
                       _structural_todos(structure, assessments, previous.todos, reply["todo_dispositions"], new), draft)
    assessed = replace(
        previous,
        evaluation=OutlineEvaluation(sha256(draft.encode("utf-8")).hexdigest(), structure.preset,
                                     assessments, evaluation["overall_observation"]),
        todos=todos, working_context=context, evaluation_needs_refresh=False,
    )
    return navigate_work(assessed, structure, requested_section, reply["recommended_todo_id"])
