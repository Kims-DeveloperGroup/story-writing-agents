"""Immutable guide review values and reconciliation against the actual draft."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
import re
import unicodedata
from uuid import uuid4

from ..writing_response_metadata import ResponseMetadata
from ._references import text_digest
from ._guide_admission import AUTHOR_DECISION_STATUSES, valid_current_author_quote
from ._catalog import FIELD_SPEC_REVISION, PRESET_SECTIONS, SECTIONS, guide_rule, section_need
from ._document import (
    SECTION_TITLES, OutlinePreset, OutlineStructure, required_sections, scope_label,
    missing_local_record_field, placeholder_field_value, substantive_evidence, substantive_text, within_scope,
)
from ._review_display import OutlineFullReviewDisplay, OutlineReviewJudgment


ISSUE_KEY_PATTERN = r"^[ A-Za-z0-9_.-]*[A-Za-z0-9][ A-Za-z0-9_.-]*\z"
_ISSUE_KEY = re.compile(ISSUE_KEY_PATTERN.removesuffix(r"\z") + r"\Z")


def valid_issue_key(value: str) -> bool:
    return len(value) <= 160 and _ISSUE_KEY.fullmatch(value) is not None


QUALITY_AXES = (
    ("field_roles", "필드별 역할", "quality.roles."),
    ("core_connections", "핵심 연결", "quality.connections."),
)
QUALITY_REVIEW_GUIDANCE = "전체 개요 재평가를 직접 선택하거나 대화에서 요청할 수 있습니다."
_QUALITY_STATUS_LABELS = {"clear": "문제없음", "improvement": "개선 가능", "required": "필수 작업 있음"}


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
    rule_version: str | None = None
    quality_observation: str | None = field(default=None, repr=False)

    @property
    def detail_observation(self) -> str:
        details = self.quality_observation or (
            "이전 평가에는 필드별 역할과 핵심 연결의 상세가 기록되어 있지 않습니다. "
            + QUALITY_REVIEW_GUIDANCE
        )
        return f"{self.overall_observation}\n\n{details}"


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
    policy_version: str | None = None
    decision_history: tuple[OutlineTodoDecision, ...] = ()
    work_type: str = "writing"
    prerequisite_issue_keys: tuple[str, ...] = ()
    basis_sources: tuple[tuple[str, str], ...] = ()
    decision_origin: bool = False

    @property
    def scope_excess(self) -> bool:
        return self.policy_version is not None and self.issue_key.startswith("scope_excess.")

    @property
    def optional_omission(self) -> bool:
        return self.policy_version is not None and self.issue_key.startswith("optional_omission.")

    @property
    def author_protected(self) -> bool:
        return self.author_decision is not None and self.author_decision.action != "reopen"

    @property
    def status(self) -> OutlineTodoStatus:
        decision = self.author_decision
        if decision is not None and decision.action != "reopen":
            if decision.action == "keep_detail":
                return OutlineTodoStatus.COMPLETED
            if decision.action == "omit_optional":
                return OutlineTodoStatus.EXCLUDED
            return OutlineTodoStatus(decision.action)
        if self.withdrawn:
            return OutlineTodoStatus.WITHDRAWN
        return OutlineTodoStatus.COMPLETED if self.resolved else OutlineTodoStatus.OPEN


@dataclass(frozen=True, slots=True)
class OutlineIdeaVersion:
    text: str
    status: str
    reason: str
    author_evidence: str | None


@dataclass(frozen=True, slots=True)
class OutlineIdea:
    id: str
    text: str
    status: str
    reason: str
    author_evidence: str | None
    history: tuple[OutlineIdeaVersion, ...] = ()
    source_scope: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineWorkingContext:
    intent: str | None = None
    ideas: tuple[OutlineIdea, ...] = ()
    open_questions: tuple[str, ...] = ()
    next_direction: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineScopeReview:
    assessment: OutlineAssessment
    outline_sha256: str
    rule_version: str
    source_versions: tuple[tuple[str, str], ...]
    invalidated_reason: str | None = None
    reviewed_revision: int = 0


@dataclass(frozen=True, slots=True)
class OutlineItemReviewFinding:
    coverage: str
    summary: str


@dataclass(frozen=True, slots=True)
class OutlineItemReview:
    scope: str
    coverage: str
    summary: str
    source_versions: tuple[tuple[str, str], ...]
    assessments: tuple[OutlineReviewJudgment, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class OutlineItemReviewResult:
    id: str
    message: str
    items: tuple[OutlineItemReview, ...]
    current: tuple[str, ...]
    current_todo_id: str | None
    relationship: OutlineItemReviewFinding | None
    basis: tuple[tuple[str, str], ...]
    rule_version: str
    response_metadata: ResponseMetadata | None = field(default=None, compare=False)
    work_key: str | None = None
    completed_task: str | None = None
    decision_version: str | None = field(default=None, compare=False)

    @property
    def output_work_key(self) -> str | None:
        """Recover an exact review-output identity from older recorded scope evidence."""
        if self.work_key is not None or self.current_todo_id is None:
            return self.work_key
        if self.relationship is not None and self.relationship.coverage == "complete" or any(
            item.coverage == "complete" and any(
                within_scope(item.scope, scope) or within_scope(scope, item.scope) for scope in self.current
            ) for item in self.items
        ):
            return "todo:" + self.current_todo_id
        return None


@dataclass(frozen=True, slots=True)
class OutlineReviewState:
    evaluation: OutlineEvaluation | None = None
    todos: tuple[OutlineTodo, ...] = ()
    working_context: OutlineWorkingContext = field(default_factory=OutlineWorkingContext)
    current_todo_id: str | None = None
    recommended_todo_id: str | None = None
    evaluation_needs_refresh: bool = False
    current_section: str | None = None
    scope_reviews: tuple[OutlineScopeReview, ...] = ()
    recommendation_reason: str | None = None
    review_recommendation: str | None = None
    last_scope_revision: int = 0
    evaluation_failed: bool = False
    # Historical identity-bound authority is retained for recovery and saved
    # review, outside the active work and provider projection.
    retired_todos: tuple[OutlineTodo, ...] = ()
    retired_scope_reviews: tuple[OutlineScopeReview, ...] = ()
    retired_ideas: tuple[OutlineIdea, ...] = ()
    changed_items: tuple[str, ...] = ()
    item_review_results: tuple[OutlineItemReviewResult, ...] = ()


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
    local_incomplete: bool = False
    review_state: str = "missing"
    reviewed_sha256: str | None = None
    reviewed_revision: int | None = None
    review_reason: str | None = None


def evaluation_keys(structure: OutlineStructure) -> tuple[str, ...]:
    required = PRESET_SECTIONS.get(structure.preset, ()) if structure.structured else required_sections(structure)
    return tuple(dict.fromkeys((*required, *(section.key for section in structure.sections))))


def evaluation_rule_current(evaluation: OutlineEvaluation, structure: OutlineStructure) -> bool:
    return not structure.structured or evaluation.rule_version == FIELD_SPEC_REVISION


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


_SCOPE_GUIDANCE_FIELDS = (
    ("purpose_and_range", "Purpose and range: "),
    ("why", "Why: "),
    ("later_document", "Later document: "),
    ("condensed_version", "Condensed version: "),
)


def valid_scope_guidance(reason: str) -> bool:
    lines = reason.split("\n")
    return "\r" not in reason and "\0" not in reason and len(lines) == len(_SCOPE_GUIDANCE_FIELDS) and all(
        line.startswith(label) and bool(line[len(label):].strip())
        for line, (_, label) in zip(lines, _SCOPE_GUIDANCE_FIELDS)
    )


def _scope_guidance_text(value: object) -> str:
    if type(value) is not dict or value.keys() != {key for key, _ in _SCOPE_GUIDANCE_FIELDS}:
        raise ValueError("Scope-excess confirmation requires all four guidance fields.")
    if any(
        type(text) is not str or not text.strip() or len(text) > 200 or "\0" in text
        for text in value.values()
    ):
        raise ValueError("Each scope-excess guidance field requires nonblank text of at most 200 characters.")
    # These are explanations, not quoted evidence. Canonicalize whitespace
    # so the durable presentation always has exactly four labeled lines.
    return "\n".join(label + " ".join(value[key].split()) for key, label in _SCOPE_GUIDANCE_FIELDS)


def exact_scope_quotes(scope: str, evidence: OutlineTodoEvidence) -> bool:
    return (
        isinstance(evidence, tuple) and bool(evidence)
        and all(item.section == scope and item.quote.strip() for item in evidence)
        and len({item.quote for item in evidence}) == len(evidence)
    )


def scope_excess_identity(scope: str, evidence: tuple[OutlineEvidenceQuote, ...], version: str) -> str:
    # NUL is forbidden by the outline/response text boundaries. Sorting makes
    # the identity independent of the order in which the same quotes arrive.
    material = "\0".join((version, scope, *sorted(item.quote for item in evidence)))
    return sha256(material.encode("utf-8")).hexdigest()[:32]


def scope_excess_current(todo: OutlineTodo, structure: OutlineStructure) -> bool:
    target = structure.target(todo.scope)
    return (
        structure.structured and todo.scope_excess and todo.policy_version == FIELD_SPEC_REVISION
        and target is not None and target.kind == "field" and target.start is not None
        and exact_scope_quotes(todo.scope, todo.evidence)
        and scope_excess_identity(todo.scope, todo.evidence, todo.policy_version) == todo.id
        and all(item.quote in target.text for item in todo.evidence)
    )


def _kept_detail(todo: OutlineTodo) -> bool:
    return todo.author_decision is not None and todo.author_decision.action == "keep_detail"


def optional_scope_blank(scope: str, structure: OutlineStructure) -> bool:
    target = structure.target(scope)
    return (
        structure.structured and target is not None and target.need == "optional"
        and target.kind in ("field", "group", "record", "fixed_group") and not target.has_content
        and not any(
            item.kind == "field" and within_scope(item.key, scope) and item.text.strip()
            and (item.has_content or not placeholder_field_value(item.text))
            for item in structure.targets
        )
        and not any(within_scope(value.scope, scope) for value in structure.unclassified)
    )


def _omitted(todo: OutlineTodo) -> bool:
    return todo.author_decision is not None and todo.author_decision.action == "omit_optional"


def omitted_optional_scopes(todos: tuple[OutlineTodo, ...], structure: OutlineStructure) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        todo.scope for todo in todos if _omitted(todo) and optional_scope_blank(todo.scope, structure)
    ))


def scope_is_omitted(scope: str, omitted: tuple[str, ...]) -> bool:
    return any(within_scope(scope, parent) for parent in omitted)


def _suppressed(todo: OutlineTodo, omitted: tuple[str, ...]) -> bool:
    # Significant contradictions and scope confirmations have independent authority.
    return todo.importance == "improvement" and scope_is_omitted(todo.scope, omitted)


def todo_status(
    todo: OutlineTodo, structure: OutlineStructure, *, omitted: tuple[str, ...] = (),
) -> OutlineTodoStatus:
    if structure.structured and not is_current_scope(todo.scope, structure):
        return OutlineTodoStatus.WITHDRAWN
    if todo.scope_excess:
        if not scope_excess_current(todo, structure):
            return OutlineTodoStatus.WITHDRAWN
        if _kept_detail(todo):
            return OutlineTodoStatus.COMPLETED
        return OutlineTodoStatus.DEFERRED if _actual_held(todo, structure) else OutlineTodoStatus.OPEN
    if _suppressed(todo, omitted):
        return OutlineTodoStatus.EXCLUDED
    status = todo.status
    if (status is OutlineTodoStatus.OPEN and structure.is_deferred(todo.scope)
            and (todo.author_decision is None or todo.author_decision.action != "reopen")):
        return OutlineTodoStatus.DEFERRED
    return status


def _actual_required(todos: tuple[OutlineTodo, ...], structure: OutlineStructure) -> tuple[OutlineTodo, ...]:
    if not structure.structured:
        return ()
    return tuple(
        todo for todo in todos if todo.importance == "required"
        and is_current_scope(todo.scope, structure) and (
            scope_excess_current(todo, structure) and not _kept_detail(todo) if todo.scope_excess
            else not todo.resolved and not todo.withdrawn
        )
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


def scope_version(structure: OutlineStructure, key: str) -> str:
    if key == "overall":
        return text_digest("\n".join(section.text for section in structure.sections))
    target = structure.target(key)
    value = structure.scope_text(key)
    context = (structure.preset, structure.structural_status(key),
               target.need if target is not None else None, value)
    if target is not None and target.kind in ("group", "fixed_group"):
        # Abstract repeat/fixed groups have no synthetic own prose. Their
        # version covers the actual ordered membership and each child's own
        # source; unrelated siblings retain their previous independent digest.
        members = tuple((item.key, item.kind, item.text, item.need, item.has_content)
                        for item in structure.targets
                        if item.key != key and within_scope(item.key, key))
        context = (*context, members)
    return text_digest(repr(context))


# Preserve the internal fixture import while production callers use scope_version.
_scope_version = scope_version


def scope_versions(structure: OutlineStructure, keys: Iterable[str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, scope_version(structure, key)) for key in dict.fromkeys(keys))


def invalidate_scope_reviews(
    records: tuple[OutlineScopeReview, ...], scope: str | None, reason: str,
    *, checked: frozenset[str] = frozenset(),
) -> tuple[OutlineScopeReview, ...]:
    if scope is None or scope == "overall":
        return records
    return tuple(replace(item, invalidated_reason=reason) if item.assessment.section not in checked and any(
        within_scope(key, scope) or within_scope(scope, key) for key, _ in item.source_versions
    ) else item for item in records)


_UNSCOPED_DECISION_IMPACT = "작성 대상이 확인되지 않은 창작 결정의 영향 범위를 검토해야 합니다."


def invalidate_context_reviews(
    records: tuple[OutlineScopeReview, ...], previous: OutlineWorkingContext, context: OutlineWorkingContext,
    *, intent_scope: str | None = None, checked: frozenset[str] = frozenset(),
) -> tuple[tuple[OutlineScopeReview, ...], OutlineWorkingContext, bool]:
    before = {idea.id: (idea.text, idea.source_scope) for idea in previous.ideas if idea.status == "confirmed"}
    after = {idea.id: (idea.text, idea.source_scope) for idea in context.ideas if idea.status == "confirmed"}
    scopes = {entry[1] for identity in before.keys() | after.keys() if before.get(identity) != after.get(identity)
              for entry in (before.get(identity), after.get(identity)) if entry is not None}
    if previous.intent != context.intent:
        scopes.add(intent_scope)
    if None in scopes or "overall" in scopes:
        context = replace(context, open_questions=tuple(dict.fromkeys((*context.open_questions, _UNSCOPED_DECISION_IMPACT))))
    for scope in scopes:
        records = invalidate_scope_reviews(records, scope, "작가가 창작 결정을 변경했습니다.", checked=checked)
    return records, context, bool(scopes)


def _scope_review_status(review: OutlineReviewState, structure: OutlineStructure, key: str, *, current: bool, draft_sha256: str | None = None):
    item = next((item for item in review.scope_reviews if item.assessment.section == key), None)
    if item is None:
        # Historical root-section judgments can still be shown by the bridge;
        # they cannot manufacture independently validated field assessments.
        return "missing", None, None
    if item.rule_version != FIELD_SPEC_REVISION or any(
        scope_version(structure, scope) != digest for scope, digest in item.source_versions
    ):
        return "stale", item, "The assessment source or writing rule changed."
    if item.invalidated_reason is not None:
        return "stale", item, item.invalidated_reason
    return ("current" if current or (item.outline_sha256 == draft_sha256 and item.reviewed_revision == review.last_scope_revision) else "previous"), item, None


def review_status(
    todos: tuple[OutlineTodo, ...], structure: OutlineStructure, *, current: bool, scope: str = "overall",
    omitted: tuple[str, ...] | None = None,
) -> tuple[OutlineWritingStatus, OutlineTodoCounts]:
    omitted = omitted_optional_scopes(todos, structure) if omitted is None else omitted
    states = ((todo, todo_status(todo, structure, omitted=omitted)) for todo in todos)
    remaining = tuple((todo, status) for todo, status in states
                      if status in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED))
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
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool, draft_sha256: str | None = None,
) -> tuple[OutlineSectionState, ...]:
    required = required_sections(structure)
    if structure.structured:
        return _structured_states(review, structure, current=current, draft_sha256=draft_sha256)
    selected = (review.current_section,) if review.current_section in SECTION_TITLES else ()
    keys = tuple(dict.fromkeys((*evaluation_keys(structure), *selected, *(
        key for todo in review.todos for key in (todo.scope, *todo.related_sections) if key in SECTION_TITLES
    ))))
    result = []
    for key in keys:
        freshness, checked, reason = _scope_review_status(review, structure, key, current=current, draft_sha256=draft_sha256)
        status, counts = review_status(
            tuple(todo for todo in review.todos if todo.scope == key), structure,
            current=current or freshness in ("current", "previous"),
        )
        section = structure.section(key)
        content = "missing" if section is None else "present" if section.has_content else "empty"
        related = tuple(todo.id for todo in review.todos if todo.scope == "overall" and key in todo.related_sections)
        result.append(OutlineSectionState(key, key in required, content, status, counts, related,
            review_state=freshness, reviewed_sha256=checked.outline_sha256 if checked else None,
            reviewed_revision=checked.reviewed_revision if checked else None, review_reason=reason))
    return tuple(result)


def _title_coherence_issue(structure: OutlineStructure) -> tuple[str, str] | None:
    # Stable catalog title-group identities. The title_status validator admits
    # exactly 미정 / 가제 / 확정; these two values commit to a named title.
    status, title = structure.target("work/f:title_status"), structure.target("work/f:title")
    if status is None or title is None:
        return None
    if status.has_content and status.text in ("가제", "확정") and not title.has_content:
        return title.key, "A provisional or confirmed title state requires a written title."
    if title.has_content and (not status.has_content or status.text == "미정"):
        return status.key, "Review the title state: a written title needs a provisional or confirmed state."
    return None


def _local_missing(structure: OutlineStructure, scope: str) -> tuple[str, ...]:
    title_issue = _title_coherence_issue(structure)
    result = [title_issue[0]] if title_issue and within_scope(title_issue[0], scope) else []
    for item in structure.targets:
        if within_scope(item.key, scope) and missing_local_record_field(structure, item):
            result.append(item.key)
    return tuple(result)


def _structured_states(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool, draft_sha256: str | None = None,
) -> tuple[OutlineSectionState, ...]:
    ordered = []
    for section in evaluation_keys(structure):
        ordered.append(section)
        ordered.extend(target.key for target in structure.targets if target.key.startswith(section + "/"))
    omitted = omitted_optional_scopes(review.todos, structure)
    overall_status, overall_counts = review_status(review.todos, structure, current=current, omitted=omitted)
    result = [OutlineSectionState(
        "overall", True, "present" if any(section.has_content for section in structure.sections) else "empty",
        overall_status, overall_counts, (), scope_label("overall"), "required", None,
        "전체 개요의 실제 필수 충족과 내용 사이의 일관성을 확인합니다.",
        bool(_actual_required(review.todos, structure) or _mechanical_unmet(structure, "overall")),
        review_state="current" if current else "stale" if review.evaluation else "missing",
        reviewed_sha256=review.evaluation.outline_sha256 if review.evaluation else None,
    )]
    for key in ordered:
        target = structure.target(key)
        field_or_group = target is not None
        own = tuple(todo for todo in review.todos if todo.scope != "overall" and within_scope(todo.scope, key))
        freshness, checked, reason = _scope_review_status(review, structure, key, current=current, draft_sha256=draft_sha256)
        # New actual-scope records provide their own validity. Legacy documents
        # may retain whole-outline status, but no historical field is newly verified.
        if checked is None and target is not None and target.kind in ("group", "fixed_group") and target.has_content:
            children = tuple(item for item in structure.targets if within_scope(item.key, key) and item.kind == "field"
                             and (item.has_content or item.required))
            child_states = tuple(_scope_review_status(review, structure, item.key, current=current, draft_sha256=draft_sha256)[0]
                                 for item in children)
            if child_states and all(state in ("current", "previous") for state in child_states):
                freshness = "current" if all(state == "current" for state in child_states) else "previous"
            elif any(state == "stale" for state in child_states):
                freshness = "stale"
        scope_current = freshness in ("current", "previous")
        status, counts = review_status(own, structure, current=scope_current, scope=key, omitted=omitted)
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
            parent, purpose = None, guide_rule(rule) if rule else None
        unsatisfied = bool(scope_current and checked is not None and not checked.assessment.satisfied and content == "present")
        actual = bool(_actual_required(own, structure) or _mechanical_unmet(structure, key) or unsatisfied and required)
        if unsatisfied and required:
            status = OutlineWritingStatus.IN_PROGRESS
        local_incomplete = field_or_group and target.kind in ("record", "field", "fixed_group") and bool(_local_missing(structure, key))
        if (local_incomplete or unsatisfied and not required) and scope_current and status is OutlineWritingStatus.COMPLETE:
            status = OutlineWritingStatus.REQUIRED_MET
        result.append(OutlineSectionState(
            key, required, content, status, counts, related, scope_label(key), need, parent, purpose, actual,
            local_incomplete, freshness, checked.outline_sha256 if checked else None,
            checked.reviewed_revision if checked else None, reason,
        ))
    # A verified unsatisfied required child is a real requirement even when
    # Plot has not proposed an additional task. Reflect it at each ancestor.
    unmet = {entry.section for entry in result if entry.actual_required_unmet}
    result = [replace(entry, actual_required_unmet=True,
                      status=OutlineWritingStatus.IN_PROGRESS if entry.status in (OutlineWritingStatus.COMPLETE,
                         OutlineWritingStatus.REQUIRED_MET) else entry.status)
              if any(within_scope(key, entry.section) for key in unmet) else entry for entry in result]
    return tuple(result)


def projected_assessments(
    review: OutlineReviewState, structure: OutlineStructure, *, current: bool, draft_sha256: str | None = None,
) -> tuple[OutlineAssessment, ...]:
    existing = {} if review.evaluation is None else {entry.section: entry for entry in review.evaluation.sections}
    states = {item.section: item for item in section_states(review, structure, current=current, draft_sha256=draft_sha256)}
    result = []
    for key, state in states.items():
        if key == "overall":
            continue
        freshness, item, reason = _scope_review_status(review, structure, key, current=current, draft_sha256=draft_sha256)
        if item is not None:
            entry = item.assessment
            if reason:
                entry = replace(entry, reason=entry.reason + " " + reason)
            if state.actual_required_unmet or state.local_incomplete:
                entry = replace(entry, satisfied=False, reason=entry.reason + " 필수 하위 내용이나 확인이 남아 있습니다.")
            result.append(entry)
        elif key in existing:
            result.append(existing[key])
        elif structure.structured:
            # The structural value is shown for context only. No new semantic
            # satisfaction is inferred from a missing judgment, even if TODOs are empty.
            target = structure.target(key)
            result.append(OutlineAssessment(key, False, state.rule or "A current assessment is needed.", None))
    return tuple(result)


def available_todo_actions(
    todo: OutlineTodo, structure: OutlineStructure, *, omitted: tuple[str, ...] = (),
) -> tuple[str, ...]:
    status = todo_status(todo, structure, omitted=omitted)
    if todo.scope_excess:
        if not scope_excess_current(todo, structure):
            return ()
        if status is OutlineTodoStatus.OPEN:
            return ("start", "keep_detail", "defer")
        if status is OutlineTodoStatus.DEFERRED:
            return ("reopen", "keep_detail")
        return ("reopen",)
    if _suppressed(todo, omitted) and not _omitted(todo):
        return ()
    can_omit = todo.importance == "improvement" and optional_scope_blank(todo.scope, structure)
    if status is OutlineTodoStatus.OPEN:
        return ("start", "complete", "defer", "exclude", *(("omit_optional",) if can_omit else ()))
    if status is OutlineTodoStatus.DEFERRED:
        return ("reopen", "complete", "exclude", *(("omit_optional",) if can_omit else ()))
    return ("reopen",)


def _decision_history(todo: OutlineTodo) -> tuple[OutlineTodoDecision, ...]:
    previous = todo.author_decision
    if previous is not None:
        return (*todo.decision_history, previous)
    return todo.decision_history


def refresh_optional_omissions(review: OutlineReviewState, structure: OutlineStructure) -> OutlineReviewState:
    """Release a writing omission when its original blank target is no longer eligible."""
    changed = tuple(
        replace(
            todo, author_decision=OutlineTodoDecision("reopen", "The optional target has changed."),
            decision_history=_decision_history(todo), resolved=True,
        )
        if _omitted(todo) and not optional_scope_blank(todo.scope, structure) else todo
        for todo in review.todos
    )
    return review if changed == review.todos else replace(review, todos=changed)


def decide_todo(
    review: OutlineReviewState, todo_id: str, action: str, reason: str | None,
    *, structure: OutlineStructure | None = None,
) -> OutlineReviewState:
    aliases = {"completed": "complete", "deferred": "defer", "excluded": "exclude"}
    if action not in ("completed", "deferred", "excluded", "reopen", "keep_detail", "omit_optional"):
        raise ValueError("Choose a valid outline TODO decision.")
    found = next((todo for todo in review.todos if todo.id == todo_id), None)
    if found is None:
        raise ValueError("Choose a known outline TODO.")
    if found.scope_excess or action in ("keep_detail", "omit_optional") or _omitted(found):
        if structure is None or aliases.get(action, action) not in available_todo_actions(
            found, structure, omitted=omitted_optional_scopes(review.todos, structure),
        ):
            raise ValueError("Choose a current, eligible outline decision. Keep detail requires the exact current scope evidence.")
    if found.withdrawn and action != "reopen":
        raise ValueError("Reopen the withdrawn outline TODO before making another decision.")
    changed = replace(
        found, author_decision=OutlineTodoDecision(action, reason),
        resolved=False if action == "reopen" else True if action == "keep_detail" else found.resolved,
        withdrawn=False, reopen_suggestion=None, decision_history=_decision_history(found),
    )
    selected = replace(
        review, todos=tuple(changed if todo.id == todo_id else todo for todo in review.todos),
        current_todo_id=None if action != "reopen" and review.current_todo_id == todo_id else review.current_todo_id,
        recommended_todo_id=None if action != "reopen" and review.recommended_todo_id == todo_id else review.recommended_todo_id,
    )
    if structure is not None:
        recommendation, rationale = recommended_work(selected, structure)
        selected = replace(selected, recommended_todo_id=recommendation, recommendation_reason=rationale)
    return selected


def optional_scope_action(
    review: OutlineReviewState, structure: OutlineStructure, scope: str,
) -> str | None:
    if not optional_scope_blank(scope, structure):
        return None
    omitted = omitted_optional_scopes(review.todos, structure)
    if scope in omitted:
        return "reopen"
    return None if scope_is_omitted(scope, omitted) else "omit_optional"


def decide_optional_scope(
    review: OutlineReviewState, structure: OutlineStructure, scope: str, action: str,
) -> OutlineReviewState:
    if optional_scope_action(review, structure, scope) != action:
        raise ValueError("Choose the current unwritten optional target and its available decision.")
    if action == "reopen":
        # A target has one current omission authority even if it has several old improvements.
        todo = next(item for item in review.todos if item.scope == scope and _omitted(item))
    else:
        todo = next((
            item for item in review.todos if item.scope == scope and "omit_optional" in available_todo_actions(
                item, structure, omitted=omitted_optional_scopes(review.todos, structure),
            )
        ), None)
        if todo is None:
            target = structure.target(scope)
            todo = OutlineTodo(
                uuid4().hex, "optional_omission.writer", scope, (scope,),
                f"Decide whether to write {target.label}.", "improvement", target.purpose, None,
                policy_version=FIELD_SPEC_REVISION,
            )
            review = replace(review, todos=(*review.todos, todo))
    return decide_todo(review, todo.id, action, None, structure=structure)


def review_payload(review: OutlineReviewState | None) -> dict[str, object] | None:
    if review is None:
        return None
    payload = asdict(replace(review, item_review_results=(), changed_items=()))
    for key in ("retired_todos", "retired_scope_reviews", "retired_ideas", "item_review_results", "changed_items"):
        del payload[key]
    if payload["evaluation"] is not None:
        del payload["evaluation"]["quality_observation"]
        if payload["evaluation"]["rule_version"] is None:
            del payload["evaluation"]["rule_version"]
    for todo in payload["todos"]:
        if not todo["withdrawn"]:
            del todo["withdrawn"]
        if todo["policy_version"] is None:
            del todo["policy_version"]
        # The current author decision is sufficient for Plot. Prior decisions
        # remain in persisted history rather than increasing each request.
        del todo["decision_history"]
    return payload


def _normalize(value: str) -> str:
    return " ".join(re.split(r"[\s_-]+", unicodedata.normalize("NFKC", value).casefold())).strip(" .")


def _same_issue(first: OutlineTodo, second: OutlineTodo) -> bool:
    if first.scope_excess or second.scope_excess:
        return first.scope_excess and second.scope_excess and first.id == second.id
    if first.optional_omission or second.optional_omission:
        return first.optional_omission and second.optional_omission and first.scope == second.scope
    if first.scope != second.scope:
        return False
    if _normalize(first.issue_key) == _normalize(second.issue_key):
        return True
    return (
        set(first.related_sections) == set(second.related_sections)
        and first.work_type == second.work_type
        and " ".join(first.task.casefold().split()) == " ".join(second.task.casefold().split())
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
    if not valid_issue_key(item["issue_key"]) or not item["task"].strip():
        raise ValueError("Plot returned an empty outline task.")
    raw_key = item["issue_key"]
    key = _normalize(raw_key)
    identity, version = uuid4().hex, None
    if structure.structured and raw_key.startswith("scope_excess."):
        target = structure.target(scope)
        quotes = item["evidence"]
        reason = _scope_guidance_text(item["reason"])
        if (
            target is None or target.kind != "field" or type(quotes) is not list
            or not 1 <= len(quotes) <= MAX_TODO_EVIDENCE_QUOTES
            or any(type(quote) is not str for quote in quotes)
            or item["importance"] != "required"
        ):
            raise ValueError("Scope-excess confirmation requires a field, exact quote strings, and required importance.")
        # Plot supplies only the quotations. The app binds them to the selected
        # field, verifies exact membership and stores the named evidence.
        evidence = _todo_evidence(
            [{"section": scope, "quote": quote} for quote in dict.fromkeys(quotes)], structure, draft, None,
        )
        if not exact_scope_quotes(scope, evidence):
            raise ValueError("Scope-excess confirmations require distinct exact quotes from the selected field.")
        version = FIELD_SPEC_REVISION
        identity = scope_excess_identity(scope, evidence, version)
        key = "scope_excess." + identity
    else:
        reason = item["reason"]
        if type(reason) is not str or not reason.strip():
            raise ValueError("Plot returned an empty outline task reason.")
        evidence = _todo_evidence(item["evidence"], structure, draft, None)
        if structure.structured and raw_key.startswith("optional_omission."):
            if item["importance"] != "improvement" or evidence is not None or not optional_scope_blank(scope, structure):
                raise ValueError("An optional omission decision requires an unwritten optional target.")
            version = FIELD_SPEC_REVISION
            key = raw_key
    related = related_sections(scope, item["related_sections"], evidence)
    work_type = item.get("work_type", "decision" if version is not None else "writing")
    prerequisites = tuple(dict.fromkeys(item.get("prerequisite_issue_keys", ())))
    if work_type not in ("writing", "decision") or any(not valid_issue_key(key) for key in prerequisites):
        raise ValueError("Invalid outline task type or prerequisites.")
    return OutlineTodo(identity, key, scope, related, item["task"], item["importance"], reason,
                       evidence, policy_version=version, work_type=work_type,
                       prerequisite_issue_keys=prerequisites, basis_sources=scope_versions(structure, related),
                       decision_origin=work_type == "decision")


def _assessment_covered_by_todo(todo: OutlineTodo, assessment: OutlineAssessment) -> bool:
    if within_scope(todo.scope, assessment.section):
        return True
    # A linked cross-section finding can account for a root judgment when
    # both cite the same evidence there. A related target alone may have an
    # independent omission or a different unresolved problem.
    if assessment.evidence is None or not any(
        within_scope(key, assessment.section) for key in todo.related_sections
    ):
        return False
    if isinstance(todo.evidence, tuple):
        return any(within_scope(item.section, assessment.section) and item.quote == assessment.evidence
                   for item in todo.evidence)
    return todo.evidence == assessment.evidence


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
            todo.importance == "required" and not todo.resolved and not todo.withdrawn
            and _assessment_covered_by_todo(todo, assessment)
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
    optional_missing = set(_local_missing(structure, "overall"))
    title_issue = _title_coherence_issue(structure)
    actual = _actual_required(semantic, structure)
    for target in structure.targets:
        if not target.required and target.key in ("work/f:title_status", "work/f:main_genre") and (
            target.start is not None and target.text and not target.has_content
            and not placeholder_field_value(target.text)
        ):
            tasks.append(OutlineTodo(
                f"structure:{target.key}", "invalid_field", target.key, (target.key,),
                f"Review {target.label}.", "improvement", target.purpose, None,
            ))
            continue
        if target.key in optional_missing:
            if not any(todo.scope == target.key and not todo.scope_excess and not todo.resolved and not todo.withdrawn
                       for todo in semantic):
                title_incoherent = title_issue is not None and title_issue[0] == target.key
                tasks.append(OutlineTodo(
                    f"structure:{target.key}", "title_coherence" if title_incoherent else "optional_partial",
                    target.key, (target.key,), f"Review {target.label} within the optional item.", "improvement",
                    title_issue[1] if title_incoherent else target.purpose, None,
                ))
            continue
        if not target.required or target.has_content or target.kind not in ("field", "group"):
            continue
        if any(todo.scope == target.key and not todo.scope_excess for todo in actual):
            continue
        tasks.append(OutlineTodo(
            f"structure:{target.key}", "required_field" if target.kind == "field" else "required_record",
            target.key, (target.key,), f"Develop {target.label}.", "required", target.purpose, None,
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
        if any(todo.importance == "required" and _assessment_covered_by_todo(todo, assessment)
               for todo in (*tasks, *actual)):
            continue
        tasks.append(OutlineTodo(
            f"structure:{assessment.section}", "required_section", assessment.section, (assessment.section,),
            f"Develop {scope_label(assessment.section)}.", "required", assessment.reason, assessment.evidence,
        ))
    return tuple(tasks)


def _reconcile_policy_todo(todo: OutlineTodo, structure: OutlineStructure) -> OutlineTodo:
    # Neither provider judgments nor new reasons can change app-owned policy
    # evidence or author decisions. Content changes retire an old confirmation;
    # the changed exact excerpts must be reported separately.
    if todo.scope_excess:
        unresolved = scope_excess_current(todo, structure) and not _kept_detail(todo)
        return replace(todo, resolved=not unresolved, withdrawn=False)
    if not optional_scope_blank(todo.scope, structure):
        return replace(todo, resolved=True, withdrawn=False)
    return todo


def _reconcile_semantic(
    todo: OutlineTodo, judgment: dict[str, object], structure: OutlineStructure, draft: str,
) -> OutlineTodo:
    disposition = judgment["disposition"]
    if _omitted(todo) and optional_scope_blank(todo.scope, structure):
        return todo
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
                       related_sections=related_sections(todo.scope, judgment["related_sections"], evidence),
                       work_type=judgment.get("work_type", todo.work_type),
                       prerequisite_issue_keys=tuple(dict.fromkeys(judgment.get("prerequisite_issue_keys", todo.prerequisite_issue_keys))),
                       decision_origin=todo.decision_origin or todo.work_type == "decision" or judgment.get("work_type") == "decision")
    withdrawn = disposition == "withdrawn" or (todo.withdrawn and disposition == "reconsider")
    if disposition in ("corrected", "withdrawn"):
        suggestion = None
    return replace(base, resolved=disposition == "resolved", withdrawn=withdrawn, reopen_suggestion=suggestion,
                   basis_sources=scope_versions(structure, base.related_sections))


def _reconcile(
    previous: tuple[OutlineTodo, ...], dispositions: dict[str, dict[str, object]],
    new: tuple[OutlineTodo, ...], structure: OutlineStructure,
    assessments: tuple[OutlineAssessment, ...], draft: str, *, partial: bool = False,
) -> tuple[OutlineTodo, ...]:
    omitted = omitted_optional_scopes(previous, structure)
    semantic = {}
    for todo in previous:
        if todo.scope_excess or todo.optional_omission:
            semantic[todo.id] = _reconcile_policy_todo(todo, structure)
        elif not todo.id.startswith("structure:") and (
            not structure.structured or is_current_scope(todo.scope, structure)
        ):
            judgment = dispositions.get(todo.id)
            semantic[todo.id] = todo if partial and judgment is None else _reconcile_semantic(
                todo, dispositions[todo.id], structure, draft)
    fresh = []
    for todo in new:
        if _suppressed(todo, omitted):
            continue
        if todo.scope_excess and any(
            other.scope_excess and other.id == todo.id for other in (*previous, *fresh)
        ):
            # Identical content and rule identity are one finding, including
            # when the writer already approved keeping that exact excerpt.
            continue
        if todo.optional_omission:
            prior = next((other for other in (*semantic.values(), *fresh)
                          if other.optional_omission and other.scope == todo.scope), None)
            if prior is not None:
                if prior.id in semantic and prior.resolved and not prior.author_protected:
                    semantic[prior.id] = replace(prior, resolved=False, withdrawn=False)
                continue
        fresh.append(todo)
    new = tuple(fresh)
    # Evaluate structure against the updated semantic work, including corrected
    # importance and withdrawal, before projecting app-owned structural TODOs.
    by_structure = {todo.id: todo for todo in _structural_todos(
        structure, assessments, (*semantic.values(), *new),
    )}
    checked_sections = {assessment.section for assessment in assessments}
    result = []
    for todo in previous:
        if todo.scope_excess or todo.optional_omission:
            result.append(semantic[todo.id])
            continue
        if structure.structured and not is_current_scope(todo.scope, structure):
            result.append(todo)
            continue
        if structure.structured and todo.id.startswith("structure:"):
            observed = by_structure.pop(todo.id, None)
            if partial and observed is None and todo.issue_key == "required_section" and todo.scope not in checked_sections:
                result.append(todo)
                continue
            base = todo if observed is None else replace(
                observed, author_decision=todo.author_decision, decision_history=todo.decision_history,
            )
            result.append(replace(base, resolved=observed is None, reopen_suggestion=todo.reopen_suggestion))
            continue
        judgment = dispositions.get(todo.id)
        if not todo.id.startswith("structure:"):
            if partial and judgment is None:
                result.append(todo)
                continue
            changed = semantic[todo.id]
            if judgment["disposition"] == "corrected" and any(
                other.id != todo.id and _same_issue(changed, other)
                for other in (*previous, *semantic.values())
            ):
                raise ValueError("Plot corrected an outline TODO into a duplicate identity.")
            result.append(changed)
            continue
        if partial and todo.scope not in checked_sections and todo.id != "structure:overall":
            result.append(todo)
            continue
        if judgment is None:
            judgment = {"disposition": "continuing", "reason": todo.reason, "evidence": None}
        if judgment["evidence"] is not None or judgment["disposition"] not in ("continuing", "resolved", "reconsider"):
            raise ValueError("Plot cannot change app-owned structural TODO judgments.")
        observed = by_structure.pop(todo.id, None)
        base = todo if observed is None else replace(
            observed, author_decision=todo.author_decision, decision_history=todo.decision_history,
        )
        suggestion = todo.reopen_suggestion
        if judgment["disposition"] == "reconsider" and todo.author_decision is not None:
            suggestion = OutlineTodoReconsideration(judgment["reason"], None)
        result.append(replace(base, resolved=observed is None, reopen_suggestion=suggestion))
    result.extend(by_structure.values())
    for todo in new:
        if any(_same_issue(todo, prior) for prior in (*previous, *result)):
            raise ValueError("Plot duplicated an existing TODO instead of reconciling its identity.")
        result.append(todo)
    return tuple(result)


def _update_context(
    previous: OutlineWorkingContext, updates: dict[str, object], author_text: str | None, source_scope: str | None,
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
        normalized_text = _normalize(item["text"])
        if any(identity != prior_id and _normalize(idea.text) == normalized_text for identity, idea in ideas.items()):
            raise ValueError("Plot duplicated a working-context idea instead of updating its identity.")
        status, evidence = item["status"], item["author_evidence"]
        needs_evidence = status in AUTHOR_DECISION_STATUSES or (
            previous_idea is not None and previous_idea.status in AUTHOR_DECISION_STATUSES
        )
        if (needs_evidence or evidence is not None) and not valid_current_author_quote(evidence, author_text):
            raise ValueError("Plot cited an author decision outside the current author input.")
        identity = prior_id or uuid4().hex
        if previous_idea is not None and evidence is None:
            evidence = previous_idea.author_evidence
        history = previous_idea.history if previous_idea is not None else ()
        if previous_idea is not None and (previous_idea.text, previous_idea.status, previous_idea.reason, previous_idea.author_evidence) != (
            item["text"], status, item["reason"], evidence
        ):
            history += (OutlineIdeaVersion(previous_idea.text, previous_idea.status, previous_idea.reason,
                                          previous_idea.author_evidence),)
        ideas[identity] = OutlineIdea(identity, item["text"], status, item["reason"], evidence, history,
                                      previous_idea.source_scope if previous_idea is not None else source_scope)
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
    omitted = omitted_optional_scopes(review.todos, structure)
    return tuple(todo for todo in review.todos if todo_status(todo, structure, omitted=omitted) is OutlineTodoStatus.OPEN)


def recommended_work(review: OutlineReviewState, structure: OutlineStructure) -> tuple[str | None, str | None]:
    eligible = _eligible_work(review, structure)
    current = next((todo for todo in eligible if todo.id == review.current_todo_id), None)
    if current is not None:
        choices = (current,)
        priority = "선택한 현재 작업을 이어갑니다."
    else:
        unresolved_keys = {_normalize(todo.issue_key) for todo in review.todos if todo.work_type == "decision"
                           and todo_status(todo, structure) in (OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED)}
        actionable = tuple(todo for todo in eligible if not any(_normalize(key) in unresolved_keys
                           for key in todo.prerequisite_issue_keys))
        prerequisite_keys = {_normalize(key) for todo in eligible for key in todo.prerequisite_issue_keys}
        blockers = tuple(todo for todo in actionable if todo.work_type == "decision" and _normalize(todo.issue_key) in prerequisite_keys)
        required = tuple(todo for todo in actionable if todo.importance == "required")
        choices = blockers or required or actionable
        priority = ("진행에 필요한 선행 결정을 검토합니다." if blockers else "필수 작업을 검토합니다." if required
                    else "선택 가능한 개선 작업을 검토합니다.")
    if not choices:
        return None, None
    chosen = next((todo for todo in choices if todo.id == review.recommended_todo_id), choices[0])
    reason = review.recommendation_reason if chosen.id == review.recommended_todo_id else None
    return chosen.id, reason or f"{priority} {chosen.reason}"


def navigate_work(
    review: OutlineReviewState, structure: OutlineStructure, requested_section: str | None,
    recommended: str | None, reason: str | None = None,
) -> OutlineReviewState:
    section = review.current_section if requested_section is None else requested_section
    if structure.structured and section is not None and not is_current_scope(section, structure):
        section = None
    selected = replace(review, current_section=section, recommended_todo_id=recommended, recommendation_reason=reason)
    eligible = _eligible_work(selected, structure)
    if not any(todo.id == selected.current_todo_id and (section is None or within_scope(todo.scope, section)) for todo in eligible):
        selected = replace(selected, current_todo_id=None)
    recommendation, rationale = recommended_work(selected, structure)
    return replace(selected, recommended_todo_id=recommendation, recommendation_reason=rationale)


def _validate_prerequisites(todos: tuple[OutlineTodo, ...]) -> None:
    by_key: dict[str, list[OutlineTodo]] = {}
    for todo in todos:
        by_key.setdefault(_normalize(todo.issue_key), []).append(todo)
    for todo in todos:
        for key in todo.prerequisite_issue_keys:
            found = by_key.get(_normalize(key), [])
            if len(found) != 1 or found[0].id == todo.id or not (found[0].decision_origin or found[0].work_type == "decision"):
                raise ValueError("Unknown or ambiguous prerequisite creative decision.")
    done: set[str] = set()
    def visit(todo: OutlineTodo, seen: frozenset[str]) -> None:
        if todo.id in done:
            return
        if todo.id in seen:
            raise ValueError("Circular outline task prerequisites.")
        for key in todo.prerequisite_issue_keys:
            visit(by_key[_normalize(key)][0], seen | {todo.id})
        done.add(todo.id)
    for todo in todos:
        visit(todo, frozenset())


def validate_scope_assessments(
    rows: list[dict[str, object]], structure: OutlineStructure, draft: str,
    *, partial: bool, revision: int,
) -> tuple[tuple[OutlineScopeReview, ...], tuple[str, ...]]:
    entries: list[OutlineScopeReview] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for row in rows:
        key = row["section"]
        if not isinstance(key, str) or key not in scope_keys(structure) or key in seen:
            raise ValueError("Invalid or duplicate outline assessment target.")
        seen.add(key)
        refs = tuple(row["related_evidence"])
        related = tuple(entry["section"] for entry in refs)
        if any(item not in scope_keys(structure) for item in related):
            raise ValueError("Invalid outline assessment evidence target.")
        source = structure.scope_text(key)
        quote = row["evidence"]
        if row["satisfied"] and (quote is None or not quote.strip()):
            raise ValueError("Satisfied scope judgment requires an exact substantive source quote.")
        try:
            if quote is not None and (source is None or quote not in source):
                raise ValueError("Assessment quote is outside its own target.")
            if row["satisfied"] and (source is None or quote is None or not substantive_evidence(source, quote)
                                      or structure.structural_status(key) != "present"):
                raise ValueError("Plot marked an unwritten target as satisfied.")
            if refs:
                _todo_evidence(list(refs), structure, draft, None)
        except ValueError:
            if not partial:
                raise
            skipped.append(key)
            continue
        entries.append(OutlineScopeReview(
            OutlineAssessment(key, row["satisfied"], row["reason"], quote), text_digest(draft),
            FIELD_SPEC_REVISION, scope_versions(structure, (key, *related)), reviewed_revision=revision,
        ))
    if partial and skipped:
        # A finding citing an invalid assessment cannot support a downstream
        # judgment; independent findings remain usable.
        invalid = set(skipped)
        while True:
            dependent = {item.assessment.section for item in entries if any(
                within_scope(scope, key) or within_scope(key, scope)
                for scope, _ in item.source_versions if scope != item.assessment.section for key in invalid
            )}
            if dependent <= invalid:
                break
            invalid.update(dependent)
        entries = [item for item in entries if item.assessment.section not in invalid]
        skipped = sorted(invalid)
    if not partial:
        required = {key for key in (scope_keys(structure) if structure.structured else evaluation_keys(structure))
                    if (target := structure.target(key)) is None or target.kind not in ("group", "fixed_group")}
        if not required.issubset(seen):
            raise ValueError("전체 개요 평가에 필요한 항목이 누락되었습니다. " + ", ".join(sorted(required - seen)))
    return tuple(entries), tuple(skipped)


def _new_tasks(
    rows: list[dict[str, object]], structure: OutlineStructure, draft: str,
    *, partial: bool,
) -> tuple[tuple[OutlineTodo, ...], tuple[str, ...], dict[str, list[str]]]:
    accepted: list[OutlineTodo] = []
    skipped: list[str] = []
    targets: dict[str, list[str]] = {}
    for row in rows:
        scope = row["scope"]
        if not is_current_scope(scope, structure) or any(key not in scope_keys(structure) for key in row["related_sections"]):
            raise ValueError("Unknown outline task scope.")
        try:
            todo = _new_todo(row, structure, draft)
            checks = todo.related_sections or (() if scope == "overall" else (scope,))
            if isinstance(todo.evidence, str) and not any(todo.evidence in (structure.scope_text(key) or "") for key in checks):
                raise ValueError("Legacy quote is outside the admitted related target.")
        except ValueError:
            if not partial:
                raise
            skipped.append(scope)
            continue
        accepted.append(todo)
        targets.setdefault(_normalize(row["issue_key"]), []).append(todo.id)
    return tuple(accepted), tuple(skipped), targets


def _resolve_recommendation(
    recommendation: dict[str, str] | None, previous: OutlineReviewState, todos: tuple[OutlineTodo, ...],
    new_targets: dict[str, list[str]], structure: OutlineStructure,
) -> tuple[str | None, str | None]:
    if recommendation is None:
        return None, None
    kind, _, identity = recommendation["target_key"].partition(":")
    prior_ids = {todo.id for todo in previous.todos}
    actual_ids = {todo.id for todo in todos}
    if kind == "todo":
        structural_scope = structural_todo_scope(identity)
        valid = identity in prior_ids or structural_scope is not None and is_current_scope(structural_scope, structure)
        candidates = (identity,) if valid and identity in actual_ids else ()
    else:
        candidates_for_key = new_targets.get(_normalize(identity)) if kind == "issue" else None
        candidates = tuple(dict.fromkeys(item for item in candidates_for_key or ()
                                         if item in actual_ids and item not in prior_ids))
    return (candidates[0], recommendation["reason"]) if len(candidates) == 1 else (None, None)



def guide_recommendation_matches(
    recommendation: dict[str, str], previous: OutlineReviewState, projected: OutlineReviewState,
) -> bool:
    """Verify normal selection retained the provider's recommendation."""
    if projected.recommended_todo_id is None or projected.recommendation_reason != recommendation["reason"]:
        return False
    kind, _, identity = recommendation["target_key"].partition(":")
    if kind == "todo":
        return identity == projected.recommended_todo_id
    if kind == "issue":
        prior_ids = {todo.id for todo in previous.todos}
        matching = tuple(todo.id for todo in projected.todos
                         if todo.id not in prior_ids and _normalize(todo.issue_key) == _normalize(identity))
        return matching == (projected.recommended_todo_id,)
    return False


def retire_record_work(
    review: OutlineReviewState, structure: OutlineStructure, retired: frozenset[str],
    renamed: tuple[str, str] | None,
) -> tuple[OutlineReviewState, frozenset[str]]:
    """Keep old work and evidence historical; transfer only an explicit identity match."""
    def affected(scope: str | None) -> bool:
        return scope is not None and any(within_scope(scope, record) for record in retired)

    def mapped(scope: str | None) -> str | None:
        if scope is None or not affected(scope):
            return scope
        if renamed is not None and within_scope(scope, renamed[0]):
            target = renamed[1] + scope[len(renamed[0]):]
            return target if is_current_scope(target, structure) else None
        return None

    def evidence_affected(evidence: OutlineTodoEvidence) -> bool:
        return isinstance(evidence, tuple) and any(affected(item.section) for item in evidence)

    active, historical = [], []
    identities = {}
    for todo in review.todos:
        changed = (affected(todo.scope) or any(affected(scope) for scope in todo.related_sections)
                   or any(affected(scope) for scope, _ in todo.basis_sources)
                   or evidence_affected(todo.evidence)
                   or (todo.reopen_suggestion is not None and evidence_affected(todo.reopen_suggestion.evidence)))
        if not changed:
            active.append(todo)
            continue
        historical.append(todo)
        scope = mapped(todo.scope)
        if scope is None or todo.scope_excess or todo.optional_omission:
            continue
        related = related_sections(scope, (new for key in todo.related_sections if (new := mapped(key)) is not None))
        identity = todo.id
        if identity.startswith("structure:") and scope != todo.scope:
            identity = ("structure:raw:" if identity.startswith("structure:raw:") else "structure:") + scope
        decision = todo.author_decision
        if decision is not None and decision.action in ("keep_detail", "omit_optional"):
            decision = None
        # Preserve the ordinary work disposition, as with any direct edit.
        # Old evidence and reconsideration do not authorize the new scope;
        # current structural and review checks still govern completion.
        changed_todo = replace(todo, id=identity, scope=scope, related_sections=related,
                               evidence=None, basis_sources=(), reopen_suggestion=None,
                               author_decision=decision)
        active.append(changed_todo)
        identities[todo.id] = identity
    # A task depending on a removed decision must also await new review.
    # Otherwise its old prerequisite would be missing or silently bypassed.
    while True:
        by_key = {_normalize(todo.issue_key) for todo in active if todo.decision_origin or todo.work_type == "decision"}
        retired_keys = {_normalize(todo.issue_key) for todo in historical if todo.decision_origin or todo.work_type == "decision"} - by_key
        invalid = [todo for todo in active if any(_normalize(key) in retired_keys for key in todo.prerequisite_issue_keys)]
        if not invalid:
            break
        for todo in invalid:
            active.remove(todo)
            if original := next((item for item in review.todos if item.id == todo.id or identities.get(item.id) == todo.id), None):
                if original not in historical:
                    historical.append(original)
                identities.pop(original.id, None)
    historical_ids = frozenset(todo.id for todo in historical)
    active_ids = {todo.id for todo in active}

    def selection(identity: str | None) -> str | None:
        if identity in historical_ids:
            return identities.get(identity)
        return identity if identity in active_ids else None

    def assessment_affected(item: OutlineScopeReview) -> bool:
        return any(within_scope(scope, record) or within_scope(record, scope)
                   for record in retired for scope in (item.assessment.section, *(key for key, _ in item.source_versions)))

    identity_changed = "작성 대상의 기록 구분이 변경되어 다시 검토해야 합니다."
    historical_scopes = tuple(item for item in review.scope_reviews if affected(item.assessment.section) or (
        assessment_affected(item) and item.invalidated_reason != identity_changed))
    scope_reviews = tuple(
        replace(item, invalidated_reason=identity_changed) if assessment_affected(item) else item
        for item in review.scope_reviews if not affected(item.assessment.section)
    )
    historical_ideas = tuple(item for item in review.working_context.ideas if affected(item.source_scope))
    ideas = [item for item in review.working_context.ideas if not affected(item.source_scope)]
    for idea in historical_ideas:
        scope = mapped(idea.source_scope)
        if scope is not None and idea.status != "pending" and idea.author_evidence is not None:
            ideas.append(replace(idea, source_scope=scope))
    current_section = mapped(review.current_section)
    current_todo = selection(review.current_todo_id)
    if current_todo is None and review.current_todo_id in historical_ids:
        current_section = None if affected(review.current_section) else current_section
    updated = replace(
        review, todos=tuple(active), current_todo_id=current_todo,
        recommended_todo_id=selection(review.recommended_todo_id), current_section=current_section,
        working_context=replace(review.working_context, ideas=tuple(ideas)),
        scope_reviews=scope_reviews,
        retired_todos=(*review.retired_todos, *historical),
        retired_scope_reviews=(*review.retired_scope_reviews, *historical_scopes),
        retired_ideas=(*review.retired_ideas, *historical_ideas),
    )
    return updated, historical_ids


def refresh_structure(review: OutlineReviewState, structure: OutlineStructure) -> OutlineReviewState:
    """Direct author edits reconcile only app-owned mechanical work."""
    if structure.preset is None:
        return review
    review = refresh_optional_omissions(review, structure)
    mechanical = tuple(
        OutlineAssessment(key, structure.structural_status(key) == "present", "Required section", None)
        for key in evaluation_keys(structure) if structure.structural_status(key) != "present"
    ) if not structure.structured else ()
    tasks = _reconcile(review.todos, {}, (), structure, mechanical, "", partial=True)
    return replace(review, todos=tasks)


def _impact_question(scope: str) -> str:
    return f"{scope_label(scope)} ({scope})에 미친 영향: 확인에 필요한 원문 근거를 검토해야 합니다."


def quality_scope_written(structure: OutlineStructure, key: str) -> bool:
    source = structure.scope_text(key)
    target = structure.target(key)
    if not source:
        return False
    if target is not None and target.kind == "field":
        return target.has_content or not placeholder_field_value(source) and substantive_text(source, literal=True)
    return substantive_text(source)


def conditional_review_scopes(structure: OutlineStructure, scopes: Iterable[str]) -> tuple[str, ...]:
    """Return assessed scopes whose written or missing answer depends on applicability."""
    keys = []
    for scope in scopes:
        target = structure.target(scope)
        rule = SECTIONS.get(scope)
        need = target.need if target is not None else section_need(structure.preset, rule) if rule else None
        if need == "conditional":
            keys.append(scope)
    return tuple(keys)


def _validate_conditional_gaps(
    observation: dict[str, object], rows: list[dict[str, object]], structure: OutlineStructure,
    required: tuple[OutlineTodo, ...],
) -> None:
    gaps = observation["conditional_gaps"]
    if not gaps:
        return
    if observation["status"] != "required" or len(set(gaps)) != len(gaps):
        raise ValueError("필드별 역할 판정과 조건부 필수 결손이 일치하지 않습니다.")
    assessed = {row["section"]: row for row in rows}
    conditional = set(conditional_review_scopes(structure, assessed))
    work_scopes = {key for todo in required if not todo.scope_excess
                   for key in (todo.scope, *todo.related_sections) if key != "overall"}
    for scope in gaps:
        if scope not in conditional or assessed[scope]["satisfied"] or not assessed[scope]["related_evidence"]:
            raise ValueError(f"필드별 역할 판단에서 {scope_label(scope)}의 조건 적용 근거를 확인하지 못했습니다.")
        if not any(within_scope(work_scope, scope) for work_scope in work_scopes):
            raise ValueError(f"필드별 역할 판단에서 {scope_label(scope)}의 조건부 필수 작업을 확인하지 못했습니다.")


def _axis_work(
    observation: dict[str, object], open_work: dict[str, OutlineTodo], new_targets: dict[str, list[str]],
    anchor_scopes: tuple[str, ...], label: str,
) -> tuple[OutlineTodo, ...]:
    linked = {}
    for reference in observation["work_refs"]:
        kind, _, key = reference.partition(":")
        if kind == "issue":
            matches = new_targets.get(_normalize(key), ())
            key = matches[0] if len(matches) == 1 else ""
        todo = open_work.get(key) if kind in ("todo", "issue") else None
        related = tuple(k for k in (todo.scope, *todo.related_sections) if k != "overall") if todo else ()
        if todo is None or todo.id in linked or not any(
            within_scope(anchor, scope) or within_scope(scope, anchor)
            for scope in related for anchor in anchor_scopes
        ):
            raise ValueError(f"{label} 판단과 연결된 현재 작업을 확인하지 못했습니다.")
        linked[todo.id] = todo
    return tuple(linked.values())


def quality_missing_scopes(structure: OutlineStructure) -> frozenset[str]:
    return frozenset(
        _mechanical_unmet(structure, "overall") if structure.structured else (
            scope for scope in required_sections(structure) if structure.structural_status(scope) in ("empty", "missing")
        )
    )


def _axis_absences(
    observation: dict[str, object], actual_missing: frozenset[str],
    assessments: dict[str, dict], linked: tuple[OutlineTodo, ...], axis: str, label: str,
) -> tuple[str, ...]:
    missing = tuple(observation["missing_scopes"])
    absent_anchors = {anchor["section"] for anchor in observation["anchors"] if anchor["quote"] is None}
    if len(set(missing)) != len(missing) or any(key not in actual_missing or key not in absent_anchors for key in missing):
        raise ValueError(f"{label} 판단과 연결된 실제 필수 결손을 확인하지 못했습니다.")
    if axis == "core_connections":
        for key in missing:
            other_anchors = tuple(anchor for anchor in observation["anchors"] if anchor["section"] != key)
            evidence = assessments.get(key, {}).get("related_evidence", ())
            linked_scopes = tuple(
                frozenset((todo.scope, *todo.related_sections)) - {"overall"} for todo in linked
            )
            if not any(
                (anchor["quote"] is not None and anchor in evidence)
                or any({key, anchor["section"]} <= scopes for scopes in linked_scopes)
                for anchor in other_anchors
            ):
                raise ValueError(f"{label} 판단에서 빠진 연결의 양쪽 근거를 확인하지 못했습니다.")
    return missing


def _quality_observation(
    observations: dict[str, object], structure: OutlineStructure, todos: tuple[OutlineTodo, ...],
    scope_assessments: list[dict[str, object]], new_targets: dict[str, list[str]],
) -> str:
    paragraphs = []
    omitted = omitted_optional_scopes(todos, structure)
    open_work = {todo.id: todo for todo in todos if todo_status(todo, structure, omitted=omitted) in (
        OutlineTodoStatus.OPEN, OutlineTodoStatus.DEFERRED,
    )}
    actual_missing = quality_missing_scopes(structure)
    assessed = {row["section"]: row for row in scope_assessments}
    for key, label, _ in QUALITY_AXES:
        observation = observations[key]
        status = observation["status"]
        anchors = []
        for anchor in observation["anchors"]:
            scope, quote = anchor["section"], anchor["quote"]
            source = structure.scope_text(scope)
            if (quote is None and quality_scope_written(structure, scope)) or (
                quote is not None and (source is None or not substantive_evidence(source, quote))
            ):
                raise ValueError(f"{label} 판단에 확인할 수 없는 근거가 포함되어 있습니다.")
            excerpt = "인용할 내용 없음" if quote is None else f"“{quote}”"
            anchors.append(f"{scope_label(scope)}: {excerpt}")
        anchor_scopes = tuple(anchor["section"] for anchor in observation["anchors"])
        conditional_gaps = tuple(observation.get("conditional_gaps", ()))
        linked = _axis_work(observation, open_work, new_targets, (*anchor_scopes, *conditional_gaps), label)
        linked_required = tuple(todo for todo in linked if todo.importance == "required")
        if key == "field_roles":
            _validate_conditional_gaps(observation, scope_assessments, structure, linked_required)
        missing = _axis_absences(observation, actual_missing, assessed, linked, key, label)
        expected = "required" if linked_required or missing else "improvement" if linked else "clear"
        if status != expected:
            raise ValueError(f"{label} 판정과 연결한 필수 또는 개선 작업이 일치하지 않습니다.")
        lines = [f"{label}: {_QUALITY_STATUS_LABELS[status]}", observation["conclusion"],
                 "근거: " + " / ".join(dict.fromkeys(anchors))]
        if linked:
            lines.append("연결된 작업: " + " / ".join(
                f"{scope_label(todo.scope)}: {todo.task}" if todo.scope != "overall" else todo.task for todo in linked
            ))
        if missing:
            lines.append("필수 결손: " + " / ".join(map(scope_label, missing)))
        paragraphs.append("\n".join(lines))
    return "\n\n".join(paragraphs)


def full_review_display(
    previous: OutlineReviewState, accepted: OutlineReviewState, structure: OutlineStructure,
    current: tuple[str, ...], reply: dict[str, object], notice: str | None,
) -> OutlineFullReviewDisplay | None:
    """Capture the outcome only after this invocation's full review passes admission."""
    evaluation = accepted.evaluation
    if evaluation is None:
        return None
    assessments = {row.assessment.section: row.assessment for row in accepted.scope_reviews}
    assessments.update({row.section: row for row in evaluation.sections})
    corrected = frozenset(
        row.section for row in evaluation.sections if not row.satisfied and reply["assessment"][row.section]["satisfied"]
    )
    judgments = OutlineReviewJudgment.accepted_batch(
        tuple(assessments[key] for key in scope_keys(structure) if key in assessments),
        structure, corrected_sections=corrected,
    )
    if not judgments:
        return None
    return OutlineFullReviewDisplay(
        evaluation.outline_sha256, judgments, current, previous.current_todo_id,
        _cross_item_review_summary(reply["evaluation"]["quality_review"]),
        _review_completed_task(previous, accepted, structure), notice if notice and notice.strip() else None,
    )


def _cross_item_review_summary(quality_review: dict[str, object]) -> str | None:
    conclusions: dict[str, str] = {}
    for axis, _, _ in QUALITY_AXES:
        finding = quality_review[axis]
        anchors = {anchor["section"] for anchor in finding["anchors"]}
        if any(not within_scope(key, other) and not within_scope(other, key)
               for key in anchors for other in anchors):
            conclusion = finding["conclusion"]
            conclusions.setdefault(_normalize(conclusion), conclusion)
    return "\n\n".join(conclusions.values()) or None


def _review_completed_task(
    previous: OutlineReviewState, accepted: OutlineReviewState, structure: OutlineStructure,
) -> str | None:
    current = previous.current_todo_id
    before = next((todo for todo in previous.todos if todo.id == current), None)
    after = next((todo for todo in accepted.todos if todo.id == current), None)
    if before is None or after is None:
        return None
    prior_omissions = omitted_optional_scopes(previous.todos, structure)
    accepted_omissions = omitted_optional_scopes(accepted.todos, structure)
    if (todo_status(before, structure, omitted=prior_omissions) is OutlineTodoStatus.OPEN
            and todo_status(after, structure, omitted=accepted_omissions) is OutlineTodoStatus.COMPLETED):
        return scope_label(after.scope, structured=structure.structured) if after.id.startswith("structure:") else after.task
    return None


def _related_to_skipped(keys: Iterable[str], skipped: Iterable[str]) -> bool:
    return any(within_scope(key, invalid) or within_scope(invalid, key) for key in keys for invalid in skipped)


def _local_todo_evidence(
    todo: OutlineTodo, judgment: dict[str, object], structure: OutlineStructure,
    draft: str, previous: OutlineReviewState, skipped: tuple[str, ...],
) -> None:
    quotes = judgment.get("evidence")
    quote_sections = tuple(entry["section"] for entry in quotes) if isinstance(quotes, list) else ()
    relevant = tuple(dict.fromkeys((*todo.related_sections, *judgment.get("related_sections", ()), *quote_sections)))
    if _related_to_skipped(relevant, skipped):
        raise ValueError("Related task judgment depends on an invalid finding.")
    if isinstance(quotes, str) and not any(quotes in (structure.scope_text(key) or "") for key in relevant):
        raise ValueError("Legacy quote not within admitted related target.")
    if judgment["disposition"] == "resolved" and todo.work_type == "writing" and not todo.resolved:
        if (todo.basis_sources and all(scope_version(structure, key) == digest for key, digest in todo.basis_sources)
                or (not todo.basis_sources and previous.evaluation is not None and previous.evaluation.outline_sha256 == text_digest(draft))):
            raise ValueError("Required writing issue was not changed in its actual target.")
        if any(structure.structural_status(key) != "present" and _mechanical_unmet(structure, key) for key in relevant):
            raise ValueError("Required writing issue still has unwritten mandatory content.")
    _reconcile_semantic(todo, judgment, structure, draft)


def resolve_applied_todo(
    review: OutlineReviewState, structure: OutlineStructure, draft: str,
    todo: OutlineTodo, reason: str, quotes: tuple[tuple[str, str], ...],
) -> OutlineReviewState:
    """Accept a focused resolution without changing item or full evaluation standing."""
    if not quotes or todo.resolved or todo.author_protected or todo.work_type != "writing":
        return review
    judgment = {"disposition": "resolved", "reason": reason,
                "evidence": [{"section": scope, "quote": quote} for scope, quote in quotes]}
    try:
        _local_todo_evidence(todo, judgment, structure, draft, review, ())
        accepted = _reconcile_semantic(todo, judgment, structure, draft)
    except ValueError:
        return review
    todos = tuple(accepted if row.id == todo.id else row for row in review.todos)
    omitted = omitted_optional_scopes(todos, structure)
    if todo_status(accepted, structure, omitted=omitted) is not OutlineTodoStatus.COMPLETED:
        return review
    return replace(review, todos=todos)


def _retains_todo_evidence(todo: OutlineTodo, judgment: dict[str, object]) -> bool:
    return (judgment["disposition"] == "continuing" and judgment.get("evidence") is None
            and not todo.resolved and not todo.withdrawn)


def invalid_guide_findings(
    previous: OutlineReviewState, structure: OutlineStructure, draft: str, reply: dict[str, object],
) -> dict[str, str]:
    """Identify every mechanically invalid finding before projecting Guide effects."""
    _, skipped = validate_scope_assessments(reply["scope_assessments"], structure, draft, partial=True, revision=0)
    invalid = {f"assessment:{scope}": scope for scope in skipped}
    known = {todo.id: todo for todo in previous.todos}
    for identity, judgment in reply["todo_dispositions"].items():
        if judgment is None:
            continue
        todo = known[identity]
        if _retains_todo_evidence(todo, judgment):
            continue
        try:
            _local_todo_evidence(todo, judgment, structure, draft, previous, skipped)
        except ValueError:
            invalid[f"todo:{identity}"] = todo.scope
    for index, row in enumerate(reply["new_todos"]):
        tasks, _, _ = _new_tasks([row], structure, draft, partial=True)
        if not tasks or _related_to_skipped((tasks[0].scope, *tasks[0].related_sections), skipped):
            invalid[f"new_todo:{index}"] = row["scope"]
    for row in reply["affected_scopes"]:
        scope = row["section"]
        evidence = row["related_evidence"]
        try:
            if _related_to_skipped((scope, *(entry["section"] for entry in evidence)), skipped):
                raise ValueError("Related impact depends on an invalid finding.")
            _todo_evidence(evidence, structure, draft, None)
        except ValueError:
            invalid[f"impact:{scope}"] = scope
    return invalid


def update_review(
    previous: OutlineReviewState, structure: OutlineStructure, draft: str,
    reply: dict[str, object], author_text: str | None, *, requested_focus: str | None = None,
    full: bool = False, revision: int = 0, unconfirmed_impacts: Iterable[str] = (),
) -> tuple[OutlineReviewState, tuple[str, ...]]:
    """Validate a full evaluation atomically or reconcile independent local findings."""
    if full and (reply["evaluation"]["coverage"] != "complete" or structure.preset is None):
        return replace(previous, evaluation_needs_refresh=True, evaluation_failed=True), ("overall",)
    previous = refresh_optional_omissions(previous, structure)
    if full:
        evaluation = reply["evaluation"]
        assessments = _judge_sections(structure, reply["assessment"])
        scoped, skipped = validate_scope_assessments(reply["scope_assessments"], structure, draft,
                                        partial=False, revision=revision)
        mandatory_unmet = {item.assessment.section for item in scoped if not item.assessment.satisfied
                           and (target := structure.target(item.assessment.section)) is not None and target.required}
        assessments = tuple(replace(item, satisfied=False) if item.satisfied and any(
            within_scope(key, item.section) for key in mandatory_unmet) else item for item in assessments)
        new, _, new_targets = _new_tasks(reply["new_todos"], structure, draft, partial=False)
        if structure.structured and previous.evaluation is not None and previous.evaluation.outline_sha256 == text_digest(draft):
            for todo in previous.todos:
                disposition = reply["todo_dispositions"].get(todo.id)
                if (disposition is not None and disposition["disposition"] == "resolved" and todo.importance == "required"
                        and not todo.scope_excess and not todo.resolved and not todo.withdrawn and todo.work_type == "writing"):
                    raise ValueError("An unresolved required issue cannot be resolved without a draft change.")
        todos = _reconcile(previous.todos, reply["todo_dispositions"], new, structure, assessments, draft)
        _validate_prerequisites(todos)
        quality = _quality_observation(
            evaluation["quality_review"], structure, todos, reply["scope_assessments"], new_targets,
        )
        recommended, rationale = _resolve_recommendation(reply["recommendation"], previous, todos, new_targets,
                                                          structure)
        checked_questions = {_impact_question(item.assessment.section) for item in scoped} | {_UNSCOPED_DECISION_IMPACT}
        context = replace(previous.working_context, open_questions=tuple(
            question for question in previous.working_context.open_questions if question not in checked_questions
        ))
        result = replace(previous, evaluation=OutlineEvaluation(text_digest(draft), structure.preset, assessments,
                         evaluation["overall_observation"], FIELD_SPEC_REVISION if structure.structured else None,
                         quality),
                         todos=todos, evaluation_needs_refresh=False, evaluation_failed=False, scope_reviews=scoped,
                         working_context=context,
                         review_recommendation=None, last_scope_revision=revision)
        return navigate_work(result, structure, requested_focus, recommended, rationale), skipped
    requested_section = requested_focus
    # A recommendation or suggested focus cannot silently replace selected
    # work. Explicit author transitions are handled by the work owner; explicit
    # UI scope selection and initial guidance without a selection still work.
    if (requested_section is None and author_text is not None and previous.current_todo_id is None
            and previous.current_section is None and reply["work_transition"] is None):
        requested_section = reply["focus"]
    source_scope = requested_section or previous.current_section
    if reply["work_transition"] is not None:
        kind, _, identity = reply["work_transition"]["work_key"].partition(":")
        source_scope = identity if kind == "scope" else next(
            (todo.scope for todo in _eligible_work(previous, structure) if todo.id == identity), None
        )
    if source_scope is not None and not is_current_scope(source_scope, structure):
        source_scope = None
    context = _update_context(previous.working_context, reply["context_updates"], author_text, source_scope)
    scoped, skipped = validate_scope_assessments(reply["scope_assessments"], structure, draft,
                                    partial=True, revision=revision)
    new, skipped_tasks, new_targets = _new_tasks(reply["new_todos"], structure, draft, partial=True)
    insufficient = [*skipped, *skipped_tasks]
    assessed = {item.assessment.section: item for item in scoped}
    admitted_new = []
    for todo in new:
        if _related_to_skipped((todo.scope, *todo.related_sections), skipped):
            insufficient.append(todo.scope)
        else:
            admitted_new.append(todo)
    new = tuple(admitted_new)
    accepted_dispositions: dict[str, dict[str, object]] = {}
    known = {todo.id: todo for todo in previous.todos}
    for identity, judgment in reply["todo_dispositions"].items():
        if judgment is None:
            continue
        todo = known.get(identity)
        if todo is None or todo.scope_excess or todo.optional_omission or todo.author_protected and judgment["disposition"] in ("corrected", "withdrawn"):
            raise ValueError("Invalid local task disposition or protected decision.")
        if _retains_todo_evidence(todo, judgment):
            # Retaining an unresolved task does not replace its established
            # evidence, reason or author decision with an empty restatement.
            continue
        try:
            _local_todo_evidence(todo, judgment, structure, draft, previous, skipped)
        except ValueError:
            insufficient.append(todo.scope)
            continue
        accepted_dispositions[identity] = judgment
    impact: dict[str, str] = {}
    unconfirmed_impact = set(unconfirmed_impacts)
    for item in reply["affected_scopes"]:
        scope = item["section"]
        if scope not in scope_keys(structure) or scope in impact or any(
            entry["section"] not in scope_keys(structure) for entry in item["related_evidence"]
        ):
            raise ValueError("Invalid impacted outline scope.")
        evidence = item["related_evidence"]
        if not evidence:
            raise ValueError("Affected scope requires evidence.")
        try:
            if _related_to_skipped((scope, *(entry["section"] for entry in evidence)), skipped):
                raise ValueError("Related impact depends on an invalid finding.")
            _todo_evidence(evidence, structure, draft, None)
        except ValueError:
            insufficient.append(scope)
            unconfirmed_impact.add(scope)
            continue
        impact[scope] = item["reason"]
    if set(assessed).intersection(impact):
        raise ValueError("An assessed current target cannot also be invalidated in the same response.")
    checked_questions = {_impact_question(key) for key in (*assessed, *impact)}
    prior_impact_questions = {_impact_question(key) for key in scope_keys(structure)} | {_UNSCOPED_DECISION_IMPACT}
    pending_questions = tuple(question for question in previous.working_context.open_questions
                              if question in prior_impact_questions)
    context = replace(context, open_questions=tuple(dict.fromkeys(
        question for question in (*context.open_questions, *pending_questions,
                                  *map(_impact_question, sorted(unconfirmed_impact)))
        if question not in checked_questions
    )))
    prior = {item.assessment.section: item for item in previous.scope_reviews}
    for key, reason in impact.items():
        if key in prior:
            prior[key] = replace(prior[key], invalidated_reason=reason)
    prior.update(assessed)
    sections = tuple(item.assessment for item in scoped if item.assessment.section in evaluation_keys(structure))
    todos = _reconcile(previous.todos, accepted_dispositions, new, structure, sections, draft, partial=True)
    _validate_prerequisites(todos)
    recommended, rationale = _resolve_recommendation(reply["recommendation"], previous, todos, new_targets,
                                                      structure)
    if author_text is not None:
        records, context, material = invalidate_context_reviews(
            tuple(prior.values()), previous.working_context, context, intent_scope=source_scope,
            checked=frozenset(assessed))
        previous = replace(previous, evaluation_needs_refresh=previous.evaluation_needs_refresh or material)
        prior = {item.assessment.section: item for item in records}
    changed_findings = bool(new or impact or any(judgment["disposition"] != "continuing" for judgment in accepted_dispositions.values())
        or any(item.assessment.satisfied != prior_item.assessment.satisfied for item in scoped
               for prior_item in previous.scope_reviews if prior_item.assessment.section == item.assessment.section)
        or any(not item.assessment.satisfied and structure.structural_status(item.assessment.section) == "present"
               and previous.evaluation is not None and previous.evaluation.outline_sha256 == text_digest(draft)
               for item in scoped))
    result = replace(previous, working_context=context, todos=todos,
                     scope_reviews=tuple(prior.values()),
                     evaluation_needs_refresh=previous.evaluation_needs_refresh or changed_findings,
                     review_recommendation=reply["review_recommendation"],
                     last_scope_revision=revision if scoped else previous.last_scope_revision)
    return navigate_work(result, structure, requested_section, recommended, rationale), tuple(dict.fromkeys(insufficient))
