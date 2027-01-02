"""Pure versioned outline checkpoint and saved-review contracts."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Literal, Protocol

from ..writing_response_metadata import ResponseMetadata, decode_response_metadata
from ..writing_artifacts import (
    MAX_REFERENCE_COUNT, MAX_VIEWER_UTF8_BYTES, ArtifactLineRange, ArtifactReference, ArtifactReferenceSelection,
)
from ..writing_artifacts.outline_review import OutlineReviewError, validate_outline_review
from ._applied_review import (
    MAX_APPLIED_REVIEWS, MAX_CHANGE_SOURCE, MAX_DRAFT_REQUESTS, MAX_EFFECT_CONNECTIONS, MAX_EFFECT_QUOTE,
    AppliedApplication, AppliedConnection, AppliedEffect, AppliedReview, AppliedSource, PendingConnection, RequestedDraft,
    RevertedAssessment,
)
from ._document import (
    ALL_SECTION_TITLES, REQUIRED_SECTIONS, SECTION_TITLES, OutlinePreset, substantive_text,
    valid_scope, within_scope,
)
from ._review import (
    MAX_TODO_EVIDENCE_QUOTES, MAX_TODO_QUOTE_LENGTH,
    OutlineAssessment, OutlineEvaluation, OutlineEvidenceQuote, OutlineIdea, OutlineIdeaVersion,
    OutlineItemReview, OutlineItemReviewFinding, OutlineItemReviewResult, OutlineScopeReview, OutlineReviewState, OutlineTodo,
    OutlineTodoDecision, OutlineTodoEvidence, OutlineTodoReconsideration, OutlineWorkingContext,
    exact_scope_quotes, related_sections, scope_excess_identity, structural_todo_scope, valid_issue_key,
    valid_scope_guidance,
)
from ._review_display import OutlineFullReviewDisplay, OutlineReviewJudgment

from ._work import (
    MAX_CONTINUITY_BASIS, QUESTION_KINDS, OutlineContinuation, OutlineEdit, OutlineFeedback,
    OutlineProposalRecord, OutlineTransition,
)

MAX_OUTLINE_HISTORY_REFS = 4096
MAX_OUTLINE_RETRIES = 24
MAX_OUTLINE_RETRY_TEXT = 32_768
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{32}")
_RULE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+:[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class OutlinePersistenceNotice:
    area: Literal["checkpoint", "saved_review", "recovery"]
    code: str
    message: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class OutlineHistoryRef:
    record_id: str
    answer_id: str | None
    plot_accepted: bool
    applied: bool
    work_key: str | None = None
    historical_scope: str | None = None
    output_work_key: str | None = None
    repeat_author: bool = False
    directive_id: str | None = None
    execution_kind: str | None = None


OutlineHistoryState = Literal["empty", "pending", "ready", "partial", "unavailable"]


@dataclass(frozen=True, slots=True)
class OutlineHistoryRequest:
    """Selection captured from one attached work before any History I/O."""

    work_id: str
    group_id: str
    draft_revision: int
    refs: tuple[OutlineHistoryRef, ...]
    proposal_record_ids: tuple[str, ...]
    retry_record_ids: tuple[str, ...] = ()

    @property
    def record_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((
            *(ref.record_id for ref in self.refs), *self.proposal_record_ids, *self.retry_record_ids,
        )))


@dataclass(frozen=True, slots=True)
class OutlineRestoredRevertedReview:
    """A checked result identity and assessment from the separate History store."""

    review_id: str
    proposal_id: str
    work_key: str
    attempt_id: str
    draft_revision: int
    draft_sha256: str
    assessment: RevertedAssessment

    def matches(self, review: AppliedReview) -> bool:
        return (
            self.review_id, self.proposal_id, self.work_key, self.attempt_id,
            self.draft_revision, self.draft_sha256, self.assessment,
        ) == (
            review.id, review.proposal_id, review.work_key, review.attempt_id,
            review.draft_revision, review.draft_sha256, review.reverted_assessment,
        )


@dataclass(frozen=True, slots=True)
class OutlineRestoredTurn:
    ref: OutlineHistoryRef
    author_text: str | None
    plot_message: str | None
    plot_question: str | None
    response_metadata: ResponseMetadata | None = None
    reverted_review: OutlineRestoredRevertedReview | None = None


@dataclass(frozen=True, slots=True)
class OutlineDeclinedPreset:
    preset: OutlinePreset
    evidence: str
    text: str
    answer_count: int


@dataclass(frozen=True, slots=True)
class OutlineSavedReview:
    outline_sha256: str
    review: OutlineReviewState


@dataclass(frozen=True, slots=True)
class OutlineRetry:
    """A single admitted provider stage and the inputs allowed to repeat it."""

    id: str
    operation: str
    revision: int
    work_key: str
    reference_basis: str
    state: str = "pending"
    record_id: str | None = None
    text: str | None = field(default=None, repr=False)
    error: str | None = field(default=None, repr=False)
    answer_id: str | None = None
    focus: str | None = None
    inspection_scope: str | None = None
    action_kind: str | None = None
    action_source: str | None = None
    proposal_id: str | None = None
    todo_id: str | None = None
    review_mode: str | None = None
    preset: OutlinePreset | None = None
    answer_ids: tuple[str, ...] = ()
    transition: bool = False
    review_scopes: tuple[str, ...] = ()
    review_relationship: bool = False
    request_id: str | None = None
    origin_id: str | None = None
    work_basis: str | None = None
    track_completion: bool = False
    after_record_id: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineCheckpointFrame:
    work_id: str
    original_utf8: bytes
    draft_utf8: bytes
    saved_source_sha256: str | None
    draft_revision: int
    state_revision: int
    workflow: Literal["active", "handed_off"]
    preview_open: bool
    conversion_original_utf8: bytes | None
    review: OutlineReviewState | None
    declined_presets: tuple[OutlineDeclinedPreset, ...]
    history_group_id: str
    history_refs: tuple[OutlineHistoryRef, ...]
    proposal_history: tuple[OutlineProposalRecord, ...] = ()
    feedback: OutlineFeedback | None = None
    work_paused: bool = False
    initial_evaluation_started: bool | None = None
    pending_feedback: tuple[OutlineFeedback, ...] = ()
    provider_work_id: str | None = None
    reference_selections: tuple[ArtifactReferenceSelection, ...] = ()
    continuations: tuple[OutlineContinuation, ...] = ()
    pending_transitions: tuple[OutlineTransition, ...] = ()
    retries: tuple[OutlineRetry, ...] = ()
    requested_drafts: tuple[RequestedDraft, ...] = ()
    applied_reviews: tuple[AppliedReview, ...] = ()

    @property
    def original_sha256(self) -> str:
        return sha256(self.original_utf8).hexdigest()

    @property
    def draft_sha256(self) -> str:
        return sha256(self.draft_utf8).hexdigest()


@dataclass(frozen=True, slots=True)
class OutlineRestore:
    saved_outline_sha256: str | None
    saved_review: OutlineSavedReview | None
    checkpoint: OutlineCheckpointFrame | None
    history_group_id: str
    history: tuple[OutlineRestoredTurn, ...]
    notices: tuple[OutlinePersistenceNotice, ...]
    history_state: OutlineHistoryState = "empty"
    history_missing_records: frozenset[str] = frozenset()


class OutlinePersistence(Protocol):
    def checkpoint(self, state: OutlineCheckpointFrame) -> OutlinePersistenceNotice | None: ...

    def discard(self, *, work_id: str, state_revision: int) -> OutlinePersistenceNotice | None: ...


def _object(value: object, *keys: str) -> dict[str, object]:
    if type(value) is not dict or value.keys() != set(keys):
        raise ValueError("Invalid outline state fields.")
    return value


def _text(value: object, *, empty: bool = False, limit: int = MAX_VIEWER_UTF8_BYTES) -> str:
    if type(value) is not str or (not empty and not value.strip()) or "\0" in value:
        raise ValueError("Invalid outline state text.")
    if len(value.encode("utf-8")) > limit:
        raise ValueError("Outline state exceeds its supported text limit.")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _choice(value: object, choices) -> str:
    if type(value) is not str or value not in choices:
        raise ValueError("Invalid outline state choice.")
    return value


def _digest(value: object) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise ValueError("Invalid outline state digest.")
    return value


def _id(value: object) -> str:
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise ValueError("Invalid outline state identity.")
    return value


def _scope(value: object, *, overall: bool = False) -> str:
    if type(value) is not str or not valid_scope(value) or (value == "overall" and not overall):
        raise ValueError("Invalid outline state scope.")
    return value


def _todo_id(value: object) -> str:
    scope = structural_todo_scope(value) if type(value) is str else None
    if scope is not None:
        _scope(scope, overall=True)
        return value
    return _id(value)


def _bool(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("Invalid outline state flag.")
    return value


def _number(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Invalid outline state revision.")
    return value


def _list(value: object, *, limit: int = MAX_OUTLINE_HISTORY_REFS) -> list:
    if type(value) is not list or len(value) > limit:
        raise ValueError("Invalid or oversized outline state list.")
    return value


def _sections(value: object) -> tuple[str, ...]:
    return tuple(_scope(section) for section in _list(value))


def _assessment(value: object) -> OutlineAssessment:
    item = _object(value, "section", "satisfied", "reason", "evidence")
    result = OutlineAssessment(_choice(item["section"], ALL_SECTION_TITLES), _bool(item["satisfied"]),
                               _text(item["reason"]), _optional_text(item["evidence"]))
    if result.satisfied and (result.evidence is None or not substantive_text(result.evidence)):
        raise ValueError("Satisfied outline assessment lacks evidence.")
    return result


def _rule_version(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is not str or _RULE_VERSION.fullmatch(value) is None or len(value) > 96:
        raise ValueError("Invalid outline field rule version.")
    return value


def _evaluation(value: object) -> OutlineEvaluation | None:
    if value is None:
        return None
    keys = ("outline_sha256", "preset", "sections", "overall_observation")
    optional = tuple(key for key in ("rule_version", "quality_observation") if type(value) is dict and key in value)
    item = _object(value, *keys, *optional)
    preset = OutlinePreset(_choice(item["preset"], tuple(p.value for p in OutlinePreset)))
    assessments = tuple(_assessment(entry) for entry in _list(item["sections"], limit=len(ALL_SECTION_TITLES)))
    keys = tuple(entry.section for entry in assessments)
    if len(set(keys)) != len(keys) or not set(REQUIRED_SECTIONS[preset]).issubset(keys):
        raise ValueError("Incomplete saved outline assessment.")
    quality = item.get("quality_observation")
    return OutlineEvaluation(_digest(item["outline_sha256"]), preset, assessments,
                             _text(item["overall_observation"]), _rule_version(item.get("rule_version")),
                             None if quality is None else _text(quality))


def _decision(value: object) -> OutlineTodoDecision | None:
    if value is None:
        return None
    item = _object(value, "action", "reason")
    return OutlineTodoDecision(_choice(item["action"], ("completed", "deferred", "excluded", "reopen", "keep_detail", "omit_optional")),
                               _optional_text(item["reason"]))


def _todo_evidence(value: object, related: tuple[str, ...], *, structural: bool) -> OutlineTodoEvidence:
    if value is None or type(value) is str:
        return _optional_text(value)
    if structural:
        raise ValueError("Structural outline TODO evidence must be a single quote or null.")
    entries = _list(value, limit=MAX_TODO_EVIDENCE_QUOTES)
    if not entries:
        raise ValueError("Outline TODO evidence list must not be empty.")
    result = []
    for entry in entries:
        item = _object(entry, "section", "quote")
        section = _scope(item["section"])
        quote = _text(item["quote"], limit=4 * MAX_TODO_QUOTE_LENGTH)
        if section not in related or len(quote) > MAX_TODO_QUOTE_LENGTH:
            raise ValueError("Invalid outline TODO evidence quote.")
        result.append(OutlineEvidenceQuote(section, quote))
    return tuple(result)


def _reconsideration(
    value: object, related: tuple[str, ...], *, structural: bool,
) -> OutlineTodoReconsideration | None:
    if value is None:
        return None
    item = _object(value, "reason", "evidence")
    return OutlineTodoReconsideration(
        _text(item["reason"]), _todo_evidence(item["evidence"], related, structural=structural),
    )


def _source_versions(value: object) -> tuple[tuple[str, str], ...]:
    pairs = []
    for row in _list(value):
        if type(row) is not list or len(row) != 2:
            raise ValueError("Invalid outline source version.")
        pairs.append((_scope(row[0], overall=True), _digest(row[1])))
    if len({scope for scope, _ in pairs}) != len(pairs):
        raise ValueError("Duplicate outline source version.")
    return tuple(pairs)


def _scope_review(value: object) -> OutlineScopeReview:
    item = _object(value, "assessment", "outline_sha256", "rule_version", "source_versions", "invalidated_reason", "reviewed_revision")
    row = _object(item["assessment"], "section", "satisfied", "reason", "evidence")
    scope = _scope(row["section"], overall=True)
    assessment = OutlineAssessment(scope, _bool(row["satisfied"]), _text(row["reason"]), _optional_text(row["evidence"]))
    versions = _source_versions(item["source_versions"])
    if assessment.satisfied and (assessment.evidence is None or not substantive_text(assessment.evidence)):
        raise ValueError("Saved scope assessment lacks substantive evidence.")
    rule = _rule_version(item["rule_version"])
    if rule is None or scope not in {key for key, _ in versions}:
        raise ValueError("Saved scope assessment lacks a basis.")
    return OutlineScopeReview(assessment, _digest(item["outline_sha256"]), rule, versions,
                              _optional_text(item["invalidated_reason"]), _number(item["reviewed_revision"]))


def _todo(value: object) -> OutlineTodo:
    keys = ("id", "issue_key", "scope", "related_sections", "task", "importance",
            "reason", "evidence", "resolved", "author_decision", "reopen_suggestion")
    optional = ("withdrawn", "policy_version", "decision_history", "work_type", "prerequisite_issue_keys", "basis_sources", "decision_origin")
    item = _object(value, *keys, *(key for key in optional if type(value) is dict and key in value))
    decisions = tuple(_decision(entry) for entry in _list(item.get("decision_history", [])))
    if any(decision is None for decision in decisions):
        raise ValueError("Invalid outline writer decision history.")
    scope = _scope(item["scope"], overall=True)
    related = related_sections(scope, _sections(item["related_sections"]))
    identity = _todo_id(item["id"])
    structural_scope = structural_todo_scope(identity)
    structural = structural_scope is not None
    if structural and structural_scope != scope:
        raise ValueError("Structural outline TODO scope does not match its identity.")
    issue_key = _text(item["issue_key"])
    if not valid_issue_key(issue_key):
        raise ValueError("Invalid outline issue key.")
    todo = OutlineTodo(
        identity, issue_key, scope, related, _text(item["task"]),
        _choice(item["importance"], ("required", "improvement")), _text(item["reason"]),
        _todo_evidence(item["evidence"], related, structural=structural),
        _bool(item["resolved"]), _decision(item["author_decision"]),
        _reconsideration(item["reopen_suggestion"], related, structural=structural),
        withdrawn=_bool(item["withdrawn"]) if "withdrawn" in item else False,
        policy_version=_rule_version(item.get("policy_version")), decision_history=decisions,
        work_type=_choice(item.get("work_type", "writing"), ("writing", "decision")),
        prerequisite_issue_keys=tuple(_text(key, limit=160) for key in _list(item.get("prerequisite_issue_keys", []), limit=16)),
        basis_sources=_source_versions(item.get("basis_sources", [])),
        decision_origin=_bool(item.get("decision_origin", item.get("work_type") == "decision")),
    )
    if any(not valid_issue_key(key) for key in todo.prerequisite_issue_keys):
        raise ValueError("Invalid saved outline task prerequisite.")
    if todo.policy_version is not None and not (todo.scope_excess or todo.optional_omission):
        raise ValueError("Unknown versioned outline decision policy.")
    if todo.scope_excess and (
        structural or todo.importance != "required" or "/f:" not in todo.scope
        or not exact_scope_quotes(todo.scope, todo.evidence) or not valid_scope_guidance(todo.reason)
        or scope_excess_identity(todo.scope, todo.evidence, todo.policy_version) != todo.id
        or todo.issue_key != "scope_excess." + todo.id
    ):
        raise ValueError("Invalid saved scope-excess confirmation identity or guidance.")
    if todo.optional_omission and (structural or todo.importance != "improvement" or todo.scope == "overall"):
        raise ValueError("Invalid saved optional omission target.")
    for decision in (*todo.decision_history, todo.author_decision):
        if decision is None:
            continue
        if todo.scope_excess and decision.action not in ("keep_detail", "deferred", "reopen"):
            raise ValueError("A generic TODO decision cannot authorize scope excess.")
        if decision.action == "keep_detail" and not todo.scope_excess:
            raise ValueError("Saved scope approval lacks exact field confirmation.")
        if decision.action == "omit_optional" and todo.scope == "overall":
            raise ValueError("Saved omission decision is outside an optional target.")
    if todo.author_decision is not None and todo.author_decision.action == "omit_optional" and (
        todo.importance != "improvement"
    ):
        # A reopened ordinary improvement can subsequently become a required
        # issue. Historical decisions preserve the then-valid choice.
        raise ValueError("Current omission decision requires an optional improvement.")
    if todo.withdrawn and (structural or todo.resolved or todo.author_protected):
        raise ValueError("Invalid withdrawn outline TODO state.")
    return todo


def _idea_version(value: object) -> OutlineIdeaVersion:
    item = _object(value, "text", "status", "reason", "author_evidence")
    result = OutlineIdeaVersion(_text(item["text"]), _choice(item["status"], ("confirmed", "pending", "rejected", "focused", "deferred")),
                                _text(item["reason"]), _optional_text(item["author_evidence"]))
    if result.status != "pending" and result.author_evidence is None:
        raise ValueError("Saved author decision lacks evidence.")
    return result


def _idea(value: object) -> OutlineIdea:
    optional = tuple(key for key in ("history", "source_scope") if type(value) is dict and key in value)
    item = _object(value, "id", "text", "status", "reason", "author_evidence", *optional)
    current = _idea_version({key: item[key] for key in ("text", "status", "reason", "author_evidence")})
    source_scope = item.get("source_scope")
    return OutlineIdea(_id(item["id"]), current.text, current.status, current.reason, current.author_evidence,
                       tuple(_idea_version(row) for row in _list(item.get("history", []))),
                       None if source_scope is None else _scope(source_scope, overall=True))


def _context(value: object) -> OutlineWorkingContext:
    item = _object(value, "intent", "ideas", "open_questions", "next_direction")
    ideas = tuple(_idea(entry) for entry in _list(item["ideas"]))
    if len({idea.id for idea in ideas}) != len(ideas):
        raise ValueError("Duplicate outline idea identities.")
    return OutlineWorkingContext(_optional_text(item["intent"]), ideas,
                                 tuple(_text(entry) for entry in _list(item["open_questions"])),
                                 _optional_text(item["next_direction"]))


def _review_coverage(value: object) -> str:
    if value not in ("complete", "insufficient"):
        raise ValueError("Invalid outline item review coverage.")
    return value


def _review_judgments(value: object) -> tuple[OutlineReviewJudgment, ...]:
    judgments = []
    for raw in _list(value):
        row = _object(raw, "scope", "label", "satisfied", "reason")
        judgments.append(OutlineReviewJudgment(
            _scope(row["scope"]), _text(row["label"]), _bool(row["satisfied"]), _text(row["reason"]),
        ))
    if len({item.scope for item in judgments}) != len(judgments):
        raise ValueError("Duplicate outline review judgments.")
    return tuple(judgments)


def decode_outline_full_review_display(value: object, record_id: str) -> OutlineFullReviewDisplay:
    """Decode the accepted display section of one exact completed History record."""
    entry = _object(
        value, "record_id", "outline_sha256", "judgments", "current", "current_todo_id",
        "relationship", "completed_task", "notice",
    )
    if _id(entry["record_id"]) != record_id:
        raise ValueError("Outline review display belongs to a different result.")
    judgments = _review_judgments(entry["judgments"])
    if not judgments:
        raise ValueError("Outline review display has no judgments.")
    current = _sections(entry["current"])
    if len(current) != len(set(current)):
        raise ValueError("Duplicate outline review scope.")
    todo = None if entry["current_todo_id"] is None else _todo_id(entry["current_todo_id"])
    completed_task = _optional_text(entry["completed_task"])
    if completed_task is not None and todo is None:
        raise ValueError("Outline review completion lacks its exact TODO.")
    return OutlineFullReviewDisplay(
        _digest(entry["outline_sha256"]), judgments, current, todo, _optional_text(entry["relationship"]),
        completed_task, _optional_text(entry["notice"]),
    )


def _item_review_result(value: object, *, private: bool) -> OutlineItemReviewResult:
    metadata = None
    work_key = None
    completed_task = None
    decision_version = None
    if private and type(value) is dict:
        value = dict(value)
        if "response_metadata" in value:
            metadata = decode_response_metadata(value.pop("response_metadata"))
        if "work_key" in value:
            work_key = _work_key(value.pop("work_key"))
        if "completed_task" in value:
            completed_task = _text(value.pop("completed_task"))
        if "decision_version" in value:
            decision_version = _digest(value.pop("decision_version"))
    entry = _object(value, "id", "message", "items", "current", "current_todo_id", "relationship", "basis", "rule_version")
    items = []
    for value in _list(entry["items"]):
        assessments = ()
        if private and type(value) is dict and "assessments" in value:
            value = dict(value)
            assessments = _review_judgments(value.pop("assessments"))
        item = _object(value, "scope", "coverage", "summary", "source_versions")
        scope = _scope(item["scope"])
        versions = _source_versions(item["source_versions"])
        if scope not in {key for key, _ in versions}:
            raise ValueError("Saved item review lacks its source version.")
        coverage = _review_coverage(item["coverage"])
        sources = {key for key, _ in versions}
        if assessments and (coverage != "complete" or any(
            not within_scope(judgment.scope, scope) or judgment.scope not in sources
            for judgment in assessments
        )):
            raise ValueError("Saved item review judgments do not match its accepted scope.")
        items.append(OutlineItemReview(scope, coverage, _text(item["summary"]), versions, assessments))
    if len({row.scope for row in items}) != len(items):
        raise ValueError("Duplicate saved item review scope.")
    relationship = None
    if entry["relationship"] is not None:
        row = _object(entry["relationship"], "coverage", "summary")
        relationship = OutlineItemReviewFinding(_review_coverage(row["coverage"]), _text(row["summary"]))
    current = tuple(_scope(key) for key in _list(entry["current"]))
    basis = _source_versions(entry["basis"])
    rule_version = _rule_version(entry["rule_version"])
    if tuple(key for key, _ in basis) != current or rule_version is None or (
        decision_version is not None and relationship is None
    ):
        raise ValueError("Saved relationship does not match its review scope.")
    todo_id = None if entry["current_todo_id"] is None else _todo_id(entry["current_todo_id"])
    if work_key is not None and todo_id is not None and work_key != "todo:" + todo_id:
        raise ValueError("Saved item review work does not match its TODO.")
    if completed_task is not None and (todo_id is None or work_key != "todo:" + todo_id):
        raise ValueError("Saved item review completion has no exact TODO.")
    return OutlineItemReviewResult(_id(entry["id"]), _text(entry["message"]), tuple(items),
                                   current, todo_id, relationship, basis, rule_version, metadata,
                                   work_key, completed_task, decision_version)


def _review(value: object, *, private: bool = False) -> OutlineReviewState | None:
    if value is None:
        return None
    keys = ("evaluation", "todos", "working_context", "current_todo_id", "recommended_todo_id",
            "evaluation_needs_refresh")
    # The first semantic version can also contain the earlier review shape.
    has_section = type(value) is dict and "current_section" in value
    optional = ("current_section", "scope_reviews", "recommendation_reason", "review_recommendation", "last_scope_revision", "evaluation_failed",
                "retired_todos", "retired_scope_reviews", "retired_ideas", "changed_items", "item_review_results")
    item = _object(value, *keys, *(key for key in optional if type(value) is dict and key in value))
    todos = tuple(_todo(entry) for entry in _list(item["todos"]))
    ids = {todo.id for todo in todos}
    if len(ids) != len(todos):
        raise ValueError("Duplicate outline TODO identities.")
    current = item["current_todo_id"]
    recommended = item["recommended_todo_id"]
    for identity in (current, recommended):
        if identity is not None and _todo_id(identity) not in ids:
            raise ValueError("Unknown outline work identity.")
    section = item.get("current_section")
    if not has_section and current is not None:
        section = next(todo.scope for todo in todos if todo.id == current)
    evaluation = _evaluation(item["evaluation"])
    if section is not None:
        section = _scope(section, overall=True)
        legacy_scopes = {"overall", *SECTION_TITLES}
        # An older review accepts only its exact selected section. Structured
        # reviews can select a group or ancestor of an individual field TODO.
        # The version-one envelope may also retain historical structured paths.
        structured = (
            section not in legacy_scopes
            or (evaluation is not None
                and any(assessment.section not in legacy_scopes for assessment in evaluation.sections))
            or any(todo.id.startswith("structure:raw:")
                   or any(scope not in legacy_scopes for scope in (todo.scope, *todo.related_sections))
                   for todo in todos)
        )
        if has_section and any(
            todo.id == current
            and (not within_scope(todo.scope, section) if structured else todo.scope != section)
            for todo in todos
        ):
            raise ValueError("Outline work selection does not match the selected section.")
    scope_reviews = tuple(_scope_review(row) for row in _list(item.get("scope_reviews", [])))
    if len({entry.assessment.section for entry in scope_reviews}) != len(scope_reviews):
        raise ValueError("Duplicate scope assessment identity.")
    changed = tuple(_scope(key) for key in _list(item.get("changed_items", [])))
    results = tuple(_item_review_result(row, private=private) for row in _list(item.get("item_review_results", [])))
    if len(set(changed)) != len(changed) or len({row.id for row in results}) != len(results):
        raise ValueError("Duplicate outline item review state.")
    return OutlineReviewState(evaluation, todos, _context(item["working_context"]),
                              current, recommended, _bool(item["evaluation_needs_refresh"]), section, scope_reviews,
                              _optional_text(item.get("recommendation_reason")), _optional_text(item.get("review_recommendation")),
                              _number(item.get("last_scope_revision", 0)),
                              _bool(item.get("evaluation_failed", False)),
                              tuple(_todo(row) for row in _list(item.get("retired_todos", []))),
                              tuple(_scope_review(row) for row in _list(item.get("retired_scope_reviews", []))),
                              tuple(_idea(row) for row in _list(item.get("retired_ideas", []))), changed, results)


def _declined(value: object) -> OutlineDeclinedPreset:
    item = _object(value, "preset", "evidence", "text", "answer_count")
    return OutlineDeclinedPreset(OutlinePreset(item["preset"]), _text(item["evidence"]),
                                 _text(item["text"], empty=True), _number(item["answer_count"]))


def _history_ref(value: object) -> OutlineHistoryRef:
    item = _object(value, "record_id", "answer_id", "plot_accepted", "applied",
                   *(key for key in ("work_key", "historical_scope", "output_work_key", "repeat_author", "directive_id", "execution_kind")
                     if type(value) is dict and key in value))
    answer = item["answer_id"]
    if answer is not None:
        _text(answer, limit=128)
    applied = _bool(item["applied"])
    if applied and answer is None:
        raise ValueError("Applied outline answer has no identity.")
    historical = item.get("historical_scope")
    return OutlineHistoryRef(_id(item["record_id"]), answer, _bool(item["plot_accepted"]), applied,
                             _optional_text(item.get("work_key")),
                             None if historical is None else _scope(historical, overall=True),
                             _work_key(item["output_work_key"]) if "output_work_key" in item else None,
                             _bool(item.get("repeat_author", False)),
                             _id(item["directive_id"]) if "directive_id" in item else None,
                             _choice(item["execution_kind"], ("applied-review",)) if "execution_kind" in item else None)


def _work_key(value: object) -> str:
    key = _text(value)
    kind, _, identity = key.partition(":")
    if kind == "scope":
        _scope(identity, overall=True)
    elif kind == "todo":
        _todo_id(identity)
    else:
        raise ValueError("Invalid outline work identity.")
    return key


def _continuity_basis(value: object) -> tuple[tuple[str, str | None], ...]:
    basis = []
    for entry in _list(value, limit=MAX_CONTINUITY_BASIS + 1):
        key, digest = _list(entry, limit=2)
        key = _text(key)
        kind, _, identity = key.partition(":")
        if kind in ("scope", "decisions"):
            _scope(identity, overall=True)
        elif kind == "idea":
            _id(identity)
        elif kind == "reference":
            extent, _, path = identity.partition(":")
            if not path.startswith("saved/") or (extent != "all" and re.fullmatch(r"[1-9][0-9]*-[1-9][0-9]*", extent) is None):
                raise ValueError("Invalid saved discussion basis.")
            ArtifactReference(path.removeprefix("saved/"))
        else:
            raise ValueError("Invalid outline discussion basis.")
        basis.append((key, None if digest is None else _digest(digest)))
    if len({key for key, _ in basis}) != len(basis):
        raise ValueError("Duplicate outline discussion basis.")
    return tuple(basis)


def _continuation(value: object) -> OutlineContinuation:
    row = _object(value, "work_key", "history_record_id", "question_kind", "rule_version", "basis",
                  *(("todo_basis_sha256",) if type(value) is dict and "todo_basis_sha256" in value else ()))
    version = _rule_version(row["rule_version"])
    work_key = _work_key(row["work_key"])
    todo_basis = row.get("todo_basis_sha256")
    if version is None:
        raise ValueError("Saved discussion lacks writing rules.")
    if todo_basis is not None and not work_key.startswith("todo:"):
        raise ValueError("Saved task guidance basis requires a TODO.")
    return OutlineContinuation(
        work_key, None if row["history_record_id"] is None else _id(row["history_record_id"]),
        None if row["question_kind"] is None else _choice(row["question_kind"], QUESTION_KINDS),
        version, _continuity_basis(row["basis"]), None if todo_basis is None else _digest(todo_basis),
    )


def _transition(value: object) -> OutlineTransition:
    row = _object(value, "work_key", "answer_id", "continuation_range", "evaluation_kind", "resolved_last_required",
                  *(("admission_notice",) if type(value) is dict and "admission_notice" in value else ()))
    span = None
    if row["continuation_range"] is not None:
        first, last = map(_number, _list(row["continuation_range"], limit=2))
        if first >= last or last > MAX_VIEWER_UTF8_BYTES:
            raise ValueError("Invalid outline continuation excerpt range.")
        span = (first, last)
    return OutlineTransition(
        _work_key(row["work_key"]), _text(row["answer_id"], limit=128), span,
        _choice(row["evaluation_kind"], ("none", "reevaluate", "confirm_completion")),
        _bool(row["resolved_last_required"]),
        None if row.get("admission_notice") is None else _text(row["admission_notice"], limit=1024),
    )


def _proposal(value: object) -> OutlineProposalRecord:
    row = _object(value, "edit", "work_key", "status", "candidate", "decision_sha256", "rule_version", "reason",
                  *(key for key in ("history_record_id", "historical", "continuity_basis")
                    if type(value) is dict and key in value))
    item = _object(row["edit"], "id", "message", "original", "replacement", "section", "kind", "basis_sha256", "basis_revision", "preset")
    edit = OutlineEdit(_id(item["id"]), _text(item["message"]), _text(item["original"], empty=True),
                       _text(item["replacement"], empty=True), None if item["section"] is None else _scope(item["section"], overall=True),
                       _choice(item["kind"], ("replace", "append", "create_section", "create_group", "create_record", "set_field", "upgrade_structure")),
                       _digest(item["basis_sha256"]), _number(item["basis_revision"]),
                       None if item["preset"] is None else OutlinePreset(item["preset"]))
    state = _choice(row["status"], ("pending", "applied", "rejected", "superseded", "expired"))
    candidate = None if row["candidate"] is None else _text(row["candidate"], empty=True)
    if (state == "pending") != (candidate is not None):
        raise ValueError("Invalid saved proposal candidate.")
    version = _rule_version(row["rule_version"])
    if version is None:
        raise ValueError("Saved proposal lacks writing rules.")
    return OutlineProposalRecord(edit, _text(row["work_key"]), state, candidate, _digest(row["decision_sha256"]),
                                 version, _optional_text(row["reason"]),
                                 None if row.get("history_record_id") is None else _id(row["history_record_id"]),
                                 _bool(row.get("historical", False)),
                                 _continuity_basis(row.get("continuity_basis", [])))


def _feedback(value: object) -> OutlineFeedback | None:
    if value is None:
        return None
    row = _object(value, "proposal_id", "action", "scope", "todo_id", "reason", "required_before", "work_key", "state",
                  *(key for key in ("scopes", "item_review") if type(value) is dict and key in value))
    return OutlineFeedback(_id(row["proposal_id"]), _choice(row["action"], ("applied", "rejected")),
                           None if row["scope"] is None else _scope(row["scope"], overall=True),
                           None if row["todo_id"] is None else _todo_id(row["todo_id"]),
                           _optional_text(row["reason"]), _number(row["required_before"]), _text(row["work_key"]),
                           _choice(row["state"], ("pending", "failed")),
                           tuple(_scope(key, overall=True) for key in _list(row.get("scopes", []))),
                           _bool(row.get("item_review", False)))


def _reference_selection(value: object) -> ArtifactReferenceSelection:
    entry = _object(value, "reference", "source_sha256", "range_sha256")
    data = _object(entry["reference"], "path", "line_range")
    lines = None
    if data["line_range"] is not None:
        bounds = _object(data["line_range"], "start", "end")
        lines = ArtifactLineRange(_number(bounds["start"]), _number(bounds["end"]))
    return ArtifactReferenceSelection(
        ArtifactReference(_text(data["path"]), lines), _digest(entry["source_sha256"]),
        None if entry["range_sha256"] is None else _digest(entry["range_sha256"]),
    )


def _answer_id(value: object) -> str:
    if type(value) is not str or re.fullmatch(r"a[1-9][0-9]{0,9}", value) is None:
        raise ValueError("Invalid outline answer identity.")
    return value


def _retry(value: object) -> OutlineRetry:
    entry = _object(value, *(key for key in OutlineRetry.__dataclass_fields__
                             if key != "after_record_id" or isinstance(value, dict) and key in value))
    operation = _choice(entry["operation"], (
        "guide", "start-todo", "auto-guide", "discuss", "follow-up", "reevaluate",
        "confirm-completion", "review-items", "propose", "add", "transform", "review-applied-edit",
        "continue-applied-edit",
    ))
    return OutlineRetry(
        _id(entry["id"]), operation, _number(entry["revision"]), _work_key(entry["work_key"]),
        _digest(entry["reference_basis"]), _choice(entry["state"], ("pending", "failed", "retired", "interrupted", "cancelled")),
        None if entry["record_id"] is None else _id(entry["record_id"]),
        None if entry["text"] is None else _text(entry["text"], limit=MAX_OUTLINE_RETRY_TEXT),
        None if entry["error"] is None else _text(entry["error"], limit=MAX_OUTLINE_RETRY_TEXT),
        None if entry["answer_id"] is None else _answer_id(entry["answer_id"]),
        None if entry["focus"] is None else _scope(entry["focus"], overall=True),
        None if entry["inspection_scope"] is None else _scope(entry["inspection_scope"], overall=True),
        None if entry["action_kind"] is None else _choice(entry["action_kind"], (
            "start", "discuss", "applied", "rejected", "completion", "confirm_completion", "reevaluate",
            "continue_applied",
        )),
        None if entry["action_source"] is None else _choice(entry["action_source"], ("author",)),
        None if entry["proposal_id"] is None else _id(entry["proposal_id"]),
        None if entry["todo_id"] is None else _todo_id(entry["todo_id"]),
        None if entry["review_mode"] is None else _choice(entry["review_mode"], ("current", "changed")),
        None if entry["preset"] is None else OutlinePreset(entry["preset"]),
        tuple(_answer_id(item) for item in _list(entry["answer_ids"])),
        _bool(entry["transition"]),
        _sections(entry["review_scopes"]), _bool(entry["review_relationship"]),
        None if entry["request_id"] is None else _id(entry["request_id"]),
        None if entry["origin_id"] is None else _id(entry["origin_id"]),
        None if entry["work_basis"] is None else _digest(entry["work_basis"]),
        _bool(entry["track_completion"]),
        None if entry.get("after_record_id") is None else _id(entry["after_record_id"]),
    )


def _requested_draft(value: object) -> RequestedDraft:
    row = _object(value, *(key for key in RequestedDraft.__dataclass_fields__
                           if key != "routed_record_id" or isinstance(value, dict) and key in value))
    return RequestedDraft(
        _work_key(row["work_key"]), _scope(row["scope"], overall=False), _answer_id(row["answer_id"]),
        _text(row["quote"], limit=MAX_EFFECT_QUOTE * 4), _digest(row["scope_version"]), _digest(row["decision_version"]),
        _id(row["proposal_id"]), None if row["authority_record_id"] is None else _id(row["authority_record_id"]),
        None if row.get("routed_record_id") is None else _id(row["routed_record_id"]),
    )


def _applied_effect(value: object) -> AppliedEffect:
    row = _object(value, *AppliedEffect.__dataclass_fields__)
    links = []
    for value in _list(row["connections"], limit=MAX_EFFECT_CONNECTIONS):
        link = _object(value, *AppliedConnection.__dataclass_fields__)
        links.append(AppliedConnection(
            _scope(link["scope"], overall=False), _text(link["quote"], limit=MAX_EFFECT_QUOTE * 4), _text(link["reason"]),
            None if link["record_id"] is None else _id(link["record_id"]),
        ))
    pending = []
    for value in _list(row["pending_connections"], limit=MAX_EFFECT_CONNECTIONS):
        link = _object(value, *PendingConnection.__dataclass_fields__)
        pending.append(PendingConnection(_scope(link["scope"], overall=False), _text(link["reason"])))
    versions = []
    for value in _list(row["source_versions"], limit=MAX_EFFECT_CONNECTIONS + 1):
        scope, digest = _list(value, limit=2)
        versions.append((_scope(scope, overall=True), _digest(digest)))
    return AppliedEffect(
        _scope(row["scope"], overall=True), _choice(row["assessment"], ("effect", "no_change")),
        _text(row["reason"]), _optional_text(row["before_quote"]), _optional_text(row["after_quote"]),
        tuple(links), tuple(versions), None if row["record_id"] is None else _id(row["record_id"]), tuple(pending),
    )


def _applied_sources(value: object, *, limit: int = MAX_VIEWER_UTF8_BYTES) -> tuple[AppliedSource, ...]:
    sources = []
    for value in _list(value):
        row = _object(value, *AppliedSource.__dataclass_fields__)
        sources.append(AppliedSource(
            _scope(row["scope"], overall=True), _text(row["before"], empty=True, limit=limit),
            _text(row["after"], empty=True, limit=limit),
        ))
    return tuple(sources)


def _applied_application(value: object) -> AppliedApplication:
    row = _object(value, *AppliedApplication.__dataclass_fields__)
    changes = tuple(_scope(scope, overall=True) for scope in _list(row["changes"]))
    sources = _applied_sources(row["change_sources"], limit=MAX_CHANGE_SOURCE * 4)
    if not changes or tuple(source.scope for source in sources) != changes or len(set(changes)) != len(changes):
        raise ValueError("Invalid applied proposal effect source identity.")
    return AppliedApplication(_id(row["proposal_id"]), _number(row["draft_revision"]), _digest(row["draft_sha256"]),
                              changes, sources)


def _reverted_review_assessment(
    value: object, changes: tuple[str, ...], reverted: tuple[str, ...], status: str,
) -> RevertedAssessment:
    assessment = _object(value, *(key for key in RevertedAssessment.__dataclass_fields__
                                  if key != "decision_key" or isinstance(value, dict) and key in value))
    scope = None if assessment["scope"] is None else _scope(assessment["scope"], overall=True)
    quote = None if assessment["quote"] is None else _text(assessment["quote"], limit=MAX_EFFECT_QUOTE * 4)
    kind = _choice(assessment["assessment"], ("no_material_change", "decision_impact", "insufficient"))
    decision_key = _optional_text(assessment.get("decision_key"))
    if decision_key is not None:
        authority, _, identity = decision_key.partition(":")
        if authority == "idea":
            _id(identity)
        elif authority == "todo":
            _todo_id(identity)
        else:
            raise ValueError("Invalid reverted review decision identity.")
    if (changes != reverted or (scope is None) != (quote is None) or scope is not None and scope not in reverted
            or kind == "insufficient" and scope is not None or kind == "decision_impact" and scope is None
            or (decision_key is not None) != (kind == "decision_impact")
            or (status == "complete") != (kind != "insufficient")):
        raise ValueError("Invalid reverted review assessment.")
    return RevertedAssessment(kind, _text(assessment["reason"]), scope, quote, decision_key)


def decode_outline_restored_reverted_review(value: object) -> OutlineRestoredRevertedReview | None:
    """Decode the projection after the History owner validates the submitted attempt."""
    if type(value) is not dict:
        return None
    try:
        status = _choice(value.get("status"), ("complete",))
        changes = tuple(_scope(scope, overall=True) for scope in _list(value.get("changes")))
        reverted = tuple(_scope(scope, overall=True) for scope in _list(value.get("reverted_scopes")))
        if (not changes or len(changes) != len(set(changes)) or value.get("findings") != []
                or value.get("completed_todo_id") is not None):
            return None
        return OutlineRestoredRevertedReview(
            _id(value.get("id")), _id(value.get("proposal_id")), _work_key(value.get("work_key")),
            _id(value.get("attempt_id")), _number(value.get("draft_revision")), _digest(value.get("draft_sha256")),
            _reverted_review_assessment(value.get("reverted_assessment"), changes, reverted, status),
        )
    except (ValueError, UnicodeError):
        return None


def _applied_review(value: object) -> AppliedReview:
    additive = ("applications", "awaited_scope", "awaited_proposal_id", "reverted_scopes", "reverted_assessment")
    row = _object(value, *(key for key in AppliedReview.__dataclass_fields__
                           if key not in additive or isinstance(value, dict) and key in value))
    proposal_id, revision, digest = _id(row["proposal_id"]), _number(row["draft_revision"]), _digest(row["draft_sha256"])
    changes = tuple(_scope(scope, overall=True) for scope in _list(row["changes"]))
    findings = tuple(_applied_effect(value) for value in _list(row["findings"]))
    unresolved = tuple(_scope(scope, overall=True) for scope in _list(row["unresolved"]))
    reverted = tuple(_scope(scope, overall=True) for scope in _list(row.get("reverted_scopes", [])))
    verified = {effect.scope for effect in findings}
    sources = _applied_sources(row["change_sources"])
    applications = (
        tuple(_applied_application(item) for item in _list(row["applications"])) if "applications" in row else
        (AppliedApplication(proposal_id, revision, digest, changes, sources),)
    )
    extent = tuple(dict.fromkeys(scope for application in applications for scope in application.changes))
    if (tuple(source.scope for source in sources) != changes or not applications or extent != changes
            or (applications[-1].proposal_id, applications[-1].draft_revision, applications[-1].draft_sha256)
               != (proposal_id, revision, digest)
            or any(a.draft_revision >= b.draft_revision for a, b in zip(applications, applications[1:]))
            or len({app.proposal_id for app in applications}) != len(applications)):
        raise ValueError("Invalid applied review lineage.")
    if (not changes or len(changes) != len(set(changes)) or len(verified) != len(findings)
            or {effect.scope for effect in findings if effect.pending_connections} != verified & set(unresolved)
            or set(reverted) & (verified | set(unresolved))
            or verified | set(unresolved) | set(reverted) != set(changes)
            or any(source.before != source.after or sum(source.scope in app.changes for app in applications) < 2
                   for source in sources if source.scope in reverted)):
        raise ValueError("Invalid applied review scopes.")
    awaited_scope = None if row.get("awaited_scope") is None else _scope(row["awaited_scope"])
    awaited_proposal_id = None if row.get("awaited_proposal_id") is None else _id(row["awaited_proposal_id"])
    if (awaited_scope is None) != (awaited_proposal_id is None):
        raise ValueError("Incomplete applied review wait authority.")
    status = _choice(row["status"], ("queued", "running", "complete", "partial", "failed", "interrupted"))
    current = None
    if row.get("reverted_assessment") is not None:
        value = row["reverted_assessment"]
        current = _reverted_review_assessment(value, changes, reverted, status)
    return AppliedReview(
        _id(row["id"]), proposal_id, _work_key(row["work_key"]), revision, digest, changes, status,
        None if row["record_id"] is None else _id(row["record_id"]),
        None if row["attempt_id"] is None else _id(row["attempt_id"]),
        _optional_text(row["reason"]), findings, unresolved,
        None if row["completed_todo_id"] is None else _todo_id(row["completed_todo_id"]),
        None if row["decision_version"] is None else _digest(row["decision_version"]), sources,
        _choice(row["continuation_state"], ("ready", "running", "complete", "failed")),
        _bool(row["originally_open_todo"]), applications, awaited_scope, awaited_proposal_id, reverted, current,
    )


def _omit_empty_review_fields(review: dict[str, object] | None) -> None:
    if review is not None:
        evaluation = review["evaluation"]
        if evaluation is not None and evaluation["quality_observation"] is None:
            del evaluation["quality_observation"]
        for key in ("retired_todos", "retired_scope_reviews", "retired_ideas", "changed_items", "item_review_results"):
            if not review[key]:
                del review[key]


def encode_checkpoint(frame: OutlineCheckpointFrame) -> dict[str, object]:
    """Return a lossless JSON object without dialogue bodies or transient proposals."""
    # asdict preserves tuples and enums. JSON round-trip canonicalizes both
    # into ordinary JSON values and checks every persisted field on the way.
    value = asdict(frame)
    if value["review"] is not None:
        for result in value["review"]["item_review_results"]:
            for key in ("response_metadata", "work_key", "completed_task", "decision_version"):
                if result[key] is None:
                    del result[key]
            for item in result["items"]:
                if not item["assessments"]:
                    del item["assessments"]
    _omit_empty_review_fields(value["review"])
    for ref in value["history_refs"]:
        if not ref["repeat_author"]:
            del ref["repeat_author"]
        for key in ("historical_scope", "output_work_key", "directive_id", "execution_kind"):
            if ref[key] is None:
                del ref[key]
    for proposal in value["proposal_history"]:
        if not proposal["historical"]:
            del proposal["historical"]
        if not proposal["continuity_basis"]:
            del proposal["continuity_basis"]
    for feedback in (value["feedback"], *value["pending_feedback"]):
        if feedback is not None and not feedback["item_review"]:
            del feedback["item_review"]
    for continuation in value["continuations"]:
        if continuation["todo_basis_sha256"] is None:
            del continuation["todo_basis_sha256"]
    for transition in value["pending_transitions"]:
        if transition["admission_notice"] is None:
            del transition["admission_notice"]
    for retry in value["retries"]:
        if retry["after_record_id"] is None:
            del retry["after_record_id"]
    for key in ("continuations", "pending_transitions", "retries", "requested_drafts", "applied_reviews"):
        if not value[key]:
            del value[key]
    if frame.initial_evaluation_started is None:
        del value["initial_evaluation_started"]
    for key in ("original_utf8", "draft_utf8", "conversion_original_utf8"):
        if value[key] is not None:
            value[key] = value[key].decode("utf-8")
    value.update(schema_version=1, original_sha256=frame.original_sha256, draft_sha256=frame.draft_sha256)
    encoded = json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    decode_checkpoint(encoded)
    return encoded


def decode_checkpoint(value: object) -> OutlineCheckpointFrame:
    item = _object(value, "schema_version", "work_id", "original_utf8", "draft_utf8", "saved_source_sha256",
                   "draft_revision", "state_revision", "workflow", "preview_open", "conversion_original_utf8",
                   "review", "declined_presets", "history_group_id", "history_refs", "original_sha256", "draft_sha256",
                   *(key for key in ("proposal_history", "feedback", "work_paused", "initial_evaluation_started", "pending_feedback", "provider_work_id", "reference_selections",
                                      "continuations", "pending_transitions", "retries", "requested_drafts", "applied_reviews")
                     if type(value) is dict and key in value))
    if type(item["schema_version"]) is not int or item["schema_version"] != 1:
        raise ValueError("Unsupported outline checkpoint version.")
    original = _text(item["original_utf8"], empty=True).encode("utf-8")
    draft = _text(item["draft_utf8"], empty=True).encode("utf-8")
    converted = item["conversion_original_utf8"]
    declined = tuple(_declined(entry) for entry in _list(item["declined_presets"], limit=len(OutlinePreset)))
    refs = tuple(_history_ref(entry) for entry in _list(item["history_refs"]))
    answer_ids = tuple(ref.answer_id for ref in refs if ref.answer_id is not None)
    if (len({ref.record_id for ref in refs}) != len(refs) or len(set(answer_ids)) != len(answer_ids)
            or len({entry.preset for entry in declined}) != len(declined)):
        raise ValueError("Duplicate outline checkpoint identity.")
    saved = item["saved_source_sha256"]
    legacy_feedback = _feedback(item.get("feedback"))
    pending_feedback = tuple(_feedback(row) for row in _list(item.get("pending_feedback", [])))
    if any(row is None for row in pending_feedback):
        raise ValueError("Invalid pending outline feedback.")
    if legacy_feedback is not None:
        if not pending_feedback:
            pending_feedback = (legacy_feedback,)
        elif legacy_feedback not in pending_feedback:
            raise ValueError("Conflicting outline feedback history.")
    selections = tuple(_reference_selection(row) for row in _list(item.get("reference_selections", []), limit=MAX_REFERENCE_COUNT))
    if len({selection.reference for selection in selections}) != len(selections):
        raise ValueError("Duplicate outline reference selection.")
    continuations = tuple(_continuation(row) for row in _list(item.get("continuations", [])))
    transitions = tuple(_transition(row) for row in _list(item.get("pending_transitions", [])))
    if len({entry.work_key for entry in continuations}) != len(continuations) or len(
        {entry.work_key for entry in transitions}
    ) != len(transitions):
        raise ValueError("Duplicate outline discussion work.")
    retries = tuple(_retry(row) for row in _list(item.get("retries", []), limit=MAX_OUTLINE_RETRIES))
    if len({entry.id for entry in retries}) != len(retries):
        raise ValueError("Duplicate outline retry identity.")
    frame = OutlineCheckpointFrame(
        _id(item["work_id"]), original, draft, None if saved is None else _digest(saved),
        _number(item["draft_revision"]), _number(item["state_revision"]),
        _choice(item["workflow"], ("active", "handed_off")), _bool(item["preview_open"]),
        None if converted is None else _text(converted, empty=True).encode("utf-8"),
        _review(item["review"], private=True), declined, _id(item["history_group_id"]), refs,
        tuple(_proposal(row) for row in _list(item.get("proposal_history", []))),
        legacy_feedback, _bool(item.get("work_paused", False)),
        None if "initial_evaluation_started" not in item else _bool(item["initial_evaluation_started"]), pending_feedback,
        None if item.get("provider_work_id") is None else _id(item["provider_work_id"]), selections,
        continuations, transitions, retries,
        tuple(_requested_draft(row) for row in _list(item.get("requested_drafts", []), limit=MAX_DRAFT_REQUESTS)),
        tuple(_applied_review(row) for row in _list(item.get("applied_reviews", []), limit=MAX_APPLIED_REVIEWS)),
    )
    proposals = {record.edit.id: record for record in frame.proposal_history}
    pending = tuple(record.work_key for record in frame.proposal_history if record.status == "pending")
    history = {ref.record_id: ref for ref in refs}
    review_ids = {row.id for row in frame.applied_reviews}
    if len(review_ids) != len(frame.applied_reviews) or any(
        any(app.proposal_id not in proposals or proposals[app.proposal_id].status != "applied"
            or proposals[app.proposal_id].work_key != row.work_key for app in row.applications)
        or row.draft_revision > frame.draft_revision
        or row.awaited_proposal_id is not None and (
            row.awaited_proposal_id not in proposals or proposals[row.awaited_proposal_id].work_key != row.work_key
            or proposals[row.awaited_proposal_id].edit.section != row.awaited_scope
        )
        or row.record_id is not None and (
            row.record_id not in history or history[row.record_id].execution_kind != "applied-review"
            or history[row.record_id].work_key != row.work_key
            or (row.status == "complete" and row.fully_reverted or any(row.record_id in (
                effect.record_id, *(link.record_id for link in effect.connections)
            ) for effect in row.findings)) != history[row.record_id].plot_accepted
        )
        or any(record_id is not None and (
            record_id not in history or not history[record_id].plot_accepted
            or history[record_id].execution_kind != "applied-review"
            or history[record_id].work_key != row.work_key
        ) for effect in row.findings for record_id in (effect.record_id, *(link.record_id for link in effect.connections)))
        for row in frame.applied_reviews
    ):
        raise ValueError("Invalid applied review identity.")
    if any(
        row.proposal_id not in proposals or proposals[row.proposal_id].work_key != row.work_key
        or row.authority_record_id is not None and (
            row.authority_record_id not in history or history[row.authority_record_id].answer_id != row.answer_id
            or row.routed_record_id is not None and history[row.authority_record_id].work_key != row.work_key
            or row.routed_record_id is None and not history[row.authority_record_id].plot_accepted
        )
        or row.routed_record_id is not None and (
            row.authority_record_id is None or row.routed_record_id not in history
            or not history[row.routed_record_id].plot_accepted or history[row.routed_record_id].answer_id is not None
            or history[row.routed_record_id].work_key != row.work_key
        )
        for row in frame.requested_drafts
    ):
        raise ValueError("Invalid author draft request identity.")
    feedback_ids = {record.proposal_id for record in frame.pending_feedback}
    if (len(proposals) != len(frame.proposal_history) or len(pending) != len(set(pending))
            or len(feedback_ids) != len(frame.pending_feedback) or any(
                record.proposal_id not in proposals or proposals[record.proposal_id].status != record.action
                or proposals[record.proposal_id].work_key != record.work_key for record in frame.pending_feedback
            )):
        raise ValueError("Invalid outline proposal or feedback identity.")
    if (
        frame.draft_revision > frame.state_revision
        or frame.original_sha256 != _digest(item["original_sha256"])
        or frame.draft_sha256 != _digest(item["draft_sha256"])
    ):
        raise ValueError("Outline checkpoint revision does not match its contents.")
    return frame


def encode_saved_review(frame: OutlineCheckpointFrame, *, saved_outline_sha256: str) -> bytes | None:
    if frame.draft_sha256 != _digest(saved_outline_sha256):
        raise ValueError("The saved outline does not match the review work.")
    if frame.review is None or frame.review in (
        OutlineReviewState(), OutlineReviewState(evaluation_needs_refresh=True),
    ):
        return None
    review = asdict(frame.review)
    for result in review["item_review_results"]:
        del result["response_metadata"]
        del result["work_key"]
        del result["completed_task"]
        del result["decision_version"]
        for item in result["items"]:
            del item["assessments"]
    _omit_empty_review_fields(review)
    payload = (json.dumps({
        "schema_version": 1, "outline_sha256": saved_outline_sha256, "review": review,
    }, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
    decode_saved_review(payload)
    return payload


def decode_saved_review(payload: bytes) -> OutlineSavedReview:
    try:
        digest = validate_outline_review(payload)
    except OutlineReviewError as error:
        raise ValueError(str(error)) from None
    review = _review(json.loads(payload)["review"])
    if review is None:
        raise ValueError("Saved outline review state is missing.")
    return OutlineSavedReview(digest, review)
