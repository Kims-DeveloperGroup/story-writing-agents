"""Build exact Apply and Commit decision requests for Lead fixtures."""

from __future__ import annotations

from story_writing_agents.conversations import (
    ArtifactApplicationDecision,
    ArtifactApplicationDecisionKind,
    StoryCommitDecisionRequest,
)
from story_writing_agents.git.story_commit_contracts import StoryCommitDecision


def _application_decision(
    turn: object,
    kind: ArtifactApplicationDecisionKind,
    *,
    revision_request: str | None = None,
) -> ArtifactApplicationDecision:
    request = turn.artifact_application_request  # type: ignore[attr-defined]
    assert request is not None, (turn.kind, turn.message, turn.validation_details)  # type: ignore[attr-defined]
    reviewed = request.reviewed_proposal
    application = request.application_request
    return ArtifactApplicationDecision(
        session_id=turn.session_id,  # type: ignore[attr-defined]
        conversation_id=turn.conversation_id,  # type: ignore[attr-defined]
        step_id=turn.step_id,  # type: ignore[attr-defined]
        confirmation_request_id=request.confirmation_request_id,
        reviewed_proposal_id=reviewed.proposal_id,
        reviewed_proposal_revision=reviewed.proposal_revision,
        reviewed_proposal_digest=reviewed.proposal_digest,
        candidate_id=application.candidate_id,
        candidate_revision=application.candidate_revision,
        candidate_digest=application.candidate_digest,
        application_id=application.application_id,
        application_request_digest=request.application_request_digest,
        kind=kind,
        revision_request=revision_request,
    )


def _commit_decision(
    applied: object,
    kind: StoryCommitDecision,
    *,
    confirmation_id: str = "commit_confirmation",
    revision_request: str | None = None,
) -> StoryCommitDecisionRequest:
    request = applied.commit_request  # type: ignore[attr-defined]
    assert request is not None
    reviewed = applied.request.reviewed_proposal  # type: ignore[attr-defined]
    return StoryCommitDecisionRequest(
        session_id=reviewed.session_id, conversation_id=reviewed.conversation_id,
        step_id=reviewed.step_id,
        confirmation_request_id=request.confirmation_request_id,
        application_result_event_id=request.application_result_event_id,
        candidate_id=request.candidate.candidate_id, request_digest=request.request_digest,
        confirmation_id=confirmation_id,
        kind=kind,
        revision_request=revision_request,
    )
