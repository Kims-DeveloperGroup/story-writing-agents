"""Scope-bound overall outline help and its temporary edition."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, AbstractContextManager, asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from sys import exception
from threading import RLock
from typing import TYPE_CHECKING, NoReturn, Protocol
from uuid import uuid4

import json

from ..advisory_provider import AdvisoryProviderSelectionUnavailable
from ..errors import AdvisoryResponseTimeout, AdvisoryReviewSchemaError
from ..writing_response_metadata import ResponseMetadata
from ..advisory_native_read import NativeVirtualSnapshot
from ..writing_artifacts import ArtifactReference, MAX_VIEWER_UTF8_BYTES
from ..writing_artifacts.selection import (
    ArtifactReferenceSelection, ArtifactSelectionAccess, ArtifactSelectionCapture, ArtifactSelectionStatus,
)

if TYPE_CHECKING:
    from ..writing_history import HistoryWarning
from ._applied_review import (
    MAX_APPLIED_REVIEWS, MAX_DRAFT_REQUESTS, AppliedApplication, AppliedEffect, AppliedReview, AppliedSource,
    PendingConnection, RequestedDraft, accept_applied_connections, accepted_applied_effect,
    applied_task_evidence, assess_reverted_scope, bounded_applied_source, captured_applied_sources, combined_applied_sources,
    covered_applied_relationship, reverted_decision_sources,
)
from ._catalog import FIELD_SPEC_REVISION, PRESET_SECTIONS
from ._author_edit import EditorProjection, edit_author_value, project_editor
from ._references import OutlineProviderResult, text_digest
from ._guide_admission import (
    HELD_GUIDANCE, admit_guide, held_results_notice, invalid_idea_effects, valid_current_author_quote,
)
from ._item_review import (
    applied_review_complete, changed_items, current_review_scopes, item_assessment_requirements, item_review_covers_work,
    item_todo_requirements,
    pending_item_review, plan_item_review,
    reconcile_item_review, require_item_review, track_item_changes,
)
from ._work import OutlineContinuation, OutlineEdit, OutlineFeedback, OutlineProposalRecord, OutlineTransition
from ._assembly import (
    SourceUnit,
    assemble_conversion,
    conversion_source,
    edited_source,
    source_units,
    structured_edit,
)
from ._document import (
    ALL_SECTION_TITLES,
    SECTION_TITLES,
    Destination,
    OutlinePreset,
    OutlineStructure,
    append_to_section,
    append_structured_answer,
    blank_outline_with_preset,
    change_deferral,
    field_inventory,
    inspect_outline,
    suggested_destination,
    substantive_evidence,
    upgrade_outline,
    scope_label, within_scope, record_scope, _scope_parts,
)
from ._persistence import (
    MAX_OUTLINE_HISTORY_REFS, MAX_OUTLINE_RETRIES, MAX_OUTLINE_RETRY_TEXT,
    OutlineCheckpointFrame, OutlineDeclinedPreset, OutlineHistoryRef, OutlineHistoryRequest, OutlineHistoryState,
    OutlinePersistence, OutlinePersistenceNotice, OutlineRestore, OutlineRestoredRevertedReview, OutlineRestoredTurn,
    OutlineRetry,
)
from ._review import (
    OutlineAssessment, OutlineReviewState, OutlineSectionState, OutlineTodo, OutlineTodoCounts, OutlineIdeaVersion,
    OutlineTodoStatus, OutlineWorkingContext, OutlineWritingStatus, QUALITY_REVIEW_GUIDANCE, available_todo_actions,
    decide_optional_scope, decide_todo, evaluation_keys, evaluation_rule_current, full_review_display,
    guide_recommendation_matches, invalidate_context_reviews, invalid_guide_findings, is_current_scope, navigate_work,
    omitted_optional_scopes, optional_scope_action,
    projected_assessments, recommended_work, refresh_optional_omissions, refresh_structure, review_status,
    retire_record_work, scope_excess_current, scope_is_omitted, section_states, structural_todo_scope, todo_status,
    resolve_applied_todo, scope_version, update_review,
)
from ._review_display import OutlineFullReviewDisplay
from ._plot import (
    OutlineBusy,
    OutlineError,
    OutlineProvider,
    OutlineRequest,
    OutlinePhase,
    OutlineSelectionUnavailable,
    OutlineStale,
    OutlineUnavailable,
    applied_review_request,
    continuity_keys,
    conversion_plan,
    destination,
    edit_request,
    guide_request,
    placement_request,
    transform_request,
    quality_response_error, validate_response,
)


@dataclass(frozen=True, slots=True)
class OutlineAnswer:
    id: str
    text: str = field(repr=False)
    applied: bool


@dataclass(frozen=True, slots=True)
class OutlinePresetSuggestion:
    preset: OutlinePreset
    reason: str
    id: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineGuidance:
    message: str = field(repr=False)
    question: str | None = field(repr=False)
    focus: Destination | None = None
    response_metadata: ResponseMetadata | None = field(default=None, compare=False)
    response_record_id: str | None = field(default=None, compare=False)
    response_id: str | None = field(default=None, compare=False)
    work_key: str | None = field(default=None, compare=False)
    review: OutlineFullReviewDisplay | None = field(default=None, repr=False, compare=False)


_PlotExecutionObserver = Callable[[OutlineRequest, str | None], None]
_plot_responses: ContextVar[
    tuple[OutlineHelp, list[tuple[str, OutlineGuidance]], _PlotExecutionObserver | None] | None
] = ContextVar("outline_plot_responses", default=None)
_plot_execution: ContextVar[OutlineHelp | None] = ContextVar("outline_plot_execution", default=None)
_retry_job: ContextVar[tuple[str, str] | None] = ContextVar("outline_retry_job", default=None)
_retry_source: ContextVar[tuple[OutlineHelp, str] | None] = ContextVar("outline_retry_source", default=None)


@dataclass(frozen=True, slots=True)
class OutlineView:
    revision: int
    text: str = field(repr=False)
    original: str = field(repr=False)
    conversion_original: str | None = field(repr=False)
    structure: OutlineStructure
    preview_open: bool
    can_preview: bool
    writing: bool
    complete: bool
    guidance: OutlineGuidance | None
    assessment: tuple[OutlineAssessment, ...]
    answers: tuple[OutlineAnswer, ...]
    default_answer_id: str | None
    preset_suggestion: OutlinePresetSuggestion | None
    switch_suggestion: OutlinePresetSuggestion | None
    proposed_edit: OutlineEdit | None
    notice: str | None = None
    state_revision: int = 0
    draft_sha256: str = ""
    status: OutlineWritingStatus = OutlineWritingStatus.EVALUATION_NEEDED
    evaluation_state: str = "missing"
    evaluated_sha256: str | None = None
    counts: OutlineTodoCounts = field(default_factory=lambda: OutlineTodoCounts(0, 0, 0))
    section_states: tuple[OutlineSectionState, ...] = ()
    todos: tuple[OutlineTodo, ...] = ()
    todo_statuses: tuple[tuple[str, OutlineTodoStatus], ...] = ()
    current_todo_id: str | None = None
    recommended_todo_id: str | None = None
    working_context: OutlineWorkingContext = field(default_factory=OutlineWorkingContext)
    recovery: str = "ready"
    recovered_text: str | None = field(default=None, repr=False)
    needs_initial_evaluation: bool = False
    persistence_notices: tuple[OutlinePersistenceNotice, ...] = ()
    review: OutlineReviewState = field(default_factory=OutlineReviewState)
    restored_work: bool = False
    evaluating: bool = False
    proposal_history: tuple[OutlineProposalRecord, ...] = ()
    feedback_pending: bool = False
    feedback: OutlineFeedback | None = None
    work_paused: bool = False
    review_recommendation: str | None = None
    recommendation_reason: str | None = None
    evaluation_attempt: int = 0
    pending_feedback: tuple[OutlineFeedback, ...] = ()
    history_refs: tuple[OutlineHistoryRef, ...] = ()
    discussion_restored: bool = False
    auto_guide_retry_todo_id: str | None = None
    work_key: str = "scope:overall"
    applied_reviews: tuple[AppliedReview, ...] = ()
    pending_completion_work_key: str | None = None

    def editor_projection(self) -> EditorProjection:
        """Return the exact current draft's read-only direct-edit projection."""
        return project_editor(self.text, self.structure)

    def item_review_scopes(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return the pending changed scopes and eligible current work scope."""
        if self.recovery == "conflict":
            return (), ()
        return pending_item_review(self.review, self.structure)

    def item_review_source_current(self) -> dict[tuple[str, str], bool]:
        """Check the evidence captured by each completed result against this draft."""
        versions: dict[str, str] = {}

        def matches(sources: tuple[tuple[str, str], ...]) -> bool:
            for scope, digest in sources:
                if scope not in versions:
                    versions[scope] = scope_version(self.structure, scope)
                if versions[scope] != digest:
                    return False
            return True

        return {
            (result.id, item.scope): result.rule_version == FIELD_SPEC_REVISION and matches(item.source_versions)
            for result in self.review.item_review_results
            for item in result.items
            if item.coverage == "complete"
        }

    def actions_for_todo(self, todo_id: str) -> tuple[str, ...]:
        todo = next((item for item in self.todos if item.id == todo_id), None)
        if todo is None:
            return ()
        omitted = omitted_optional_scopes(self.todos, self.structure)
        return available_todo_actions(todo, self.structure, omitted=omitted)

    def optional_action(self, scope: str) -> str | None:
        return optional_scope_action(self.review, self.structure, scope)

    @property
    def actual_required_unmet(self) -> bool:
        if not self.structure.structured:
            return False
        return (
            any(item.actual_required_unmet for item in self.section_states)
            or bool(self.structure.problems)
            or any(todo.scope == "overall" and todo.importance == "required"
                   and not todo.resolved and not todo.withdrawn for todo in self.todos)
        )

    @property
    def current_section(self) -> str | None:
        return self.review.current_section

    @property
    def writing_status(self) -> OutlineWritingStatus:
        return self.status

    @property
    def todo_counts(self) -> OutlineTodoCounts:
        return self.counts

    @property
    def required_remaining(self) -> int:
        return self.counts.required_remaining

    @property
    def improvement_remaining(self) -> int:
        return self.counts.improvement_remaining

    @property
    def deferred_remaining(self) -> int:
        return self.counts.deferred_remaining

    @property
    def preset(self) -> OutlinePreset | None:
        return self.structure.preset


_WRITE_MESSAGE = "Plot is updating the outline. You can continue editing when it finishes."
_EVALUATION_MESSAGE = "Plot is evaluating the outline. You can continue editing when it finishes."
_FIRST_MESSAGE = "Write a line about your idea to get started."
_MANUAL_REVIEW_MESSAGE = QUALITY_REVIEW_GUIDANCE
_MAX_TURN_INPUT = 32_768


class _OutlineRecording(Protocol):
    @property
    def record_id(self) -> str | None: ...

    @property
    def response_metadata(self) -> ResponseMetadata | None: ...

    def observe(self, kind: str, content: dict[str, object]) -> None: ...

    def finish(self, status: str, *, response: dict[str, object] | None = None) -> None: ...


@dataclass(slots=True)
class _OutlineResult:
    response: dict[str, object] = field(repr=False)
    displayed: OutlineGuidance | None = field(default=None, repr=False)
    record_id: str | None = None
    wire_response: dict[str, object] | None = field(default=None, repr=False)
    response_metadata: ResponseMetadata | None = None
    history_local_notice: bool | None = None
    displayed_work_key: str | None = None
    applied_review: AppliedReview | None = None

    def history_response(self) -> dict[str, object]:
        guidance = self.displayed
        response = self.wire_response if self.wire_response is not None else self.response
        if self.applied_review is not None:
            review = asdict(self.applied_review)
            del review["change_sources"]
            review["applications"] = [application.lineage() for application in self.applied_review.applications]
            return {**response, "outline_applied_review": review}
        if guidance is None:
            return response
        return {
            **response,
            **({"outline_review_display": {"record_id": self.record_id, **asdict(guidance.review)}}
               if guidance.review is not None and self.record_id is not None else {}),
            "displayed": {"message": guidance.message, "question": guidance.question},
            "displayed_local_notice": (
                guidance.response_metadata is None if self.history_local_notice is None else self.history_local_notice
            ),
            "text": guidance.message + ("\n" + guidance.question if guidance.question else ""),
        }


def _continuation_guidance(reply: dict[str, object], review: OutlineReviewState) -> dict[str, object]:
    basis = tuple("scope:" + scope for scope in reply["basis_scopes"])
    return {
        "message": reply["message"], "proposal": reply["proposal"], "continuity_basis": basis,
        "question": None, "focus": None, "detail": None, "suggested_preset": None, "switch": None,
        "new_todos": [], "todo_dispositions": {}, "scope_assessments": [], "affected_scopes": [],
        "work_transition": None, "author_scope": None,
        "recommendation": None, "review_recommendation": review.review_recommendation,
        "evaluation_request": {"kind": "none", "author_evidence": ""},
        "context_updates": {
            "intent": None, "ideas": [], "existing_ideas": dict.fromkeys(idea.id for idea in review.working_context.ideas),
            "open_questions": list(review.working_context.open_questions), "next_direction": None,
        },
        "dependencies": [
            {"effect": "message", "requires": []},
            {"effect": "proposal", "requires": ["continuity_basis"] if basis else []},
        ],
    }


@dataclass(frozen=True, slots=True)
class _RoutedDraftProof:
    work_key: str
    answer_id: str
    record_id: str | None
    rows: tuple[tuple[str, str, str, str], ...]


@dataclass(frozen=True, slots=True)
class _GuideDirection:
    evaluation_kind: str
    state_revision: int
    transition_work_key: str | None = None
    answer_id: str | None = None
    resolved_last_required: bool = False
    transition_input: str | None = None
    admission_notice: str | None = None
    routed_draft_proof: _RoutedDraftProof | None = None


@dataclass(frozen=True, slots=True)
class _AutoCompletion:
    todo_id: str
    revision: int
    state_revision: int
    waiting_for_evaluation: bool = False


@dataclass(frozen=True, slots=True)
class _AutoAppliedWork:
    todo: OutlineTodo
    proposal_id: str
    revision: int
    state_revision: int


@dataclass(frozen=True, slots=True)
class _RecordRetirement:
    review: OutlineReviewState
    history_refs: list[OutlineHistoryRef]
    proposal_history: list[OutlineProposalRecord]
    dialogue: list[dict[str, str]]
    answers: dict[str, str]
    discussion_keys: frozenset[str]


class OutlineHelp:
    """One writer-owned draft and review. Plot proposes, the writer applies."""

    def __init__(
        self, buffer: str, provider: OutlineProvider, *,
        record_call: Callable[[OutlineRequest], AbstractContextManager[_OutlineRecording]] | None = None,
        take_history_warnings: Callable[[], tuple[HistoryWarning, ...]] | None = None,
        restore: OutlineRestore | None = None,
        persistence: OutlinePersistence | None = None,
        invalidate_provider: Callable[[], None] | None = None,
        provider_lease: Callable[[], AbstractAsyncContextManager[None]] | None = None,
        capture_execution: Callable[[], AbstractContextManager[None]] | None = None,
        host_commit: Callable[[], AbstractContextManager[None]] | None = None,
        reference_access: ArtifactSelectionAccess | None = None,
    ) -> None:
        _validate_text(buffer)
        self._original = self._text = buffer
        self._provider = provider
        self._record_call = record_call
        self._take_history_warnings = take_history_warnings
        self._persistence = persistence
        self._invalidate_provider = invalidate_provider
        self._provider_lease = provider_lease
        self._capture_execution = capture_execution
        self._host_commit = host_commit
        self._reference_access = reference_access
        self._reference_selections: tuple[ArtifactReferenceSelection, ...] = ()
        self._reference_statuses: tuple[ArtifactSelectionStatus, ...] = ()
        self._unavailable_reference_grants: frozenset[ArtifactReference] = frozenset()
        self._structure = inspect_outline(buffer)
        self._conversion_original: str | None = None
        self._revision = self._state_revision = 0
        self._preview = False
        self._closed = False
        self._guard = RLock()
        self._writer: object | None = None
        self._reader: object | None = None
        self._evaluating = False
        self._answers: dict[str, str] = {}
        self._applied: set[str] = set()
        self._dialogue: list[dict[str, str]] = []
        self._guidance: OutlineGuidance | None = None
        self._work_guidance: dict[str, OutlineGuidance] = {}
        self._continuations: dict[str, OutlineContinuation] = {}
        self._pending_transitions: dict[str, OutlineTransition] = {}
        self._preset_suggestion: OutlinePresetSuggestion | None = None
        self._switch: tuple[OutlinePresetSuggestion, str] | None = None
        self._declined: dict[OutlinePreset, OutlineDeclinedPreset] = {}
        self._proposal: tuple[OutlineEdit, str] | None = None
        self._proposal_history: list[OutlineProposalRecord] = []
        self._pending_feedback: dict[str, OutlineFeedback] = {}
        self._work_paused = False
        self._initial_evaluation_started = False
        self._item_review_enabled = False
        self._applied_review_enabled = False
        self._requested_drafts: tuple[RequestedDraft, ...] = ()
        self._applied_reviews: dict[str, AppliedReview] = {}
        self._auto_continue = False
        self._request_retries = False
        self._retries: dict[str, OutlineRetry] = {}
        self._live_retry: str | None = None
        self._auto_completion: _AutoCompletion | None = None
        self._auto_applied_work: _AutoAppliedWork | None = None
        self._auto_guide_retry: tuple[int, str] | None = None
        self._evaluation_attempt = 0
        self._last_local_verified = False
        self._last_feedback_valid = False
        self._notice: str | None = _FIRST_MESSAGE if self._structure.blank else None
        self._work_id = uuid4().hex
        self._provider_work_id = self._work_id
        self._history_group_id = uuid4().hex
        self._history_refs: list[OutlineHistoryRef] = []
        self._workflow = "active"
        self._saved_source_sha256 = None
        self._saved_review: OutlineReviewState | None = None
        self._review: OutlineReviewState | None = None
        self._recovery: OutlineCheckpointFrame | None = None
        self._restored_work = False
        self._discussion_restored = False
        self._restored_history: tuple[OutlineRestoredTurn, ...] = ()
        self._restored_reverted_reviews: frozenset[tuple[str, str | None]] = frozenset()
        self._verified_reverted_history: dict[str, OutlineRestoredRevertedReview] = {}
        self._history_state: OutlineHistoryState = "empty"
        self._history_draft_revision: int | None = None
        self._missing_history_records: frozenset[str] = frozenset()
        self._persistence_notices: dict[str, OutlinePersistenceNotice] = {}
        if restore is not None:
            self._initialize_restore(restore)

    def _initialize_restore(self, restore: OutlineRestore) -> None:
        self._saved_source_sha256 = restore.saved_outline_sha256
        self._history_group_id = restore.history_group_id
        self._saved_review = None if restore.saved_review is None else restore.saved_review.review
        self._review = (None if self._saved_review is None else
                        refresh_optional_omissions(self._saved_review, self._structure))
        self._persistence_notices = {notice.area: notice for notice in restore.notices}
        frame = restore.checkpoint
        if frame is None:
            return
        self._work_id = frame.work_id
        self._provider_work_id = frame.provider_work_id or frame.work_id
        self._history_group_id = frame.history_group_id
        self._revision, self._state_revision = frame.draft_revision, frame.state_revision
        self._restored_history = restore.history
        self._history_state = restore.history_state
        if restore.history_state == "pending":
            self._history_draft_revision = frame.draft_revision
        self._missing_history_records = restore.history_missing_records
        current = self._text.encode("utf-8")
        saved_matches = restore.saved_outline_sha256 in (frame.saved_source_sha256, frame.draft_sha256)
        if saved_matches and current in (frame.draft_utf8, frame.original_utf8):
            self._restore_frame(frame, self._text)
        else:
            self._recovery = frame

    def _restore_frame(self, frame: OutlineCheckpointFrame, current_buffer: str) -> None:
        self._original = current_buffer
        self._text = frame.draft_utf8.decode("utf-8")
        self._structure = inspect_outline(self._text)
        self._conversion_original = (
            None if frame.conversion_original_utf8 is None else frame.conversion_original_utf8.decode("utf-8")
        )
        self._preview = frame.preview_open
        self._review = (None if frame.review is None else refresh_optional_omissions(frame.review, self._structure))
        self._declined = {item.preset: item for item in frame.declined_presets}
        self._history_refs = list(frame.history_refs)
        self._reference_selections = frame.reference_selections
        self._reference_statuses = tuple(ArtifactSelectionStatus(item, "unavailable", None, None)
                                         for item in self._reference_selections)
        self._proposal_history = list(frame.proposal_history)
        self._continuations = {entry.work_key: entry for entry in frame.continuations}
        self._pending_transitions = {entry.work_key: entry for entry in frame.pending_transitions}
        self._retries = {entry.id: entry for entry in frame.retries}
        self._requested_drafts = frame.requested_drafts
        self._applied_reviews = {}
        self._restored_reverted_reviews = frozenset(
            (row.id, row.record_id) for row in frame.applied_reviews if row.status == "complete" and row.fully_reverted
        )
        self._verified_reverted_history.clear()
        for row in frame.applied_reviews:
            if row.status in ("queued", "running"):
                row = replace(row, status="interrupted", reason="이전 검토가 끝나기 전에 작업을 닫았습니다.")
            if row.continuation_state == "running":
                row = replace(row, continuation_state="failed")
            self._applied_reviews[row.proposal_id] = row
        self._work_guidance.clear()
        self._guidance = None
        pending_feedback = frame.pending_feedback or ((frame.feedback,) if frame.feedback is not None else ())
        self._pending_feedback = {record.proposal_id: record for record in pending_feedback}
        self._work_paused = frame.work_paused
        if frame.initial_evaluation_started is None:
            # Legacy checkpoints lack this flag. Only a recorded evaluation,
            # observed failure or actual evaluation History admission proves it.
            self._initial_evaluation_started = bool(
                frame.review is not None and (frame.review.evaluation is not None or frame.review.evaluation_failed)
            ) or any(ref.work_key == "evaluation" for ref in frame.history_refs)
        else:
            self._initial_evaluation_started = frame.initial_evaluation_started
        self._capture_reference_selections()
        self._applied.update(ref.answer_id for ref in frame.history_refs if ref.applied and ref.answer_id is not None)
        self._activate_proposal()
        if self._history_state != "pending":
            self._restore_dialogue(self._restored_history)
        self._restored_history = ()
        self._recovery = None
        self._restored_work = True
        self._workflow = "active"
        self._state_revision += 1

    def _restore_dialogue(
        self, turns: tuple[OutlineRestoredTurn, ...], *, allow_guidance: bool = True,
    ) -> None:
        by_record = {turn.ref.record_id: turn for turn in turns}
        self._verified_reverted_history = {
            ref.record_id: turn.reverted_review for ref in self._history_refs
            if ref.execution_kind == "applied-review" and ref.plot_accepted
            and (turn := by_record.get(ref.record_id)) is not None and turn.reverted_review is not None
            and turn.ref == replace(ref, historical_scope=turn.ref.historical_scope)
        }
        legacy_guidance = None
        restored_directives: set[str] = set()
        for ref in self._history_refs:
            if ref.historical_scope is not None or ref.execution_kind == "applied-review":
                continue
            if ref.answer_id is None and (not ref.plot_accepted or ref.work_key in ("evaluation", "item-review")):
                continue
            turn = by_record.get(ref.record_id)
            if turn is None or turn.ref != ref:
                continue
            # Restore an accepted edit's directive even if an earlier
            # failed History row owns its UI display.
            restore_author = (
                ref.directive_id not in restored_directives if ref.directive_id is not None else not ref.repeat_author
            )
            if turn.author_text is not None and restore_author:
                if ref.directive_id is not None:
                    restored_directives.add(ref.directive_id)
                author = {"role": "author", "text": turn.author_text, "history_record_id": ref.record_id}
                if ref.work_key is not None:
                    author["work_key"] = ref.work_key
                if ref.answer_id is not None:
                    self._answers[ref.answer_id] = turn.author_text
                    author["id"] = ref.answer_id
                    if ref.applied:
                        self._applied.add(ref.answer_id)
                self._dialogue.append(author)
            if ref.plot_accepted and turn.plot_message is not None:
                if ref.work_key == "evaluation":
                    continue
                guidance = OutlineGuidance(
                    turn.plot_message, turn.plot_question, response_metadata=turn.response_metadata,
                    response_record_id=ref.record_id, response_id=ref.record_id,
                    work_key=ref.work_key if turn.response_metadata is not None and ref.work_key != "scope:overall" else None,
                )
                if allow_guidance and ref.record_id not in self._missing_history_records:
                    if ref.work_key is None:
                        legacy_guidance = guidance
                    else:
                        continuation = self._continuations.get(ref.work_key)
                        if continuation is None or continuation.history_record_id == ref.record_id:
                            self._work_guidance[ref.work_key] = guidance
                message = {"role": "plot", "history_record_id": ref.record_id, "text": turn.plot_message + (
                    "\n" + turn.plot_question if turn.plot_question else ""
                )}
                if ref.work_key is not None:
                    message["work_key"] = ref.work_key
                self._dialogue.append(message)
        if self._request_retries:
            self._restore_retry_answers()
        self._guidance = self._work_guidance.get(self._work_key(), legacy_guidance)
        self._discussion_restored = self._guidance is not None

    @property
    def history_state(self) -> OutlineHistoryState:
        with self._guard:
            return self._history_state

    def history_request(self) -> OutlineHistoryRequest | None:
        with self._guard:
            if self._closed or self._recovery is not None:
                return None
            return OutlineHistoryRequest(
                self._work_id, self._history_group_id, self._revision, tuple(self._history_refs),
                tuple(item.history_record_id for item in self._proposal_history if item.history_record_id is not None),
                tuple(item.record_id for item in self._retries.values() if item.record_id is not None),
            )

    def publish_history(
        self, request: OutlineHistoryRequest, state: OutlineHistoryState,
        turns: tuple[OutlineRestoredTurn, ...], missing: frozenset[str],
    ) -> bool:
        """Merge checked dialogue into the current draft without changing its revision."""
        with self._guard:
            if (
                self._closed or self._recovery is not None or self._work_id != request.work_id
                or self._history_group_id != request.group_id
            ):
                return False
            captured = {ref.record_id: ref for ref in request.refs}
            if any(
                ref.record_id not in captured
                or captured[ref.record_id] != replace(ref, historical_scope=captured[ref.record_id].historical_scope)
                for ref in self._history_refs
            ):
                return False
            if self._history_state != "pending":
                return True
            self._history_state = state
            self._missing_history_records = missing
            if state in ("partial", "unavailable"):
                code = "history_incomplete" if state == "partial" else "history_unavailable"
                message = ("Some prior outline dialogue could not be restored from History." if state == "partial"
                           else "Prior outline dialogue could not be read safely from History.")
                self._persistence_notices["recovery"] = OutlinePersistenceNotice("recovery", code, message, True)
            self._restore_dialogue(
                turns, allow_guidance=self._history_draft_revision == request.draft_revision == self._revision,
            )
            self._history_draft_revision = None
            self._activate_proposal()
            return True

    @property
    def history_group_id(self) -> str:
        """Identify the attached outline dialogue's passive History group."""
        with self._guard:
            return self._history_group_id

    @property
    def closed(self) -> bool:
        with self._guard:
            return self._closed

    def enable_item_review(self) -> None:
        """Opt this attached editor into WebKit's per-item review tracking."""
        with self._guard:
            self._item_review_enabled = True

    def enable_applied_review(self) -> None:
        """Opt this WebKit attachment into application-specific review and author intent."""
        with self._guard:
            self._applied_review_enabled = True

    def enable_auto_continuation(self) -> None:
        """Let the attached editor advance after an admitted task completion."""
        with self._guard:
            self._auto_continue = True

    def _restore_retry_answers(self) -> None:
        for retry in self._retries.values():
            if (retry.answer_id is not None and retry.text is not None and retry.answer_id not in self._answers
                    and retry.record_id not in self._missing_history_records
                    and not retry.transition and retry.work_key == self._work_key()):
                self._answers[retry.answer_id] = retry.text
                self._dialogue.append({"role": "author", "id": retry.answer_id, "text": retry.text,
                                       "work_key": retry.work_key})
    def enable_request_retries(self) -> None:
        """Track retryable provider stages for the attached WebKit client."""
        with self._guard:
            self._request_retries = True
            if self._recovery is None and self._history_state != "pending":
                self._restore_retry_answers()

    def _retry_reference_basis(self) -> str:
        return _digest(repr(self._reference_statuses))

    def _retry_item_plan(self, retry: OutlineRetry):
        review = self._review or OutlineReviewState()
        feedback = next((item for item in self._active_feedback() if item.proposal_id == retry.proposal_id), None)
        if retry.proposal_id is not None and (feedback is None or not feedback.item_review):
            return None
        applied = () if feedback is None else self._feedback_scopes(feedback)
        plan = plan_item_review(
            review, self._structure, retry.review_mode, applied=applied,
            todo_id=None if feedback is None else feedback.todo_id,
            retry_applied=feedback is not None and feedback.state == "failed", retry_relationship=True,
        )
        if (not (plan.scopes or plan.relationship_required)
                or not set(plan.scopes).issubset(retry.review_scopes)
                or plan.relationship_required and not retry.review_relationship):
            return None
        return plan

    def _retry_qualified(self, retry: OutlineRetry) -> bool:
        replyable = retry.operation == "guide" and retry.text is not None and self.reply_work_current(retry.work_key)
        if (self._history_state == "pending" or retry.record_id in self._missing_history_records
                or retry.id == self._live_retry or retry.state not in ("pending", "failed")
                or self._work_paused or self._recovery is not None
                or retry.revision != self._revision or retry.work_key != self._work_key() and not replyable
                or retry.reference_basis != self._retry_reference_basis()):
            return False
        review = self._review or OutlineReviewState()
        if retry.work_basis != self._todo_basis(retry.work_key, review, manual=True):
            return False
        if retry.transition:
            pending = self._pending_transitions.get(retry.work_key)
            return pending is not None and pending.answer_id == retry.answer_id
        if retry.operation in ("start-todo", "auto-guide"):
            todo = self._find_open_todo(review, retry.todo_id)
            return (todo is not None and review.current_todo_id == todo.id and todo.scope == retry.focus)
        if retry.operation == "discuss" and retry.proposal_id is not None:
            if not any(record.id == retry.proposal_id for record in self._proposal_history):
                return False
        if retry.answer_id is not None and self._answers.get(retry.answer_id) != retry.text:
            return False
        if retry.operation == "follow-up":
            return any(item.proposal_id == retry.proposal_id for item in self._active_feedback())
        if retry.operation == "review-items":
            return self._retry_item_plan(retry) is not None
        if retry.operation == "review-applied-edit":
            applied = self._current_applied_review(retry.proposal_id)
            return applied is not None and applied.status in ("failed", "partial", "interrupted")
        if retry.operation == "continue-applied-edit":
            applied = self._current_applied_review(retry.proposal_id)
            return (applied is not None and applied.continuation_state == "failed"
                    and self._next_applied_draft(retry.proposal_id) is not None)
        if retry.operation == "add":
            return self._preview and all(id_ in self._answers and id_ not in self._applied for id_ in retry.answer_ids)
        if retry.operation == "transform" and retry.proposal_id is not None:
            return (self._switch is not None and self._switch[0].id == retry.proposal_id
                    and self._switch[0].preset == retry.preset)
        if retry.operation in ("reevaluate", "confirm-completion"):
            return self._evaluation_state() != "current"
        return True

    @contextmanager
    def capture_retry_job(self, request_id: str, operation: str) -> Iterator[None]:
        token = _retry_job.set((request_id, operation))
        try:
            yield
        finally:
            _retry_job.reset(token)

    def _has_durable_directive(self, directive_id: str) -> bool:
        return any(ref.directive_id == directive_id and not ref.repeat_author for ref in self._history_refs)

    def _fallback_directive_owner(self, retry: OutlineRetry) -> bool:
        directive_id = retry.origin_id or retry.id
        if self._has_durable_directive(directive_id):
            return False
        fallback_id = next((
            entry.id for entry in self._retries.values()
            if (entry.origin_id or entry.id) == directive_id and entry.record_id is None
        ), None)
        return fallback_id == retry.id

    def _project_retry(self, retry: OutlineRetry) -> dict[str, object]:
        state = {"pending": "interrupted", "retired": "failed"}.get(retry.state, retry.state)
        if retry.operation == "propose" and retry.answer_id is None:
            show_text = self._fallback_directive_owner(retry)
        else:
            show_text = retry.origin_id is None and (
                retry.answer_id is None or not any(ref.answer_id == retry.answer_id for ref in self._history_refs)
            )
        return {"id": retry.id, "record_id": retry.record_id, "request_id": retry.request_id,
                "after_record_id": retry.after_record_id,
                "origin_id": retry.origin_id, "operation": retry.operation,
                "proposal_id": retry.proposal_id, "todo_id": retry.todo_id,
                "text": retry.text if show_text else None, "error": retry.error, "state": state}

    def retry_requests(self) -> list[dict[str, object]]:
        """Project opaque request identities, without exposing execution arguments."""
        with self._guard:
            if not self._request_retries or not self._retries or self._closed:
                return []
            if self._reader is None and self._writer is None and self._recovery is None:
                self._capture_reference_selections()
            return [self._project_retry(retry) for retry in self._retries.values() if self._retry_qualified(retry)]

    def retry_failures(self) -> list[dict[str, object]]:
        """Keep the bounded attempts that have no independent History row."""
        with self._guard:
            if not self._request_retries or self._closed or self._recovery is not None:
                return []
            return [self._project_retry(retry) for retry in self._retries.values()
                    if retry.id != self._live_retry and retry.record_id is None]

    def _get_retry(self, revision: int, state_revision: int, retry_id: str) -> OutlineRetry:
        self._check(revision, writable=True, state_revision=state_revision)
        if self._reader is not None:
            raise OutlineBusy("Plot is already preparing guidance.")
        self._capture_reference_selections()
        self._require_history_ready()
        retry = self._retries.get(retry_id) if self._request_retries else None
        if retry is not None and retry.record_id in self._missing_history_records:
            raise OutlineStale("이 요청의 이전 입력을 확인할 수 없습니다. 현재 개요에서 다시 요청하세요.")
        if retry is None or not self._retry_qualified(retry):
            raise OutlineStale("이 요청의 재시도 조건이 변경되었습니다. 현재 개요를 확인하세요.")
        return retry

    def retry_operation(self, revision: int, state_revision: int, retry_id: str) -> str:
        with self._guard:
            return self._get_retry(revision, state_revision, retry_id).operation

    async def retry_request(self, revision: int, state_revision: int, retry_id: str) -> OutlineView:
        with self._guard:
            retry = self._get_retry(revision, state_revision, retry_id)
        token = _retry_source.set((self, retry.id))
        try:
            if retry.operation == "follow-up":
                return await self.follow_up(revision, state_revision, proposal_id=retry.proposal_id)
            if retry.operation == "review-items":
                return await self.review_items(revision, state_revision, mode=retry.review_mode,
                                               proposal_id=retry.proposal_id)
            if retry.operation == "review-applied-edit":
                return await self.review_applied_edit(revision, state_revision, retry.proposal_id)
            if retry.operation == "continue-applied-edit":
                return await self.continue_applied_edit(revision, state_revision, retry.proposal_id)
            if retry.operation == "propose" and retry.answer_id is None:
                return await self.propose_edit(revision, retry.text, state_revision=state_revision, focus=retry.focus)
            if retry.operation == "add":
                return await self.add_answers(revision, retry.answer_ids, state_revision=state_revision)
            if retry.operation == "transform":
                return await self.transform(revision, retry.preset, retry.proposal_id, state_revision=state_revision)
            return await self._retry_guide(retry, revision, state_revision)
        finally:
            _retry_source.reset(token)

    async def _retry_guide(self, retry: OutlineRetry, revision: int, state_revision: int) -> OutlineView:
        reevaluate = retry.operation in ("reevaluate", "confirm-completion")
        auto = retry.operation == "auto-guide"
        action = None
        if retry.action_kind is not None:
            action = {"kind": retry.action_kind}
            if retry.action_source is not None:
                action["source"] = retry.action_source
            if retry.operation == "discuss":
                action["proposal_id"] = retry.proposal_id
            elif retry.todo_id is not None:
                action["todo_id"] = retry.todo_id
        with self._read(revision, state_revision=state_revision, evaluating=reevaluate):
            before = self.view().required_remaining
            if retry.transition:
                with self._guard:
                    pending = self._pending_transitions[retry.work_key]
                directed = await self._resume_transition(revision, state_revision, pending)
            else:
                if retry.operation in ("start-todo", "auto-guide"):
                    with self._guard:
                        todo = self._require_open_todo(retry.todo_id)
                        if todo.scope != retry.focus or self._work_key() != "todo:" + todo.id:
                            raise OutlineStale("다시 안내할 현재 작업이 변경되었습니다.")
                directed = await self._guide(
                    revision, retry.text, focus=retry.focus, state_revision=state_revision, reevaluate=reevaluate,
                    action=action, inspection_scope=retry.inspection_scope, track_completion=retry.track_completion,
                    auto_guide=auto, original_answer_id=retry.answer_id,
                    entered_work_override=retry.work_key if retry.work_key != self._work_key() else None,
                )
            if not reevaluate:
                routed = directed is not None and directed.transition_work_key is not None
                if routed:
                    directed = await self._continue_author_transition(revision, directed)
                track_completion = (not routed and not retry.transition
                                    and retry.operation in ("guide", "discuss", "propose"))
                await self._maybe_complete(revision, before, requested=directed, track_completion=track_completion)
        return self.view()

    def _advance_retry_revision(self) -> None:
        completion = self._current_auto_completion()
        applied = self._auto_applied_work
        if applied is not None and applied.state_revision == self._state_revision:
            self._auto_applied_work = replace(applied, state_revision=self._state_revision + 1)
        self._state_revision += 1
        if completion is not None:
            self._auto_completion = replace(completion, state_revision=self._state_revision)

    def _begin_retry(
        self, operation: str, *, references_observed: bool = False, retry_work: str | None = None, **arguments,
    ) -> str | None:
        if not self._request_retries:
            return None
        if not references_observed:
            self._capture_reference_selections()
        job = _retry_job.get()
        work_key = retry_work or self._work_key()
        entry = OutlineRetry(
            uuid4().hex, operation, self._revision, work_key, self._retry_reference_basis(),
            request_id=None if job is None else job[0],
            after_record_id=self._history_refs[-1].record_id if self._history_refs else None,
            work_basis=self._todo_basis(work_key, self._review or OutlineReviewState(), manual=True),
            **arguments,
        )
        previous = _retry_source.get()
        if previous is not None and previous[0] is self:
            source = self._retries.get(previous[1])
            # Compare the actual captured reference grants used to build this
            # provider request. The source can change after the bridge check.
            if (source is None or source.reference_basis != entry.reference_basis
                    or source.work_key != entry.work_key or source.work_basis != entry.work_basis):
                raise OutlineStale("이 요청의 재시도 조건이 변경되었습니다. 현재 개요를 확인하세요.")
            entry = replace(entry, origin_id=source.origin_id or source.id)
            self._retire_retry(source)
            _retry_source.set(None)
        # A new equivalent command supersedes its earlier attempt, even if
        # invoked from the ordinary composer or review control.
        for retry in tuple(self._retries.values()):
            if retry.state in ("pending", "failed") and replace(
                retry, id=entry.id, state="pending", record_id=None, error=None,
                request_id=entry.request_id, origin_id=entry.origin_id,
                after_record_id=entry.after_record_id,
            ) == entry:
                self._retire_retry(retry)
        self._retries[entry.id] = entry
        self._live_retry = entry.id
        if len(self._retries) > MAX_OUTLINE_RETRIES:
            del self._retries[next(iter(self._retries))]
        self._advance_retry_revision()
        return entry.id

    def _bind_retry(self, retry_id: str | None, record_id: str) -> None:
        retry = self._retries.get(retry_id)
        if retry is not None:
            self._retries[retry.id] = replace(retry, record_id=record_id)

    def _finish_retry(self, retry_id: str | None, error: BaseException | None, *, incomplete: bool = False) -> None:
        retry = self._retries.get(retry_id)
        if retry is None or self._closed or retry.state not in ("pending", "failed"):
            return
        if self._live_retry == retry_id:
            self._live_retry = None
        if (
            retry.revision == self._revision and not self._work_paused
            and (retry.work_key == self._work_key() or retry.operation == "guide" and retry.text is not None
                 and self._auto_completion is not None and retry.work_key == "todo:" + self._auto_completion.todo_id)
            and (incomplete or isinstance(error, (OutlineUnavailable, ValueError, OSError)))
            and not isinstance(error, (OutlineStale, OutlineBusy, OutlineSelectionUnavailable))
        ):
            message = None if error is None else str(error).strip()
            if message is not None:
                message = message.replace("\x00", "").encode("utf-8")[:MAX_OUTLINE_RETRY_TEXT].decode("utf-8", "ignore")
            self._retries[retry.id] = replace(retry, state="failed", error=message or None)
        else:
            del self._retries[retry.id]
        self._advance_retry_revision()

    def _retire_retry(self, retry: OutlineRetry, *, cancelled: bool = False) -> None:
        if retry.record_id is not None:
            del self._retries[retry.id]
        else:
            state = "interrupted" if retry.state == "pending" else "retired"
            self._retries[retry.id] = replace(retry, state="cancelled" if cancelled else state)

    def _retire_first_guide_retries(self, revision: int, work_key: str, *, active_id: str | None) -> None:
        for retry in tuple(self._retries.values()):
            if (retry.id != active_id and retry.revision == revision and retry.work_key == work_key
                    and retry.operation in ("start-todo", "auto-guide") and retry.state in ("pending", "failed")):
                self._retire_retry(retry)

    def cancel_pending_retry(self) -> None:
        """Fence the attached client's explicitly interrupted provider stage."""
        with self._guard:
            retry = self._retries.get(self._live_retry)
            if retry is None:
                return
            self._retire_retry(retry, cancelled=True)
            self._live_retry = None
            self._advance_retry_revision()
        self._checkpoint_if_open()

    def _discard_retries(self) -> None:
        for retry in tuple(self._retries.values()):
            if retry.state in ("pending", "failed"):
                self._retire_retry(retry, cancelled=retry.id == self._live_retry)
        self._live_retry = None

    def _work_key(self) -> str:
        review = self._review or OutlineReviewState()
        return "todo:" + review.current_todo_id if review.current_todo_id else "scope:" + (review.current_section or "overall")

    def _guide_work_key(self, entered_work: str) -> str:
        if self._auto_continue and entered_work.startswith("todo:"):
            return entered_work
        return self._work_key()

    def _todo_basis(self, work_key: str, review: OutlineReviewState, *, manual: bool = False) -> str | None:
        if not (manual or self._auto_continue) or not work_key.startswith("todo:"):
            return None
        todo = next((item for item in review.todos if item.id == work_key[5:]), None)
        if todo is None:
            return None
        return _digest(repr((
            todo.issue_key, todo.task, todo.scope, todo.related_sections, todo.importance, todo.work_type,
            todo.prerequisite_issue_keys, todo.policy_version, todo.basis_sources,
            tuple(scope_version(self._structure, scope) for scope in (todo.scope, *todo.related_sections)),
        )))

    @staticmethod
    def _reference_basis_key(status: ArtifactSelectionStatus) -> str:
        reference = status.selection.reference
        lines = reference.line_range
        extent = "all" if lines is None else f"{lines.start}-{lines.end}"
        return f"reference:{extent}:saved/{reference.path}"

    def _continuity_references(self) -> tuple[dict[str, str], ...]:
        return tuple({"key": self._reference_basis_key(status),
                      "path": "saved/" + status.selection.reference.path, "status": status.status}
                     for status in self._reference_statuses)

    def _basis_versions(
        self, keys: Iterable[str], review: OutlineReviewState | None = None,
    ) -> tuple[tuple[str, str | None], ...]:
        working = (review or self._review or OutlineReviewState()).working_context
        decisions = {idea.id: idea for idea in working.ideas if idea.status in ("confirmed", "rejected")}
        references = {self._reference_basis_key(row): row for row in self._reference_statuses}
        versions = []
        for key in dict.fromkeys(keys):
            kind, _, identity = key.partition(":")
            version = None
            if kind in ("scope", "decisions") and is_current_scope(identity, self._structure):
                if kind == "scope":
                    version = scope_version(self._structure, identity)
                else:
                    version = _digest(repr(tuple((idea.id, idea.status, idea.text) for idea in decisions.values()
                        if identity == "overall" or idea.source_scope is not None and within_scope(idea.source_scope, identity))))
            elif kind == "idea" and (idea := decisions.get(identity)) is not None:
                version = _digest(repr((idea.status, idea.text)))
            elif kind == "reference" and (row := references.get(key)) is not None and row.status == "ready":
                version = row.selection.range_sha256 or row.current_sha256
            versions.append((key, version))
        return tuple(versions)

    def _basis_changes(self, basis: tuple[tuple[str, str | None], ...]) -> list[dict[str, str]]:
        changes = []
        latest = self._basis_versions(key for key, _ in basis)
        for (key, recorded), (_, current) in zip(basis, latest, strict=True):
            if current == recorded and current is not None:
                continue
            kind, _, identity = key.partition(":")
            if kind == "reference":
                label = identity.partition(":")[2] or identity
                row = next((item for item in self._reference_statuses if self._reference_basis_key(item) == key), None)
                reason = ("저장 범위를 다시 선택해야 합니다." if row is not None and row.status == "reselect"
                          else "현재 선택에서 저장 원문을 확인할 수 없습니다.")
            elif kind == "idea":
                idea = next((item for item in (self._review or OutlineReviewState()).working_context.ideas
                             if item.id == identity), None)
                label = "확정 결정 " + (idea.text if idea is not None else identity)
                reason = "현재 확정 결정을 확인할 수 없습니다."
            else:
                label = scope_label(identity, structured=self._structure.structured)
                if kind == "decisions":
                    label += "의 확정 결정"
                reason = "현재 원문 대상을 확인할 수 없습니다."
            changes.append({"key": key, "status": "unavailable" if current is None else "changed",
                            "reason": f"{label}: {reason if current is None else '근거가 바뀌었습니다.'}"})
        return changes

    def _prior_continuation(self) -> dict[str, object] | None:
        continuation = self._continuations.get(self._work_key())
        if continuation is None or continuation.history_record_id in self._missing_history_records:
            return None
        changes = self._basis_changes(continuation.basis)
        if continuation.rule_version != FIELD_SPEC_REVISION:
            changes.append({"key": "rules", "status": "changed", "reason": "전체 개요 작성 규칙이 바뀌었습니다."})
        status = {item["key"]: item["status"] for item in changes}
        return {"record_id": continuation.history_record_id, "question_kind": continuation.question_kind,
                "basis": [{"key": key, "status": status.get(key, "unchanged")} for key, _ in continuation.basis],
                "changes": changes}

    def _return_to_work(self) -> bool:
        self._capture_reference_selections()
        self._notice = None
        key = self._work_key()
        self._guidance = self._work_guidance.get(key)
        self._discussion_restored = self._guidance is not None
        self._activate_proposal()
        return key in self._continuations or self._guidance is not None or self._proposal is not None

    def _discussion_notice(self) -> tuple[str | None, bool]:
        prior = self._prior_continuation()
        if prior is not None and prior["changes"]:
            changed = " ".join(item["reason"] for item in prior["changes"])
            return "이전 논의 재확인 필요: " + changed + " 현재 논의를 이어가면 최신 근거에 따라 판단합니다.", True
        key = self._work_key()
        if key in self._pending_transitions:
            return "작업을 선택했습니다. 답변이 아직 완료되지 않았습니다. 주제 없이 계속을 눌러 응답만 다시 요청할 수 있습니다.", False
        if prior is not None and prior["question_kind"] is not None and key not in self._work_guidance:
            return "이전 질문을 기록에서 확인할 수 없습니다. 주제 없이 계속하여 현재 작업을 논의할 수 있습니다.", False
        if self._proposal is None and not self._work_paused:
            latest = next((item for item in reversed(self._proposal_history) if item.work_key == self._work_key()), None)
            if latest is not None and latest.status == "expired":
                return latest.reason, False
        return None, False

    def _decision_digest(self, section: str | None) -> str:
        review = self._review or OutlineReviewState()
        context = review.working_context
        return text_digest(json.dumps({"intent": context.intent, "decisions": [
            (todo.id, todo.author_decision.action, todo.author_decision.reason) for todo in review.todos
            if todo.author_decision is not None and (section is None or any(
                within_scope(scope, section) or within_scope(section, scope) for scope in (todo.scope, *todo.related_sections)
            ))
        ], "ideas": [
            (idea.id, idea.status, idea.text) for idea in context.ideas if idea.status in ("confirmed", "rejected")
        ]}, ensure_ascii=False, separators=(",", ":")))

    def _feedback_for_current(self) -> OutlineFeedback | None:
        key = self._work_key()
        records = tuple(reversed(self._active_feedback()))
        # Newest matching action is reviewed first. Completing it reveals any
        # older pending action for this work without replaying either action.
        exact = next((record for record in records if record.work_key == key), None)
        if exact is not None:
            return exact
        review = self._review
        if review is None or review.current_todo_id is not None or review.current_section is None:
            return None
        # A writing action may have mechanically resolved the original TODO.
        # The selected section still provides the work's retry entry point.
        return next((record for record in records if record.scope and within_scope(record.scope, review.current_section)), None)

    def _active_feedback(self) -> tuple[OutlineFeedback, ...]:
        historical = {item.id for item in self._proposal_history if item.historical}
        return tuple(item for item in self._pending_feedback.values() if item.proposal_id not in historical)

    def _select_feedback_work(self, feedback: OutlineFeedback) -> None:
        """Select the recorded work when the writer explicitly retries its action."""
        review = self._review or OutlineReviewState()
        todo = next((item for item in review.todos if item.id == feedback.todo_id), None)
        original_scope = feedback.scope
        if todo is not None:
            original_scope = todo.scope
        elif feedback.work_key.startswith("scope:"):
            original_scope = feedback.work_key.removeprefix("scope:")
        required = self._feedback_scopes(feedback)
        scope = next((key for key in (original_scope, feedback.scope, *required)
                      if key is not None and is_current_scope(key, self._structure)), None)
        if scope is None or (feedback.action == "applied" and not required):
            raise OutlineError("이 피드백의 작성 대상이 변경되었습니다. 현재 대상의 개요를 다시 확인하세요.")
        if self._structure.is_deferred(scope):
            raise OutlineError("이 피드백의 작성 대상이 보류 중입니다. 먼저 해당 작성을 다시 여세요.")
        if feedback.work_key == self._work_key():
            return
        omitted = omitted_optional_scopes(review.todos, self._structure)
        current = todo.id if todo is not None and todo_status(todo, self._structure, omitted=omitted) is OutlineTodoStatus.OPEN else None
        self._review = replace(review, current_todo_id=current, current_section=scope)
        self._activate_proposal()

    def _feedback_scopes(self, feedback: OutlineFeedback) -> tuple[str, ...]:
        scopes = tuple(scope for scope in feedback.scopes if is_current_scope(scope, self._structure))
        if feedback.item_review:
            return tuple(scope for scope in scopes if scope != "overall")
        if scopes:
            return scopes
        return (feedback.scope,) if feedback.scope is not None and is_current_scope(feedback.scope, self._structure) else ()

    def _retire_provider(self) -> None:
        if self._invalidate_provider is not None:
            self._invalidate_provider()

    def _commit_guard(self) -> AbstractContextManager[None]:
        return self._host_commit() if self._host_commit is not None else nullcontext()

    def _retire_failed_provider(self, error: BaseException) -> None:
        try:
            self._retire_provider()
        except BaseException as cleanup:
            error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")

    def _proposal_problem(self, record: OutlineProposalRecord) -> str | None:
        if record.historical or record.status != "pending" or record.candidate is None:
            return record.reason or "이전 제안을 적용할 수 없습니다. 현재 작업에서 새 제안을 요청하세요."
        if record.rule_version != FIELD_SPEC_REVISION:
            reason = "전체 개요 작성 규칙이 바뀌어 이 제안을 반영할 수 없습니다."
        elif changes := self._basis_changes(record.continuity_basis):
            reason = " ".join(item["reason"] for item in changes) + " 이 제안을 반영할 수 없습니다."
        elif record.decision_sha256 != self._decision_digest(record.edit.section):
            reason = "확정 결정이 바뀌어 이 제안을 반영할 수 없습니다."
        elif record.edit.basis_sha256 != _digest(self._text):
            reason = "임시 초안이 바뀌어 이 제안을 반영할 수 없습니다."
        else:
            return None
        return reason + " 현재 작업에서 새 제안을 요청하세요."

    def _activate_proposal(self, *, except_id: str | None = None) -> None:
        self._proposal = None
        if self._work_paused or self._history_state == "pending":
            return
        key = self._work_key()
        for index in range(len(self._proposal_history) - 1, -1, -1):
            record = self._proposal_history[index]
            if record.work_key != key or record.status != "pending":
                continue
            if record.id == except_id:
                return
            problem = self._proposal_problem(record)
            if problem is None and record.history_record_id in self._missing_history_records:
                return
            if problem is None:
                # Recovery resets runtime revision while retaining the exact
                # accepted draft. The original recorded digest remains authoritative.
                edit = replace(record.edit, basis_revision=self._revision)
                self._proposal = (edit, record.candidate)
                self._proposal_history[index] = replace(record, edit=edit)
            else:
                self._proposal_history[index] = replace(record, status="expired", candidate=None, reason=problem)
            return

    def _store_proposal(
        self, proposal: tuple[OutlineEdit, str] | None, *, history_record_id: str | None = None,
        continuity_basis: tuple[tuple[str, str | None], ...] = (), work_key: str | None = None,
    ) -> None:
        if proposal is None:
            self._activate_proposal()
            return
        key = work_key or self._work_key()
        self._proposal_history = [replace(record, status="superseded", candidate=None)
                                  if record.work_key == key and record.status == "pending" else record
                                  for record in self._proposal_history]
        edit, candidate = proposal
        self._proposal_history.append(OutlineProposalRecord(edit, key, "pending", candidate,
                                                            self._decision_digest(edit.section), FIELD_SPEC_REVISION,
                                                            history_record_id=history_record_id,
                                                            continuity_basis=continuity_basis))
        if key == self._work_key():
            self._proposal = proposal
        else:
            self._activate_proposal()

    def _mark_proposal(self, proposal_id: str, status: str, reason: str | None = None) -> None:
        self._proposal_history = [replace(record, status=status, candidate=None, reason=reason)
                                  if record.id == proposal_id else record for record in self._proposal_history]

    def _expire_proposals(self, *, except_id: str | None = None) -> None:
        self._proposal_history = [
            replace(record, status="expired", candidate=None, reason=problem)
            if record.status == "pending" and record.id != except_id and (problem := self._proposal_problem(record))
            else record for record in self._proposal_history
        ]
        self._activate_proposal(except_id=except_id)

    def _history_for_request(
        self, answer: str | None, action: dict[str, object] | None,
    ) -> tuple[tuple[dict[str, str], ...], tuple[dict[str, object], ...]]:
        action_id = str(action["proposal_id"]) if action and action.get("proposal_id") else None
        if action_id is not None and not any(
            record.id == action_id and record.history_record_id not in self._missing_history_records
            for record in self._proposal_history
        ):
            raise OutlineStale("선택한 이전 제안을 확인할 수 없습니다.")
        # Verified active proposals remain available for general discussion.
        # Historical ones require an exact comparison selection.
        records = (
            record for record in self._proposal_history
            if record.history_record_id not in self._missing_history_records
            and (not record.historical or record.id == action_id or answer is not None and record.id in answer)
        )
        proposals = tuple({"edit": asdict(record.edit), "status": record.status, "reason": record.reason,
                           "work_key": record.work_key, **({"historical": True} if record.historical else {})}
                          for record in records)
        dialogue = tuple(dict(entry) for entry in self._dialogue
                         if entry.get("history_record_id") not in self._missing_history_records)
        return dialogue, proposals

    def _evaluation_state(self) -> str:
        review = self._review
        evaluation = None if review is None else review.evaluation
        if review is not None and review.evaluation_failed:
            return "insufficient"
        if evaluation is None:
            return "missing"
        if (
            evaluation.outline_sha256 != _digest(self._text) or evaluation.preset != self._structure.preset
            or not evaluation_rule_current(evaluation, self._structure)
        ):
            return "stale"
        if review.evaluation_needs_refresh:
            return "stale"
        if set(evaluation_keys(self._structure)) != {item.section for item in evaluation.sections}:
            return "stale"
        for item in evaluation.sections:
            section = self._structure.section(item.section)
            if item.satisfied and (
                self._structure.structural_status(item.section) != "present" or section is None
                or not item.evidence or not substantive_evidence(section.text, item.evidence)
            ):
                return "stale"
        return "current"

    def view(self) -> OutlineView:
        """Return the authoritative snapshot, including during a pending evaluation or write."""
        with self._guard:
            self._check(self._revision, recovery_allowed=True)
            answers = tuple(OutlineAnswer(id_, text, id_ in self._applied) for id_, text in self._answers.items())
            review = self._review or OutlineReviewState()
            text, structure = self._text, self._structure
            if self._recovery is not None:
                text = self._recovery.draft_utf8.decode("utf-8")
                structure = inspect_outline(text)
                review = self._recovery.review or OutlineReviewState()
            evaluation = review.evaluation
            evaluation_state = "stale" if self._recovery is not None else self._evaluation_state()
            current = evaluation_state == "current" and self._recovery is None
            omitted = omitted_optional_scopes(review.todos, structure)
            status, counts = review_status(review.todos, structure, current=current, omitted=omitted)
            sections = section_states(review, structure, current=current, draft_sha256=_digest(text))
            if status in (OutlineWritingStatus.COMPLETE, OutlineWritingStatus.REQUIRED_MET) and any(
                item.actual_required_unmet for item in sections
            ):
                status = OutlineWritingStatus.IN_PROGRESS
            recommendation, rationale = (None, None) if self._recovery is not None else recommended_work(review, structure)
            feedback = self._feedback_for_current()
            discussion_notice, needs_recheck = self._discussion_notice()
            pending = self._pending_transitions.get(self._work_key())
            pending_notice = pending.admission_notice if pending is not None else None
            guidance = self._guidance
            if needs_recheck and guidance is not None and guidance is self._work_guidance.get(self._work_key()):
                guidance = None
            completion = self._current_auto_completion()
            return OutlineView(
                self._revision, text, self._original, self._conversion_original, structure,
                self._preview, self._recovery is None and self._may_preview(), self._writer is not None,
                status in (OutlineWritingStatus.COMPLETE, OutlineWritingStatus.REQUIRED_MET),
                guidance, projected_assessments(review, structure, current=current, draft_sha256=_digest(text)), answers, None,
                self._preset_suggestion, self._switch[0] if self._switch else None,
                self._proposal[0] if self._proposal else None,
                _EVALUATION_MESSAGE if self._evaluating else (
                    _WRITE_MESSAGE if self._writer is not None else
                    " ".join(dict.fromkeys(filter(None, (self._notice, pending_notice, discussion_notice)))) or None
                ),
                self._state_revision, _digest(text), status, evaluation_state,
                None if evaluation is None else evaluation.outline_sha256, counts,
                sections, review.todos,
                tuple((todo.id, todo_status(todo, structure, omitted=omitted)) for todo in review.todos),
                review.current_todo_id, recommendation, review.working_context,
                "conflict" if self._recovery is not None else (
                    "unavailable" if "recovery" in self._persistence_notices else "ready"
                ),
                None if self._recovery is None else self._recovery.draft_utf8.decode("utf-8"),
                not current and self._history_state != "pending" and not self._initial_evaluation_started
                and not self._evaluating and self._recovery is None and (
                    not self._structure.blank and self._structure.preset is not None
                ),
                tuple(self._persistence_notices.values()), review, self._restored_work, self._evaluating,
                tuple(self._proposal_history), feedback is not None and not self._work_paused,
                feedback, self._work_paused, review.review_recommendation, rationale, self._evaluation_attempt,
                self._active_feedback(),
                tuple(replace(ref, applied=ref.answer_id in self._applied) for ref in self._history_refs),
                self._discussion_restored and guidance is not None and not self._work_paused,
                self._retry_auto_todo(),
                self._work_key(), tuple(self._applied_review_projection(row) for row in self._applied_reviews.values()),
                pending_completion_work_key=None if completion is None else "todo:" + completion.todo_id,
            )

    def _applied_review_projection(self, row: AppliedReview) -> AppliedReview:
        reason = "수용 기록의 원래 실행을 확인하지 못했습니다."
        findings = []
        unresolved = set(row.unresolved)
        for finding in row.findings:
            if finding.record_id in self._missing_history_records:
                unresolved.add(finding.scope)
                continue
            accepted = tuple(link for link in finding.connections if link.record_id not in self._missing_history_records)
            missing = tuple(PendingConnection(link.scope, reason) for link in finding.connections if link not in accepted)
            if missing:
                unresolved.add(finding.scope)
                finding = replace(finding, connections=accepted, pending_connections=(*finding.pending_connections, *missing))
            findings.append(finding)
        qualified_revert = True
        if (row.id, row.record_id) in self._restored_reverted_reviews:
            verified = self._verified_reverted_history.get(row.record_id) if row.record_id is not None else None
            qualified_revert = verified is not None and verified.matches(row)
            if verified is not None and qualified_revert and row.reason != verified.assessment.reason:
                row = replace(row, reason=verified.assessment.reason)
        if tuple(findings) == row.findings and row.record_id not in self._missing_history_records and qualified_revert:
            return row
        if not qualified_revert and self._history_state == "pending":
            reason = "이전 변경 효과 검토 기록을 불러오는 중입니다."
        return replace(
            row, findings=tuple(findings), status="partial" if findings else "failed",
            unresolved=tuple(key for key in row.changes if key in unresolved), completed_todo_id=None, reason=reason,
            reverted_assessment=None,
        )

    def _frame(self) -> OutlineCheckpointFrame:
        return OutlineCheckpointFrame(
            self._work_id, self._original.encode("utf-8"), self._text.encode("utf-8"),
            self._saved_source_sha256, self._revision, self._state_revision, self._workflow,
            self._preview, None if self._conversion_original is None else self._conversion_original.encode("utf-8"),
            self._review, tuple(self._declined.values()), self._history_group_id,
            tuple(replace(ref, applied=ref.answer_id in self._applied) for ref in self._history_refs),
            tuple(self._proposal_history), None, self._work_paused, self._initial_evaluation_started,
            tuple(self._pending_feedback.values()), self._provider_work_id, self._reference_selections,
            tuple(self._continuations.values()), tuple(self._pending_transitions.values()),
            tuple(self._retries.values()),
            self._requested_drafts, tuple(self._applied_reviews.values()),
        )

    def _checkpoint(self, frame: OutlineCheckpointFrame | None = None) -> None:
        if self._persistence is None:
            return
        if frame is None:
            with self._guard:
                if self._recovery is not None or self._closed:
                    return
                frame = self._frame()
        try:
            notice = self._persistence.checkpoint(frame)
        except (ValueError, OSError, RuntimeError):
            notice = OutlinePersistenceNotice("checkpoint", "unavailable", "Outline work could not be stored.", True)
        with self._guard:
            if frame.state_revision == self._state_revision:
                if notice is None:
                    self._persistence_notices.pop("checkpoint", None)
                    if frame.draft_sha256 == frame.saved_source_sha256 and frame.review not in (
                        None, OutlineReviewState(), OutlineReviewState(evaluation_needs_refresh=True),
                    ):
                        self._persistence_notices.pop("saved_review", None)
                else:
                    if notice.area == "saved_review":
                        self._persistence_notices.pop("checkpoint", None)
                    self._persistence_notices[notice.area] = notice

    def _checkpoint_if_open(self) -> None:
        try:
            with self._commit_guard():
                self._checkpoint()
        except OutlineUnavailable:
            pass

    def persistence_notices(self) -> tuple[OutlinePersistenceNotice, ...]:
        with self._guard:
            return tuple(self._persistence_notices.values())

    def _next_answer_id(self) -> str:
        identities = (*self._answers, *(ref.answer_id for ref in self._history_refs if ref.answer_id),
                      *(entry.answer_id for entry in self._retries.values() if entry.answer_id))
        previous = max((int(id_[1:]) for id_ in identities if id_.startswith("a") and id_[1:].isdigit()), default=0)
        return f"a{previous + 1}"

    def reply_work_current(self, work_key: str) -> bool:
        """Check the current work or the exact completed work whose move is held."""
        with self._guard:
            if self._closed or self._work_paused or self._recovery is not None:
                return False
            completion = self._current_auto_completion()
            return self._work_key() == work_key or bool(
                completion is not None and work_key == "todo:" + completion.todo_id
            )

    async def guide_for_work(
        self, revision: int, state_revision: int, work_key: str, answer: str,
        *, inspection_scope: str | None = None,
    ) -> OutlineView:
        """Publish an author's reply under its current or held completed work."""
        with self._guard:
            self._check(revision, state_revision=state_revision)
            if not self.reply_work_current(work_key):
                raise OutlineStale("이 답변을 작성한 작업이 변경되었습니다.")
            held = self._current_auto_completion() if work_key != self._work_key() else None
            before = self._decision_digest(None) if held is not None else None
        if held is None:
            return await self.guide(revision, answer, state_revision=state_revision, inspection_scope=inspection_scope)
        with self._read(revision, state_revision=state_revision):
            routed = False
            try:
                directed = await self._guide(
                    revision, answer, state_revision=state_revision, inspection_scope=inspection_scope,
                    entered_work_override=work_key,
                )
                routed = directed is not None and directed.transition_work_key is not None
                if routed:
                    await self._continue_author_transition(revision, directed)
            finally:
                with self._guard:
                    if (not routed and self._auto_completion is held and not self._closed and not self._work_paused
                            and self._revision == revision and self._decision_digest(None) == before
                            and (self._review or OutlineReviewState()).current_todo_id is None):
                        self._auto_completion = replace(held, state_revision=self._state_revision)
        return self.view()

    async def guide(
        self, revision: int, answer: str | None = None, *, focus: str | None = None,
        state_revision: int | None = None, _reevaluate: bool = False,
        _action: dict[str, object] | None = None, inspection_scope: str | None = None,
    ) -> OutlineView:
        """Discuss one topic and evaluate an unchanged working draft."""
        with self._read(revision, state_revision=state_revision, evaluating=_reevaluate):
            before = self.view().required_remaining
            with self._commit_guard(), self._guard:
                review = self._review or OutlineReviewState()
                restored = False
                if not _reevaluate and _action is None and answer is None:
                    if focus is not None and focus != review.current_section:
                        self._select_scope_work(focus)
                        restored = self._return_to_work()
                        state_revision = self._state_revision
                    pending = self._pending_transitions.get(self._work_key())
                else:
                    pending = None
                latest_state = self._state_revision
            if pending is not None:
                directed = await self._resume_transition(revision, latest_state, pending)
            elif restored:
                self._checkpoint_if_open()
                return self.view()
            else:
                directed = await self._guide(revision, answer, focus=focus, state_revision=state_revision,
                                             reevaluate=_reevaluate, action=_action, inspection_scope=inspection_scope,
                                             track_completion=_reevaluate or answer is not None)
            if not _reevaluate:
                routed = directed is not None and directed.transition_work_key is not None
                if routed:
                    directed = await self._continue_author_transition(revision, directed)
                await self._maybe_complete(revision, before, requested=directed, track_completion=not routed)
        return self.view()

    @staticmethod
    def _guide_retry_operation(reevaluate: bool, action_kind: str | None, auto: bool) -> str:
        job = _retry_job.get()
        operation = None if job is None else job[1]
        if reevaluate:
            return "confirm-completion" if (
                action_kind == "confirm_completion" or operation == "confirm-completion"
            ) else "reevaluate"
        if auto:
            return "auto-guide"
        if operation == "propose" and action_kind is None:
            return operation
        return {"start": "start-todo", "discuss": "discuss", "applied": "follow-up",
                "continue_applied": "continue-applied-edit",
                "rejected": "follow-up"}.get(action_kind, "guide")

    async def _guide(
        self, revision: int, answer: str | None = None, *, focus: str | None = None,
        state_revision: int | None = None, reevaluate: bool = False,
        action: dict[str, object] | None = None, transition: OutlineTransition | None = None,
        inspection_scope: str | None = None, admission_notice: str | None = None,
        track_completion: bool = False, auto_guide: bool = False, original_answer_id: str | None = None,
        entered_work_override: str | None = None, routed_draft_proof: _RoutedDraftProof | None = None,
    ) -> _GuideDirection | None:
        """Run a Plot turn under the caller's existing operation lease."""
        if transition is not None:
            admission_notice = transition.admission_notice
        captured = None
        retry_id = None
        action_kind = action.get("kind") if action is not None else None
        directed = None
        evaluating_completion = None
        try:
            with self._commit_guard(), self._guard:
                self._check(revision, state_revision=state_revision)
                if reevaluate and track_completion:
                    evaluating_completion = self._current_auto_completion()
                required_before = self.view().required_remaining
                if focus is not None and not is_current_scope(focus, self._structure):
                    raise OutlineError("Choose a known outline target.")
                if answer is not None:
                    _validate_turn_input(answer)
                if self._structure.blank and self._structure.preset is None and not self._answers and answer is None:
                    return
                review = self._review or OutlineReviewState()
                if focus is not None:
                    review = navigate_work(review, self._structure, focus, review.recommended_todo_id,
                                           review.recommendation_reason)
                completion_work = self._active_auto_work(review) if track_completion or auto_guide else None
                if not reevaluate:
                    self._work_paused = False
                else:
                    self._initial_evaluation_started = True
                    self._evaluation_attempt += 1
                self._last_local_verified = False
                self._last_feedback_valid = False
                self._review = replace(review, evaluation_needs_refresh=True, evaluation_failed=False) if reevaluate else review
                if auto_guide:
                    self._proposal = None
                else:
                    self._activate_proposal()
                self._state_revision += 1
                entered_work = entered_work_override or self._work_key()
                answer_id = None if answer is None else (
                    (original_answer_id or self._next_answer_id()) if transition is None else transition.answer_id
                )
                related, proposals = self._history_for_request(answer, action)
                units = source_units(self._text, sentences=False)
                captured = self._state_revision
                selected_references, selection_notices = self._selected_reference_snapshots()
                if inspection_scope is not None and not is_current_scope(inspection_scope, self._structure):
                    inspection_scope = None
                # A replayed author turn has no captured pending-proposal
                # identity. Only a new author turn may withdraw that proposal.
                waiting_review = self._waiting_applied_review() if (
                    self._applied_review_enabled and transition is None and answer is not None and not reevaluate
                    and original_answer_id is None and action_kind not in ("applied", "rejected")
                ) else None
                waiting_draft = self._awaited_proposal(waiting_review)
                request = guide_request(
                    self._structure, self._text, related,
                    action["scope"] if action_kind == "continue_applied" else focus,
                    tuple({"preset": preset, "evidence": item.evidence} for preset, item in self._declined.items()),
                    answer=answer, answer_id=answer_id, review=self._review, units=units, reevaluate=reevaluate,
                    action=action, work_id=self._provider_work_id, proposal_history=proposals,
                    selected_references=selected_references, selection_notices=selection_notices,
                    continuation=None if reevaluate else self._prior_continuation(),
                    continuity_references=self._continuity_references(),
                    inspection_scope=inspection_scope, isolate_review=self._applied_review_enabled,
                    collect_requested_drafts=self._applied_review_enabled and transition is None
                    and action_kind not in ("applied", "rejected"),
                    waiting_draft_scope=None if waiting_draft is None else waiting_draft.edit.section,
                    waiting_draft_proposal_id=None if waiting_draft is None else waiting_draft.id,
                )
                if answer_id is not None and transition is None and original_answer_id is None:
                    self._answers[answer_id] = answer
                    self._dialogue.append({"role": "author", "id": answer_id, "text": answer,
                                           "work_key": entered_work})
                    if self._applied_review_enabled and waiting_review is None:
                        self._requested_drafts = ()
                    self._state_revision += 1
                self._notice = None
                retry_id = self._begin_retry(
                    self._guide_retry_operation(reevaluate, action_kind, auto_guide), references_observed=True,
                    retry_work=entered_work_override, text=answer, answer_id=transition.answer_id if transition is not None else answer_id,
                    focus=focus, inspection_scope=inspection_scope, action_kind=action_kind,
                    action_source=action.get("source") if action is not None and transition is None else None,
                    proposal_id=action.get("proposal_id") if action is not None else None,
                    todo_id=action.get("todo_id") if action is not None else None,
                    transition=transition is not None, track_completion=track_completion,
                )
                captured = self._state_revision
            if retry_id is not None:
                self._checkpoint_if_open()
            def admitted(record_id: str | None) -> None:
                nonlocal captured
                with self._guard:
                    self._check(revision, state_revision=captured)
                    if record_id is not None:
                        repeat_author = original_answer_id is not None and any(
                            ref.answer_id == original_answer_id for ref in self._history_refs
                        )
                        self._admit_history(
                            record_id, None if transition is not None or repeat_author else answer_id,
                            work_key="evaluation" if reevaluate else entered_work, repeat_author=repeat_author,
                        )
                        self._bind_retry(retry_id, record_id)
                    captured = self._state_revision
                    frame = self._frame()
                self._checkpoint(frame)

            async with self._receive(request, admitted=admitted) as result:
                with self._commit_guard(), self._guard:
                    self._check(revision, state_revision=captured)
                    reply, held, proposal, invalid = (result.response, frozenset(), None, {}) if reevaluate else (
                        self._admit_guide_result(result.response, request, units)
                    )
                    routing = None if reevaluate else reply["work_transition"]
                    routed_proof = None
                    if held and not request.payload.get("isolated_review"):
                        # A retained provider thread saw results that were withheld.
                        self._retire_provider()
                    if routing is None:
                        if entered_work_override is not None:
                            reply = {**reply, "focus": None}
                        routed_rows = () if transition is None else self._qualified_routed_drafts(transition, routed_draft_proof)
                        withdrawn = self._withdraw_awaited_proposal(waiting_review, reply, answer)
                        replacement = None
                        if (proposal is not None and waiting_draft is not None
                                and proposal[0].section == waiting_draft.edit.section):
                            replacement = (proposal[0].section, reply["proposal"]["author_evidence"])
                        self._record_guidance(
                            reply, focus, answer, full=reevaluate, action=action, proposal=proposal,
                            history_record_id=result.record_id, held=held, admission_notice=admission_notice,
                            invalid_effects=invalid, entered_work=entered_work,
                            basis_overflow=not reevaluate and bool(request.payload["continuity"]["unavailable_overflow"]),
                            waiting_replacement_scope=None if replacement is None else replacement[0],
                        )
                        if not reevaluate:
                            self._pending_transitions.pop(entered_work, None)
                        accepted_work = self._guide_work_key(entered_work)
                        if self._applied_review_enabled and answer is not None and answer_id is not None and transition is None:
                            still_waiting = waiting_review is not None and self._awaited_proposal(waiting_review) is not None
                            if withdrawn or proposal is not None or not still_waiting:
                                self._confirm_requested_drafts(
                                    reply, accepted_work, answer_id, answer, result.record_id,
                                    proposal_id=None if proposal is None else proposal[0].id, replacement=replacement,
                                )
                            if waiting_review is not None and not withdrawn:
                                active = self._awaited_proposal(waiting_review)
                                if active is not None and active.id != waiting_review.awaited_proposal_id:
                                    self._applied_reviews[waiting_review.proposal_id] = replace(
                                        waiting_review, awaited_proposal_id=active.id,
                                    )
                        if routed_rows and proposal is not None and routed_draft_proof is not None:
                            self._bind_routed_drafts(routed_draft_proof, routed_rows, proposal[0].id, result.record_id)
                        if result.record_id is not None:
                            self._history_refs = [
                                replace(ref, plot_accepted=True,
                                        work_key="evaluation" if reevaluate else accepted_work,
                                        output_work_key=self._guidance.work_key if self._guidance else None)
                                if ref.record_id == result.record_id else ref
                                for ref in self._history_refs
                            ]
                        result.displayed = self._guidance
                        result.displayed_work_key = accepted_work
                        if (not reevaluate and entered_work.startswith("todo:") and accepted_work == entered_work
                                and self._guidance is not None and self._guidance.response_metadata is not None):
                            if self._auto_guide_retry == (revision, entered_work[5:]):
                                self._auto_guide_retry = None
                            if not held and not request.payload["continuity"]["unavailable_overflow"]:
                                self._retire_first_guide_retries(revision, entered_work, active_id=retry_id)
                    else:
                        self._record_routing_facts(reply, answer)
                        if self._applied_review_enabled and transition is None and answer is not None and answer_id is not None:
                            offered = self._verified_draft_rows(reply, answer)
                            if offered:
                                routed_proof = _RoutedDraftProof(
                                    routing["work_key"], answer_id, result.record_id, offered,
                                )
                        if held:
                            self._notice = held_results_notice(held)
                    self._state_revision += 1
                    if routing is None and (not reevaluate or self._evaluation_state() == "current"):
                        self._record_auto_completion(completion_work, advance=track_completion)
                    if evaluating_completion is not None:
                        self._refresh_auto_evaluation(evaluating_completion)
                    if not reevaluate:
                        directed = _GuideDirection(
                            reply["evaluation_request"]["kind"], self._state_revision,
                            None if routing is None else routing["work_key"], answer_id,
                            self._last_local_verified and required_before == 1
                            and self.view().required_remaining == 0,
                            None if routing is None else routing["continuation_input"],
                            held_results_notice(held) if routing is not None and held else admission_notice,
                            routed_proof,
                        )
        except OutlineStale:
            raise
        except OutlineSelectionUnavailable as error:
            self._record_evaluation_failure(
                revision, captured, str(error), action=action, selection_unavailable=True,
                admission_notice=admission_notice if reevaluate else None, evaluating_completion=evaluating_completion,
            )
            raise
        except OutlineUnavailable as error:
            if not reevaluate or isinstance(error.__cause__, AdvisoryResponseTimeout):
                self._record_evaluation_failure(revision, captured, str(error), action=action,
                                                admission_notice=admission_notice if reevaluate else None,
                                                evaluating_completion=evaluating_completion)
                raise
            message = f"{error} {_MANUAL_REVIEW_MESSAGE}"
            self._record_evaluation_failure(revision, captured, message, action=action,
                                            admission_notice=admission_notice if reevaluate else None,
                                            evaluating_completion=evaluating_completion)
            raise OutlineUnavailable(message) from error
        except ValueError as error:
            if captured is None:
                raise
            message = f"{error} {_MANUAL_REVIEW_MESSAGE}" if reevaluate else str(error)
            self._record_evaluation_failure(revision, captured, message, action=action,
                                            admission_notice=admission_notice if reevaluate else None,
                                            evaluating_completion=evaluating_completion)
            raise _outline_rejection(error, message) from None
        finally:
            error = exception()
            with self._guard:
                previous_revision = self._state_revision
                incomplete = error is None and (
                    reevaluate and self._evaluation_state() != "current"
                    or action_kind in ("applied", "rejected") and not self._last_feedback_valid
                    or action_kind == "continue_applied" and (
                        self._proposal is None or self._proposal[0].section != action["scope"]
                    )
                )
                self._finish_retry(retry_id, error, incomplete=incomplete)
                if directed is not None and directed.state_revision == previous_revision:
                    directed = replace(directed, state_revision=self._state_revision)
            self._checkpoint_if_open()
        return directed

    async def reevaluate(self, revision: int, state_revision: int) -> OutlineView:
        return await self.guide(revision, state_revision=state_revision, _reevaluate=True)

    def _find_open_todo(self, review: OutlineReviewState, todo_id: str) -> OutlineTodo | None:
        todo = next((item for item in review.todos if item.id == todo_id), None)
        omitted = omitted_optional_scopes(review.todos, self._structure)
        if todo is None or todo_status(todo, self._structure, omitted=omitted) is not OutlineTodoStatus.OPEN:
            return None
        return todo

    def _require_open_todo(self, todo_id: str) -> OutlineTodo:
        todo = self._find_open_todo(self._review or OutlineReviewState(), todo_id)
        if todo is None:
            raise OutlineError("Choose an open outline TODO.")
        return todo

    def _select_todo_work(self, todo_id: str) -> str:
        todo = self._require_open_todo(todo_id)
        review = self._review or OutlineReviewState()
        if todo_id != review.current_todo_id:
            self._discard_retries()
        self._review = replace(review, current_todo_id=todo_id, recommended_todo_id=todo_id, current_section=todo.scope,
                               recommendation_reason=review.recommendation_reason if todo_id == review.recommended_todo_id else None)
        if self._auto_guide_retry != (self._revision, todo_id):
            self._auto_guide_retry = None
        self._state_revision += 1
        self._work_paused = False
        return todo.scope

    def _select_scope_work(self, scope: str) -> str:
        review = self._review or OutlineReviewState()
        omitted = omitted_optional_scopes(review.todos, self._structure)
        if not is_current_scope(scope, self._structure) or self._structure.is_deferred(scope) or scope_is_omitted(scope, omitted):
            raise OutlineError("현재 작성할 수 있는 개요 대상을 선택하세요.")
        if self._work_key() != "scope:" + scope:
            self._discard_retries()
        self._review = replace(review, current_todo_id=None, current_section=scope)
        self._auto_guide_retry = None
        self._state_revision += 1
        self._work_paused = False
        return scope

    async def _continue_author_transition(self, revision: int, directed: _GuideDirection) -> _GuideDirection | None:
        work_key = directed.transition_work_key
        assert work_key is not None and directed.answer_id is not None
        kind, _, identity = work_key.partition(":")
        with self._commit_guard(), self._guard:
            self._check(revision, state_revision=directed.state_revision)
            if kind == "todo":
                self._select_todo_work(identity)
            else:
                self._select_scope_work(identity)
            visited = self._return_to_work()
            for entry in self._dialogue:
                if entry.get("id") == directed.answer_id:
                    entry["work_key"] = work_key
            self._history_refs = [
                replace(ref, work_key=work_key) if ref.answer_id == directed.answer_id else ref for ref in self._history_refs
            ]
            pending = self._pending_transitions.get(work_key)
            should_continue = directed.transition_input is not None or not visited and pending is None
            if should_continue:
                span = None
                if directed.transition_input is not None:
                    author = self._answers[directed.answer_id]
                    first = author.index(directed.transition_input)
                    span = (first, first + len(directed.transition_input))
                pending = OutlineTransition(work_key, directed.answer_id, span,
                                            directed.evaluation_kind, directed.resolved_last_required,
                                            directed.admission_notice)
                self._pending_transitions[work_key] = pending
            self._notice = " ".join(filter(None, (
                "작업을 전환했습니다.", None if should_continue else directed.admission_notice,
            )))
            selected_state = self._state_revision
        self._checkpoint_if_open()
        if not should_continue or pending is None:
            return replace(directed, state_revision=selected_state, transition_work_key=None)
        return await self._resume_transition(
            revision, selected_state, pending, routed_draft_proof=directed.routed_draft_proof,
        )

    async def _resume_transition(
        self, revision: int, state_revision: int, pending: OutlineTransition, *,
        routed_draft_proof: _RoutedDraftProof | None = None,
    ) -> _GuideDirection | None:
        with self._commit_guard(), self._guard:
            self._check(revision, state_revision=state_revision)
            kind, _, identity = pending.work_key.partition(":")
            assert pending.work_key == self._work_key()
            review = self._review or OutlineReviewState()
            focus = review.current_section
            answer = None
            action = {"kind": "start", "source": "author_transition", "work_key": pending.work_key,
                      "transition_answer_id": pending.answer_id, "todo_id" if kind == "todo" else "scope": identity}
            if pending.continuation_range is not None:
                answer = self._answers.get(pending.answer_id)
                first, last = pending.continuation_range
                if answer is None or last > len(answer):
                    self._notice = "전환에 함께 보낸 발언을 기록에서 확인할 수 없습니다. 논의 주제를 다시 보내 주세요."
                    return None
                action["continuation_excerpt"] = answer[first:last]
        continued = await self._guide(revision, answer, focus=focus, state_revision=state_revision,
                                      action=action, transition=pending, routed_draft_proof=routed_draft_proof)
        if continued is None:
            return None
        return replace(continued, evaluation_kind=pending.evaluation_kind,
                       resolved_last_required=pending.resolved_last_required or continued.resolved_last_required)

    async def start_todo(self, revision: int, state_revision: int, todo_id: str) -> OutlineView:
        with self._read(revision, state_revision=state_revision):
            before = self.view().required_remaining
            with self._guard:
                focus = self._select_todo_work(todo_id)
                visited = self._return_to_work()
                pending = self._pending_transitions.get(self._work_key())
                selected_state = self._state_revision
            self._checkpoint()
            if pending is not None:
                directed = await self._resume_transition(revision, selected_state, pending)
            elif visited:
                return self.view()
            else:
                directed = await self._guide(revision, focus=focus, state_revision=selected_state,
                                             action={"kind": "start", "todo_id": todo_id})
            await self._maybe_complete(revision, before, requested=directed)
        return self.view()

    def _active_auto_work(self, review: OutlineReviewState) -> OutlineTodo | None:
        if not self._auto_continue or self._work_paused or review.current_todo_id is None:
            return None
        return self._find_open_todo(review, review.current_todo_id)

    def _record_auto_completion(self, work: OutlineTodo | None, *, advance: bool = True) -> None:
        if work is None or self._work_paused:
            return
        review = self._review or OutlineReviewState()
        if review.current_todo_id not in (None, work.id) or review.current_section not in (None, work.scope):
            return
        completed = next((todo for todo in review.todos if todo.id == work.id), None)
        omitted = omitted_optional_scopes(review.todos, self._structure)
        if completed is not None and todo_status(completed, self._structure, omitted=omitted) is OutlineTodoStatus.COMPLETED:
            self._review = replace(review, current_todo_id=None, current_section=None)
            if advance:
                self._auto_completion = _AutoCompletion(work.id, self._revision, self._state_revision)

    def _current_auto_completion(self) -> _AutoCompletion | None:
        pending = self._auto_completion
        if pending is None or self._work_paused or self._closed or self._recovery is not None:
            return None
        if (pending.revision, pending.state_revision) != (self._revision, self._state_revision):
            return None
        return pending

    def _refresh_auto_evaluation(self, pending: _AutoCompletion) -> None:
        if self._auto_completion is pending:
            self._auto_completion = replace(
                pending, state_revision=self._state_revision, waiting_for_evaluation=self._evaluation_state() != "current",
            )

    def _retry_auto_todo(self) -> str | None:
        if self._work_paused or self._review is None or self._recovery is not None:
            return None
        current = self._review.current_todo_id
        if current is not None and self._auto_guide_retry == (self._revision, current):
            return current
        return None

    def begin_auto_continuation(self, *, protected_work_key: str | None = None) -> tuple[int, int, str] | None:
        """Consume an exact completion and return the admitted next guide, if needed."""
        with self._guard:
            pending = self._current_auto_completion()
            if (pending is None or pending.waiting_for_evaluation or self._reader is not None
                    or protected_work_key == "todo:" + pending.todo_id):
                return None
            self._auto_completion = None
            review = self._review or OutlineReviewState()
            completed = next((todo for todo in review.todos if todo.id == pending.todo_id), None)
            omitted = omitted_optional_scopes(review.todos, self._structure)
            if (review.current_todo_id is not None or completed is None
                    or todo_status(completed, self._structure, omitted=omitted) is not OutlineTodoStatus.COMPLETED):
                return None
            todo_id, _ = recommended_work(review, self._structure)
            if todo_id is None:
                return None
            self._select_todo_work(todo_id)
            notice = self._notice
            self._return_to_work()
            self._notice = notice
            key = self._work_key()
            prior = self._prior_continuation()
            continuation = self._continuations.get(key)
            latest = next((ref for ref in reversed(self._history_refs)
                           if ref.work_key == key and ref.historical_scope is None), None)
            needs_retry = key in self._pending_transitions or (
                latest is not None and latest.answer_id is None and not latest.plot_accepted
            )
            needs_guide = (
                self._guidance is None or self._guidance.response_metadata is None or prior is None or bool(prior["changes"])
                or continuation is None or continuation.todo_basis_sha256 is None
                or continuation.todo_basis_sha256 != self._todo_basis(key, review)
            )
            if needs_guide:
                self._guidance = None
                self._discussion_restored = False
                self._proposal = None
            self._auto_guide_retry = (self._revision, todo_id) if needs_retry or needs_guide else None
            command = None if needs_retry or not needs_guide else (self._revision, self._state_revision, todo_id)
        self._checkpoint()
        return command

    def cancel_auto_continuation(self) -> None:
        """Discard unclaimed future work without discarding a selected task's retry."""
        with self._guard:
            self._auto_completion = None

    def fence_auto_guide(self, revision: int, state_revision: int, *, next_todo_id: str | None = None) -> int:
        """End a running guide's publication rights before cancellation or task selection."""
        with self._guard:
            self._check(revision, state_revision=state_revision, writable=next_todo_id is not None)
            if next_todo_id is not None:
                self._require_open_todo(next_todo_id)
                self._auto_guide_retry = None
            self._state_revision += 1
            return self._state_revision

    async def guide_auto_todo(self, revision: int, state_revision: int, todo_id: str, *, retry: bool = False) -> OutlineView:
        """Use the ordinary start GUIDE only for the selected automatic task."""
        with self._read(revision, state_revision=state_revision):
            with self._guard:
                if self._retry_auto_todo() != todo_id:
                    raise OutlineStale("다시 안내할 현재 작업이 변경되었습니다.")
                pending = self._pending_transitions.get(self._work_key()) if retry else None
                todo = self._require_open_todo(todo_id)
                before = self.view().required_remaining
            if pending is None:
                directed = await self._guide(
                    revision, focus=todo.scope, state_revision=state_revision,
                    action={"kind": "start", "todo_id": todo_id}, auto_guide=True,
                )
            else:
                directed = await self._resume_transition(revision, state_revision, pending)
                with self._guard:
                    if directed is not None and self._state_revision == directed.state_revision:
                        self._record_auto_completion(todo, advance=False)
            await self._maybe_complete(revision, before, requested=directed)
        return self.view()

    async def discuss(
        self, revision: int, state_revision: int, topic: str | None = None, proposal_id: str | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, state_revision=state_revision)
            if proposal_id is not None and not any(record.id == proposal_id for record in self._proposal_history):
                raise OutlineStale("확인 가능한 개요 제안을 선택하세요.")
        return await self.guide(revision, topic, state_revision=state_revision,
                                _action={"kind": "discuss", "proposal_id": proposal_id})

    def finish_work(self, revision: int, state_revision: int) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            self._work_paused = True
            self._discard_retries()
            self.cancel_auto_continuation()
            self._proposal = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    async def resume_work(self, revision: int, state_revision: int) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            self._work_paused = False
            self._return_to_work()
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    async def confirm_completion(self, revision: int, state_revision: int) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if self._evaluation_state() == "current":
                return self.view()
        return await self.reevaluate(revision, state_revision)

    def decide_idea(self, revision: int, state_revision: int, idea_id: str, action: str, reason: str | None = None) -> OutlineView:
        """Apply an explicit writer action without a model inferring consent."""
        states = {"focus": "focused", "confirm": "confirmed", "reject": "rejected", "defer": "deferred", "reopen": "pending"}
        if action not in states:
            raise OutlineError("Unknown idea decision.")
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            review = self._review or OutlineReviewState()
            idea = next((item for item in review.working_context.ideas if item.id == idea_id), None)
            if idea is None:
                raise OutlineError("Choose an available idea.")
            if reason is not None:
                _validate_turn_input(reason)
            new_status = states[action]
            changed = replace(idea, status=new_status, reason=reason or idea.reason,
                              author_evidence=f"{action}: {idea.id}" + (f" — {reason}" if reason else ""),
                              history=(*idea.history, OutlineIdeaVersion(idea.text, idea.status, idea.reason, idea.author_evidence)))
            context = replace(review.working_context, ideas=tuple(changed if item.id == idea_id else item for item in review.working_context.ideas))
            records, context, material = invalidate_context_reviews(review.scope_reviews, review.working_context, context)
            self._review = replace(review, working_context=context, evaluation_needs_refresh=review.evaluation_needs_refresh or material,
                                   scope_reviews=records)
            self._state_revision += 1
            self._expire_proposals()
        self._checkpoint()
        return self.view()

    async def follow_up(self, revision: int, state_revision: int, *, proposal_id: str | None = None) -> OutlineView:
        with self._read(revision, state_revision=state_revision):
            with self._commit_guard(), self._guard:
                feedback = self._feedback_for_current() if proposal_id is None else next(
                    (item for item in self._active_feedback() if item.proposal_id == proposal_id), None)
                if feedback is None or self._work_paused:
                    raise OutlineError("현재 작업에 다시 검토할 피드백이 없습니다.")
                self._require_proposal_history(feedback.proposal_id)
                if proposal_id is not None:
                    self._select_feedback_work(feedback)
                self._pending_feedback[feedback.proposal_id] = replace(feedback, state="pending")
                self._state_revision += 1
                captured = self._state_revision
                current_focus = self._review.current_section if self._review is not None else None
            self._checkpoint_if_open()
            try:
                await self._guide(revision, focus=current_focus or feedback.scope, state_revision=captured,
                                  action={"kind": feedback.action, "proposal_id": feedback.proposal_id,
                                          "reason": feedback.reason, "todo_id": feedback.todo_id,
                                          "required_scopes": self._feedback_scopes(feedback)})
            except BaseException:
                try:
                    with self._commit_guard(), self._guard:
                        if feedback.proposal_id in self._pending_feedback:
                            self._pending_feedback[feedback.proposal_id] = replace(feedback, state="failed")
                            self._state_revision += 1
                except OutlineUnavailable:
                    pass
                self._checkpoint_if_open()
                raise
            with self._commit_guard(), self._guard:
                self._check(revision)
                if feedback.proposal_id in self._pending_feedback:
                    if self._last_feedback_valid:
                        del self._pending_feedback[feedback.proposal_id]
                    else:
                        self._pending_feedback[feedback.proposal_id] = replace(feedback, state="failed")
                        self._notice = "현재 작업에 적용할 검토 결과를 확인하지 못했습니다. 검토를 다시 요청할 수 있습니다."
                        if feedback.action == "applied" and feedback.required_before == 1:
                            self._notice += " " + _MANUAL_REVIEW_MESSAGE
                    self._state_revision += 1
            self._checkpoint_if_open()
            if feedback.action == "applied":
                await self._maybe_complete(revision, feedback.required_before)
        return self.view()


    def _verified_draft_rows(
        self, reply: dict[str, object], answer: str, *, replacement: tuple[str, str] | None = None,
    ) -> tuple[tuple[str, str, str, str], ...]:
        choices = {}
        rows = [(row["scope"], row["author_evidence"]) for row in reply.get("requested_drafts", [])]
        if replacement is not None:
            rows.insert(0, replacement)
        for scope, quote in rows:
            if scope not in choices and is_current_scope(scope, self._structure) and valid_current_author_quote(quote, answer):
                choices[scope] = (scope, quote, scope_version(self._structure, scope), self._decision_digest(scope))
        return tuple(choices.values())[:MAX_DRAFT_REQUESTS]

    def _confirm_requested_drafts(
        self, reply: dict[str, object], work_key: str, answer_id: str, answer: str, record_id: str | None,
        *, proposal_id: str | None, replacement: tuple[str, str] | None = None,
    ) -> None:
        latest = next((entry.get("id") for entry in reversed(self._dialogue) if entry["role"] == "author"), None)
        if latest != answer_id:
            return
        if record_id is not None and not any(
            ref.record_id == record_id and ref.answer_id == answer_id for ref in self._history_refs
        ):
            self._requested_drafts = ()
            return
        self._bind_requested_drafts(
            work_key, answer_id, record_id, self._verified_draft_rows(reply, answer, replacement=replacement),
            proposal_id=proposal_id, proposal_record_id=record_id,
        )

    def _qualified_routed_drafts(
        self, transition: OutlineTransition, proof: _RoutedDraftProof | None,
    ) -> tuple[tuple[str, str, str, str], ...]:
        if proof is None or (proof.answer_id, proof.work_key) != (transition.answer_id, transition.work_key):
            return ()
        author = self._answers.get(proof.answer_id)
        latest = next((entry for entry in reversed(self._dialogue) if entry["role"] == "author"), {})
        if (latest.get("id"), latest.get("work_key")) != (proof.answer_id, proof.work_key):
            return ()
        if proof.record_id is not None and (
            proof.record_id in self._missing_history_records or not any(
                ref.record_id == proof.record_id and ref.answer_id == proof.answer_id and ref.work_key == proof.work_key
                for ref in self._history_refs
            )
        ):
            return ()
        return tuple(
            (scope, quote, version, decision) for scope, quote, version, decision in proof.rows
            if is_current_scope(scope, self._structure) and valid_current_author_quote(quote, author)
            and version == scope_version(self._structure, scope) and decision == self._decision_digest(scope)
        )

    def _bind_routed_drafts(
        self, proof: _RoutedDraftProof, rows: tuple[tuple[str, str, str, str], ...],
        proposal_id: str, record_id: str | None,
    ) -> None:
        if (proof.record_id is None) != (record_id is None):
            return
        if record_id is not None and not any(
            ref.record_id == record_id and ref.answer_id is None and ref.work_key == proof.work_key
            for ref in self._history_refs
        ):
            return
        self._bind_requested_drafts(
            proof.work_key, proof.answer_id, proof.record_id, rows, proposal_id=proposal_id,
            proposal_record_id=record_id, routed_record_id=record_id,
        )

    def _bind_requested_drafts(
        self, work_key: str, answer_id: str, record_id: str | None,
        rows: tuple[tuple[str, str, str, str], ...], *, proposal_id: str | None,
        proposal_record_id: str | None, routed_record_id: str | None = None,
    ) -> None:
        # Independently admitted proposals are the anchor for exact author
        # excerpts, including the normal Guide's routed proposal response.
        proposal = next((row for row in reversed(self._proposal_history)
                         if row.id == proposal_id and row.status == "pending" and row.work_key == work_key
                         and row.history_record_id == proposal_record_id), None)
        self._requested_drafts = ()
        if proposal is not None and proposal.edit.section in {scope for scope, _, _, _ in rows}:
            self._requested_drafts = tuple(
                RequestedDraft(work_key, scope, answer_id, quote, scope_version(self._structure, scope),
                               self._decision_digest(scope), proposal.id, record_id, routed_record_id)
                for scope, quote, version, _ in rows if version == scope_version(self._structure, scope)
            )

    def _reserve_applied_review(
        self, proposal_id: str, work_key: str, sources: tuple[AppliedSource, ...], *, originally_open_todo: bool,
        prior: AppliedReview | None, merged: tuple[AppliedSource, ...] | None,
    ) -> None:
        application = AppliedApplication(
            proposal_id, self._revision, _digest(self._text), tuple(source.scope for source in sources),
            tuple(map(bounded_applied_source, sources)),
        )
        if prior is not None:
            if merged is None:
                self._applied_reviews[prior.proposal_id] = replace(
                    prior, status="interrupted", reason="이전 검토 대기의 대상 또는 근거가 바뀌었습니다.",
                )
                prior = None
            else:
                del self._applied_reviews[prior.proposal_id]
        net_sources = sources if merged is None else merged
        scopes = tuple(source.scope for source in net_sources)
        applications = (*(() if prior is None else prior.applications), application)
        counts = {scope: sum(scope in member.changes for member in applications) for scope in scopes}
        reverted = tuple(
            source.scope for source in net_sources if counts[source.scope] > 1 and source.before == source.after
        )
        reservation = AppliedReview(
            prior.id if prior is not None else uuid4().hex,
            proposal_id, work_key, self._revision, application.draft_sha256, scopes,
            unresolved=tuple(scope for scope in scopes if scope not in reverted), change_sources=net_sources,
            originally_open_todo=originally_open_todo or (prior is not None and prior.originally_open_todo),
            applications=applications, reverted_scopes=reverted,
        )
        self._applied_reviews[proposal_id] = reservation
        if len(self._applied_reviews) > MAX_APPLIED_REVIEWS:
            del self._applied_reviews[next(iter(self._applied_reviews))]
        proposal = next(row for row in self._proposal_history if row.id == proposal_id)
        continuation = self._continuations.get(work_key)
        if (continuation is not None and continuation.question_kind == "proposal_guide"
                and continuation.history_record_id == proposal.history_record_id):
            self._continuations[work_key] = replace(continuation, question_kind=None)
            previous_guidance = self._work_guidance.get(work_key)
            if previous_guidance is not None:
                self._work_guidance[work_key] = replace(previous_guidance, question=None)
                if self._guidance is previous_guidance:
                    self._guidance = self._work_guidance[work_key]

    def _current_applied_review(self, proposal_id: str | None) -> AppliedReview | None:
        row = self._applied_reviews.get(proposal_id) if proposal_id is not None else None
        if (row is None or row.draft_revision != self._revision or row.draft_sha256 != _digest(self._text)
                or not self.reply_work_current(row.work_key)
                or row.status == "queued" and row.work_key != self._work_key()
                or row.decision_version is not None and row.decision_version != self._decision_digest(None)):
            return None
        return row

    def _next_applied_draft(self, proposal_id: str | None) -> RequestedDraft | None:
        applied = self._current_applied_review(proposal_id)
        if applied is None or applied.status == "interrupted":
            return None
        anchor_changes = applied.applications[-1].changes if applied.applications else applied.changes
        first_scope = next((index for index, row in enumerate(self._requested_drafts)
                            if row.work_key == applied.work_key and row.proposal_id == applied.proposal_id
                            and row.scope in anchor_changes
                            and row.authority_record_id not in self._missing_history_records
                            and row.routed_record_id not in self._missing_history_records
                            and (row.authority_record_id is not None or not self._restored_work)), None)
        if first_scope is None:
            return None
        omitted = omitted_optional_scopes((self._review or OutlineReviewState()).todos, self._structure)
        for row in self._requested_drafts[first_scope + 1:]:
            if (row.work_key == applied.work_key and row.proposal_id == applied.proposal_id
                    and row.authority_record_id not in self._missing_history_records
                    and row.routed_record_id not in self._missing_history_records and row.scope not in anchor_changes
                    and is_current_scope(row.scope, self._structure) and not self._structure.is_deferred(row.scope)
                    and not scope_is_omitted(row.scope, omitted)
                    and row.scope_version == scope_version(self._structure, row.scope)
                    and row.decision_version == self._decision_digest(row.scope)
                    and valid_current_author_quote(row.quote, self._answers.get(row.answer_id))):
                return row
        return None

    def _awaited_proposal(self, review: AppliedReview | None) -> OutlineProposalRecord | None:
        if review is None or review.status != "queued" or review.awaited_scope is None or self._proposal is None:
            return None
        proposal = next((row for row in reversed(self._proposal_history)
                         if row.id == self._proposal[0].id and row.work_key == review.work_key), None)
        if (proposal is None or proposal.status != "pending" or proposal.edit.section != review.awaited_scope
                or proposal.history_record_id in self._missing_history_records
                or self._proposal_problem(proposal) is not None):
            return None
        if proposal.id == review.awaited_proposal_id or any(
            row.scope == review.awaited_scope and row.proposal_id == proposal.id and row.work_key == review.work_key
            and row.authority_record_id not in self._missing_history_records
            and row.routed_record_id not in self._missing_history_records
            and row.scope_version == scope_version(self._structure, row.scope)
            and row.decision_version == self._decision_digest(row.scope)
            and valid_current_author_quote(row.quote, self._answers.get(row.answer_id))
            for row in self._requested_drafts
        ):
            return proposal
        return None

    def _waiting_applied_review(self) -> AppliedReview | None:
        return next((row for row in reversed(self._applied_reviews.values())
                     if self._current_applied_review(row.proposal_id) is row and self._awaited_proposal(row) is not None),
                    None)

    def _withdraw_awaited_proposal(
        self, review: AppliedReview | None, reply: dict[str, object], answer: str | None,
    ) -> bool:
        withdrawal = reply.get("withdraw_draft_request")
        if (review is None or withdrawal is None or withdrawal["scope"] != review.awaited_scope
                or not valid_current_author_quote(withdrawal["author_evidence"], answer)):
            return False
        proposal = self._awaited_proposal(review)
        if proposal is None:
            return False
        self._mark_proposal(proposal.id, "rejected", "작가가 이 문안 요청을 철회했습니다.")
        self._applied_reviews[review.proposal_id] = replace(review, awaited_scope=None, awaited_proposal_id=None)
        self._requested_drafts = ()
        return True

    def applied_review_waiting_for_proposal(self, proposal_id: str) -> str | None:
        """Return the exact eligible pending proposal's scope for this queued review."""
        with self._guard:
            proposal = self._awaited_proposal(self._current_applied_review(proposal_id))
            return proposal.edit.section if proposal is not None else None

    def applied_continuation_available(self, revision: int, state_revision: int, proposal_id: str) -> bool:
        with self._guard:
            self._check(revision, state_revision=state_revision)
            review = self._current_applied_review(proposal_id)
            return (review is not None and review.continuation_state == "ready"
                    and self._next_applied_draft(proposal_id) is not None)

    async def continue_applied_edit(self, revision: int, state_revision: int, proposal_id: str) -> OutlineView:
        """Follow a verified earlier draft request without adding another author turn."""
        with self._read(revision, state_revision=state_revision):
            with self._guard:
                review = self._current_applied_review(proposal_id)
                remaining = self._next_applied_draft(proposal_id)
                retry = _retry_source.get()
                eligible = "failed" if retry is not None and retry[0] is self else "ready"
                if review is None or remaining is None or review.continuation_state != eligible:
                    raise OutlineStale("이미 작성했거나 현재 근거로 확인할 수 있는 다음 문안이 없습니다.")
                self._applied_reviews[proposal_id] = replace(review, continuation_state="running")
                action = {
                    "kind": "continue_applied", "scope": remaining.scope, "proposal_id": proposal_id,
                    "source_answer_id": remaining.answer_id, "author_evidence": remaining.quote,
                }
            try:
                await self._guide(revision, state_revision=state_revision, action=action)
            finally:
                with self._guard:
                    applied = self._applied_reviews[proposal_id]
                    accepted = exception() is None and self._proposal is not None and self._proposal[0].section == remaining.scope
                    if accepted:
                        start = self._requested_drafts.index(remaining)
                        self._requested_drafts = tuple(
                            replace(row, proposal_id=self._proposal[0].id) for row in self._requested_drafts[start:]
                        )
                    self._applied_reviews[proposal_id] = replace(
                        applied, continuation_state="complete" if accepted else "failed",
                        awaited_scope=remaining.scope if accepted else None,
                        awaited_proposal_id=self._proposal[0].id if accepted else None,
                    )
                self._checkpoint_if_open()
        return self.view()

    def cancel_queued_applied_review(self, proposal_id: str, *, expired: bool = False) -> None:
        """Cancel a dormant reservation without altering an unrelated creative lease."""
        with self._guard:
            row = self._applied_reviews.get(proposal_id)
            if row is None or row.status != "queued":
                return
            reason = (
                "현재 초안이나 작업이 바뀌어 이전 변경 효과 검토 대기를 종료했습니다." if expired
                else "작가의 다음 요청에 따라 대기 중인 검토를 중단했습니다."
            )
            self._applied_reviews[proposal_id] = replace(row, status="interrupted", reason=reason)
        self._checkpoint_if_open()

    def fence_applied_review(self, revision: int, state_revision: int, proposal_id: str) -> int | None:
        """Order a writer submission against the applied review's publication boundary."""
        with self._commit_guard(), self._guard:
            self._check(revision)
            if type(state_revision) is not int or state_revision > self._state_revision:
                raise OutlineStale("검토 상태를 다시 열어 주세요.")
            row = self._current_applied_review(proposal_id)
            if row is None:
                raise OutlineStale("이 검토의 원래 작업이나 초안이 변경되었습니다.")
            if row.status not in ("queued", "running"):
                return None
            self._applied_reviews[proposal_id] = replace(
                row, status="interrupted", reason="작가 발언을 보내기 위해 변경 효과 검토를 중단했습니다.",
            )
            self._state_revision += 1
            fenced = self._state_revision
        self._checkpoint_if_open()
        return fenced

    async def review_applied_edit(
        self, revision: int, state_revision: int, proposal_id: str, *, force: bool = False,
    ) -> OutlineView:
        """Review an applied edit on its own immutable evidence and provider turn."""
        with self._read(revision, state_revision=state_revision):
            retry_id = None
            try:
                with self._commit_guard(), self._guard:
                    reservation = self._current_applied_review(proposal_id)
                    retry = _retry_source.get()
                    retrying = retry is not None and retry[0] is self
                    if retrying:
                        # The read lease is already owned here. Revalidate
                        # identity and authority without requesting a new lease.
                        self._capture_reference_selections()
                        source = self._retries.get(retry[1]) if self._request_retries else None
                        if (source is None or (source.operation, source.proposal_id) != ("review-applied-edit", proposal_id)
                                or not self._retry_qualified(source)):
                            raise OutlineStale("재시도할 변경 효과 검토의 대상이나 근거가 바뀌었습니다.")
                    allowed = ("failed", "partial", "interrupted") if retrying else ("queued",)
                    if (reservation is None or reservation.status not in allowed
                            or not (reservation.unresolved or reservation.fully_reverted)):
                        raise OutlineStale("현재 변경 효과 검토의 대상을 다시 확인하세요.")
                    if not (force or retrying) and self._awaited_proposal(reservation) is not None:
                        raise OutlineBusy("다음 작성안을 반영하거나 거절할 때까지 변경 효과 검토가 대기합니다.")
                    for application in reservation.applications:
                        self._require_proposal_history(application.proposal_id)
                    previous = self._review or OutlineReviewState()
                    todo_id = reservation.work_key[5:] if reservation.work_key.startswith("todo:") else None
                    task = next((row for row in previous.todos if row.id == todo_id), None)
                    if not reservation.originally_open_todo or reservation.fully_reverted:
                        task = None
                    task_scopes = tuple(dict.fromkeys(
                        key for key in (task.scope, *task.related_sections) if key != "overall"
                    )) if task is not None else ()
                    job = _retry_job.get()
                    attempt_id = job[0] if job is not None else uuid4().hex
                    pending_connections = {row.scope: tuple(link.scope for link in row.pending_connections)
                                           for row in reservation.findings if row.pending_connections}
                    effect_scopes = tuple(scope for scope in reservation.unresolved if scope not in pending_connections)
                    bounded_sources = tuple(map(bounded_applied_source, reservation.change_sources))
                    action = {
                        "kind": "review_applied", "proposal_id": proposal_id, "work_key": reservation.work_key,
                        "review_id": reservation.id, "attempt_id": attempt_id, "draft_sha256": reservation.draft_sha256,
                        "draft_revision": revision, "scopes": reservation.unresolved, "task_scopes": task_scopes,
                        "effect_scopes": effect_scopes, "pending_connections": pending_connections,
                        "current_todo_id": todo_id,
                        "applications": tuple(application.lineage() for application in reservation.applications),
                        "reverted_scopes": reservation.reverted_scopes,
                        "change_sources": tuple(asdict(row) for row in bounded_sources if row.scope in effect_scopes),
                    }
                    if reservation.fully_reverted:
                        action["current_check_scopes"] = reservation.reverted_scopes
                        action["current_check_decision_keys"] = {
                            scope: tuple(reverted_decision_sources(previous, scope))
                            for scope in reservation.reverted_scopes
                        }
                    history, proposals = self._history_for_request(None, action)
                    selected_references, selection_notices = self._selected_reference_snapshots()
                    request = applied_review_request(
                        self._structure, self._text, history, review=previous, action=action,
                        work_id=self._provider_work_id, proposal_history=proposals,
                        selected_references=selected_references, selection_notices=selection_notices,
                    )
                    retry_id = self._begin_retry("review-applied-edit", references_observed=True, proposal_id=proposal_id)
                    running = replace(
                        reservation, status="running", record_id=None, reason=None,
                        attempt_id=attempt_id, decision_version=self._decision_digest(None), change_sources=bounded_sources,
                        reverted_assessment=None,
                    )
                    self._applied_reviews[proposal_id] = running
                    self._state_revision += 1
                    captured = self._state_revision
                    admitted_record = None
                    before = self.view().required_remaining
                self._checkpoint_if_open()

                def admitted(record_id: str | None) -> None:
                    nonlocal captured, admitted_record
                    with self._guard:
                        self._check(revision, state_revision=captured)
                        if record_id is not None and self._admit_history(
                            record_id, None, work_key=running.work_key, execution_kind="applied-review",
                        ):
                            admitted_record = record_id
                            self._bind_retry(retry_id, record_id)
                            self._applied_reviews[proposal_id] = replace(running, record_id=record_id)
                        captured = self._state_revision
                    self._checkpoint()

                async with self._receive(request, admitted=admitted) as response:
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        current = self._current_applied_review(proposal_id)
                        if current is None or current.status != "running" or current.attempt_id != running.attempt_id:
                            raise OutlineStale("변경 효과 검토의 진행 권한이 끝났습니다.")
                        reply = response.response
                        sources = {source.scope: source for source in running.change_sources}
                        accepted = {
                            scope: finding for scope, row in reply["effects"].items()
                            if (finding := accepted_applied_effect(sources[scope], self._structure, row,
                                                                   admitted_record)) is not None
                        }
                        findings = {row.scope: row for row in running.findings}
                        findings.update(accepted)
                        accepted_links = False
                        for scope, pending in reply.get("pending_connections", {}).items():
                            prior = findings[scope]
                            revised = accept_applied_connections(prior, self._structure, pending, admitted_record)
                            accepted_links |= len(revised.connections) > len(prior.connections)
                            findings[scope] = revised
                        ordered = tuple(findings[scope] for scope in running.changes if scope in findings)
                        unresolved = tuple(scope for scope in running.changes if scope not in running.reverted_scopes
                                           and (scope not in findings or findings[scope].pending_connections))
                        check = reply["task_check"]
                        outcome, completed = self._admit_applied_task(
                            previous, task, check, ordered, unresolved, running.findings,
                        )
                        explanations = tuple(
                            reply["effects"][scope]["reason"] for scope in unresolved
                            if scope in reply["effects"] and reply["effects"][scope]["assessment"] == "insufficient"
                        )
                        reason = " ".join(explanations) if explanations else "원문 근거나 직접 영향이 아직 확인되지 않았습니다."
                        reverted = assess_reverted_scope(
                            self._structure, previous, running.reverted_scopes, reply["current_check"],
                        ) if running.fully_reverted else None
                        reverted_accepted = reverted is not None and reverted.assessment in ("no_material_change", "decision_impact")
                        incomplete = bool(unresolved) or (running.fully_reverted and not reverted_accepted)
                        result = replace(
                            current, status="partial" if incomplete else "complete", findings=ordered,
                            unresolved=unresolved, completed_todo_id=task.id if completed else None,
                            reason=reverted.reason if reverted is not None else reason if unresolved else None,
                            reverted_assessment=reverted,
                        )
                        self._applied_reviews[proposal_id] = result
                        if admitted_record is not None and (accepted or accepted_links or reverted_accepted):
                            self._history_refs = [
                                replace(ref, plot_accepted=True) if ref.record_id == admitted_record else ref
                                for ref in self._history_refs
                            ]
                        response.applied_review = result
                        self._review = outcome
                        self._state_revision += 1
                        if completed:
                            self._record_auto_completion(task, advance=self._auto_continue)
                        self._finish_retry(retry_id, None, incomplete=incomplete)
                        retry_id = None
                        captured = self._state_revision
                if completed and before == 1 and self.view().required_remaining == 0:
                    await self._maybe_complete(revision, before, requested=_GuideDirection(
                        "none", captured, resolved_last_required=True,
                    ))
            except (OutlineUnavailable, OSError, RuntimeError, ValueError) as error:
                if not isinstance(error, (OutlineStale, OutlineBusy)):
                    with self._guard:
                        current = self._current_applied_review(proposal_id)
                        if current is not None and current.status in ("queued", "running"):
                            self._applied_reviews[proposal_id] = replace(
                                current, status="failed", reason="변경 효과 검토를 완료하지 못했습니다. 임시본은 유지됩니다.",
                            )
                            self._state_revision += 1
                raise
            finally:
                with self._guard:
                    current = self._current_applied_review(proposal_id)
                    if current is not None and current.status == "running":
                        self._applied_reviews[proposal_id] = replace(
                            current, status="interrupted", reason="변경 효과 검토가 중단되었습니다.",
                        )
                        self._state_revision += 1
                    self._finish_retry(retry_id, exception())
                self._checkpoint_if_open()
        return self.view()

    def _admit_applied_task(
        self, review: OutlineReviewState, todo: OutlineTodo | None, check: dict | None,
        findings: tuple[AppliedEffect, ...], unresolved: tuple[str, ...], retained: tuple[AppliedEffect, ...],
    ) -> tuple[OutlineReviewState, bool]:
        if todo is None or check is None:
            return review, False
        relevant = tuple(key for key in (todo.scope, *todo.related_sections) if key != "overall")

        def related(scope: str) -> bool:
            return any(within_scope(scope, key) or within_scope(key, scope) for key in relevant)

        if (not any(related(finding.scope) for finding in findings) or any(map(related, unresolved))
                or not covered_applied_relationship(todo, self._structure, review, findings)):
            return review, False
        quotes = applied_task_evidence(todo, self._structure, review, check, retained)
        if not quotes:
            return review, False
        if todo.id.startswith("structure:") and todo_status(
            todo, self._structure, omitted=omitted_optional_scopes(review.todos, self._structure),
        ) is OutlineTodoStatus.COMPLETED:
            return review, True
        updated = resolve_applied_todo(review, self._structure, self._text, todo, check["reason"], quotes)
        return updated, updated is not review

    async def review_items(
        self, revision: int, state_revision: int, *, mode: str, proposal_id: str | None = None,
    ) -> OutlineView:
        """Review a derived WebKit scope using the current draft and its rules."""
        if mode not in ("current", "changed"):
            raise OutlineError("검토할 개요 범위를 선택하세요.")
        with self._read(revision, state_revision=state_revision):
            feedback = None
            captured = state_revision
            auto_applied = None
            retry_id = None
            try:
                with self._commit_guard(), self._guard:
                    previous = self._review or OutlineReviewState()
                    completion_work = self._active_auto_work(previous)
                    applied: tuple[str, ...] = ()
                    self._item_review_enabled = True
                    if proposal_id is not None:
                        self._require_proposal_history(proposal_id)
                        feedback = next((item for item in self._active_feedback()
                                         if item.proposal_id == proposal_id and item.item_review), None)
                        if feedback is None:
                            raise OutlineError("이 작성안의 반영 후 검토를 다시 확인하세요.")
                        applied = self._feedback_scopes(feedback)
                        match = self._auto_applied_work
                        if match is not None and (
                            match.proposal_id, match.revision, match.state_revision
                        ) == (proposal_id, revision, captured):
                            auto_applied = match
                            completion_work = match.todo
                        if not applied:
                            del self._pending_feedback[feedback.proposal_id]
                            self._state_revision += 1
                            return self.view()
                    source = _retry_source.get()
                    plan = plan_item_review(
                        previous, self._structure, mode, applied=applied, todo_id=None if feedback is None else feedback.todo_id,
                        retry_applied=feedback is not None and feedback.state == "failed",
                        retry_relationship=source is not None and source[0] is self,
                    )
                    if not plan.scopes and not plan.relationship_required:
                        if feedback is None or applied and not applied_review_complete(
                            previous, self._structure, applied, feedback.todo_id,
                        ):
                            raise OutlineError("다시 검토할 변경 항목이 없습니다.")
                        del self._pending_feedback[feedback.proposal_id]
                        self._state_revision += 1
                        return self.view()
                    item_tasks, relationship_tasks = item_todo_requirements(previous, self._structure, plan)
                    action = {
                        "kind": "review_items", "required_scopes": plan.scopes, "current_scopes": plan.current,
                        "assessment_scopes": item_assessment_requirements(previous, self._structure, plan),
                        "todo_checks": item_tasks, "relationship_todo_checks": relationship_tasks,
                        "current_todo_id": plan.current_todo_id,
                        "relationship_required": plan.relationship_required,
                    }
                    if feedback is not None:
                        action["proposal_id"] = feedback.proposal_id
                    history, proposals = self._history_for_request(None, action)
                    selected_references, selection_notices = self._selected_reference_snapshots()
                    request = guide_request(
                        self._structure, self._text, history, None, (), review=previous, action=action,
                        work_id=self._provider_work_id, proposal_history=proposals,
                        selected_references=selected_references, selection_notices=selection_notices,
                        isolate_review=self._applied_review_enabled,
                    )
                    self._notice = None
                    before = self.view().required_remaining
                    retry_id = self._begin_retry(
                        "review-items", references_observed=True, proposal_id=proposal_id, review_mode=mode,
                        review_scopes=plan.scopes, review_relationship=plan.relationship_required,
                    )
                    captured = self._state_revision

                if retry_id is not None:
                    self._checkpoint_if_open()

                def admitted(record_id: str | None) -> None:
                    nonlocal captured
                    with self._guard:
                        self._check(revision, state_revision=captured)
                        if record_id is not None:
                            self._admit_history(record_id, None, work_key="item-review")
                            self._bind_retry(retry_id, record_id)
                        captured = self._state_revision
                    self._checkpoint()

                async with self._receive(request, admitted=admitted) as response:
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        refused = frozenset()
                        result_id = response.record_id or uuid4().hex
                        while True:
                            reply, held, _, _ = self._admit_guide_result(response.response, request, (), refused)
                            updated, accepted_review, unavailable = reconcile_item_review(
                                previous, self._structure, self._text, reply,
                                plan, revision=self._state_revision, result_id=result_id,
                                original_todos=response.response["new_todos"],
                                capture_relationship_decisions=self._applied_review_enabled,
                            )
                            failed = unavailable - refused
                            if not failed:
                                break
                            refused |= failed
                        accepted_review_content = (
                            any(item.coverage == "complete" for item in accepted_review.items)
                            or (accepted_review.relationship is not None
                                and accepted_review.relationship.coverage == "complete")
                        )
                        if held:
                            if not self._applied_review_enabled:
                                self._retire_provider()
                            self._notice = held_results_notice(held)
                            accepted_review = replace(accepted_review, message=(
                                accepted_review.message + "\n\n" + self._notice
                            ))
                            updated = replace(updated, item_review_results=(*updated.item_review_results[:-1], accepted_review))
                        response.displayed = OutlineGuidance(accepted_review.message, None)
                        response.history_local_notice = "message" in held or not accepted_review_content
                        self._review = updated
                        if response.record_id is not None:
                            self._history_refs = [
                                replace(ref, plot_accepted=True) if ref.record_id == response.record_id else ref
                                for ref in self._history_refs
                            ]
                        verified_last_apply = False
                        for item in self._active_feedback():
                            if not item.item_review:
                                continue
                            if applied_review_complete(updated, self._structure, self._feedback_scopes(item), item.todo_id):
                                # Edits and failed reviews retire pending status, so this is the
                                # one-to-zero transition of this initial, verified application.
                                if (item == feedback and item.state == "pending"
                                        and item.required_before == 1 and before == 0):
                                    verified_last_apply = True
                                del self._pending_feedback[item.proposal_id]
                            elif feedback is not None and item.proposal_id == feedback.proposal_id:
                                self._pending_feedback[item.proposal_id] = replace(feedback, state="failed")
                        self._activate_proposal()
                        self._state_revision += 1
                        captured = self._state_revision
                        if completion_work is not None and item_review_covers_work(
                            accepted_review, completion_work, retained_relationship=plan.retained_relationship,
                        ):
                            self._record_auto_completion(completion_work)
                            handoff = self._current_auto_completion()
                            if auto_applied is not None and handoff is not None and handoff.todo_id == completion_work.id:
                                verified_last_apply |= (
                                    completion_work.importance == "required" and feedback.required_before == 1 and before == 0
                                )
                        unresolved_required = {todo.id for todo in previous.todos if todo.importance == "required"
                                               and not todo.resolved and not todo.author_protected}
                        if verified_last_apply:
                            before = 1
                        before_last_resolved = (before == 1 and self.view().required_remaining == 0 and (
                            verified_last_apply or any(todo.resolved and todo.id in unresolved_required
                                                       for todo in updated.todos)
                        ))
                if accepted_review_content and response.response_metadata is not None:
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        review = self._review
                        self._review = replace(review, item_review_results=tuple(
                            replace(item, response_metadata=response.response_metadata)
                            if item is accepted_review else item for item in review.item_review_results
                        ))
                with self._guard:
                    self._check(revision, state_revision=captured)
                    retry = self._retries.get(retry_id)
                    missing = self._retry_item_plan(retry) if retry is not None else None
                    accepted_scopes = {item.scope for item in accepted_review.items if item.coverage == "complete"}
                    accepted_relationship = (accepted_review.relationship is not None
                                             and accepted_review.relationship.coverage == "complete")
                    incomplete = missing is not None and (
                        not any(within_scope(accepted, scope) or within_scope(scope, accepted)
                                for scope in missing.scopes for accepted in accepted_scopes)
                        and not (accepted_relationship and missing.relationship_required)
                    )
                    if incomplete:
                        self._retries[retry.id] = replace(
                            retry, review_scopes=missing.scopes, review_relationship=missing.relationship_required,
                        )
                    self._finish_retry(retry_id, None, incomplete=incomplete)
                    retry_id = None
                    captured = self._state_revision
                if before_last_resolved:
                    await self._maybe_complete(revision, before, requested=_GuideDirection(
                        "none", captured, resolved_last_required=True,
                    ))
            except BaseException as error:
                if not isinstance(error, (OutlineBusy, OutlineStale)):
                    try:
                        with self._commit_guard(), self._guard:
                            if not self._closed and revision == self._revision and captured == self._state_revision:
                                if feedback is not None and feedback.proposal_id in self._pending_feedback:
                                    self._pending_feedback[feedback.proposal_id] = replace(feedback, state="failed")
                                    self._state_revision += 1
                                    captured = self._state_revision
                                self._notice = "항목 검토를 완료하지 못했습니다. 변경한 초안을 유지하고 검토만 다시 할 수 있습니다."
                    except OutlineUnavailable:
                        pass
                if isinstance(error, ValueError) and not isinstance(error, OutlineError):
                    raise _outline_rejection(error) from None
                raise
            finally:
                with self._guard:
                    previous_revision = self._state_revision
                    self._finish_retry(retry_id, exception())
                    if captured == previous_revision:
                        captured = self._state_revision
                    if auto_applied is not None and self._auto_applied_work is not None and (
                        self._auto_applied_work.proposal_id == auto_applied.proposal_id and
                        not self._closed and self._revision == revision and self._state_revision == captured
                    ):
                        self._auto_applied_work = (
                            replace(auto_applied, state_revision=captured)
                            if auto_applied.proposal_id in self._pending_feedback else None
                        )
                self._checkpoint_if_open()
        return self.view()

    async def _maybe_complete(
        self, revision: int, before: int, *, requested: _GuideDirection | None = None,
        track_completion: bool = False,
    ) -> None:
        try:
            with self._commit_guard(), self._guard:
                if self._closed or self._revision != revision or self._work_paused:
                    return
                if requested is not None and requested.state_revision != self._state_revision:
                    return
                kind = requested.evaluation_kind if requested is not None else "none"
                current = self.view()
                if kind == "confirm_completion" and self._evaluation_state() == "current":
                    completion_notice = ("현재 전체 개요 평가에서 필수 작성 조건의 충족을 확인했습니다." if current.complete
                                         else "현재 유효한 전체 개요 평가에서 아직 해결해야 할 작성 조건을 확인했습니다.")
                    self._notice = " ".join(filter(None, (
                        requested.admission_notice if requested is not None else None, completion_notice,
                    )))
                    return
                if kind == "none":
                    # A transition can have two independently assessed turns. Only
                    # a genuine 1→0 event in one turn qualifies, never a count drop
                    # in one combined with unrelated verification in the other.
                    resolved_last = (requested.resolved_last_required if requested is not None else
                                     self._last_local_verified and before == 1)
                    if before == 1 and current.required_remaining == 0 and (
                        not resolved_last or current.actual_required_unmet
                    ) and self._evaluation_state() != "current":
                        reason = ("실제 필수 작성 조건이 남아 있습니다." if current.actual_required_unmet
                                  else "마지막 필수 작업의 해결 근거가 확인되지 않았습니다.")
                        self._notice = " ".join(filter(None, (self._notice, reason, _MANUAL_REVIEW_MESSAGE)))
                    if (not resolved_last or current.required_remaining != 0 or current.actual_required_unmet
                            or self._evaluation_state() == "current"):
                        return
                    action = {"kind": "completion"}
                else:
                    # The validated GUIDE supplies the current writer's explicit
                    # intent. The actual whole review is a separate invocation.
                    action = {"kind": kind, "source": "author"}
                captured = self._state_revision
                track_completion = track_completion or self._current_auto_completion() is not None
                self._evaluating = True
        except OutlineUnavailable:
            return
        try:
            await self._guide(revision, state_revision=captured, reevaluate=True, action=action,
                              admission_notice=requested.admission_notice if requested is not None else None,
                              track_completion=track_completion)
        except OutlineError:
            # Keep the verified local result and permit explicit retry of the
            # failed completing evaluation, without repeating the author action.
            pass
        finally:
            with self._guard:
                self._evaluating = False

    def decide_todo(
        self, revision: int, state_revision: int, todo_id: str, action: str, reason: str | None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if reason is not None:
                _validate_turn_input(reason)
            action = {"complete": "completed", "defer": "deferred", "exclude": "excluded"}.get(action, action)
            before = self.view()
            completion_work = self._active_auto_work(before.review) if (
                action in ("completed", "keep_detail") and todo_id == before.current_todo_id
            ) else None
            try:
                self._review = decide_todo(
                    self._review or OutlineReviewState(), todo_id, action, reason, structure=self._structure,
                )
            except ValueError as error:
                raise OutlineError(str(error)) from None
            self._state_revision += 1
            self._expire_proposals()
            current = self.view()
            if action == "reopen" and self._notice is not None and self._notice.startswith((
                "작가의 작업 결정만으로", "필수 작업이 보류되어",
            )):
                self._notice = None
            if before.required_remaining == 1 and any(
                todo.id == todo_id and todo.importance == "required" for todo in before.todos
            ):
                if action in ("completed", "excluded") and current.required_remaining == 0:
                    self._notice = "작가의 작업 결정만으로 실제 필수 작성 조건의 해결을 확인할 수 없습니다. " + _MANUAL_REVIEW_MESSAGE
                elif action == "deferred" and current.required_remaining == 1:
                    self._notice = "필수 작업이 보류되어 자동 평가를 실행하지 않습니다. " + _MANUAL_REVIEW_MESSAGE
            self._record_auto_completion(completion_work)
        self._checkpoint()
        return self.view()

    def decide_optional(self, revision: int, state_revision: int, scope: str, action: str) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            try:
                self._review = decide_optional_scope(
                    self._review or OutlineReviewState(), self._structure, scope, action,
                )
            except ValueError as error:
                raise OutlineError(str(error)) from None
            self._state_revision += 1
            self._expire_proposals()
        self._checkpoint()
        return self.view()

    def open_preview(
        self, revision: int, preset: OutlinePreset | None = None, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if not self._may_preview():
                raise OutlineError("Add a clue and receive guidance before opening the preview.")
            if preset is not None and type(preset) is not OutlinePreset:
                raise OutlineError("Choose a supported outline preset.")
            chosen = preset or self._structure.preset
            if chosen is None and self._preset_suggestion is not None:
                chosen = self._preset_suggestion.preset
            proposal = self._proposal
            if self._structure.blank and chosen is not None and chosen != self._structure.preset:
                before_scaffold = self._structure
                matching_id = None
                if preset is not None and proposal is not None and proposal[0].preset == chosen:
                    record = next((item for item in self._proposal_history if item.id == proposal[0].id), None)
                    if record is not None:
                        if any(key.startswith("reference:") for key, _ in record.continuity_basis):
                            self._capture_reference_selections()
                        if self._proposal_problem(record) is None:
                            matching_id = record.id
                scaffold = blank_outline_with_preset(self._text, chosen)
                if not before_scaffold.structured and (
                    proposal is None or proposal[0].kind in ("create_section", "create_group", "create_record", "set_field")
                ):
                    scaffold = upgrade_outline(scaffold)
                self._replace(scaffold, keep_guidance=True, keep_proposal_id=matching_id)
                if matching_id is not None:
                    for index, record in enumerate(self._proposal_history):
                        if record.id != matching_id or record.status != "pending":
                            continue
                        # The writer approved the deterministic blank scaffold for
                        # this exact card. Only its unchanged draft scopes advance.
                        basis = []
                        for key, version in record.continuity_basis:
                            kind, _, scope = key.partition(":")
                            if (kind == "scope" and is_current_scope(scope, self._structure)
                                    and before_scaffold.scope_text(scope) == self._structure.scope_text(scope)):
                                version = scope_version(self._structure, scope)
                            basis.append((key, version))
                        updated = replace(record.edit, basis_revision=self._revision, basis_sha256=_digest(self._text))
                        self._proposal_history[index] = replace(record, edit=updated, continuity_basis=tuple(basis))
                        break
                    self._activate_proposal()
            elif preset is not None and self._structure.preset is not None and preset != self._structure.preset:
                raise OutlineError("Use the outline conversion to change a written preset.")
            if not self._preview:
                self._preview = True
                self._state_revision += 1
        self._checkpoint()
        return self.view()

    def edit(self, revision: int, text: str, *, state_revision: int | None = None) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            self._replace(text)
        self._checkpoint()
        return self.view()

    def edit_structured(self, revision: int, state_revision: int, change: dict[str, object]) -> OutlineView:
        with self._guard:
            if type(state_revision) is not int:
                raise OutlineStale("현재 개요 상태를 선택하세요.")
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            try:
                edited = edit_author_value(self._text, self._structure, change)
            except (ValueError, UnicodeError) as error:
                raise OutlineError(str(error)) from None
            try:
                self._replace(edited.text, renamed=edited.renamed)
            except UnicodeError:
                raise OutlineError("현재 필드 값을 안전하게 저장할 수 없습니다.") from None
        self._checkpoint()
        return self.view()

    def defer(
        self, revision: int, section: str, deferred: bool = True, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            if type(deferred) is not bool:
                raise OutlineError("Choose whether to defer the section.")
            try:
                self._replace(change_deferral(self._text, section, deferred))
            except ValueError as error:
                raise OutlineError(str(error)) from None
        self._checkpoint()
        return self.view()

    async def add_answers(
        self, revision: int, answer_ids: tuple[str, ...], *, state_revision: int | None = None,
    ) -> OutlineView:
        """Add exactly the selected author replies and no generated wording."""
        with self._write(revision, preview=True, state_revision=state_revision):
            with self._guard:
                if self._structure.preset is None or self._structure.problems:
                    raise OutlineError("Choose a valid outline structure in the preview before adding answers.")
                if (
                    type(answer_ids) is not tuple or not answer_ids or any(type(id_) is not str for id_ in answer_ids)
                    or len(set(answer_ids)) != len(answer_ids)
                ):
                    raise OutlineError("Choose one or more distinct answers from this outline conversation.")
                unavailable = set(answer_ids) - self._answers.keys()
                if unavailable:
                    if any(ref.answer_id in unavailable and ref.record_id in self._missing_history_records
                           for ref in self._history_refs):
                        raise OutlineStale("이전 답변의 원문을 기록에서 확인할 수 없습니다. 답변을 다시 작성하세요.")
                    raise OutlineError("Choose one or more distinct answers from this outline conversation.")
                answers = {id_: self._answers[id_] for id_ in answer_ids}
                text = self._text
                request = placement_request(answers, text, self._structure.preset)
                retry_id = (self._begin_retry("add", answer_ids=answer_ids)
                            if self._applied.isdisjoint(answer_ids) else None)
                captured = self._state_revision
            if retry_id is not None:
                self._checkpoint_if_open()
            write_committed = False
            try:
                async with self._receive(request) as result:
                    for id_, raw in answers.items():
                        placement = result.response["placements"][id_]
                        if self._structure.structured:
                            text = append_structured_answer(text, placement["section"], placement["detail"], raw)
                        else:
                            text = append_to_section(text, destination(placement), raw)
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        self._replace(text)
                        self._applied.update(answer_ids)
                        write_committed = True
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
            finally:
                with self._guard:
                    self._finish_retry(retry_id, None if write_committed else exception())
                self._checkpoint_if_open()
        return self.view()

    async def propose_edit(
        self, revision: int, request: str, *, state_revision: int | None = None, focus: str | None = None,
    ) -> OutlineView:
        """Offer a revision to one exact range; keep the current working copy."""
        _validate_turn_input(request)
        with self._guard:
            self._check(revision, preview=True, state_revision=state_revision)
            structured = self._structure.structured
        if structured:
            return await self.guide(revision, request, focus=focus, state_revision=state_revision)
        with self._read(revision, preview=True, state_revision=state_revision):
            with self._guard:
                self._check(revision, preview=True, state_revision=state_revision)
                units = source_units(self._text, sentences=False)
                proposal_request = edit_request(units, request)
                original = self._text
                retry_id = self._begin_retry("propose", text=request)
                retry = self._retries.get(retry_id)
                directive_id = None if retry is None else retry.origin_id or retry.id
                captured = self._state_revision
            if retry_id is not None:
                self._checkpoint_if_open()

            def admitted(record_id: str | None) -> None:
                nonlocal captured
                with self._guard:
                    self._check(revision, state_revision=captured)
                    if record_id is not None and self._admit_history(
                        record_id, None, work_key=self._work_key(), directive_id=directive_id,
                        repeat_author=directive_id is not None and self._has_durable_directive(directive_id),
                    ):
                        self._bind_retry(retry_id, record_id)
                    captured = self._state_revision
                    frame = self._frame()
                self._checkpoint(frame)

            try:
                async with self._receive(proposal_request, admitted=admitted) as result:
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        self._record_edit(original, units, result.response, history_record_id=result.record_id)
                        if result.record_id is not None:
                            self._history_refs = [
                                replace(ref, plot_accepted=True) if ref.record_id == result.record_id else ref
                                for ref in self._history_refs
                            ]
                        self._state_revision += 1
                        result.displayed = self._guidance
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
            finally:
                with self._guard:
                    self._finish_retry(retry_id, exception())
                self._checkpoint_if_open()
        return self.view()

    def _require_proposal_history(self, proposal_id: str) -> None:
        self._require_history_ready()
        if any(item.id == proposal_id and item.history_record_id in self._missing_history_records
               for item in self._proposal_history):
            raise OutlineStale("이전 제안의 기록을 확인할 수 없습니다. 현재 개요에서 다시 요청하세요.")

    def _require_proposal(self, proposal_id: str) -> tuple[OutlineEdit, str]:
        self._require_proposal_history(proposal_id)
        record = next((item for item in self._proposal_history if item.id == proposal_id), None)
        if record is not None and any(key.startswith("reference:") for key, _ in record.continuity_basis):
            self._capture_reference_selections()
        if record is not None and (problem := self._proposal_problem(record)) is not None:
            raise OutlineStale(problem)
        if self._proposal is None or self._proposal[0].id != proposal_id:
            raise OutlineStale("This edit proposal no longer belongs to the current outline.")
        edit, replacement = self._proposal
        if record is None or record.work_key != self._work_key():
            raise OutlineStale("Request a new proposal for the current outline.")
        if edit.basis_revision != self._revision or edit.basis_sha256 != _digest(self._text):
            raise OutlineStale("Request a new proposal for the current outline.")
        return edit, replacement

    def preview_edit(self, revision: int, state_revision: int, proposal_id: str) -> str:
        with self._guard:
            self._check(revision, state_revision=state_revision)
            return self._require_proposal(proposal_id)[1]

    def reject_edit(self, revision: int, state_revision: int, proposal_id: str, *, reason: str | None = None) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            edit, _ = self._require_proposal(proposal_id)
            if reason is not None:
                _validate_turn_input(reason)
            key = self._work_key()
            todo_id = self._review.current_todo_id if self._review else None
            self._mark_proposal(proposal_id, "rejected", reason)
            self._pending_feedback[proposal_id] = OutlineFeedback(proposal_id, "rejected", edit.section, todo_id, reason,
                                             self.view().required_remaining, key)
            self._proposal = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def apply_edit(
        self, revision: int, proposal_id: str, *, state_revision: int | None = None, item_review: bool = False,
        focused_review: bool = False, queued_review_id: str | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            edit, replacement = self._require_proposal(proposal_id)
            if focused_review and replacement == self._text:
                raise OutlineStale("이미 반영된 문안입니다. 먼저 현재 초안을 확인하세요.")
            if edit.preset is not None and self._structure.preset != edit.preset:
                raise OutlineError("Choose the proposal's outline preset before applying it.")
            required_before = self.view().required_remaining
            work_key = self._work_key()
            todo_id = self._review.current_todo_id if self._review else None
            prior_review = self._review or OutlineReviewState()
            applied_work = self._active_auto_work(prior_review) if item_review else None
            focused_work = self._find_open_todo(prior_review, todo_id) if focused_review else None
            original = self._text
            revised_structure = inspect_outline(replacement)
            before_values = field_inventory(self._structure)
            after_values = field_inventory(revised_structure)
            changed_fields = tuple(dict.fromkeys(key for key in (*before_values, *after_values) if
                                   before_values.get(key) != after_values.get(key)))
            scopes = changed_fields or ((edit.section,) if edit.section else ())
            effect_scopes = tuple(key for key in changed_fields if any(
                (target := structure.target(key)) is not None and target.kind == "field"
                for structure in (self._structure, revised_structure)
            )) or ((edit.section or "overall"),)
            if item_review:
                self._item_review_enabled = True
                scopes = ((edit.section,) if edit.section not in (None, "overall")
                          else changed_items(self._structure, revised_structure, original, replacement))
            effect_sources = captured_applied_sources(
                edit, self._structure, revised_structure, effect_scopes,
            ) if focused_review else ()
            prior = next((row for row in self._applied_reviews.values()
                          if row.id == queued_review_id and row.status == "queued"), None) if focused_review else None
            merged = None
            if prior is not None and self._current_applied_review(prior.proposal_id) is prior:
                awaiting = self._awaited_proposal(prior)
                if awaiting is not None and awaiting.id == proposal_id:
                    merged = combined_applied_sources(prior.change_sources, effect_sources)
            self._replace(replacement, keep_proposal_id=proposal_id)
            if item_review:
                self._review = require_item_review(self._review or OutlineReviewState(), scopes)
            if edit.kind == "upgrade_structure":
                self._conversion_original = original
            self._mark_proposal(proposal_id, "applied")
            if focused_review:
                self._reserve_applied_review(
                    proposal_id, work_key, effect_sources, originally_open_todo=focused_work is not None,
                    prior=prior, merged=merged,
                )
            else:
                self._pending_feedback[proposal_id] = OutlineFeedback(proposal_id, "applied", edit.section, todo_id, None,
                                                 required_before, work_key, scopes=scopes, item_review=item_review)
            self._proposal = None
            self._state_revision += 1
            if applied_work is not None and not focused_review:
                self._auto_applied_work = _AutoAppliedWork(applied_work, proposal_id, self._revision, self._state_revision)
        self._checkpoint()
        return self.view()

    async def transform(
        self, revision: int, preset: OutlinePreset, proposal_id: str | None = None, *,
        state_revision: int | None = None,
    ) -> OutlineView:
        if type(preset) is not OutlinePreset:
            raise OutlineError("Choose a supported outline preset.")
        with self._write(revision, state_revision=state_revision):
            with self._guard:
                if proposal_id is not None and (
                    self._switch is None or self._switch[0].id != proposal_id or self._switch[0].preset != preset
                ):
                    raise OutlineStale("This preset proposal no longer belongs to the current outline.")
                original = self._text
                source = conversion_source(original, preset)
                request = transform_request(source.units, preset, source.previous,
                                            structured=source.structured) if source.units else None
                retry_id = (self._begin_retry("transform", preset=preset, proposal_id=proposal_id)
                            if request is not None else None)
                captured = self._state_revision
            if retry_id is not None:
                self._checkpoint_if_open()
            write_committed = False
            try:
                async with (self._receive(request) if request is not None else nullcontext(None)) as result:
                    plan = {} if result is None else conversion_plan(source.units, result.response["units"])
                    converted = assemble_conversion(source, preset, plan)
                    if self._structure.structured:
                        converted = upgrade_outline(converted)
                    with self._commit_guard(), self._guard:
                        self._check(revision, state_revision=captured)
                        self._replace(converted)
                        self._preview = True
                        self._conversion_original = original
                        self._state_revision += 1
                        converted_revision = self._revision
                        write_committed = True
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
            finally:
                with self._guard:
                    self._finish_retry(retry_id, None if write_committed else exception())
                self._checkpoint_if_open()
            # Keep the conversion lease through the follow-up evaluation so an
            # author edit cannot interleave between the two phases.
            try:
                with self._commit_guard(), self._guard:
                    self._evaluating = True
            except OutlineUnavailable:
                return self.view()
            try:
                await self._guide(converted_revision, reevaluate=True)
            except OutlineError:
                pass
        return self.view()

    def decline_transform(
        self, revision: int, proposal_id: str, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if self._switch is None or self._switch[0].id != proposal_id:
                raise OutlineStale("This preset proposal no longer belongs to the current outline.")
            suggestion, evidence = self._switch
            self._declined[suggestion.preset] = OutlineDeclinedPreset(
                suggestion.preset, evidence, self._text, len(self._answers),
            )
            self._switch = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def resolve_recovery(
        self, revision: int, state_revision: int, choice: str, current_buffer: str,
    ) -> OutlineView | None:
        with self._guard:
            self._check(revision, state_revision=state_revision, writable=True, recovery_allowed=True)
            if self._recovery is None:
                raise OutlineError("There is no pending outline recovery choice.")
            if current_buffer != self._original:
                raise OutlineStale("The editor changed during recovery. Reopen outline help.")
            if choice == "cancel":
                self._closed = True
                return None
            if choice == "resume":
                self._restore_frame(self._recovery, current_buffer)
            elif choice == "current":
                self._review = (None if self._saved_review is None else
                                refresh_optional_omissions(self._saved_review, self._structure))
                self._recovery = None
                self._restored_work = False
                self._restored_history = ()
                self._history_state = "empty"
                self._history_draft_revision = None
                self._missing_history_records = frozenset()
                self._proposal_history.clear()
                self._proposal = None
                self._pending_feedback.clear()
                self._reference_selections = ()
                self._reference_statuses = ()
                self._unavailable_reference_grants = frozenset()
                self._dialogue.clear()
                self._history_refs.clear()
                self._answers.clear()
                self._applied.clear()
                self._guidance = None
                self._work_guidance.clear()
                self._continuations.clear()
                self._pending_transitions.clear()
                self._discussion_restored = False
                self._work_paused = False
                self._initial_evaluation_started = False
                # Replace the provider work, retaining the checkpoint owner's
                # leased History group for durable compare-and-swap.
                self._provider_work_id = uuid4().hex
                self._retire_provider()
                self._state_revision += 1
                self._revision += 1
            else:
                raise OutlineError("Choose the recovered draft, current original, or cancel.")
        self._checkpoint()
        return self.view()

    def retry_checkpoint(self, revision: int, state_revision: int) -> OutlineView:
        with self._guard:
            self._check(revision, state_revision=state_revision)
        self._checkpoint()
        return self.view()

    def apply_to_editor(
        self, revision: int, current_buffer: str, *, state_revision: int | None = None,
    ) -> str:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            if current_buffer != self._original:
                raise OutlineStale("The editor changed since this preview opened. The draft was kept.")
            replacement = self._text
            self._workflow = "handed_off"
            self._state_revision += 1
            frame = self._frame()
            self._closed = True
        self._checkpoint(frame)
        return replacement

    def discard(self, revision: int, *, state_revision: int | None = None) -> None:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision, recovery_allowed=True)
            self._writer = object()
            self._state_revision += 1
            state = self._state_revision
        try:
            notice = None if self._persistence is None else self._persistence.discard(
                work_id=self._work_id, state_revision=state,
            )
        except (ValueError, OSError, RuntimeError):
            notice = OutlinePersistenceNotice("checkpoint", "discard_failed",
                                               "The outline work could not be discarded.", True)
        except BaseException:
            with self._guard:
                self._writer = None
            raise
        with self._guard:
            self._writer = None
            if notice is not None:
                self._persistence_notices[notice.area] = notice
                raise OutlineError(notice.message)
            self._retire_provider()
            self._closed = True

    def leave(self, revision: int, state_revision: int) -> None:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision, recovery_allowed=True)
            frame = None if self._recovery is not None else self._frame()
            self._closed = True
        if frame is not None:
            self._checkpoint(frame)

    def take_history_warnings(self) -> tuple[HistoryWarning, ...]:
        return () if self._take_history_warnings is None else self._take_history_warnings()

    def close(self) -> None:
        """Retire asynchronous work while retaining the last recoverable draft."""
        with self._guard:
            if self._closed:
                return
            frame = None if self._recovery is not None else self._frame()
            self._closed = True
        if frame is not None:
            self._checkpoint(frame)

    def _record_retirement(self, structure: OutlineStructure, renamed: tuple[str, str] | None,
                           applying_id: str | None) -> _RecordRetirement | None:
        if not structure.structured or structure.problems:
            return
        review = self._review or OutlineReviewState()
        existing = {item.key for item in self._structure.targets if item.kind == "record"}
        current = {item.key for item in structure.targets if item.kind == "record"}
        added = current - existing
        retired = set(existing - current)
        old_todos = {item.id: item for item in review.todos}

        def record_of(scope: str | None) -> str | None:
            if scope is None:
                return None
            try:
                section, kind, title, _ = _scope_parts(scope)
            except ValueError:
                return None
            return record_scope(section, kind, title) if kind and title else None

        def scope_for_work(work_key: str | None) -> str | None:
            kind, _, identity = (work_key or "").partition(":")
            if kind == "scope":
                return identity
            if kind == "todo":
                todo = old_todos.get(identity)
                return todo.scope if todo is not None else structural_todo_scope(identity)
            return None

        # Older saved reviews could retain an orphaned title. Detect that
        # authority on reappearance, including History and feedback whose
        # primary task no longer exists, before creating new mechanical work.
        referenced = {record_of(scope) for todo in review.todos for scope in (
            todo.scope, *todo.related_sections, *(key for key, _ in todo.basis_sources))}
        referenced.add(record_of(review.current_section))
        referenced.update(record_of(item.source_scope) for item in review.working_context.ideas)
        referenced.update(record_of(item.assessment.section) for item in review.scope_reviews)
        referenced.update(record_of(scope) for item in review.scope_reviews if item.invalidated_reason is None
                          for scope, _ in item.source_versions)
        feedback = self._active_feedback()
        referenced.update(record_of(scope) for item in feedback for scope in (item.scope, *item.scopes))
        referenced.update(record_of(scope_for_work(item.work_key)) for item in self._history_refs
                          if item.historical_scope is None)
        referenced.update(record_of(item.edit.section) for item in self._proposal_history
                          if not item.historical and item.id != applying_id and record_of(item.edit.section) in added)
        retired.update(key for key in referenced if key is not None and (key in added or key not in current))
        if not retired:
            return
        review, todo_ids = retire_record_work(review, structure, frozenset(retired), renamed)

        def affected(scope: str | None) -> bool:
            return record_of(scope) in retired

        def affected_work(work_key: str | None) -> bool:
            return affected(scope_for_work(work_key)) or (work_key or "").startswith("todo:") and work_key[5:] in todo_ids

        feedback_scopes = {item.proposal_id: next(scope for scope in (item.scope, *item.scopes) if affected(scope))
                           for item in feedback if any(affected(scope) for scope in (item.scope, *item.scopes))}
        historical_proposals = {record.id for record in self._proposal_history if not record.historical and (
            record.id != applying_id and (affected_work(record.work_key) or affected(record.edit.section)
                                          or record.id in feedback_scopes))}
        proposal_scopes = {record.history_record_id: record.edit.section or feedback_scopes.get(record.id)
                           or scope_for_work(record.work_key) or "overall" for record in self._proposal_history
                           if record.id in historical_proposals and record.history_record_id is not None}

        def historical_ref(ref: OutlineHistoryRef) -> bool:
            return ref.historical_scope is None and (affected_work(ref.work_key) or ref.record_id in proposal_scopes)

        historical_answers = {ref.answer_id for ref in self._history_refs
                              if historical_ref(ref) and ref.answer_id is not None}
        historical_records = {ref.record_id for ref in self._history_refs if historical_ref(ref)}
        history_refs = [replace(ref, historical_scope=proposal_scopes.get(ref.record_id)
                                or scope_for_work(ref.work_key) or "overall")
                        if historical_ref(ref) else ref for ref in self._history_refs]
        proposal_history = [replace(record, historical=True,
                                    status="expired" if record.status == "pending" else record.status,
                                    candidate=None)
                            if record.id in historical_proposals else record for record in self._proposal_history]
        dialogue = []
        for entry in self._dialogue:
            if (affected_work(entry.get("work_key")) or entry.get("history_record_id") in historical_records
                    or entry.get("id") in historical_answers):
                if entry.get("id"):
                    historical_answers.add(entry["id"])
            else:
                dialogue.append(entry)
        answers = {identity: answer for identity, answer in self._answers.items() if identity not in historical_answers}
        affected_keys = frozenset(key for key in (*self._continuations, *self._pending_transitions, *self._work_guidance)
                                  if affected_work(key))
        return _RecordRetirement(review, history_refs, proposal_history, dialogue, answers, affected_keys)

    def _replace(self, text: str, *, keep_guidance: bool = False, keep_proposal_id: str | None = None,
                 renamed: tuple[str, str] | None = None) -> None:
        _validate_text(text)
        if text == self._text:
            return
        structure = inspect_outline(text)
        retirement = self._record_retirement(structure, renamed, keep_proposal_id)
        review = retirement.review if retirement is not None else self._review or OutlineReviewState()
        review = replace(refresh_structure(review, structure), evaluation_needs_refresh=True, evaluation_failed=False)
        if self._item_review_enabled:
            review = track_item_changes(review, self._structure, structure, self._text, text)
        if retirement is not None:
            # Retire native context before publishing the staged local result.
            # Failure leaves the draft, revision and all authority unchanged.
            self._retire_provider()
            self._provider_work_id = uuid4().hex
            self._history_refs = retirement.history_refs
            self._proposal_history = retirement.proposal_history
            self._dialogue = retirement.dialogue
            self._answers = retirement.answers
            for key in retirement.discussion_keys:
                self._continuations.pop(key, None)
                self._pending_transitions.pop(key, None)
                self._work_guidance.pop(key, None)
        self._text, self._structure = text, structure
        self._revision += 1
        self._state_revision += 1
        self._review = review
        self._switch = None
        self._expire_proposals(except_id=keep_proposal_id)
        self._pending_feedback = {identity: replace(record, state="failed")
                                  for identity, record in self._pending_feedback.items()}
        self._notice = None
        if not keep_guidance:
            self._guidance = self._work_guidance.get(self._work_key())
            self._preset_suggestion = None

    def _capture_reference_selections(self) -> tuple[ArtifactSelectionCapture, ...]:
        if self._reference_access is None:
            captures = tuple(ArtifactSelectionCapture(ArtifactSelectionStatus(item, "unavailable", None, None), None)
                             for item in self._reference_selections)
        else:
            try:
                captures = self._reference_access.capture(self._reference_selections)
            except (OSError, RuntimeError, ValueError):
                # A source cannot be read in the current session. Keep the
                # author choice visible without authorizing an older copy.
                captures = tuple(ArtifactSelectionCapture(ArtifactSelectionStatus(item, "unavailable", None, None), None)
                                 for item in self._reference_selections)
        self._reference_statuses = tuple(item.status for item in captures)
        return captures

    def reference_selections(self) -> tuple[ArtifactSelectionStatus, ...]:
        """Expose current selected saved references, without their raw bytes."""
        with self._guard:
            self._check(self._revision, recovery_allowed=True)
            if self._reader is None and self._writer is None and not self._evaluating and self._recovery is None:
                self._capture_reference_selections()
            return self._reference_statuses

    def reference_source_metadata(self, path: str) -> tuple[str, int] | None:
        """Return the saved version and line count for an eligible reference."""
        with self._guard:
            self._check(self._revision, recovery_allowed=True)
            if self._reference_access is None:
                return None
            try:
                return self._reference_access.source_metadata(ArtifactReference(path))
            except (OSError, RuntimeError, ValueError):
                return None

    def replace_reference_selections(
        self, revision: int, state_revision: int, references: tuple[ArtifactReference, ...], *,
        reselect: tuple[ArtifactReference, ...] = (),
        expected_versions: Mapping[ArtifactReference, str] | None = None,
    ) -> OutlineView:
        """Change only the conversation's reference grants, for the next turn."""
        with self._guard:
            if type(state_revision) is not int:
                raise OutlineStale("현재 개요 상태를 선택하세요.")
            self._check(revision, writable=True, state_revision=state_revision)
            if self._reader is not None:
                raise OutlineBusy("Plot is already preparing guidance.")
            if self._reference_access is None:
                raise OutlineError("저장된 참고 자료를 선택할 수 없습니다.")
            try:
                selected = self._reference_access.replace(
                    self._reference_selections, references, reselect=reselect, expected_versions=expected_versions,
                )
            except (OSError, RuntimeError, ValueError) as error:
                raise OutlineError(str(error)) from error
            if selected == self._reference_selections:
                return self.view()
            selected_by_reference = {item.reference: item for item in selected}
            permission_changed = any(item.reference not in selected_by_reference or (
                item.reference.line_range is not None
                and item.range_sha256 != selected_by_reference[item.reference].range_sha256
            ) for item in self._reference_selections)
            if permission_changed:
                self._retire_provider()
            self._reference_selections = selected
            self._unavailable_reference_grants &= frozenset(selected_by_reference)
            self._capture_reference_selections()
            self._expire_proposals()
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def _selected_reference_snapshots(self) -> tuple[tuple[NativeVirtualSnapshot, ...], tuple[dict[str, object], ...]]:
        captures = self._capture_reference_selections()
        refs: list[NativeVirtualSnapshot] = []
        notices = []
        for captured in captures:
            status = captured.status
            if status.status != "ready" or status.previous_sha256 is not None:
                notices.append(status.describe())
            if captured.snapshot is not None:
                reference = status.selection.reference
                lines = reference.line_range
                refs.append(NativeVirtualSnapshot(
                    "saved/" + reference.path, captured.snapshot.content,
                    1 if lines is None else lines.start, None if lines is None else lines.end,
                    description="Writer-selected saved document: " + reference.path, writer_selected=True,
                ))
        self._reference_selections = tuple(item.status.selection for item in captures)
        # A range that changed or disappeared is no longer an admitted prior
        # source. The provider must not retain a now-revoked read grant.
        unavailable = frozenset(item.status.selection.reference for item in captures if item.status.status != "ready")
        if unavailable - self._unavailable_reference_grants:
            self._retire_provider()
        self._unavailable_reference_grants = unavailable
        return tuple(refs), tuple(notices)

    def _check(
        self, revision: int, *, writable: bool = False, preview: bool = False,
        state_revision: int | None = None, recovery_allowed: bool = False,
    ) -> None:
        if (
            self._closed or type(revision) is not int or revision != self._revision
            or (state_revision is not None and (
                type(state_revision) is not int or state_revision != self._state_revision
            ))
        ):
            raise OutlineStale("The current outline has changed. Reopen the current draft.")
        if not recovery_allowed and self._recovery is not None:
            raise OutlineError("Choose the recovered draft or current original before continuing.")
        if writable and self._evaluating:
            raise OutlineBusy(_EVALUATION_MESSAGE)
        if writable and self._writer is not None:
            raise OutlineBusy(_WRITE_MESSAGE)
        if preview and not self._preview:
            raise OutlineError("Open the outline preview first.")

    def _require_history_ready(self) -> None:
        if self._history_state == "pending":
            raise OutlineBusy("이전 대화를 불러오는 중입니다.")

    def _may_preview(self) -> bool:
        return self._preview or self._structure.preset is not None or not self._structure.blank or (
            self._guidance is not None and (bool(self._answers) or self._structure.preset is not None)
        )

    @contextmanager
    def _read(
        self, revision: int, *, preview: bool = False, state_revision: int | None = None,
        evaluating: bool = False,
    ) -> Iterator[None]:
        with self._guard:
            self._check(revision, writable=True, preview=preview, state_revision=state_revision)
            self._require_history_ready()
            if self._reader is not None:
                raise OutlineBusy("Plot is already preparing guidance.")
            self._reader = object()
            self._evaluating = evaluating
        try:
            with self._plot_execution_scope():
                yield
        finally:
            with self._guard:
                self._reader = None
                self._evaluating = False

    @contextmanager
    def _write(
        self, revision: int, *, preview: bool = False, state_revision: int | None = None,
    ) -> Iterator[None]:
        with self._guard:
            self._check(revision, writable=True, preview=preview, state_revision=state_revision)
            self._require_history_ready()
            if self._reader is not None:
                raise OutlineBusy("Wait for the current Plot request before starting another.")
            self._writer = object()
        try:
            with self._plot_execution_scope():
                yield
        finally:
            with self._guard:
                self._writer = None
                self._evaluating = False

    def _admit_history(
        self, record_id: str, answer_id: str | None, *, work_key: str, repeat_author: bool = False,
        directive_id: str | None = None, execution_kind: str | None = None,
    ) -> bool:
        if len(self._history_refs) >= MAX_OUTLINE_HISTORY_REFS:
            self._persistence_notices["recovery"] = OutlinePersistenceNotice(
                "recovery", "history_limit", "The outline History reference limit was reached.", False,
            )
            return False
        self._history_refs.append(OutlineHistoryRef(
            record_id, answer_id, False, False, work_key, repeat_author=repeat_author, directive_id=directive_id,
            execution_kind=execution_kind,
        ))
        self._state_revision += 1
        return True

    @contextmanager
    def capture_plot_responses(
        self, responses: list[tuple[str, OutlineGuidance]], *, on_execution: _PlotExecutionObserver | None = None,
    ) -> Iterator[None]:
        """Expose accepted replies and actual provider entry to the owning job."""
        token = _plot_responses.set((self, responses, on_execution))
        try:
            yield
        finally:
            _plot_responses.reset(token)

    def capture_plot_execution(self) -> Callable[[], AbstractContextManager[None]]:
        """Capture one UI job's execution values before transferring it to a worker."""
        context = self._capture_execution() if self._capture_execution is not None else nullcontext()

        @contextmanager
        def bind() -> Iterator[None]:
            token = _plot_execution.set(self)
            try:
                with context:
                    yield
            finally:
                _plot_execution.reset(token)

        return bind

    @contextmanager
    def _plot_execution_scope(self) -> Iterator[None]:
        if _plot_execution.get() is self:
            yield
        else:
            with self.capture_plot_execution()():
                yield

    @asynccontextmanager
    async def _receive(
        self, request: OutlineRequest, *, admitted: Callable[[str | None], None] | None = None,
    ) -> AsyncIterator[_OutlineResult]:
        with self._plot_execution_scope():
            lease = self._provider_lease() if self._provider_lease is not None else nullcontext()
            async with lease:
                async with self._receive_admitted(request, admitted=admitted) as result:
                    yield result

    @asynccontextmanager
    async def _receive_admitted(
        self, request: OutlineRequest, *, admitted: Callable[[str | None], None] | None = None,
    ) -> AsyncIterator[_OutlineResult]:
        if not request.writer_task.get("work_id"):
            request = replace(request, writer_task={**request.writer_task, "work_id": self._provider_work_id})
        context = self._record_call(request) if self._record_call is not None else nullcontext(None)
        try:
            with context as recording:
                record_id = getattr(recording, "record_id", None)
                if admitted is not None:
                    with self._commit_guard():
                        admitted(record_id)
                captured = _plot_responses.get()
                if captured is not None and captured[0] is self and captured[2] is not None:
                    captured[2](request, record_id)
                try:
                    try:
                        if recording is None:
                            response = await self._provider(request)
                        else:
                            response = await self._provider(request, observer=recording.observe)
                    except AdvisoryResponseTimeout:
                        raise
                    except AdvisoryProviderSelectionUnavailable as error:
                        raise OutlineSelectionUnavailable(str(error), choice=error.choice) from error
                    except (OSError, RuntimeError, ValueError) as error:
                        if isinstance(error, OutlineUnavailable):
                            raise
                        message = None
                        if isinstance(error, AdvisoryReviewSchemaError):
                            message = quality_response_error(request, error.candidate)
                        unavailable = OutlineUnavailable(
                            message or "Plot could not complete the request. You can continue editing."
                        )
                        _copy_failure_notes(error, unavailable)
                        raise unavailable from None
                    delivered = ()
                    if isinstance(response, OutlineProviderResult):
                        delivered = response.delivered
                        response = response.response
                    validate_response(request, response)
                    request.reference_index.validate_delivered(delivered)
                    require_current = getattr(recording, "require_current", None)
                    if callable(require_current):
                        require_current()
                    wire_response = None
                    if request.phase in (OutlinePhase.GUIDE, OutlinePhase.REVIEW):
                        wire_response = response
                        response = dict(response)
                        if request.phase is OutlinePhase.GUIDE:
                            if request.payload["action"].get("kind") != "continue_applied":
                                response["continuity_basis"] = continuity_keys(response["continuity_basis"])
                        else:
                            evaluation = dict(response["evaluation"])
                            assessments = evaluation.pop("scope_assessments")
                            response["evaluation"] = evaluation
                            response["scope_assessments"] = [] if assessments is None else [
                                dict(row, section=scope) for scope, row in assessments.items()]
                    result = _OutlineResult(response, record_id=record_id, wire_response=wire_response)
                    yield result
                except BaseException as error:
                    # The thread may already contain this failed turn. Its
                    # delivery ledger cannot be reused by the next request.
                    if request.phase is not OutlinePhase.APPLIED_REVIEW and not request.payload.get("isolated_review"):
                        self._retire_failed_provider(error)
                    raise
                if recording is not None:
                    recording.finish("completed", response=result.history_response())
                    result.response_metadata = getattr(recording, "response_metadata", None)
                displayed = result.displayed
                if displayed is not None and displayed.response_metadata is not None:
                    metadata = getattr(recording, "response_metadata", None)
                    try:
                        with self._commit_guard(), self._guard:
                            updated = replace(
                                displayed, response_metadata=metadata or displayed.response_metadata,
                                response_record_id=result.record_id, response_id=result.record_id or uuid4().hex,
                            )
                            if self._guidance is displayed:
                                self._guidance = updated
                            key = result.displayed_work_key or self._work_key()
                            if self._work_guidance.get(key) is displayed:
                                self._work_guidance[key] = updated
                    except OutlineUnavailable:
                        return
                    captured = _plot_responses.get()
                    if captured is not None and captured[0] is self:
                        captured[1].append((request.phase.value, updated))
        except AdvisoryResponseTimeout as error:
            raise OutlineUnavailable(str(error)) from error

    def _record_evaluation_failure(
        self, revision: int, state: int | None, message: str, *, action: dict[str, object] | None,
        selection_unavailable: bool = False, admission_notice: str | None = None,
        evaluating_completion: _AutoCompletion | None = None,
    ) -> None:
        try:
            with self._commit_guard(), self._guard:
                if not self._closed and revision == self._revision and state == self._state_revision:
                    # Admission already made the evaluation pending. A later
                    # author decision must not be overwritten by this failure.
                    self._notice = message
                    feedback = self._pending_feedback.get(action.get("proposal_id")) if action is not None and action.get("kind") == "applied" else None
                    if (not selection_unavailable and feedback is not None
                            and feedback.required_before == 1 and not self._work_paused):
                        self._notice = "반영 후 필수 작업의 해결을 확인하지 못했습니다. " + _MANUAL_REVIEW_MESSAGE
                    if admission_notice is not None:
                        self._notice = " ".join(filter(None, (self._notice, admission_notice)))
                    if self._evaluating and self._review is not None:
                        failed = replace(self._review, evaluation_needs_refresh=True, evaluation_failed=True)
                        if failed != self._review:
                            self._review = failed
                            self._state_revision += 1
                    if evaluating_completion is not None:
                        self._refresh_auto_evaluation(evaluating_completion)
        except OutlineUnavailable:
            pass

    def _record_rejection(self, revision: int, error: ValueError) -> NoReturn:
        try:
            with self._commit_guard(), self._guard:
                if not self._closed and revision == self._revision:
                    self._notice = str(error)
        except OutlineUnavailable:
            pass
        raise _outline_rejection(error) from None

    def _record_unavailable(self, revision: int, error: OutlineUnavailable) -> None:
        try:
            with self._commit_guard(), self._guard:
                if not self._closed and revision == self._revision:
                    self._notice = (
                        str(error) if isinstance(error, OutlineSelectionUnavailable)
                        or isinstance(error.__cause__, AdvisoryResponseTimeout)
                        else "Plot could not complete the request. You can continue editing."
                    )
        except OutlineUnavailable:
            pass

    def _record_edit(self, original: str, units: tuple[SourceUnit, ...], reply: dict[str, object],
                     *, history_record_id: str | None = None) -> None:
        edit = reply["edit"]
        proposal = None
        if edit is not None:
            unit = next(value for value in units if value.id == edit["source_id"])
            replacement = edit["replacement"]
            amended = edited_source(original, unit, replacement)
            _validate_text(amended)
            proposal = (
                OutlineEdit(uuid4().hex, reply["message"], unit.text, replacement, unit.section,
                            "replace", _digest(original), self._revision), amended,
            )
        self._store_proposal(proposal, history_record_id=history_record_id)
        self._guidance = OutlineGuidance(reply["message"], None, response_metadata=ResponseMetadata())

    def _guide_proposal(self, reply: dict[str, object], units: tuple[SourceUnit, ...]) -> tuple[OutlineEdit, str] | None:
        suggestion = reply["suggested_preset"]
        item = reply["proposal"]
        if self._structure.preset is None and suggestion is not None:
            item = suggestion["proposal"]
        if item is None:
            return None
        action = item["operation"]
        preset = None
        basis = self._text
        if self._structure.preset is None:
            if not self._structure.blank or suggestion is None:
                raise OutlineError("A new outline proposal requires its suggested preset.")
            preset = OutlinePreset(suggestion["preset"])
            basis = blank_outline_with_preset(basis, preset)
        if action in ("create_section", "create_group", "create_record", "set_field", "upgrade_structure"):
            change = structured_edit(basis, item)
            section, original, replacement, result = change.scope, change.original, change.replacement, change.text
        else:
            replacement = item["replacement"]
            original = ""
            if action == "append":
                section = item["section"]
                result = append_to_section(basis, suggested_destination(section, item["detail"]), replacement)
            else:
                unit = next(value for value in units if value.id == item["source_id"])
                section = unit.section
                original = unit.text
                result = edited_source(self._text, unit, replacement)
        _validate_text(result)
        if result == self._text:
            return None
        return (
            OutlineEdit(uuid4().hex, item["reason"], original, replacement, section,
                        action, _digest(self._text), self._revision, preset), result,
        )

    def _waiting_reply_scope(self, request: OutlineRequest) -> str | None:
        expected = request.payload.get("waiting_draft_proposal_id")
        if expected is None:
            return None
        proposal = self._awaited_proposal(self._waiting_applied_review())
        if (proposal is not None and proposal.id == expected
                and proposal.edit.section == request.payload["waiting_draft_scope"]):
            return proposal.edit.section
        return None

    def _work_transition_scope(self, work_key: str, review: OutlineReviewState) -> str | None:
        kind, _, identity = work_key.partition(":")
        if kind == "scope":
            return identity
        return next((todo.scope for todo in review.todos if todo.id == identity), None)

    def _admit_guide_result(
        self, raw: dict[str, object], request: OutlineRequest, units: tuple[SourceUnit, ...],
        additional_refused: frozenset[str] = frozenset(),
    ) -> tuple[dict[str, object], frozenset[str], tuple[OutlineEdit, str] | None, dict[str, str]]:
        previous = self._review or OutlineReviewState()
        working = previous.working_context
        author_input = request.payload["author_input"]
        if request.payload["action"].get("kind") == "continue_applied":
            raw = _continuation_guidance(raw, previous)
        protected = frozenset(idea.id for idea in working.ideas if idea.status != "pending")
        refused = set(additional_refused | invalid_idea_effects(raw["context_updates"], author_input, protected))
        invalid = invalid_guide_findings(previous, self._structure, self._text, raw)
        refused.update(invalid)
        premises = {key for item in raw["dependencies"] for key in item["requires"]}
        effect = "suggested_preset" if self._structure.preset is None else "proposal"
        dependencies: dict[str, frozenset[str]] = {}
        # Source-qualified authority and an existing continuity basis can qualify
        # themselves. Their dependent effects still need a declaration.
        certified = {"continuity_basis"}
        waiting_scope = self._waiting_reply_scope(request)
        replacement_evidence = (raw["proposal"] or {}).get("author_evidence")
        verified_replacement = valid_current_author_quote(replacement_evidence, author_input)
        replacement_quotes = tuple(
            row["author_evidence"] for row in raw.get("requested_drafts", [])
            if row["scope"] == waiting_scope and valid_current_author_quote(row["author_evidence"], author_input)
        )
        if verified_replacement:
            replacement_quotes += (replacement_evidence,)
        if raw["work_transition"] is not None:
            routing = raw["work_transition"]
            target = self._work_transition_scope(routing["work_key"], previous)
            if (waiting_scope is not None and target is not None and within_scope(waiting_scope, target)
                    and replacement_quotes and not valid_current_author_quote(
                        routing["author_evidence"], author_input, independent_of=replacement_quotes,
                    )):
                refused.add("work_transition")
                raw = {**raw, "focus": previous.current_section, "detail": None}
            if "work_transition" not in refused:
                certified.add("work_transition")
                self._check_routing_evidence(raw, author_input, refused)
        if raw["author_scope"] is not None:
            proof = raw["author_scope"]
            certified.add("author_scope")
            if not valid_current_author_quote(proof["author_evidence"], author_input):
                refused.add("author_scope")

        if "switch" in premises and raw["switch"] is not None and self._switch_from(raw["switch"], author_input) is None:
            refused.add("switch")
        if raw["continuity_basis"] and any(version is None for _, version in self._basis_versions(raw["continuity_basis"])):
            refused.add("continuity_basis")
        requested_focus = request.payload["focus_requested"]
        try:
            candidate = self._guide_proposal(raw, units)
        except (OutlineError, ValueError, StopIteration):
            refused.add(effect)
            candidate = None
        if raw["proposal"] is not None and candidate is None:
            refused.add("proposal")
        if candidate is not None:
            if raw["continuity_basis"]:
                dependencies[effect] = frozenset(("continuity_basis",))
            draft = inspect_outline(candidate[1])
            original = field_inventory(self._structure)
            edited = field_inventory(draft)
            changed = {key for key in original.keys() | edited.keys() if original.get(key) != edited.get(key)}
            if not self._structure.structured:
                original_sections = {section.key: section.text.strip() for section in self._structure.sections}
                edited_sections = {section.key: section.text.strip() for section in draft.sections}
                changed.update(key for key in original_sections.keys() | edited_sections.keys()
                               if original_sections.get(key) != edited_sections.get(key))
            scope = candidate[0].section or "overall"
            changed.add(scope)
            pending_replacement = waiting_scope is not None and waiting_scope in changed
            scoped_replacement = pending_replacement and changed == {waiting_scope} and verified_replacement
            if (pending_replacement or replacement_evidence is not None) and not scoped_replacement:
                refused.add(effect)
            if scoped_replacement and (raw["work_transition"] is None or "work_transition" in refused):
                # The offer may live in a different field without changing the
                # active work's selection, even when it has no selected scope.
                raw = {**raw, "focus": previous.current_section, "detail": None}
            withdrawal = raw.get("withdraw_draft_request")
            if scoped_replacement and withdrawal is not None:
                raw = {**raw, "withdraw_draft_request": None}
                if withdrawal["scope"] == waiting_scope and valid_current_author_quote(
                    withdrawal["author_evidence"], author_input, independent_of=(replacement_evidence,),
                ):
                    # Independent evidence for both actions leaves their final intent unresolved.
                    refused.add(effect)
            if (not scoped_replacement and requested_focus is not None and (self._structure.structured
                    or request.payload["action"].get("source") == "author_transition"
                    or request.payload["action"].get("kind") == "continue_applied"
                    or candidate[0].kind in ("create_section", "create_group", "create_record", "set_field", "upgrade_structure"))
                    and any(not within_scope(key, requested_focus) for key in changed)):
                refused.add(effect)
            omitted = omitted_optional_scopes(previous.todos, self._structure)
            if any(self._structure.is_deferred(key) or scope_is_omitted(key, omitted) for key in changed):
                refused.add(effect)
            foreign = self._foreign_proposal_sections(draft)
            direct_scope = requested_focus not in (None, "overall") and all(
                within_scope(section, requested_focus) for section in foreign
            )
            if raw["author_scope"] is not None or (foreign and not direct_scope):
                proof = raw["author_scope"]
                dependencies[effect] = dependencies.get(effect, frozenset()) | {"author_scope"}
                if (proof is None or foreign != {proof["scope"]}
                        or any(not within_scope(target, proof["scope"]) for target in changed)):
                    refused.add(effect)
        while True:
            admitted, held = admit_guide(
                raw, refused, prior_questions=working.open_questions,
                prior_review_recommendation=previous.review_recommendation,
                required=dependencies, certified=frozenset(certified),
            )
            proposal = None if effect in held else candidate
            can_recommend = "recommendation" in premises and admitted["recommendation"] is not None
            verify_basis = "continuity_basis" in premises and bool(admitted["continuity_basis"])
            if admitted["work_transition"] is not None:
                _, retained, _ = self._routing_facts(admitted, raw, author_input)
                # Routing publishes the selected operation and qualified
                # origin findings. Other results cannot support that operation.
                failures = premises - retained - {"work_transition", "evaluation_request"} - refused
                if not failures:
                    return admitted, held, None, invalid
                refused.update(failures)
                continue
            if proposal is None and not can_recommend and not verify_basis:
                return admitted, held, None, invalid
            projected, skipped = update_review(
                previous, self._structure, self._text, admitted, author_input,
                requested_focus=requested_focus, revision=self._state_revision,
            )
            failures = set()
            if any(version is None for _, version in self._basis_versions(admitted["continuity_basis"], projected)):
                failures.add("continuity_basis")
            if proposal is not None and (
                "continuity_basis" in failures or request.payload["continuity"]["unavailable_overflow"]
                or self._invalid_projected_proposal(proposal, projected, admitted["focus"], author_input,
                                                    requested_focus, skipped)
            ):
                failures.add(effect)
            if can_recommend and not guide_recommendation_matches(admitted["recommendation"], previous, projected):
                failures.add("recommendation")
            if not failures:
                return admitted, held, proposal, invalid
            refused.update(failures)

    def _foreign_proposal_sections(self, replacement: OutlineStructure) -> frozenset[str]:
        preset = self._structure.preset
        if preset is None:
            return frozenset()
        current = {section.key for section in self._structure.sections}
        return frozenset(
            section.key for section in replacement.sections
            if section.key not in current and section.key not in PRESET_SECTIONS[preset]
        )

    def _check_routing_evidence(
        self, reply: dict[str, object], answer: str | None, refused: set[str],
    ) -> None:
        routing = reply["work_transition"]
        routing_quotes = tuple(filter(None, (routing["author_evidence"], routing["continuation_input"])))
        updates = reply["context_updates"]
        pending = (
            *((f"idea:{i}", item) for i, item in enumerate(updates["ideas"])),
            *((f"idea:{identity}", item) for identity, item in updates["existing_ideas"].items() if item is not None),
        )
        for key, item in pending:
            if item["status"] in ("confirmed", "rejected") and not valid_current_author_quote(
                item["author_evidence"], answer, independent_of=routing_quotes,
            ):
                refused.add(key)

    def _routing_facts(
        self, reply: dict[str, object], original: dict[str, object], answer: str | None,
    ) -> tuple[OutlineReviewState | None, frozenset[str], bool]:
        previous = self._review or OutlineReviewState()
        origin = next((todo for todo in previous.todos if todo.id == previous.current_todo_id), None)
        dispositions = reply["todo_dispositions"]
        if origin is None or origin.work_type != "decision" or not answer:
            return None, frozenset(), False
        disposition = dispositions.get(origin.id)
        if disposition is None or disposition["disposition"] != "resolved":
            return None, frozenset(), False
        routing = reply["work_transition"]
        updates = reply["context_updates"]
        routing_quotes = tuple(filter(None, (routing["author_evidence"], routing["continuation_input"])))

        def records_origin_choice(update: dict[str, object] | None) -> bool:
            if update is None or update["status"] not in ("confirmed", "rejected"):
                return False
            evidence = update["author_evidence"]
            return valid_current_author_quote(evidence, answer, independent_of=routing_quotes)

        # Scope-qualified explicit decision evidence is independent of routing.
        # An old valid draft quote alone cannot give a bare switch authority.
        context = previous.working_context
        new = [item for item in updates["ideas"] if records_origin_choice(item)]
        changed = {}
        for idea in context.ideas:
            update = updates["existing_ideas"].get(idea.id)
            changed[idea.id] = update if (
                idea.source_scope is not None and within_scope(idea.source_scope, origin.scope)
                and records_origin_choice(update)
            ) else None
        if not new and not any(changed.values()):
            return None, frozenset(), False
        supporting_scopes = tuple(scope for scope in (origin.scope, *origin.related_sections) if scope != "overall")
        assessments = [entry for entry in reply["scope_assessments"]
                       if any(within_scope(entry["section"], scope) for scope in supporting_scopes)]
        checked = {
            **reply, "work_transition": None, "focus": previous.current_section,
            "todo_dispositions": {key: value if key == origin.id else None for key, value in dispositions.items()},
            "scope_assessments": assessments,
            "affected_scopes": [],
            "context_updates": {"intent": None, "ideas": new, "existing_ideas": changed,
                                "open_questions": list(context.open_questions), "next_direction": None},
            "new_todos": [], "recommendation": None, "review_recommendation": previous.review_recommendation,
        }
        review, skipped = update_review(previous, self._structure, self._text, checked, answer,
                                  requested_focus=previous.current_section, revision=self._state_revision)
        kind, _, identity = reply["work_transition"]["work_key"].partition(":")
        if kind == "todo":
            omitted = omitted_optional_scopes(review.todos, self._structure)
            if not any(todo.id == identity and todo_status(todo, self._structure, omitted=omitted) is OutlineTodoStatus.OPEN
                       for todo in review.todos):
                return None, frozenset(), False
        resolved = any(todo.id == origin.id and todo.resolved for todo in review.todos)
        supported = {f"idea:{index}" for index, row in enumerate(original["context_updates"]["ideas"])
                     if any(row is accepted for accepted in new)}
        supported.update(f"idea:{key}" for key, row in changed.items() if row is not None)
        supported.update(f"assessment:{row['section']}" for row in assessments if row["section"] not in skipped)
        if resolved:
            supported.add(f"todo:{origin.id}")
        return review, frozenset(supported), not origin.resolved and resolved

    def _record_routing_facts(self, reply: dict[str, object], answer: str | None) -> None:
        review, _, verified = self._routing_facts(reply, reply, answer)
        if review is not None:
            self._review = review
            self._last_local_verified = verified

    def _invalid_projected_proposal(
        self, proposal: tuple[OutlineEdit, str], review: OutlineReviewState, reply_focus: str | None,
        answer: str | None, requested_focus: str | None, skipped: tuple[str, ...],
    ) -> bool:
        edit, replacement = proposal
        candidate = inspect_outline(replacement)
        original = field_inventory(self._structure)
        amended = field_inventory(candidate)
        changed = {key for key in original.keys() | amended.keys() if original.get(key) != amended.get(key)}
        dependencies = {edit.section or "overall", *changed}
        omitted = omitted_optional_scopes(review.todos, self._structure)
        return (
            any(within_scope(key, issue) or within_scope(issue, key) for key in dependencies for issue in skipped)
            or (not answer and any(
                record.status == "rejected" and record.edit.section == edit.section
                and record.edit.replacement == edit.replacement for record in self._proposal_history
            ))
            or any(scope_is_omitted(key, omitted) for key in dependencies)
            or (reply_focus is not None and (
                scope_is_omitted(reply_focus, omitted) or self._structure.is_deferred(reply_focus)
                and requested_focus != reply_focus and review.current_section != reply_focus
            ))
        )

    def _record_guidance(
        self, reply: dict[str, object], focus: str | None, answer: str | None,
        *, full: bool = False, action: dict[str, object] | None = None,
        history_record_id: str | None = None, basis_overflow: bool = False,
        proposal: tuple[OutlineEdit, str] | None = None, held: frozenset[str] = frozenset(),
        admission_notice: str | None = None, invalid_effects: dict[str, str] | None = None,
        entered_work: str = "scope:overall", waiting_replacement_scope: str | None = None,
    ) -> None:
        requested_focus = focus
        self._discussion_restored = False
        previous = self._review or OutlineReviewState()
        invalid_effects = invalid_effects or {}
        preflight_scopes = tuple(invalid_effects.values())
        review, skipped = update_review(
            previous, self._structure, self._text, reply, answer, requested_focus=requested_focus,
            full=full, revision=self._state_revision,
            unconfirmed_impacts=(scope for effect, scope in invalid_effects.items() if effect.startswith("impact:")),
        )
        review_skipped = (*skipped, *preflight_scopes)
        if full:
            self._review = review
            message = reply["message"]
            if skipped:
                reason = reply["evaluation"]["reason"]
                self._notice = (
                    f"Plot의 전체 개요 평가가 아직 완료되지 않았습니다. {reason} "
                    "대화에서 전체 개요를 다시 평가해 달라고 요청할 수 있습니다."
                )
                message = self._notice
            if admission_notice is not None:
                self._notice = " ".join(filter(None, (self._notice, admission_notice)))
                message += "\n\n" + admission_notice
            display = None if skipped else full_review_display(
                previous, review, self._structure,
                current_review_scopes(previous, self._structure, previous.current_todo_id),
                reply, admission_notice,
            )
            self._guidance = OutlineGuidance(
                message, None, response_metadata=None if skipped else ResponseMetadata(), review=display,
            )
            return
        focus = review.current_section or reply["focus"]
        if self._structure.structured:
            destination_ = Destination(focus) if focus is not None and focus != "overall" and is_current_scope(
                focus, self._structure,
            ) else None
        else:
            destination_ = (
                suggested_destination(focus, reply["detail"] if reply["focus"] == focus else None)
                if focus in ALL_SECTION_TITLES else None
            )
        if proposal is not None:
            edit, replacement = proposal
            candidate = inspect_outline(replacement)
            original_values = field_inventory(self._structure)
            changed = [target for target in candidate.targets if target.kind == "field" and
                       target.start is not None and original_values.get(target.key) != target.text]
            dependencies = {edit.section or "overall", *(target.key for target in changed)}
            invalid = any(within_scope(key, issue) or within_scope(issue, key) for key in dependencies for issue in skipped)
            if invalid or any(record.status == "rejected" and record.edit.section == edit.section
                                  and record.edit.replacement == edit.replacement and not answer for record in self._proposal_history):
                skipped = (*skipped, edit.section or "overall")
                proposal = None
        if (
            requested_focus is not None and proposal is not None
            and (waiting_replacement_scope is None or proposal[0].section != waiting_replacement_scope)
            and (self._structure.structured or (action is not None and action.get("source") == "author_transition")
                 or proposal[0].kind in (
                "create_section", "create_group", "create_record", "set_field", "upgrade_structure",
            ))
            and not within_scope(proposal[0].section or "overall", requested_focus)
        ):
            skipped = (*skipped, proposal[0].section or "overall")
            proposal = None
        provider_text = "message" not in held or reply["question"] is not None
        if (reply["focus"] is not None and self._structure.is_deferred(reply["focus"])
                and requested_focus != reply["focus"] and review.current_section != reply["focus"]):
            destination_ = None
            message, question = "That section is deferred. Continue with another part of the outline.", None
            proposal = None
            provider_text = False
        else:
            message, question = reply["message"], reply["question"]
        omitted = omitted_optional_scopes(review.todos, self._structure)
        proposal_omitted = False
        if proposal is not None and omitted:
            proposal_omitted = scope_is_omitted(proposal[0].section or "overall", omitted)
            if not proposal_omitted and self._structure.structured:
                current = field_inventory(self._structure)
                proposed = field_inventory(inspect_outline(proposal[1]))
                # Group and section proposals can write children whose field
                # identities differ from the proposal's parent scope.
                proposal_omitted = any(
                    current.get(key) != value and scope_is_omitted(key, omitted)
                    for key, value in proposed.items()
                )
        focus_omitted = reply["focus"] is not None and scope_is_omitted(reply["focus"], omitted)
        if proposal_omitted or focus_omitted:
            proposal, destination_, question = None, None, None
            message = "This optional target is intentionally omitted. Reopen its writing decision before developing it."
            provider_text = False
        known = {todo.id for todo in previous.todos}
        discovered = tuple(todo for todo in review.todos if todo.id not in known
                           and scope_excess_current(todo, self._structure))
        if discovered:
            labels = tuple(dict.fromkeys(self._structure.target(todo.scope).label for todo in discovered))
            message += "\n\nScope-excess confirmation required. Review the exact excerpts and writing guidance in Items and TODOs: " + ", ".join(labels)
        suggested = reply["suggested_preset"]
        suggestion = None if suggested is None else OutlinePresetSuggestion(
            OutlinePreset(suggested["preset"]), suggested["reason"],
        )
        switch = self._switch_from(reply["switch"], answer)
        self._review = review
        tested = {item.assessment.section for item in review.scope_reviews if
                  item.reviewed_revision == self._state_revision and item.outline_sha256 == _digest(self._text)}
        resolved = {todo.id for todo in previous.todos if not todo.resolved} - {
            todo.id for todo in review.todos if not todo.resolved}
        self._last_local_verified = bool(tested or resolved)
        feedback = self._pending_feedback.get(action.get("proposal_id")) if action is not None else None
        if feedback is not None and action["kind"] == feedback.action:
            expected = self._feedback_scopes(feedback)
            invalid = any(within_scope(scope, issue) or within_scope(issue, scope)
                          for scope in expected for issue in review_skipped)
            # A successfully received discussion is feedback even if Plot
            # leaves the question unresolved. Only actual state judgments can
            # qualify the independent last-required-work evaluation trigger.
            self._last_feedback_valid = not invalid
            self._last_local_verified = (feedback.action == "applied" and not invalid and (
                feedback.todo_id in resolved or any(within_scope(scope, item) or within_scope(item, scope)
                                                    for scope in expected for item in tested)))
        basis_keys = reply["continuity_basis"]
        concrete_target = review.current_section or (proposal[0].section if proposal is not None else None)
        if concrete_target not in (None, "overall") and is_current_scope(concrete_target, self._structure):
            basis_keys = (*basis_keys, "scope:" + concrete_target)
        basis = self._basis_versions(basis_keys)
        if basis_overflow:
            self._notice = "이전 근거 중 확인할 수 없는 항목이 많아 새 문안을 보류했습니다. 사용한 원문이나 확정 결정을 다시 확인하세요."
            message += "\n\n" + self._notice
            proposal = None
        elif proposal is not None and any(digest is None for _, digest in basis):
            unavailable = self._basis_changes(basis)
            self._notice = " ".join(item["reason"] for item in unavailable)
            message += "\n\n" + self._notice + " 이 근거가 필요한 문안은 보류했습니다."
            proposal = None
        self._expire_proposals()
        work_key = self._guide_work_key(entered_work)
        self._store_proposal(proposal, history_record_id=history_record_id, continuity_basis=basis, work_key=work_key)
        all_skipped = tuple(dict.fromkeys((*skipped, *preflight_scopes)))
        if all_skipped:
            self._notice = "원문 또는 현재 작업에 적용할 수 없는 결과: " + ", ".join(all_skipped)
            message += "\n\n" + self._notice
        admission_notices = tuple(dict.fromkeys(filter(None, (
            admission_notice, held_results_notice(held) if held else None,
        ))))
        if admission_notices:
            self._notice = " ".join(admission_notices)
            message += "\n\n" + "\n\n".join(admission_notices)
        question_kind = question["kind"] if question is not None else None
        question_text = question["text"] if question is not None else None
        if proposal is not None and question is None:
            label = scope_label(proposal[0].section or "overall", structured=self._structure.structured)
            question_kind = "proposal_guide"
            question_text = f"{label}의 다른 표현을 보고 싶거나 직접 쓴 문장이 있다면 보내 주세요."
        output_work = work_key if entered_work == "scope:overall" else entered_work
        self._guidance = OutlineGuidance(
            message, question_text, destination_, ResponseMetadata() if provider_text else None,
            work_key=output_work if provider_text and output_work != "scope:overall" else None,
        )
        if not basis_overflow:
            todo_basis = self._todo_basis(work_key, previous) if provider_text else None
            self._work_guidance[work_key] = self._guidance
            self._continuations[work_key] = OutlineContinuation(
                work_key, history_record_id, question_kind, FIELD_SPEC_REVISION, basis, todo_basis,
            )
        dialogue = {"role": "plot", "text": message + ("\n" + question_text if question_text else ""), "work_key": work_key}
        if history_record_id is not None:
            dialogue["history_record_id"] = history_record_id
        self._dialogue.append(dialogue)
        self._preset_suggestion = suggestion
        self._switch = switch

    def _switch_from(
        self, proposal: dict[str, object] | None, answer: str | None,
    ) -> tuple[OutlinePresetSuggestion, str] | None:
        if proposal is None or not all(
            proposal[key] is True for key in ("purpose_changed", "current_unsuitable", "alternative_better")
        ):
            return None
        preset, evidence = OutlinePreset(proposal["preset"]), proposal["evidence"]
        if not evidence.strip() or (evidence not in self._text and evidence not in (answer or "")):
            return None
        identity = " ".join(evidence.split()).casefold()
        declined = self._declined.get(preset)
        if declined is not None and (
            declined.evidence in identity or identity in declined.evidence or evidence in declined.text
            or any(evidence in line for line in tuple(self._answers.values())[:declined.answer_count])
        ):
            return None
        return OutlinePresetSuggestion(preset, proposal["reason"], uuid4().hex), identity


def _outline_rejection(error: ValueError, message: str | None = None) -> OutlineError:
    rejection = OutlineError(str(error) if message is None else message)
    _copy_failure_notes(error, rejection)
    return rejection


def _copy_failure_notes(error: BaseException, target: BaseException) -> None:
    for note in getattr(error, "__notes__", ()):
        target.add_note(note)


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _validate_text(text: str) -> None:
    if type(text) is not str or "\0" in text or len(text.encode("utf-8")) > MAX_VIEWER_UTF8_BYTES:
        raise OutlineError("The outline text exceeds the supported editing limits.")


def _validate_turn_input(text: str) -> None:
    if type(text) is not str or not text.strip() or "\0" in text or len(text.encode("utf-8")) > _MAX_TURN_INPUT:
        raise OutlineError("Enter an outline reply within the supported length.")
