"""Build a reviewed artifact proposal for collaboration codec tests."""

from __future__ import annotations

from story_writing_agents.artifact_proposals import artifact_review_specialists
from story_writing_agents.conversations import (
    ArtifactReviewReply,
    ArtifactReviewedProposal,
    CollaborationSpecialistAssessment,
)
from tests.artifacts.proposal_fixture import _combined_candidate
from tests.collaboration_contract_fixture import DIGEST_A


def _reviewed_artifact_proposal() -> ArtifactReviewedProposal:
    from story_writing_agents.review_contracts import FinalReviewEvidence, ReviewTarget, ReviewTargetKind
    _base, candidate, _projected = _combined_candidate()
    mandatory = artifact_review_specialists(candidate.mandatory_review_domains)
    disclosed = artifact_review_specialists(candidate.disclosed_review_domains)
    # Pure codec fixture; this record is not a Host-issued Apply capability.
    final_evidence = FinalReviewEvidence(candidate.candidate_id, candidate.candidate_revision,
        candidate.candidate_digest, "task_a", 1,
        (ReviewTarget("candidate", ReviewTargetKind.CANDIDATE, candidate.candidate_id, str(candidate.candidate_revision),
                      candidate.candidate_digest, candidate.candidate_digest, candidate.candidate_digest, True),),
        DIGEST_A, DIGEST_A, DIGEST_A, disclosed,
        tuple(f"artifact_reply_{ordinal}" for ordinal in range(1, len(disclosed) + 1)))
    return ArtifactReviewedProposal.create(
        proposal_id="reviewed_artifact",
        proposal_revision=1,
        candidate=candidate,
        session_id="session_a",
        conversation_id="conversation_a",
        turn_id="turn_a",
        step_id="step_a",
        base_tail_sequence=1,
        reviewed_tail_sequence=2,
        lead_judgment_event_id="artifact_judgment",
        synthesis_event_id="artifact_synthesis",
        consultation_proposal_id="artifact_consultation",
        consultation_proposal_revision=1,
        consultation_proposal_digest=DIGEST_A,
        mandatory_specialist_ids=mandatory,
        disclosed_specialist_ids=disclosed,
        reviews=tuple(
            ArtifactReviewReply(specialist_id=specialist_id, assignment_id=f'assignment_{ordinal}', reply_event_id=f'artifact_reply_{ordinal}', assessment=CollaborationSpecialistAssessment.SUPPORTS)
            for ordinal, specialist_id in enumerate(disclosed, start=1)
        ),
        unresolved_input_ids=(),
        rationale="The exact specialist set supports the candidate.",
        user_impact="The proposal remains review-only.",
        limitations="No Apply, artifact-write, or Git authority is granted.",
        grounding_evidence_ids=candidate.grounding_evidence_ids,
        final_review_evidence=final_evidence,
    )
