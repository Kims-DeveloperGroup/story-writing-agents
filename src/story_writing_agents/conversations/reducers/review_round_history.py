"""Stable identities for the review counter, separate from exact dispatch authority."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable

from ...artifact_proposals import ArtifactReviewCandidate
from ...specialist_routing import AuthoringScope, SpecialistAssignmentMode
from ...writing_artifacts import (
    ArtifactChangeSet,
    ArtifactCreateOperation,
    ArtifactDeleteOperation,
    ArtifactRenameOperation,
)
from ..event_contracts.artifact_reviews import ArtifactReviewCandidatePayload
from ..event_contracts.control_records import (
    CollaborationProviderCallPayload,
    CollaborationStepStatePayload,
)
from ..event_contracts.proposal_inputs import CollaborationAssignment, CollaborationInputRevision
from ..event_vocabulary import CollaborationInputKind, CollaborationInputState, CollaborationStepState
from ..events import CollaborationEvent, CollaborationProposal

_REFERENCE_KINDS = frozenset((
    CollaborationInputKind.CORE_DOCUMENT,
    CollaborationInputKind.MANUSCRIPT,
    CollaborationInputKind.WRITING_ARTIFACT,
))


def review_round_key(
    *,
    session_id: str,
    scope: AuthoringScope | None,
    assignments: tuple[CollaborationAssignment, ...],
    inputs: tuple[CollaborationInputRevision, ...],
    artifact_candidate: ArtifactReviewCandidate | None,
    history: Iterable[CollaborationEvent] = (),
) -> str | None:
    """Identify the actual candidate, approved review scope and stable task."""
    reviews = tuple(item for item in assignments if item.mode is SpecialistAssignmentMode.REVIEW)
    if not reviews:
        return None
    if scope is None:
        raise ValueError("a counted review requires an exact authoring task")

    by_id = {item.input_id: item for item in inputs}
    candidate_inputs = []
    obligations = []
    for assignment in reviews:
        basis = assignment.review_basis
        if basis is None:
            raise ValueError("a counted review requires concrete candidate inputs")
        candidate_inputs.extend(by_id[input_id] for input_id in basis.candidate_input_ids)
        references = _ordered_values(
            _input_identity(by_id[input_id]) for input_id in assignment.input_ids
            if by_id[input_id].kind in _REFERENCE_KINDS
        )
        # Criterion prose remains part of the exact proposal users confirm.
        # The counter has only independently pinned candidate and scope facts.
        obligations.append((assignment.specialist_id, references))

    candidate = _review_candidate_identity(session_id, candidate_inputs, artifact_candidate, history)

    value = (
        "specialist-review-round-v1",
        session_id,
        scope.task_id,
        scope.intent.value,
        candidate,
        tuple(sorted(scope.target_paths)),
        tuple(sorted(domain.value for domain in scope.domains)),
        _ordered_values(obligations),
    )
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def validate_review_round_key(
    proposal: CollaborationProposal, session_id: str, events: Iterable[CollaborationEvent],
    *,
    allow_external_document_candidate: bool = False,
) -> None:
    """Verify a disclosed counter key with the exact candidate, if present."""
    history = tuple(events)
    candidate = next(
        (event.payload.candidate for event in history
         if event.session_id == session_id
         and type(event.payload) is ArtifactReviewCandidatePayload
         and (event.payload.consultation_proposal_id, event.payload.consultation_proposal_revision,
              event.payload.consultation_proposal_digest) ==
             (proposal.proposal_id, proposal.proposal_revision, proposal.proposal_digest)),
        None,
    )
    try:
        key = review_round_key(
            session_id=session_id, scope=proposal.authoring_scope,
            assignments=proposal.assignments, inputs=proposal.basis.inputs,
            artifact_candidate=candidate, history=history,
        )
    except _ReviewCandidatesUnavailable as failure:
        binding = proposal.document_node
        if not allow_external_document_candidate or binding is None:
            raise
        local_event_ids = {event.event_id for event in history}
        external = {
            (f"artifact-candidate/{use.candidate.candidate_id}", use.candidate.candidate_digest)
            for use in binding.candidate_uses
            if use.candidate.candidate_event_id not in local_event_ids
        }
        if any((item.locator, item.revision_digest) not in external for item in failure.inputs):
            raise
        # Owner-local replay lacks the separately pinned source event. The
        # runtime verifies this key with whole-session history before dispatch.
        return
    if key != proposal.budget.review_key:
        raise ValueError("review counter key does not match the disclosed candidate and scope")


def review_rounds_started(events: Iterable[CollaborationEvent], review_key: str) -> int:
    """Count distinct review commitments started in validated durable history."""
    proposal_keys = set()
    starts = set()
    for event in events:
        value = event.payload
        owner = (event.session_id, event.conversation_id, event.step_id)
        if type(value) is CollaborationProposal and value.budget.review_key == review_key:
            proposal_keys.add((*owner, value.proposal_id, value.proposal_revision, value.proposal_digest))
        elif (type(value) is CollaborationStepStatePayload
              and value.state is CollaborationStepState.RUNNING):
            identity = (*owner, value.proposal_id, value.proposal_revision, value.proposal_digest)
            if identity in proposal_keys:
                starts.add(identity)
    return len(starts)


def unsubmitted_review_start(
    events: tuple[CollaborationEvent, ...], proposal: CollaborationProposal,
) -> CollaborationEvent | None:
    """Find the latest exact counted start with no durable provider-call facts."""
    if proposal.budget.review_key is None:
        return None
    started = next(
        (event for event in reversed(events)
         if _is_proposal_state(event, proposal, CollaborationStepState.RUNNING)),
        None,
    )
    if started is None or any(
        event.sequence > started.sequence
        and (event.session_id, event.conversation_id, event.step_id, event.turn_id)
        == (started.session_id, started.conversation_id, started.step_id, started.turn_id)
        and type(event.payload) is CollaborationProviderCallPayload
        for event in events
    ):
        return None
    return started


def review_start_is_pinned(
    events: tuple[CollaborationEvent, ...], proposal: CollaborationProposal,
) -> bool:
    """Check validated local recovery history for this exact prior review start."""
    started = unsubmitted_review_start(events, proposal)
    return started is not None and any(
        event.sequence > started.sequence
        and (event.session_id, event.conversation_id) == (started.session_id, started.conversation_id)
        and _is_proposal_state(event, proposal, CollaborationStepState.RECONFIRMATION_REQUIRED)
        for event in events
    )


def validate_current_review_start(
    proposal: CollaborationProposal,
    events: tuple[CollaborationEvent, ...],
    review_history: Iterable[CollaborationEvent],
) -> None:
    """Check a new start or preserve the earlier counted review on exact recovery."""
    budget = proposal.budget
    if budget.review_key is None:
        return
    starts = review_rounds_started(review_history, budget.review_key)
    if review_start_is_pinned(events, proposal):
        if budget.rounds_spent < starts <= budget.round_limit:
            return
    elif starts == budget.rounds_spent:
        return
    raise ValueError("review history changed before start; disclose a fresh proposal")


def _is_proposal_state(
    event: CollaborationEvent, proposal: CollaborationProposal, state: CollaborationStepState,
) -> bool:
    value = event.payload
    return (
        type(value) is CollaborationStepStatePayload
        and event.step_id == proposal.step_id
        and value.state is state
        and (value.proposal_id, value.proposal_revision, value.proposal_digest)
        == (proposal.proposal_id, proposal.proposal_revision, proposal.proposal_digest)
    )


class _ReviewCandidatesUnavailable(ValueError):
    def __init__(self, inputs: tuple[CollaborationInputRevision, ...]) -> None:
        super().__init__("an artifact review requires its exact candidate")
        self.inputs = inputs


def _review_candidate_identity(
    session_id: str,
    inputs: list[CollaborationInputRevision],
    artifact_candidate: ArtifactReviewCandidate | None,
    history: Iterable[CollaborationEvent],
) -> tuple:
    sources = _ordered_values(_input_identity(item) for item in inputs
                              if item.kind is not CollaborationInputKind.ARTIFACT_CANDIDATE)
    requested = {item for item in inputs if item.kind is CollaborationInputKind.ARTIFACT_CANDIDATE}
    if not requested:
        return ("source", sources)
    candidates = {
        (f"artifact-candidate/{candidate.candidate_id}", candidate.candidate_digest): candidate
        for event in history
        if event.session_id == session_id and type(event.payload) is ArtifactReviewCandidatePayload
        for candidate in (event.payload.candidate,)
    }
    if artifact_candidate is not None:
        locator = f"artifact-candidate/{artifact_candidate.candidate_id}"
        candidates[(locator, artifact_candidate.candidate_digest)] = artifact_candidate
    effects = []
    missing = []
    for item in requested:
        if item.state is not CollaborationInputState.PRESENT:
            raise ValueError("an artifact review candidate must be present")
        candidate = candidates.get((item.locator, item.revision_digest))
        if candidate is None:
            missing.append(item)
        else:
            effects.append(_artifact_path_effects(candidate.change_set))
    if missing:
        raise _ReviewCandidatesUnavailable(tuple(missing))
    artifact_effects = _ordered_values(effects)
    if not sources and len(artifact_effects) == 1:
        return ("artifact", artifact_effects[0])
    return ("materials", sources, artifact_effects)


def _input_identity(item: CollaborationInputRevision) -> tuple:
    # Conversation event IDs locate stored evidence. Equal captured bodies
    # retain the same counting key when disclosure creates a new event.
    locator = item.locator if item.kind in _REFERENCE_KINDS else None
    return (item.kind.value, locator, item.state.value, item.revision_digest, item.start_line, item.end_line)


def _artifact_path_effects(change_set: ArtifactChangeSet) -> tuple:
    effects = []
    for operation in change_set.operations:
        if isinstance(operation, ArtifactRenameOperation):
            effects.append((operation.source_path, operation.base_digest, None))
            effects.append((operation.destination_path, None, operation.projected_digest))
        elif isinstance(operation, ArtifactCreateOperation):
            effects.append((operation.path, None, operation.projected_digest))
        elif isinstance(operation, ArtifactDeleteOperation):
            effects.append((operation.path, operation.base_digest, None))
        else:
            effects.append((operation.path, operation.base_digest, operation.projected_digest))
    return _ordered_values(effects)


def _ordered_values(values: Iterable[tuple]) -> tuple:
    return tuple(sorted(set(values), key=_canonical))


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
