"""Pure schema-v2 collaboration projection and candidate validation tests."""

from __future__ import annotations
from story_writing_agents import editorial_scope as scopes
from tests.collaboration.editorial_fixture import scoped_editorial_history
from tests.plot_fixture import plot_fixture_index, plot_fixture_json, plot_fixture_payload, plot_fixture_reply, plot_fixture_source, plot_fixture_result

import json
from story_writing_agents.conversations import project_editorial_state, encode_collaboration_event
from tests.collaboration.editorial_fixture import editorial, editorial_history, editorial_append
import hashlib
import dataclasses
import inspect
import unittest
from dataclasses import replace
from typing import get_type_hints

from story_writing_agents.conversations import (COLLABORATION_READABLE_CONTEXT_POLICY,
    CONVERSATION_EVENT_SCHEMA_VERSION,
    CollaborationAppendError,
    CollaborationAppendFailure,
    CollaborationAppendReceipt,
    CollaborationAppendStatus,
    CollaborationAssignmentOutcomeKind,
    CollaborationConfirmationDecision,
    CollaborationConfirmationPayload,
    CollaborationEvent,
    CollaborationEventBatch,
    CollaborationEventKind,
    CollaborationEventStore,
    CollaborationExecutionOutcomeKind,
    CollaborationHistoryProjection,
    CollaborationInterruptionPayload,
    CollaborationInvocationKind,
    CollaborationLeadOutcomeFailureCode,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationMessagePayload,
    CollaborationNextAction,
    CollaborationProviderCallKind,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    CollaborationReadableContextPolicy,
    CollaborationReadableFieldKey,
    CollaborationStepKind,
    CollaborationStepState,
    CollaborationSynthesisOutcomeKind,
    CollaborationTerminalOutcomePayload,
    ConversationEvent,
    ConversationEventKind,
    project_collaboration_history,
    project_collaboration_readable_history,
    select_bounded_collaboration_context,
    validate_collaboration_candidate_batch,
    validate_collaboration_transition,
)

from story_writing_agents.conversations.event_vocabulary import CollaborationBudgetPolicy
from story_writing_agents.conversations.reducers.review_round_history import (
    review_round_key,
    review_rounds_started,
    validate_current_review_start,
)
from story_writing_agents.lead_preparation.lead_consultation_planning import current_review_budget
from story_writing_agents.runtime_resources.provider_call_accounting import LeadCallBudgetExceeded
from story_writing_agents.specialist_routing import (
    ArtifactReviewDomain, AuthoringActivity, AuthoringScope, AuthoringIntent, ReviewBasis, SpecialistAssignmentMode,
)

from tests.collaboration_contract_fixture import (ATTEMPT_ID,
    CHARACTER_CUSTODIAN,
    CONVERSATION_ID,
    DIGEST_B,
    LEAD,
    PROPOSAL_ID,
    REQUEST_EVENT_ID,
    REQUEST_ID,
    RUNTIME,
    SESSION_ID,
    USER,
    awaiting_history,
    batch_from_history,
    confirmed_history,
    executed_history,
    make_assignment,
    make_batch,
    make_draft,
    make_proposal,
    proposal_state,
    provider_call_drafts,
    replace_proposal,
    result_batch,
    retarget_batch,
    running_history,
    store_batch,
)


def _legacy_rejection_input_fixture():
    return ConversationEvent(schema_version=CONVERSATION_EVENT_SCHEMA_VERSION,
        session_id=SESSION_ID,
        conversation_id=CONVERSATION_ID,
        turn_id="legacy_turn",
        sequence=1,
        timestamp="2026-08-31T00:00:00+00:00",
        sender="user",
        recipient="lead_orchestrator",
        kind=ConversationEventKind.USER_MESSAGE,
        content="Legacy content.",
    )

def _state_draft(event_id, proposal, state, **changes):
    return make_draft(event_id, CollaborationEventKind.STEP_STATE, RUNTIME, USER,
        proposal_state(proposal, state, **changes),
    )

def _user_message_draft(event_id, text):
    return make_draft(event_id, CollaborationEventKind.MESSAGE, USER, LEAD,
        CollaborationMessagePayload(text),
    )

def _assert_invalid(test: unittest.TestCase,
    history: tuple[CollaborationEvent, ...],
    batch: CollaborationEventBatch,
    failure: CollaborationAppendFailure = CollaborationAppendFailure.INVALID_TRANSITION,
) -> None:
    with test.assertRaises(CollaborationAppendError) as raised:
        validate_collaboration_candidate_batch(history, batch)
    test.assertIs(raised.exception.failure, failure)


def _terminal_state_batch(history: tuple[CollaborationEvent, ...],
    proposal: object,
    state: CollaborationStepState,
) -> CollaborationEventBatch:
    result_event = next(event for event in reversed(history) if event.event_id == "execution_result"
    )
    return make_batch(history,
        f"batch_{state.value}",
        make_draft(f"notice_{state.value}",
            CollaborationEventKind.MESSAGE,
            RUNTIME,
            USER,
            CollaborationMessagePayload(f"Visible {state.value} notice."),
        ),
        _state_draft(f'state_{state.value}',
            proposal,
            state,
            execution_result_event_id=result_event.event_id,
        ),
    )


class CollaborationTransitionTests(unittest.TestCase):
    def test_all_legal_and_illegal_transition_pairs_are_exact(self) -> None:
        legal = {None: {CollaborationStepState.AWAITING_CONFIRMATION},
            CollaborationStepState.AWAITING_CONFIRMATION: {CollaborationStepState.CONFIRMED,
                CollaborationStepState.REJECTED,
                CollaborationStepState.SUPERSEDED,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.RECONFIRMATION_REQUIRED: {CollaborationStepState.CONFIRMED,
                CollaborationStepState.REJECTED,
                CollaborationStepState.SUPERSEDED,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.CONFIRMED: {CollaborationStepState.RUNNING,
                CollaborationStepState.RECONFIRMATION_REQUIRED,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.RUNNING: {CollaborationStepState.COMPLETED,
                CollaborationStepState.INTERRUPTED,
                CollaborationStepState.FAILED,
                CollaborationStepState.OUTCOME_UNKNOWN,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.COMPLETED: {CollaborationStepState.AWAITING_CONFIRMATION,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.REJECTED: {CollaborationStepState.AWAITING_CONFIRMATION,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.SUPERSEDED: {CollaborationStepState.AWAITING_CONFIRMATION,
                CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.INTERRUPTED: {CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.FAILED: {CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.OUTCOME_UNKNOWN: {CollaborationStepState.RECOVERY_REQUIRED,
            },
            CollaborationStepState.RECOVERY_REQUIRED: set(),
        }
        for previous in (None, *CollaborationStepState):
            for candidate in CollaborationStepState:
                with self.subTest(previous=previous, candidate=candidate):
                    if candidate in legal[previous]:
                        self.assertIs(validate_collaboration_transition(previous, candidate),
                            candidate,
                        )
                    else:
                        with self.assertRaises(ValueError):
                            validate_collaboration_transition(previous, candidate)
        with self.assertRaises(TypeError):
            validate_collaboration_transition("running", CollaborationStepState.FAILED)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            validate_collaboration_transition(None, "running")  # type: ignore[arg-type]


def _review_recovery_fixture():
    baseline = make_proposal(step_kind=CollaborationStepKind.SPECIALIST_ADVISORY)
    policy = CollaborationBudgetPolicy.REVIEW_ROUNDS_ONLY
    scope = AuthoringScope(
        AuthoringActivity.REVIEW, (), (ArtifactReviewDomain.PLOT_STRUCTURE,),
        "Review the supplied outline.", "review_recovery_task", 1, intent=AuthoringIntent.REVIEW_ONLY,
    )
    assignment = replace(
        baseline.assignments[0], mode=SpecialistAssignmentMode.REVIEW,
        review_basis=ReviewBasis(("input_outline",), "Review the exact supplied range."),
        max_physical_calls=None, budget_policy=policy,
    )
    return baseline, scope, assignment


class CollaborationBudgetAndOutcomeTests(unittest.TestCase):
    def test_first_second_and_third_round_boundaries_use_durable_lineage(self) -> None:
        history, first, _ = executed_history()
        history = store_batch(
            history,
            _terminal_state_batch(history, first, CollaborationStepState.COMPLETED),
        )
        second_assignments = tuple(replace(assignment, round=2) for assignment in first.assignments
        )
        second = make_proposal(proposal_id=PROPOSAL_ID, proposal_revision=2,
            assignments=second_assignments, inputs=first.basis.inputs,
            rounds_spent=1, physical_calls_spent=4,
        )
        request = proposal_state(second, CollaborationStepState.AWAITING_CONFIRMATION,
            confirmation_request_id="request_round_2",
        )
        batch = make_batch(
            history,
            "batch_round_2",
            make_draft("proposal_round_2", CollaborationEventKind.MESSAGE, LEAD, USER, second),
            make_draft("request_round_2_event", CollaborationEventKind.STEP_STATE, RUNTIME, USER, request),
        )
        projection = validate_collaboration_candidate_batch(history, batch)
        self.assertIsInstance(projection, CollaborationHistoryProjection)
        assert isinstance(projection, CollaborationHistoryProjection)
        self.assertEqual(projection.current_proposal, second)
        self.assertEqual(second.budget.rounds_spent, 1)
        with self.assertRaises(ValueError):
            make_proposal(rounds_spent=2)

        drift = make_proposal(proposal_id=PROPOSAL_ID, proposal_revision=2,
            assignments=second_assignments, inputs=first.basis.inputs,
            rounds_spent=1, physical_calls_spent=3,
        )
        drift_batch = make_batch(history,
            "batch_spent_drift",
            make_draft("proposal_spent_drift", CollaborationEventKind.MESSAGE, LEAD, USER, drift),
            _state_draft('request_spent_drift', drift,
                CollaborationStepState.AWAITING_CONFIRMATION, confirmation_request_id='request_spent_drift',
            ),
        )
        _assert_invalid(self, history, drift_batch)

        baseline, scope, assignment = _review_recovery_fixture()
        dispatch_history, _ = running_history(baseline)
        dispatch = next(event.to_draft() for event in dispatch_history if event.kind is CollaborationEventKind.ASSIGNMENT_DISPATCH)
        inputs = baseline.basis.inputs

        def start_review(session_history, conversation_id, selected_scope=scope, selected_inputs=inputs):
            budget, assignments = current_review_budget(
                session_id=SESSION_ID, scope=selected_scope, inputs=selected_inputs,
                assignments=(assignment,), history=session_history, physical_calls_spent=0,
                synthesis_required=False,
            )
            proposal = replace_proposal(
                baseline, proposal_id=conversation_id + "_proposal", budget=budget, assignments=assignments,
                authoring_scope=selected_scope, basis=replace(baseline.basis, inputs=selected_inputs),
            )
            confirmed, _ = confirmed_history(proposal)
            local_history = ()
            for batch_id in dict.fromkeys(event.batch_id for event in confirmed):
                batch = retarget_batch(batch_from_history(confirmed, batch_id), conversation_id)
                local_history = store_batch(local_history, batch)
            validate_current_review_start(proposal, local_history, session_history)
            started = make_batch(
                local_history, "batch_current_review_start",
                _state_draft("current_review_running", proposal, CollaborationStepState.RUNNING, execution_attempt_id=ATTEMPT_ID),
                replace(dispatch, payload=replace(
                    dispatch.payload, proposal_id=proposal.proposal_id, proposal_digest=proposal.proposal_digest,
                    assignment=assignments[0],
                )),
            )
            return proposal, store_batch(local_history, retarget_batch(started, conversation_id))

        review_a, first_start = start_review((), "review_a")
        review_b, second_start = start_review(first_start, "review_b")
        two_starts = (*first_start, *second_start)
        key = review_a.budget.review_key
        self.assertEqual(review_b.budget.review_key, key)
        self.assertEqual((review_a.assignments[0].round, review_b.assignments[0].round), (1, 2))
        self.assertEqual(review_rounds_started(two_starts, key), 2)
        with self.assertRaises(LeadCallBudgetExceeded):
            start_review(two_starts, "review_third")

        changed_inputs = (replace(inputs[0], revision_digest=DIGEST_B), *inputs[1:])
        changed_candidate, candidate_start = start_review(two_starts, "new_candidate", selected_inputs=changed_inputs)
        changed_scope, scope_start = start_review(
            (*two_starts, *candidate_start), "new_scope",
            selected_scope=replace(scope, target_paths=("core_documents/global_outline.md",)),
        )
        all_starts = (*two_starts, *candidate_start, *scope_start)
        new_keys = (changed_candidate.budget.review_key, changed_scope.budget.review_key)
        self.assertEqual(len({key, *new_keys}), 3)
        self.assertEqual((changed_candidate.assignments[0].round, changed_scope.assignments[0].round), (1, 1))
        self.assertEqual(tuple(review_rounds_started(all_starts, new_key) for new_key in new_keys), (1, 1))
        self.assertEqual(review_rounds_started(all_starts, key), 2)
        with self.assertRaises(LeadCallBudgetExceeded):
            start_review(all_starts, "review_original_again")

    def test_twelve_calls_are_accepted_and_possible_thirteenth_is_rejected(self,
    ) -> None:
        inputs = make_proposal().basis.inputs
        twelve = make_proposal(assignments=(
                make_assignment(max_physical_calls=5),
                make_assignment("assignment_character",
                    specialist_id=CHARACTER_CUSTODIAN,
                    input_ids=("input_character",),
                    max_physical_calls=5,
                ),
            ),
            inputs=inputs,
            synthesis_max_physical_calls=1,
        )
        self.assertEqual(twelve.budget.max_additional_physical_calls, 11)
        awaiting, _ = awaiting_history(twelve)
        self.assertEqual(project_collaboration_history(awaiting).current_proposal,
            twelve,
        )
        with self.assertRaises(ValueError):
            make_proposal(assignments=(
                    make_assignment(max_physical_calls=6),
                    make_assignment(
                        "assignment_character",
                        specialist_id=CHARACTER_CUSTODIAN,
                        input_ids=("input_character",),
                        max_physical_calls=6,
                    ),
                ),
                inputs=inputs,
                synthesis_max_physical_calls=1,
            )

        history = store_batch((),
            make_batch(
                (),
                "batch_user_for_calls",
                _user_message_draft('user_for_calls', 'Start a bounded lead turn.',
                ),
            ),
        )
        call_drafts = []
        for ordinal in range(1, 13):
            call_drafts.extend(provider_call_drafts(
                    invocation_id="invocation_lead_limit",
                    call_id=f"call_lead_{ordinal}",
                    role="lead_orchestrator",
                    recipient=LEAD,
                    invocation_kind=CollaborationInvocationKind.LEAD,
                    ordinal=ordinal,
                    call_kind=(CollaborationProviderCallKind.INITIAL
                        if ordinal == 1
                        else CollaborationProviderCallKind.CONTINUATION
                    ),
                )
            )
        history = store_batch(history, make_batch(history, "batch_twelve_calls", *call_drafts))
        projection = project_collaboration_history(history)
        self.assertEqual(projection.physical_calls_spent, 12)
        prepared_thirteen = CollaborationProviderCallPayload(
            "invocation_lead_limit", "call_lead_13",
            13, "lead_orchestrator",
            CollaborationInvocationKind.LEAD, CollaborationProviderCallKind.CONTINUATION,
            CollaborationProviderCallState.PREPARED,
        )
        prepared_history = store_batch(history,
            make_batch(
                history,
                "batch_prepared_thirteen",
                make_draft("prepared_call_lead_13", CollaborationEventKind.PROVIDER_CALL_ACCOUNTING,
                    RUNTIME, LEAD,
                    prepared_thirteen,
                ),
            ),
        )
        self.assertEqual(project_collaboration_history(prepared_history).physical_calls_spent,
            12,
        )
        submitted_thirteen = replace(prepared_thirteen, state=CollaborationProviderCallState.SUBMITTED)
        _assert_invalid(
            self,
            prepared_history,
            make_batch(prepared_history,
                "batch_submitted_thirteen",
                make_draft(
                    "submitted_call_lead_13", CollaborationEventKind.PROVIDER_CALL_ACCOUNTING,
                    RUNTIME, LEAD,
                    submitted_thirteen,
                ),
            ),
        )

    def test_assignment_synthesis_step_and_lineage_usage_caps_are_enforced(self,
    ) -> None:
        history, proposal = running_history()
        batch, result = result_batch(history, proposal)
        drafts = list(batch.events)
        assignment_id = proposal.assignments[0].assignment_id
        terminal_index = next(index
            for index, event in enumerate(drafts)
            if event.event_id == f"terminal_{assignment_id}"
        )
        outcome = replace(result.assignment_outcomes[0],
            submitted_physical_calls=proposal.assignments[0].max_physical_calls + 1,
        )
        outcomes = (outcome, *result.assignment_outcomes[1:])
        changed_result = replace(result, assignment_outcomes=outcomes)
        terminal = drafts[terminal_index].payload
        assert isinstance(terminal, CollaborationTerminalOutcomePayload)
        drafts[terminal_index] = replace(drafts[terminal_index],
            payload=replace(terminal, submitted_physical_calls=outcome.submitted_physical_calls),
        )
        drafts[-1] = replace(drafts[-1], payload=changed_result)
        over = CollaborationEventBatch('batch_over_assignment', len(history), tuple(drafts))
        _assert_invalid(self, history, over)

    def test_partial_failure_preserves_sibling_and_prohibits_synthesis(self) -> None:
        history, proposal, result = executed_history(failed_assignment_id="assignment_character")
        projection = project_collaboration_history(history)
        self.assertEqual(projection.execution_result, result)
        self.assertEqual(tuple(item.outcome for item in result.assignment_outcomes),
            (CollaborationAssignmentOutcomeKind.SUCCEEDED,
                CollaborationAssignmentOutcomeKind.FAILED,
            ),
        )
        self.assertIs(
            result.synthesis_outcome,
            CollaborationSynthesisOutcomeKind.NOT_ATTEMPTED,
        )
        self.assertEqual(result.synthesis_submitted_physical_calls, 0)
        self.assertIsNone(result.synthesis_result_event_id)
        self.assertIs(result.overall_outcome,
            CollaborationExecutionOutcomeKind.FAILED,
        )
        self.assertIn("reply_assignment_plot", result.visible_exchange_event_ids)
        self.assertNotIn("synthesis_message", result.visible_exchange_event_ids)
        history = store_batch(
            history,
            _terminal_state_batch(history, proposal, CollaborationStepState.FAILED),
        )
        self.assertIs(project_collaboration_history(history).current_state,
            CollaborationStepState.FAILED,
        )

    def test_zero_synthesis_advisory_is_valid_and_submission_is_rejected(self) -> None:
        advisory = make_proposal(step_kind=CollaborationStepKind.SPECIALIST_ADVISORY)
        history, _, result = executed_history(advisory)
        self.assertIs(
            result.synthesis_outcome,
            CollaborationSynthesisOutcomeKind.NOT_ATTEMPTED,
        )
        self.assertEqual(result.synthesis_submitted_physical_calls, 0)
        self.assertNotIn("synthesis_message", result.visible_exchange_event_ids)
        self.assertIs(project_collaboration_history(history).next_safe_action,
            CollaborationNextAction.FINALIZE_RESULT,
        )


class CollaborationConfirmationAndRecoveryTests(unittest.TestCase):
    def test_failed_read_only_attempt_closes_exactly_once_and_rejects_late_calls(self):
        codes = (CollaborationLeadOutcomeFailureCode.REQUEST_NOT_SUBMITTED,
                 CollaborationLeadOutcomeFailureCode.PROVIDER_FAILED,
                 CollaborationLeadOutcomeFailureCode.PROVIDER_TIMED_OUT,
                 CollaborationLeadOutcomeFailureCode.CANCELLED,
                 CollaborationLeadOutcomeFailureCode.INTERRUPTED)
        for code in codes:
            with self.subTest(code=code):
                message = make_draft("request", CollaborationEventKind.MESSAGE, USER, LEAD,
                                     CollaborationMessagePayload("Retain this exact request."))
                calls = provider_call_drafts(invocation_id="invocation", call_id="call",
                                             role="lead_orchestrator", recipient=LEAD,
                                             invocation_kind=CollaborationInvocationKind.LEAD)
                bare = code is CollaborationLeadOutcomeFailureCode.REQUEST_NOT_SUBMITTED
                prefix = store_batch((), make_batch((), "request_batch", message, *(() if bare else calls)))
                failure = make_draft("closure", CollaborationEventKind.LEAD_OUTCOME_FAILURE, RUNTIME, USER,
                                     CollaborationLeadOutcomeFailurePayload(
                                         code, None if bare else "invocation", None if bare else "call"))
                closed = store_batch(prefix, make_batch(prefix, "closure_batch", failure))
                self.assertIs(project_collaboration_history(closed).next_safe_action,
                              CollaborationNextAction.RETRY_LEAD_TURN)
                _assert_invalid(self, closed, make_batch(closed, "duplicate_closure",
                                                        replace(failure, event_id="second_closure")))
                late = provider_call_drafts(invocation_id="late_invocation", call_id="late_call",
                                            role="lead_orchestrator", recipient=LEAD,
                                            invocation_kind=CollaborationInvocationKind.LEAD)
                _assert_invalid(self, closed, make_batch(closed, "late_call_batch", *late))
                wrong_turn = replace(failure, turn_id="foreign_turn")
                _assert_invalid(self, prefix, make_batch(prefix, "wrong_turn_batch", wrong_turn))
                if not bare:
                    for field in ("invocation_id", "call_id"):
                        with self.subTest(field=field):
                            wrong = replace(failure, payload=replace(failure.payload, **{field: "other"}))
                            _assert_invalid(self, prefix, make_batch(prefix, "wrong_identity_batch", wrong))
                if code is CollaborationLeadOutcomeFailureCode.PROVIDER_TIMED_OUT:
                    prepared = store_batch((), make_batch((), "prepared_only", message, calls[0]))
                    _assert_invalid(self, prepared, make_batch(prepared, "unsubmitted_timeout", failure))
                if bare:
                    started = store_batch((), make_batch((), "started_request", message, calls[0]))
                    _assert_invalid(self, started, make_batch(started, "false_unsubmitted", failure))

    def test_failed_revision_result_cannot_carry_or_revive_confirmation_authority(self):
        from story_writing_agents.artifact_proposals import artifact_review_specialists
        from story_writing_agents.conversations import (
            ArtifactProposalResult, ArtifactProposalState, ArtifactReviewCandidatePayload,
            LeadDecisionResult, LeadOutcomeKind, LeadTurnResult,
        )
        from tests.artifacts.proposal_fixture import _combined_candidate

        proposal = make_proposal()
        turn = LeadTurnResult(SESSION_ID, CONVERSATION_ID, "failed_revision", proposal.step_id,
                              LeadOutcomeKind.RECOMMENDATION, "Explicit retry is available.",
                              None, None, None, CollaborationNextAction.RETRY_LEAD_TURN)
        result = LeadDecisionResult(SESSION_ID, CONVERSATION_ID, proposal.step_id,
                                    CollaborationConfirmationDecision.REVISE, proposal, turn)
        self.assertIsNone(result.turn.confirmation_request_id)
        self.assertIsNone(result.turn.proposal)
        for changes in ({"kind": LeadOutcomeKind.ANSWER}, {"state": CollaborationStepState.SUPERSEDED},
                        {"proposal": proposal}, {"confirmation_request_id": "old_confirmation"},
                        {"evidence": proposal.basis.evidence}):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                replace(result, turn=replace(turn, **changes))
        _, candidate, _ = _combined_candidate()
        artifact = ArtifactProposalResult(ArtifactProposalState.SUPERSEDED, ArtifactReviewCandidatePayload(
            candidate, "original_judgment", proposal.proposal_id, proposal.proposal_revision,
            proposal.proposal_digest, artifact_review_specialists(candidate.mandatory_review_domains),
            artifact_review_specialists(candidate.disclosed_review_domains)))
        retained = replace(result, turn=replace(turn, artifact_proposal=artifact))
        self.assertIs(retained.turn.artifact_proposal.state, ArtifactProposalState.SUPERSEDED)
        for field, value in (("consultation_proposal_id", "other_proposal"),
                             ("consultation_proposal_revision", proposal.proposal_revision + 1),
                             ("consultation_proposal_digest", "sha256:" + "f" * 64)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "no replacement authority"):
                changed = replace(artifact, candidate=replace(artifact.candidate, **{field: value}))
                replace(result, turn=replace(turn, artifact_proposal=changed))
        with self.assertRaises(ValueError):
            replace(result, turn=replace(turn, artifact_proposal=replace(artifact, state=ArtifactProposalState.STALE)))

        _, scope, assignment = _review_recovery_fixture()
        inputs = proposal.basis.inputs
        basis = replace(proposal.basis, agent_profiles=tuple(
            profile for profile in proposal.basis.agent_profiles
            if profile.agent_id in {LEAD.agent_id, assignment.specialist_id}
        ))
        key = review_round_key(
            session_id=SESSION_ID, scope=scope, assignments=(assignment,), inputs=inputs,
            artifact_candidate=None,
        )
        pending = replace_proposal(
            proposal, authoring_scope=scope, assignments=(replace(assignment, round=2),), basis=basis,
            budget=replace(proposal.budget, budget_policy=assignment.budget_policy,
                rounds_spent=1, physical_calls_spent=4, physical_call_limit=None,
                max_additional_physical_calls=None, synthesis_max_physical_calls=None,
                synthesis_required=True, review_key=key),
        )
        new_scope = replace(scope, target_paths=("core_documents/global_outline.md",))
        new_key = review_round_key(
            session_id=SESSION_ID, scope=new_scope, assignments=(assignment,), inputs=inputs,
            artifact_candidate=None,
        )
        self.assertNotEqual(new_key, key)
        revised = replace_proposal(
            pending, proposal_id="revised_review", proposal_revision=pending.proposal_revision + 1,
            authoring_scope=new_scope, assignments=(assignment,),
            budget=replace(pending.budget, rounds_spent=0, physical_calls_spent=5, review_key=new_key),
        )
        revision_turn = replace(
            turn, kind=LeadOutcomeKind.PROPOSAL, message=revised.purpose, proposal=revised,
            state=CollaborationStepState.AWAITING_CONFIRMATION, confirmation_request_id="request_revised_review",
            next_action=CollaborationNextAction.SUBMIT_CONFIRMATION, evidence=revised.basis.evidence,
        )
        self.assertEqual(replace(result, proposal=pending, turn=revision_turn).turn.proposal, revised)
        same_key_decrease = replace_proposal(
            revised, authoring_scope=scope, budget=replace(revised.budget, review_key=key),
        )
        legacy_replacement = replace_proposal(
            proposal, proposal_id=revised.proposal_id, proposal_revision=revised.proposal_revision,
            assignments=tuple(replace(item, round=2) for item in proposal.assignments),
            budget=replace(proposal.budget, rounds_spent=pending.budget.rounds_spent,
                           physical_calls_spent=revised.budget.physical_calls_spent),
        )
        for invalid in (same_key_decrease, legacy_replacement):
            invalid_turn = replace(revision_turn, proposal=invalid)
            with self.assertRaisesRegex(ValueError, "revise result must expose the exact replacement proposal"):
                replace(result, proposal=pending, turn=invalid_turn)

    def test_unmatched_read_only_lead_projects_retry_without_write_authority(self,
    ) -> None:
        message = _user_message_draft('submitted_user_message', 'Request sent to the Lead.',
                  )
        calls = provider_call_drafts(invocation_id="lead_invocation", call_id="lead_call",
            role="lead_orchestrator", recipient=LEAD,
            invocation_kind=CollaborationInvocationKind.LEAD,
        )
        prepared = store_batch((), make_batch((), "prepared_lead_batch", message, calls[0]))
        prepared_projection = project_collaboration_history(prepared)
        self.assertIsNone(prepared_projection.current_state)
        self.assertIs(prepared_projection.next_safe_action,
            CollaborationNextAction.RETRY_LEAD_TURN,
        )

        submitted = store_batch(prepared, make_batch(prepared, "submitted_lead_batch", calls[1]))
        projection = project_collaboration_history(submitted)
        self.assertIsNone(projection.current_state)
        self.assertIs(
            projection.next_safe_action,
            CollaborationNextAction.RETRY_LEAD_TURN,
        )
        self.assertIsNone(projection.current_proposal)
        self.assertEqual(projection.current_turn_id, submitted[-1].turn_id)
        self.assertEqual(projection.current_step_id, submitted[-1].step_id)

    def test_rejected_submitted_lead_projects_retry_and_readable_closure(self,
    ) -> None:
        message = _user_message_draft('rejected_user_message', 'Reject the returned provider result.')
        calls = provider_call_drafts(invocation_id="rejected_invocation",
            call_id="rejected_call",
            role="lead_orchestrator",
            recipient=LEAD,
            invocation_kind=CollaborationInvocationKind.LEAD,
        )
        prepared = store_batch((), make_batch((), "rejected_prepared_batch", message, calls[0]))
        submitted = store_batch(prepared, make_batch(prepared, "rejected_submitted_batch", calls[1]))
        closed = store_batch(submitted,
            make_batch(submitted,
                "rejected_closed_batch",
                make_draft("rejected_closure",
                    CollaborationEventKind.LEAD_OUTCOME_FAILURE,
                    RUNTIME,
                    USER,
                    CollaborationLeadOutcomeFailurePayload(
                        CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,
                        "rejected_invocation",
                        "rejected_call",
                    ),
                ),
            ),
        )

        projection = project_collaboration_history(closed)
        self.assertIsNone(projection.current_state)
        self.assertIsNone(projection.current_proposal)
        self.assertIs(
            projection.next_safe_action,
            CollaborationNextAction.RETRY_LEAD_TURN,
        )
        self.assertEqual(projection.physical_calls_spent, 1)
        readable = project_collaboration_readable_history(closed)
        closure_record = readable[-1]
        self.assertIs(closure_record.kind,
            CollaborationEventKind.LEAD_OUTCOME_FAILURE,
        )
        self.assertEqual(tuple((field.key, field.text) for field in closure_record.fields),
            ((
                    CollaborationReadableFieldKey.LEAD_OUTCOME_FAILURE,
                    "provider_result_rejected",
                ),
            ),
        )

        wrong_call = make_batch(submitted,
            "wrong_rejected_closed_batch",
            make_draft("wrong_rejected_closure",
                CollaborationEventKind.LEAD_OUTCOME_FAILURE,
                RUNTIME,
                USER,
                CollaborationLeadOutcomeFailurePayload(
                    CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,
                    "rejected_invocation",
                    "other_call",
                ),
            ),
        )
        _assert_invalid(self, submitted, wrong_call)

    def test_confirmation_is_exact_tail_single_use_and_free_text_has_no_authority(self,
    ) -> None:
        awaiting, proposal = awaiting_history()
        yes_batch = make_batch(awaiting,
            "batch_free_text",
            _user_message_draft('free_text_yes', 'Yes'),
        )
        with_yes = store_batch(awaiting, yes_batch)
        projection = project_collaboration_history(with_yes)
        self.assertIs(
            projection.current_state,
            CollaborationStepState.AWAITING_CONFIRMATION,
        )
        self.assertIsNone(projection.confirmation_decision)

        stale_decision = CollaborationConfirmationPayload(REQUEST_ID,
            REQUEST_EVENT_ID,
            proposal.proposal_id,
            proposal.proposal_revision,
            proposal.proposal_digest,
            CollaborationConfirmationDecision.CONFIRM,
        )
        stale = make_batch(with_yes,
            "batch_stale_confirmation",
            make_draft("stale_confirmation",
                CollaborationEventKind.CONFIRMATION,
                USER,
                RUNTIME,
                stale_decision,
            ),
            _state_draft('stale_confirmed', proposal, CollaborationStepState.CONFIRMED),
        )
        _assert_invalid(self, with_yes, stale)

        confirmed, proposal = confirmed_history(proposal)
        second = make_batch(confirmed,
            "batch_second_decision",
            make_draft("second_confirmation",
                CollaborationEventKind.CONFIRMATION,
                USER,
                RUNTIME,
                stale_decision,
            ),
            _state_draft('second_confirmed', proposal, CollaborationStepState.CONFIRMED),
        )
        _assert_invalid(self, confirmed, second)

        wrong = replace(stale_decision, proposal_digest="sha256:" + "9" * 64)
        wrong_batch = make_batch(awaiting,
            "batch_wrong_digest",
            make_draft("wrong_confirmation", CollaborationEventKind.CONFIRMATION, USER, RUNTIME, wrong),
            _state_draft('wrong_confirmed', proposal, CollaborationStepState.CONFIRMED),
        )
        _assert_invalid(self, awaiting, wrong_batch)

        self._assert_worker_retirement_timeout_contract()
        self._assert_interrupted_session_close_contract()

        from unittest.mock import Mock

        from story_writing_agents import writing_commands as commands

        outline_path = commands.AuthoringTarget.GLOBAL_OUTLINE.value
        part_path = commands.AuthoringTarget.PART_OUTLINES.value
        open_part = commands.OpenDocument(commands.AuthoringTarget.PART_OUTLINES)
        missing_ending = "# Plot Progression\nA sequence.\n# Conflict\nA rivalry.\n# Required Setup\nA map.\n# Evidence\nNotes.\n"
        part_revision = commands.DocumentRevision(part_path, None)
        inspection = commands.CommandInspection(
            "head", "worktree-revision", (commands.DocumentRevision(outline_path, missing_ending), part_revision)
        )
        host = Mock(spec=commands.WritingCommandHost)
        host.inspect.return_value = inspection
        host.execute.return_value = commands.CommandResult(commands.CommandStatus.COMPLETED)
        unavailable = Mock(side_effect=RuntimeError("Lead unavailable"))
        session = commands.WritingCommandSession("session", "worktree", host, explain=unavailable)
        pending = session.submit_cli(("open_document", "part_outlines"))
        self.assertIs(pending.status, commands.CommandStatus.AWAITING_DECISION)
        self.assertEqual(len(pending.warnings), 1)
        warning = pending.warnings[0]
        self.assertEqual(
            (warning.code, warning.path, warning.heading),
            (commands.WarningCode.MISSING_SECTION, outline_path, "Ending"),
        )
        unavailable.assert_called_once_with((warning,))
        self.assertIsNone(pending.advisory_text)
        self.assertTrue(pending.message)
        host.execute.assert_not_called()

        decision = commands.CommandDecision(pending.pending_id, commands.DecisionChoice.IGNORE)
        self.assertIs(session.decide("Ignore").status, commands.CommandStatus.NEEDS_INPUT)
        exact_command = host.inspect.call_args.args[0]
        ignored = session.decide(decision)
        self.assertEqual((ignored.status, ignored.warnings), (commands.CommandStatus.COMPLETED, (warning,)))
        self.assertEqual(exact_command.arguments, open_part)
        self.assertIs(host.execute.call_args.args[0], exact_command)
        self.assertIs(session.decide(decision).status, commands.CommandStatus.STALE)
        host.execute.assert_called_once_with(exact_command, inspection)

        banner = session.submit_payload("open_document", {"mode": "part_outlines"})
        self.assertEqual((banner.status, banner.warnings), (commands.CommandStatus.AWAITING_DECISION, (warning,)))
        self.assertNotEqual(banner.pending_id, pending.pending_id)
        self.assertEqual(unavailable.call_count, 2)
        self.assertIs(session.decide(decision).status, commands.CommandStatus.STALE)
        host.execute.assert_called_once_with(exact_command, inspection)
        fresh_decision = commands.CommandDecision(banner.pending_id, commands.DecisionChoice.IGNORE)
        self.assertIs(session.decide(fresh_decision).status, commands.CommandStatus.COMPLETED)
        completed_outline = commands.DocumentRevision(outline_path, missing_ending + "# Ending\nThey reconcile.\n")
        host.inspect.return_value = replace(inspection, documents=(completed_outline, part_revision))
        self.assertEqual(session.submit(open_part).warnings, ())
        host.inspect.return_value = inspection
        recurring = session.submit(open_part)
        self.assertIs(recurring.status, commands.CommandStatus.AWAITING_DECISION)
        cancel = commands.CommandDecision(recurring.pending_id, commands.DecisionChoice.CANCEL)
        self.assertIs(session.decide(cancel).status, commands.CommandStatus.CANCELLED)
        self.assertIs(session.decide(cancel).status, commands.CommandStatus.STALE)
        session.close()
        restarted = commands.WritingCommandSession("new-session", "worktree", host)
        self.assertIs(restarted.decide(decision).status, commands.CommandStatus.STALE)
        self.assertIs(restarted.submit(open_part).status, commands.CommandStatus.AWAITING_DECISION)
        self.assertEqual(host.execute.call_count, 3)

        with self.assertRaises(ValueError):
            commands.CommandResult(commands.CommandStatus.COMPLETED, pending_id="forged")
        with self.assertRaises(ValueError):
            commands.CommandResult(commands.CommandStatus.AWAITING_DECISION, pending_id="forged")
        host.reset_mock()
        host.execute.side_effect = RuntimeError("write result lost")
        uncertain_session = commands.WritingCommandSession("recovery", "worktree", host)
        uncertain = uncertain_session.submit(commands.OpenDocument(commands.AuthoringTarget.GLOBAL_OUTLINE))
        self.assertIs(uncertain.status, commands.CommandStatus.RECOVERY_REQUIRED)
        self.assertEqual(uncertain_session.submit(open_part), uncertain)
        self.assertEqual(host.execute.call_count, 1)
        self.assertEqual(host.inspect.call_count, 1)

        import asyncio
        from hashlib import sha256
        from unittest.mock import AsyncMock

        from story_writing_agents.advisory_native_read import NativeReadReceipt
        from story_writing_agents.agents import LEAD_ORCHESTRATOR, PLOT_ARCHITECT
        from story_writing_agents.writing_advice import AdviceMessage, AdvicePurpose, WritingAdviceService
        from story_writing_agents.writing_advisory_host import WritingAdvisoryHost
        from story_writing_agents.writing_artifacts import ArtifactLineRange, ArtifactReference

        async def exercise_advisory():
            host.reset_mock(side_effect=True)
            status = commands.CommandStatus
            reviewed = inspection.documents[0]
            assert reviewed.sha256 is not None and completed_outline.sha256 is not None
            span = ArtifactLineRange(2, 2)
            target = ArtifactReference(outline_path, span)
            review = commands.ReviewDocument(PLOT_ARCHITECT, target, reviewed.sha256)
            excerpt = b"A sequence.\n"
            receipt = NativeReadReceipt(
                "a" * 32, "r01", outline_path, span, False, reviewed.sha256,
                sha256(excerpt).hexdigest(), len(excerpt), "fixture-tool",
            )
            lead_message = AdviceMessage(LEAD_ORCHESTRATOR, AdvicePurpose.WORKFLOW_ADVICE, "Consider the missing ending.")
            previous_review = AdviceMessage(
                PLOT_ARCHITECT, AdvicePurpose.SPECIALIST_REVIEW, "The saved sequence is clear.",
                (receipt,), (receipt,), previous_revision=True,
            )
            changed = replace(inspection, documents=(completed_outline, part_revision))
            service = Mock(spec=WritingAdviceService)

            def gated_reply(reply):
                entered, release = asyncio.Event(), asyncio.Event()

                async def deliver(_request):
                    entered.set()
                    await release.wait()
                    return reply

                return AsyncMock(side_effect=deliver), entered, release

            def advisory_session():
                return WritingAdvisoryHost(commands.WritingCommandSession("advice", "worktree", host), service)

            from story_writing_agents.writing_advice import AdviceSelectionUnavailable
            from story_writing_agents.writing_ui_text import command_message
            host.inspect.return_value = inspection
            recovery_notice = "선택한 모델 또는 추론 수준을 사용할 수 없습니다. 설정에서 변경하거나 다시 확인하세요."
            service.explain = AsyncMock(side_effect=AdviceSelectionUnavailable(recovery_notice, provider="codex"))
            service.advise = AsyncMock()
            unavailable_lead = advisory_session()
            lead_failed = await unavailable_lead.submit(review)
            self.assertIs(lead_failed.result.status, status.AWAITING_DECISION)
            self.assertEqual(lead_failed.result.warnings, (warning,))
            self.assertIsNone(lead_failed.advice)
            self.assertIn(recovery_notice, lead_failed.result.message)
            localized = command_message(lead_failed.result.message, lead_failed.result.status.value)
            self.assertIn(recovery_notice, localized)
            self.assertNotIn("Specialist advice was unavailable.", localized)
            service.explain.assert_awaited_once_with((warning,))
            service.advise.assert_not_awaited()
            host.execute.assert_not_called()
            unavailable_lead.close()

            host.inspect.return_value = inspection
            advisory = advisory_session()
            service.explain, entered_lead, release_lead = gated_reply(lead_message)
            lead_task = asyncio.create_task(advisory.submit(review))
            await asyncio.wait_for(entered_lead.wait(), timeout=5)
            self.assertIs((await advisory.submit(review)).result.status, status.NEEDS_INPUT)
            service.explain.assert_awaited_once_with((warning,))
            service.advise.assert_not_awaited()
            host.execute.assert_not_called()
            release_lead.set()
            warned = await asyncio.wait_for(lead_task, timeout=5)
            self.assertIs(warned.result.status, status.AWAITING_DECISION)
            self.assertEqual((warned.advice, warned.result.advisory_text), (lead_message, lead_message.response_text))
            assert warned.result.pending_id is not None
            ignore = commands.CommandDecision(warned.result.pending_id, commands.DecisionChoice.IGNORE)

            service.advise, entered_specialist, release_specialist = gated_reply(previous_review)
            specialist_task = asyncio.create_task(advisory.decide(ignore))
            await asyncio.wait_for(entered_specialist.wait(), timeout=5)
            self.assertIs((await advisory.decide(ignore)).result.status, status.STALE)
            self.assertIs((await advisory.submit(review)).result.status, status.NEEDS_INPUT)
            host.inspect.return_value = changed
            release_specialist.set()
            finished = await asyncio.wait_for(specialist_task, timeout=5)
            self.assertIs(finished.result.status, status.COMPLETED)
            self.assertEqual(finished.result.request_id, warned.result.request_id)
            self.assertIsNone(finished.result.pending_id)
            self.assertIsNone(finished.result.advisory_text)
            self.assertEqual(finished.advice, previous_review)
            self.assertTrue(finished.advice.previous_revision)
            self.assertEqual(finished.advice.cited_sources, (receipt,))
            service.advise.assert_awaited_once_with(review)

            host.inspect.return_value = inspection
            stale = advisory_session()
            service.explain, entered_lead, release_lead = gated_reply(lead_message)
            stale_task = asyncio.create_task(stale.submit(review))
            await asyncio.wait_for(entered_lead.wait(), timeout=5)
            host.inspect.return_value = changed
            release_lead.set()
            dropped = await asyncio.wait_for(stale_task, timeout=5)
            self.assertEqual((dropped.result.status, dropped.result.pending_id, dropped.advice), (status.STALE, None, None))
            self.assertIs((await stale.submit(review)).result.status, status.STALE)
            service.explain.assert_awaited_once_with((warning,))

            closed = advisory_session()
            service.advise, entered_specialist, release_specialist = gated_reply(previous_review)
            fresh_review = replace(review, expected_sha256=completed_outline.sha256)
            closed_task = asyncio.create_task(closed.submit(fresh_review))
            await asyncio.wait_for(entered_specialist.wait(), timeout=5)
            closed.close()
            release_specialist.set()
            discarded = await asyncio.wait_for(closed_task, timeout=5)
            self.assertEqual((discarded.result.status, discarded.advice), (status.STALE, None))
            self.assertIs((await closed.submit(fresh_review)).result.status, status.STALE)
            service.advise.assert_awaited_once_with(fresh_review)
            host.execute.assert_not_called()

        asyncio.run(exercise_advisory())

        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from tests.helpers import workspace_git_identity
        from story_writing_agents import WritingSession, initialize_writing_workspace
        from story_writing_agents._plot_persona import PLOT_PERSONA_INSTRUCTIONS
        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents.provider_adapter import AgentExecutionProfile, ExecutionValueSource
        from story_writing_agents.provider_catalog import (
            ProviderCatalog, ProviderCatalogDiscovery, ProviderCatalogState, ProviderEffort, ProviderModel,
        )
        from story_writing_agents.writing_advisory_continuation import _fresh_input, _source_digest
        from story_writing_agents.writing_advisory_history import AdvisoryHistoryError, AdvisoryHistoryTurn
        from story_writing_agents.writing_cli_settings import AdviceSettings
        from story_writing_agents.workspace.session_resources import require_ready_session_resources
        from story_writing_agents.workspace.writing_workspace import require_writing_workspace
        from story_writing_agents.writing_request_progress import RequestProgress, reasoning_activity_observer, request_progress_observer
        from story_writing_agents.writing_session import resolve_writing_advice_profiles

        status = commands.CommandStatus
        target = ["manuscript/part-01/pilot.md", [5, 8], "a" * 64]
        outline = [outline_path, None, "b" * 64]
        earlier = AdvisoryHistoryTurn("0" * 32, {"purpose": "specialist_review"}, {
            "source_scope": _source_digest([target, outline]),
            "source_permissions": [{"path": path, "line_range": span} for path, span, _ in (target, outline)],
            "text": "Clarify the consequence of leaving the lantern lit.",
        })
        followup = {"question": "Explain your previous recommendation."}
        reauthorized = [outline, target]
        projected = _fresh_input(followup, (earlier,), None, reauthorized, _source_digest(reauthorized))
        self.assertEqual(projected["historical_context"], [{
            "purpose": "specialist_review", "question": None, "prior_advice": earlier.advice["text"],
        }])
        for current_sources in ([outline], [outline, [target[0], [5, 6], target[2]]],
                                [outline, [target[0], target[1], "c" * 64]]):
            self.assertEqual(
                _fresh_input(followup, (earlier,), None, current_sources, _source_digest(current_sources)),
                followup,
            )
        previous_review = replace(earlier, request={
            **earlier.request, "target_path": target[0], "target_range": target[1], "expected_sha256": target[2],
        })
        current_target = [target[0], [2, 4], "c" * 64]
        current_sources = [current_target, outline]
        current_digest = _source_digest(current_sources)
        already_current = replace(earlier, request_id="1" * 32, advice={
            **earlier.advice, "source_scope": current_digest, "text": "Earlier discussion under the current permission.",
            "source_permissions": [{"path": path, "line_range": span} for path, span, _ in current_sources],
        })
        current_reference = {"path": target[0], "range": {"start": 2, "end": 4}}
        old_reference = {"path": target[0], "range": {"start": 5, "end": 8}}
        outline_reference = {"path": outline[0], "range": "whole"}
        rescoped = {
            "purpose": "specialist_review", "review_target": current_reference,
            "review_target_saved_sha256": current_target[2],
            "required_sources": [current_reference, outline_reference],
        }
        self.assertEqual(_fresh_input(
            rescoped, (previous_review, already_current), previous_review, current_sources, current_digest,
        ), rescoped)
        same_range = {**rescoped, "review_target": old_reference, "required_sources": [old_reference, outline_reference]}
        reapproved = [[target[0], target[1], current_target[2]], outline]
        compared = _fresh_input(same_range, (previous_review,), previous_review, reapproved, _source_digest(reapproved))
        self.assertEqual(compared["reassess_prior_review"]["prior_advice"], previous_review.advice["text"])
        for unproven, current_proofs in (
            ({**rescoped, "review_target_saved_sha256": target[2]}, current_sources),
            ({**rescoped, "review_target_saved_sha256": "d" * 64}, current_sources),
            (rescoped, [outline]),
            ({**rescoped, "review_target": {"path": outline[0], "range": {"start": 2, "end": 4}}}, current_sources),
        ):
            with self.assertRaises(AdvisoryHistoryError):
                _fresh_input(unproven, (previous_review,), previous_review, current_proofs, _source_digest(current_proofs))
        observed = []
        conversation_timeouts = []
        preference_started, preference_release = asyncio.Event(), asyncio.Event()

        def observe_submission(observer, invocation, user_request, stage="accepted"):
            if observer is None or stage == "before":
                return
            observer("turn_submit_attempt", {"call_id": invocation.call_id, "thread_id": "fixture-thread"})
            if stage in ("sent", "accepted"):
                observer("prompt", {"text": user_request, "call_id": invocation.call_id})
            if stage == "accepted":
                observer("turn_started", {"thread_id": "fixture-thread", "turn_id": invocation.call_id})

        def observe_usage(observer, call_id, input_tokens, output_tokens):
            observer("response_usage", {"provider": "codex", "call_id": call_id, "thread_id": "fixture-thread",
                                        "turn_id": call_id, "input_tokens": input_tokens, "output_tokens": output_tokens})

        class NativeAdvice:
            is_open = False

            def __init__(inner, *, virtual_sources_only=False):
                self.assertIs(type(virtual_sources_only), bool)
                inner._virtual_sources_only = virtual_sources_only

            def abort(self):
                self.is_open = False

            async def aclose(self):
                self.abort()

            async def run(inner, invocation, *, user_request, on_submit, model, timeout_seconds, instructions, effort=None, observer=None, **_):
                self.assertFalse(inner._virtual_sources_only)
                self.assertEqual(instructions.count(PLOT_PERSONA_INSTRUCTIONS), 1)
                inner.is_open = True
                request = json.loads(user_request)
                question = request.get("question")
                observed.append((inner, invocation.call_id, request, model, effort))
                conversation_timeouts.append(timeout_seconds)
                on_submit()
                first_loss = question == "Lost" and sum(call[2].get("question") == "Lost" for call in observed) == 1
                observe_submission(observer, invocation, user_request, "sent" if first_loss else "accepted")
                if question == "A" and observer is not None:
                    observer("thread_configuration", {"source": "thread/start", "thread_id": "fixture-thread",
                                                      "model": "reported-model", "model_provider": "reported-provider", "effort": "low"})
                if question == "Preference pending" and observer is not None:
                    observer("thread_configuration", {"source": "thread/settings/updated", "thread_id": "fixture-thread",
                                                      "model": model, "effort": "high"})
                if observer is not None:
                    call_id = invocation.call_id
                    if question == "Lost" and not first_loss:
                        # A late observation from the unacknowledged attempt is unrelated to this retry.
                        observe_usage(observer, observed[-2][1], 9500, 900)
                        observe_usage(observer, call_id, 240, 21)
                    elif question in ("A", "B"):
                        counts = (120, 20) if question == "A" else (None, 0)
                        observer("response_usage", {"provider": "codex", "call_id": "prior-call",
                                 "thread_id": "fixture-thread", "turn_id": call_id, "input_tokens": 9500})
                        observe_usage(observer, call_id, *counts)
                        observe_usage(observer, call_id, *counts)
                        observer("response_usage", {"provider": "antigravity", "call_id": call_id,
                                 "thread_id": "fixture-thread", "turn_id": call_id, "output_tokens": 900})
                if first_loss:
                    raise RuntimeError("Connection dropped after submission")
                if question == "Preference pending":
                    preference_started.set()
                    await preference_release.wait()
                reads = tuple(NativeReadReceipt(
                    invocation.call_id, read_id, proof.source.reference.path, proof.line_range, True,
                    proof.source_sha256, proof.source_sha256, 1, "native-test",
                ) for read_id, proof in zip(invocation.read_ids, invocation.source_proofs))
                return CodexNativeAdviceResult({"response_text": question or "Reviewed passage.",
                                                "cited_read_ids": [item.read_id for item in reads] if question is None else []}, reads)

        async def exercise_continuation(root):
            session_options = {"codex_executable": Path(__import__("sys").executable)}
            source = ExecutionValueSource.LAUNCH_OVERRIDE
            profile = AgentExecutionProfile(PLOT_ARCHITECT, "codex", source, "gpt-example", source, "medium", source)
            profiles = {PLOT_ARCHITECT: profile}
            workspace = require_writing_workspace(root)
            for model, effort in (("gpt-example", "medium"), ("gpt-replacement", None)):
                effective, _ = resolve_writing_advice_profiles(workspace, profiles, None, codex_model_override=model)
                self.assertEqual((effective[PLOT_ARCHITECT].model, effective[PLOT_ARCHITECT].effort), (model, effort))
            with WritingSession.create(root, "draft", profiles=profiles, **session_options) as first:
                conversation = first.create_advisory_conversation(PLOT_ARCHITECT, "Pacing")
                key = conversation.conversation_id
                worktree = require_ready_session_resources(root, "draft").identity.worktree_root
                for path in (outline_path, part_path):
                    (worktree / path).write_text(completed_outline.text, encoding="utf-8")

                async def submit(session, question, ordinal):
                    return await session.submit_advisory_turn(
                        key, commands.AskSpecialist(PLOT_ARCHITECT, question), request_id=f"{ordinal:032x}",
                    )

                from story_writing_agents.writing_response_metadata import ResponseMetadata
                with patch("story_writing_agents.writing_history.monotonic", side_effect=[10.0, 12.5]):
                    initial = await submit(first, "A", 1)
                self.assertIs(initial.result.status, status.COMPLETED)
                self.assertEqual(initial.response_metadata, ResponseMetadata(
                    "reported-model", "low", 2.5, input_tokens=120, output_tokens=20))
                self.assertIs((await submit(first, "B", 2)).result.status, status.COMPLETED)
                self.assertIs(observed[0][0], observed[1][0])
                self.assertNotEqual(observed[0][1], observed[1][1])
                self.assertNotIn("historical_context", observed[1][2])
                self.assertEqual([call[3:] for call in observed], [("gpt-example", "medium")] * 2)
                self.assertEqual(conversation_timeouts, [60, 60])
                first.update_advice_settings({PLOT_ARCHITECT: replace(profile, effort="high")}, None, timeout_seconds=173)
                self.assertFalse(observed[1][0].is_open)
                self.assertIs((await submit(first, "Tuned", 3)).result.status, status.COMPLETED)
                self.assertIsNot(observed[1][0], observed[-1][0])
                self.assertEqual(observed[-1][3:], ("gpt-example", "high"))
                self.assertEqual(conversation_timeouts[-1], 173)
                self.assertEqual([item["question"] for item in observed[-1][2]["historical_context"]], ["A", "B"])
                with WritingSession(root, "draft", **session_options) as second:
                    reopened, restored, _ = second.read_advisory_conversation(key)
                    self.assertEqual(reopened, conversation)
                    self.assertEqual(restored[0].response_metadata, initial.response_metadata)
                    self.assertEqual((restored[1].response_metadata.input_tokens,
                                      restored[1].response_metadata.output_tokens), (None, 0))
                    self.assertIs((await submit(second, "C", 4)).result.status, status.COMPLETED)
                    self.assertEqual(observed[-1][3:], (None, None))
                    self.assertEqual(conversation_timeouts[-1], 60)
                    self.assertEqual([item["question"] for item in observed[-1][2]["historical_context"]], ["A", "B", "Tuned"])
                    reused = await submit(first, "B", 2)
                    self.assertIs(reused.result.status, status.COMPLETED)
                    self.assertEqual(reused.response_metadata, restored[1].response_metadata)
                    self.assertEqual(reused.response_metadata.effort, "medium")
                    self.assertIs((await submit(first, "Other", 2)).result.status, status.FAILED)
                    self.assertEqual(len(observed), 4)
                    retained, last_call = observed[-1][:2]
                    lost = await submit(second, "Lost", 5)
                    self.assertIs(lost.result.status, status.FAILED)
                    self.assertIsNone(lost.response_metadata)
                    self.assertIs(observed[-1][0], retained)
                    self.assertNotEqual(observed[-1][1], last_call)
                    self.assertNotIn("historical_context", observed[-1][2])
                    self.assertFalse(retained.is_open)
                first.update_advice_settings(None, None)
                self.assertIs((await submit(first, "Lost", 5)).result.status, status.FAILED)
                self.assertEqual(observed[-1][3:], (None, None))
                self.assertEqual(conversation_timeouts[-1], 60)
                self.assertIs((await submit(first, "Lost", 5)).result.status, status.FAILED)
                self.assertEqual(len(observed), 5)
                _, history, pending = first.read_advisory_conversation(key)
                self.assertEqual([item.advice["text"] for item in history], ["A", "B", "Tuned", "C"])
                self.assertEqual(pending.request_id, f"{5:032x}")

                explicit_entries = first.list_history(conversation_id=key).entries
                self.assertEqual(len(explicit_entries), 5)
                self.assertTrue(all(entry.agent_id == PLOT_ARCHITECT and entry.activity == "ask"
                                    for entry in explicit_entries))
                self.assertEqual([entry.status for entry in explicit_entries[1:]], ["completed"] * 4)
                self.assertIn(explicit_entries[0].status, {"failed", "interrupted"})
                self.assertTrue(all(entry.started_at and entry.has_exchange for entry in explicit_entries))
                self.assertEqual([(entry.transmission, entry.acceptance) for entry in explicit_entries],
                                 [("handed_off", "unknown")] + [("handed_off", "accepted")] * 4)
                self.assertEqual(explicit_entries[3].previous_request_id, explicit_entries[4].request_id)
                for entry, call, timeout in zip(reversed(explicit_entries), observed, conversation_timeouts, strict=True):
                    record = first.read_history(entry.record_id)
                    prompt = next(event.content["text"] for event in record.events if event.kind == "prompt")
                    self.assertEqual(json.loads(prompt), call[2])
                    self.assertEqual((entry.provider, entry.model, entry.effort), ("codex", call[3], call[4]))
                    self.assertEqual(entry.timeout_seconds, timeout)
                    self.assertGreaterEqual(entry.elapsed_seconds, 0)
                    self.assertEqual(record.entry.elapsed_seconds, entry.elapsed_seconds)
                    self.assertEqual(record.events[-1].content["elapsed_seconds"], entry.elapsed_seconds)
                    self.assertEqual(record.response["text"] if record.response else None, None if call[2]["question"] == "Lost" else call[2]["question"])
                self.assertEqual(explicit_entries[-1].elapsed_seconds, 2.5)
                from story_writing_agents.writing_history_presentation import detail_payload
                reported_record = first.read_history(explicit_entries[-1].record_id)
                reported = {row["label"]: row["value"] for row in detail_payload(reported_record)["execution_metadata"]}
                self.assertEqual((reported["요청한 모델"], reported["요청한 추론 수준"]), ("gpt-example", "medium"))
                self.assertEqual(reported["마지막으로 보고된 스레드 모델"], "reported-model (thread/start)")
                self.assertEqual(reported["마지막으로 보고된 스레드 추론 수준"], "low (thread/start)")
                self.assertEqual(reported["로컬 소요 시간(호출)"], "2.500 s")
                configuration = next(event for event in reported_record.events if event.kind == "thread_configuration")
                for source in ("session/new", "session/set_config_option"):
                    acp_configuration = replace(configuration, content={
                        "source": source, "model_provider": "antigravity",
                        "model": "gemini-4-hydrogen", "effort": "low",
                    })
                    acp_record = replace(reported_record, events=(acp_configuration,))
                    acp_rows = {row["label"]: row["value"] for row in detail_payload(acp_record)["execution_metadata"]}
                    self.assertEqual(acp_rows["마지막으로 보고된 스레드 모델"], f"gemini-4-hydrogen ({source})")
                    self.assertEqual(acp_rows["마지막으로 보고된 스레드 추론 수준"], f"low ({source})")
                default_record = first.read_history(explicit_entries[1].record_id)
                self.assertEqual((default_record.entry.model, default_record.entry.effort), (None, None))
                defaults = {row["label"]: row["value"] for row in detail_payload(default_record)["execution_metadata"]}
                self.assertEqual((defaults["요청한 모델"], defaults["요청한 추론 수준"]),
                                 ("제공자 기본값(요청됨)", "제공자 기본값(요청됨)"))

                retried = await first.submit_advisory_turn(key, commands.AskSpecialist(PLOT_ARCHITECT, "Lost"),
                                                           request_id="5" * 32, retry_of_request_id=f"{5:032x}")
                self.assertIs(retried.result.status, status.COMPLETED)
                self._assert_response_tokens(retried.response_metadata, (240, 21))
                retry_entry, *preserved = first.list_history(conversation_id=key).entries
                self.assertEqual(tuple(preserved), explicit_entries)
                self.assertEqual(retry_entry.retry_of_request_id, explicit_entries[0].request_id)
                self.assertNotEqual(retry_entry.record_id, explicit_entries[0].record_id)
                self.assertIsNone(first.read_history(explicit_entries[0].record_id).response_metadata)
                self._assert_response_tokens(first.read_history(retry_entry.record_id).response_metadata, (240, 21))
                saved_entries, issues = first._history._entries()
                duplicate = replace(retry_entry, record_id="e" * 32)
                with patch.object(first._history, "_entries", return_value=([*saved_entries, duplicate], issues)):
                    duplicate_turn, = (turn for turn in first.read_advisory_conversation(key)[1]
                                       if turn.request_id == retry_entry.request_id)
                    self.assertIsNone(duplicate_turn.response_metadata)
                self.assertIsNot(observed[-1][0], retained)
                self.assertNotEqual(observed[-1][1], observed[-2][1])
                self.assertEqual(conversation_timeouts[-1], 173)
                history = observed[-1][2]["historical_context"]
                self.assertEqual([item["question"] for item in history], ["A", "B", "Tuned", "C"])

                earlier_review = first.load_document(outline_path)
                conversation_review = commands.ReviewDocument(PLOT_ARCHITECT, ArtifactReference(outline_path), earlier_review.sha256)
                review_id = "7" * 32
                previous = await first.submit_advisory_turn(key, conversation_review, request_id=review_id)
                self.assertIs(previous.result.status, status.COMPLETED)
                changed = completed_outline.text + "\nA new saved outline detail for the comparison.\n"
                save = await first.submit(commands.SaveDocument(outline_path, earlier_review.sha256, changed))
                self.assertIs(save.result.status, status.COMPLETED)
                current = first.load_document(outline_path)
                self.assertNotEqual(current.sha256, earlier_review.sha256)
                revised_review = replace(conversation_review, expected_sha256=current.sha256)
                compared = await first.submit_advisory_turn(key, revised_review, request_id="8" * 32, prior_review_id=review_id)
                self.assertIs(compared.result.status, status.COMPLETED)
                latest, older = first.list_history(conversation_id=key, activity="review", limit=2).entries
                recorded = first.read_history(latest.record_id)
                self.assertEqual(recorded.request["prior_review_id"], review_id)
                self.assertEqual(recorded.request["expected_sha256"], current.sha256)
                comparison = observed[-1][2]["reassess_prior_review"]
                self.assertEqual(comparison["request_id"], review_id)
                self.assertEqual(comparison["saved_sha256"], earlier_review.sha256)
                self.assertEqual(comparison["prior_advice"], previous.advice.response_text)
                self.assertEqual(observed[-1][2]["review_target_saved_sha256"], current.sha256)
                self.assertEqual(first.read_history(older.record_id).request["expected_sha256"], earlier_review.sha256)
                for outcome, version in ((previous, earlier_review.sha256), (compared, current.sha256)):
                    citation, = (proof for proof in outcome.advice.cited_sources if proof.path == outline_path)
                    self.assertEqual(citation.source_sha256, version)

                from story_writing_agents.writing_advisory_history import AdvisoryHistoryError

                before_claim = first.list_history().entries
                with patch.object(first._advisory_history, "claim", side_effect=AdvisoryHistoryError("Fixture claim rejected")):
                    denied = await submit(first, "Claim failed", 9)
                self.assertIs(denied.result.status, status.FAILED)
                self.assertEqual(first.list_history().entries, before_claim)
                self.assertEqual(len(observed), 8)
                with patch("story_writing_agents.writing_advisory_history.AdvisoryTurnClaim.finish",
                           side_effect=AdvisoryHistoryError("Fixture mandatory publication failed")):
                    recovery = await submit(first, "Publication failed", 10)
                self.assertIs(recovery.result.status, status.RECOVERY_REQUIRED)
                self.assertFalse(recovery.history_warnings)
                self.assertIsNone(first.read_history(first.list_history(conversation_id=key).entries[0].record_id).response)

                # A v3 conversation saved before this recorder has a real transcript but no native exchange.
                legacy = first.create_advisory_conversation(PLOT_ARCHITECT, "Pacing")
                earlier = {"purpose": "specialist_answer", "question": "Earlier question", "mode": None, "sources": []}
                fingerprint = sha256(json.dumps(earlier, sort_keys=True).encode("utf-8")).hexdigest()
                with first._advisory_history.claim(
                    legacy.conversation_id, PLOT_ARCHITECT, "a" * 32, fingerprint, request=earlier,
                ) as claim:
                    claim.mark_submitted()
                    claim.finish(earlier, {"text": "Earlier answer", "read_sources": []})
                legacy_entry, = first.list_history(conversation_id=legacy.conversation_id).entries
                self.assertIsNone(legacy_entry.started_at)
                self.assertEqual((legacy_entry.sequence, legacy_entry.provider, legacy_entry.model, legacy_entry.effort, legacy_entry.language), (None,) * 5)
                self.assertEqual((legacy_entry.transmission, legacy_entry.acceptance), ("unknown", "unknown"))
                self.assertEqual((legacy_entry.timeout_seconds, legacy_entry.elapsed_seconds), (None, None))
                self.assertFalse(legacy_entry.has_exchange)
                earlier_detail = first.read_history(legacy_entry.record_id)
                no_match = first.list_history(conversation_id=legacy.conversation_id, agent_id=LEAD_ORCHESTRATOR)
                self.assertEqual(no_match.entries, ())
                self.assertTrue(no_match.has_records)
                self.assertEqual(earlier_detail.request, earlier)
                self.assertEqual(earlier_detail.response["text"], "Earlier answer")
                self.assertFalse(earlier_detail.events)
                self.assertIsNone(first.read_advisory_conversation(legacy.conversation_id)[1][0].response_metadata)

                for request_id, terminal in (("b" * 32, "failed"), ("c" * 32, "interrupted")):
                    request = {**earlier, "question": terminal}
                    fingerprint = sha256(json.dumps(request, sort_keys=True).encode("utf-8")).hexdigest()
                    with first._advisory_history.claim(legacy.conversation_id, PLOT_ARCHITECT, request_id,
                                                       fingerprint, request=request) as claim:
                        claim.mark_submitted()
                        if terminal == "failed":
                            claim.mark_failed()
                unsent = {**earlier, "question": "Unsent legacy"}
                fingerprint = sha256(json.dumps(unsent, sort_keys=True).encode("utf-8")).hexdigest()
                with patch("story_writing_agents.writing_advisory_history.AdvisoryTurnClaim._settle", return_value=None):
                    with first._advisory_history.claim(legacy.conversation_id, PLOT_ARCHITECT, "d" * 32,
                                                       fingerprint, request=unsent):
                        self.assertEqual(first.list_history(conversation_id=legacy.conversation_id).entries[0].status, "reserved")
                legacy_entries = first.list_history(conversation_id=legacy.conversation_id).entries
                self.assertEqual([item.status for item in legacy_entries], ["unsent", "interrupted", "failed", "completed"])
                self.assertTrue(all(item.started_at is None and not item.has_exchange for item in legacy_entries))
                self.assertEqual(first.read_advisory_conversation(legacy.conversation_id)[2].state, "unsent")
                earlier_detail = first.read_history(legacy_entry.record_id)

                cancel_started = asyncio.Event()
                cancelled_observer = None
                cancelled_progress = None
                transmission_cases = {
                    "Failed before send": ("before", "not_sent", "not_applicable"),
                    "Unknown write": ("attempt", "unknown", "unknown"),
                    "No acknowledgment": ("sent", "handed_off", "unknown"),
                    "Accepted then failed": ("accepted", "handed_off", "accepted"),
                }

                ordinary_timeouts = []

                async def one_shot(invocation, *, user_request, timeout_seconds, observer=None, **_):
                    nonlocal cancelled_observer, cancelled_progress
                    request = json.loads(user_request)
                    ordinary_timeouts.append(timeout_seconds)
                    if request.get("question") in transmission_cases:
                        stage, _, _ = transmission_cases[request["question"]]
                        observe_submission(observer, invocation, user_request, stage)
                        if observer is not None and stage == "accepted":
                            observe_usage(observer, invocation.call_id, 9500, 900)
                        raise OSError("Fixture provider failure")
                    observe_submission(observer, invocation, user_request)
                    if observer is not None:
                        if request["purpose"] == "workflow_advice":
                            observe_usage(observer, invocation.call_id, 73, 8)
                        elif request.get("question", "").startswith("Held private question"):
                            observe_usage(observer, invocation.call_id, 111, 12)
                        elif request.get("question") == "Advice with no history space":
                            observe_usage(observer, invocation.call_id, 143, 15)
                    if timeout_seconds == 300:
                        observer("recording_error", {"stage": "copy", "kind": "tool_result"})
                        raise AdvisoryResponseTimeout(timeout_seconds)
                    if observer is not None:
                        if request.get("question") == "Ordinary question":
                            observer("recording_error", {"stage": "copy", "kind": "tool_result"})
                    if request.get("question") == "Cancel history":
                        cancelled_observer = reasoning_activity_observer()
                        self.assertIsNotNone(cancelled_observer)
                        cancelled_observer()
                        cancelled_progress = request_progress_observer()
                        cancelled_progress.append_reasoning_summary("Public cancelled start")
                        cancelled_progress.append_reasoning_summary("x" * 2048 + "\x00\u202ePublic cancelled end", new_section=True)
                        cancel_started.set()
                        await asyncio.Event().wait()
                    if request.get("question") == "Healthy history":
                        cancelled_observer()
                        self.assertFalse(cancelled_progress.append_reasoning_summary("Late stale cancelled summary"))
                    receipts = tuple(NativeReadReceipt(
                        invocation.call_id, read_id, proof.source.reference.path, proof.line_range, True,
                        proof.source_sha256, proof.source_sha256, 1, "native-history-test",
                    ) for read_id, proof in zip(invocation.read_ids, invocation.source_proofs))
                    if request["purpose"] == "workflow_advice":
                        response = {"response_text": "Complete the missing heading."}
                    else:
                        response = {"response_text": "Saved source advice.", "cited_read_ids": [r.read_id for r in receipts]}
                    return CodexNativeAdviceResult(response, receipts)

                with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", one_shot):
                    question = commands.AskSpecialist(PLOT_ARCHITECT, "Ordinary question")
                    ordinary_outcome = await first.submit(question)
                    self.assertIs(ordinary_outcome.result.status, status.COMPLETED)
                    self.assertEqual([warning.code for warning in ordinary_outcome.history_warnings], ["incomplete"])
                    (worktree / outline_path).write_text(missing_ending, encoding="utf-8")
                    try:
                        for choice in (commands.DecisionChoice.CANCEL, commands.DecisionChoice.IGNORE):
                            held = commands.AskSpecialist(PLOT_ARCHITECT, f"Held private question {choice.value}",
                                                          (ArtifactReference(part_path),), commands.AuthoringTarget.PART_OUTLINES)
                            prior_asks = first.list_history(activity="ask").entries
                            warning = await first.submit(held)
                            self.assertIs(warning.result.status, status.AWAITING_DECISION)
                            self.assertFalse(warning.history_warnings)
                            self._assert_response_tokens(warning.response_metadata, (73, 8))
                            lead_entry = first.list_history(activity="workflow_advice").entries[0]
                            decided = await first.decide(commands.CommandDecision(warning.result.pending_id, choice))
                            detail = first.read_history(lead_entry.record_id)
                            self.assertNotIn(held.question, json.dumps(detail.request))
                            self.assertNotIn(part_path, json.dumps(detail.request))
                            lead_prompt = next(event.content["text"] for event in detail.events if event.kind == "prompt")
                            self.assertNotIn(held.question, lead_prompt)
                            self.assertNotIn(part_path, lead_prompt)
                            self.assertEqual(detail.disposition.choice, choice.value)
                            self.assertEqual(detail.entry.timeout_seconds, 173)
                            self.assertGreaterEqual(detail.entry.elapsed_seconds, 0)
                            self._assert_response_tokens(detail.response_metadata, (73, 8))
                            if choice is commands.DecisionChoice.CANCEL:
                                self.assertIs(decided.result.status, status.CANCELLED)
                                self.assertEqual(first.list_history(activity="ask").entries, prior_asks)
                                self.assertIsNone(detail.disposition.related_record_id)
                            else:
                                self.assertIs(decided.result.status, status.COMPLETED)
                                self._assert_response_tokens(decided.response_metadata, (111, 12))
                                follow_up = first.list_history(activity="ask").entries[0]
                                self._assert_response_tokens(first.read_history(follow_up.record_id).response_metadata, (111, 12))
                                self.assertEqual(follow_up.command_id, lead_entry.command_id)
                                self.assertEqual(detail.disposition.related_record_id, follow_up.record_id)
                                self.assertIn(follow_up.record_id, {entry.record_id for entry in detail.related_entries})
                    finally:
                        (worktree / outline_path).write_text(completed_outline.text, encoding="utf-8")
                    revision = first.load_document(outline_path)
                    review = commands.ReviewDocument(PLOT_ARCHITECT, ArtifactReference(outline_path), revision.sha256)
                    self.assertIs((await first.submit(review)).result.status, status.COMPLETED)
                    existing = first.list_history().entries
                    self.assertIs((await first.submit(replace(review, expected_sha256="0" * 64))).result.status, status.STALE)
                    self.assertEqual(first.list_history().entries, existing)

                    selected_only = commands.AskSpecialist(PLOT_ARCHITECT, "Source capture failed", (ArtifactReference(part_path),))
                    with patch("story_writing_agents.writing_advice.NativeReadInvocation.capture", side_effect=OSError):
                        result = await first.submit(selected_only)
                    self.assertIs(result.result.status, status.FAILED)
                    self.assertFalse(result.history_warnings)
                    entry = first.list_history(activity="ask").entries[0]
                    detail = first.read_history(entry.record_id)
                    self.assertEqual(detail.request["sources"], [{"path": part_path, "line_range": None}])
                    self.assertTrue(entry.recording_complete)
                    self.assertFalse({"host_snapshot", "tool_return", "source_delivery"} & {event.kind for event in detail.events})

                    for question_text, (_, transmission, acceptance) in transmission_cases.items():
                        failed = await first.submit(commands.AskSpecialist(PLOT_ARCHITECT, question_text))
                        self.assertIs(failed.result.status, status.FAILED)
                        self.assertIsNone(failed.response_metadata)
                        self.assertFalse(failed.history_warnings)
                        entry = first.list_history(activity="ask").entries[0]
                        self.assertEqual((entry.transmission, entry.acceptance), (transmission, acceptance))
                        self.assertTrue(entry.recording_complete)
                        record = first.read_history(entry.record_id)
                        self.assertEqual(record.request["question"], question_text)
                        self.assertEqual(record.entry.timeout_seconds, 173)
                        self.assertGreaterEqual(record.entry.elapsed_seconds, 0)
                        self.assertIsNone(record.response)
                        self.assertIsNone(record.response_metadata)
                    notifications = []
                    progress = RequestProgress(lambda: notifications.append("reasoning_activity"))
                    with progress.observe():
                        active = asyncio.create_task(first.submit(commands.AskSpecialist(PLOT_ARCHITECT, "Cancel history")))
                        try:
                            await asyncio.wait_for(cancel_started.wait(), timeout=5)
                            in_progress = first.list_history(activity="ask").entries[0]
                            self.assertEqual(in_progress.status, "in_progress")
                            self.assertEqual(in_progress.timeout_seconds, 173)
                            self.assertIsNone(in_progress.elapsed_seconds)
                            self.assertTrue(in_progress.has_exchange)
                            self.assertEqual(notifications, ["reasoning_activity"])
                            self.assertTrue(progress.snapshot()["reasoning_observed"])
                            summary = progress.snapshot()["reasoning_summary"]
                            self.assertEqual(len(summary), 2048)
                            self.assertTrue(summary.startswith("…"))
                            self.assertTrue(summary.endswith("Public cancelled end"))
                            self.assertNotIn("\x00", summary)
                            self.assertNotIn("\u202e", summary)
                        finally:
                            active.cancel()
                            with self.assertRaises(asyncio.CancelledError):
                                await active
                    self.assertIsNone(reasoning_activity_observer())
                    self.assertEqual((progress.snapshot()["activity"], progress.snapshot()["reasoning_summary"]), (None, ""))

                    before_failure = first.list_history().entries
                    with patch("story_writing_agents.writing_history._next_sequence", side_effect=OSError("Fixture disk full")):
                        failed_recording = await first.submit(commands.AskSpecialist(PLOT_ARCHITECT, "Advice with no history space"))
                    self.assertIs(failed_recording.result.status, status.COMPLETED)
                    self.assertIsNotNone(failed_recording.response_metadata.elapsed)
                    self.assertEqual(failed_recording.advice.response_text, "Saved source advice.")
                    self._assert_response_tokens(failed_recording.response_metadata, (143, 15))
                    self.assertEqual([warning.code for warning in failed_recording.history_warnings], ["unavailable"])
                    observed_failure = first.list_history()
                    self.assertTrue(observed_failure.recording_unavailable)
                    self.assertEqual(observed_failure.entries, before_failure)

                    from story_writing_agents import writing_history
                    write_history = writing_history._write
                    for filename in ("00001.json", "response.json"):
                        def fail_history_write(directory, name, *args, **kwargs):
                            if name == filename:
                                raise OSError("Fixture history write failed")
                            return write_history(directory, name, *args, **kwargs)
                        with patch.object(writing_history, "_write", fail_history_write):
                            result = await first.submit(commands.AskSpecialist(PLOT_ARCHITECT, f"Failed record {filename}"))
                        self.assertIs(result.result.status, status.COMPLETED)
                        self.assertEqual([warning.code for warning in result.history_warnings], ["incomplete"])
                        partial = first.list_history(activity="ask").entries[0]
                        self.assertFalse(first.read_history(partial.record_id).entry.recording_complete)
                        self.assertEqual(result.history_warnings[0].record_id, partial.record_id)
                    retry_progress = RequestProgress(lambda: notifications.append("retry reasoning"))
                    with retry_progress.observe():
                        healthy = await first.submit(commands.AskSpecialist(PLOT_ARCHITECT, "Healthy history"))
                    self.assertFalse(retry_progress.snapshot()["reasoning_observed"])
                    self.assertEqual(notifications, ["reasoning_activity"])
                    self.assertIs(healthy.result.status, status.COMPLETED)
                    self.assertFalse(healthy.history_warnings)

                review_entry, = (entry for entry in first.list_history(activity="review").entries if entry.conversation_id is None)
                grouped_asks = first.list_history(agent_id=PLOT_ARCHITECT, activity="ask").entries
                self.assertEqual(next(entry.status for entry in grouped_asks if entry.title == "Cancel history"), "cancelled")
                cancelled_entry = next(entry for entry in grouped_asks if entry.title == "Cancel history")
                self.assertEqual(cancelled_entry.timeout_seconds, 173)
                self.assertGreaterEqual(cancelled_entry.elapsed_seconds, 0)
                cancelled = first.read_history(cancelled_entry.record_id)
                payload = (cancelled.request, cancelled.response, [event.content for event in cancelled.events])
                for private_text in ("reasoning_activity", "reasoning_observed", "Public cancelled", "reasoning_summary"):
                    self.assertNotIn(private_text, repr((cancelled, payload)))
                outcome, = (event.content for event in cancelled.events if event.kind == "outcome")
                self.assertEqual(outcome["elapsed_seconds"], cancelled_entry.elapsed_seconds)
                nonterminal = [event.content for event in cancelled.events if event.kind != "outcome"]
                self.assertNotIn("elapsed_seconds", repr((cancelled.request, cancelled.response, nonterminal)))
                ordinary = first.read_history(next(entry.record_id for entry in grouped_asks if entry.title == "Ordinary question"))
                self.assertEqual(ordinary.request["question"], "Ordinary question")
                self.assertEqual((ordinary.entry.status, ordinary.entry.recording_complete), ("completed", False))
                self.assertEqual(ordinary.entry.timeout_seconds, 173)
                self.assertGreaterEqual(ordinary.entry.elapsed_seconds, 0)
                self.assertEqual(review_entry.timeout_seconds, 173)
                self.assertIn("recording_error", [event.kind for event in ordinary.events])
                self.assertTrue(ordinary_timeouts)
                self.assertEqual(set(ordinary_timeouts), {173})

                original = first.load_document(outline_path)
                first.update_advice_settings(None, None, timeout_seconds=300)
                question = commands.AskSpecialist(PLOT_ARCHITECT, "Deadline probe")
                with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", one_shot):
                    expired = await first.submit(question)
                    self.assertIs(expired.result.status, status.FAILED)
                    self.assertIsNone(expired.response_metadata)
                    self.assertEqual(expired.result.message, "Agent response timed out after 300 seconds.")
                    self.assertEqual([warning.code for warning in expired.history_warnings], ["incomplete"])
                    entry = first.list_history(activity="ask").entries[0]
                    self.assertEqual(entry.status, "failed")
                    before = first.list_history().entries
                    with patch("story_writing_agents.writing_history._next_sequence", side_effect=OSError("Fixture disk full")):
                        unavailable = await first.submit(question)
                    self.assertEqual(unavailable.result.message, expired.result.message)
                    self.assertEqual([warning.code for warning in unavailable.history_warnings], ["unavailable"])
                    self.assertEqual(first.list_history().entries, before)
                    first.update_advice_settings(None, None, timeout_seconds=173)
                    self.assertIs((await first.submit(question)).result.status, status.COMPLETED)
                    recorded = first.read_history(entry.record_id)
                    self.assertIsNone(recorded.response)
                    outcome = next(event.content for event in recorded.events if event.kind == "outcome")
                    self.assertEqual((outcome["outcome"], outcome["timeout_seconds"], outcome["message"]),
                                     ("timeout", 300, expired.result.message))
                    self.assertEqual((recorded.entry.timeout_seconds, recorded.entry.elapsed_seconds),
                                     (300, outcome["elapsed_seconds"]))
                    self.assertGreaterEqual(recorded.entry.elapsed_seconds, 0)
                    self.assertEqual(first.load_document(outline_path), original)

                self._assert_response_metadata_selection()
                await self._exercise_overall_outline(first, worktree)
                self._exercise_outline_recovery(first, worktree)
                self._assert_outline_semantic_codecs()

                from subprocess import check_output

                before_commit = first.list_history(limit=200).entries
                saved_before_commit = first.load_document(outline_path)
                head_before_commit = check_output(["git", "rev-parse", "HEAD"], cwd=worktree).decode().strip()
                preview = first.prepare_commit((outline_path,), "Save history fixture outline")
                from story_writing_agents.writing_advisory_host import AdviceCleanupPending
                retire_worker = first._advice_requests.retire
                cleanup_failures = [AdviceCleanupPending("이전 에이전트 연결 정리가 아직 완료되지 않았습니다.")]
                def interrupted_post_commit_retirement():
                    if cleanup_failures:
                        raise cleanup_failures.pop()
                    return retire_worker()
                with patch.object(first._advice_requests, "retire", side_effect=interrupted_post_commit_retirement):
                    committed = first.confirm_commit(preview.preview_id)
                    if committed.status is status.AWAITING_DECISION:
                        final = first.decide_commit(commands.CommandDecision(committed.pending_id, commands.DecisionChoice.IGNORE))
                        self.assertIs(final.status, status.AWAITING_COMMIT_CONFIRMATION)
                        committed = first.finish_commit_confirmation(final.pending_id, approved=True)
                self.assertIs(committed.status, status.COMPLETED)
                self.assertEqual(cleanup_failures, [])
                head_after_commit = check_output(["git", "rev-parse", "HEAD"], cwd=worktree).decode().strip()
                self.assertNotEqual(head_after_commit, head_before_commit)
                self.assertEqual(check_output(["git", "rev-list", "--count", head_before_commit + "..HEAD"], cwd=worktree), b"1\n")
                self.assertEqual(first.load_document(outline_path).text, saved_before_commit.text)
                self.assertFalse(first._rebind_after_commit)
                self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree).decode().strip(), head_after_commit)
                committed_paths = check_output(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"], cwd=worktree)
                self.assertEqual(committed_paths.decode().splitlines(), [outline_path])
                self.assertEqual(first.list_history(limit=200).entries, before_commit)

                entries = first.list_history(limit=200).entries
                self.assertTrue({"outline_guide", "outline_review", "outline_placement", "outline_edit", "outline_transform"}
                                <= {entry.activity for entry in entries})
                first_page = first.list_history(limit=2)
                self.assertIsNotNone(first_page.next_cursor)
                remaining = first.list_history(before=first_page.next_cursor, limit=200)
                self.assertEqual(first_page.entries + remaining.entries, entries)
                self.assertEqual(len({entry.record_id for entry in entries}), len(entries))

                history_root = root / ".git" / "story-agent-history-v1" / "draft" / first._history._generation
                healthy_entry = next(entry for entry in entries if entry.title == "Healthy history")
                header_path = history_root / healthy_entry.record_id / "header.json"
                header_bytes = header_path.read_bytes()
                try:
                    header_path.write_bytes((history_root / review_entry.record_id / "header.json").read_bytes())
                    partial_page = first.list_history(limit=200)
                    self.assertNotIn(healthy_entry.record_id, {item.record_id for item in partial_page.entries})
                    self.assertTrue(any(issue.record_id == healthy_entry.record_id for issue in partial_page.read_issues))
                    self.assertEqual(first.read_history(review_entry.record_id).entry.record_id, review_entry.record_id)
                    with self.assertRaises(ValueError):
                        first.read_history(healthy_entry.record_id)
                finally:
                    header_path.write_bytes(header_bytes)

                request_path = history_root / review_entry.record_id / "request.json"
                request_bytes = request_path.read_bytes()
                try:
                    request_path.write_bytes((history_root / healthy_entry.record_id / "request.json").read_bytes())
                    partial_detail = first.read_history(review_entry.record_id)
                    self.assertIsNone(partial_detail.request)
                    self.assertTrue(any(issue.section == "request" for issue in partial_detail.read_issues))
                    self.assertEqual(first.read_history(healthy_entry.record_id).request["question"], "Healthy history")
                finally:
                    request_path.write_bytes(request_bytes)

                legacy_path = root / ".git" / "story-advisory-v1" / "draft" / first._history._generation / f"{legacy.conversation_id}.turns.json"
                legacy_bytes = legacy_path.read_bytes()
                try:
                    legacy_path.write_bytes(b"{}\n")
                    partial_page = first.list_history(limit=200)
                    self.assertNotIn(legacy_entry.record_id, {item.record_id for item in partial_page.entries})
                    self.assertTrue(partial_page.read_issues)
                    self.assertEqual(first.read_history(healthy_entry.record_id).request["question"], "Healthy history")
                finally:
                    legacy_path.write_bytes(legacy_bytes)

                try:
                    history_root.chmod(0o755)
                    with self.assertRaises(ValueError):
                        first.list_history()
                    with self.assertRaises(ValueError):
                        first.read_history(review_entry.record_id)
                finally:
                    history_root.chmod(0o700)

                recorded_paths = tuple((history_root / reported_record.entry.record_id).glob("*.json"))
                self.assertTrue(recorded_paths)
                conversation_path = legacy_path.with_name(f"{key}.turns.json")
                recorded_before = {file: file.read_bytes() for file in (*recorded_paths, conversation_path)}
                with WritingSession(root, "draft", **session_options) as reopened, patch(
                    "story_writing_agents.advisory_native_read.codex.run_codex_native_advice", new_callable=AsyncMock,
                ) as provider_call, patch.object(NativeAdvice, "run", new_callable=AsyncMock) as retained_call:
                    self.assertEqual(reopened.list_history(limit=200).entries, entries)
                    self.assertEqual(reopened.read_history(legacy_entry.record_id), earlier_detail)
                    self.assertEqual(reopened.read_history(review_entry.record_id), first.read_history(review_entry.record_id))
                    restored = reopened.read_history(reported_record.entry.record_id)
                    self.assertEqual((restored.entry, restored.events), (reported_record.entry, reported_record.events))
                    self._assert_response_tokens(restored.response_metadata, (120, 20))
                    self._assert_response_tokens(reopened.read_advisory_conversation(key)[1][0].response_metadata, (120, 20))
                    provider_call.assert_not_called()
                    retained_call.assert_not_called()
                self.assertEqual({file: file.read_bytes() for file in recorded_before}, recorded_before)
                with WritingSession.create(root, "history-other", **session_options) as isolated:
                    self.assertFalse(isolated.list_history().has_records)
                    with self.assertRaises(ValueError):
                        isolated.read_history(review_entry.record_id)
                    with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", one_shot):
                        self.assertIs((await isolated.submit(commands.AskSpecialist(PLOT_ARCHITECT, "Old generation"))).result.status,
                                      status.COMPLETED)
                        self.assertEqual(ordinary_timeouts[-1], 60)
                    old_generation = isolated._history._generation
                    old_entry, = isolated.list_history().entries
                    old_work = isolated.open_outline_help("Old generation temporary outline.")
                    old_work.open_preview(old_work.view().revision)
                    old_work.edit(old_work.view().revision, "Old generation must not be restored.")
                    old_work.close()
                # Reattach the same named branch to a new physical worktree in this disposable workspace.
                identity = require_ready_session_resources(root, "history-other").identity
                check_output(["git", "worktree", "remove", str(identity.worktree_root)], cwd=root)
                check_output(["git", "worktree", "add", str(identity.worktree_root), identity.branch], cwd=root)
                with WritingSession(root, "history-other", **session_options) as recreated:
                    self.assertNotEqual(recreated._history._generation, old_generation)
                    self.assertFalse(recreated.list_history().has_records)
                    with self.assertRaises(ValueError):
                        recreated.read_history(old_entry.record_id)
                    fresh = recreated.open_outline_help("")
                    self.assertEqual(fresh.view().text, "")
                    fresh.discard(fresh.view().revision)

                before_retirement = first.list_history(limit=200).entries

                async def retire_before_send(operation, _agent):
                    first.update_advice_settings(None, None, timeout_seconds=173)
                    first.close()
                    return await operation

                retired = await first.submit_advisory_turn(
                    key, commands.AskSpecialist(PLOT_ARCHITECT, "Retired"), request_id=f"{6:032x}",
                    run_advice=retire_before_send,
                )
                self.assertIs(retired.result.status, status.STALE)
                self.assertEqual(len(observed), 9)
                with WritingSession(root, "draft", **session_options) as reopened:
                    self.assertEqual(reopened.list_history(limit=200).entries, before_retirement)

                from story_writing_agents.writing_codex_path import LocalPathIdentity
                from story_writing_agents.writing_advice_catalog import catalog_executable_digest
                from story_writing_agents import writing_cli_settings as settings_module
                binary = root.parent / "preference-catalog-binary"
                binary.write_bytes(b"controlled catalog identity")
                identity = LocalPathIdentity.capture(binary, directory=False)
                selected_binary = patch.object(settings_module, "_selected_executable", return_value=identity)
                selected_binary.start()
                self.addCleanup(selected_binary.stop)
                catalog = ProviderCatalogDiscovery("codex", ProviderCatalogState.READY, ProviderCatalog("codex", (
                    ProviderModel("gpt-example", "Example", None, "medium", (ProviderEffort("medium", "Medium"),)),
                    ProviderModel("gpt-replacement", "Replacement", None, "high", (ProviderEffort("high", "High"),)),
                )), executable_identity=(identity.path, identity.device, identity.inode),
                    executable_digest=catalog_executable_digest(identity))
                settings = AdviceSettings(None).for_workspace(root).update_timeout("300")
                for field, value in (("provider", "codex"), ("model", "gpt-example"), ("effort", "medium")):
                    settings = settings.update_agent(root, PLOT_ARCHITECT, field, value, catalog)
                settings = settings.save(root)
                restored = AdviceSettings(None).for_workspace(root)
                with WritingSession(root, "draft", profiles=restored.profiles(root),
                                    timeout_seconds=restored.timeout_seconds, **session_options) as configured:
                    conversation = configured.create_advisory_conversation(PLOT_ARCHITECT, "Preferences")
                    unrelated = configured.create_advisory_conversation(PLOT_ARCHITECT, "Overlapping request")
                    active = asyncio.create_task(configured.submit_advisory_turn(
                        conversation.conversation_id, commands.AskSpecialist(PLOT_ARCHITECT, "Preference pending"),
                    ))
                    try:
                        await asyncio.wait_for(preference_started.wait(), timeout=5)
                        previous_connection = observed[-1][0]
                        updated = restored.update_timeout("600")
                        for field, value in (("model", "gpt-replacement"), ("effort", "high")):
                            updated = updated.update_agent(root, PLOT_ARCHITECT, field, value, catalog)
                        configured.update_advice_settings(
                            updated.profiles(root), updated.languages(), timeout_seconds=updated.timeout_seconds,
                            persist=lambda: updated.save(root),
                        )
                        self.assertTrue(previous_connection.is_open)
                        observed_before_overlap = len(observed)
                        history_before_overlap = configured.list_history().entries
                        with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice",
                                   side_effect=AssertionError("Overlapping advice reached the provider")) as overlapping:
                            ordinary = await asyncio.wait_for(configured.submit(
                                commands.AskSpecialist(PLOT_ARCHITECT, "Overlap ordinary"),
                            ), timeout=5)
                            other_turn = await asyncio.wait_for(configured.submit_advisory_turn(
                                unrelated.conversation_id, commands.AskSpecialist(PLOT_ARCHITECT, "Overlap conversation"),
                            ), timeout=5)
                            overlapping.assert_not_awaited()
                        for blocked in (ordinary, other_turn):
                            self.assertIs(blocked.result.status, status.NEEDS_INPUT)
                            self.assertTrue(blocked.result.message)
                        self.assertEqual(len(observed), observed_before_overlap)
                        self.assertEqual(configured.list_history().entries, history_before_overlap)
                        self.assertEqual(configured.read_advisory_conversation(unrelated.conversation_id)[1:], ((), None))
                    finally:
                        preference_release.set()
                        admitted = await asyncio.wait_for(active, timeout=5)
                    self.assertIs(admitted.result.status, status.COMPLETED)
                    self.assertEqual((*observed[-1][3:], conversation_timeouts[-1]), ("gpt-example", "medium", 300))
                    self.assertEqual(admitted.response_metadata.effort, "high")
                    saved = configured.read_history(admitted.history_record_id)
                    self.assertEqual(saved.entry.effort, "medium")
                    self.assertEqual(saved.response_metadata.effort, "high")
                    reported = {row["label"]: row["value"] for row in detail_payload(saved)["execution_metadata"]}
                    self.assertEqual(reported["마지막으로 보고된 스레드 추론 수준"], "high (thread/settings/updated)")
                    continued = await configured.submit_advisory_turn(
                        conversation.conversation_id, commands.AskSpecialist(PLOT_ARCHITECT, "Preference changed"),
                    )
                    self.assertIs(continued.result.status, status.COMPLETED)
                    self.assertIsNot(observed[-1][0], previous_connection)
                    self.assertEqual((*observed[-1][3:], conversation_timeouts[-1]), ("gpt-replacement", "high", 600))
                    self.assertEqual([item["question"] for item in observed[-1][2]["historical_context"]], ["Preference pending"])
                    entries = configured.list_history(conversation_id=conversation.conversation_id).entries
                    self.assertEqual([(entry.model, entry.effort, entry.timeout_seconds) for entry in entries],
                                     [("gpt-replacement", "high", 600), ("gpt-example", "medium", 300)])

                    await self._exercise_independent_advice_requests(
                        configured, NativeAdvice, outline_path, part_path, missing_ending, completed_outline.text,
                    )

                    # Independent-request recovery deliberately closed configured.
                    # Reopen its saved session for the separate admission contract.
                    with WritingSession(root, "draft", profiles=dict(configured._profiles),
                                        timeout_seconds=configured._timeout_seconds, **session_options) as available:
                        await self._exercise_availability_admission(available, NativeAdvice, completed_outline.text)

        boundary = "story_writing_agents.advisory_native_read.codex.CodexNativeAdviceThread"
        with TemporaryDirectory() as directory, patch(boundary, NativeAdvice), workspace_git_identity():
            root = Path(directory).resolve() / "advisory"
            initialize_writing_workspace(root)
            asyncio.run(exercise_continuation(root))

        from terminal_markdown_editor import Advice, Ask, ChangeMode, Decide, ReplyStatus, Review, SourceScope

        from story_writing_agents.agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, PLOT_ARCHITECT
        from story_writing_agents.document_modes import CRITERIA
        from story_writing_agents.writing_artifacts import ArtifactLineRange, ArtifactReference
        from story_writing_agents.writing_editor import WritingEditor, WritingEditorWorkspace

        manuscript = "manuscript/part-01/opening.md"
        draft = commands.DocumentRevision(manuscript, "Saved first\r\nSaved second")
        revisions = {
            path: commands.DocumentRevision(
                path, "\n".join(f"## {heading.replace('_', ' ').title()}\nFixture." for heading in (*criteria, "evidence")),
            )
            for path, criteria in CRITERIA.items()
        }
        revisions[manuscript] = draft
        workspace = Mock(spec=WritingEditorWorkspace)
        selected = ArtifactReference(outline_path, ArtifactLineRange(1, 2))
        workspace.available_references.return_value = (selected,)
        workspace.manuscripts.return_value = (manuscript,)
        workspace.advice_for.return_value = Advice("Fixture review", EXECUTION_SPECIALIST)
        host = Mock(spec=commands.WritingCommandHost)
        inspection = commands.CommandInspection("head", "editor-proof", tuple(revisions.values()))
        host.inspect.return_value = inspection
        host.execute.return_value = commands.CommandResult(commands.CommandStatus.COMPLETED)
        composer = WritingEditor(
            commands.WritingCommandSession("editor", "worktree", host),
            workspace,
            commands.OpenDocument(commands.AuthoringTarget.GLOBAL_OUTLINE),
        )

        for mode, specialist in zip(
            commands.AuthoringTarget,
            (PLOT_ARCHITECT, PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, EXECUTION_SPECIALIST),
            strict=True,
        ):
            path = manuscript if mode is commands.AuthoringTarget.MANUSCRIPT else None
            event = ChangeMode(mode.value, path)
            workspace.opened_document.return_value = revisions[path or mode.value]
            reply = composer.handle(event)
            self.assertIs(reply.status, ReplyStatus.COMPLETED)
            composer.session.receive(event, reply)
            self.assertEqual(composer.session.document.default_specialist, specialist)
            self.assertIs(type(host.execute.call_args.args[0].arguments), commands.OpenDocument)
        self.assertEqual(host.execute.call_count, 5)
        workspace.advice_for.assert_not_called()
        host.reset_mock()

        composer.session.handle_event("text\tUnsaved ")
        buffer = (composer.session.text, composer.session.cursor, composer.session.revision)
        assert draft.sha256 is not None
        scope = SourceScope(manuscript, 2, 2, draft.sha256)
        review = Review(EXECUTION_SPECIALIST, scope, draft.sha256, (SourceScope(outline_path, 1, 2),))
        self.assertIs(composer.handle(replace(review, expected_revision="0" * 64)).status, ReplyStatus.NEEDS_INPUT)
        self.assertIs(
            composer.handle(Ask(EXECUTION_SPECIALIST, "Question?", (SourceScope(part_path),), "manuscript")).status,
            ReplyStatus.NEEDS_INPUT,
        )
        host.inspect.assert_not_called()

        warning = commands.WritingWarning(commands.WarningCode.BROKEN_REFERENCE, manuscript, draft.sha256, line=2)
        host.inspect.return_value = replace(inspection, warnings=(warning,))
        for ignore, expected in ((False, ReplyStatus.CANCELLED), (True, ReplyStatus.COMPLETED)):
            reply = composer.handle(review)
            self.assertIs(reply.status, ReplyStatus.AWAITING_DECISION)
            composer.session.receive(review, reply)
            assert reply.pending_id is not None
            choice = Decide(reply.pending_id, ignore)
            decided = composer.handle(choice)
            self.assertIs(decided.status, expected)
            composer.session.receive(choice, decided)
            self.assertIs(composer.handle(choice).status, ReplyStatus.STALE)
            self.assertEqual((composer.session.text, composer.session.cursor, composer.session.revision), buffer)
            self.assertEqual(host.execute.call_count, int(ignore))
        self.assertEqual(
            host.execute.call_args.args[0].arguments,
            commands.ReviewDocument(EXECUTION_SPECIALIST, ArtifactReference(manuscript, ArtifactLineRange(2, 2)),
                                    draft.sha256, (selected,)),
        )
        self.assertEqual(composer.session.previous_reviews, [workspace.advice_for.return_value])

    def _assert_worker_retirement_timeout_contract(self) -> None:
        from concurrent.futures import Future
        from unittest.mock import Mock, patch
        from story_writing_agents import writing_advice_requests as requests_module
        from story_writing_agents.writing_advisory_host import AdviceCleanupPending

        requests = requests_module.WritingAdviceRequests()
        owner_loop = Mock()
        owner_loop.is_closed.return_value = False
        owner_loop.is_running.return_value = True
        owner_thread = Mock()
        owner_thread.is_alive.return_value = True
        requests._loop, requests._thread = owner_loop, owner_thread
        settlement = Future()
        real_result = settlement.result
        observed_timeouts = []

        def bounded_result(*, timeout):
            observed_timeouts.append(timeout)
            self.assertEqual(timeout, 10)
            if not settlement.done():
                raise TimeoutError("controlled shutdown deadline")
            return real_result(timeout=0)

        def schedule_shutdown(coroutine, loop):
            self.assertIs(loop, owner_loop)
            coroutine.close()
            return settlement

        with patch.object(requests_module.asyncio, "run_coroutine_threadsafe", side_effect=schedule_shutdown) as scheduled, patch.object(
            settlement, "result", side_effect=bounded_result,
        ):
            for _attempt in range(2):
                with self.assertRaises(AdviceCleanupPending):
                    requests.retire()
                self.assertIs(requests._retirement, settlement)
                self.assertIs(requests._thread, owner_thread)
                self.assertIs(requests._loop, owner_loop)
                self.assertFalse(settlement.cancelled())
                owner_thread.join.assert_not_called()
            scheduled.assert_called_once()
            self.assertEqual(observed_timeouts, [10, 10])
            settlement.set_result(None)
            with self.assertRaises(AdviceCleanupPending):
                requests.retire()
            owner_thread.join.assert_called_once_with(timeout=10)
            self.assertIs(requests._thread, owner_thread)
            self.assertIs(requests._loop, owner_loop)
            self.assertTrue(requests.cleanup_pending)
            # A failed physical join is not reported as a successful exit.
            owner_thread.is_alive.return_value = False
            requests.retire()
            scheduled.assert_called_once()
            self.assertIsNone(requests._thread)
            self.assertIsNone(requests._loop)
            join_count = owner_thread.join.call_count
            requests.retire()
            self.assertEqual(owner_thread.join.call_count, join_count)

    def _assert_interrupted_session_close_contract(self) -> None:
        from concurrent.futures import Future
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock, patch
        from tests.helpers import workspace_git_identity
        from story_writing_agents import WritingSession, initialize_writing_workspace
        from story_writing_agents import writing_advice_requests as requests_module

        with TemporaryDirectory() as directory, workspace_git_identity():
            root = Path(directory)
            initialize_writing_workspace(root)
            for boundary in ("settlement", "join"):
                session = WritingSession.create(root, "interrupt-" + boundary)
                requests = session._advice_requests
                loop, thread = Mock(), Mock()
                loop.is_closed.return_value = False
                loop.is_running.return_value = True
                thread.is_alive.return_value = False
                requests._loop, requests._thread = loop, thread
                settlement = Future()
                if boundary == "join":
                    settlement.set_result(None)
                result = settlement.result
                interrupted = [KeyboardInterrupt("controlled " + boundary)]

                def settle(*, timeout):
                    self.assertEqual(timeout, 10)
                    if boundary == "settlement" and interrupted:
                        raise interrupted.pop()
                    return result(timeout=0)

                def join(*, timeout):
                    self.assertEqual(timeout, 10)
                    if boundary == "join" and interrupted:
                        raise interrupted.pop()

                def schedule(coroutine, owner):
                    self.assertIs(owner, loop)
                    coroutine.close()
                    return settlement

                thread.join.side_effect = join
                commit_host, editor_runner = Mock(), Mock()
                session._commit_host, session._editor_runner = commit_host, editor_runner
                with patch.object(requests_module.asyncio, "run_coroutine_threadsafe", side_effect=schedule) as scheduled, patch.object(
                    settlement, "result", side_effect=settle,
                ):
                    try:
                        with self.assertRaisesRegex(KeyboardInterrupt, "controlled " + boundary):
                            session.close()
                        self.assertTrue(session._closed)
                        self.assertIs(requests._thread, thread)
                        self.assertIs(requests._loop, loop)
                        self.assertFalse(settlement.cancelled())
                        if not settlement.done():
                            self.assertIs(requests._retirement, settlement)
                            settlement.set_result(None)
                        session.close()
                        self.assertIsNone(requests._thread)
                        self.assertIsNone(requests._loop)
                        commit_host.close.assert_called_once_with()
                        editor_runner.close.assert_called_once_with()
                        session.close()
                        commit_host.close.assert_called_once_with()
                        editor_runner.close.assert_called_once_with()
                        scheduled.assert_called_once()
                    finally:
                        interrupted.clear()
                        if not settlement.done():
                            settlement.set_result(None)
                        session.close()

    def _assert_response_tokens(self, metadata, expected) -> None:
        self.assertIsNotNone(metadata)
        self.assertEqual((metadata.input_tokens, metadata.output_tokens), expected)

    def _assert_response_metadata_selection(self) -> None:
        from story_writing_agents.writing_editor_advice_panel import cell_width, response_footer_lines, response_footer_rows
        from story_writing_agents.writing_response_metadata import (
            ResponseMetadata, ResponseObservations, decode_response_metadata, elapsed_label,
        )
        from story_writing_agents.writing_ui_text import response_metadata_payload
        legacy = {"model": "stored", "effort": "low", "elapsed": 8.43}
        self.assertEqual(decode_response_metadata(legacy), ResponseMetadata("stored", "low", 8.43))
        self.assertEqual(decode_response_metadata({**legacy, "input_tokens": -1, "output_tokens": 0}),
                         ResponseMetadata("stored", "low", 8.43, output_tokens=0))

        synthetic = ResponseObservations(None, None, provider="fixture-provider")
        identity = {"thread_id": "fixture-thread", "call_id": "fixture-call"}
        synthetic.observe("turn_submit_attempt", identity)
        synthetic.observe("turn_started", {**identity, "turn_id": "fixture-turn"})
        usage = {**identity, "turn_id": "fixture-turn", "provider": "fixture-provider",
                 "input_tokens": 67, "output_tokens": None}
        synthetic.observe("response_usage", usage)
        self._assert_response_tokens(synthetic.finish(None), (67, None))
        synthetic.observe("response_usage", usage)
        self._assert_response_tokens(synthetic.finish(None), (67, None))

        observed = ResponseObservations("requested", "high")

        def event(kind, **values):
            observed.observe(kind, {"thread_id": "thread-a", **values})

        def configuration(**values):
            event("thread_configuration", source="thread/settings/updated", **values)

        def reroute(before, after, turn="active", **values):
            event("model_rerouted", source="model/rerouted", from_model=before,
                  to_model=after, turn_id=turn, **values)

        configuration(model="reported", effort="low", inherited=True)
        event("turn_submit_attempt")
        reroute("reported", "first-fallback")
        event("turn_started", turn_id="active")
        reroute("first-fallback", "last-fallback")
        reroute("reported", "foreign", thread_id="thread-b")
        reroute("reported", "earlier", turn="previous")
        self.assertEqual(observed.finish(8.43), ResponseMetadata("last-fallback", "high", 8.43))
        configuration(effort="medium")
        configuration(model="newly-reported")
        self.assertEqual(observed.finish(0.04), ResponseMetadata("last-fallback", "medium", 0.04))
        configuration(effort=None)
        event("turn_submit_attempt")
        event("turn_started", turn_id="next")
        self.assertEqual(observed.finish(0), ResponseMetadata("newly-reported", "high", 0))
        self.assertEqual(ResponseObservations(None, None).finish(None), ResponseMetadata())
        for provider in ("antigravity", "codex"):
            selected = ResponseObservations(None, None)
            selected.observe("thread_configuration", {
                "thread_id": "native-session", "source": "session/new", "model_provider": provider,
                "model": "gemini-4-hydrogen", "effort": "low",
            })
            expected = ResponseMetadata("gemini-4-hydrogen", "low") if provider == "antigravity" else ResponseMetadata()
            self.assertEqual(selected.finish(None), expected)
        self.assertEqual([elapsed_label(seconds) for seconds in (None, 0, 0.04, 8.43)],
                         ["미확인", "0초", "0.1초 미만", "8.4초"])
        for input_tokens, output_tokens, expected in (
            (None, 0, ("미확인", "0")),
            (124_560, 999_999, ("124,560", "999,999")),
            (1_000_000, 1_000_999, ("1.000M", "1.000M")),
            (1_001_000, 1_234_999, ("1.001M", "1.234M")),
        ):
            payload = response_metadata_payload(ResponseMetadata(input_tokens=input_tokens, output_tokens=output_tokens))
            self.assertEqual((payload["input_tokens"], payload["output_tokens"]), expected)
        label = response_metadata_payload(ResponseMetadata("gpt-5.4", "high", 8.43, 124_560, 8_217))
        usage = "(입력) 124,560 -> (출력) 8,217"
        configuration = "gpt-5.4/high  8.4초"
        wide = response_footer_lines(label, 100)
        self.assertEqual(response_footer_rows(label, 100)[0].text, "─" * 99)
        self.assertEqual(len(wide), 1)
        self.assertEqual(wide[0].strip(), f"{usage} │ {configuration}")
        self.assertEqual(cell_width(wide[0]), 99)
        narrow = response_footer_lines(label, 38)
        self.assertEqual([line.strip() for line in narrow], [configuration, usage])
        self.assertEqual([cell_width(line) for line in narrow], [37, 37])
        decorated = response_footer_rows(label, 38)
        self.assertEqual([row.text for row in decorated], ["─" * 37, *narrow])
        self.assertEqual([row.runs[-1][1] for row in decorated], ["line", "muted", "usage"])
        long_model = "regulated-example-long-model-release-2026"
        wrapped = response_footer_lines(label | {"model": long_model}, 38)
        self.assertIn(long_model, "".join(line.strip() for line in wrapped))
        self.assertTrue(all(cell_width(line) == 37 for line in wrapped))

    async def _exercise_availability_admission(self, session, native_class, text, *, refresh_only=False):
        import asyncio
        import sys
        from pathlib import Path
        from unittest.mock import patch
        from story_writing_agents.agents import PLOT_ARCHITECT
        from story_writing_agents.writing_commands import AskSpecialist, CommandStatus
        from story_writing_agents.writing_outline import OutlineUnavailable
        from story_writing_agents.writing_advice_availability import AvailabilityDecision, AvailabilityState, ProviderObservationScope

        from story_writing_agents.advisory_native_read import NativeReadInvocation
        profiles = dict(session._profiles)
        profile = profiles[PLOT_ARCHITECT]
        binary = Path(sys.executable).resolve()
        stat = binary.stat()
        scope = ProviderObservationScope("codex", binary, stat.st_dev, stat.st_ino, "controlled-admission")
        path = "core_documents/global_outline.md"
        if not refresh_only:
            from story_writing_agents.writing_advice_preferences import PreferenceUpdateTicket
            prior_profiles = dict(session._profiles)
            prior_ticket = session._settings_ticket
            for error_type in (OSError, KeyboardInterrupt):
                def failed_persist():
                    raise error_type("fixture legacy persist interrupted")
                with self.assertRaises(error_type):
                    session.update_advice_settings(prior_profiles, None, persist=failed_persist)
                self.assertEqual(session._profiles, prior_profiles)
                self.assertIs(session._settings_ticket, prior_ticket)
                self.assertIsNone(session._staged_commands)
                session.update_advice_settings(prior_profiles, None)
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as external_directory:
                external = Path(external_directory) / "caller-owned-write"
                def externally_changed_persist():
                    external.write_bytes(b"callback committed its own external effect")
                    raise OSError("external callback failed after writing")
                with self.assertRaises(OSError):
                    session.update_advice_settings(prior_profiles, None, persist=externally_changed_persist)
                self.assertEqual(external.read_bytes(), b"callback committed its own external effect")
                self.assertEqual(session._profiles, prior_profiles)
                self.assertIs(session._settings_ticket, prior_ticket)
            committed_callbacks = []
            cleanup_attempts = []
            actual_retire = session._retire_commands
            cleanup_profile = replace(profile, model="committed-before-cleanup", effort="high")
            def committed_persist():
                committed_callbacks.append(True)
            def post_commit_cleanup(prepared):
                actual_retire(prepared)
                cleanup_attempts.append(prepared)
                if len(cleanup_attempts) == 1:
                    raise OSError("fixture cleanup after successful persistence")
            with patch.object(session, "_retire_commands", side_effect=post_commit_cleanup):
                session.update_advice_settings({**profiles, PLOT_ARCHITECT: cleanup_profile}, None,
                    persist=committed_persist)
            self.assertEqual(committed_callbacks, [True])
            self.assertTrue(cleanup_attempts)
            self.assertEqual(session._profiles[PLOT_ARCHITECT].model, "committed-before-cleanup")
            self.assertEqual(session._commands._service._bindings[PLOT_ARCHITECT].model, "committed-before-cleanup")
            session.update_advice_settings(profiles, None)
            # This time abort itself fails before releasing the resource.
            # The host must retain the old continuation until owner-thread retry.
            from threading import get_ident
            from unittest.mock import Mock
            cleanup_owner = get_ident()
            abort_calls = []
            release_resource = [False]
            old_host = session._commands
            old_connection = old_host._connection
            native_resource = Mock()
            def abort_resource():
                abort_calls.append(get_ident())
                if get_ident() != cleanup_owner:
                    raise RuntimeError("fixture native resource belongs to its owner thread")
                if not release_resource[0]:
                    raise OSError("fixture abort failed before resource release")
            native_resource.abort.side_effect = abort_resource
            old_connection._thread = native_resource
            old_connection._loop = asyncio.get_running_loop()
            persisted = []
            session.update_advice_settings({**profiles, PLOT_ARCHITECT: cleanup_profile}, None,
                persist=lambda: persisted.append(True))
            self.assertEqual(persisted, [True])
            self.assertEqual(session._profiles[PLOT_ARCHITECT].model, "committed-before-cleanup")
            self.assertTrue(session.advice_cleanup_pending)
            self.assertIn(old_connection, old_host._retired_connections)
            self.assertIs(old_connection._thread, native_resource)
            self.assertFalse(session.retry_advice_cleanup())
            self.assertIs(old_connection._thread, native_resource)
            self.assertIn(old_connection, old_host._retired_connections)
            self.assertGreaterEqual(len(abort_calls), 2)
            self.assertFalse(await asyncio.to_thread(session.retry_advice_cleanup))
            self.assertIs(old_connection._thread, native_resource)
            self.assertIn(old_connection, old_host._retired_connections)
            release_resource[0] = True
            self.assertTrue(session.retry_advice_cleanup())
            self.assertIsNone(old_connection._thread)
            self.assertNotIn(old_connection, old_host._retired_connections)
            released_call_count = len(abort_calls)
            self.assertTrue(session.retry_advice_cleanup())
            self.assertEqual(len(abort_calls), released_call_count)
            self.assertEqual(abort_calls[-1], cleanup_owner)
            session.update_advice_settings(profiles, None)
            previous_timeout = session._timeout_seconds
            owner = session._commands
            prior_binding = owner._service._bindings[PLOT_ARCHITECT]
            next_profile = replace(profile, model="staged-next", effort="high")
            install_ticket = PreferenceUpdateTicket()
            with self.assertRaises(KeyboardInterrupt):
                with patch.object(owner, "adopt_execution", side_effect=KeyboardInterrupt("fixture staged install interruption")):
                    with session._command_admission() as (active_owner, allowed):
                        self.assertIs(active_owner, owner)
                        self.assertTrue(allowed)
                        session.update_advice_settings({**profiles, PLOT_ARCHITECT: next_profile}, None,
                            timeout_seconds=173, ticket=install_ticket)
                        staged = session._staged_commands
                        self.assertIsNotNone(staged)
                        self.assertIs(owner._service._bindings[PLOT_ARCHITECT], prior_binding)
                        self.assertEqual(staged._service._bindings[PLOT_ARCHITECT].model, "staged-next")
                        self.assertTrue(session._settings_recheck_required())
                        install_ticket.settle()
            self.assertIs(session._staged_commands, staged)
            self.assertEqual(session._active_command_calls, 0)
            self.assertIs(owner._service._bindings[PLOT_ARCHITECT], prior_binding)
            with session._command_admission() as (recovered_owner, allowed):
                self.assertIs(recovered_owner, owner)
                self.assertTrue(allowed)
                self.assertIsNone(session._staged_commands)
                binding = recovered_owner._service._bindings[PLOT_ARCHITECT]
                self.assertEqual((binding.model, binding.effort, binding.timeout_seconds), ("staged-next", "high", 173))
            session.update_advice_settings(profiles, None, timeout_seconds=previous_timeout, availability={})

        if not refresh_only:
            from story_writing_agents.advisory_native_read import CodexNativeAdviceResult, NativeReadReceipt
            from story_writing_agents.agents import CHARACTER_CUSTODIAN
            started, release = asyncio.Event(), asyncio.Event()
            observed = []
            from threading import Event
            editor_started, editor_release = Event(), Event()
            c_profile = replace(profile, model="snapshot-C", effort="low")
            d_profile = replace(profile, model="snapshot-D", effort="high")
            c_profiles = {**profiles, PLOT_ARCHITECT: c_profile}
            session.update_advice_settings(c_profiles, None, timeout_seconds=60,
                availability={PLOT_ARCHITECT: AvailabilityDecision(c_profile, None, AvailabilityState.UNKNOWN)})

            async def delivered(invocation, *, model, effort, timeout_seconds, user_request, observer=None, **_):
                observed.append((model, effort, timeout_seconds))
                if json.loads(user_request).get("question") == "Editor snapshot C":
                    editor_started.set()
                    if not await asyncio.to_thread(editor_release.wait, 5):
                        raise AssertionError("Editor snapshot barrier timed out")
                if len(observed) == 1:
                    started.set()
                    await release.wait()
                if observer is not None:
                    observer("turn_submit_attempt", {"call_id": invocation.call_id, "thread_id": "snapshot-thread"})
                    observer("prompt", {"text": user_request, "call_id": invocation.call_id})
                    observer("turn_started", {"thread_id": "snapshot-thread", "turn_id": invocation.call_id})
                receipts = tuple(NativeReadReceipt(invocation.call_id, read_id, proof.source.reference.path,
                    proof.line_range, True, proof.source_sha256, proof.source_sha256, 1, "snapshot-fixture")
                    for read_id, proof in zip(invocation.read_ids, invocation.source_proofs))
                return CodexNativeAdviceResult({"response_text": "Snapshot retained.", "cited_read_ids": []}, receipts)

            with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", delivered):
                active = asyncio.create_task(session.submit(AskSpecialist(PLOT_ARCHITECT, "Snapshot admission C")))
                try:
                    await asyncio.wait_for(started.wait(), 5)
                    session.update_advice_settings({**profiles, PLOT_ARCHITECT: d_profile}, None, timeout_seconds=180,
                        availability={PLOT_ARCHITECT: AvailabilityDecision(d_profile, None, AvailabilityState.UNKNOWN)})
                finally:
                    release.set()
                self.assertIs((await asyncio.wait_for(active, 5)).result.status, CommandStatus.COMPLETED)
                self.assertIs((await session.submit(AskSpecialist(PLOT_ARCHITECT, "Snapshot admission D"))).result.status,
                              CommandStatus.COMPLETED)
                self.assertEqual(observed[:2], [("snapshot-C", "low", 60), ("snapshot-D", "high", 180)])
                entries = session.list_history().entries
                c_entry = next(entry for entry in entries if entry.title == "Snapshot admission C")
                self.assertEqual((c_entry.model, c_entry.effort, c_entry.timeout_seconds), ("snapshot-C", "low", 60))
                session.update_advice_settings(c_profiles, None, timeout_seconds=60,
                    availability={PLOT_ARCHITECT: AvailabilityDecision(c_profile, None, AvailabilityState.UNKNOWN)})
                editor = session.start_advice_request(AskSpecialist(PLOT_ARCHITECT, "Editor snapshot C"), document_path=path)
                try:
                    self.assertTrue(await asyncio.to_thread(editor_started.wait, 5))
                    session.update_advice_settings({**profiles, PLOT_ARCHITECT: d_profile}, None, timeout_seconds=180,
                        availability={PLOT_ARCHITECT: AvailabilityDecision(d_profile, None, AvailabilityState.UNKNOWN)})
                finally:
                    editor_release.set()
                async def editor_finished(request):
                    while True:
                        result = session.poll_advice_request(request.request_id)
                        if result.state in {"completed", "failed", "cancelled"}:
                            return result
                        await asyncio.sleep(0.01)
                self.assertEqual((await asyncio.wait_for(editor_finished(editor), 5)).state, "completed")
                next_editor = session.start_advice_request(AskSpecialist(PLOT_ARCHITECT, "Editor snapshot D"), document_path=path)
                self.assertEqual((await asyncio.wait_for(editor_finished(next_editor), 5)).state, "completed")
                self.assertEqual(observed[-2:], [("snapshot-C", "low", 60), ("snapshot-D", "high", 180)])
                editor_entry = next(entry for entry in session.list_history().entries if entry.title == "Editor snapshot C")
                self.assertEqual((editor_entry.model, editor_entry.effort, editor_entry.timeout_seconds), ("snapshot-C", "low", 60))
                session.update_advice_settings(profiles, None,
                    availability={PLOT_ARCHITECT: AvailabilityDecision(profile, None, AvailabilityState.UNKNOWN, exact_choice_safe=False)})
                self.assertIs((await session.submit(AskSpecialist(CHARACTER_CUSTODIAN, "Independent role"))).result.status,
                              CommandStatus.COMPLETED)
        try:
            decisions = ((None,) if refresh_only else (
                AvailabilityDecision(profile, None, AvailabilityState.UNKNOWN, exact_choice_safe=False),
                AvailabilityDecision(profile, scope, AvailabilityState.UNAVAILABLE)))
            for decision in decisions:
                if decision is not None:
                    session.update_advice_settings(profiles, None, availability={PLOT_ARCHITECT: decision})
                with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", side_effect=AssertionError("blocked native call")) as once, patch.object(
                    native_class, "run", side_effect=AssertionError("blocked retained call"),
                ) as retained, patch.object(NativeReadInvocation, "capture", wraps=NativeReadInvocation.capture) as saved_capture, patch.object(
                    NativeReadInvocation, "capture_virtual", wraps=NativeReadInvocation.capture_virtual) as virtual_capture, patch("story_writing_agents.advisory_native_read._codex_app_server._validate_launch",
                    side_effect=AssertionError("blocked Plot launch")) as plot_launch:
                    result = await session.submit(AskSpecialist(PLOT_ARCHITECT, "Blocked selection"))
                    self.assertIs(result.result.status, CommandStatus.FAILED)
                    request = session.start_advice_request(AskSpecialist(PLOT_ARCHITECT, "Blocked editor selection"), document_path=path)
                    async def finished():
                        while True:
                            snapshot = session.poll_advice_request(request.request_id)
                            if snapshot.state in {"completed", "failed", "cancelled"}:
                                return snapshot
                            await asyncio.sleep(0.01)
                    snapshot = await asyncio.wait_for(finished(), 5)
                    self.assertEqual(snapshot.state, "failed")
                    helper = session.open_outline_help(text)
                    try:
                        before = helper.view()
                        with self.assertRaisesRegex(OutlineUnavailable, "모델 또는 추론 수준"):
                            await helper.reevaluate(before.revision, before.state_revision)
                        self.assertEqual(helper.view().text, before.text)
                    finally:
                        helper.discard(helper.view().revision)
                    once.assert_not_called()
                    retained.assert_not_called()
                    plot_launch.assert_not_called()
                    saved_capture.assert_not_called()
                    virtual_capture.assert_not_called()
                    self.assertIn("모델 또는 추론 수준", snapshot.error or "")
                    entries = session.list_history().entries
                    self.assertTrue(any(entry.status == "failed" for entry in entries))
                    if refresh_only:
                        self.assertEqual(session._profiles[PLOT_ARCHITECT].model, "model-B")
                        self.assertFalse(session._availability[PLOT_ARCHITECT].exact_choice_safe)
        finally:
            session.update_advice_settings(profiles, None, availability={})

        if not refresh_only:
            from tempfile import TemporaryDirectory
            from story_writing_agents import WritingSession, initialize_writing_workspace
            from story_writing_agents.writing_cli_settings import AdviceSettings
            from story_writing_agents.provider_catalog import ProviderCatalogDiscovery, ProviderCatalogState
            with TemporaryDirectory() as temporary:
                root = Path(temporary) / "catalog-refresh"
                initialize_writing_workspace(root)
                config_path = root / "config" / "agent_configs.json"
                config = json.loads(config_path.read_text())
                config[PLOT_ARCHITECT]["codex_model"] = "model-A"
                config_path.write_text(json.dumps(config))
                legacy = root / ".git" / "story-advice-settings.json"
                legacy.write_text(json.dumps({"version": 1, "agents": {PLOT_ARCHITECT: {
                    "provider": "codex", "model": None, "effort": "high", "effort_model": "model-A",
                }}}))
                settings = AdviceSettings(None).for_workspace(root)
                pending = [None]
                initial_profiles = settings.profiles(root)
                initial_availability = settings.availability_for(initial_profiles)
                self.assertEqual((initial_profiles[PLOT_ARCHITECT].model, initial_profiles[PLOT_ARCHITECT].effort),
                                 ("model-A", "high"))
                with WritingSession.create(root, "refresh", profiles=initial_profiles,
                    availability=initial_availability, codex_executable=binary,
                    refresh_profiles=lambda: settings.execution_after_catalog(root, lambda: pending[0])) as refreshed:
                    config[PLOT_ARCHITECT]["codex_model"] = "model-B"
                    config_path.write_text(json.dumps(config))
                    pending[0] = ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED)
                    await self._exercise_availability_admission(refreshed, native_class, text, refresh_only=True)
                    self.assertEqual(initial_profiles[PLOT_ARCHITECT].model, "model-A")
                    self.assertTrue(initial_availability[PLOT_ARCHITECT].exact_choice_safe)
                self.assertFalse((root / ".git" / "story-advice-settings-v2.json").exists())

    async def _exercise_independent_advice_requests(
        self, session, native_class, outline_path, part_path, missing_ending, complete_outline,
    ) -> None:
        import asyncio
        from threading import Event
        from time import monotonic
        from unittest.mock import patch

        from story_writing_agents import writing_commands as commands
        from story_writing_agents._plot_persona import PLOT_PERSONA_INSTRUCTIONS
        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult, NativeReadReceipt
        from story_writing_agents.agents import CHARACTER_CUSTODIAN, PLOT_ARCHITECT
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents.writing_request_progress import mark_request_accepted, reasoning_activity_observer, request_progress_observer

        entered, accept, finish = Event(), Event(), Event()
        named_entered, named_finish = Event(), Event()
        warning_executions = []
        worker_connections = []
        from story_writing_agents.writing_artifacts import ArtifactReference

        async def wait_gate(gate):
            while not gate.is_set():
                await asyncio.sleep(0.01)

        async def fake_provider(invocation, *, user_request, instructions, timeout_seconds, observer=None, on_submit=None, **_):
            request = json.loads(user_request)
            question = request.get("question")
            if question in {"First independent question", "Named independent question"}:
                self.assertEqual(instructions.count(PLOT_PERSONA_INSTRUCTIONS), 1)
            if question == "Other specialist" or request["purpose"] == "workflow_advice":
                self.assertNotIn(PLOT_PERSONA_INSTRUCTIONS, instructions)
            if question == "First independent question":
                entered.set()
                await wait_gate(accept)
            if question == "Failure before delivery":
                raise OSError("Fixture provider unavailable")
            if on_submit is not None:
                on_submit()
            if observer is not None:
                observer("turn_submit_attempt", {"call_id": invocation.call_id, "thread_id": "lane-fixture"})
                observer("prompt", {"text": user_request, "call_id": invocation.call_id})
                observer("turn_started", {"thread_id": "lane-fixture", "turn_id": invocation.call_id})
            specialist = request["purpose"] != "workflow_advice"
            if specialist:
                warning_executions.append((_.get("model"), _.get("effort"), timeout_seconds))
            mark_request_accepted()
            if not specialist:
                self.assertIsNone(request_progress_observer())
                self.assertIsNone(reasoning_activity_observer())
            if question == "First independent question":
                reasoning_activity_observer()()
                request_progress_observer().append_reasoning_summary("First lane summary")
                request_progress_observer().mark_activity("Source delivered")
                await wait_gate(finish)
            elif question == "Named independent question":
                named_entered.set()
                await wait_gate(named_finish)
            elif question == "Response timed out":
                request_progress_observer().append_reasoning_summary("Timed out summary")
                raise AdvisoryResponseTimeout(timeout_seconds)
            counts = {"First independent question": (601, 61), "Second document": (202, 22),
                      "Other specialist": (303, 33)}.get(question)
            if counts is not None and observer is not None:
                observer("response_usage", {"provider": "codex", "thread_id": "lane-fixture",
                         "call_id": invocation.call_id, "turn_id": invocation.call_id,
                         "input_tokens": counts[0], "output_tokens": counts[1]})
            receipts = tuple(NativeReadReceipt(
                invocation.call_id, read_id, proof.source.reference.path, proof.line_range, True,
                proof.source_sha256, proof.source_sha256, 1, "lane-fixture",
            ) for read_id, proof in zip(invocation.read_ids, invocation.source_proofs))
            response = {"response_text": question or "Workflow warning."}
            if specialist:
                response["cited_read_ids"] = [receipt.read_id for receipt in receipts]
            return CodexNativeAdviceResult(response, receipts)

        async def fake_named(connection, invocation, **kwargs):
            worker_connections.append(connection)
            connection.is_open = True
            return await fake_provider(invocation, **kwargs)

        def start(question, path=outline_path, agent=PLOT_ARCHITECT, *, conversation_id=None, mode=None):
            return session.start_advice_request(
                commands.AskSpecialist(agent, question, mode=mode), document_path=path, conversation_id=conversation_id,
            )

        async def observe(request, state, *, predicate=lambda snapshot: True):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                current = session.poll_advice_request(request.request_id)
                if current.state == state and predicate(current):
                    return current
                if current.state in {"completed", "failed", "cancelled"}:
                    break
                await asyncio.sleep(0.01)
            self.fail(f"Expected {state}, observed {current.state}: {current.error}")

        with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", fake_provider), patch.object(
            native_class, "run", fake_named,
        ):
            first = start("First independent question")
            named = session.create_advisory_conversation(PLOT_ARCHITECT, "Independent named conversation")
            try:
                sending = await observe(first, "sending", predicate=lambda _: entered.is_set())
                self.assertEqual((sending.document_path, sending.agent_id, sending.conversation_id),
                                 (outline_path, PLOT_ARCHITECT, None))
                self.assertEqual(sending.arguments.question, "First independent question")
                self.assertFalse(sending.accepted)
                self.assertEqual((sending.activity, sending.reasoning_summary), (None, ""))
                accept.set()
                waiting = await observe(first, "waiting", predicate=lambda snapshot: snapshot.activity == "Source delivered")
                self.assertTrue(waiting.accepted)
                self.assertTrue(waiting.reasoning_observed)
                self.assertEqual(waiting.reasoning_summary, "First lane summary")
                self.assertGreaterEqual(waiting.elapsed_seconds, sending.elapsed_seconds)
                with self.assertRaises(ValueError):
                    start("Duplicate ordinary request")
                second = start("Second document", path=part_path)
                other_agent = start("Other specialist", agent=CHARACTER_CUSTODIAN)
                named_request = start("Named independent question", conversation_id=named.conversation_id)
                named_wait = await observe(named_request, "waiting", predicate=lambda _: named_entered.is_set())
                self.assertTrue(named_wait.accepted)
                self.assertFalse(named_wait.reasoning_observed)
                self.assertEqual((named_wait.activity, named_wait.reasoning_summary), (None, ""))
                with self.assertRaises(ValueError):
                    start("Duplicate named request", path=part_path, conversation_id=named.conversation_id)
                for independent, counts in ((second, (202, 22)), (other_agent, (303, 33))):
                    received = await observe(independent, "completed")
                    self.assertEqual(received.outcome.advice.response_text, independent.arguments.question)
                    self._assert_response_tokens(received.outcome.response_metadata, counts)
                    self._assert_response_tokens(session.read_history(received.outcome.history_record_id).response_metadata, counts)
                previous = session.load_document(part_path)
                saved = await session.submit(commands.SaveDocument(part_path, previous.sha256, previous.text + "\nNew draft.\n"))
                self.assertIs(saved.result.status, commands.CommandStatus.COMPLETED)
                self.assertTrue(session.load_document(part_path).text.endswith("New draft.\n"))
                self.assertEqual(session.poll_advice_request(first.request_id).state, "waiting")
                self.assertEqual(session.poll_advice_request(named_request.request_id).state, "waiting")
                self.assertIn(first.request_id, {snapshot.request_id for snapshot in session.list_advice_requests()})
                session.cancel_advice_request(named_request.request_id)
                await observe(named_request, "cancelled")
                self.assertEqual(session.poll_advice_request(first.request_id).state, "waiting")
            finally:
                accept.set()
                finish.set()
                named_finish.set()
            received = await observe(first, "completed")
            self.assertEqual(received.outcome.advice.response_text, first.arguments.question)
            self._assert_response_tokens(received.outcome.response_metadata, (601, 61))
            self._assert_response_tokens(session.read_history(received.outcome.history_record_id).response_metadata, (601, 61))
            self.assertTrue(received.accepted)
            self.assertTrue(received.reasoning_observed)
            self.assertEqual((received.activity, received.reasoning_summary), (None, ""))
            failed = await observe(start("Failure before delivery"), "failed")
            self.assertFalse(failed.accepted)
            timed_out = await observe(start("Response timed out"), "failed")
            self.assertTrue(timed_out.accepted)
            self.assertEqual((timed_out.activity, timed_out.reasoning_summary), (None, ""))
            self.assertIn("timed out", timed_out.outcome.result.message)
            self.assertEqual((await observe(start("Next turn"), "completed")).outcome.advice.response_text, "Next turn")

            from story_writing_agents.workspace.session_resources import require_ready_session_resources

            worktree = require_ready_session_resources(session.root, session.session_id).identity.worktree_root
            (worktree / outline_path).write_text(missing_ending, encoding="utf-8")
            try:
                guarded = start("Warning accepted", path=part_path, mode=commands.AuthoringTarget.PART_OUTLINES)
                warning = await observe(guarded, "awaiting_decision")
                self.assertFalse(warning.accepted)
                self.assertEqual((warning.activity, warning.reasoning_summary), (None, ""))
                pending_id = warning.outcome.result.pending_id
                self.assertIsNotNone(pending_id)
                with self.assertRaises(ValueError):
                    start("Duplicate while warning pending", path=part_path)
                other_warning = start("Warning cancelled", path=part_path, agent=CHARACTER_CUSTODIAN,
                                      mode=commands.AuthoringTarget.PART_OUTLINES)
                other_decision = await observe(other_warning, "awaiting_decision")
                other_pending_id = other_decision.outcome.result.pending_id
                with self.assertRaises(ValueError):
                    session.decide_advice_request(guarded.request_id, commands.CommandDecision(
                        other_pending_id, commands.DecisionChoice.IGNORE,
                    ))
                from story_writing_agents.writing_advice_preferences import PreferenceUpdateTicket
                pending_settings = PreferenceUpdateTicket()
                session.update_advice_settings(None, None, ticket=pending_settings)
                before_ignore = session.poll_advice_request(guarded.request_id)
                with self.assertRaisesRegex(ValueError, "에이전트 설정을 다시 확인"):
                    session.decide_advice_request(guarded.request_id, commands.CommandDecision(
                        pending_id, commands.DecisionChoice.IGNORE,
                    ))
                after_ignore = session.poll_advice_request(guarded.request_id)
                self.assertEqual(after_ignore.state, "awaiting_decision")
                self.assertEqual(after_ignore.outcome, before_ignore.outcome)
                self.assertEqual(after_ignore.outcome.result.pending_id, pending_id)
                self.assertFalse(after_ignore.accepted)
                session.decide_advice_request(other_warning.request_id, commands.CommandDecision(
                    other_pending_id, commands.DecisionChoice.CANCEL,
                ))
                self.assertFalse((await observe(other_warning, "cancelled")).accepted)
                self.assertTrue(pending_settings.pending)
                pending_settings.settle()
                self.assertFalse(session._settings_recheck_required())
                independent = await observe(start("While warning pending"), "completed")
                self.assertEqual(independent.outcome.advice.response_text, "While warning pending")
                session.decide_advice_request(guarded.request_id, commands.CommandDecision(
                    pending_id, commands.DecisionChoice.IGNORE,
                ))
                resumed = await observe(guarded, "completed")
                self.assertTrue(resumed.accepted)
                self.assertEqual(resumed.outcome.advice.response_text, "Warning accepted")
                prior_asks = session.list_history(activity="ask").entries
                same_revision = start("Warning accepted", path=part_path, mode=commands.AuthoringTarget.PART_OUTLINES)
                fresh_warning = await observe(same_revision, "awaiting_decision")
                self.assertFalse(fresh_warning.accepted)
                self.assertEqual(fresh_warning.outcome.result.warnings, warning.outcome.result.warnings)
                self.assertEqual(fresh_warning.outcome.advice.response_text, "Workflow warning.")
                self.assertNotEqual(fresh_warning.outcome.history_record_id, warning.outcome.history_record_id)
                fresh_pending_id = fresh_warning.outcome.result.pending_id
                self.assertNotEqual(fresh_pending_id, pending_id)
                with self.assertRaises(ValueError):
                    session.decide_advice_request(same_revision.request_id, commands.CommandDecision(
                        pending_id, commands.DecisionChoice.IGNORE,
                    ))
                self.assertEqual(session.list_history(activity="ask").entries, prior_asks)
                session.decide_advice_request(same_revision.request_id, commands.CommandDecision(
                    fresh_pending_id, commands.DecisionChoice.IGNORE,
                ))
                self.assertTrue((await observe(same_revision, "completed")).accepted)
                (worktree / outline_path).write_text(missing_ending + "\nNew revision.\n", encoding="utf-8")
                guarded = start("Warning on new revision", path=part_path, mode=commands.AuthoringTarget.PART_OUTLINES)
                warning = await observe(guarded, "awaiting_decision")
                session.decide_advice_request(guarded.request_id, commands.CommandDecision(
                    warning.outcome.result.pending_id, commands.DecisionChoice.CANCEL,
                ))
                self.assertFalse((await observe(guarded, "cancelled")).accepted)
                original_profiles = dict(session._profiles)
                from story_writing_agents.writing_advice_availability import AvailabilityDecision, AvailabilityState
                for named_request in (False, True):
                    for reviewing in (False, True):
                        (worktree / outline_path).write_text(
                            missing_ending + f"\nWarning fixture {named_request=}, {reviewing=}.\n", encoding="utf-8",
                        )
                        a_profile = replace(original_profiles[PLOT_ARCHITECT], model="warning-A", effort="low")
                        b_profile = replace(a_profile, model="warning-B", effort="high")
                        session.update_advice_settings({**original_profiles, PLOT_ARCHITECT: a_profile}, None, timeout_seconds=60,
                            availability={PLOT_ARCHITECT: AvailabilityDecision(a_profile, None, AvailabilityState.UNKNOWN)})
                        if reviewing:
                            revision = session.load_document(outline_path)
                            arguments = commands.ReviewDocument(PLOT_ARCHITECT, ArtifactReference(outline_path), revision.sha256)
                        else:
                            arguments = commands.AskSpecialist(PLOT_ARCHITECT, "Warning snapshot request", mode=commands.AuthoringTarget.PART_OUTLINES)
                        conversation = session.create_advisory_conversation(PLOT_ARCHITECT, "Warning snapshot") if named_request else None
                        async def submit_snapshot():
                            return (await session.submit_advisory_turn(conversation.conversation_id, arguments)
                                    if conversation is not None else await session.submit(arguments))
                        initial = await submit_snapshot()
                        self.assertIs(initial.result.status, commands.CommandStatus.AWAITING_DECISION)
                        pending = initial.result.pending_id
                        before_settings = len(warning_executions)
                        session.update_advice_settings({**original_profiles, PLOT_ARCHITECT: b_profile}, None, timeout_seconds=173)
                        session.update_advice_settings({**original_profiles, PLOT_ARCHITECT: replace(b_profile, model="warning-C")}, None, timeout_seconds=174)
                        session.update_advice_settings({**original_profiles, PLOT_ARCHITECT: b_profile}, None, timeout_seconds=173)
                        self.assertEqual(len(warning_executions), before_settings)
                        decision = commands.CommandDecision(pending, commands.DecisionChoice.IGNORE)
                        ignored = await session.decide(decision)
                        self.assertIs(ignored.result.status, commands.CommandStatus.COMPLETED)
                        self.assertEqual(warning_executions[-1], ("warning-A", "low", 60))
                        record = session.read_history(ignored.history_record_id)
                        self.assertEqual((record.entry.model, record.entry.effort, record.entry.timeout_seconds), ("warning-A", "low", 60))
                        duplicate = await session.decide(decision)
                        self.assertIs(duplicate.result.status, commands.CommandStatus.STALE)
                        next_request = await submit_snapshot()
                        if next_request.result.status is commands.CommandStatus.AWAITING_DECISION:
                            next_request = await session.decide(commands.CommandDecision(next_request.result.pending_id, commands.DecisionChoice.IGNORE))
                        self.assertIs(next_request.result.status, commands.CommandStatus.COMPLETED)
                        self.assertEqual(warning_executions[-1], ("warning-B", "high", 173))
                session.update_advice_settings(original_profiles, None, availability={})
            finally:
                (worktree / outline_path).write_text(complete_outline, encoding="utf-8")

            from story_writing_agents import writing_advisory_host, writing_session
            from story_writing_agents.writing_advisory_host import AdvisoryCommandOutcome, WritingAdvisoryHost
            from story_writing_agents.writing_codex_path import LocalPathIdentity
            queued, release_launch = Event(), Event()
            fixture_directory = session.root.parent
            first_executable = fixture_directory / "fixture-agy-old"
            next_executable = fixture_directory / "fixture-agy-new"
            for executable in (first_executable, next_executable):
                executable.write_bytes(b"controlled AGY identity")
                executable.chmod(0o700)
            discovered = [LocalPathIdentity.capture(first_executable, directory=False)]
            observed_executables = []
            build_host = session._advice_requests._host
            profiles, availability = dict(session._profiles), dict(session._availability)
            agy = replace(profiles[PLOT_ARCHITECT], provider="antigravity", model="gemini-4-hydrogen", effort="low")

            def hold_first_host(request):
                if request.arguments.question == "Queued AGY executable":
                    queued.set()
                    self.assertTrue(release_launch.wait(5))
                return build_host(request)

            async def observe_queued_binding(host, arguments):
                observed_executables.append(host._service._bindings[arguments.agent_id].executable)
                return AdvisoryCommandOutcome(commands.CommandResult(commands.CommandStatus.COMPLETED))

            with patch.object(writing_advisory_host, "find_story_antigravity", return_value=None) as rescan:
                session.update_advice_settings({**profiles, PLOT_ARCHITECT: agy}, None, availability={})
                rescan.reset_mock()
                try:
                    with (patch.object(writing_session, "find_story_antigravity", side_effect=lambda _: discovered[0]),
                          patch.object(session._advice_requests, "_host", side_effect=hold_first_host),
                          patch.object(WritingAdvisoryHost, "submit", observe_queued_binding)):
                        pending = start("Queued AGY executable")
                        self.assertTrue(await asyncio.to_thread(queued.wait, 5))
                        discovered[0] = LocalPathIdentity.capture(next_executable, directory=False)
                        release_launch.set()
                        await observe(pending, "completed")
                        await observe(start("Changed AGY executable"), "completed")
                        discovered[0] = None
                        await observe(start("Missing AGY executable"), "completed")
                    self.assertEqual(observed_executables, [first_executable, next_executable, None])
                    rescan.assert_not_called()
                finally:
                    release_launch.set()
                    session.update_advice_settings(profiles, None, availability=availability)

            cleanup_conversation = session.create_advisory_conversation(PLOT_ARCHITECT, "Cleanup owner lifetime")
            cleanup_request = start("Cleanup owner lifetime", conversation_id=cleanup_conversation.conversation_id)
            self.assertEqual((await observe(cleanup_request, "completed")).state, "completed")
            native_owner = worker_connections[-1]
            owner_worker = session._advice_requests._thread
            owner_loop = session._advice_requests._loop
            from threading import get_ident
            from story_writing_agents.writing_advisory_host import AdviceCleanupPending
            abort_threads = []
            permit_cleanup, cleanup_completed = Event(), Event()
            original_abort = native_owner.abort
            def abort_on_owner():
                abort_threads.append(get_ident())
                self.assertEqual(get_ident(), owner_worker.ident)
                if not permit_cleanup.is_set():
                    raise OSError("owner cleanup has not completed")
                original_abort()
                cleanup_completed.set()

            entered.clear()
            accept.clear()
            finish.clear()
            retiring = start("First independent question")
            try:
                await observe(retiring, "sending", predicate=lambda _: entered.is_set())
                with patch.object(native_owner, "abort", side_effect=abort_on_owner):
                    with self.assertRaises(AdviceCleanupPending):
                        session.close()
                    self.assertGreaterEqual(len(abort_threads), 2)
                    self.assertTrue(session.advice_cleanup_pending)
                    self.assertTrue(owner_worker.is_alive())
                    self.assertFalse(owner_loop.is_closed())
                    self.assertTrue(session._advice_requests._retired_hosts)
                    self.assertFalse(cleanup_completed.is_set())
                    permit_cleanup.set()
                    session.retry_advice_cleanup()
                    self.assertTrue(await asyncio.to_thread(cleanup_completed.wait, 5))
                    await asyncio.wait_for(asyncio.to_thread(session.close), 5)
                    self.assertFalse(owner_worker.is_alive())
                    self.assertTrue(owner_loop.is_closed())
                    self.assertFalse(session.advice_cleanup_pending)
                    successful_close_count = len(abort_threads)
                    session.close()
                    self.assertEqual(len(abort_threads), successful_close_count)
                with self.assertRaises(RuntimeError):
                    session.poll_advice_request(retiring.request_id)
            finally:
                accept.set()
                finish.set()
                permit_cleanup.set()
                await asyncio.wait_for(asyncio.to_thread(session.close), 5)

    async def _exercise_overall_outline(self, session, worktree) -> None:
        import asyncio
        from collections import deque
        from subprocess import check_output
        from unittest.mock import patch

        from story_writing_agents import writing_commands as commands
        from story_writing_agents._plot_persona import PLOT_PERSONA_INSTRUCTIONS
        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult
        from story_writing_agents.agents import PLOT_ARCHITECT
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents.provider_adapter import AgentExecutionProfile, ExecutionValueSource
        from story_writing_agents.writing_outline import (
            OutlineBusy, OutlineError, OutlineHelp, OutlinePreset, OutlineSelectionUnavailable, OutlineStale,
            OutlineUnavailable,
        )

        calls = []
        responses = deque()

        async def provider(request, *, observer=None, **_):
            calls.append(request)
            if observer is not None:
                observer("prompt", {"text": json.dumps({"purpose": request.phase, **request.payload})})
                if request.payload.get("author_input") == "The earliest retained writer observation.":
                    observer("tool_result", {"call_id": "old-history-tool", "output": "private tool-only marker"})
            response = responses.popleft()
            reply = await response(request) if callable(response) else response
            from story_writing_agents.writing_outline._references import OutlineProviderResult
            if isinstance(reply, OutlineProviderResult):
                return reply
            if request.phase in ("guide", "review"):
                previous_review = request.payload["previous_review"] or {}
                if reply["todo_dispositions"] is None:
                    expected = request.output_schema["properties"]["todo_dispositions"]["properties"]
                    reply["todo_dispositions"] = {
                        identity: None if request.phase == "guide" and {"type": "null"} in schema.get("anyOf", ())
                        else {"disposition": "continuing", "reason": "Retain the existing work.", "evidence": None}
                        for identity, schema in expected.items()
                    }
                updates = reply["context_updates"]
                reply["context_updates"] = {
                    **updates,
                    "existing_ideas": {
                        **{idea["id"]: None for idea in previous_review.get("working_context", {}).get("ideas", ())},
                        **updates.get("existing_ideas", {}),
                    },
                }
                result = plot_fixture_result(request, reply)
                if observer is not None:
                    observer("raw_response", {"text": json.dumps(result.response, ensure_ascii=False)})
                return result
            if observer is not None:
                observer("raw_response", {"text": json.dumps(reply, ensure_ascii=False)})
            return reply

        def guide(assessment=None, **values):
            return {
                "message": "개요에서 한 가지를 구체화해 봅시다.",
                "question": None, "focus": None, "detail": None,
                "assessment": {} if assessment is None else assessment,
                "suggested_preset": None, "switch": None, "proposal": None,
                "evaluation": {
                    "coverage": "complete" if assessment else "insufficient",
                    "reason": "Reviewed the available draft.", "overall_observation": "Continue the outline.",
                },
                "todo_dispositions": None, "new_todos": [], "recommended_todo_id": None,
                "context_updates": {"intent": None, "ideas": [], "existing_ideas": {},
                                    "open_questions": [], "next_direction": None},
                **values,
            }

        def judgment(evidence):
            return {"satisfied": evidence is not None, "evidence": evidence, "reason": "현재 본문을 확인했습니다."}

        outline_path = commands.AuthoringTarget.GLOBAL_OUTLINE.value
        saved = session.load_document(outline_path)
        head = check_output(["git", "rev-parse", "HEAD"], cwd=worktree)
        unsaved = "# 전체 개요\n\n- 기본 조합: 에세이\n\n## 경험 또는 관찰\n\n미저장 관찰입니다.\n"
        native_requests = []
        plot_timeouts = []
        plot_profiles = []
        from threading import Event
        from types import SimpleNamespace
        from story_writing_agents.advisory_native_read import NativeReadRequest
        plot_started, plot_release = Event(), Event()
        snapshot_plot = [False]

        async def native_turn(invocation, *, user_request, output_schema, model, effort, instructions, timeout_seconds, observer=None, whole_review=False, **_):
            payload = json.loads(user_request)
            self.assertEqual(whole_review, payload["purpose"] == "review")
            self.assertEqual(instructions.count(PLOT_PERSONA_INSTRUCTIONS), 1)
            native_requests.append((invocation, payload, output_schema))
            plot_timeouts.append(timeout_seconds)
            plot_profiles.append((model, effort))
            if len(native_requests) == 1 or snapshot_plot[0]:
                snapshot_plot[0] = False
                plot_started.set()
                while not plot_release.is_set():
                    await asyncio.sleep(0.01)
            if observer is not None:
                observer("prompt", {"text": user_request})
            if timeout_seconds == 300:
                raise AdvisoryResponseTimeout(timeout_seconds)
            with invocation:
                for ordinal, (read_id, source, proof) in enumerate(zip(
                    invocation.read_ids, invocation.approved_sources, invocation.source_proofs
                )):
                    read = NativeReadRequest(read_id, source.source_id, proof.line_range)
                    returned = invocation.serve(read)
                    execution = f"fixture-plot-{ordinal}"
                    invocation._observe_completion(read, execution, returned, success=True)
                    self.assertIsNotNone(invocation._observe_model_delivery(invocation.call_id, execution, returned.encode()))
                invocation._record_native_outcome(success=True)
            reply = guide({
                "intent": judgment(None),
                "experience": judgment("미저장 관찰입니다."),
                "reflection": judgment(None),
            }, todo_dispositions={
                todo["id"]: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                for todo in ({"id": key} for key in output_schema["properties"]["todo_dispositions"]["properties"])
            })
            return CodexNativeAdviceResult(plot_fixture_reply(SimpleNamespace(
                phase=payload["purpose"], output_schema=output_schema), reply), invocation.receipts)

        async def native_thread_turn(_thread, invocation, **kwargs):
            self.assertTrue(_thread._virtual_sources_only)
            return await native_turn(invocation, **kwargs)

        with patch("story_writing_agents.advisory_native_read.codex.run_codex_native_advice", native_turn), patch(
            "story_writing_agents.advisory_native_read.codex.CodexNativeAdviceThread.run", native_thread_turn
        ):
            session.update_advice_settings(None, None, timeout_seconds=60)
            attached = session.open_outline_help(unsaved)
            self.assertEqual(attached.view().original, unsaved)
            from story_writing_agents.writing_artifacts import ArtifactLineRange, ArtifactReference
            saved_reference = ArtifactReference(outline_path)
            saved_first_line = ArtifactReference(outline_path, ArtifactLineRange(1, 1))
            view = attached.view()
            attached.replace_reference_selections(view.revision, view.state_revision,
                                                  (saved_first_line, saved_reference, saved_first_line))
            self.assertEqual(len(native_requests), 0)
            self.assertEqual(tuple(row.selection.reference for row in attached.reference_selections()),
                             (saved_first_line, saved_reference))
            active = asyncio.create_task(attached.reevaluate(attached.view().revision, attached.view().state_revision))
            try:
                self.assertTrue(await asyncio.to_thread(plot_started.wait, 5))
                active_view = attached.view()
                self.assertEqual(tuple(row.selection.reference for row in attached.reference_selections()),
                                 (saved_first_line, saved_reference))
                with self.assertRaises(OutlineBusy):
                    attached.replace_reference_selections(active_view.revision, active_view.state_revision, ())
                source = ExecutionValueSource.LAUNCH_OVERRIDE
                profile = AgentExecutionProfile(PLOT_ARCHITECT, "codex", source, "gpt-changed", source, "high", source)
                session.update_advice_settings({PLOT_ARCHITECT: profile}, None, timeout_seconds=180)
            finally:
                plot_release.set()
                await asyncio.wait_for(active, timeout=5)
            self.assertEqual(len(native_requests), 1)
            self.assertEqual(plot_timeouts, [60])
            self.assertEqual(plot_profiles, [(None, None)])
            invocation, request, schema = native_requests[0]
            self.assertTrue(invocation.is_virtual)
            self.assertIn("outline/draft", [item.source.reference.path for item in invocation.source_proofs])
            selected_sources = request["reference_catalog"]["sources"][:2]
            self.assertTrue(all(item["writer_selected"] for item in selected_sources))
            self.assertEqual([item["path"] for item in selected_sources], ["saved/" + outline_path] * 2)
            self.assertEqual(selected_sources[0]["start_line"], 1)
            self.assertEqual(selected_sources[0]["end_line"], 1)
            self.assertEqual(selected_sources[0]["sha256"], selected_sources[1]["sha256"])
            self.assertEqual(next(item["sha256"] for item in request["reference_catalog"]["sources"]
                                  if item["path"] == "outline/draft"),
                             hashlib.sha256(unsaved.encode()).hexdigest())
            self.assertNotIn("미저장 관찰입니다.", json.dumps(request, ensure_ascii=False))
            self.assertNotIn("text", request["required"]["experience"])
            self.assertEqual(request["required"]["experience"]["status"], "present")
            self.assertEqual(set(schema["properties"]["assessment"]["required"]),
                             {"intent", "experience", "reflection"})
            outline_entry, = session.list_history(activity="outline_review").entries
            outline_history = session.read_history(outline_entry.record_id)
            sent = next(event.content["text"] for event in outline_history.events if event.kind == "prompt")
            self.assertEqual(json.loads(sent), request)
            self.assertEqual(outline_history.entry.timeout_seconds, 60)
            self.assertGreaterEqual(outline_history.entry.elapsed_seconds, 0)
            self.assertEqual(session.list_history(conversation_id=outline_entry.group_id).entries, (outline_entry,))
            self.assertTrue(any(row.section == "experience" and row.satisfied for row in attached.view().assessment))
            self.assertEqual((outline_entry.model, outline_entry.effort), (None, None))
            await attached.reevaluate(attached.view().revision, attached.view().state_revision)
            self.assertEqual(plot_timeouts, [60, 180])
            self.assertEqual(plot_profiles, [(None, None), ("gpt-changed", "high")])
            entries = session.list_history(activity="outline_review").entries
            latest = entries[0]
            self.assertEqual((latest.model, latest.effort), ("gpt-changed", "high"))
            self.assertEqual([entry.timeout_seconds for entry in entries], [180, 60])
            session.update_advice_settings(None, None, timeout_seconds=173)
            self.assertEqual(attached.view().original, unsaved)
            previous = attached.view()
            session.update_advice_settings(None, None, timeout_seconds=300)
            with self.assertRaisesRegex(OutlineUnavailable, "Agent response timed out after 300 seconds"):
                await attached.reevaluate(previous.revision, previous.state_revision)
            expired = attached.view()
            self.assertFalse(expired.writing)
            self.assertEqual((expired.text, expired.assessment, expired.evaluated_sha256, expired.todos, expired.working_context),
                             (previous.text, previous.assessment, previous.evaluated_sha256, previous.todos, previous.working_context))
            record = session.read_history(session.list_history(activity="outline_review").entries[0].record_id)
            self.assertEqual(record.entry.status, "failed")
            outcome = next(event.content for event in record.events if event.kind == "outcome")
            self.assertEqual((outcome["outcome"], outcome["timeout_seconds"]), ("timeout", 300))
            self.assertIsNone(record.response)
            session.update_advice_settings(None, None, timeout_seconds=173)
            attached.replace_reference_selections(expired.revision, expired.state_revision, (saved_reference,))
            view = attached.view()
            await attached.reevaluate(view.revision, view.state_revision)
            selected = [item for item in native_requests[-1][1]["reference_catalog"]["sources"]
                        if item["writer_selected"]]
            self.assertEqual([item["path"] for item in selected], ["saved/" + outline_path])
            self.assertEqual(attached.view().text, previous.text)
            self.assertEqual(session.load_document(outline_path), saved)
            attached.open_preview(attached.view().revision)
            attached.edit(attached.view().revision, unsaved + "\n## 성찰\n\n새로운 발견입니다.\n")
            edited = attached.view().text
            with self.assertRaises(OutlineStale):
                attached.apply_to_editor(attached.view().revision, unsaved + "Concurrently changed.")
            self.assertEqual(attached.view().text, edited)
            self.assertEqual(attached.apply_to_editor(attached.view().revision, unsaved), edited)
            self.assertEqual(session.load_document(outline_path), saved)
            self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree), head)
            persisted = await session.submit(commands.SaveDocument(outline_path, saved.sha256, edited))
            self.assertIs(persisted.result.status, commands.CommandStatus.COMPLETED)
            self.assertEqual(session.load_document(outline_path).text, edited)
            self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree), head)
            opened = await session.submit(commands.OpenDocument(commands.AuthoringTarget.PART_OUTLINES))
            self.assertIs(opened.result.status, commands.CommandStatus.COMPLETED)
            # The next independent blank-outline fixture starts after an explicit
            # discard. Ordinary close retains the work and its saved review.
            resumed = session.open_outline_help(edited)
            self.assertEqual(resumed.view().text, edited)
            resumed.discard(resumed.view().revision)
            from story_writing_agents.writing_advice_availability import AvailabilityDecision, AvailabilityState
            c_profile = replace(profile, model="plot-C", effort="low")
            d_profile = replace(profile, model="plot-D", effort="high")
            session.update_advice_settings({PLOT_ARCHITECT: c_profile}, None, timeout_seconds=60,
                availability={PLOT_ARCHITECT: AvailabilityDecision(c_profile, None, AvailabilityState.UNKNOWN)})
            snapshot_help = session.open_outline_help(unsaved)
            plot_started.clear()
            plot_release.clear()
            snapshot_plot[0] = True
            view = snapshot_help.view()
            submitted_execution = snapshot_help.capture_plot_execution()
            session.update_advice_settings({PLOT_ARCHITECT: d_profile}, None, timeout_seconds=173,
                availability={PLOT_ARCHITECT: AvailabilityDecision(d_profile, None, AvailabilityState.UNKNOWN)})
            async def queued_plot():
                with submitted_execution():
                    return await snapshot_help.reevaluate(view.revision, view.state_revision)
            pending_plot = asyncio.create_task(queued_plot())
            try:
                self.assertTrue(await asyncio.to_thread(plot_started.wait, 5))
                session.update_advice_settings({PLOT_ARCHITECT: d_profile}, None, timeout_seconds=173,
                    availability={PLOT_ARCHITECT: AvailabilityDecision(d_profile, None, AvailabilityState.UNKNOWN)})
            finally:
                plot_release.set()
            await asyncio.wait_for(pending_plot, 5)
            self.assertEqual((plot_profiles[-1], plot_timeouts[-1]), (("plot-C", "low"), 60))
            entry = session.list_history(activity="outline_review").entries[0]
            self.assertEqual((entry.model, entry.effort, entry.timeout_seconds), ("plot-C", "low", 60))
            view = snapshot_help.view()
            await snapshot_help.reevaluate(view.revision, view.state_revision)
            self.assertEqual((plot_profiles[-1], plot_timeouts[-1]), (("plot-D", "high"), 173))
            snapshot_help.discard(snapshot_help.view().revision)
            from story_writing_agents.writing_desktop_outline import DesktopOutline
            from story_writing_agents.writing_outline_terminal import OutlineTerminalSession
            for interface in ("desktop", "terminal"):
                session.update_advice_settings({PLOT_ARCHITECT: c_profile}, None, timeout_seconds=60,
                    availability={PLOT_ARCHITECT: AvailabilityDecision(c_profile, None, AvailabilityState.UNKNOWN)})
                ui_help = session.open_outline_help(unsaved)
                barrier_ready, barrier_release = Event(), Event()
                def hold_ui_worker():
                    barrier_ready.set()
                    if not barrier_release.wait(5):
                        raise AssertionError("UI submission barrier timed out")
                if interface == "desktop":
                    ui = DesktopOutline(session.open_outline_help)
                    ui._help = ui_help
                    blocker = ui._worker.submit(hold_ui_worker)
                else:
                    ui = OutlineTerminalSession(ui_help, lambda: unsaved)
                    async def initialize_worker():
                        return ui_help.view()
                    await asyncio.wait_for(asyncio.wrap_future(ui.worker.submit(initialize_worker)), 5)
                    ui.worker._loop.call_soon_threadsafe(hold_ui_worker)
                try:
                    self.assertTrue(await asyncio.to_thread(barrier_ready.wait, 5))
                    view = ui_help.view()
                    run = lambda: ui_help.reevaluate(view.revision, view.state_revision)
                    if interface == "desktop":
                        ui._launch("reevaluate", run)
                        queued = ui._job.future
                    else:
                        ui._launch("reevaluate", view, run)
                        self.assertIsNotNone(ui.job)
                        queued = ui.job.future
                    native_count = len(native_requests)
                    self.assertFalse(queued.done())
                    session.update_advice_settings({PLOT_ARCHITECT: d_profile}, None, timeout_seconds=173,
                        availability={PLOT_ARCHITECT: AvailabilityDecision(d_profile, None, AvailabilityState.UNKNOWN)})
                    self.assertEqual(len(native_requests), native_count)
                    barrier_release.set()
                    await asyncio.wait_for(asyncio.wrap_future(queued), 5)
                    self.assertEqual((plot_profiles[-1], plot_timeouts[-1]), (("plot-C", "low"), 60))
                    entry = session.list_history(activity="outline_review").entries[0]
                    self.assertEqual((entry.model, entry.effort, entry.timeout_seconds), ("plot-C", "low", 60))
                    view = ui_help.view()
                    await ui_help.reevaluate(view.revision, view.state_revision)
                    self.assertEqual((plot_profiles[-1], plot_timeouts[-1]), (("plot-D", "high"), 173))
                    ui_help.discard(ui_help.view().revision)
                finally:
                    barrier_release.set()
                    ui.close()



        await self._exercise_plot_host_rejection_recovery(guide, judgment, session)

        # Run the existing multi-step Plot workflows through the real session host so their
        # separate physical requests also exercise the shared history grouping.
        provider_patch = patch("story_writing_agents.writing_session.run_plot_outline", provider)
        provider_patch.start()
        self.addCleanup(provider_patch.stop)
        empty = session.open_outline_help("")
        self.assertFalse(empty.view().can_preview)
        await empty.guide(empty.view().revision)
        self.assertFalse(calls)
        responses.append(guide(
            question="관찰한 장면을 한 가지 골라 주세요.",
            suggested_preset={"preset": "essay", "reason": "관찰을 중심으로 합니다.", "proposal": {
                "operation": "append", "section": "experience", "detail": None,
                "replacement": "새벽 공기가 달랐다.", "reason": "작가의 단서를 그대로 발전시킵니다.",
            }},
        ))
        answer_text = "새벽 공기가 달랐다.\n둘째 줄도 그대로."
        from story_writing_agents import writing_history
        write_history = writing_history._write

        def fail_outline_response(directory, name, *args, **kwargs):
            if name == "response.json":
                raise OSError("Fixture Outline history publication failed")
            return write_history(directory, name, *args, **kwargs)

        with patch.object(writing_history, "_write", fail_outline_response):
            await empty.guide(empty.view().revision, answer_text)
        warning, = empty.take_history_warnings()
        self.assertEqual((warning.code, warning.activity), ("incomplete", "outline_guide"))
        empty_group = session.list_history(activity="outline_guide").entries[0].group_id
        self.assertIsNotNone(empty_group)
        self.assertEqual(empty.view().text, "")
        self.assertIsNotNone(empty.view().proposed_edit)
        self.assertTrue(empty.view().can_preview)
        first_answer_id, = (answer.id for answer in empty.view().answers)
        self.assertEqual(first_answer_id, "a1")
        empty.open_preview(empty.view().revision, OutlinePreset.ESSAY)
        self.assertIs(empty.view().preset, OutlinePreset.ESSAY)
        self.assertNotIn(answer_text, empty.view().text)
        previous_assessment = empty.view().assessment
        second_answer = "낯선 감각을 기록합니다."
        responses.append(guide(
            {"intent": judgment(None), "experience": judgment(None), "reflection": judgment(second_answer)},
            scope_assessments=[dict(judgment(second_answer), section="reflection", related_evidence=[])],
            question="어떤 느낌이 남았나요?", focus="experience",
            dependencies=[{"effect": "message", "requires": []}, {"effect": "question", "requires": []}],
        ))
        await empty.guide(empty.view().revision, second_answer, focus="experience")
        self.assertEqual(empty.view().guidance.question, "어떤 느낌이 남았나요?")
        from story_writing_agents.writing_history_presentation import detail_payload, outline_dialogue_turn
        entry = session.list_history(conversation_id=empty_group, activity="outline_guide", limit=1).entries[0]
        recorded_guide = session.read_history(entry.record_id)
        self.assertIsNotNone(outline_dialogue_turn(recorded_guide)["response_metadata"])
        self.assertIs(recorded_guide.response["displayed_local_notice"], False)
        review_display = {"message": "Provider review.",
                          "displayed": {"message": "Provider review.\n\nLocal notice.", "question": None}}
        mixed_review = replace(recorded_guide, entry=replace(recorded_guide.entry, activity="outline_review"),
                               response=review_display)
        self.assertIsNone(outline_dialogue_turn(mixed_review)["response_metadata"])
        marked_review = replace(mixed_review, response={**review_display, "displayed_local_notice": False})
        self.assertIsNotNone(outline_dialogue_turn(marked_review)["response_metadata"])
        for notice in (
            "That section is deferred. Continue with another part of the outline.",
            "This optional target is intentionally omitted. Reopen its writing decision before developing it.",
        ):
            legacy = replace(recorded_guide, response={"message": "Provider message.", "text": notice,
                                                       "displayed": {"message": notice, "question": None}})
            projected = outline_dialogue_turn(legacy)
            self.assertEqual((projected["message"], projected["response_metadata"]), (notice, None))
            self.assertFalse(any("response_metadata" in section for section in detail_payload(legacy)["transcript"]))
        self.assertIn("항목 판정", empty.view().notice)
        self.assertIn("reflection", recorded_guide.response["displayed"]["message"])
        self.assertNotEqual(empty.view().evaluation_state, "current")
        self.assertEqual(empty.take_history_warnings(), ())
        self.assertEqual(calls[-1].payload["focus_requested"], "experience")
        self.assertEqual(calls[-1].payload["required"]["reflection"]["status"], "missing")
        self.assertNotIn(second_answer, plot_fixture_source(calls[-1], "outline/draft"))
        self.assertEqual(empty.view().assessment, previous_assessment)
        self.assertFalse(any(row.satisfied for row in empty.view().assessment if row.section == "reflection"))
        self.assertIsNone(empty.view().default_answer_id)
        first_answer, second = empty.view().answers
        self.assertEqual((first_answer.id, first_answer.text, second.text), (first_answer_id, answer_text, second_answer))
        self.assertNotEqual(first_answer_id, second.id)
        second_answer_id = second.id

        placement_started, placement_release = asyncio.Event(), asyncio.Event()

        async def gated_placement(request):
            self.assertEqual(request.payload["answers"], {first_answer_id: answer_text, second_answer_id: second_answer})
            placement_started.set()
            await placement_release.wait()
            return {"placements": {
                first_answer_id: {"section": "experience", "detail": "현장 관찰"},
                second_answer_id: {"section": "reflection", "detail": None},
            }}

        responses.append(gated_placement)
        pending = asyncio.create_task(empty.add_answers(empty.view().revision, (first_answer_id, second_answer_id)))
        try:
            await asyncio.wait_for(placement_started.wait(), timeout=5)
            self.assertTrue(empty.view().writing)
            self.assertIn("Plot is updating", empty.view().notice)
            self.assertNotIn(answer_text, empty.view().text)
            with self.assertRaises(OutlineBusy):
                empty.edit(empty.view().revision, "A competing edit.")
            with self.assertRaises(OutlineBusy):
                await empty.add_answers(empty.view().revision, (second_answer_id,))
        finally:
            placement_release.set()
            await asyncio.wait_for(pending, timeout=5)
        self.assertFalse(empty.view().writing)
        self.assertEqual(empty.view().text.count(answer_text), 1)
        self.assertEqual(empty.view().text.count(second_answer), 1)
        self.assertIn("## 경험 또는 관찰", empty.view().text)
        self.assertIn("### 현장 관찰", empty.view().text)
        self.assertEqual(tuple((answer.id, answer.applied) for answer in empty.view().answers),
                         ((first_answer_id, True), (second_answer_id, True)))
        self.assertIsNone(empty.view().default_answer_id)

        async def timeout(_request):
            raise TimeoutError("fixture")

        responses.append(timeout)
        before_timeout = empty.view().text
        with self.assertRaises(OutlineUnavailable):
            await empty.add_answers(empty.view().revision, (first_answer_id,))
        self.assertEqual(empty.take_history_warnings(), ())
        self.assertFalse(empty.view().writing)
        self.assertEqual(empty.view().text, before_timeout)
        empty.edit(empty.view().revision, before_timeout + "\n직접 고친 문장입니다.\n")
        self.assertIn("직접 고친 문장입니다.", empty.view().text)
        self.assertEqual([str(call.phase) for call in calls], ["guide", "guide", "placement", "placement"])

        checked_presets = (
            ("소설", OutlinePreset.NOVEL, (
                ("ending", "결말", "열쇠를 다시 돌려줍니다."),
                ("characters", "주요 인물", "관리인이 열쇠를 맡습니다."),
                ("intent", "주제 및 기획 의도", "신뢰를 탐구합니다."),
                ("plot", "줄거리 전개", "열쇠의 주인을 찾습니다."),
            )),
            ("에세이", OutlinePreset.ESSAY, (
                ("reflection", "성찰", "경청이 필요함을 느낍니다."),
                ("intent", "주제 및 기획 의도", "경청을 돌아봅니다."),
                ("experience", "경험 또는 관찰", "저녁에 친구의 말을 들었습니다."),
            )),
            ("논평", OutlinePreset.COMMENTARY, (
                ("evidence", "근거", "열람 통계는 야간 수요를 보여 줍니다."),
                ("issue", "쟁점", "열람 시간은 충분합니까?"),
                ("claim", "주장", "야간 열람을 확대해야 합니다."),
                ("intent", "주제 및 기획 의도", "열람 정책을 논의합니다."),
            )),
        )
        for title, preset, sections in checked_presets:
            text = f"# 전체 개요\n\n- 기본 조합: {title}\n"
            for _, name, body in sections:
                text += f"\n## {name}\n\n{body}\n"
            assessed = OutlineHelp(text, provider)
            responses.append(guide({key: judgment(body) for key, _, body in sections}))
            await assessed.reevaluate(assessed.view().revision, assessed.view().state_revision)
            self.assertIs(assessed.view().preset, preset)
            self.assertTrue(assessed.view().complete)
            assessed.open_preview(assessed.view().revision)
            assessed.defer(assessed.view().revision, sections[0][0])
            self.assertFalse(assessed.view().complete)
            self.assertEqual(assessed.view().structure.structural_status(sections[0][0]), "deferred")
            assessed.discard(assessed.view().revision)

        delayed_started, delayed_release = asyncio.Event(), asyncio.Event()

        async def delayed_guide(_request):
            delayed_started.set()
            await delayed_release.wait()
            return guide(
                {key: judgment(None) for key in ("intent", "experience", "reflection")},
                question="이전 초안에 대한 질문입니다.", focus="intent",
            )

        responses.append(delayed_guide)
        previous = empty.view().revision
        delayed = asyncio.create_task(empty.guide(previous))
        try:
            await asyncio.wait_for(delayed_started.wait(), timeout=5)
            self.assertFalse(empty.view().writing)
            self.assertFalse(empty.view().evaluating)
            with self.assertRaises(OutlineBusy):
                await empty.guide(previous)
            prior_text = empty.view().text
            revised_text = prior_text + "\n최신 문장을 보존해야 합니다.\n"
            empty.edit(previous, revised_text)
            self.assertEqual(empty.view().text, revised_text)
        finally:
            delayed_release.set()
            with self.assertRaises(OutlineStale):
                await asyncio.wait_for(delayed, timeout=5)
        self.assertFalse(empty.view().evaluating)
        self.assertEqual(empty.view().text, revised_text)
        delayed_started.clear()
        delayed_release.clear()
        responses.append(delayed_guide)
        interrupted = asyncio.create_task(empty.reevaluate(empty.view().revision, empty.view().state_revision))
        await asyncio.wait_for(delayed_started.wait(), timeout=5)
        self.assertTrue(empty.view().evaluating)
        with self.assertRaises(OutlineBusy):
            empty.edit(empty.view().revision, revised_text + "\nCompeting evaluation edit.")
        with self.assertRaises(OutlineBusy):
            empty.defer(empty.view().revision, "intent")
        self.assertEqual(empty.view().text, revised_text)
        interrupted.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await interrupted
        self.assertFalse(empty.view().evaluating)
        self.assertEqual(empty.view().text, revised_text)
        responses.append(timeout)
        with self.assertRaises(OutlineUnavailable):
            await empty.reevaluate(empty.view().revision, empty.view().state_revision)
        self.assertFalse(empty.view().evaluating)
        self.assertEqual(empty.view().text, revised_text)

        async def propose_text_edit(request):
            source = request.payload["source"]
            self.assertFalse(any("- 기본 조합:" in item["text"] for item in source.values()))
            selected = next(key for key, unit in source.items() if "직접 고친 문장입니다." in unit["text"])
            return {
                "message": "표현을 구체화했습니다.",
                "edit": {"source_id": selected, "replacement": "작가가 저녁에 관찰한 내용입니다."},
            }

        responses.append(propose_text_edit)
        await empty.propose_edit(empty.view().revision, "직접 고친 문장을 더 구체화해 주세요.")
        proposal = empty.view().proposed_edit
        self.assertIn("직접 고친 문장입니다.", proposal.original)
        self.assertEqual(empty.view().text, revised_text)
        empty.edit(empty.view().revision, revised_text + "\n나중에 추가한 문장입니다.\n")
        with self.assertRaises(OutlineStale):
            empty.apply_edit(empty.view().revision, proposal.id)
        responses.append(propose_text_edit)
        await empty.propose_edit(empty.view().revision, "직접 고친 문장을 더 구체화해 주세요.")
        empty.apply_edit(empty.view().revision, empty.view().proposed_edit.id)
        self.assertIn("작가가 저녁에 관찰한 내용입니다.", empty.view().text)
        self.assertIn("나중에 추가한 문장입니다.", empty.view().text)
        empty_entries = session.list_history(conversation_id=empty_group).entries
        self.assertEqual({item.activity for item in empty_entries}, {"outline_guide", "outline_review", "outline_placement", "outline_edit"})
        self.assertTrue(any(item.status == "failed" for item in empty_entries))
        empty.discard(empty.view().revision)

        # Exceed the former recent-24 boundary through real session records,
        # persist the logical conversation, and re-open it. Accepted Plot
        # guidance with and without an author answer must remain readable.
        old_author = "The earliest retained writer observation."
        old_message = "An earlier Plot observation with no author answer."
        old_reply = "Plot's response to the earliest writer observation."
        history_help = session.open_outline_help(unsaved)
        responses.append(guide(message=old_message))
        await history_help.guide(history_help.view().revision, focus="experience")
        responses.append(guide(message=old_reply))
        await history_help.discuss(history_help.view().revision, history_help.view().state_revision, old_author)
        for number in range(25):
            responses.append(guide(message=f"Later accepted dialogue {number}."))
            view = history_help.view()
            await history_help.discuss(view.revision, view.state_revision, f"Later writer observation {number}.")
        frame = history_help._frame()
        self.assertGreater(len(frame.history_refs), 24)
        self.assertTrue(frame.history_refs[0].plot_accepted)
        self.assertIsNone(frame.history_refs[0].answer_id)
        original_detail = session.read_history(frame.history_refs[1].record_id)
        self.assertTrue(any(event.kind == "tool_result" and "private tool-only marker" in str(event.content)
                            for event in original_detail.events))
        view = history_help.view()
        history_help.leave(view.revision, view.state_revision)
        history_help = session.open_outline_help(unsaved)
        self.assertTrue(history_help.view().restored_work)

        async def old_dialogue_comparison(request):
            self.assertEqual(request.payload["author_input"], "Revisit the first observation and Plot's earlier response.")
            history = plot_fixture_json(request, "outline/history")
            accepted = [row["text"] for row in history["dialogue"]]
            self.assertIn(old_author, accepted)
            self.assertIn(old_message, accepted)
            self.assertIn(old_reply, accepted)
            self.assertNotIn("private tool-only marker", json.dumps(request.payload, ensure_ascii=False))
            self.assertFalse(any("private tool-only marker" in ref.text for ref in request.references))
            return guide(question="Which part of the earlier observation should guide the essay?")

        responses.append(old_dialogue_comparison)
        view = history_help.view()
        await history_help.discuss(view.revision, view.state_revision, "Revisit the first observation and Plot's earlier response.")
        self.assertEqual(history_help.view().text, unsaved)
        await self._exercise_deferred_outline_history(session, history_help, original_detail, calls)

        invalid = session.open_outline_help(
            "# 전체 개요\n\n- 기본 조합: 소설\n- 보류 항목: 줄거리 전개\n"
            "\n## 주제 및 기획 의도\n\n다시 시도하는 까닭을 다룹니다.\n"
            "\n### 결말\n\n편지를 보냅니다.\n"
            "\n## 주요 인물\n\n작성 예정\n",
        )
        invalid_assessment = {
            "intent": judgment("다시 시도하는 까닭을 다룹니다."),
            "characters": judgment(None), "plot": judgment(None), "ending": judgment(None),
        }
        responses.append(guide(invalid_assessment, question="마지막 장면을 이야기해 주세요.", focus="ending"))
        await invalid.guide(invalid.view().revision, focus="ending")
        reported = {key: value["status"] for key, value in calls[-1].payload["required"].items()}
        self.assertEqual(reported, {
            "intent": "present", "characters": "empty", "plot": "deferred", "ending": "missing",
        })
        self.assertFalse(invalid.view().complete)
        self.assertEqual(invalid.view().guidance.focus.section, "ending")
        self.assertEqual(invalid.view().guidance.question, "마지막 장면을 이야기해 주세요.")
        ending_entry = session.list_history(activity="outline_guide").entries[0]
        ending_record = session.read_history(ending_entry.record_id)
        self.assertEqual(ending_record.response["displayed"]["question"], "마지막 장면을 이야기해 주세요.")
        deferred_reply = guide(invalid_assessment, question="다음 줄거리를 이야기해 주세요.", focus="plot")
        responses.append(deferred_reply)
        await invalid.guide(invalid.view().revision)
        guidance = invalid.view().guidance
        self.assertIsNone(guidance.question)
        self.assertIsNone(guidance.focus)
        deferred_entry = session.list_history(activity="outline_guide").entries[0]
        deferred_record = session.read_history(deferred_entry.record_id)
        raw_reply, = (json.loads(event.content["text"]) for event in deferred_record.events if event.kind == "raw_response")
        self.assertEqual(raw_reply, plot_fixture_reply(calls[-1], deferred_reply))
        self.assertEqual(deferred_record.response["displayed"], {"message": guidance.message, "question": None})
        self.assertEqual(deferred_record.response["text"], guidance.message)
        self.assertEqual(deferred_record.response["question"], raw_reply["question"])
        previous = invalid.view()
        for section, evidence in (("intent", None), ("characters", "작성 예정")):
            responses.append(guide({
                **invalid_assessment, section: {"satisfied": True, "evidence": evidence, "reason": "False completion."},
            }))
            view = invalid.view()
            with self.assertRaises(OutlineError):
                await invalid.reevaluate(view.revision, view.state_revision)
            self.assertEqual(invalid.view().assessment, previous.assessment)
            self.assertEqual(invalid.view().evaluated_sha256, previous.evaluated_sha256)
            self.assertEqual(invalid.view().text, previous.text)
            self.assertFalse(invalid.view().complete)
        # The section heading is in the draft but is outside its actual body.
        invalid.open_preview(invalid.view().revision)
        invalid.edit(invalid.view().revision, previous.text.replace("작성 예정", "작성 예정\n\n실제 인물은 편지를 보낸다."))
        self.assertEqual(invalid.view().structure.structural_status("characters"), "present")
        responses.append(guide({**invalid_assessment, "characters": judgment("## 주요 인물")}))
        view = invalid.view()
        with self.assertRaises(OutlineError):
            await invalid.reevaluate(view.revision, view.state_revision)
        after = invalid.view()
        self.assertEqual(after.assessment, view.assessment)
        self.assertEqual((after.text, after.todos, after.review.evaluation),
                         (view.text, view.todos, view.review.evaluation))
        self.assertFalse(any(row.satisfied for row in after.assessment if row.section == "characters"))
        self.assertFalse(after.complete)
        invalid.discard(invalid.view().revision)

        legacy = "비가 오면 관찰을 멈춘다. 관찰은 새벽부터 한다.\n\n> 뒤에 확인할 메모\n"
        conversion = session.open_outline_help(legacy)
        def transform_unit(action, section=None, replacement=None):
            return {
                "action": action, "section": section, "detail": None,
                "replacement": replacement, "merge_into": None,
            }

        async def incomplete_conversion(request):
            self.assertEqual({key: row["merge_rank"] for key, row in request.payload["source"].items()},
                             {"s1": 1, "s2": 2, "s3": None})
            rows = request.output_schema["properties"]["units"]["properties"]
            self.assertEqual(len(rows["s1"]["anyOf"]), 2)
            self.assertEqual(rows["s2"]["anyOf"][-1]["properties"]["merge_into"],
                             {"type": "integer", "minimum": 1, "maximum": 1})
            return {"units": {"s1": transform_unit("place", "experience")}}

        target = OutlinePreset.ESSAY
        responses.append(incomplete_conversion)
        with self.assertRaises(OutlineUnavailable):
            await conversion.transform(conversion.view().revision, target)
        self.assertEqual(conversion.view().text, legacy)
        self.assertFalse(conversion.view().writing)

        preserved = OutlineHelp(legacy, provider)
        responses.extend(({"units": {
            "s1": transform_unit("keep"),
            "s2": {**transform_unit("merge"), "merge_into": 1},
            "s3": transform_unit("keep"),
        }}, guide({key: judgment(None) for key in ("intent", "experience", "reflection")})))
        fallback = await preserved.transform(preserved.view().revision, target)
        self.assertIs(fallback.preset, target)
        self.assertFalse(fallback.structure.problems)
        self.assertIn("비가 오면 관찰을 멈춘다.", fallback.text)
        self.assertIn("관찰은 새벽부터 한다.", fallback.text)

        responses.append({"units": {
            "s1": transform_unit("place", "experience", "비가 오면 관찰을 중단한다."),
            "s2": transform_unit("place", "intent"),
            "s3": transform_unit("keep"),
        }})
        essay_assessment = {
            "intent": judgment("관찰은 새벽부터 한다."),
            "experience": judgment("비가 오면 관찰을 중단한다."),
            "reflection": judgment(None),
        }
        responses.append(guide(essay_assessment, focus="reflection", question="어떤 생각이 들었나요?"))
        await conversion.transform(conversion.view().revision, target)
        self.assertEqual(conversion.view().original, legacy)
        self.assertIn("## 경험 또는 관찰", conversion.view().text)
        self.assertIn("비가 오면 관찰을 중단한다.", conversion.view().text)
        self.assertIn("관찰은 새벽부터 한다.", conversion.view().text)
        self.assertIn("> 뒤에 확인할 메모", conversion.view().text)
        self.assertIs(conversion.view().preset, OutlinePreset.ESSAY)
        self.assertFalse(conversion.view().complete)

        reflection_bullet = "- 보류 항목: 실험 기록의 관찰자 시점"
        conversion.edit(conversion.view().revision, conversion.view().text + f"\n## 성찰\n\n{reflection_bullet}\n")
        self.assertEqual(conversion.view().structure.deferred, frozenset())
        direction = "야간 관찰을 허용하도록 주장하려고 합니다."
        switch = {
            "preset": "commentary", "reason": "글을 논증으로 발전시킵니다.", "evidence": direction,
            "purpose_changed": True, "current_unsuitable": True, "alternative_better": True,
        }
        responses.append(guide(essay_assessment, switch={**switch, "purpose_changed": False}))
        await conversion.guide(conversion.view().revision, direction)
        self.assertIsNone(conversion.view().switch_suggestion)
        responses.append(guide(essay_assessment, switch=switch))
        await conversion.guide(conversion.view().revision, direction)
        proposal = conversion.view().switch_suggestion
        self.assertIs(proposal.preset, OutlinePreset.COMMENTARY)
        self.assertIs(conversion.view().preset, OutlinePreset.ESSAY)
        conversion.decline_transform(conversion.view().revision, proposal.id)
        responses.append(guide(essay_assessment, switch=switch))
        await conversion.guide(conversion.view().revision, direction)
        self.assertIsNone(conversion.view().switch_suggestion)
        self.assertIs(conversion.view().preset, OutlinePreset.ESSAY)

        new_direction = "야간 관찰 기관의 개방 정책을 논증합니다."
        responses.append(guide(essay_assessment, switch={**switch, "evidence": new_direction}))
        await conversion.guide(conversion.view().revision, new_direction)
        proposal = conversion.view().switch_suggestion
        prior = conversion.view().text

        async def retain_or_reuse(request):
            self.assertTrue(any(
                unit["current_section"] == "reflection" and unit["kind"] == "block"
                and reflection_bullet in unit["text"] for unit in request.payload["source"].values()
            ))
            units = {}
            for key, unit in request.payload["source"].items():
                section = unit["current_section"]
                target_section = {"intent": "intent", "experience": "evidence"}.get(section)
                units[key] = (
                    transform_unit("place", target_section) if target_section is not None else transform_unit("keep")
                )
            return {"units": units}

        responses.extend((retain_or_reuse, guide({
            "intent": judgment("관찰은 새벽부터 한다."), "issue": judgment(None),
            "claim": judgment(None), "evidence": judgment("비가 오면 관찰을 중단한다."),
        }, focus="issue", question="어떤 정책을 다룰까요?")))
        await conversion.transform(conversion.view().revision, proposal.preset, proposal.id)
        self.assertEqual(conversion.view().conversion_original, prior)
        self.assertIs(conversion.view().preset, OutlinePreset.COMMENTARY)
        self.assertFalse(conversion.view().complete)
        self.assertEqual(set(calls[-1].payload["required"]), {"intent", "issue", "claim", "evidence"})
        self.assertIn("관찰은 새벽부터 한다.", conversion.view().text)
        self.assertIn("> 뒤에 확인할 메모", conversion.view().text)
        self.assertIn(reflection_bullet, conversion.view().text)
        conversion.discard(conversion.view().revision)
        self.assertTrue(conversion.closed)
        conversion_entry = session.list_history(activity="outline_transform").entries[0]
        self.assertNotEqual(conversion_entry.group_id, empty_group)
        conversion_entries = session.list_history(conversation_id=conversion_entry.group_id).entries
        self.assertEqual({item.activity for item in conversion_entries}, {"outline_transform", "outline_review", "outline_guide"})
        self.assertTrue({"failed", "completed"} <= {item.status for item in conversion_entries})
        no_preset = OutlineHelp("", provider)
        responses.append(guide(proposal={
            "operation": "append", "section": "experience", "detail": None,
            "replacement": "Morning light.", "reason": "Develop the observation.",
        }))
        with self.assertRaises(OutlineError):
            await no_preset.guide(no_preset.view().revision, "Morning light.")
        self.assertEqual(no_preset.view().text, "")
        self.assertIsNone(no_preset.view().proposed_edit)
        no_preset.discard(no_preset.view().revision)
        different_preset = OutlineHelp("", provider)
        responses.append(guide(
            suggested_preset={"preset": "essay", "reason": "Observation.", "proposal": {
                "operation": "append", "section": "experience", "detail": None,
                "replacement": "Morning light.", "reason": "Develop the observation.",
            }},
        ))
        await different_preset.guide(different_preset.view().revision, "Morning light.")
        rejected_preset_proposal = different_preset.view().proposed_edit
        assert rejected_preset_proposal is not None
        different_preset.open_preview(different_preset.view().revision, OutlinePreset.COMMENTARY)
        with self.assertRaises(OutlineError):
            different_preset.apply_edit(different_preset.view().revision, rejected_preset_proposal.id)
        self.assertNotIn("Morning light.", different_preset.view().text)
        different_preset.discard(different_preset.view().revision)
        await self._exercise_plot_creative_work(provider, responses, guide, judgment, calls)
        await self._exercise_webkit_item_review(provider, responses, guide, judgment, calls)
        await self._exercise_outline_continuity_basis(provider, responses, guide, calls)
        await self._exercise_active_outline_review(session, responses, guide, judgment, calls)
        await self._exercise_structured_outline(session, provider, responses, guide, judgment)
        provider_patch.stop()
        self.assertFalse(responses)

        from unittest.mock import AsyncMock
        from story_writing_agents import writing_session
        from story_writing_agents.advisory_provider import AdvisoryProviderAuthenticationRequired
        from story_writing_agents.writing_advice_availability import AvailabilityDecision, AvailabilityState, ProviderObservationScope
        from story_writing_agents.writing_advice_preferences import PreferenceUpdateTicket

        initial_profiles, languages = session._profiles, session._languages
        initial_availability = session._availability
        agy_profile = replace(initial_profiles[PLOT_ARCHITECT], provider="antigravity",
                              model="gemini-4-hydrogen", effort="low")
        profiles = {**initial_profiles, PLOT_ARCHITECT: agy_profile}
        executable = session._explicit_codex_executable.resolve()
        identity = executable.stat()
        scope = ProviderObservationScope("antigravity", executable, identity.st_dev, identity.st_ino, "fixture-login")
        ticket = PreferenceUpdateTicket()
        attachment = session.open_outline_help(unsaved)
        auth_reference = ArtifactReference(commands.AuthoringTarget.NARRATIVE_RULES.value)
        saved_path = worktree / auth_reference.path
        saved_bytes = saved_path.read_bytes()
        view = attachment.view()
        attachment.replace_reference_selections(view.revision, view.state_revision, (auth_reference,))
        auth = AsyncMock()
        adapter = SimpleNamespace(browser_login=AsyncMock())
        before_submit = False

        async def submit_fixture(turn, **options):
            if plot.await_count == 1:
                raise AdvisoryProviderAuthenticationRequired("Fixture sign-in needed", before_submit=before_submit)
            self.assertEqual((options["provider"], options["model"], options["effort"]),
                             ("antigravity", "gemini-4-hydrogen", "low"))
            todo_ids = turn.output_schema["properties"]["todo_dispositions"]["properties"]
            return plot_fixture_result(turn, guide({
                "intent": judgment(None), "experience": judgment("미저장 관찰입니다."), "reflection": judgment(None),
            }, todo_dispositions={item: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                                  for item in todo_ids}))

        def change_unrelated_role():
            other = replace(profiles[CHARACTER_CUSTODIAN], model="gpt-fixture-unrelated")
            session.update_advice_settings({**profiles, CHARACTER_CUSTODIAN: other}, languages)

        def change_plot_and_restore():
            changed = replace(agy_profile, model="gemini-fixture-other")
            session.update_advice_settings({**profiles, PLOT_ARCHITECT: changed}, languages)
            session.update_advice_settings(profiles, languages)

        def withdraw_availability():
            unavailable = AvailabilityDecision(session._profiles[PLOT_ARCHITECT], scope, AvailabilityState.UNAVAILABLE)
            session.update_advice_settings(profiles, languages, availability={PLOT_ARCHITECT: unavailable})

        def require_settings_recheck():
            session.update_advice_settings(profiles, languages, ticket=ticket)

        def set_auth_change(change):
            def finish_login(*_):
                change()
                return True

            auth.reset_mock()
            auth.side_effect = finish_login
            plot.reset_mock()
            return attachment.view()

        try:
            session.update_advice_settings(profiles, languages, availability={})
            with (patch.object(writing_session, "_plot_executable", return_value=executable),
                  patch.object(writing_session, "resolve_advisory_provider", return_value=adapter),
                  patch.object(writing_session, "request_browser_authentication", auth),
                  patch.object(writing_session, "run_plot_outline", side_effect=submit_fixture) as plot):
                view = set_auth_change(change_unrelated_role)
                with self.assertRaisesRegex(OutlineUnavailable, "Fixture sign-in needed"):
                    await attachment.reevaluate(view.revision, view.state_revision)
                auth.assert_not_awaited()
                plot.assert_awaited_once()
                self.assertEqual(attachment.view().text, view.text)

                before_submit = True
                view = set_auth_change(change_unrelated_role)
                await attachment.reevaluate(view.revision, view.state_revision)
                first, retried = [call.args[0] for call in plot.await_args_list]
                self.assertIs(first, retried)
                self.assertEqual([item.path for item in first.references if item.writer_selected],
                                 ["saved/" + auth_reference.path])
                auth.assert_awaited_once()

                for change in (change_plot_and_restore, withdraw_availability, require_settings_recheck):
                    session.update_advice_settings(profiles, languages, availability={})
                    view = set_auth_change(change)
                    selection_blocked = change is withdraw_availability
                    expected_failure = OutlineSelectionUnavailable if selection_blocked else OutlineUnavailable
                    with self.assertRaises(expected_failure) as refused:
                        await attachment.reevaluate(view.revision, view.state_revision)
                    self.assertIs(type(refused.exception), expected_failure)
                    if selection_blocked:
                        self.assertIsNone(refused.exception.choice)
                    auth.assert_awaited_once()
                    plot.assert_awaited_once()
                    self.assertEqual(attachment.view().text, view.text)
                ticket.settle()

                def change_saved_reference():
                    saved_path.write_bytes(saved_bytes + b"\nNew saved reference revision.\n")
                view = set_auth_change(change_saved_reference)
                with self.assertRaisesRegex(OutlineUnavailable, "로그인 중 개요나 설정이 변경"):
                    await attachment.reevaluate(view.revision, view.state_revision)
                auth.assert_awaited_once()
                plot.assert_awaited_once()
                self.assertEqual(attachment.view().text, view.text)
        finally:
            if ticket.pending:
                ticket.settle()
            saved_path.write_bytes(saved_bytes)
            attachment.discard(attachment.view().revision)
            session.update_advice_settings(initial_profiles, languages, availability=initial_availability)

    async def _exercise_deferred_outline_history(self, session, original, original_detail, calls) -> None:
        import asyncio
        from collections import Counter
        from threading import Event
        from unittest.mock import patch

        from story_writing_agents.writing_outline import OutlineError

        initial = original.view()
        buffer = initial.original
        original.leave(initial.revision, initial.state_revision)
        calls_before = len(calls)
        store = session._history
        key = original_detail.entry.record_id
        raw_history = session.read_history(key)
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = Event()

        def interrupted_read(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise AssertionError("The fixture did not release the old history reader.")
            raise OSError("The old history reader lost access.")

        with patch.object(store, "read_outline_records", side_effect=interrupted_read) as read:
            old = session.open_outline_help(buffer, defer_history=True)
            self.assertEqual(old.history_state, "pending")
            self.assertEqual(old.view().text, initial.text)
            read.assert_not_called()
            blocked = asyncio.create_task(asyncio.to_thread(session.restore_outline_history, old))
            try:
                await asyncio.wait_for(entered.wait(), 5)

                def edit_and_reopen():
                    view = old.open_preview(old.view().revision)
                    edited = old.edit(view.revision, view.text + "\nEdited before history finished.\n")
                    old.leave(edited.revision, edited.state_revision)
                    return session.open_outline_help(buffer, defer_history=True), edited

                current, edited = await asyncio.wait_for(asyncio.to_thread(edit_and_reopen), 5)
                reopened = current.view()
                self.assertEqual(reopened.text, edited.text)
                self.assertEqual(current.history_state, "pending")
            finally:
                release.set()
                retired = await asyncio.wait_for(blocked, 5)
            self.assertEqual(retired.state, "retired")
            self.assertEqual(retired.records, ())
            self.assertEqual(current.view(), reopened)
            self.assertEqual(current.history_state, "pending")
            read.assert_called_once()

        with (
            patch.object(store, "_read_section", wraps=store._read_section) as sections,
            patch.object(store, "_read_events", wraps=store._read_events) as all_events,
            patch.object(store, "_entries", wraps=store._entries) as inventory,
        ):
            restored = await asyncio.to_thread(session.restore_outline_history, current)
            self.assertEqual(restored.state, "ready")
            self.assertGreater(len(restored.records), 24)
            self.assertEqual(current.view().text, edited.text)
            self.assertEqual(await asyncio.to_thread(session.restore_outline_history, current), restored)
            counts = Counter(
                (call.args[1], call.args[2], call.args[3] if len(call.args) > 3 else call.kwargs.get("ordinal"))
                for call in sections.call_args_list
            )
            self.assertEqual((counts[key, "request", None], counts[key, "response", None]), (1, 1))
            self.assertEqual(set(counts.values()), {1})
            all_events.assert_not_called()
            self.assertLessEqual(inventory.call_count, 1)
        self.assertEqual(session.read_history(key), raw_history)
        current.close()

        healthy = {
            record.entry.record_id: record for record in restored.records
            if record.request is not None and record.request.get("answer") and record.entry.record_id != key
        }
        lost_author, retained = list(healthy)[:2]
        read_section = store._read_section

        def missing_section(call, record_id, section, *args, **kwargs):
            if (record_id, section) in ((key, "response"), (lost_author, "request")):
                return None
            return read_section(call, record_id, section, *args, **kwargs)

        current = session.open_outline_help(buffer, defer_history=True)
        with patch.object(store, "_read_section", side_effect=missing_section):
            partial = await asyncio.to_thread(session.restore_outline_history, current)
        self.assertEqual(partial.state, "partial")
        observed = {record.entry.record_id: record for record in partial.records}
        self.assertEqual(observed[key].request["answer"], raw_history.request["answer"])
        self.assertIsNone(observed[key].response["displayed"])
        self.assertTrue(lost_author not in observed or observed[lost_author].request is None)
        self.assertEqual(observed[retained].request, healthy[retained].request)
        view = current.view()
        answer_id = next(ref.answer_id for ref in view.history_refs if ref.record_id == lost_author)
        self.assertIsNotNone(answer_id)
        self.assertIn(raw_history.request["answer_id"], {answer.id for answer in view.answers})
        with self.assertRaises(OutlineError) as refused:
            await current.add_answers(view.revision, (answer_id,), state_revision=view.state_revision)
        self.assertEqual(str(refused.exception), "이전 답변의 원문을 기록에서 확인할 수 없습니다. 답변을 다시 작성하세요.")
        self.assertEqual(current.view().text, edited.text)
        current.close()

        current = session.open_outline_help(buffer, defer_history=True)
        with patch.object(store, "_outline_scope", side_effect=OSError("The common scope is unavailable.")):
            unavailable = await asyncio.to_thread(session.restore_outline_history, current)
        self.assertEqual((unavailable.state, unavailable.records), ("unavailable", ()))
        self.assertEqual(current.view().text, edited.text)
        current.close()

        current = session.open_outline_help(buffer, defer_history=True)
        recovered = await asyncio.to_thread(session.restore_outline_history, current)
        self.assertEqual((recovered.state, recovered.records), ("ready", restored.records))
        view = current.view()
        current.discard(view.revision, state_revision=view.state_revision)
        fresh = session.open_outline_help(buffer, defer_history=True)
        empty = await asyncio.to_thread(session.restore_outline_history, fresh)
        self.assertEqual((empty.state, empty.records), ("empty", ()))
        self.assertFalse(fresh.view().restored_work)
        fresh.discard(fresh.view().revision)
        self.assertEqual(len(calls), calls_before)

    async def _exercise_plot_host_rejection_recovery(self, guide, judgment, session) -> None:
        """A host rejection retires the actual port/native process and delivery ledger."""
        import asyncio
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest import mock
        from story_writing_agents.advisory_native_read import _codex_app_server as native
        from story_writing_agents.advisory_native_read import NativeReadRequest, NativeVirtualSnapshot
        from story_writing_agents.advisory_native_read._codex_executor import CodexReadExecutor
        from story_writing_agents.structured_output_validation import diagnose_value
        from story_writing_agents.writing_artifacts.references import ArtifactLineRange
        from story_writing_agents.writing_outline import OutlineError, OutlineHelp, OutlinePreset, OutlineStale
        from story_writing_agents.writing_outline import _help, transport
        from story_writing_agents.writing_outline._assembly import source_units
        from story_writing_agents.writing_outline._document import inspect_outline
        from story_writing_agents.writing_outline._plot import edit_request, guide_request

        text = ("# 전체 개요\n\n- 기본 조합: 에세이\n\n"
                "## 경험 또는 관찰\n\n관찰한 장면입니다.\n")
        current = None
        calls, processes, pipes = [], [], []
        observed_reads, reuse_events = [], []
        pilot_path = "saved/manuscript/part-01/pilot.md"
        read_span = None

        # Lease waiters are cancellable and cannot enter before host acceptance.
        lease = transport.PlotConversation()
        entered = []

        async def waiting(label):
            async with lease.host_turn():
                entered.append(label)

        try:
            async with lease.host_turn():
                cancelled = asyncio.create_task(waiting("cancelled"))
                survivor = asyncio.create_task(waiting("survivor"))
                await asyncio.sleep(0)
                self.assertEqual(entered, [])
                cancelled.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(cancelled, 5)
            await asyncio.wait_for(survivor, 5)
            self.assertEqual(entered, ["survivor"])
            # Cancellation after grant must release ownership for the next caller.
            async with lease.host_turn():
                granted = asyncio.create_task(waiting("grant-race"))
                await asyncio.sleep(0)
            granted.cancel()
            try:
                await asyncio.wait_for(granted, 5)
            except asyncio.CancelledError:
                pass
            await asyncio.wait_for(waiting("after-race"), 5)
            self.assertEqual(entered[-1], "after-race")
            async with lease.host_turn():
                closed = asyncio.create_task(waiting("closed"))
                await asyncio.sleep(0)
                lease.close()
                from story_writing_agents.writing_outline import OutlineUnavailable
                with self.assertRaises(OutlineUnavailable):
                    await asyncio.wait_for(closed, 5)
            self.assertNotIn("closed", entered)
        finally:
            lease.close()

        from story_writing_agents.writing_outline import OutlineUnavailable
        closing = transport.PlotConversation()
        async with closing.host_turn():
            with self.assertRaises(OutlineUnavailable):
                async with closing.host_turn():
                    self.fail("same-task reentry entered")
            first = asyncio.create_task(self._observe_plot_lease(closing, entered, "closed-grant"))
            second = asyncio.create_task(self._observe_plot_lease(closing, entered, "closed-queued"))
            await asyncio.sleep(0)
        # No await between grant and close: the granted task has not resumed.
        closing.close()
        for task in (first, second):
            with self.assertRaises(OutlineUnavailable):
                await asyncio.wait_for(task, 5)
        self.assertNotIn("closed-grant", entered)
        self.assertNotIn("closed-queued", entered)

        from concurrent.futures import Future
        from threading import Event
        scheduled = transport.PlotConversation()
        worker_loop = scheduled._start_worker()
        worker = scheduled._worker
        arrived, resume = Event(), Event()
        completion = Future()
        calls_to_provider = []
        scheduled._active = completion

        async def forbidden_provider():
            calls_to_provider.append(True)
            raise AssertionError("stopped worker entered provider")

        def delayed_launch():
            arrived.set()
            if not resume.wait(5):
                completion.set_exception(AssertionError("worker barrier timed out"))
                return
            scheduled._launch(forbidden_provider, completion)

        worker_loop.call_soon_threadsafe(delayed_launch)
        try:
            self.assertTrue(await asyncio.to_thread(arrived.wait, 5))
            scheduled.stop_admissions()
            with self.assertRaises(OutlineUnavailable):
                scheduled.require_admissions()
            resume.set()
            with self.assertRaises(OutlineUnavailable):
                await asyncio.wait_for(asyncio.wrap_future(completion), 5)
            self.assertEqual(calls_to_provider, [])
        finally:
            resume.set()
            await asyncio.wait_for(asyncio.to_thread(scheduled.close), 5)
        self.assertFalse(worker.is_alive())

        cancellation = transport.PlotConversation()
        loop = cancellation._start_worker()
        cancellation_seen, unwind = Event(), Event()
        count = []
        settled = Future()
        cancellation._active = settled

        async def cancellation_cleanup():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                count.append(True)
                asyncio.current_task().uncancel()
                cancellation_seen.set()
                while not unwind.is_set():
                    await asyncio.sleep(0.001)
                raise

        loop.call_soon_threadsafe(cancellation._launch, cancellation_cleanup, settled)
        try:
            async def worker_started():
                while cancellation._task is None:
                    await asyncio.sleep(0)
            await asyncio.wait_for(worker_started(), 5)
            cancellation.stop_admissions()
            self.assertTrue(await asyncio.to_thread(cancellation_seen.wait, 5))
            closing_task = asyncio.create_task(asyncio.to_thread(cancellation.close))
            await asyncio.sleep(0)
            unwind.set()
            await asyncio.wait_for(closing_task, 5)
            self.assertEqual(count, [True])
        finally:
            unwind.set()
            await asyncio.wait_for(asyncio.to_thread(cancellation.close), 5)

        # An unresponsive worker produces a bounded diagnostic, then can still
        # finish its queued teardown once the observation barrier is released.
        timed = transport.PlotConversation()
        timed_loop = timed._start_worker()
        timed_worker = timed._worker
        timeout_ready, timeout_release = Event(), Event()

        def hold_worker():
            timeout_ready.set()
            if not timeout_release.wait(5):
                raise AssertionError("cleanup timeout barrier was not released")

        timed_loop.call_soon_threadsafe(hold_worker)
        try:
            self.assertTrue(await asyncio.to_thread(timeout_ready.wait, 5))
            with mock.patch.object(transport, "_WORKER_CLEANUP_SECONDS", 0.01):
                with self.assertRaisesRegex(OutlineUnavailable, "cleanup timed out"):
                    await asyncio.wait_for(asyncio.to_thread(timed.close), 5)
            self.assertTrue(timed._closed)
            with self.assertRaises(OutlineUnavailable):
                timed.require_admissions()
        finally:
            timeout_release.set()
            await asyncio.wait_for(asyncio.to_thread(timed_worker.join, 5), 6)
        self.assertFalse(timed_worker.is_alive())

        units = source_units(text, sentences=False)
        edit_schema = edit_request(units, "관찰을 다듬어 주세요.").output_schema
        selected = next(unit for unit in units if unit.kind != "heading")
        for replacement in ("", "한글 🙂\n原文を保つ。\n", "가" * 8192):
            reply = {"message": "원문을 보존합니다.", "edit": {"source_id": selected.id, "replacement": replacement}}
            self.assertFalse(diagnose_value(reply, edit_schema))
            probe = OutlineHelp(text, mock.AsyncMock())
            try:
                probe._record_edit(text, units, reply)
                self.assertEqual(probe.view().text, text)
                self.assertIsNotNone(probe.view().proposed_edit)
            finally:
                probe.close()
        nul_reply = {"message": "거절해야 합니다.", "edit": {"source_id": selected.id, "replacement": "앞\x00뒤"}}
        self.assertTrue(diagnose_value(nul_reply, edit_schema))
        probe = OutlineHelp(text, mock.AsyncMock())
        try:
            before = probe.view()
            with self.assertRaises(OutlineError):
                probe._record_edit(text, units, nul_reply)
            self.assertEqual(probe.view(), before)
        finally:
            probe.close()

        async def launch(*_):
            process = mock.Mock(returncode=None, wait=mock.AsyncMock(return_value=0))
            pipe = mock.Mock()
            processes.append(process)
            pipes.append(pipe)
            return process, pipe

        async def turn(thread_id, prompt, schema, invocation, _executor, *, observer=None, reused_thread=False, **_):
            self.assertEqual(schema, current.output_schema)
            payload = json.loads(json.loads(prompt)["user_request"])
            self.assertEqual(payload["purpose"], current.phase)
            if current.phase == "guide":
                self.assertTrue({"author_scope", "dependencies"} <= schema["properties"].keys())
            calls.append(payload)
            if read_span is not None:
                observer("prompt", {"call_id": invocation.call_id, "thread_id": thread_id, "reused_thread": reused_thread})
            for ordinal, (read_id, proof) in enumerate(zip(invocation.read_ids, invocation.source_proofs)):
                if read_span is not None and proof.source.reference.path != pilot_path:
                    continue
                request = NativeReadRequest(read_id, proof.source.source_id, read_span or proof.line_range)
                returned = invocation.serve(request)
                execution = f"recovery-read-{ordinal}"
                invocation._observe_completion(request, execution, returned, success=True)
                receipt = invocation._observe_model_delivery(invocation.call_id, execution, returned.encode())
                self.assertIsNotNone(receipt)
                if read_span is not None:
                    observed_reads.append(receipt)
            if current.phase == "edit":
                source_id = next(key for key, unit in current.payload["source"].items() if unit["kind"] != "heading")
                reply = {"message": "관찰을 다듬습니다.", "edit": {"source_id": source_id, "replacement": "다국어 🙂 관찰입니다.\n"}}
            elif current.phase == "placement":
                reply = {"placements": {key: {"section": "experience", "detail": None}
                                         for key in current.payload["answers"]}}
            elif current.phase == "transform":
                reply = {"units": {key: {"action": "keep", "section": None, "detail": None,
                                          "replacement": None, "merge_into": None}
                                    for key in current.payload["source"]}}
            else:
                reply = plot_fixture_reply(current, guide({
                    "intent": judgment(None), "experience": judgment("관찰한 장면입니다."),
                    "reflection": judgment(None),
                }, todo_dispositions={key: None if current.phase == "guide" and {"type": "null"} in spec.get("anyOf", ())
                    else {"disposition": "continuing", "reason": "Retain existing work.", "evidence": None}
                    for key, spec in schema["properties"]["todo_dispositions"]["properties"].items()}))
            self.assertFalse(diagnose_value(reply, schema))
            return reply

        connection = mock.Mock(open=mock.AsyncMock(return_value="recovery-thread"),
                               rebind=mock.AsyncMock(), turn=turn)
        listener = mock.MagicMock()
        listener.__aenter__.return_value = ("http://fixture", "fixture-token")
        with (
            mock.patch("story_writing_agents.advisory_native_read.codex.CodexNativeAdviceThread", native.CodexNativeAdviceThread),
            mock.patch.object(native, "_validate_launch", return_value=Path(sys.executable)),
            mock.patch.object(native, "TemporaryDirectory", side_effect=lambda **_: TemporaryDirectory()),
            mock.patch.object(native, "_launch_thread_process", side_effect=launch),
            mock.patch.object(native, "_AppServer", return_value=connection),
            mock.patch.object(CodexReadExecutor, "listen", return_value=listener),
        ):
            for phase, assembler in (("edit", "edited_source"), ("placement", "append_to_section"),
                                     ("transform", "assemble_conversion")):
                conversation = transport.PlotConversation()
                cleanup_failures = []

                def retire():
                    conversation.invalidate()
                    if cleanup_failures:
                        raise cleanup_failures.pop()

                async def provider(request):
                    nonlocal current
                    current = request
                    return await transport.run_plot_outline(request, provider="codex", executable=Path(sys.executable),
                        model=None, effort=None, language=None, timeout_seconds=30,
                        conversation=conversation, scope=("host-rejection", phase))

                helper = OutlineHelp(text, provider, invalidate_provider=retire, provider_lease=conversation.host_turn)
                try:
                    view = helper.open_preview(helper.view().revision)
                    view = await helper.reevaluate(view.revision, view.state_revision)
                    view = await helper.discuss(view.revision, view.state_revision, "작가가 남긴 관찰입니다.")
                    self.assertTrue(conversation._ledger)
                    self.assertIsNotNone(conversation._connection)
                    before = helper.view()
                    launch_count = len(processes)
                    original = ValueError(f"Fixture {phase} assembly rejected")
                    if phase == "edit":
                        cleanup_failures.append(OSError("Fixture provider cleanup failure"))
                    with mock.patch.object(_help, assembler, side_effect=original):
                        with self.assertRaisesRegex(OutlineError, str(original)) as rejected:
                            if phase == "edit":
                                await helper.propose_edit(before.revision, "관찰을 다듬어 주세요.")
                            elif phase == "placement":
                                await helper.add_answers(before.revision, (before.answers[-1].id,))
                            else:
                                await helper.transform(before.revision, OutlinePreset.NOVEL)
                    self.assertIs(type(rejected.exception), OutlineError)
                    self.assertEqual(str(rejected.exception), str(original))
                    if phase == "edit":
                        self.assertIn("Plot conversation cleanup failed: OSError", rejected.exception.__notes__)
                    self.assertEqual(cleanup_failures, [])
                    after = helper.view()
                    self.assertEqual((after.text, after.assessment, after.evaluated_sha256, after.todos,
                                      after.proposed_edit, after.answers, after.working_context),
                                     (before.text, before.assessment, before.evaluated_sha256, before.todos,
                                      before.proposed_edit, before.answers, before.working_context))
                    self.assertIsNone(conversation._connection)
                    self.assertEqual((conversation._ledger, conversation._last_call, conversation._last_manifest,
                                      conversation._last_working_context), ((), None, (), None))
                    pipes[-1].close.assert_called_once()
                    processes[-1].wait.assert_awaited_once()
                    self.assertEqual(len(processes), launch_count)
                    await helper.reevaluate(after.revision, after.state_revision)
                    self.assertEqual(len(processes), launch_count + 1)
                    self.assertNotIn("previous_plot_call_id", calls[-1])
                    self.assertNotIn("previously_delivered", calls[-1])
                    self.assertTrue(conversation._ledger)
                    self.assertEqual(helper.view().text, text)
                finally:
                    helper.close()
                    conversation.close()

            pilot = NativeVirtualSnapshot(pilot_path, (
                b"The harbor was empty at dawn.\nMina counted the mooring ropes.\n"
                b"A letter waited beneath the door.\nShe recognized its blue seal.\n"
                b"The tide crossed the lowest step.\nMina folded the letter twice.\n"
                b"A bell sounded beyond the mist.\nShe chose to leave the lantern lit.\n"
                b"The quay grew quiet again.\nA boat appeared on the horizon.\n"
                b"Its sail was bright against the clouds.\nMina waited until it reached shore.\n"
            ), writer_selected=True)
            structure = inspect_outline(text)
            conversation = transport.PlotConversation()
            baseline = len(processes)
            results = []
            try:
                for read_span, question in (
                    (ArtifactLineRange(5, 6), "Pilot 5–6행을 읽고 사건을 설명해 주세요."),
                    (ArtifactLineRange(7, 8), "앞선 구간을 다시 읽지 않고 7–8행과 비교해 주세요."),
                ):
                    current = guide_request(structure, text, (), None, (), answer=question,
                                            answer_id=f"a{len(results) + 1}", selected_references=(pilot,))
                    results.append(await transport.run_plot_outline(
                        current, provider="codex", executable=Path(sys.executable),
                        model="gpt-6.1-sol", effort="low", language=None, timeout_seconds=30,
                        conversation=conversation, scope=("partial-pilot-delivery",),
                        observer=lambda kind, content: reuse_events.append((kind, content)),
                    ))
            finally:
                read_span = None
                conversation.close()
            self.assertEqual(len(processes), baseline + 1)
            first, second = observed_reads
            self.assertEqual([(item.line_range, item.selected_utf8_bytes) for item in (first, second)],
                             [(ArtifactLineRange(5, 6), 64), (ArtifactLineRange(7, 8), 68)])
            pilot_sha = "698c35ef1beac6a5a5595a5208459f3544cecaf24c1bfd819bc2d7cb5c13c42c"
            self.assertEqual((first.source_sha256, second.source_sha256), (pilot_sha, pilot_sha))
            self.assertNotEqual(first.call_id, second.call_id)
            self.assertEqual((first.selected_sha256, second.selected_sha256),
                             ("b916d4e431d4f015510993d204071af40c157549243b68e0a79ff472eb3836a3",
                              "dd7470cc12b6461e6fbe20cff1a59d258270d552a193bd144aca5bb4427ec4b0"))
            self.assertNotIn("previously_delivered", calls[-2])
            self.assertEqual(calls[-1]["previously_delivered"],
                             [{"path": pilot.path, "sha256": pilot_sha, "ranges": [[5, 6]]}])
            self.assertEqual([(content["thread_id"], content["reused_thread"])
                              for kind, content in reuse_events if kind == "prompt"],
                             [("recovery-thread", False), ("recovery-thread", True)])
            reused, = [content for kind, content in reuse_events if kind == "source_reused"]
            self.assertEqual((reused["path"], reused["line_range"], reused["previous_call_id"], reused["call_id"]),
                             (pilot.path, [5, 6], first.call_id, second.call_id))
            self.assertNotIn("selected_utf8_bytes", reused)
            self.assertEqual([[(row.start_line, row.end_line, row.prior) for row in result.delivered]
                              for result in results], [[(5, 6, False)], [(7, 8, False), (5, 6, True)]])

            # Observation wrappers preserve both the actual native path and the
            # original generation check, pausing only A's post-native host check.
            from threading import Event, get_ident
            from story_writing_agents import writing_session as session_module
            from story_writing_agents.writing_outline import OutlineError
            ready, release = Event(), Event()
            owner, checks = [], []
            original_check = session_module._OutlineCallRecording.require_current
            original_run = session_module.run_plot_outline

            def check(recording):
                if owner and get_ident() == owner[0]:
                    checks.append(recording)
                    if len(checks) == 3:
                        ready.set()
                        if not release.wait(5):
                            raise AssertionError("A host barrier was not released")
                return original_check(recording)

            admitted_options = []

            async def observe_request(request, **options):
                nonlocal current
                current = request
                admitted_options.append((options["model"], options["effort"], options["timeout_seconds"]))
                return await original_run(request, **options)

            old = session.open_outline_help(text)

            def run_old():
                owner.append(get_ident())
                view = old.view()
                return asyncio.run(old.reevaluate(view.revision, view.state_revision))

            with mock.patch.object(session_module._OutlineCallRecording, "require_current", check), mock.patch.object(
                session_module, "run_plot_outline", observe_request,
            ):
                pending_old = asyncio.create_task(asyncio.to_thread(run_old))
                pending_new = None
                newer = None
                try:
                    self.assertTrue(await asyncio.to_thread(ready.wait, 5))
                    launches_before = len(processes)
                    old.close()
                    from story_writing_agents.agents import PLOT_ARCHITECT
                    c_profile = replace(session._profiles[PLOT_ARCHITECT], model="snapshot-C", effort="low")
                    d_profile = replace(c_profile, model="snapshot-D", effort="high")
                    session.update_advice_settings({PLOT_ARCHITECT: c_profile}, None, timeout_seconds=60)
                    newer = session.open_outline_help(text)
                    view = newer.view()
                    pending_new = asyncio.create_task(newer.reevaluate(view.revision, view.state_revision))
                    await asyncio.sleep(0)
                    self.assertFalse(pending_new.done())
                    self.assertEqual(len(processes), launches_before)
                    session.update_advice_settings({PLOT_ARCHITECT: d_profile}, None, timeout_seconds=173)
                    release.set()
                    with self.assertRaises(OutlineError):
                        await asyncio.wait_for(pending_old, 5)
                    result = await asyncio.wait_for(pending_new, 5)
                    self.assertFalse(pending_new.cancelled())
                    self.assertEqual(result.text, text)
                    self.assertGreater(len(processes), launches_before)
                    self.assertTrue(session._plot_conversation._ledger)
                    self.assertNotIn("previous_plot_call_id", calls[-1])
                    self.assertNotIn("previously_delivered", calls[-1])
                    self.assertEqual(admitted_options[-1], ("snapshot-C", "low", 60))
                    entry = session.list_history(activity="outline_review").entries[0]
                    self.assertEqual((entry.model, entry.effort, entry.timeout_seconds), ("snapshot-C", "low", 60))
                    view = newer.view()
                    await newer.reevaluate(view.revision, view.state_revision)
                    self.assertEqual(admitted_options[-1], ("snapshot-D", "high", 173))
                finally:
                    release.set()
                    for task in (pending_old, pending_new):
                        if task is not None and not task.done():
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                    if newer is not None:
                        newer.discard(newer.view().revision)
                    old.close()

            # Close after native completion but before the real host commit
            # guard acquires authority. The wrapper only controls scheduling.
            from contextlib import contextmanager
            from story_writing_agents import WritingSession
            stopped = WritingSession.create(session.root, "host-close-boundary", codex_executable=Path(sys.executable))
            host = stopped.open_outline_help(text)
            draft = text + "\nLast author draft.\n"
            view = host.open_preview(host.view().revision)
            host.edit(view.revision, draft, state_revision=view.state_revision)
            original_commit = host._host_commit
            host_ready, host_release = Event(), Event()
            call_count = len(calls)

            @contextmanager
            def observed_commit():
                if len(calls) > call_count:
                    host_ready.set()
                    if not host_release.wait(5):
                        raise AssertionError("host commit barrier timed out")
                with original_commit():
                    yield

            host._host_commit = observed_commit
            async def invoke_host():
                view = host.view()
                return await host.reevaluate(view.revision, view.state_revision)

            with mock.patch.object(session_module, "run_plot_outline", observe_request):
                pending_host = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(invoke_host())))
                try:
                    self.assertTrue(await asyncio.to_thread(host_ready.wait, 5))
                    self.assertEqual(host.view().text, draft)
                    await asyncio.wait_for(asyncio.to_thread(stopped.close), 5)
                    self.assertTrue(stopped._closed)
                    with self.assertRaises(OutlineStale):
                        host.view()
                finally:
                    host_release.set()
                with self.assertRaises(OutlineError):
                    await asyncio.wait_for(pending_host, 5)
            with WritingSession(session.root, "host-close-boundary", codex_executable=Path(sys.executable)) as reopened:
                recovered = reopened.open_outline_help(text)
                self.assertEqual(recovered.view().text, draft)
                self.assertTrue(any(entry.status == "failed" for entry in reopened.list_history().entries))
                recovered.discard(recovered.view().revision)

            # Hold the real common-Git directory lock. Observe the original
            # flock call only after record_call has entered admission.
            import fcntl
            import os
            locked_session = WritingSession.create(session.root, "locked-admission", codex_executable=Path(sys.executable))
            locked_help = locked_session.open_outline_help(text)
            self.assertEqual(locked_help.view().text, text)
            original_record = locked_help._record_call
            real_flock = fcntl.flock
            admission_waiting = Event()
            in_record = []

            @contextmanager
            def observe_record(request):
                in_record.append(get_ident())
                try:
                    with original_record(request) as recording:
                        yield recording
                finally:
                    in_record.clear()

            def observe_flock(descriptor, operation):
                if in_record and get_ident() == in_record[0] and operation == fcntl.LOCK_EX:
                    admission_waiting.set()
                return real_flock(descriptor, operation)

            locked_help._record_call = observe_record
            descriptor = os.open(session.root / ".git", os.O_RDONLY)
            real_flock(descriptor, fcntl.LOCK_EX)
            pending_admission = None
            pending_close = None
            calls_before_lock = len(calls)

            def request_while_locked():
                view = locked_help.view()
                return asyncio.run(locked_help.reevaluate(view.revision, view.state_revision))

            with mock.patch.object(fcntl, "flock", observe_flock):
                try:
                    pending_admission = asyncio.create_task(asyncio.to_thread(request_while_locked))
                    self.assertTrue(await asyncio.to_thread(admission_waiting.wait, 5))
                    pending_close = asyncio.create_task(asyncio.to_thread(locked_session.close))
                    async def stop_signalled():
                        while not locked_session._plot_conversation._stopping:
                            await asyncio.sleep(0.001)
                    await asyncio.wait_for(stop_signalled(), 5)
                    self.assertFalse(pending_close.done())
                    self.assertEqual(len(calls), calls_before_lock)
                    with self.assertRaises(OutlineUnavailable):
                        locked_session._plot_conversation.require_admissions()
                finally:
                    real_flock(descriptor, fcntl.LOCK_UN)
                    os.close(descriptor)
                try:
                    with self.assertRaises(OutlineError):
                        await asyncio.wait_for(pending_admission, 5)
                    await asyncio.wait_for(pending_close, 5)
                    self.assertTrue(locked_session._closed)
                    self.assertEqual(len(calls), calls_before_lock)
                    with self.assertRaises(OutlineStale):
                        locked_help.view()
                finally:
                    await asyncio.wait_for(asyncio.to_thread(locked_session.close), 5)

            with WritingSession(session.root, "locked-admission", codex_executable=Path(sys.executable)) as reopened:
                recovered = reopened.open_outline_help(text)
                self.assertEqual(recovered.view().text, text)

    async def _observe_plot_lease(self, conversation, entered, label):
        async with conversation.host_turn():
            entered.append(label)

    async def _exercise_webkit_item_review(self, provider, responses, guide, judgment, calls) -> None:
        import asyncio
        from contextlib import nullcontext
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch

        from story_writing_agents.writing_desktop_outline import DesktopOutline
        from story_writing_agents.writing_outline import (
            OutlineHelp, OutlineRestore, OutlineStale, decode_checkpoint, encode_checkpoint, encode_saved_review, transport,
        )
        from story_writing_agents.writing_response_metadata import ResponseMetadata
        from story_writing_agents.writing_outline._plot import plot_session_instructions

        text = ("# 전체 개요\n\n- 기본 조합: 에세이\n\n"
                "## 주제 및 기획 의도\n\nListen carefully.\n\n"
                "## 경험 또는 관찰\n\nThe bakery opens.\n\n"
                "## 성찰\n\nThe neighborhood changes.\n")
        quotes = {"intent": "Listen carefully.", "experience": "The bakery opens.",
                  "reflection": "The neighborhood changes."}
        relation = ("intent", "reflection")
        evidence = [{"section": key, "quote": quotes[key]} for key in relation]
        responses.append(guide({key: judgment(quote) for key, quote in quotes.items()}, new_todos=[{
            "issue_key": "connect.intent.reflection", "scope": "overall",
            "related_sections": list(relation), "importance": "improvement",
            "task": "Connect the original purpose and reflection.",
            "reason": "Explain how the reflection supports the purpose.", "evidence": evidence,
        }, {
            "issue_key": "experience.actor", "scope": "experience", "related_sections": ["experience"],
            "importance": "improvement", "task": "Describe the shopkeeper.",
            "reason": "Make the observed actor clear.", "evidence": quotes["experience"],
        }]))
        invalidations = []
        helper = OutlineHelp(text, provider, invalidate_provider=lambda: invalidations.append(True))
        helper.enable_item_review()
        view = helper.open_preview(helper.view().revision)
        view = await helper.reevaluate(view.revision, view.state_revision)
        whole_review_request = calls[-1]
        whole_digest = view.evaluated_sha256
        initial_revisions = {item.assessment.section: item.reviewed_revision for item in view.review.scope_reviews}
        todo = next(item for item in view.todos if item.scope == "overall")
        other = next(item for item in view.todos if item.scope == "experience")
        proposed_line = "Notice who opens the bakery."
        idea_text = "Observe the shopkeeper's changing relationship with the street."
        responses.append(guide(
            proposal={"operation": "append", "section": "intent", "detail": None,
                      "replacement": proposed_line, "reason": "Ground the purpose in a person."},
            context_updates={
                "intent": None, "existing_ideas": {}, "next_direction": None,
                "ideas": [{"idea_id": None, "text": idea_text, "status": "pending",
                           "reason": "Connect the observation and reflection.", "author_evidence": None}],
                "open_questions": ["What does the shopkeeper notice?"],
            },
        ))
        view = await helper.start_todo(view.revision, view.state_revision, todo.id)
        guide_request = calls[-1]
        proposal_id = view.proposed_edit.id
        context_before_review = view.working_context
        self.assertEqual(tuple(idea.text for idea in context_before_review.ideas), (idea_text,))

        def scoped(request, expected, *, covered, relation_complete=None, resolution=False, omit=False):
            self.assertEqual(request.phase, "guide")
            action = request.payload["action"]
            self.assertEqual(action["kind"], "review_items")
            self.assertEqual(set(action["required_scopes"]), set(expected))
            self.assertEqual(action["relationship_required"], relation_complete is not None)
            self.assertEqual(set(request.output_schema["properties"]["item_reviews"]["required"]), set(expected))
            dispositions = dict.fromkeys(request.output_schema["properties"]["todo_dispositions"]["properties"])
            if not omit:
                for identity in (*action["relationship_todo_checks"],
                                 *(key for keys in action["todo_checks"].values() for key in keys)):
                    self.assertIn(identity, dispositions)
                    dispositions[identity] = {"disposition": "continuing", "reason": "The issue remains.", "evidence": None}
            if resolution:
                dispositions[todo.id] = {"disposition": "resolved", "reason": "The purpose now supports the reflection.",
                                         "evidence": evidence}
            return guide(
                {key: judgment(quotes[key] if key != "experience" else None) for key in covered},
                todo_dispositions=dispositions,
                item_reviews={key: {"coverage": "complete", "summary": f"Checked the {key} criterion."}
                              for key in expected},
                relationship_review=None if relation_complete is None else {
                    "coverage": "complete" if relation_complete else "insufficient",
                    "summary": "Compare what the shopkeeper observes with the concluding reflection.",
                },
            )

        async def adopted(request):
            self.assertEqual(request.payload["action"]["proposal_id"], proposal_id)
            self.assertIn(proposed_line, plot_fixture_source(request, "outline/draft"))
            return scoped(request, ("intent",), covered=("intent",), relation_complete=False, resolution=True)

        async def cross_paragraph_quote(request):
            reply = scoped(request, relation, covered=relation, relation_complete=False)
            quote = quotes["intent"] + "\n\n" + proposed_line
            self.assertIn(quote, plot_fixture_source(request, "outline/draft"))
            reply["assessment"]["intent"]["evidence"] = quote
            reply["dependencies"] = [{"effect": "assessment:reflection", "requires": []},
                                     {"effect": "item_review:reflection", "requires": ["assessment:reflection"]}]
            return reply

        responses.append(cross_paragraph_quote)
        view = helper.apply_edit(view.revision, proposal_id, state_revision=view.state_revision, item_review=True)
        applied_text = view.text
        view = await helper.review_items(view.revision, view.state_revision, mode="current", proposal_id=proposal_id)
        first_attempt = view.review.item_review_results[-1]
        self.assertEqual({item.scope: item.coverage for item in first_attempt.items},
                         {"intent": "insufficient", "reflection": "complete"})
        self.assertEqual({item.scope: [(row.scope, row.satisfied, row.reason) for row in item.assessments]
                          for item in first_attempt.items},
                         {"intent": [], "reflection": [("reflection", True, "현재 본문을 확인했습니다.")]})
        self.assertEqual(view.text, applied_text)
        self.assertEqual(view.feedback.state, "failed")
        verified_reflection = next(item for item in view.review.scope_reviews if item.assessment.section == "reflection")
        responses.append(adopted)
        view = await helper.review_items(view.revision, view.state_revision, mode="current", proposal_id=proposal_id)
        self.assertEqual(view.text, applied_text)
        retry_items = view.review.item_review_results[-1].items
        self.assertEqual({item.scope: item.coverage for item in retry_items}, {"intent": "complete"})
        self.assertIn(verified_reflection, view.review.scope_reviews)
        quote_instruction = "substantive Markdown paragraph (including a paragraph in a list item)"
        self.assertIn(quote_instruction, plot_session_instructions())
        fresh = SimpleNamespace(provider_id="antigravity", supports_plot=True, supports_retained_plot=False,
                                plot_evidence="acp_same_turn", run_once=AsyncMock(
                                    return_value=SimpleNamespace(response={}, receipts=())))
        with patch.object(transport, "resolve_advisory_provider", return_value=fresh):
            for request, expected in ((whole_review_request, (True, True)), (guide_request, (False, False)),
                                      (calls[-1], (False, True))):
                await transport.run_plot_outline(
                    request, provider="antigravity", executable=Path("fixture-agy"), model="gemini-4-hydrogen",
                    effort="low", language=None, timeout_seconds=30,
                )
                flags = fresh.run_once.await_args.kwargs
                self.assertEqual((flags["whole_review"], flags["review_response_budget"]), expected)
                self.assertEqual(json.loads(flags["user_request"])["purpose"], request.phase)
                self.assertEqual(flags["output_schema"], request.output_schema)
                properties = flags["output_schema"]["properties"]
                if request.phase == "guide":
                    self.assertTrue({"author_scope", "dependencies"} <= properties.keys())
                else:
                    self.assertTrue({"author_scope", "dependencies"}.isdisjoint(properties))
                if expected == (False, True):
                    self.assertIn(quote_instruction, flags["instructions"])
        self.assertEqual(view.text.count(proposed_line), 1)
        self.assertEqual(view.working_context, context_before_review)
        first_result = view.review.item_review_results[-1].id
        self.assertTrue(view.item_review_source_current()[(first_result, "intent")])
        self.assertFalse(next(item for item in view.todos if item.id == todo.id).resolved)
        responses.append(guide())
        view = await helper.start_todo(view.revision, view.state_revision, other.id)

        async def relationship_only(request):
            self.assertEqual(request.payload["action"]["current_todo_id"], todo.id)
            self.assertEqual(request.payload["previous_review"]["current_todo_id"], other.id)
            self.assertEqual(request.output_schema["properties"]["scope_assessments"]["maxItems"], 0)
            return scoped(request, (), covered=(), relation_complete=True)

        responses.append(relationship_only)
        view = await helper.review_items(view.revision, view.state_revision, mode="changed", proposal_id=proposal_id)
        self.assertEqual(view.current_todo_id, other.id)
        self.assertEqual(view.review.item_review_results[-1].relationship.coverage, "complete")
        view = await helper.start_todo(view.revision, view.state_revision, todo.id)
        self.assertEqual(view.current_todo_id, todo.id)
        calls_before_edit = len(calls)
        edited = view.text.replace(quotes["intent"], quotes["intent"] + " Include the shopkeeper.")
        edited = edited.replace(quotes["experience"], quotes["experience"] + " It opens early.")
        edited = edited.replace(quotes["reflection"], quotes["reflection"] + " Listening uncovers a connection.")
        view = helper.edit(view.revision, edited, state_revision=view.state_revision)
        self.assertEqual(len(calls), calls_before_edit)
        self.assertFalse(view.item_review_source_current()[(first_result, "intent")])

        async def partial(request):
            # A completion claim needs a valid assessment for every applicable scope.
            return scoped(request, relation, covered=("intent",), relation_complete=True, resolution=True)

        before_partial = helper._frame()
        responses.append(partial)
        view = await helper.review_items(view.revision, view.state_revision, mode="current")
        self.assertEqual((view.current_todo_id, view.review.item_review_results[-1].completed_task), (todo.id, None))
        self.assertFalse(next(item for item in view.todos if item.id == todo.id).resolved)
        checked = {item.assessment.section: item.reviewed_revision for item in view.review.scope_reviews}
        self.assertGreater(checked["intent"], checked["reflection"])
        self.assertEqual(checked["experience"], initial_revisions["experience"])
        self.assertEqual(view.evaluated_sha256, whole_digest)

        async def completed_relation(request):
            return scoped(request, ("reflection",), covered=("reflection",), relation_complete=True, resolution=True)

        responses.append(completed_relation)
        view = await helper.review_items(view.revision, view.state_revision, mode="current")
        self.assertEqual((view.current_todo_id, view.review.item_review_results[-1].completed_task), (None, todo.task))
        self.assertTrue(next(item for item in view.todos if item.id == todo.id).resolved)
        self.assertEqual(view.evaluated_sha256, whole_digest)

        # Replay the same review with explicit WebKit participation.
        restore = OutlineRestore(None, None, before_partial, before_partial.history_group_id, (), ())
        bridge = DesktopOutline(lambda buffer, **_: OutlineHelp(buffer, provider, restore=restore))

        def dispatch(operation, **arguments):
            return bridge.dispatch({"operation": operation, "arguments": arguments})

        async def next_guide(request):
            self.assertEqual(request.phase, "guide")
            self.assertEqual(request.payload["action"]["kind"], "start")
            self.assertEqual(request.payload["action"]["todo_id"], other.id)
            self.assertEqual(request.payload["previous_review"]["current_todo_id"], other.id)
            self.assertIsNone(request.payload["author_input"])
            return guide(question="What does the shopkeeper do first?")

        async def settled_review():
            deadline = asyncio.get_running_loop().time() + 5
            while asyncio.get_running_loop().time() < deadline:
                finished = dispatch("view")
                if finished["pending"] is None:
                    self.assertIsNone(finished["error"], finished)
                    return finished
                await asyncio.sleep(0.01)
            self.fail("The opted-in item review did not settle.")

        def start_review(snapshot, retry_id=None):
            revisions = {key: snapshot["outline"][key] for key in ("revision", "state_revision")}
            review = (dispatch("review-items", **revisions, mode="current") if retry_id is None else
                      dispatch("retry-request", **revisions, retry_id=retry_id))
            self.assertEqual(review["pending"], "review-items")
            return review

        try:
            calls_before_open = len(calls)
            opened = dispatch("start", path="core_documents/global_outline.md", buffer=edited,
                              item_review=True, auto_continue=True)
            self.assertIsNone(opened["pending"])
            self.assertEqual(opened["outline"]["current_todo_id"], todo.id)
            self.assertEqual(len(calls), calls_before_open)
            responses.append(partial)
            initial_review = start_review(opened)
            incomplete = await settled_review()
            self.assertEqual(incomplete["settled_request"]["request_id"], initial_review["request_id"])
            self.assertEqual(incomplete["outline"]["current_todo_id"], todo.id)
            self.assertEqual(incomplete["outline"]["item_review"]["results"][-1]["relationship"]["coverage"], "insufficient")
            self.assertEqual(len(calls) - calls_before_open, 1)

            responses.extend((completed_relation, next_guide))
            retry, = incomplete["outline"]["retry_requests"]
            self.assertEqual((retry["operation"], retry["state"]), ("review-items", "failed"))
            review = start_review(incomplete, retry_id=retry["id"])
            finished = await settled_review()
            self.assertNotEqual(finished["settled_request"]["request_id"], review["request_id"])
            continued = finished["outline"]
            self.assertEqual(continued["current_todo_id"], other.id)
            self.assertEqual(continued["guidance"]["question"], "What does the shopkeeper do first?")
            self.assertEqual(continued["item_review"]["results"][-1]["current_todo_id"], todo.id)
            self.assertEqual(len(calls) - calls_before_open, 3)
        finally:
            bridge.close()

        started, release = asyncio.Event(), asyncio.Event()

        async def delayed(request):
            started.set()
            await release.wait()
            return scoped(request, ("experience",), covered=("experience",))

        responses.append(delayed)
        turn = asyncio.create_task(helper.review_items(view.revision, view.state_revision, mode="changed"))
        await asyncio.wait_for(started.wait(), timeout=5)
        during = helper.view()
        newer = edited.replace("It opens early.", "A quiet crowd gathers.")
        try:
            helper.edit(during.revision, newer, state_revision=during.state_revision)
            newer_state = helper.view()
            invalidations_before_stale = len(invalidations)
        finally:
            release.set()
        with self.assertRaises(OutlineStale):
            await turn
        view = helper.view()
        self.assertEqual(view.text, newer)
        self.assertEqual((view.todos, view.working_context, view.answers, view.proposed_edit, view.evaluated_sha256),
                         (newer_state.todos, newer_state.working_context, newer_state.answers,
                          newer_state.proposed_edit, newer_state.evaluated_sha256))
        self.assertGreater(len(invalidations), invalidations_before_stale)

        async def unchecked_task(request):
            return scoped(request, ("experience",), covered=("experience",), omit=True)

        usage = ResponseMetadata(input_tokens=221, output_tokens=6)
        recording = SimpleNamespace(record_id=None, response_metadata=usage, observe=Mock(), finish=Mock())
        responses.append(unchecked_task)
        with patch.object(helper, "_record_call", return_value=nullcontext(recording)):
            view = await helper.review_items(view.revision, view.state_revision, mode="changed")
        self.assertIs(recording.finish.call_args.kwargs["response"]["displayed_local_notice"], True)
        self.assertIsNone(view.review.item_review_results[-1].response_metadata)
        self.assertEqual(view.review.item_review_results[-1].items[0].coverage, "insufficient")
        self.assertEqual(view.item_review_scopes()[0], ("experience",))

        async def revisit_changed(request):
            return scoped(request, ("experience",), covered=("experience",))

        admit = helper._admit_guide_result

        def admit_with_notice(*args):
            reply, held, proposal, failures = admit(*args)
            return reply, held | {"assessment:reflection"}, proposal, failures

        responses.append(revisit_changed)
        with (patch.object(helper, "_record_call", return_value=nullcontext(recording)),
              patch.object(helper, "_admit_guide_result", side_effect=admit_with_notice)):
            view = await helper.review_items(view.revision, view.state_revision, mode="changed")
        recorded = recording.finish.call_args.kwargs["response"]
        self.assertIs(recorded["displayed_local_notice"], False)
        self.assertIn("항목 판정", recorded["displayed"]["message"])
        self.assertEqual(view.review.item_review_results[-1].response_metadata, usage)
        experience = next(item for item in view.review.scope_reviews if item.assessment.section == "experience")
        self.assertFalse(experience.assessment.satisfied)
        self.assertGreater(experience.reviewed_revision, checked["experience"])
        self.assertEqual(view.evaluated_sha256, whole_digest)
        items = view.review.item_review_results
        frame = helper._frame()
        encoded = encode_checkpoint(frame)
        checkpoint = decode_checkpoint(encoded)
        self.assertEqual(checkpoint.review.item_review_results, items)
        self.assertEqual(checkpoint.review.item_review_results[-1].response_metadata, usage)
        legacy_row = encoded["review"]["item_review_results"][-1]["items"][0]
        del legacy_row["assessments"]
        legacy_item, = decode_checkpoint(encoded).review.item_review_results[-1].items
        self.assertEqual((legacy_item.summary, legacy_item.assessments), (legacy_row["summary"], ()))
        saved_review = encode_saved_review(frame, saved_outline_sha256=frame.draft_sha256)
        self.assertIsNotNone(saved_review)
        self.assertNotIn(b"response_metadata", saved_review)
        helper.discard(view.revision)

        genre = "work/f:main_genre"
        note = "# 전체 개요\n\n- 기본 조합: 소설\n- 개요 형식: 구조화 1\n\n## 작품 기본 정보\n\n별도 메모.\n\n- 주 장르: 판타지\n"
        mixed_edit = note.replace("별도 메모.", "기록의 의도.").replace("판타지", "모험 소설")
        mixed = OutlineHelp(note, provider)
        mixed.enable_item_review()
        mixed_view = mixed.open_preview(mixed.view().revision)
        mixed_view = mixed.edit(mixed_view.revision, mixed_edit, state_revision=mixed_view.state_revision)
        self.assertEqual(mixed_view.item_review_scopes()[0], ("work",))
        mixed.discard(mixed_view.revision)
        source = ("# 전체 개요\n\n- 기본 조합: 소설\n- 개요 형식: 구조화 1\n\n"
                  "## 작품 기본 정보\n\n- 주 장르: 판타지\n\n## 주요 인물\n\n" +
                  "".join(f"### 동료 {index}\n\n- 이름: 인물{index}\n- 역할: 고향을 지킨다.\n- 목표: 마을 기록을 보존한다.\n\n"
                          for index in range(180)))
        structured = OutlineHelp(source, provider)
        structured.enable_item_review()
        view = structured.open_preview(structured.view().revision)
        self.assertGreater(sum(target.kind == "field" and target.has_content for target in view.structure.targets), 334)
        view = structured.edit(view.revision, view.text.replace("판타지", "모험 소설"), state_revision=view.state_revision)

        async def checked_genre(request):
            self.assertEqual(request.payload["action"]["required_scopes"], (genre,))
            self.assertEqual(request.output_schema["$defs"]["scopeExcessField"]["enum"], [genre])
            return guide({genre: judgment("모험 소설")}, item_reviews={
                genre: {"coverage": "complete", "summary": "장르와 범위 근거를 확인했습니다."},
            }, relationship_review=None, new_todos=[{
                "issue_key": "scope_excess.genre", "scope": genre, "related_sections": [genre],
                "task": "정확한 장르 표기의 길이를 검토합니다.", "importance": "required",
                "reason": {"purpose_and_range": "장르를 표시한다.", "why": "부수 수식어가 있다.",
                           "later_document": "작품 기획", "condensed_version": "모험"},
                "evidence": ["모험 소설"],
            }])

        responses.append(checked_genre)
        view = await structured.review_items(view.revision, view.state_revision, mode="changed")
        self.assertTrue(any(item.scope_excess and item.scope == genre for item in view.todos))
        self.assertEqual(view.review.item_review_results[-1].items[0].coverage, "complete")
        without_member = view.text.replace("### 동료 0\n\n- 이름: 인물0\n- 역할: 고향을 지킨다.\n- 목표: 마을 기록을 보존한다.\n\n", "", 1)
        changed_source = without_member.replace("모험 소설", "모험 이야기")
        view = structured.edit(view.revision, changed_source, state_revision=view.state_revision)
        group = "characters/r:character:"
        unrelated = "intent/f:theme"
        prior_unrelated = tuple(todo for todo in view.todos if todo.scope == unrelated)

        async def large_group(request):
            action = request.payload["action"]
            self.assertEqual(set(action["required_scopes"]), {group, genre})
            self.assertGreater(len(action["assessment_scopes"][group]), 334)
            from story_writing_agents.structured_output_validation import diagnose_value

            wire_defs = request.output_schema["$defs"]
            for field in ("itemScopeKey", "assessmentScope", "itemEvidenceKey", "scopeExcessField"):
                self.assertTrue(diagnose_value(unrelated, wire_defs[field]))
                self.assertFalse(diagnose_value(genre, wire_defs[field]))
            return guide(item_reviews={
                group: {"coverage": "complete", "summary": "모든 구성원을 검토했다고 주장합니다."},
                genre: {"coverage": "complete", "summary": "현재 장르를 검토했습니다."},
            }, scope_assessments=[
                dict(judgment("모험 이야기"), section=genre, related_evidence=[]),
            ], relationship_review=None)

        responses.append(large_group)
        view = await structured.review_items(view.revision, view.state_revision, mode="changed")
        self.assertEqual({item.scope: item.coverage for item in view.review.item_review_results[-1].items},
                         {group: "insufficient", genre: "complete"})
        self.assertNotIn(unrelated, {item.assessment.section for item in view.review.scope_reviews})
        self.assertEqual(tuple(todo for todo in view.todos if todo.scope == unrelated), prior_unrelated)
        self.assertEqual(view.item_review_scopes()[0], (group,))
        structured.discard(view.revision)

        from story_writing_agents.writing_outline._applied_review import AppliedSource, accepted_applied_effect
        from story_writing_agents.writing_outline._references import OutlineProviderResult

        unchanged = "The boat stays tied. The crew waits. The boat stays tied."
        joined = AppliedSource("intent", "A bell sounds at sunrise. " + unchanged,
                               "A bell sounds at midnight. " + unchanged)
        self.assertIsNone(accepted_applied_effect(joined, view.structure, {
            "assessment": "effect", "reason": "The repeated ending is not evidence of the edit.",
            "before_quote": None, "after_quote": "The boat stays tied.", "connections": [],
        }, None))

        async def applied_effect(request):
            action = request.payload["action"]
            self.assertEqual((request.phase, action["kind"], tuple(action["scopes"])),
                             ("applied-review", "review_applied", ("intent",)))
            self.assertEqual(set(action["task_scopes"]), set(relation))
            self.assertIsNone(request.payload["author_input"])
            self.assertIn(proposed_line, plot_fixture_source(request, "outline/draft"))
            return OutlineProviderResult({"effects": {"intent": {
                "assessment": "effect", "reason": "The purpose identifies an observed person.",
                "before_quote": None, "after_quote": submitted_quote,
                "connections": [{"scope": "reflection", "quote": connection_quote,
                                 "reason": "The observed person connects to this reflection."}],
            }}, "task_check": {"reason": "The first scope has a new statement.",
                               "quotes": [{"scope": "intent", "quote": proposed_line}]}})

        async def check_remaining_connection(request):
            action = request.payload["action"]
            self.assertEqual((action["effect_scopes"], action["pending_connections"]),
                             ((), {"intent": ("reflection",)}))
            return OutlineProviderResult({"effects": {}, "task_check": None, "pending_connections": {
                "intent": {"reflection": {"quote": quotes["reflection"], "reason": "The reflection is present."}},
            }})

        for submitted_quote, connection_quote in (
            (proposed_line, quotes["reflection"]),
            (proposed_line, "A relationship quote that is absent from the reflection."),
            ("An alternative that was never applied.", quotes["reflection"]),
        ):
            focused = OutlineHelp(text, provider)
            focused.enable_item_review()
            focused.enable_applied_review()
            focused.enable_request_retries()
            initial = focused.open_preview(focused.view().revision)
            responses.append(guide({key: judgment(quote) for key, quote in quotes.items()}, new_todos=[{
                "issue_key": "connect.intent.reflection", "scope": "overall", "related_sections": list(relation),
                "importance": "required", "task": "Connect the purpose and reflection.",
                "reason": "The whole relationship needs evidence.", "evidence": evidence,
            }]))
            initial = await focused.reevaluate(initial.revision, initial.state_revision)
            current = next(item for item in initial.todos if item.issue_key == "connect.intent.reflection")
            responses.append(guide(proposal={"operation": "append", "section": "intent", "detail": None,
                                                "replacement": proposed_line, "reason": "Identify the observed person."}))
            proposed = await focused.start_todo(initial.revision, initial.state_revision, current.id)
            proposal_id = proposed.proposed_edit.id
            applied = focused.apply_edit(proposed.revision, proposal_id, state_revision=proposed.state_revision,
                                         item_review=True, focused_review=True)
            responses.append(applied_effect)
            reviewed = await focused.review_applied_edit(applied.revision, applied.state_revision, proposal_id)
            result, = reviewed.applied_reviews
            self.assertEqual((result.proposal_id, result.work_key), (proposal_id, applied.work_key))
            application, = result.applications
            self.assertEqual((application.proposal_id, application.draft_sha256, application.changes),
                             (proposal_id, applied.draft_sha256, ("intent",)))
            self.assertEqual(reviewed.text, applied.text)
            self.assertFalse(next(item for item in reviewed.todos if item.id == current.id).resolved)
            self.assertIsNone(result.completed_todo_id)
            self.assertEqual(reviewed.evaluated_sha256, initial.evaluated_sha256)
            self.assertEqual(reviewed.review.item_review_results, ())
            if submitted_quote == proposed_line:
                finding, = result.findings
                self.assertEqual((finding.scope, finding.after_quote), ("intent", proposed_line))
                if connection_quote == quotes["reflection"]:
                    self.assertEqual(tuple(connection.scope for connection in finding.connections), ("reflection",))
                else:
                    self.assertEqual(finding.connections, ())
                    self.assertEqual(tuple(link.scope for link in finding.pending_connections), ("reflection",))
                    self.assertEqual(result.status, "partial")
                    self._assert_focused_review_retry_history(focused._frame(), result, quotes)
                    retry, = (row for row in focused.retry_requests() if row["operation"] == "review-applied-edit")
                    responses.append(check_remaining_connection)
                    reviewed = await focused.retry_request(reviewed.revision, reviewed.state_revision, retry["id"])
                    retried, = reviewed.applied_reviews
                    self.assertEqual((retried.id, retried.status, retried.applications), (result.id, "complete", result.applications))
                    self.assertNotEqual(retried.attempt_id, result.attempt_id)
                    kept, = retried.findings
                    self.assertEqual((kept.after_quote, kept.pending_connections), (finding.after_quote, ()))
                    self.assertEqual([(link.scope, link.quote) for link in kept.connections],
                                     [("reflection", quotes["reflection"])])
                    self.assertFalse(any(row["operation"] == "review-applied-edit" for row in focused.retry_requests()))
                    result = retried
            else:
                self.assertEqual(result.findings, ())
                self.assertEqual(result.unresolved, ("intent",))
            self.assertEqual(decode_checkpoint(encode_checkpoint(focused._frame())).applied_reviews, (result,))
            focused.discard(reviewed.revision)

    def _assert_focused_review_retry_history(self, frame, result, quotes) -> None:
        from contextlib import closing
        from story_writing_agents.agents import PLOT_ARCHITECT
        from story_writing_agents.writing_desktop_outline import DesktopOutline
        from story_writing_agents.writing_history import HistoryDetail, HistoryEntry, OutlineHistoryRecords
        from story_writing_agents.writing_outline import (
            OutlineHelp, OutlineHistoryRef, OutlineHistoryRequest, OutlineRestore,
            decode_checkpoint, encode_checkpoint, inspect_outline,
        )
        from story_writing_agents.writing_outline._applied_review import AppliedConnection, assess_reverted_scope
        from story_writing_agents.writing_outline._review import OutlineTodoDecision
        from story_writing_agents.writing_outline_session_state import _project_history

        first_id, retry_id = "1" * 32, "2" * 32
        original = AppliedConnection("experience", quotes["experience"], "Observed event.", first_id)
        new = AppliedConnection("reflection", quotes["reflection"], "Confirmed consequence.", retry_id)
        finding, = result.findings
        first_finding = replace(finding, record_id=first_id, connections=(original,))
        full_finding = replace(first_finding, connections=(original, new), pending_connections=())
        first = replace(result, record_id=first_id, attempt_id="3" * 32, findings=(first_finding,))
        retry = replace(result, status="complete", record_id=retry_id, attempt_id="4" * 32,
                        findings=(full_finding,), reason=None)

        def recorded(row, sequence, *, decision_keys=()):
            entry = HistoryEntry(
                row.record_id, sequence, None, PLOT_ARCHITECT, "outline_applied-review",
                "Focused outline review", frame.history_group_id, None, None, None, None,
                "completed", True, True,
            )
            action = {"kind": "review_applied", "review_id": row.id, "proposal_id": row.proposal_id,
                      "work_key": row.work_key, "attempt_id": row.attempt_id,
                      "draft_revision": row.draft_revision, "draft_sha256": row.draft_sha256}
            applications = json.loads(json.dumps([application.lineage() for application in row.applications]))
            action["applications"] = applications
            action["reverted_scopes"] = list(row.reverted_scopes)
            if row.reverted_scopes:
                action["current_check_scopes"] = list(row.reverted_scopes)
                action["current_check_decision_keys"] = {scope: list(decision_keys) for scope in row.reverted_scopes}
            response = json.loads(json.dumps(dataclasses.asdict(row)))
            response["applications"] = applications
            return HistoryDetail(entry, {"purpose": "applied-review", "action": action},
                                 {"outline_applied_review": response}, ())

        refs = tuple(OutlineHistoryRef(row.record_id, None, True, False, row.work_key,
                                       execution_kind="applied-review") for row in (first, retry))
        request = OutlineHistoryRequest(frame.work_id, frame.history_group_id, frame.draft_revision, refs, ())
        initial_record, retry_record = recorded(first, 1), recorded(retry, 2)
        records = OutlineHistoryRecords((initial_record, retry_record), ())
        restored = _project_history(request, records, request.record_ids)
        self.assertEqual((restored.state, restored.missing), ("ready", frozenset()))
        first_card, retry_card = (detail.response["outline_applied_review"] for detail in restored.records)
        self.assertEqual(first_card["findings"][0]["connections"], [dataclasses.asdict(original)])
        self.assertEqual(first_card["connection_updates"], [])
        self.assertEqual(retry_card["findings"], [])
        self.assertEqual(retry_card["connection_updates"],
                         [{"scope": finding.scope, "connections": [dataclasses.asdict(new)]}])

        original_text = inspect_outline(frame.original_utf8.decode("utf-8"))
        verdict = assess_reverted_scope(original_text, frame.review, ("intent",), {
            "assessment": "no_material_change", "reason": "The original intention was restored.",
            "evidence": {"scope": "intent", "quote": quotes["intent"]},
        })
        self.assertEqual((verdict.assessment, verdict.scope, verdict.quote),
                         ("no_material_change", "intent", quotes["intent"]))
        applied_source, = retry.applications[-1].change_sources
        reverted_edit = replace(retry.applications[-1], proposal_id="5" * 32,
                                draft_revision=retry.draft_revision + 1, draft_sha256=frame.original_sha256,
                                change_sources=(replace(applied_source, before=applied_source.after,
                                                        after=applied_source.before),))
        reverted = replace(retry, proposal_id=reverted_edit.proposal_id, draft_revision=reverted_edit.draft_revision,
                           draft_sha256=reverted_edit.draft_sha256, reverted_scopes=("intent",),
                           findings=(), unresolved=(), reverted_assessment=verdict,
                           change_sources=(replace(applied_source, after=applied_source.before),),
                           applications=(*retry.applications, reverted_edit))
        selection = replace(request, draft_revision=reverted.draft_revision, refs=(refs[-1],))
        restored = _project_history(selection, OutlineHistoryRecords((recorded(reverted, 2),), ()), selection.record_ids)
        card = restored.records[0].response["outline_applied_review"]
        self.assertEqual((card["findings"], card["reverted_assessment"]), ([], dataclasses.asdict(verdict)))
        false_completion = recorded(replace(reverted, completed_todo_id="unqualified"), 2)
        withheld = _project_history(selection, OutlineHistoryRecords((false_completion,), ()), selection.record_ids)
        self.assertEqual((withheld.state, withheld.records, withheld.missing), ("partial", (), frozenset((retry_id,))))

        todo = next(item for item in frame.review.todos if item.issue_key == "connect.intent.reflection")
        reason = "Leave the connection open until the observed person is identified."
        review = replace(frame.review, todos=(replace(todo, author_decision=OutlineTodoDecision("deferred", reason)),))
        decision_key = f"todo:{todo.id}"
        evidence = {"scope": "intent", "quote": reason, "decision_key": decision_key}
        impact = assess_reverted_scope(original_text, review, ("intent",), {
            "assessment": "decision_impact", "reason": "The current decision defers the connection.", "evidence": evidence,
        })
        self.assertEqual((impact.assessment, impact.quote, impact.decision_key), ("decision_impact", reason, decision_key))
        decision = replace(reverted, reverted_assessment=impact)
        projected = _project_history(selection, OutlineHistoryRecords(
            (recorded(decision, 2, decision_keys=(decision_key,)),), (),
        ), selection.record_ids)
        card = projected.records[0].response["outline_applied_review"]
        self.assertEqual((card["findings"], card["reverted_assessment"]), ([], dataclasses.asdict(impact)))
        forged = replace(decision, reverted_assessment=replace(impact, decision_key="todo:unoffered"))
        withheld = _project_history(selection, OutlineHistoryRecords(
            (recorded(forged, 2, decision_keys=(decision_key,)),), (),
        ), selection.record_ids)
        self.assertEqual((withheld.state, withheld.records, withheld.missing), ("partial", (), frozenset((retry_id,))))

        prior_proposal = next(row for row in frame.proposal_history if row.id == result.proposal_id)
        revert_proposal = replace(prior_proposal, edit=replace(prior_proposal.edit, id=reverted_edit.proposal_id))
        mismatched = replace(impact, decision_key="idea:" + "a" * 32)

        async def no_provider(_request, **_options):
            self.fail("Restoring an already accepted review must not invoke Plot.")

        for checkpoint_verdict in (impact, mismatched):
            checkpoint = replace(frame, draft_utf8=frame.original_utf8, draft_revision=reverted.draft_revision,
                                 history_refs=selection.refs, review=review, retries=(),
                                 proposal_history=(*frame.proposal_history, revert_proposal),
                                 applied_reviews=(replace(decision, reverted_assessment=checkpoint_verdict),))
            persisted = decode_checkpoint(encode_checkpoint(checkpoint))
            restored = OutlineRestore(frame.original_sha256, None, persisted, frame.history_group_id,
                                      projected.turns, (), history_state=projected.state,
                                      history_missing_records=projected.missing)
            with closing(DesktopOutline(lambda buffer, **_: OutlineHelp(buffer, no_provider, restore=restored))) as bridge:
                opened = bridge.dispatch({"operation": "start", "arguments": {
                    "path": "core_documents/global_outline.md", "buffer": frame.original_utf8.decode("utf-8"),
                    "separate_review": True,
                }})
                card, = opened["applied_review"]["results"]
                self.assertIsNone(opened["pending"])
                if checkpoint_verdict == impact or card["reverted_assessment"] is not None:
                    self.assertEqual((card["status"], card["reverted_assessment"]), ("complete", dataclasses.asdict(impact)))
                else:
                    self.assertNotEqual(card["status"], "complete")

    async def _exercise_plot_creative_work(self, provider, responses, guide, judgment, calls) -> None:
        import asyncio
        from story_writing_agents.advisory_native_read import (
            CodexNativeReviewSchemaError, NativeReadInvocation, NativeReadRequest, NativeVirtualSnapshot,
        )
        from story_writing_agents.writing_artifacts import ArtifactLineRange, MAX_REFERENCE_TOTAL_BYTES, MAX_REFERENCE_UTF8_BYTES
        from story_writing_agents.writing_outline import (
            OutlineError, OutlineHelp, OutlineHistoryRef, OutlineRestore, OutlineRestoredTurn, OutlineStale,
            OutlineUnavailable, decode_checkpoint, encode_checkpoint,
        )
        from story_writing_agents.writing_outline._references import OutlineDeliveredRange, OutlineProviderResult

        original = ("# 전체 개요\n\n- 기본 조합: 에세이\n\n"
                    "## 주제 및 기획 의도\n\nListen carefully.\n\n"
                    "## 경험 또는 관찰\n\nThe bakery opens.\n\n"
                    "## 성찰\n\nThe neighborhood changes.\n")
        assessment = {key: judgment(quote) for key, quote in (
            ("intent", "Listen carefully."), ("experience", "The bakery opens."),
            ("reflection", "The neighborhood changes."),
        )}
        unopened = OutlineHelp(original, provider)
        self.assertTrue(unopened.view().needs_initial_evaluation)
        view = unopened.open_preview(unopened.view().revision)
        changed = original.replace("The bakery opens.", "The bakery opens early.")
        unopened.edit(view.revision, changed)
        checkpoint = decode_checkpoint(encode_checkpoint(unopened._frame()))
        self.assertIs(checkpoint.initial_evaluation_started, False)
        self.assertTrue(checkpoint.review.evaluation_needs_refresh)
        before = len(calls)
        unopened.close()
        restored = OutlineRestore(None, None, checkpoint, checkpoint.history_group_id, (), ())
        unopened = OutlineHelp(changed, provider, restore=restored)
        self.assertTrue(unopened.view().restored_work)
        self.assertTrue(unopened.view().needs_initial_evaluation)
        self.assertEqual((unopened.view().text, len(calls)), (changed, before))
        unopened.discard(unopened.view().revision)
        legacy_checkpoint = encode_checkpoint(checkpoint)
        del legacy_checkpoint["initial_evaluation_started"]
        legacy = decode_checkpoint(legacy_checkpoint)
        self.assertIsNone(legacy.initial_evaluation_started)
        reopened = OutlineHelp(changed, provider, restore=replace(restored, checkpoint=legacy))
        self.assertTrue(reopened.view().needs_initial_evaluation)
        reopened.discard(reopened.view().revision)

        def task(key, scope, work_type, importance, related, prerequisites=()):
            return {"issue_key": key, "scope": scope, "work_type": work_type, "importance": importance,
                    "related_sections": related, "prerequisite_issue_keys": list(prerequisites),
                    "task": key, "reason": f"Develop {key}.", "evidence": assessment[scope]["evidence"]}

        routing = OutlineHelp(original, provider)
        view = routing.open_preview(routing.view().revision)
        reevaluate = "Please reevaluate the whole outline now."
        completion = "Check whether the whole outline is complete."

        def evaluation_request(kind, evidence):
            return {"kind": kind, "author_evidence": evidence}

        async def reject_quality(help_, axis, defect):
            async def answer(request):
                dispositions = {key: {"disposition": "continuing", "reason": "Retain the work.", "evidence": None}
                                for key in request.output_schema["properties"]["todo_dispositions"]["properties"]}
                if defect in ("required", "improvement"):
                    new_todo = task("quality.connections.reflection", "reflection", "writing", defect, ["reflection"])
                else:
                    new_todo = task("check-intent", "intent", "writing", "improvement", ["intent"])
                reply = guide(assessment, todo_dispositions=dispositions, new_todos=[new_todo])
                result = plot_fixture_result(request, reply)
                quality = result.response["evaluation"]["quality_review"]
                if defect == "missing":
                    del quality[axis]
                    if axis == "core_connections":
                        raise CodexNativeReviewSchemaError(result.response)
                elif defect == "forged":
                    quality[axis]["anchors"][0]["quote"] = "An invented quote."
                elif defect == "generic":
                    quality[axis].update(conclusion="양호", anchors=[])
                elif defect in ("required", "improvement"):
                    quality[axis]["work_refs"] = [f"issue:{new_todo['issue_key']}"]
                elif defect == "closed":
                    quality[axis].update(status="improvement", work_refs=[f"todo:{todo.id}"])
                return result

            prior = help_.view()
            responses.append(answer)
            with self.assertRaises((OutlineError, OutlineUnavailable)):
                await help_.reevaluate(prior.revision, prior.state_revision)
            rejected = help_.view()
            self.assertEqual((rejected.text, rejected.review.evaluation, rejected.todos, rejected.review.scope_reviews),
                             (prior.text, prior.review.evaluation, prior.todos, prior.review.scope_reviews))
            self.assertIn("필드별 역할" if axis == "field_roles" else "핵심 연결", rejected.notice)
            self.assertIn("재평가", rejected.notice)

        quality_help = OutlineHelp(original, provider)
        quality_help.open_preview(quality_help.view().revision)
        await reject_quality(quality_help, "field_roles", "missing")
        self.assertEqual(quality_help.view().evaluation_state, "insufficient")
        async def shared_quality(request):
            issue = "polish-reflection"
            result = plot_fixture_result(request, guide(assessment, todo_dispositions={}, new_todos=[
                task(issue, "reflection", "writing", "improvement", ["reflection"]),
            ]))
            quality = result.response["evaluation"]["quality_review"]
            for axis in quality.values():
                axis.update(status="improvement", work_refs=[f"issue:{issue}"],
                            anchors=[{"section": "reflection", "quote": "The neighborhood changes."}])
            return result

        responses.append(shared_quality)
        current = quality_help.view()
        current = await quality_help.reevaluate(current.revision, current.state_revision)
        self.assertEqual((current.evaluation_state, current.required_remaining, current.improvement_remaining),
                         ("current", 0, 1))
        self.assertEqual(current.status, "required_met")
        todo, = current.todos
        current = quality_help.decide_todo(current.revision, current.state_revision, todo.id, "defer", "Keep the ending.")
        self.assertEqual((current.improvement_remaining, current.deferred_remaining), (1, 1))
        responses.append(guide(scope_assessments=[dict(assessment["reflection"], section="reflection", related_evidence=[])]))
        await quality_help.guide(current.revision, focus="reflection", state_revision=current.state_revision)
        frame = quality_help._frame()
        encoded = encode_checkpoint(frame)
        del encoded["review"]["evaluation"]["quality_observation"]
        legacy = decode_checkpoint(encoded)
        quality_help.close()
        prior_calls = len(calls)
        restored = OutlineRestore(None, None, legacy, legacy.history_group_id, (), ())
        quality_help = OutlineHelp(original, provider, restore=restored)
        current = quality_help.view()
        self.assertEqual((len(calls), current.evaluation_state, current.todos), (prior_calls, "current", legacy.review.todos))
        self.assertEqual(current.review.scope_reviews, legacy.review.scope_reviews)
        detail = current.review.evaluation.detail_observation
        self.assertIn("이전 평가에는 필드별 역할과 핵심 연결의 상세가 기록되어 있지 않습니다.", detail)
        self.assertIn("재평가", detail)
        responses.append(guide(evaluation_request=evaluation_request("confirm_completion", completion)))
        current = await quality_help.discuss(current.revision, current.state_revision, completion)
        self.assertEqual([str(call.phase) for call in calls[prior_calls:]], ["guide"])
        self.assertEqual(current.review.evaluation, legacy.review.evaluation)
        for axis, defect in (("core_connections", "missing"), ("field_roles", "forged"),
                             ("core_connections", "generic"), ("core_connections", "required"),
                             ("core_connections", "improvement")):
            await reject_quality(quality_help, axis, defect)
        responses.append(guide(assessment))
        current = quality_help.view()
        current = await quality_help.reevaluate(current.revision, current.state_revision)
        updated_todo, = current.todos
        self.assertEqual((current.evaluation_state, updated_todo.id, updated_todo.author_decision),
                         ("current", todo.id, legacy.review.todos[0].author_decision))
        self.assertRegex(current.review.evaluation.detail_observation, r"필드별 역할[^\n]*\n[^\n]+\n근거: .+“.+”")
        self.assertRegex(current.review.evaluation.detail_observation, r"핵심 연결[^\n]*\n[^\n]+\n근거: .+“.+”")
        current = quality_help.decide_todo(current.revision, current.state_revision, todo.id, "completed", "The detail is present.")
        await reject_quality(quality_help, "core_connections", "closed")
        self.assertEqual(next(item for item in quality_help.view().todos if item.id == todo.id).status.value, "completed")
        quality_help.discard(current.revision)

        async def author_route(text, kind, expected_phases, *replies, evidence=None, **local):
            before = len(calls)
            quote = evidence if evidence is not None else text if kind != "none" else ""
            responses.append(guide(evaluation_request=evaluation_request(kind, quote), **local))
            responses.extend(replies)
            current = routing.view()
            await routing.discuss(current.revision, current.state_revision, text)
            self.assertEqual([str(call.phase) for call in calls[before:]], expected_phases)
            if expected_phases[-1] == "review":
                self.assertIsNone(calls[-1].payload["author_input"])
                self.assertEqual(calls[-1].payload["action"], {"kind": kind, "source": "author"})
                self.assertNotIn("evaluation_request", calls[-1].output_schema["properties"])
            return routing.view()

        long_turn = "Context from the earlier walk " * 80 + reevaluate.rstrip(".")
        view = await author_route(long_turn, "reevaluate", ["guide", "review"], guide(assessment,
                                  recommendation={"target_key": "issue:unavailable", "reason": "An unavailable task."}),
                                  evidence=reevaluate.rstrip("."))
        self.assertEqual((view.text, view.evaluation_state), (original, "current"))
        self.assertIsNone(view.recommended_todo_id)
        self.assertIsNone(view.recommendation_reason)
        before_attempt = view.evaluation_attempt
        view = await author_route(completion, "confirm_completion", ["guide"])
        self.assertEqual(view.evaluation_attempt, before_attempt)
        self.assertTrue(view.complete)
        self.assertIn("현재 전체 개요 평가", view.notice)
        edited = original + "\nA second observation.\n"
        routing.edit(view.revision, edited)
        view = await author_route(None, "none", ["guide"], review_recommendation="Consider a whole review.")
        self.assertEqual(view.evaluation_state, "stale")
        view = await author_route("Should we review it someday?", "none", ["guide"], review_recommendation="Consider a whole review.")
        self.assertEqual(view.evaluation_state, "stale")
        for answer in ("Do not reevaluate the whole outline.", "If we reevaluate the whole outline, what would change?"):
            view = await author_route(answer, "none", ["guide"])
            self.assertEqual(view.evaluation_state, "stale")
        before = len(calls)
        for topic, kind, evidence in ((None, "reevaluate", reevaluate),
                                      ("Consider a future review.", "reevaluate", reevaluate),
                                      (reevaluate, "none", reevaluate), (reevaluate, "reevaluate", "")):
            responses.append(guide(evaluation_request=evaluation_request(kind, evidence)))
            view = routing.view()
            with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
                await routing.discuss(view.revision, view.state_revision, topic)
        self.assertEqual([str(call.phase) for call in calls[before:]], ["guide"] * 4)
        self.assertEqual(routing.view().evaluation_state, "stale")

        view = await author_route(completion, "confirm_completion", ["guide", "review"], guide(assessment, new_todos=[
            task("creative-choice", "experience", "decision", "required", ["experience"]),
        ]))
        self.assertEqual((view.text, view.evaluation_state, view.required_remaining), (edited, "current", 1))
        choice, = view.todos
        latest = edited + "A last observation.\n"
        routing.edit(view.revision, latest)
        decision = {choice.id: {"disposition": "resolved", "reason": "The author chose the baker.", "evidence": "The bakery opens."}}
        view = await author_route("Is the observation clear? I chose the baker. " + reevaluate, "reevaluate", ["guide", "review"],
                                  guide(assessment, todo_dispositions=decision), evidence=reevaluate,
                                  focus="experience", todo_dispositions=decision)
        self.assertEqual((view.text, view.evaluation_state, view.required_remaining), (latest, "current", 0))
        started, released = asyncio.Event(), asyncio.Event()

        async def delayed_request(_request):
            started.set()
            await released.wait()
            return guide(evaluation_request=evaluation_request("reevaluate", reevaluate))

        before = len(calls)
        responses.append(delayed_request)
        pending = asyncio.create_task(routing.discuss(view.revision, view.state_revision, reevaluate))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            routing.edit(routing.view().revision, latest + "An independent change.\n")
        finally:
            released.set()
            with self.assertRaises(OutlineStale):
                await asyncio.wait_for(pending, timeout=5)
        self.assertEqual([str(call.phase) for call in calls[before:]], ["guide"])
        self.assertEqual(routing.view().text, latest + "An independent change.\n")
        routing.discard(routing.view().revision)

        proposal = {"operation": "append", "section": "reflection", "detail": None,
                    "replacement": "The bakery gave the neighborhood a meeting place.", "reason": "Develop the reflection."}
        independent_task = task("clarify-opening", "experience", "writing", "improvement", ["experience"])
        adopted_title = "제목은 “아마 내일?”로 확정한다."
        for declare_proposal in (True, False):
            separate = OutlineHelp(original, provider)
            separate.open_preview(separate.view().revision)
            dependencies = [{"effect": "new_todo:0", "requires": []}, {"effect": "idea:1", "requires": []}]
            if declare_proposal:
                dependencies.append({"effect": "proposal", "requires": []})
            responses.append(guide(
                new_todos=[independent_task], proposal=proposal, dependencies=dependencies,
                context_updates={"intent": None, "existing_ideas": {}, "open_questions": [], "next_direction": None,
                                 "ideas": [
                                     {"idea_id": None, "text": "Change the theme.", "status": "confirmed",
                                      "reason": "Plot inferred agreement.", "author_evidence": "A fabricated decision."},
                                     {"idea_id": None, "text": "아마 내일?", "status": "confirmed",
                                      "reason": "Author chose this title.", "author_evidence": adopted_title},
                                 ]},
            ))
            count = len(calls)
            view = await separate.guide(separate.view().revision, adopted_title + " 제과점 이야기도 해 보자.")
            self.assertEqual([str(call.phase) for call in calls[count:]], ["guide"])
            idea, = view.working_context.ideas
            self.assertEqual((idea.status, idea.text, idea.author_evidence), ("confirmed", "아마 내일?", adopted_title))
            self.assertEqual([row.task for row in view.todos], [independent_task["task"]])
            self.assertEqual(view.text, original)
            if declare_proposal:
                self.assertIn(proposal["replacement"], separate.preview_edit(view.revision, view.state_revision, view.proposed_edit.id))
            else:
                self.assertIsNone(view.proposed_edit)
            separate.discard(view.revision)

        for dependencies in ([], [{"effect": "proposal", "requires": []}]):
            separate = OutlineHelp(original, provider)
            before = separate.open_preview(separate.view().revision)
            responses.append(guide(proposal=proposal, dependencies=dependencies, scope_assessments=[
                dict(judgment("The baker closes the shop."), section="experience", related_evidence=[]),
            ]))
            count = len(calls)
            view = await separate.guide(before.revision, "Compare the observation and reflection.")
            self.assertEqual([str(call.phase) for call in calls[count:]], ["guide"])
            self.assertEqual((view.text, view.review.scope_reviews), (before.text, before.review.scope_reviews))
            self.assertIn("항목 판정", view.notice)
            if dependencies:
                self.assertIn(proposal["replacement"], separate.preview_edit(view.revision, view.state_revision, view.proposed_edit.id))
            else:
                self.assertIsNone(view.proposed_edit)
                self.assertIn("작성안", view.notice)
            separate.discard(view.revision)

        switching = OutlineHelp(original, provider)
        view = switching.open_preview(switching.view().revision)
        responses.append(guide(assessment, new_todos=[
            task("first-work", "experience", "writing", "required", ["experience"]),
            task("second-work", "experience", "writing", "improvement", ["experience"]),
            task("purpose-work", "intent", "writing", "required", ["intent"]),
        ], recommendation={"target_key": "issue:purpose-work", "reason": "Resolve the purpose before the observations."}))
        await switching.reevaluate(view.revision, view.state_revision)
        first_work, second_work, purpose_work = switching.view().todos
        self.assertEqual((switching.view().recommended_todo_id, switching.view().recommendation_reason),
                         (purpose_work.id, "Resolve the purpose before the observations."))
        intent_source = next(row["id"] for row in plot_fixture_index(calls[-1])["editable_sources"] if row["section"] == "intent" and row["kind"] != "heading")

        def switch_proposal(target, wording):
            return {"operation": "append", "section": target.scope, "detail": None, "replacement": wording,
                    "reason": "Develop the selected issue."}

        view = switching.view()
        responses.append(guide(focus="experience", proposal=switch_proposal(first_work, "The baker waves.")))
        await switching.start_todo(view.revision, view.state_revision, first_work.id)
        view = switching.view()
        first_card = view.proposed_edit
        before = len(calls)
        responses.append(guide(focus="experience", recommendation={"target_key": f"todo:{second_work.id}", "reason": "Explore the basket."},
                               question="What would that detail show?"))
        await switching.discuss(view.revision, view.state_revision, "Why would the second task be useful?")
        view = switching.view()
        self.assertEqual([str(call.phase) for call in calls[before:]], ["guide"])
        self.assertEqual((view.current_todo_id, view.proposed_edit.id, view.text), (first_work.id, first_card.id, original))
        self.assertEqual(view.recommended_todo_id, first_work.id)
        self.assertNotEqual(view.recommendation_reason, "Explore the basket.")

        async def switch_to(target, route, direction=None, wording=None, evaluate=False):
            topic = route if direction is None else f"{route} {direction}"
            before = len(calls)
            before_dialogue = len(switching._dialogue)
            routing_message = "This routing response must stay out of the conversation."
            destination_message = "Develop the chosen work with the writer's direction."
            updates = {"work_transition": {"work_key": f"todo:{target.id}", "author_evidence": route,
                                           "continuation_input": direction}}
            if evaluate:
                updates["evaluation_request"] = evaluation_request("reevaluate", route)
            responses.append(guide(message=routing_message, **updates))

            async def continuation(request):
                self.assertEqual(request.payload["previous_review"]["current_todo_id"], target.id)
                self.assertEqual(request.payload["focus_requested"], target.scope)
                self.assertEqual(request.payload["author_input"], topic)
                self.assertIsNone(request.writer_task["answer"])
                self.assertIsNone(request.writer_task["answer_id"])
                self.assertEqual((request.payload["action"]["todo_id"], request.payload["action"]["continuation_excerpt"]),
                                 (target.id, direction))
                self.assertEqual((request.payload["action"]["source"], request.payload["action"]["work_key"]), ("author_transition", f"todo:{target.id}"))
                history = plot_fixture_json(request, "outline/history")
                self.assertFalse(any(record.get("id") == request.payload["action"]["transition_answer_id"]
                                     for record in history["dialogue"]))
                self.assertEqual(request.output_schema["properties"]["work_transition"], {"type": "null"})
                if target.scope == "intent":
                    self.assertIn("Listen carefully.", plot_fixture_source(request, "outline/draft"))
                    self.assertIn("The bakery opens.", plot_fixture_source(request, "outline/draft"))
                return guide(focus=target.scope, message=destination_message,
                             question="What is the next creative choice?",
                             proposal=switch_proposal(target, wording) if wording else None)

            if direction is not None:
                responses.append(continuation)
            if evaluate:
                responses.append(guide(assessment))
            current = switching.view()
            await switching.discuss(current.revision, current.state_revision, topic)
            self.assertEqual([str(call.phase) for call in calls[before:]],
                             ["guide"] * (1 + (direction is not None)) + (["review"] if evaluate else []))
            current = switching.view()
            self.assertEqual((current.current_todo_id, current.current_section, current.text),
                             (target.id, target.scope, original))
            added = switching._dialogue[before_dialogue:]
            self.assertNotIn(routing_message, "\n".join(item["text"] for item in added))
            writer, = (item for item in current.answers if item.text == topic)
            if direction is not None:
                self.assertEqual(writer.id, calls[before + 1].payload["action"]["transition_answer_id"])
                destination, = (item for item in added if item["text"].startswith(destination_message))
                self.assertEqual(destination["work_key"], f"todo:{target.id}")
            else:
                self.assertFalse(any(item["role"] == "plot" for item in added))
            return current

        view = await switch_to(second_work, "Switch to the second task now.",
                               "Develop the basket as part of the scene.", "The baker labels the basket.")
        second_card = view.proposed_edit
        self.assertNotEqual(second_card.id, first_card.id)
        with self.assertRaises(OutlineStale):
            switching.apply_edit(view.revision, first_card.id, state_revision=view.state_revision)
        before = len(calls)
        for topic, identity, quote in ((None, first_work.id, "Switch to the first task."),
                                        ("Switch to the first task.", first_work.id, "Return to the first task now."),
                                        ("Switch to the first task.", "f" * 32, "Switch to the first task.")):
            responses.append(guide(work_transition={"work_key": f"todo:{identity}", "author_evidence": quote,
                                                    "continuation_input": None}))
            view = switching.view()
            with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
                await switching.discuss(view.revision, view.state_revision, topic)
            self.assertEqual(switching.view().current_todo_id, second_work.id)
        self.assertEqual([str(call.phase) for call in calls[before:]], ["guide"] * 3)
        view = await switch_to(purpose_work, "Switch to the purpose task now.",
                               "The purpose should be patient listening.", "Listen with patience.")
        self.assertEqual(view.proposed_edit.section, "intent")
        self.assertEqual({record.id: record.status for record in view.proposal_history}[first_card.id], "pending")
        view = await switch_to(first_work, "Return to the first task.")
        self.assertEqual(view.proposed_edit.id, first_card.id)
        self.assertEqual(view.guidance.question, "What would that detail show?")
        view = await switch_to(second_work, "Switch to the second task and reevaluate the whole outline now.",
                               "I want the basket to reveal the visitor's role.", evaluate=True)
        self.assertEqual(view.evaluation_state, "current")
        self.assertEqual(calls[-1].payload["action"], {"kind": "reevaluate", "source": "author"})
        self.assertNotIn("work_transition", calls[-1].output_schema["properties"])

        async def scope_attempt(scope, raw_proposal, accepted=False):
            route = f"Switch to the {scope} scope now."
            direction = "Consider how the setting supports the observation."
            topic = f"{route} {direction}"
            responses.append(guide(work_transition={"work_key": f"scope:{scope}", "author_evidence": route,
                                                    "continuation_input": direction}))

            async def continuation(request):
                self.assertEqual(request.payload["focus_requested"], scope)
                self.assertEqual(request.payload["action"]["work_key"], f"scope:{scope}")
                if accepted:
                    branches = request.output_schema["properties"]["proposal"]["anyOf"]
                    replace_branch, = (branch for branch in branches if branch.get("properties", {}).get("operation", {}).get("enum") == ["replace"])
                    self.assertIn(intent_source, replace_branch["properties"]["source_id"]["enum"])
                return guide(focus=scope, proposal=raw_proposal)

            responses.append(continuation)
            current = switching.view()
            before = len(calls)
            if accepted:
                await switching.discuss(current.revision, current.state_revision, topic)
            else:
                with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
                    await switching.discuss(current.revision, current.state_revision, topic)
            current = switching.view()
            self.assertEqual([str(call.phase) for call in calls[before:]], ["guide", "guide"])
            self.assertEqual((current.current_section, current.current_todo_id, current.text), (scope, None, original))
            return current

        absent_append = {"operation": "append", "section": "world", "detail": None, "replacement": "A distant country.", "reason": "Add world detail."}
        foreign_replace = {"operation": "replace", "source_id": intent_source, "replacement": "Watch carefully.", "reason": "Change the intention."}
        self.assertIsNone((await scope_attempt("intent", absent_append)).proposed_edit)
        self.assertIsNone((await scope_attempt("reflection", foreign_replace)).proposed_edit)
        current_append = {**absent_append, "section": "intent", "replacement": "Listen with patience.",
                          "reason": "Develop the existing intention."}
        view = await scope_attempt("overall", current_append, accepted=True)
        self.assertEqual(view.proposed_edit.section, "intent")
        current_proposal = view.proposed_edit.id
        self.assertIn(current_append["replacement"], switching.preview_edit(view.revision, view.state_revision, current_proposal))
        responses.append(guide(proposal=absent_append))
        view = await switching.guide(view.revision, "Discuss how the current setting supports the observation.")
        self.assertEqual((view.current_section, view.proposed_edit.id, view.text), ("overall", current_proposal, original))
        self.assertIn("작성안", view.notice)
        self.assertFalse(any(record.edit.section == "world" for record in view.proposal_history))
        view = await switch_to(second_work, "Return to the second task.")
        started, released = asyncio.Event(), asyncio.Event()

        async def delayed_switch(_request):
            started.set()
            await released.wait()
            return guide(work_transition={"work_key": f"todo:{first_work.id}",
                                          "author_evidence": "Switch to the first task.", "continuation_input": None})

        before = len(calls)
        responses.append(delayed_switch)
        pending = asyncio.create_task(switching.discuss(view.revision, view.state_revision, "Switch to the first task."))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            switching.edit(switching.view().revision, original + "\nA concurrent edit.\n")
        finally:
            released.set()
            with self.assertRaises(OutlineStale):
                await asyncio.wait_for(pending, timeout=5)
        self.assertEqual([str(call.phase) for call in calls[before:]], ["guide"])
        self.assertEqual(switching.view().current_todo_id, second_work.id)

        # AC-53: failure and cancellation preserve the selection and one
        # writer turn. Only an explicit retry continues the pending response.
        async def retry_destination(target, response, failure, expected_error, *, hold_origin=False):
            nonlocal switching
            route = f"Switch to {target.issue_key} now."
            topic = f"{route} {response}"
            destination = f"todo:{target.id}"
            routed = guide(work_transition={"work_key": destination, "author_evidence": route,
                                             "continuation_input": response})
            if hold_origin:
                routed["context_updates"]["ideas"] = [
                    {"idea_id": None, "text": "Choose the basket as the origin's main idea.", "status": "confirmed",
                     "reason": "Plot claimed an origin decision.", "author_evidence": route},
                ]
            attempts = []

            async def answer_at_destination(request):
                action = request.payload["action"]
                attempts.append(action["transition_answer_id"])
                self.assertEqual((action["source"], action["work_key"], action["continuation_excerpt"],
                                  request.payload["author_input"]), ("author_transition", destination, response, topic))
                if len(attempts) == 1:
                    raise failure
                return guide(focus=target.scope, message="The visitor depends on the baker's care.")

            responses.extend((routed, answer_at_destination))
            view = switching.view()
            origin_context = view.working_context
            before = len(calls)
            with self.assertRaises(expected_error):
                await switching.discuss(view.revision, view.state_revision, topic)
            view = switching.view()
            self.assertEqual((len(calls) - before, view.current_todo_id), (2, target.id))
            self.assertTrue(view.notice)
            self.assertEqual([item.text for item in view.answers if item.text == topic], [topic])
            failed_frame = decode_checkpoint(encode_checkpoint(switching._frame()))
            pending, = (item for item in failed_frame.pending_transitions if item.work_key == destination)
            self.assertEqual((pending.work_key, pending.answer_id), (destination, attempts[0]))
            notice = pending.admission_notice
            if hold_origin:
                for label in ("근거", "아이디어 변경", "보류 상태"):
                    self.assertIn(label, notice)
                self.assertIn(notice, view.notice)
                history_ref = OutlineHistoryRef("a" * 32, pending.answer_id, False, False, destination)
                frame = replace(failed_frame, history_refs=(history_ref,))
                restore = OutlineRestore(None, None, frame, frame.history_group_id,
                                         (OutlineRestoredTurn(history_ref, topic, None, None),), ())
                switching.close()
                switching = OutlineHelp(view.text, provider, restore=restore)
                view = switching.view()
                self.assertIn(notice, view.notice)
                self.assertEqual((view.current_todo_id, view.working_context), (target.id, origin_context))
            else:
                self.assertIsNone(notice)
            responses.append(answer_at_destination)
            view = await switching.start_todo(view.revision, view.state_revision, target.id)
            destination_message = "The visitor depends on the baker's care."
            expected_message = destination_message if notice is None else destination_message + "\n\n" + notice
            self.assertEqual((len(calls) - before, view.guidance.message), (3, expected_message))
            if hold_origin:
                self.assertEqual((notice in view.notice, view.working_context), (True, origin_context))
            self.assertEqual(attempts, [attempts[0], attempts[0]])
            self.assertEqual([item.text for item in view.answers if item.text == topic], [topic])

        await retry_destination(first_work, "The visitor asks the baker to care for the basket.",
                                RuntimeError("Fixture destination response failed"), OutlineUnavailable, hold_origin=True)
        await retry_destination(second_work, "The visitor offers to label the basket.",
                                asyncio.CancelledError(), asyncio.CancelledError)
        switching.discard(switching.view().revision)

        # AC-46, AC-49 to AC-52: independent writing and an unresolved
        # question can coexist across a passive visit to another work item.
        returning = OutlineHelp(original, provider)
        view = returning.open_preview(returning.view().revision)
        responses.append(guide(assessment, new_todos=[
            task("observation-question", "experience", "decision", "improvement", ["experience"]),
            task("reflection-question", "reflection", "decision", "improvement", ["reflection"]),
        ]))
        await returning.reevaluate(view.revision, view.state_revision)
        active, other = returning.view().todos

        async def start_returning(target):
            current = returning.view()
            return await returning.start_todo(current.revision, current.state_revision, target.id)

        question = "Which encounter makes the visitor depend on the baker?"
        responses.append(guide(focus=active.scope, message="The encounter must make cooperation necessary.",
                               question=question))
        before = len(calls)
        view = await start_returning(active)
        self.assertEqual((len(calls) - before, view.current_todo_id, view.guidance.question),
                         (1, active.id, question))
        self.assertIsNone(view.proposed_edit)

        partial = "The visitor already needs the baker's help."
        remainder = "What makes the baker need the visitor in return?"
        responses.append(guide(focus=active.scope, message="Keep the visitor's dependence.",
                               question=remainder, proposal=switch_proposal(active, "The bakery opens early.")))
        view = await returning.discuss(view.revision, view.state_revision, partial)
        self.assertEqual(calls[-1].payload["author_input"], partial)
        self.assertEqual(view.guidance.question, remainder)
        active_card = view.proposed_edit
        self.assertIsNotNone(active_card)

        responses.append(guide(focus=other.scope, question="What changes for the neighborhood?"))
        view = await start_returning(other)
        self.assertEqual(view.current_todo_id, other.id)
        self.assertIsNone(view.proposed_edit)
        before = len(calls)
        view = await start_returning(active)
        self.assertEqual((len(calls), view.current_todo_id, view.guidance.question, view.text),
                         (before, active.id, remainder, original))
        self.assertEqual([item.text for item in view.answers if item.text == partial], [partial])
        self.assertEqual(view.proposed_edit.id, active_card.id)

        optional = "Would a reference to sunrise fit, or would you write it differently?"
        responses.append(guide(focus=active.scope, question={"kind": "proposal_guide", "text": optional}))
        view = await returning.discuss(view.revision, view.state_revision, proposal_id=active_card.id)
        self.assertEqual((view.guidance.question, view.proposed_edit.id, view.text), (optional, active_card.id, original))
        before = len(calls)
        expected = returning.preview_edit(view.revision, view.state_revision, active_card.id)
        applied = returning.apply_edit(view.revision, active_card.id, state_revision=view.state_revision)
        self.assertEqual((applied.text, applied.original, len(calls)), (expected, original, before))
        self.assertEqual(applied.text.count(active_card.replacement), 1)
        with self.assertRaises(OutlineStale):
            returning.apply_edit(applied.revision, active_card.id, state_revision=applied.state_revision)
        returning.discard(applied.revision)

        # The automatic completion condition belongs to the actual verified
        # 1→0 transition. An unrelated invalid assessment must not block it,
        # and an independently verified continuation cannot resolve a task
        # whose own supporting evidence failed.
        direction, route = "Choose the baker.", "Move to the optional detail task."
        cases = ((None, direction), ("reflection", direction), ("experience", direction),
                 (None, None), (None, "optional detail task."))
        for invalid_scope, claimed_evidence in cases:
            authored = claimed_evidence == direction
            verified = authored and invalid_scope != "experience"
            completion_help = OutlineHelp(original, provider)
            view = completion_help.open_preview(completion_help.view().revision)
            responses.append(guide(assessment, new_todos=[
                {**task("creative-choice", "experience", "decision", "required", ["experience"]), "scope": "overall"},
                task("optional-detail", "intent", "writing", "improvement", ["intent"]),
            ]))
            await completion_help.reevaluate(view.revision, view.state_revision)
            view = completion_help.view()
            choice, optional_work = view.todos
            responses.append(guide(question="Which observation matters?"))
            await completion_help.start_todo(view.revision, view.state_revision, choice.id)
            view = completion_help.view()
            view = completion_help.edit(view.revision, original + "\nA delivery arrives.\n")
            self.assertEqual((view.required_remaining, view.evaluation_state), (1, "stale"))
            topic = f"{direction} {route}" if authored else route
            resolution = {"disposition": "resolved", "reason": "The author chose the baker.", "evidence": "The bakery opens."}
            context = {"intent": None, "existing_ideas": {}, "open_questions": [], "next_direction": None,
                       "ideas": [{"idea_id": None, "text": "Use the baker as the main observation.", "status": "confirmed",
                                  "reason": "The writer chose the baker.", "author_evidence": claimed_evidence}]
                       if claimed_evidence is not None else []}
            dispositions = {choice.id: resolution, optional_work.id: None}
            uncertain = [] if invalid_scope is None else [
                dict(judgment("Invented invalid evidence."), section=invalid_scope, related_evidence=[])]
            dependencies = [{"effect": "idea:0", "requires": []},
                            {"effect": f"todo:{choice.id}", "requires": ["idea:0"]}] if authored else []
            responses.append(guide(todo_dispositions=dispositions, scope_assessments=uncertain, context_updates=context,
                dependencies=dependencies, work_transition={"work_key": f"todo:{optional_work.id}", "author_evidence": route,
                                 "continuation_input": None}))
            responses.append(guide({"intent": assessment["intent"]}, focus="intent", question="Which detail matters?"))
            if verified:
                responses.append(guide(assessment, todo_dispositions={choice.id: resolution,
                    optional_work.id: {"disposition": "continuing", "reason": "Retain optional work.", "evidence": None}}))
            before = len(calls)
            await completion_help.discuss(view.revision, view.state_revision, topic)
            view = completion_help.view()
            self.assertEqual([str(call.phase) for call in calls[before:]], ["guide", "guide"] + (["review"] if verified else []))
            self.assertEqual((view.required_remaining, view.current_todo_id),
                             (0 if verified else 1, optional_work.id))
            self.assertEqual(view.evaluation_state, "current" if verified else "stale")
            if not authored:
                self.assertFalse(view.working_context.ideas)
            if claimed_evidence == "optional detail task.":
                self.assertIn("아이디어 변경", view.notice)
                self.assertIn(view.notice, view.guidance.message)
                self.assertEqual(view.guidance.question, "Which detail matters?")
            completion_help.discard(view.revision)

        for direct in (True, False):
            decision_help = OutlineHelp(original, provider)
            view = decision_help.open_preview(decision_help.view().revision)
            responses.append(guide(assessment))
            await decision_help.reevaluate(view.revision, view.state_revision)
            author = "I confirm the bakery as the main observation."
            context = {"intent": None, "ideas": [{"idea_id": None, "text": "Main observation: bakery",
                        "status": "confirmed", "reason": "Author chose it.", "author_evidence": author}],
                       "existing_ideas": {}, "open_questions": [], "next_direction": None}
            responses.append(guide(focus="experience", context_updates=context))
            await decision_help.guide(decision_help.view().revision, author, focus="experience")
            view = decision_help.view()
            idea, = view.working_context.ideas
            self.assertEqual(idea.source_scope, "experience")
            self.assertEqual(decode_checkpoint(encode_checkpoint(decision_help._frame())).review.working_context.ideas, (idea,))

            async def dependent_review(request):
                result = plot_fixture_result(request, guide(assessment, todo_dispositions={}))
                result.response["evaluation"]["scope_assessments"]["reflection"]["related_evidence"] = [
                    {"section": "experience", "quote": assessment["experience"]["evidence"]}]
                return result

            responses.append(dependent_review)
            await decision_help.reevaluate(view.revision, view.state_revision)
            responses.append(guide(focus="intent"))
            await decision_help.guide(decision_help.view().revision, focus="intent")
            view = decision_help.view()
            before = len(calls)
            if direct:
                view = decision_help.decide_idea(view.revision, view.state_revision, idea.id, "reject", "Change the observation.")
            else:
                author = "I reject the bakery as the main observation."
                rejected = {"text": idea.text, "status": "rejected", "reason": "Author changed it.", "author_evidence": author}
                responses.append(guide(context_updates={**context, "ideas": [], "existing_ideas": {idea.id: rejected}}))
                await decision_help.discuss(view.revision, view.state_revision, author)
                view = decision_help.view()
            self.assertEqual(len(calls), before + (not direct))
            self.assertEqual((view.current_section, view.text, view.evaluation_state), ("intent", original, "stale"))
            states = {row.section: row.review_state for row in view.section_states}
            self.assertEqual((states["experience"], states["reflection"]), ("stale", "stale"))
            self.assertNotEqual(states["intent"], "stale")
            decision_help.discard(view.revision)

        helper = OutlineHelp(original, provider)
        view = helper.open_preview(helper.view().revision)
        responses.append(guide(assessment, new_todos=[
            task("writing", "experience", "writing", "required", ["experience", "reflection"], ["direction"]),
            task("direction", "experience", "decision", "improvement", ["experience"], ["relationship"]),
            task("relationship", "experience", "decision", "improvement", ["experience"]),
            task("intent-work", "intent", "writing", "required", ["intent"]),
        ], recommendation={"target_key": "issue:writing", "reason": "Write the observation first."}))
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(calls[-1].phase, "review")
        self.assertNotIn("proposal", calls[-1].output_schema["properties"])
        self.assertEqual(view.evaluation_state, "current")
        todos = {todo.issue_key: todo for todo in view.todos}
        self.assertEqual(view.recommended_todo_id, todos["relationship"].id)
        self.assertTrue(view.recommendation_reason)
        self.assertNotEqual(view.recommendation_reason, "Write the observation first.")
        view = helper.decide_todo(view.revision, view.state_revision, todos["relationship"].id,
                                  "completed", "Focus on the visitor and baker.")
        self.assertEqual(view.recommended_todo_id, todos["direction"].id)
        original_review = view.review.evaluation
        intent_record = next(row for row in view.section_states if row.section == "intent")

        responses.append(guide(question="Which relationship changed during the walk?", focus="experience"))
        await helper.start_todo(view.revision, view.state_revision, todos["direction"].id)
        view = helper.view()
        self.assertEqual(calls[-1].phase, "guide")
        self.assertNotIn("evaluation", calls[-1].output_schema["properties"])
        self.assertNotIn("assessment", calls[-1].output_schema["properties"])
        self.assertIsNone(calls[-1].payload["author_input"])
        self.assertIn("Listen carefully.", plot_fixture_source(calls[-1], "outline/draft"))
        self.assertEqual(view.guidance.question, "Which relationship changed during the walk?")
        self.assertIsNone(view.proposed_edit)
        self.assertEqual(view.review.evaluation, original_review)
        self.assertEqual(view.evaluation_state, "current")
        self.assertEqual(view.text, original)
        responses.append(guide(recommendation={"target_key": f"todo:{todos['writing'].id}"}))
        with self.assertRaises(OutlineUnavailable):
            await helper.discuss(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.text, original)
        self.assertEqual(view.review.evaluation, original_review)
        helper.decide_todo(view.revision, view.state_revision, todos["direction"].id, "completed", "Choose trust.")

        def proposal(text):
            return {"operation": "append", "section": "experience", "detail": None,
                    "replacement": text, "reason": "Develop trust through observed behavior."}

        view = helper.view()
        responses.append(guide(focus="experience", proposal=proposal("The baker waves.")))
        await helper.start_todo(view.revision, view.state_revision, todos["writing"].id)
        view = helper.view()
        first = view.proposed_edit
        self.assertIsNotNone(first)
        self.assertEqual(view.text, original)
        responses.append(guide(question="What does the gesture change?", focus="experience"))
        await helper.discuss(view.revision, view.state_revision, proposal_id=first.id)
        view = helper.view()
        self.assertEqual(view.proposed_edit.id, first.id)
        self.assertIn(first.id, plot_fixture_source(calls[-1], "outline/history"))
        responses.append(guide(focus="experience", proposal=proposal("The baker offers bread.")))
        await helper.discuss(view.revision, view.state_revision, "Make the gesture more concrete.", first.id)
        view = helper.view()
        second = view.proposed_edit
        self.assertNotEqual(second.id, first.id)
        self.assertEqual({row.id: row.status for row in view.proposal_history}[first.id], "superseded")
        view = helper.reject_edit(view.revision, view.state_revision, second.id, reason="Avoid gifts.")
        self.assertTrue(view.feedback_pending)
        self.assertEqual(view.text, original)
        with self.assertRaises(OutlineStale):
            helper.apply_edit(view.revision, second.id)

        async def fail_feedback(_request):
            raise OSError("Fixture interruption after rejection")

        responses.append(fail_feedback)
        with self.assertRaises(OutlineUnavailable):
            await helper.follow_up(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.feedback.state, "failed")
        self.assertEqual(view.text, original)
        self.assertEqual({row.id: row.status for row in view.proposal_history}[second.id], "rejected")
        # The failed action belongs to this TODO; temporarily working on another
        # TODO must retain it independently, even when that work also has feedback.
        responses.append(guide(focus="intent", proposal={**proposal("Listen with patience."), "section": "intent"}))
        await helper.start_todo(view.revision, view.state_revision, todos["intent work"].id)
        view = helper.view()
        self.assertFalse(view.feedback_pending)
        self.assertEqual({item.proposal_id: item.state for item in view.pending_feedback}, {second.id: "failed"})
        independent = view.proposed_edit
        view = helper.reject_edit(view.revision, view.state_revision, independent.id, reason="Discuss purpose later.")
        self.assertEqual(view.feedback.proposal_id, independent.id)
        self.assertEqual({item.proposal_id for item in view.pending_feedback}, {second.id, independent.id})
        frame = helper._frame()
        earlier_action = next(record for record in frame.proposal_history if record.id == second.id)
        # The original action has aged out of the bounded recent history, but is
        # still explicitly retryable. Synthetic processed cards avoid extra calls.
        later_actions = tuple(replace(earlier_action, edit=replace(earlier_action.edit,
            id=f"{index + 1:032x}", replacement=f"Later rejected wording {index + 1}. " + "산책." * 1800)) for index in range(25))
        frame = replace(frame, proposal_history=(*frame.proposal_history, *later_actions))
        self.assertNotIn(second.id, [record.id for record in frame.proposal_history[-24:]])
        encoded = encode_checkpoint(frame)
        checkpoint = decode_checkpoint(encoded)
        self.assertEqual(checkpoint.pending_feedback, view.pending_feedback)
        legacy = {**encoded, "feedback": encoded["pending_feedback"][0]}
        del legacy["pending_feedback"]
        self.assertEqual(decode_checkpoint(legacy).pending_feedback, (checkpoint.pending_feedback[0],))
        before = len(calls)
        helper.close()
        restored = OutlineRestore(None, None, checkpoint, checkpoint.history_group_id, (), ())
        helper = OutlineHelp(original, provider, restore=restored)
        view = helper.view()
        self.assertEqual(len(calls), before)
        self.assertEqual(view.feedback.proposal_id, independent.id)
        self.assertEqual(view.pending_feedback, checkpoint.pending_feedback)

        def read_proposal(request, identity):
            span = request.reference_index.proposal_ranges[identity]
            self.assertEqual(plot_fixture_index(request)["proposal_ranges"][identity], dataclasses.asdict(span))
            source_ref, = (ref for ref in request.references if ref.path == span.path)
            with NativeReadInvocation.capture_virtual(
                (NativeVirtualSnapshot(source_ref.path, source_ref.text.encode()),),
                max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES,
            ) as invocation:
                source, = invocation.approved_sources
                selected = ArtifactLineRange(span.start_line, span.end_line)
                body = invocation.serve(NativeReadRequest(invocation.read_ids[0], source.source_id, selected)).split("\n", 1)[1]
            card = json.loads(body.replace("\n", ""))
            self.assertEqual(card["edit"]["id"], identity)
            self.assertLess(span.end_line - span.start_line + 1, source_ref.last_line)
            return card, source_ref, span

        # Writers can refer to an older identifiable proposal in ordinary
        # language from another TODO, without knowing its internal identifier.
        compare_topic = "Compare the earlier bread-offer proposal that I rejected because I wanted to avoid gifts."
        async def natural_comparison(request):
            self.assertEqual(request.payload["author_input"], compare_topic)
            self.assertIsNone(request.payload["action"]["proposal_id"])
            self.assertNotIn(second.id, compare_topic)
            self.assertEqual(request.payload["previous_review"]["current_todo_id"], todos["intent work"].id)
            indexed = plot_fixture_index(request)["proposal_rows"][second.id]
            self.assertEqual((indexed["section"], indexed["status"], indexed["work_key"], indexed["availability"]),
                             (earlier_action.edit.section, "rejected", earlier_action.work_key, "ready"))
            card, _, _ = read_proposal(request, second.id)
            self.assertEqual(card["edit"]["replacement"], earlier_action.edit.replacement)
            self.assertEqual((card["status"], card["reason"]), ("rejected", "Avoid gifts."))
            self.assertNotIn(earlier_action.edit.replacement, json.dumps(request.payload, ensure_ascii=False))
            return guide(question="How could the earlier offer be compared without adopting it?")

        responses.append(natural_comparison)
        await helper.discuss(view.revision, view.state_revision, compare_topic)
        view = helper.view()
        self.assertEqual(view.text, original)
        self.assertEqual({item.proposal_id for item in view.pending_feedback}, {second.id, independent.id})

        async def isolated_comparison(request):
            self.assertEqual(request.payload["author_input"], compare_topic)
            self.assertNotIn(second.id, plot_fixture_index(request)["proposal_ranges"])
            self.assertFalse(any(second.id in ref.text for ref in request.references))
            return guide(question="Which earlier proposal do you mean?")

        isolated = OutlineHelp(original, provider)
        fresh = isolated.view()
        responses.append(isolated_comparison)
        await isolated.discuss(fresh.revision, fresh.state_revision, compare_topic)
        self.assertEqual(isolated.view().text, original)
        isolated.discard(isolated.view().revision)
        before = len(calls)

        async def read_feedback(request, identity):
            history_paths = {span.path for span in request.reference_index.proposal_ranges.values()}
            self.assertGreater(sum(len(ref.text.encode()) for ref in request.references if ref.path in history_paths),
                               MAX_REFERENCE_TOTAL_BYTES)
            card, history, span = read_proposal(request, identity)
            if identity == second.id:
                self.assertEqual(card["edit"]["replacement"], earlier_action.edit.replacement)
                self.assertEqual(card["reason"], earlier_action.reason)
            dispositions = dict.fromkeys(request.output_schema["properties"]["todo_dispositions"]["properties"])
            result = plot_fixture_result(request, guide(focus="experience", todo_dispositions=dispositions,
                question="How could trust be observed without a gift?"))
            delivered = tuple(row for row in result.delivered if row.path != history.path) + (
                OutlineDeliveredRange(history.path, history.sha256, span.start_line, span.end_line, "fixture-card-read"),
            )
            request.reference_index.validate_delivered(delivered)
            self.assertEqual(card["edit"]["id"] == second.id, identity == second.id)
            return OutlineProviderResult(result.response, delivered)

        async def interrupted_feedback(request):
            await read_feedback(request, later_actions[-1].id)
            raise OutlineUnavailable("Fixture feedback interrupted.")

        responses.append(interrupted_feedback)
        with self.assertRaisesRegex(OutlineUnavailable, "Fixture feedback interrupted"):
            await helper.follow_up(view.revision, view.state_revision, proposal_id=second.id)
        view = helper.view()
        self.assertEqual(view.feedback.state, "failed")
        self.assertEqual({item.proposal_id for item in view.pending_feedback}, {second.id, independent.id})
        responses.append(lambda request: read_feedback(request, second.id))
        await helper.follow_up(view.revision, view.state_revision, proposal_id=second.id)
        view = helper.view()
        self.assertEqual(len(calls), before + 2)
        selected, _, _ = read_proposal(calls[-1], second.id)
        self.assertEqual(selected, {"edit": json.loads(json.dumps(dataclasses.asdict(earlier_action.edit))),
                                   "status": earlier_action.status, "reason": earlier_action.reason, "work_key": earlier_action.work_key})
        self.assertEqual(view.current_todo_id, todos["writing"].id)
        self.assertFalse(view.feedback_pending)
        self.assertEqual(tuple(item.proposal_id for item in view.pending_feedback), (independent.id,))
        self.assertEqual(view.text, original)

        replacement = "The baker remembers the visitor's name."
        responses.append(guide(focus="experience", proposal=proposal(replacement)))
        await helper.discuss(view.revision, view.state_revision, "Use recognition instead.")
        view = helper.view()
        pending = view.proposed_edit
        self.assertIsNotNone(pending)
        view = helper.apply_edit(view.revision, pending.id, state_revision=view.state_revision)
        self.assertTrue(view.feedback_pending)
        self.assertEqual(view.text.count(replacement), 1)

        async def post_adoption(request):
            dispositions = dict.fromkeys(request.output_schema["properties"]["todo_dispositions"]["properties"])
            dispositions[todos["writing"].id] = {"disposition": "resolved", "reason": "The observation now shows trust.",
                                                  "evidence": replacement}
            return guide(todo_dispositions=dispositions, scope_assessments=[
                dict(judgment(replacement), section="experience", related_evidence=[]),
            ], affected_scopes=[{"section": "reflection", "reason": "The observed trust changes its meaning.",
                                 "related_evidence": [{"section": "experience", "quote": replacement},
                                                      {"section": "reflection", "quote": assessment["reflection"]["evidence"]}]}])

        responses.append(post_adoption)
        before = len(calls)
        await helper.follow_up(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(len(calls), before + 1, "Impact judgment belongs to the same feedback request")
        self.assertEqual(calls[-1].phase, "guide")
        self.assertFalse(view.feedback_pending)
        self.assertEqual(view.text.count(replacement), 1)
        self.assertNotEqual(view.draft_sha256, view.evaluated_sha256)
        states = {row.section: row for row in view.section_states}
        self.assertEqual(states["experience"].review_state, "current")
        self.assertEqual(states["reflection"].review_state, "stale")
        self.assertEqual(states["intent"].reviewed_sha256, intent_record.reviewed_sha256)
        self.assertNotEqual(states["intent"].review_state, "stale")

        responses.append(guide(affected_scopes=[{
            "section": "reflection", "reason": "Possible impact.",
            "related_evidence": [{"section": "reflection", "quote": "An invented observation."}],
        }]))
        before = len(calls)
        await helper.guide(view.revision, "Could the reflection also change?", focus="reflection", state_revision=view.state_revision)
        view = helper.view()
        self.assertEqual(len(calls), before + 1)
        question, = view.working_context.open_questions
        self.assertIn("(reflection)", question)
        checkpoint = decode_checkpoint(encode_checkpoint(helper._frame()))
        self.assertEqual(checkpoint.review.working_context.open_questions, (question,))
        self.assertEqual(next(row for row in view.section_states if row.section == "reflection").reviewed_sha256,
                         states["reflection"].reviewed_sha256)
        responses.append(guide())
        await helper.discuss(view.revision, view.state_revision, "Let's discuss something else.")
        view = helper.view()
        self.assertEqual(view.working_context.open_questions, (question,))
        responses.append(guide(scope_assessments=[dict(assessment["reflection"], section="reflection", related_evidence=[])]))
        await helper.guide(view.revision, focus="reflection")
        view = helper.view()
        self.assertFalse(view.working_context.open_questions)

        async def incomplete_scope_map(request, omit, insufficient=False):
            dispositions = {id_: {"disposition": "continuing", "reason": "Existing work.", "evidence": None}
                            for id_ in request.output_schema["properties"]["todo_dispositions"]["properties"]}
            reply = guide(assessment, todo_dispositions=dispositions)
            if insufficient:
                reply["evaluation"]["coverage"] = "insufficient"
            result = plot_fixture_result(request, reply)
            judgments = result.response["evaluation"]["scope_assessments"]
            if insufficient:
                self.assertIsNone(judgments)
                self.assertNotIn("quality_review", result.response["evaluation"])
            else:
                scope_schema = request.output_schema["$defs"]["reviewScopeAssessments"]
                self.assertEqual(set(judgments), set(scope_schema["required"]))
                self.assertFalse(scope_schema["additionalProperties"])
                if omit:
                    del judgments["reflection"]
                else:
                    judgments["reflection"] = None
            return result

        # The model received every source, but omitted an expected result key.
        # Schema validation must reject the omission before whole-review state changes.
        last = view.review.evaluation
        responses.append(lambda request: incomplete_scope_map(request, True))
        with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
            await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.review.evaluation, last)
        self.assertEqual(view.text.count(replacement), 1)
        # A complete review cannot substitute null for a required assessment.
        responses.append(lambda request: incomplete_scope_map(request, False))
        with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
            await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.review.evaluation, last)
        # Incomplete coverage is an explicit outcome and supplies no scope judgments.
        responses.append(lambda request: incomplete_scope_map(request, False, True))
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.review.evaluation, last)
        self.assertNotEqual(view.evaluation_state, "current")

        async def unverified_review(request):
            dispositions = {id_: {"disposition": "continuing", "reason": "Existing work.", "evidence": None}
                            for id_ in request.output_schema["properties"]["todo_dispositions"]["properties"]}
            return OutlineProviderResult(plot_fixture_reply(request, guide(assessment, todo_dispositions=dispositions)), ())

        responses.append(unverified_review)
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        # Plot reported a complete, structurally valid review. Missing delivery
        # receipts alone do not invalidate it (reference AC-35).
        self.assertEqual(view.evaluation_state, "current")
        self.assertEqual(view.review.evaluation.outline_sha256, hashlib.sha256(view.text.encode()).hexdigest())
        self.assertEqual(view.text.count(replacement), 1)
        helper.discard(view.revision)

    async def _exercise_outline_continuity_basis(self, provider, responses, guide, calls) -> None:
        """Exercise common basis checks with only author-controlled document and decision changes."""
        from story_writing_agents.structured_output_validation import diagnose_value
        from story_writing_agents.writing_outline import OutlineHelp, OutlineStale, OutlineUnavailable
        from story_writing_agents.writing_outline._document import scope_label

        original = ("# 전체 개요\n\n- 기본 조합: 에세이\n- 개요 형식: 구조화 1\n\n"
                    "## 주제 및 창작 의도\n\n- 핵심 주제: 상호 의존\n\n"
                    "## 경험 및 관찰\n\n### 산책\n\n- 대상 및 상황: 아침 산책.\n- 주목한 내용: 빵 냄새.\n\n"
                    "## 사유 및 성찰\n\n- 중심 생각: 서로 도울 수 있다.\n")
        target, independent = "intent/f:intention", "intent/f:theme"
        observation = "experience/r:observation:산책"
        used = f"{observation}/f:observation"
        basis = [f"scope:{used}", "decisions:reflection"]
        question = "무엇을 먼저 확인해야 서로 도움을 청하게 되나요?"
        help_ = OutlineHelp(original, provider)
        help_.open_preview(help_.view().revision)

        async def turn(reply, *, scope=target, answer=None):
            responses.append(reply)
            view = help_.view()
            return await help_.guide(view.revision, answer, focus=scope, state_revision=view.state_revision)

        async def quiet_focus(scope=target):
            view = help_.view()
            before = len(calls)
            returned = await help_.guide(view.revision, focus=scope, state_revision=view.state_revision)
            self.assertEqual((len(calls), returned.current_section), (before, scope))
            return returned

        def edit(**operation):
            view = help_.view()
            before = len(calls)
            updated = help_.edit_structured(view.revision, view.state_revision, operation)
            self.assertEqual(len(calls), before)
            return updated

        def prior_changes(expected, question_text=None, *, readable=None, proposal=None):
            async def response(request):
                prior = request.payload["continuity"]["prior"]
                self.assertEqual(prior["question_kind"], "decision")
                changes = {item["key"]: item["status"] for item in prior["changes"]}
                self.assertEqual(changes, expected)
                self.assertTrue(all(item["reason"] for item in prior["changes"]))
                available = {item["key"]: item["status"] for item in prior["basis"]}
                self.assertTrue({*basis, f"scope:{target}"} <= available.keys())
                unavailable = {key for key, status in expected.items() if status == "unavailable"}
                self.assertTrue(all(available[key] == "unavailable" for key in unavailable))
                if unavailable:
                    schema = request.output_schema
                    basis_schema = schema["properties"]["continuity_basis"]["properties"]
                    scope_key = basis_schema["scopes"]["items"]["properties"]["key"]
                    self.assertEqual(scope_key, {"$ref": "#/$defs/outlineScope"})
                    self.assertTrue(diagnose_value(used, {**scope_key, "$defs": schema["$defs"]}))
                    self.assertEqual(set(basis_schema["unavailable"]["items"]["enum"]), unavailable)
                if readable is not None:
                    self.assertIn(readable, plot_fixture_source(request, "outline/draft"))
                reply_basis = basis if not unavailable else {
                    "scopes": [{"kind": "decisions", "key": "reflection"}],
                    "ideas": [], "references": [], "unavailable": sorted(unavailable),
                }
                return guide(focus=target, question=question_text or question,
                             continuity_basis=reply_basis, proposal=proposal)
            return response

        offer = {"operation": "set_field", "target": target, "value": "도움의 계기를 탐구한다.",
                 "reason": "Develop the intention."}
        await turn(guide(focus="reflection", question="성찰에서 무엇이 달라지나요?"), scope="reflection")
        view = await turn(guide(focus=target, question=question, continuity_basis=basis, proposal=offer),
                          answer="서로가 도움이 필요해진다는 것까지 정했어요.")
        partial, = view.answers
        card = view.proposed_edit
        self.assertIsNotNone(card)
        await quiet_focus("reflection")
        edit(kind="set-field", key=independent, value="상호 의존과 공동체")
        returned = await quiet_focus()
        self.assertEqual(returned.guidance.question, question)
        self.assertIn(partial, returned.answers)
        self.assertIsNone(returned.proposed_edit)
        retained, = (record for record in returned.proposal_history if record.id == card.id)
        self.assertEqual((retained.status, retained.edit.replacement), ("expired", card.replacement))
        self.assertIn("임시 초안이 바뀌어", retained.reason)
        self.assertIn("새 제안을 요청하세요", retained.reason)
        with self.assertRaises(OutlineStale):
            help_.apply_edit(returned.revision, card.id, state_revision=returned.state_revision)
        await turn(prior_changes({}), answer="남은 질문을 계속 검토해요.")

        # An exploratory idea is not evidence that the confirmed direction
        # changed. An explicit choice in that same decision scope is.
        def idea(status, author_evidence, identity=None, wording="먼저 피해를 확인하기 전에 돕는다."):
            update = {"text": wording, "status": status,
                      "reason": "Discuss the sequence.", "author_evidence": author_evidence}
            return {"intent": None, "open_questions": [], "next_direction": None,
                    "existing_ideas": {} if identity is None else {identity: update},
                    "ideas": [{"idea_id": None, **update}] if identity is None else []}

        view = await turn(guide(focus="reflection", context_updates=idea("pending", None)), scope="reflection",
                          answer="What if they could help before confirming the damage?")
        pending, = view.working_context.ideas
        await turn(prior_changes({}), answer="같은 질문을 계속 다뤄요.")
        confirmed = "I confirm that they cooperate before confirming damage."
        await turn(guide(focus="reflection", context_updates=idea("confirmed", confirmed, pending.id)),
                   scope="reflection", answer=confirmed)
        returned = await quiet_focus()
        self.assertIn(partial, returned.answers)
        self.assertIn("확정 결정: 근거가 바뀌었습니다", returned.notice)
        self.assertIsNone(returned.guidance)
        narrowed = "피해를 확인하기 전에 어떤 선택이 함께 행동할 계기가 될까요?"
        view = await turn(prior_changes({"decisions:reflection": "changed"}, narrowed),
                          answer="바뀐 시점에서 남은 논의를 이어가요.")
        settled, = view.working_context.ideas
        self.assertEqual((settled.id, settled.status, settled.author_evidence), (pending.id, "confirmed", confirmed))
        self.assertEqual(view.guidance.question, narrowed)

        await turn(guide(focus="reflection", context_updates=idea("pending", None, wording="피해를 확인한 뒤 협력한다.")),
                   scope="reflection", answer="What if they waited until after confirming the damage?")
        returned = await quiet_focus()
        self.assertEqual(returned.guidance.question, narrowed)
        self.assertIn(partial, returned.answers)
        self.assertIn(settled, returned.working_context.ideas)
        self.assertEqual([item for item in returned.working_context.ideas if item.status == "confirmed"], [settled])
        self.assertNotIn("근거가 바뀌었습니다", returned.notice or "")
        await turn(prior_changes({}, narrowed), answer="확정한 시점대로 남은 질문을 계속 다뤄요.")

        # A previously blank target and a concrete supporting field both
        # participate in the same version check. The field edit itself is local.
        written = "피해 확인 전 조류 관측이 협력의 계기가 된다."
        edit(kind="set-field", key=target, value=written)
        await turn(prior_changes({f"scope:{target}": "changed"}, readable=written),
                   answer="직접 쓴 내용을 확인해 주세요.")
        edit(kind="set-field", key=used, value="바람의 방향을 관찰했다.")
        dependent = {**offer, "value": "바람의 방향이 도움의 계기가 되는 과정을 탐구한다."}
        view = await turn(prior_changes({f"scope:{used}": "changed"}, readable="바람의 방향을 관찰했다.",
                                        proposal=dependent), answer="새 원문을 근거로 이어가요.")
        dependent_card = view.proposed_edit
        self.assertIsNotNone(dependent_card)
        await quiet_focus("reflection")
        edit(kind="delete-record", key=observation, confirmed=True)
        removed = await quiet_focus()
        unavailable_reason = f"{scope_label(used)}: 현재 원문 대상을 확인할 수 없습니다."
        self.assertIn(unavailable_reason, removed.notice)
        self.assertIsNone(removed.proposed_edit)
        expired, = (record for record in removed.proposal_history if record.id == dependent_card.id)
        self.assertEqual((expired.status, expired.edit.replacement), ("expired", dependent_card.replacement))
        self.assertEqual(expired.reason, unavailable_reason + " 이 제안을 반영할 수 없습니다. 현재 작업에서 새 제안을 요청하세요.")
        with self.assertRaisesRegex(OutlineStale, "확인할 수 없습니다"):
            help_.apply_edit(removed.revision, dependent_card.id, state_revision=removed.state_revision)
        blocked = await turn(prior_changes({f"scope:{used}": "unavailable"},
                                           proposal={**offer, "value": "없어진 관찰로 협력의 계기를 설명한다."}),
                             answer="빠진 근거가 있는지 알려 주세요.")
        self.assertEqual((blocked.proposed_edit, blocked.text, blocked.proposal_history),
                         (None, removed.text, removed.proposal_history))
        self.assertIn(unavailable_reason, blocked.notice)
        with self.assertRaises(OutlineUnavailable):
            await turn(guide(focus=target, question=question, continuity_basis=[f"scope:{used}"]))
        help_.discard(help_.view().revision)

    async def _exercise_structured_outline(self, session, provider, responses, guide, judgment) -> None:
        """Exercise field proposals, actual completeness and durable target identity."""
        from story_writing_agents.writing_outline import (
            OutlineError, OutlineHelp, OutlinePreset, OutlineStale, OutlineUnavailable, OutlineWritingStatus,
            inspect_outline,
        )

        from dataclasses import asdict
        from importlib.resources import files
        from story_writing_agents.writing_outline import _catalog

        source = json.loads(files(_catalog.__package__).joinpath("field_specs.json").read_text(encoding="utf-8"))
        runtime = {
            "version": _catalog.FIELD_SPEC_VERSION, "preset_sections": dict(_catalog.PRESET_SECTIONS),
            "sections": {key: asdict(rule) for key, rule in _catalog.SECTIONS.items()},
            "fixed_groups": {key: [asdict(rule) for rule in rules] for key, rules in _catalog.FIXED_GROUPS.items()},
            "policies": dict(_catalog.FIELD_POLICIES),
        }
        self.assertEqual(json.loads(json.dumps(runtime)), source)
        nodes = list(_catalog.SECTIONS.values())
        records = [record for section in nodes for record in section.records]
        groups = [group for group_list in _catalog.FIXED_GROUPS.values() for group in group_list]
        fields = list(_catalog.field_rules())
        self.assertEqual((len(nodes), len(records), len(groups), len(fields)), (19, 15, 4, 89))
        all_ids = [rule.id for rule in (*nodes, *records, *groups, *fields)]
        self.assertEqual(len(set(all_ids)), len(all_ids))

        def header(preset):
            return f"# 전체 개요\n\n- 기본 조합: {preset}\n- 개요 형식: 구조화 1\n"

        def queue(evidence=None, *, expected_dispositions=None, **kwargs):
            async def reply(request):
                if request.payload.get("structured_format"):
                    self.assertFalse(any(row.get("text") for row in request.payload["required"].values()))
                    self.assertNotIn("structured_catalog", request.payload)
                    rules = []
                    for path in ("outline/rules", "outline/optional-rules"):
                        rows = [json.loads(line) for line in plot_fixture_source(request, path).splitlines()]
                        if not rows:
                            continue
                        common, *details = rows
                        self.assertEqual(common["revision"], _catalog.FIELD_SPEC_REVISION)
                        self.assertEqual(common["policies"], source["policies"])
                        for line_number, row in enumerate(details, start=2):
                            location = request.reference_index.rule_ranges[row["id"]]
                            self.assertEqual((location.path, location.start_line, location.end_line),
                                             (path, line_number, line_number))
                        rules.extend(details)
                    provider_dispositions = request.output_schema["properties"]["todo_dispositions"]["properties"]
                    if expected_dispositions is not None:
                        self.assertEqual(set(provider_dispositions), set(expected_dispositions))
                    previous = plot_fixture_payload(request)["previous_review"] or {}
                    for todo in previous.get("todos", ()):
                        if todo.get("policy_version") and todo["issue_key"].startswith(("scope_excess.", "optional_omission.")):
                            self.assertNotIn(todo["id"], provider_dispositions)
                    expected_nodes = {}
                    for collection, omitted in ((nodes, ("records", "fields")), (records, ("fields",)),
                                                ((*groups, *fields), ())):
                        for rule in collection:
                            expected_nodes[rule.id] = {key: value for key, value in asdict(rule).items() if key not in omitted}
                    expected_nodes = json.loads(json.dumps(expected_nodes))
                    for rule in rules:
                        self.assertEqual(rule, expected_nodes[rule["id"]])
                    self.assertTrue(rules)
                assessment = {key: judgment((evidence or {}).get(key)) for key in request.payload["required"]}
                return guide(assessment, **kwargs)
            responses.append(reply)

        async def reject_wire(help_, focus, evidence=None, **kwargs):
            before = help_.view()
            queue(evidence, focus=focus, **kwargs)
            with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
                await help_.guide(before.revision, focus=focus)
            self.assertEqual(help_.view().text, before.text)
            self.assertEqual(help_.view().todos, before.todos)

        for preset, sections in (
            (OutlinePreset.NOVEL, ("work", "intent", "world", "characters", "conflicts", "plot", "ending")),
            (OutlinePreset.ESSAY, ("intent", "material", "experience", "emotion", "reflection", "flow", "essay_ending")),
            (OutlinePreset.COMMENTARY, ("intent", "background", "issue", "claim", "evidence", "counterarguments", "implications")),
        ):
            blank = OutlineHelp("", provider)
            self.assertIsNone(blank.view().preset)
            responses.append(guide(suggested_preset={"preset": preset.value, "reason": "Chosen form.", "proposal": None}))
            await blank.guide(blank.view().revision, "글의 중심 생각부터 정하자.")
            self.assertEqual(blank.view().text, "")
            responses.append(guide(suggested_preset={"preset": preset.value, "reason": "Confirmed form.", "proposal": None}))
            await blank.guide(blank.view().revision, "그 글 유형으로 진행하자.")
            self.assertEqual([todo.id for todo in blank.view().todos], ["structure:overall"])
            view = blank.open_preview(blank.view().revision, preset)
            self.assertIn("- 개요 형식: 구조화 1", view.text)
            states = {state.section: state for state in view.section_states}
            self.assertEqual({key for key in states if "/" not in key}, {"overall", *sections})
            self.assertIn("intent/f:theme", states)
            self.assertEqual(states["intent/f:intention"].content_status, "missing")
            self.assertTrue(states["intent/f:intention"].rule)
            self.assertTrue(states["overall"].actual_required_unmet)
            self.assertFalse(view.complete)
            blank.discard(blank.view().revision)

        theme = "두 표지가 자리를 공유하는 경험을 바꿉니다."
        conditional = OutlineHelp(header("에세이") + f"\n## 주제 및 기획 의도\n\n- 핵심 주제: {theme}\n", provider)
        initial = conditional.open_preview(conditional.view().revision)
        anchor = {"section": "intent/f:theme", "quote": theme}

        async def conditional_reply(request, *, status, gaps, tasks=()):
            dispositions = {key: {"disposition": "continuing", "reason": "Keep the existing work.", "evidence": None}
                            for key in request.output_schema["properties"]["todo_dispositions"]["properties"]}
            assessment = {key: judgment(theme if key == "intent" else None) for key in request.payload["required"]}
            result = plot_fixture_result(request, guide(assessment, todo_dispositions=dispositions, new_todos=list(tasks)))
            evaluation = result.response["evaluation"]
            field_roles = evaluation["quality_review"]["field_roles"]
            field_roles.update(status=status, conditional_gaps=gaps, work_refs=[f"issue:{task['issue_key']}" for task in tasks])
            if tasks:
                field_roles["anchors"].append({"section": "material", "quote": None})
            evaluation["scope_assessments"]["material"]["related_evidence"] = [anchor]
            return result

        responses.append(lambda request: conditional_reply(request, status="clear", gaps=[]))
        prior = await conditional.reevaluate(initial.revision, initial.state_revision)
        self.assertFalse(any(todo.scope in ("material", "flow") for todo in prior.todos))
        for status, scope, error in (("improvement", "material", "필드별 역할"),
                                     ("required", "intent/f:theme", "필드별 역할"),
                                     ("required", "material", "필드별 역할")):
            responses.append(lambda request: conditional_reply(request, status=status, gaps=[scope]))
            current = conditional.view()
            with self.assertRaisesRegex(OutlineError, error):
                await conditional.reevaluate(current.revision, current.state_revision)
            current = conditional.view()
            self.assertEqual((current.review.evaluation, current.todos), (prior.review.evaluation, prior.todos))
        material = {"issue_key": "quality.roles.material", "scope": "material", "importance": "required",
                    "task": "Define the marks' function as a central motif.", "reason": "The marks connect the observations.",
                    "related_sections": ["material"], "evidence": [anchor]}
        responses.append(lambda request: conditional_reply(request, status="required", gaps=["material"], tasks=[material]))
        done = await conditional.reevaluate(current.revision, current.state_revision)
        self.assertEqual(done.evaluation_state, "current")
        self.assertEqual([(todo.scope, todo.importance) for todo in done.todos if todo.scope in ("material", "flow")],
                         [("material", "required")])
        conditional.discard(done.revision)

        fresh = OutlineHelp("", provider)
        logline = "어린 여행자가 왕에게 도움을 청한다."
        values = dict.fromkeys((
            "title_status", "title", "main_genre", "sub_genres", "logline", "audience",
            "length_type", "composition", "estimated_length", "volumes", "episodes",
            "atmosphere", "emotion", "emotional_direction",
        ))
        values.update(main_genre="성장 모험 판타지", sub_genres="모험, 우화", logline=logline)
        unmarked = OutlineHelp("# 전체 개요\n\n- 기본 조합: 소설\n", provider)
        await reject_wire(unmarked, "intent", proposal={
            "operation": "create_section", "section": "work", "values": values, "reason": "Outside the requested section.",
        })
        queue(focus="intent", proposal={
            "operation": "create_section", "section": "intent", "reason": "Record the chosen theme.",
            "values": {"theme": "용기", "intention": "여정을 탐구한다.", "question": None,
                       "message": None, "reader_experience": None},
        })
        await unmarked.guide(unmarked.view().revision, focus="intent")
        view = unmarked.open_preview(unmarked.view().revision)
        unmarked.apply_edit(view.revision, view.proposed_edit.id)
        self.assertTrue(unmarked.view().structure.structured)
        self.assertIn("- 핵심 주제: 용기", unmarked.view().text)
        unmarked.discard(unmarked.view().revision)
        responses.append(guide(suggested_preset={"preset": "novel", "reason": "A fictional journey.", "proposal": {
            "operation": "create_section", "section": "work", "values": values, "reason": "Record the settled premise.",
        }}))
        await fresh.guide(fresh.view().revision, "성장 모험 판타지를 쓰겠다.")
        self.assertEqual(fresh.view().text, "")
        view = fresh.open_preview(fresh.view().revision, OutlinePreset.NOVEL)
        self.assertTrue(view.structure.structured)
        states = {state.section: state for state in view.section_states}
        self.assertEqual(states["work/f:main_genre"].parent, "work/g:genre")
        self.assertTrue(states["work/g:genre"].actual_required_unmet)
        proposed = view.proposed_edit
        self.assertIsNotNone(proposed)
        candidate = fresh.preview_edit(view.revision, view.state_revision, proposed.id)
        self.assertIn("- 개요 형식: 구조화 1", candidate)
        self.assertIn("- 주 장르: 성장 모험 판타지", candidate)
        self.assertIn(logline, candidate)
        self.assertNotIn(logline, view.text)
        fresh.apply_edit(view.revision, proposed.id)
        self.assertEqual(fresh.view().text, candidate)
        self.assertFalse(fresh.view().complete)

        title_group = "work/g:title"
        title_values = {"title_status": None, "title": None}
        group_proposal = {"operation": "create_group", "section": "work", "group": "title",
                          "values": title_values, "reason": "Establish the title group."}
        await reject_wire(fresh, title_group, {"work": logline}, proposal=group_proposal)
        await reject_wire(fresh, title_group, {"work": logline},
                          proposal={**group_proposal, "values": {**title_values, "title_status": "검토 중"}})
        queue({"work": logline}, focus=title_group,
              proposal={**group_proposal, "values": {**title_values, "title_status": "미정"}})
        await fresh.guide(fresh.view().revision, focus=title_group)
        view = fresh.view()
        self.assertEqual(view.proposed_edit.section, title_group)
        self.assertIn("- 상태: 미정", fresh.preview_edit(view.revision, view.state_revision, view.proposed_edit.id))
        fresh.apply_edit(view.revision, view.proposed_edit.id)
        candidate = fresh.view().text
        states = {state.section: state for state in fresh.view().section_states}
        self.assertFalse(states[title_group].actual_required_unmet)
        await reject_wire(fresh, "work/g:genre", {"work": logline}, proposal={
            "operation": "set_field", "target": "work/f:main_genre", "value": "판타지, 모험",
            "reason": "A main genre list is invalid.",
        })

        scope = "work/r:material:"
        await reject_wire(fresh, scope, {"work": logline}, proposal={
            "operation": "create_record", "section": "work", "kind": "material", "title": "드래곤",
            "values": {"name": None, "role": None}, "reason": "An empty record.",
        })
        queue({"work": logline}, focus=scope, proposal={
            "operation": "create_record", "section": "work", "kind": "material", "title": "드래곤",
            "values": {"name": "드래곤", "role": "여행의 매개"}, "reason": "Separate the chosen material.",
        })
        await fresh.guide(fresh.view().revision, focus=scope)
        view = fresh.view()
        proposed = view.proposed_edit
        self.assertIsNotNone(proposed)
        material_preview = fresh.preview_edit(view.revision, view.state_revision, proposed.id)
        self.assertIn("### 핵심 소재 — 드래곤", material_preview)
        self.assertIn("여행의 매개", material_preview)
        self.assertEqual(view.text, candidate)
        fresh.apply_edit(view.revision, proposed.id)
        self.assertEqual(fresh.view().text, material_preview)
        self.assertIn("work/r:material:드래곤/f:role", {item.section for item in fresh.view().section_states})
        optional = "work/f:audience"
        self.assertFalse(any(todo.scope == optional for todo in fresh.view().todos))
        await reject_wire(fresh, optional, {"work": logline}, proposal={
            "operation": "set_field", "target": optional, "value": None, "reason": "Clear an unwritten field.",
        })
        queue({"work": logline}, focus=optional, proposal={
            "operation": "set_field", "target": optional, "value": "모험을 좋아하는 독자.",
            "reason": "The writer chose an optional audience.",
        })
        await fresh.guide(fresh.view().revision, focus=optional)
        view = fresh.view()
        proposed = view.proposed_edit
        self.assertIsNotNone(proposed)
        self.assertIn("- 예상 독자층: 모험을 좋아하는 독자.", fresh.preview_edit(view.revision, view.state_revision, proposed.id))
        fresh.reject_edit(view.revision, view.state_revision, proposed.id)
        self.assertEqual(fresh.view().text, material_preview)
        group = "work/r:distinction:"
        queue({"work": logline}, focus=group, proposal={
            "operation": "create_record", "section": "work", "kind": "distinction", "title": "여정",
            "values": {"feature": "소년의 시점", "impact": None}, "reason": "An optional feature to develop later.",
        })
        await fresh.guide(fresh.view().revision, focus=group)
        view = fresh.view()
        fresh.apply_edit(view.revision, view.proposed_edit.id)
        queue({"work": logline})
        await fresh.reevaluate(fresh.view().revision, fresh.view().state_revision)
        material_preview = fresh.view().text
        impact = "work/r:distinction:여정/f:impact"
        self.assertFalse(fresh.view().structure.target(impact).has_content)
        self.assertFalse(any(todo.scope.startswith(group) and todo.importance == "required" for todo in fresh.view().todos))
        queue({"work": logline}, focus="work/f:main_genre", proposal={
            "operation": "set_field", "target": "work/f:logline", "value": "An unrelated edit.",
            "reason": "Outside the selected field.",
        })
        with self.assertRaises(OutlineError):
            await fresh.guide(fresh.view().revision, focus="work/f:main_genre")
        self.assertEqual(fresh.view().text, material_preview)
        foreign = {"operation": "create_section", "section": "reflection", "reason": "Writer chose another section.",
                   "values": {"thought": "여정을 돌아본다.", "connection": None,
                              "remaining_question": None, "attitude": None}}
        await reject_wire(fresh, None, {"work": logline}, proposal=foreign)
        before = fresh.view()
        for no_scope in ("성찰 항목과 지금 개요를 비교만 해 줘.", "성찰 항목을 추가하지 마."):
            queue({"work": logline}, proposal=foreign)
            view = await fresh.guide(fresh.view().revision, no_scope)
            self.assertEqual((view.text, view.preset, view.proposed_edit), (before.text, before.preset, None))
        outside_instruction = f"{_catalog.SECTIONS['emotion'].title} 항목은 참고만 해."
        wrong_scope = "성찰 항목을 추가해. " + outside_instruction
        queue({"work": logline}, proposal=foreign, author_scope={"scope": "emotion", "author_evidence": outside_instruction})
        view = await fresh.guide(fresh.view().revision, wrong_scope)
        self.assertEqual((view.text, view.preset, view.proposed_edit), (before.text, before.preset, None))
        author_scope = "성찰 항목도 추가하기로 했다."
        queue({"work": logline}, proposal=foreign, author_scope={"scope": "reflection", "author_evidence": author_scope})
        view = await fresh.guide(fresh.view().revision, author_scope)
        self.assertEqual((view.text, view.preset), (before.text, before.preset))
        self.assertIn("## 사유 및 성찰", fresh.preview_edit(view.revision, view.state_revision, view.proposed_edit.id))
        fresh.apply_edit(view.revision, view.proposed_edit.id)
        foreign_field = "reflection/f:connection"
        queue({"work": logline, "reflection": "여정을 돌아본다."}, focus=foreign_field, proposal={
            "operation": "set_field", "target": foreign_field, "value": "여정의 의미를 돌아본다.",
            "reason": "Develop the existing additional section.",
        })
        await fresh.guide(fresh.view().revision, focus=foreign_field)
        view = fresh.view()
        self.assertEqual(view.proposed_edit.section, foreign_field)
        fresh.reject_edit(view.revision, view.state_revision, view.proposed_edit.id)
        fresh.discard(fresh.view().revision)

        novel = header("소설") + (
            "\n## 작품 기본 정보\n\n- 주 장르: 판타지\n- 한 줄 줄거리: " + logline + "\n\n"
            "### 핵심 소재 — 드래곤\n\n- 소재명: 드래곤\n- 작품에서의 역할: 왕국의 위기를 상징한다.\n\n"
            "## 주제 및 창작 의도\n\n- 핵심 주제: 용기\n- 창작 의도: 책임의 의미를 탐구한다.\n\n"
            "## 주요 인물\n\n### 소년\n\n- 이름: 미정\n- 역할: 여행의 중심 인물.\n\n"
            "### 친구/동료~2:\n\n- 이름: 솔\n- 역할: 여행자를 지지한다.\n\n"
            "### 친구/동료~2:형\n\n- 이름: 아람\n- 역할: 동료를 돕는다.\n\n"
            "## 줄거리 전개\n\n### 출발\n\n- 핵심 내용: 원정을 시작한다.\n- 기능 또는 결과: 왕에게 도달한다.\n\n"
            "## 결말\n\n- 도달점: 왕에게 도움을 청한다.\n"
        )
        evidence = {"work": logline, "intent": "용기", "characters": "여행의 중심 인물.",
                    "plot": "원정을 시작한다.", "ending": "왕에게 도움을 청한다."}
        # Exercise the normal request path with the number of records observed
        # in the live boy-story acceptance outline and a large ordinary draft.
        context = "왕국의 위기와 인간 및 드래곤의 선택이 서로의 신뢰에 영향을 미친다. " * 5
        extra_people = "".join(f"### 동료 {index}\n\n- 이름: 인물{index}\n- 역할: {context}\n\n" for index in range(4))
        extra_plot = "".join(f"### 전개 {index}\n\n- 핵심 내용: {context}\n- 기능 또는 결과: {context}\n\n" for index in range(4))
        expanded = novel.replace("## 줄거리 전개", extra_people + "## 줄거리 전개").replace("## 결말", extra_plot + "## 결말")
        grown = OutlineHelp(expanded, provider)
        queue(evidence)
        await grown.reevaluate(grown.view().revision, grown.view().state_revision)
        self.assertEqual(grown.view().text, expanded)
        self.assertEqual(grown.view().evaluation_state, "current")
        from story_writing_agents.writing_outline import OutlineIdea, OutlineTodo, OutlineWorkingContext, _plot
        from story_writing_agents.writing_outline._assembly import source_units

        # Reference autonomy must not repeat the whole target enum in each
        # schema branch. This valid local GUIDE has more than 220 targets.
        actors_many = "".join(
            f"### A{number:02d}\n\n- 이름: 인물{number}\n- 역할: 여정을 돕는다.\n\n"
            for number in range(24)
        )
        many_text = novel.replace("## 줄거리 전개", actors_many + "## 줄거리 전개")
        many_structure = inspect_outline(many_text)
        request_many = _plot.guide_request(many_structure, many_text, (), "characters/r:character:", (),
                                           units=source_units(many_text, sentences=False))
        scope_group = "characters/r:character:"
        scope_leaf = scope_group + "A23/f:role"
        self.assertGreaterEqual(len(many_structure.targets), 220)
        from story_writing_agents.structured_output_validation import diagnose_value
        target_schema = {"$ref": "#/$defs/targetScope", "$defs": request_many.output_schema["$defs"]}
        self.assertEqual(diagnose_value(scope_group, target_schema), ())
        self.assertEqual(diagnose_value(scope_leaf, target_schema), ())
        self.assertIn(scope_leaf, request_many.output_schema["$defs"]["assessmentScope"]["enum"])
        self.assertTrue(diagnose_value(scope_group + "Unknown/f:role", target_schema))
        self.assertLessEqual(sum(len(values) for values in _plot._schema_enums(request_many.output_schema)),
                             _plot._MAX_SCHEMA_ENUM_VALUES)

        # Exercise a request with accumulated semantic work and confirmed ideas,
        # not only the first empty review.
        accumulated = replace(grown.view().review,
            todos=tuple(OutlineTodo(f"{index:032x}", f"check-{index}", "overall", (),
                                    f"Review the remaining question {index}.", "improvement", context, None)
                        for index in range(16)),
            working_context=OutlineWorkingContext(ideas=tuple(
                OutlineIdea(f"{index + 20:032x}", context, "confirmed", "Writer chose this.", "Writer chose this.")
                for index in range(10)
            )),
        )
        request = _plot.guide_request(grown.view().structure, expanded, (), None, (), review=accumulated,
                                      units=source_units(expanded, sentences=False), reevaluate=True)
        wire = json.dumps([request.payload, request.output_schema], ensure_ascii=False, separators=(",", ":")).encode()
        self.assertLessEqual(len(wire), 256 * 1024)
        self.assertLess(len(request.payload["previous_review"]["todos"]), 16)
        self.assertEqual(len(plot_fixture_payload(request)["previous_review"]["todos"]), 16)
        self.assertNotIn("editable_sources", request.payload)
        self.assertNotIn("targets", request.payload)
        self.assertEqual(set(request.payload["reference_catalog"]), {"sources"})
        self.assertEqual(len(request.payload["previous_review"]["working_context"]["ideas"]), 10)
        # The model can locate a particular historic TODO or independent scope
        # review without reading the entire retained review document.
        index_rows = [json.loads(row) for row in plot_fixture_source(request, "outline/index").splitlines()]
        index_groups = index_rows[0]["groups"]
        self.assertEqual(index_groups["todos"]["start_line"], 2)
        todo_span = index_groups["todos"]
        todo_rows = index_rows[todo_span["start_line"] - 1:todo_span["end_line"]]
        self.assertEqual({row["todo_id"] for row in todo_rows}, {todo.id for todo in accumulated.todos})
        last_todo, = (row for row in todo_rows if row["todo_id"] == accumulated.todos[-1].id)
        self.assertEqual(last_todo["issue_key"], accumulated.todos[-1].issue_key)
        self.assertFalse(last_todo["resolved"])
        scope_span = index_groups["scope_reviews"]
        scope_rows = index_rows[scope_span["start_line"] - 1:scope_span["end_line"]]
        self.assertEqual({row["scope_review"] for row in scope_rows},
                         {row.assessment.section for row in accumulated.scope_reviews})
        from story_writing_agents.advisory_native_read import NativeReadInvocation, NativeVirtualSnapshot, NativeReadRequest
        from story_writing_agents.writing_artifacts import ArtifactLineRange, MAX_REFERENCE_UTF8_BYTES
        review_ref, = (item for item in request.references if item.path == "outline/review")
        with NativeReadInvocation.capture_virtual((NativeVirtualSnapshot(review_ref.path, review_ref.text.encode()),),
                                                  max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES) as invocation:
            review_source, = invocation.approved_sources
            for read_id, row in zip(invocation.read_ids, (last_todo, scope_rows[0])):
                location = row["location"]
                self.assertEqual(location["path"], review_ref.path)
                data = invocation.serve(NativeReadRequest(read_id, review_source.source_id,
                                                          ArtifactLineRange(location["start_line"], location["end_line"])))
                observed = json.loads(data.split("\n", 1)[1].replace("\n", ""))
                if "todo_id" in row:
                    expected = next(item for item in plot_fixture_payload(request)["previous_review"]["todos"]
                                    if item["id"] == row["todo_id"])
                else:
                    expected = next(item for item in plot_fixture_payload(request)["previous_review"]["scope_reviews"]
                                    if item["assessment"]["section"] == row["scope_review"])
                self.assertEqual(observed, expected)
        grown.discard(grown.view().revision)

        completed_novel = novel.replace("- 이름: 미정", "- 이름: 테오", 1)
        for title_fields, locally_complete in (
            ("- 상태: 미정\n", True),
            ("- 상태: 가제\n", False),
            ("- 상태: 확정\n", False),
            ("- 상태: 미정\n- 작품명: 붉은 날개 아래\n", False),
            ("- 작품명: 붉은 날개 아래\n", False),
            ("- 상태: 가제\n- 작품명: 붉은 날개 아래\n", True),
            ("- 상태: 확정\n- 작품명: 붉은 날개 아래\n", True),
            ("- 상태: 확정\n- 작품명: 미정\n", True),
        ):
            title_case = OutlineHelp(completed_novel.replace("- 주 장르: 판타지", title_fields + "- 주 장르: 판타지"), provider)
            title_quotes = {**evidence, "work/f:title": "미정"} if "- 작품명: 미정" in title_fields else evidence
            queue(title_quotes)
            await title_case.reevaluate(title_case.view().revision, title_case.view().state_revision)
            view = title_case.view()
            self.assertEqual(view.required_remaining, 0)
            self.assertFalse(view.actual_required_unmet)
            title_state = next(state for state in view.section_states if state.section == "work/g:title")
            self.assertEqual(title_state.counts.improvement_remaining == 0, locally_complete, title_fields)
            if "- 작품명: 미정" in title_fields:
                title = view.structure.target("work/f:title")
                observed = next(row.assessment for row in view.review.scope_reviews if row.assessment.section == "work/f:title")
                self.assertEqual((title.has_content, observed.satisfied, observed.evidence), (True, True, "미정"))
            title_case.discard(view.revision)

        missing_genre = "work/f:main_genre"
        genre_check = OutlineHelp(completed_novel.replace("- 주 장르: 판타지", "- 주 장르:"), provider)
        before = genre_check.open_preview(genre_check.view().revision)
        self.assertEqual(before.structure.structural_status(missing_genre), "empty")

        async def unrelated_genre(request):
            assessments = {key: judgment(evidence.get(key)) for key in request.payload["required"]}
            result = plot_fixture_result(request, guide(assessments, todo_dispositions={}))
            result.response["evaluation"]["quality_review"]["core_connections"].update(
                status="required", anchors=[{"section": missing_genre, "quote": None}], missing_scopes=[missing_genre],
            )
            return result

        responses.append(unrelated_genre)
        with self.assertRaisesRegex(OutlineError, "핵심 연결"):
            await genre_check.reevaluate(before.revision, before.state_revision)
        self.assertEqual((genre_check.view().text, genre_check.view().review.evaluation, genre_check.view().todos),
                         (before.text, before.review.evaluation, before.todos))
        genre_check.discard(before.revision)

        group = "characters/r:character:"
        pre_characters, _, after_heading = completed_novel.partition("## 주요 인물")
        _, plot_heading, rest = after_heading.partition("## 줄거리 전개")
        group_draft = pre_characters + plot_heading + rest
        group_check = OutlineHelp(group_draft, provider)
        before = group_check.open_preview(group_check.view().revision)
        group_evidence = {**evidence, "characters": None}
        queue(group_evidence)
        before = await group_check.reevaluate(before.revision, before.state_revision)
        group_todo, = (todo for todo in before.todos if todo.scope == group and todo.importance == "required")
        self.assertEqual((before.structure.target(group).has_content, group_todo.status.value), (False, "open"))
        before = group_check.decide_todo(before.revision, before.state_revision, group_todo.id, "excluded",
                                        "Keep the character work closed for now.")
        excluded = next(todo for todo in before.todos if todo.id == group_todo.id)

        async def missing_group(request):
            assessments = {key: judgment(group_evidence.get(key)) for key in request.payload["required"]}
            result = plot_fixture_result(request, guide(assessments, todo_dispositions={}))
            evaluation = result.response["evaluation"]
            self.assertNotIn(group, evaluation["scope_assessments"])
            evaluation["quality_review"]["field_roles"].update(
                status="required", anchors=[{"section": group, "quote": None}], missing_scopes=[group],
            )
            return result

        responses.append(missing_group)
        updated = await group_check.reevaluate(before.revision, before.state_revision)
        preserved, = (todo for todo in updated.todos if todo.scope == group)
        self.assertEqual((updated.evaluation_state, updated.text, preserved.id, preserved.status.value),
                         ("current", group_draft, group_todo.id, "excluded"))
        self.assertEqual((preserved.author_decision, preserved.decision_history),
                         (excluded.author_decision, excluded.decision_history))
        self.assertTrue(updated.actual_required_unmet)
        self.assertEqual(updated.required_remaining, 0)
        self.assertIn("필수 결손", updated.review.evaluation.detail_observation)
        group_check.discard(updated.revision)

        name = "characters/r:character:소년/f:name"
        from story_writing_agents.writing_outline._review import OutlineAssessment, OutlineEvidenceQuote, _structural_todos

        plot_quote, ending_quote = evidence["plot"], evidence["ending"]
        contradiction = OutlineTodo("cross", "cross-conflict", "overall", ("plot", "ending"),
                                    "Reconcile the outcome.", "required", "Contradiction.", (
                                        OutlineEvidenceQuote("plot", plot_quote), OutlineEvidenceQuote("ending", ending_quote),
                                    ))
        judgments = (OutlineAssessment("plot", False, "Contradiction.", plot_quote),
                     OutlineAssessment("ending", False, "Contradiction.", ending_quote))
        structure = inspect_outline(novel)
        structural = _structural_todos(structure, judgments, (contradiction,))
        self.assertEqual({todo.scope for todo in structural if todo.importance == "required"}, {name})
        separate = (replace(judgments[0], evidence="왕에게 도달한다."), judgments[1])
        self.assertEqual({todo.scope for todo in _structural_todos(structure, separate, (contradiction,))
                          if todo.importance == "required"}, {name, "plot"})
        other_record = "characters/r:character:친구~1동료~02:"
        other = other_record + "/f:name"
        duplicate = inspect_outline(novel.replace("- 주 장르: 판타지", "- 주 장르: 판타지\n- 주 장르: 모험"))
        self.assertTrue(duplicate.problems)
        self.assertFalse(duplicate.target("work/f:main_genre").has_content)
        two_genres = novel.replace("- 주 장르: 판타지", "- 주 장르: 판타지, 모험")
        repair = OutlineHelp(two_genres, provider)
        self.assertFalse(repair.view().structure.target("work/f:main_genre").has_content)
        queue(evidence, focus="work/f:main_genre", proposal={
            "operation": "set_field", "target": "work/f:main_genre", "value": "판타지", "reason": "Choose a single main genre.",
        })
        await repair.guide(repair.view().revision, focus="work/f:main_genre")
        view = repair.open_preview(repair.view().revision)
        proposed = view.proposed_edit
        self.assertEqual(repair.preview_edit(view.revision, view.state_revision, proposed.id), novel)
        repair.apply_edit(view.revision, proposed.id)
        self.assertTrue(repair.view().structure.target("work/f:main_genre").has_content)
        queue(evidence, focus=other_record, proposal={
            "operation": "set_field", "target": other_record + "형/f:name", "value": "솔",
            "reason": "An edit to a similarly prefixed but unselected record.",
        })
        with self.assertRaises(OutlineError):
            await repair.guide(repair.view().revision, focus=other_record)
        self.assertEqual(repair.view().text, novel)
        for value in ("소년", None):
            queue(evidence, focus=name, proposal={
                "operation": "set_field", "target": name, "value": value, "reason": "Keep the name undecided.",
            })
            await repair.guide(repair.view().revision, focus=name)
            view = repair.view()
            repair.apply_edit(view.revision, view.proposed_edit.id)
            self.assertFalse(repair.view().structure.target(name).has_content)
            self.assertTrue(repair.view().actual_required_unmet)
        self.assertIsNone(repair.view().structure.target(name).start)
        repair.discard(repair.view().revision)
        helper = session.open_outline_help(novel)
        self.assertFalse(helper.view().structure.problems)
        queue(evidence)
        await helper.reevaluate(helper.view().revision, helper.view().state_revision)
        queue(evidence, focus=name)
        await helper.guide(helper.view().revision, focus=name)
        view = helper.view()
        states = {state.section: state for state in view.section_states}
        self.assertIn(other, states)
        missing, = (todo for todo in view.todos if todo.scope == name and todo.importance == "required")
        self.assertEqual(view.required_remaining, 1)
        self.assertTrue(view.actual_required_unmet)
        self.assertEqual(states["characters"].counts.required_remaining, 1)
        self.assertEqual(states["overall"].counts.required_remaining, 1)
        self.assertFalse(view.complete)
        for action in ("deferred", "completed", "excluded", "reopen", "excluded"):
            view = helper.view()
            helper.decide_todo(view.revision, view.state_revision, missing.id, action, "작가의 작업 결정.")
            self.assertFalse(helper.view().complete)
            if action == "reopen":
                self.assertIsNone(helper.view().notice)
        self.assertEqual(helper.view().required_remaining, 0)
        self.assertTrue(helper.view().actual_required_unmet)
        self.assertEqual(helper.view().status, OutlineWritingStatus.IN_PROGRESS)
        self.assertIn("재평가", helper.view().notice)

        view = helper.view()
        queue(evidence, focus=name, new_todos=[{
            "issue_key": "wrong-field", "scope": other, "related_sections": [other],
            "task": "Verify the name.", "importance": "required", "reason": "A fabricated field citation.",
            "evidence": [{"section": other, "quote": "여행자를 지지한다."}],
        }])
        with self.assertRaises(OutlineError):
            await helper.reevaluate(view.revision, view.state_revision)
        self.assertEqual(helper.view().todos, view.todos)
        self.assertEqual(helper.view().text, novel)
        prior = helper.view()
        helper.leave(prior.revision, prior.state_revision)
        helper = session.open_outline_help(novel)
        self.assertEqual(helper.view().todos, prior.todos)
        self.assertEqual(helper.view().current_section, name)
        self.assertFalse(helper.view().complete)

        choice = "이름 없이 소년이라는 호칭만 쓰기로 했다. 이름보다 여정에 집중한다."
        value = "의도적으로 이름 없음 — 호칭: 소년 — 사유: 이름보다 여정에 집중한다."
        proposal = {"operation": "set_field", "target": name, "value": value, "reason": "Apply the author's choice."}
        queue(evidence, focus=name, proposal=proposal, context_updates={
            "intent": None, "ideas": [{"idea_id": None, "text": value, "status": "confirmed",
                                     "reason": "Author chose anonymity.", "author_evidence": choice}],
            "existing_ideas": {}, "open_questions": [], "next_direction": None,
        })
        await helper.guide(helper.view().revision, choice, focus=name)
        view = helper.open_preview(helper.view().revision)
        proposed = view.proposed_edit
        self.assertIsNotNone(proposed)
        revised = novel.replace("- 이름: 미정", f"- 이름: {value}", 1)
        self.assertEqual(helper.preview_edit(view.revision, view.state_revision, proposed.id), revised)
        self.assertEqual(view.text, novel)
        helper.apply_edit(view.revision, proposed.id)
        self.assertEqual(helper.view().text, revised)
        with self.assertRaises(OutlineStale):
            helper.apply_edit(helper.view().revision, proposed.id)
        queue(evidence, focus=name)
        view = helper.view()
        await helper.reevaluate(view.revision, view.state_revision)
        self.assertTrue(helper.view().complete)
        self.assertEqual(helper.view().required_remaining, 0)
        self.assertFalse(helper.view().actual_required_unmet)
        start = revised.index("### 소년")
        middle = revised.index("### 친구/동료~2:")
        end = revised.index("## 줄거리 전개")
        reordered = (revised[:start] + revised[middle:end] + revised[start:middle] + revised[end:]).replace(
            f"- 이름: {value}", "- 이름: 솔"
        )
        view = helper.view()
        helper.edit(view.revision, reordered)
        queue(evidence, focus=name)
        await helper.reevaluate(helper.view().revision, helper.view().state_revision)
        self.assertTrue(helper.view().complete)
        self.assertIn(other, {item.section for item in helper.view().section_states})
        retained = next(todo for todo in helper.view().todos if todo.id == missing.id)
        self.assertEqual(retained.author_decision.action, "excluded")
        renamed = reordered.replace("### 소년\n\n- 이름: 솔", "### 다른 소년\n\n- 이름: 미정")
        helper.edit(helper.view().revision, renamed)
        new_name = "characters/r:character:다른 소년/f:name"
        queue(evidence, focus=new_name)
        await helper.guide(helper.view().revision, focus=new_name)
        new_task, = (todo for todo in helper.view().todos if todo.scope == new_name and todo.importance == "required")
        self.assertNotEqual(new_task.id, missing.id)
        self.assertIsNone(new_task.author_decision)
        self.assertFalse(helper.view().complete)
        raw_reused = renamed.replace("## 줄거리 전개", "### 소년\n\n- 이름: 미정\n- 역할: 새 기록.\n\n## 줄거리 전개", 1)
        helper.edit(helper.view().revision, raw_reused)
        queue(evidence, focus=name)
        await helper.guide(helper.view().revision, focus=name)
        reused = helper.view()
        self.assertTrue(reused.actual_required_unmet)
        self.assertTrue(any(todo.scope == name and todo.importance == "required" and todo.author_decision is None
                            for todo in reused.todos))
        self.assertFalse(any(todo.scope == name and todo.author_decision is not None for todo in reused.todos))
        helper.discard(helper.view().revision)

        actor_line = "붉은 용왕이 통로를 봉쇄하고 대장장이 라온이 길을 열어 원정의 방향을 바꾼다."
        actors = OutlineHelp(revised.replace("원정을 시작한다.", actor_line), provider)
        actor_evidence = {**evidence, "characters": None, "plot": actor_line}
        actor_group = "characters/r:character:"
        plot_field = "plot/r:event:출발/f:content"
        shared_quote = [{"section": plot_field, "quote": actor_line}]
        absent_actors = [{"issue_key": key, "scope": actor_group, "related_sections": [plot_field],
                          "task": task, "importance": "required", "reason": "A consequential actor needs a record.",
                          "evidence": shared_quote}
                         for key, task in (("missing dragon ruler", "Develop the independent dragon ruler."),
                                           ("missing smith", "Develop the smith Raon."))]
        queue(actor_evidence, new_todos=absent_actors)
        await actors.reevaluate(actors.view().revision, actors.view().state_revision)
        view = actors.view()
        self.assertEqual({todo.issue_key for todo in view.todos}, {item["issue_key"] for item in absent_actors})
        states = {state.section: state for state in view.section_states}
        for scope in (actor_group, "characters", "overall"):
            self.assertEqual(states[scope].counts.required_remaining, 2)
        self.assertFalse(view.complete)
        pending = {todo.issue_key: todo for todo in view.todos}
        from story_writing_agents.writing_outline._review import _scope_version
        original_structure = view.structure
        group_version = _scope_version(original_structure, actor_group)
        self.assertEqual(dict(pending["missing dragon ruler"].basis_sources)[actor_group], group_version)
        field_version = _scope_version(original_structure, plot_field)
        changed_value = inspect_outline(view.text.replace("여행자를 지지한다.", "여행자의 탈출을 돕는다.", 1))
        self.assertNotEqual(_scope_version(changed_value, actor_group), group_version)
        self.assertEqual(_scope_version(changed_value, plot_field), field_version)
        independent_child = actor_group + "소년/f:role"
        self.assertEqual(_scope_version(changed_value, independent_child),
                         _scope_version(original_structure, independent_child))
        start = view.text.index("### 소년")
        middle = view.text.index("### 친구/동료~2:")
        end = view.text.index("## 줄거리 전개")
        changed_order = inspect_outline(view.text[:start] + view.text[middle:end] + view.text[start:middle] + view.text[end:])
        self.assertNotEqual(_scope_version(changed_order, actor_group), group_version)
        self.assertEqual(_scope_version(changed_order, plot_field), field_version)

        def actor_count(structure):
            return sum(item.kind == "record" and item.key.startswith(actor_group) for item in structure.targets)

        one_actor = inspect_outline(view.text[:middle] + view.text[end:])
        self.assertEqual((actor_count(one_actor), actor_count(original_structure)), (1, 3))
        self.assertNotEqual(_scope_version(one_actor, actor_group), group_version)
        next_actor = view.text.index("### 친구/동료~2:형")
        deleted = inspect_outline(view.text[:middle] + view.text[next_actor:])
        self.assertEqual(actor_count(deleted), 2)
        self.assertNotEqual(_scope_version(deleted, actor_group), group_version)
        substituted = inspect_outline(view.text.replace("### 친구/동료~2:", "### 새로운 동료", 1))
        self.assertEqual(actor_count(substituted), 3)
        self.assertNotEqual(_scope_version(substituted, actor_group), group_version)
        for changed_members in (one_actor, deleted, substituted):
            self.assertEqual(_scope_version(changed_members, independent_child),
                             _scope_version(original_structure, independent_child))

        # A prior version computed without ordered member data is historic
        # evidence, not a current independent group-dependent judgment.
        from story_writing_agents.writing_outline._review import _scope_review_status, text_digest
        group_target = original_structure.target(actor_group)
        legacy_digest = text_digest(repr((original_structure.preset, original_structure.structural_status(actor_group),
                                          group_target.need, original_structure.scope_text(actor_group))))
        child_review = next(row for row in view.review.scope_reviews if row.assessment.section == independent_child)
        legacy_child = replace(child_review, source_versions=((actor_group, legacy_digest),))
        legacy_review = replace(view.review, scope_reviews=tuple(
            legacy_child if row.assessment.section == independent_child else row for row in view.review.scope_reviews))
        state, retained, _ = _scope_review_status(legacy_review, original_structure, independent_child, current=True)
        self.assertEqual((state, retained), ("stale", legacy_child))
        independent_state, retained, _ = _scope_review_status(view.review, changed_value, independent_child, current=False)
        self.assertEqual((independent_state, retained), ("previous", child_review))
        actor_values = dict.fromkeys(("name", "role", "goal", "motivation", "relationship",
                                     "identity", "change", "additional_traits"))
        actor_values.update(name="루온", role="통로를 막아 원정의 방향을 바꾼다.")
        queue(actor_evidence, focus=actor_group, proposal={
            "operation": "create_record", "section": "characters", "kind": "character", "title": "붉은 용왕",
            "values": actor_values, "reason": "Develop the independent actor.",
        })
        await actors.guide(actors.view().revision, focus=actor_group)
        view = actors.open_preview(actors.view().revision)
        actors.apply_edit(view.revision, view.proposed_edit.id)
        ruler_field = actor_group + "붉은 용왕/f:role"
        changed = actors.view().structure
        self.assertNotEqual(_scope_version(changed, actor_group), group_version)
        self.assertEqual(_scope_version(changed, plot_field), field_version)
        from story_writing_agents.writing_outline._references import OutlineProviderResult

        async def actor_feedback(request):
            self.assertEqual(request.phase, "guide")
            self.assertIn(ruler_field, request.reference_index.draft_ranges)
            self.assertIn(plot_field, request.reference_index.rule_ranges)
            self.assertIn("ending", request.reference_index.draft_ranges)
            self.assertIn("ending", request.reference_index.rule_ranges)
            self.assertNotIn(actor_line, json.dumps(request.payload, ensure_ascii=False))
            reply = guide(todo_dispositions={
                identity: None for identity in request.output_schema["properties"]["todo_dispositions"]["properties"]
            })
            reply["todo_dispositions"].update({
                pending["missing dragon ruler"].id: {
                    "disposition": "resolved", "reason": "The ruler's record exists.",
                    "evidence": [{"section": ruler_field, "quote": actor_values["role"]}]},
                pending["missing smith"].id: {"disposition": "continuing", "reason": "The smith's record is still absent.",
                                             "evidence": shared_quote},
            })
            # Valid exact child evidence is sufficient for group resolution.
            # No related-field rule receipt is needed (AC-44 / AC-46-53).
            return OutlineProviderResult(plot_fixture_reply(request, reply), ())

        responses.append(actor_feedback)
        view = actors.view()
        await actors.follow_up(view.revision, view.state_revision)
        view = actors.view()
        self.assertEqual({todo.issue_key: todo.resolved for todo in view.todos},
                         {"missing dragon ruler": True, "missing smith": False})
        self.assertEqual(view.required_remaining, 1)
        self.assertFalse(view.complete)
        actors.discard(view.revision)

        essay = header("에세이") + (
            "\n## 주제 및 창작 의도\n\n- 핵심 주제: 주의 깊은 삶\n- 창작 의도: 일상을 돌아본다.\n\n"
            "## 경험 및 관찰\n\n### 산책\n\n- 대상 및 상황: 아침 산책.\n- 주목한 내용: 새의 노랫소리.\n\n"
            "## 사유 및 성찰\n\n- 중심 생각: 작은 일에 감사한다.\n"
            "- 경험·관찰과의 연결: 익숙한 길의 소리를 새롭게 들었다.\n"
        )
        essay_help = OutlineHelp(essay, provider)
        essay_evidence = {"intent": "주의 깊은 삶", "experience": "새의 노랫소리.", "reflection": "작은 일에 감사한다."}
        queue(essay_evidence)
        await essay_help.reevaluate(essay_help.view().revision, essay_help.view().state_revision)
        self.assertTrue(essay_help.view().complete)
        self.assertFalse(essay_help.view().todos)
        raw_answer = "나중에 분류할 관찰 메모."
        queue(essay_evidence)
        await essay_help.guide(essay_help.view().revision, raw_answer)
        view = essay_help.open_preview(essay_help.view().revision)
        answer_id = view.answers[-1].id
        responses.append({"placements": {answer_id: {"section": "experience", "detail": "존재하지 않는 기록"}}})
        with self.assertRaises(OutlineUnavailable):
            await essay_help.add_answers(view.revision, (answer_id,))
        self.assertEqual(essay_help.view().text, essay)
        responses.append({"placements": {answer_id: {"section": "experience", "detail": "산책"}}})
        await essay_help.add_answers(essay_help.view().revision, (answer_id,))
        self.assertEqual(essay_help.view().text.count(raw_answer), 1)
        observed = "experience/r:observation:산책/f:observation"
        self.assertEqual(essay_help.view().structure.target(observed).text, "새의 노랫소리.")
        queue(essay_evidence)
        view = essay_help.view()
        await essay_help.reevaluate(view.revision, view.state_revision)
        view = essay_help.view()
        raw, = view.todos
        self.assertTrue(raw.id.startswith("structure:raw:"))
        self.assertEqual(raw.importance, "improvement")
        self.assertTrue(view.complete)
        self.assertFalse(view.actual_required_unmet)
        essay_help.discard(essay_help.view().revision)

        decision_help = OutlineHelp(essay, provider)
        decision_scope = "intent/f:intention"
        decision_evidence = [{"section": decision_scope, "quote": "일상을 돌아본다."}]
        queue(essay_evidence, new_todos=[{
            "issue_key": "creative-purpose", "scope": decision_scope, "related_sections": [decision_scope],
            "task": "Choose the creative purpose.", "importance": "required", "work_type": "decision",
            "reason": "Confirm the existing stated purpose.", "evidence": decision_evidence,
        }])
        view = decision_help.view()
        await decision_help.reevaluate(view.revision, view.state_revision)
        view = decision_help.view()
        decision, = view.todos
        self.assertEqual((decision.work_type, decision.resolved), ("decision", False))
        queue(essay_evidence, todo_dispositions={decision.id: {
            "disposition": "resolved", "reason": "The purpose is already explicit.", "evidence": decision_evidence,
        }})
        await decision_help.reevaluate(view.revision, view.state_revision)
        view = decision_help.view()
        self.assertEqual(view.text, essay)
        self.assertTrue(view.todos[0].resolved)
        self.assertTrue(view.complete)
        decision_help.discard(view.revision)

        await self._exercise_field_policy(session, provider, queue, reject_wire, essay, essay_evidence)

        commentary = header("논평") + (
            "\n## 주제 및 창작 의도\n\n- 핵심 주제: 도서관 접근성\n- 창작 의도: 야간 이용을 검토한다.\n\n"
            "## 논평 대상 및 배경\n\n- 논평 대상: 열람 시간.\n- 논평 범위: 지역 도서관.\n\n"
            "## 핵심 쟁점\n\n### 야간 이용\n\n- 판단할 문제: 개관 시간.\n- 쟁점의 중요성: 독서 기회.\n\n"
            "## 주장 및 판단 기준\n\n### 접근성\n\n- 중심 주장: 열람 시간을 늘려야 한다.\n- 관련 쟁점: 야간 이용.\n\n"
            "## 근거 및 논증\n\n### 통계\n\n- 근거의 요지: 조사에서 야간 수요가 증가했다.\n"
            "- 관련 주장: 접근성.\n- 논리적 연결: 더 많은 이용 기회를 제공한다.\n"
        )
        evidence_key = "evidence/r:evidence:통계/"
        missing_keys = tuple(evidence_key + "f:" + field for field in ("source", "applicability"))
        commentary_help = OutlineHelp(commentary, provider)
        commentary_evidence = {"intent": "도서관 접근성", "background": "열람 시간.", "issue": "개관 시간.",
                               "claim": "열람 시간을 늘려야 한다.", "evidence": "조사에서 야간 수요가 증가했다."}
        conditional = [{"issue_key": field, "scope": key, "related_sections": [evidence_key.rstrip("/")],
                        "task": field, "importance": "required", "reason": "외부 조사에 의존한다.",
                        "evidence": [{"section": evidence_key + "f:summary", "quote": "조사에서 야간 수요가 증가했다."}]}
                       for field, key in zip(("source", "applicability"), missing_keys)]
        await reject_wire(commentary_help, None, commentary_evidence,
                          new_todos=[{**conditional[0], "evidence": "조사에서 야간 수요가 증가했다."}])
        queue(commentary_evidence, new_todos=conditional)
        await commentary_help.reevaluate(commentary_help.view().revision, commentary_help.view().state_revision)
        self.assertEqual({todo.scope for todo in commentary_help.view().todos if todo.importance == "required"},
                         set(missing_keys))
        self.assertFalse(commentary_help.view().complete)
        tasks = {todo.scope: todo for todo in commentary_help.view().todos}
        source_task = tasks[missing_keys[0]]
        dispositions = {todo.id: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                        for todo in tasks.values()}
        before = commentary_help.view()
        queue(commentary_evidence, todo_dispositions={
            **dispositions, source_task.id: {**dispositions[source_task.id], "disposition": "resolved"},
        })
        with self.assertRaisesRegex(OutlineUnavailable, "invalid outline response"):
            await commentary_help.reevaluate(before.revision, before.state_revision)
        self.assertEqual(commentary_help.view().text, before.text)
        self.assertEqual(commentary_help.view().todos, before.todos)
        await reject_wire(commentary_help, None, commentary_evidence, todo_dispositions={
            **dispositions, source_task.id: {**dispositions[source_task.id],
                "evidence": [{"section": "intent/f:theme", "quote": "도서관 접근성"}]},
        })
        descendant = evidence_key + "f:claim"
        queue(commentary_evidence, todo_dispositions={
            **dispositions, source_task.id: {**dispositions[source_task.id],
                "evidence": [{"section": descendant, "quote": "접근성."}]},
        })
        await commentary_help.reevaluate(commentary_help.view().revision, commentary_help.view().state_revision)
        self.assertIn(descendant, next(todo for todo in commentary_help.view().todos
                                       if todo.id == source_task.id).related_sections)
        for task in commentary_help.view().todos:
            view = commentary_help.view()
            commentary_help.decide_todo(view.revision, view.state_revision, task.id, "excluded", "Review choice.")
        self.assertEqual(commentary_help.view().required_remaining, 0)
        self.assertFalse(commentary_help.view().complete)
        before = commentary_help.view()
        queue(commentary_evidence, focus=missing_keys[0], expected_dispositions=dispositions, todo_dispositions=dispositions, proposal={
            "operation": "set_field", "target": missing_keys[0], "value": "작가가 제공한 도서관 이용 조사.",
            "reason": "Record the specified source.",
        })
        await commentary_help.guide(before.revision, focus=missing_keys[0])
        view = commentary_help.open_preview(commentary_help.view().revision)
        self.assertEqual(view.todos, before.todos)
        self.assertIsNotNone(view.proposed_edit, view.notice)
        commentary_help.apply_edit(view.revision, view.proposed_edit.id)
        queue(commentary_evidence, todo_dispositions={
            **dispositions, source_task.id: {**dispositions[source_task.id], "disposition": "resolved",
                "evidence": [{"section": missing_keys[0], "quote": "작가가 제공한 도서관 이용 조사."}]},
        })
        view = commentary_help.view()
        await commentary_help.reevaluate(view.revision, view.state_revision)
        self.assertTrue(next(todo for todo in commentary_help.view().todos if todo.id == source_task.id).resolved)
        self.assertTrue(commentary_help.view().actual_required_unmet)
        commentary_help.discard(commentary_help.view().revision)

        legacy = (
            "# 전체 개요\n\n- 기본 조합: 소설\n\n## 주제 및 기획 의도\n\n"
            "평범한 여행자의 선택.\n\n- 아직 이름을 정하지 않았다.\n\n"
            "| 항목 | 메모 |\n| --- | --- |\n| 결말 | 미정 |\n\n> 보존할 원문.\n"
            "\n### 자유 메모\n\n책임의 의미.\n"
        )
        migration = session.open_outline_help(legacy)
        upgrade = {"operation": "upgrade_structure", "reason": "Keep the original and enable field work."}
        queue({"intent": "평범한 여행자의 선택."}, proposal=upgrade)
        await migration.guide(migration.view().revision)
        view = migration.open_preview(migration.view().revision)
        self.assertEqual(view.text, legacy)
        proposed = view.proposed_edit
        self.assertIsNotNone(proposed)
        preview = migration.preview_edit(view.revision, view.state_revision, proposed.id)
        self.assertIn("- 개요 형식: 구조화 1", preview)
        self.assertIn("## 주제 및 창작 의도", preview)
        self.assertIn(legacy.split("## 주제 및 기획 의도\n", 1)[1], preview)
        migration.reject_edit(view.revision, view.state_revision, proposed.id)
        self.assertEqual(migration.view().text, legacy)
        queue({"intent": "평범한 여행자의 선택."}, proposal=upgrade)
        await migration.guide(migration.view().revision, "Reconsider the earlier structured conversion.")
        view = migration.view()
        migration.apply_edit(view.revision, view.proposed_edit.id)
        self.assertEqual(migration.view().text, preview)
        self.assertFalse(migration.view().structure.target("intent/f:theme").has_content)
        queue({"intent": "평범한 여행자의 선택."}, focus="intent")
        await migration.guide(migration.view().revision, focus="intent")
        view = migration.view()
        raw, = (todo for todo in view.todos if todo.id == "structure:raw:intent")
        self.assertEqual(raw.importance, "improvement")
        migration.decide_todo(view.revision, view.state_revision, raw.id, "deferred", "Review the original later.")
        prior = migration.view()
        migration.leave(prior.revision, prior.state_revision)
        migration = session.open_outline_help(legacy)
        self.assertTrue(migration.view().restored_work)
        self.assertEqual(migration.view().todos, prior.todos)
        self.assertEqual(migration.view().text, preview)
        queue({"intent": "평범한 여행자의 선택."}, focus="intent/f:theme", proposal={
            "operation": "set_field", "target": "intent/f:theme", "value": "책임의 의미.", "reason": "Classify the confirmed thought.",
        })
        await migration.guide(migration.view().revision, focus="intent/f:theme")
        view = migration.view()
        migration.apply_edit(view.revision, view.proposed_edit.id)
        self.assertEqual(migration.view().text.count("책임의 의미."), 2)

        removal_request = "Prepare to remove only the redundant free note that says 책임의 의미. Keep the classified theme and other notes."
        async def remove_classified_source(request):
            self.assertEqual(request.payload["author_input"], removal_request)
            source = next(unit["id"] for unit in plot_fixture_index(request)["editable_sources"]
                          if "### 자유 메모" in migration.view().text[unit["start"]:unit["end"]])
            assessment = {key: judgment("책임의 의미." if key == "intent" else None)
                          for key in request.payload["required"]}
            return guide(assessment, focus="intent", proposal={
                "operation": "replace", "source_id": source, "replacement": "",
                "reason": "Remove only the redundant text the writer approved.",
            })
        responses.append(remove_classified_source)
        await migration.guide(migration.view().revision, removal_request, focus="intent")
        view = migration.view()
        self.assertIn("책임의 의미.", view.proposed_edit.original)
        migration.apply_edit(view.revision, view.proposed_edit.id)
        self.assertEqual(migration.view().text.count("책임의 의미."), 1)
        self.assertNotIn("### 자유 메모", migration.view().text)
        self.assertIn("- 핵심 주제: 책임의 의미.", migration.view().text)
        self.assertIn("> 보존할 원문.", migration.view().text)
        migration.discard(migration.view().revision)

        await self._exercise_direct_structured_outline(session, provider, responses, guide, queue, header, novel, evidence)

    async def _exercise_direct_structured_outline(self, session, provider, responses, guide, queue, header, novel, evidence) -> None:
        import asyncio
        from story_writing_agents.writing_desktop_outline import _document
        from story_writing_agents.writing_outline import (
            OutlineError, OutlineHelp, OutlineRestore, OutlineReviewState, OutlineStale, OutlineTodoStatus,
            decode_checkpoint, encode_checkpoint,
        )

        def projection(view):
            editor = _document(view, "draft")["structured_editor"]
            self.assertTrue(editor["available"], editor["reason"])
            self.assertEqual((editor["revision"], editor["state_revision"]), (view.revision, view.state_revision))
            self.assertEqual(len({item["key"] for item in editor["nodes"]}), len(editor["nodes"]))
            return {item["key"]: item for item in editor["nodes"]}

        def change(helper, **operation):
            before = helper.view()
            return helper.edit_structured(before.revision, before.state_revision, operation)

        def rejected(helper, **operation):
            before = helper.view()
            with self.assertRaises(OutlineError):
                change(helper, **operation)
            self.assertEqual(helper.view(), before)

        theme, intention = "intent/f:theme", "intent/f:intention"
        for preset, expected in (("소설", "characters"), ("에세이", "reflection"), ("논평", "evidence")):
            helper = OutlineHelp(header(preset), provider)
            before = helper.open_preview(helper.view().revision)
            nodes = projection(before)
            self.assertIn(expected, nodes)
            self.assertEqual((nodes[theme]["parent"], nodes[theme]["present"], nodes[theme]["has_content"]),
                             ("intent", False, False))
            self.assertTrue(nodes[theme]["required"])
            self.assertEqual(helper.view(), before)
            written = change(helper, kind="set-field", key=theme, value="첫 주제")
            self.assertIn("## 주제 및 창작 의도", written.text)
            self.assertEqual(projection(written)[theme]["value"], "첫 주제")
            self.assertTrue(written.text.startswith(header(preset)))
            cleared = change(helper, kind="set-field", key=theme, value="")
            self.assertIsNotNone(cleared.structure.section("intent"))
            self.assertFalse(projection(cleared)[theme]["has_content"])
            self.assertEqual(cleared.original, header(preset))
            helper.discard(cleared.revision)

        mixed = novel.replace("- 주 장르: 판타지", "- 주 장르: 판타지 🧭").replace(
            "## 주요 인물", "> 보관할 인용.\n\n| 항목 | 메모 |\n| --- | --- |\n| 원문 | 내용 |\n\n"
            "### 자유 메모\n\n기존 문장을 보존한다.\n\n## 주요 인물",
        ).replace("\n", "\r\n")
        helper = OutlineHelp(mixed, provider)
        before = helper.open_preview(helper.view().revision)
        nodes = projection(before)
        genre = "work/f:main_genre"
        first = "characters/r:character:소년"
        second = "characters/r:character:친구~1동료~02:"
        third = second + "형"
        self.assertEqual(nodes[genre]["parent"], "work/g:genre")
        for scope in (first, second, third):
            self.assertEqual(nodes[scope + "/f:name"]["parent"], scope)
            self.assertIn("- 이름:", mixed[nodes[scope + "/f:name"]["start"]:nodes[scope + "/f:name"]["end"]])
        raw = [item for item in nodes.values() if item["kind"] == "unclassified"]
        self.assertTrue(raw)
        self.assertEqual([item["value"] for item in raw], [mixed[item["start"]:item["end"]] for item in raw])
        self.assertIn("### 자유 메모", "".join(item["value"] for item in raw))
        changed = change(helper, kind="set-field", key=genre, value="판타지, 모험")
        expected = mixed.replace("판타지 🧭", "판타지, 모험", 1)
        self.assertEqual(changed.text, expected)
        self.assertFalse(changed.structure.target(genre).has_content)
        with self.assertRaises(OutlineStale):
            helper.edit_structured(before.revision, before.state_revision, {"kind": "set-field", "key": genre, "value": "오래된 값"})
        multiline = "첫 번째 문장.\n두 번째 문장."
        changed = change(helper, kind="set-field", key=intention, value=multiline)
        self.assertEqual(projection(changed)[intention]["value"].replace("\r\n", "\n"), multiline)
        self.assertEqual(changed.text.replace("\r\n", "").count("\n"), 0)
        self.assertEqual([item["value"] for item in projection(changed).values() if item["kind"] == "unclassified"],
                         [item["value"] for item in raw])
        self.assertEqual(changed.structure.scope_text(second + "/f:role"), "여행자를 지지한다.")
        rejected(helper, kind="set-field", key=intention, value="입력\0불가")
        before = helper.view()
        hostile = "한 값\n## 결말\n- 이름: 다른 인물"
        try:
            changed = change(helper, kind="set-field", key=intention, value=hostile)
        except OutlineError:
            self.assertEqual(helper.view(), before)
        else:
            self.assertEqual(projection(changed)[intention]["value"].replace("\r\n", "\n"), hostile)
            self.assertEqual({item.key for item in changed.structure.targets}, {item.key for item in before.structure.targets})
            self.assertEqual(changed.structure.scope_text(second + "/f:name"), "솔")
            self.assertEqual(changed.structure.scope_text("ending/f:destination"), before.structure.scope_text("ending/f:destination"))

        # Reorder existing records, including similar canonical scope prefixes,
        # by their original source ranges and verify their exact bytes.
        before = helper.view()
        a, b = before.structure.target(first), before.structure.target(second)
        self.assertEqual(a.end, b.start)
        swapped = before.text[:a.start] + before.text[b.start:b.end] + before.text[a.start:a.end] + before.text[b.end:]
        moved = change(helper, kind="move-record", key=first, direction="down")
        self.assertEqual(moved.text, swapped)
        self.assertEqual(change(helper, kind="move-record", key=first, direction="up").text, before.text)
        group = "characters/r:character:"
        rejected(helper, kind="add-record", key=group, title="소년")
        rejected(helper, kind="add-record", key=group, title="")
        added = change(helper, kind="add-record", key=group, title="새 인물")
        added_key = group + "새 인물"
        self.assertTrue(projection(added)[added_key]["present"])
        self.assertFalse(projection(added)[added_key + "/f:name"]["present"])
        authored = change(helper, kind="set-field", key=added_key + "/f:name", value="새 이름")
        rejected(helper, kind="delete-record", key=added_key, confirmed=False)
        deleted = change(helper, kind="delete-record", key=added_key, confirmed=True)
        self.assertIsNone(deleted.structure.target(added_key))
        self.assertIn("새 이름", authored.text)
        self.assertNotIn("새 이름", deleted.text)
        self.assertEqual(deleted.structure.scope_text(third + "/f:name"), "아람")
        self.assertEqual([item["value"] for item in projection(deleted).values() if item["kind"] == "unclassified"],
                         [item["value"] for item in raw])
        helper.discard(deleted.revision)

        # Older frames can remember an explicit scope without a TODO or a
        # dialogue/proposal reference. Recreating that title cannot revive it.
        old = OutlineHelp(header("소설"), provider)
        old.open_preview(old.view().revision)
        checkpoint = old._frame()
        orphan_scope = first + "/f:goal"
        checkpoint = decode_checkpoint(encode_checkpoint(replace(
            checkpoint, review=OutlineReviewState(current_section=orphan_scope),
        )))
        old.close()
        orphan = OutlineHelp(header("소설"), provider, restore=OutlineRestore(
            None, None, checkpoint, checkpoint.history_group_id, (), (),
        ))
        self.assertFalse(orphan.view().todos)
        self.assertFalse(orphan.view().history_refs)
        revived = change(orphan, kind="add-record", key=group, title="소년")
        self.assertIsNotNone(revived.structure.target(orphan_scope))
        self.assertNotEqual(revived.current_section, orphan_scope)
        self.assertIsNone(revived.current_todo_id)
        orphan.discard(revived.revision)

        # Exercise explicit identity confirmation on durable real review state:
        # ordinary decisions and active work carry forward, exact-scope authority does not.
        text = novel.replace("- 이름: 미정", "- 이름: 테오", 1)
        helper = session.open_outline_help(text)
        view = helper.open_preview(helper.view().revision)
        name, role = first + "/f:name", first + "/f:role"
        name_quote, role_quote = "테오", "여행의 중심 인물."
        ending = "ending/f:destination"
        ending_evidence = {"section": ending, "quote": evidence["ending"]}
        queue(evidence, new_todos=[{
            "issue_key": "writer-name-review", "scope": name, "related_sections": [name],
            "task": "이름의 의미를 검토한다.", "importance": "improvement", "reason": "이름의 의미를 살펴봅니다.",
            "evidence": [{"section": name, "quote": name_quote}],
        }, {
            "issue_key": "writer-role-review", "scope": role, "related_sections": [role, name],
            "task": "여행에서의 역할을 논의한다.", "importance": "improvement", "reason": "역할을 살펴봅니다.",
            "evidence": [{"section": role, "quote": role_quote}],
        }, {
            "issue_key": "resolved-role-review", "scope": role, "related_sections": [role],
            "task": "확인한 역할을 기록한다.", "importance": "required", "reason": "이 인물의 역할을 확인합니다.",
            "evidence": [{"section": role, "quote": role_quote}],
        }, {
            "issue_key": "resolved-cross-review", "scope": ending, "related_sections": [ending, role],
            "task": "역할과 결말의 연관성을 확인한다.", "importance": "required", "reason": "기존 결말의 의미를 확인합니다.",
            "evidence": [ending_evidence, {"section": role, "quote": role_quote}],
        }, {
            "issue_key": "scope_excess.role_detail", "scope": role, "related_sections": [role],
            "task": "현재 세부 설명을 유지할지 결정한다.", "importance": "required",
            "reason": {"purpose_and_range": "역할을 작성한다.", "why": "세부 설명이 있다.",
                       "later_document": "본문", "condensed_version": "중심 인물."},
            "evidence": [role_quote],
        }])
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        decided = next(todo for todo in view.todos if todo.issue_key == "writer name review")
        active = next(todo for todo in view.todos if todo.issue_key == "writer role review")
        resolved = next(todo for todo in view.todos if todo.issue_key == "resolved role review")
        cross = next(todo for todo in view.todos if todo.issue_key == "resolved cross review")
        approval = next(todo for todo in view.todos if todo.scope_excess)
        # Required writing work cannot be resolved against an unchanged draft.
        change(helper, kind="set-field", key=role, value=role_quote + " 여행을 이끈다.")
        view = change(helper, kind="set-field", key=ending, value=evidence["ending"] + " 여행의 결과를 확인한다.")

        async def resolve_work(request):
            dispositions = {identity: {"disposition": "continuing", "reason": "Keep existing work.", "evidence": None}
                            for identity in request.output_schema["properties"]["todo_dispositions"]["properties"]}
            dispositions[resolved.id] = {"disposition": "resolved", "reason": "The role is recorded.",
                                         "evidence": [{"section": role, "quote": role_quote}]}
            dispositions[cross.id] = {"disposition": "resolved", "reason": "The current ending is verified.",
                                      "evidence": [ending_evidence, {"section": role, "quote": role_quote}]}
            reply = guide({key: {"satisfied": key in evidence, "evidence": evidence.get(key), "reason": "Verified."}
                           for key in request.payload["required"]}, todo_dispositions=dispositions)
            result = plot_fixture_result(request, reply)
            result.response["evaluation"]["scope_assessments"][ending]["related_evidence"] = [
                {"section": role, "quote": role_quote},
            ]
            return result

        responses.append(resolve_work)
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        for task in (resolved, cross):
            recorded = next(todo for todo in view.todos if todo.id == task.id)
            self.assertTrue(recorded.resolved)
            self.assertIsNone(recorded.author_decision)
        inspected_cross = next(item for item in view.review.scope_reviews if item.assessment.section == ending)
        self.assertIn(role, dict(inspected_cross.source_versions))
        helper.decide_todo(view.revision, view.state_revision, decided.id, "excluded", "작가가 결정한 이름")
        view = helper.view()
        helper.decide_todo(view.revision, view.state_revision, approval.id, "keep_detail", "이 역할의 원문 승인")
        view = helper.view()
        helper.defer(view.revision, second + "/f:name", True, state_revision=view.state_revision)
        view = helper.view()
        helper.defer(view.revision, first + "/f:goal", True, state_revision=view.state_revision)
        view = helper.view()
        queue(evidence, focus=role, proposal={"operation": "set_field", "target": role,
              "value": "여행을 이끄는 인물.", "reason": "작업 중인 제안."})
        await helper.start_todo(view.revision, view.state_revision, active.id)
        view = helper.view()
        self.assertEqual(view.current_todo_id, active.id)
        self.assertIsNotNone(view.proposed_edit)
        prior_proposal = view.proposed_edit.id
        prior_history = view.history_refs
        before = view
        new_key = group + "항해사"
        rejected(helper, kind="rename-record", key=first, title="친구/동료~2:", confirmed=True)
        rejected(helper, kind="rename-record", key=first, title="항해사", confirmed=False)

        # The external provider cleanup can fail. A failed author command must
        # leave every draft and authority field intact; a successful command
        # must complete the same transition coherently despite that failure.
        frame = helper._frame()
        invalidations = []

        def fail_invalidation():
            invalidations.append(True)
            raise OSError("Fixture provider cleanup failure")

        probe = OutlineHelp(text, provider, restore=OutlineRestore(
            frame.saved_source_sha256, None, frame, frame.history_group_id, (), (),
        ), invalidate_provider=fail_invalidation)
        probe_before = probe.view()
        self.assertTrue(probe_before.history_refs)
        try:
            probe_after = change(probe, kind="rename-record", key=first, title="항해사", confirmed=True)
        except (OutlineError, OSError, RuntimeError):
            self.assertEqual(probe.view(), probe_before)
            self.assertEqual(probe._frame().provider_work_id, frame.provider_work_id)
        else:
            self.assertIsNone(probe_after.structure.target(first))
            self.assertEqual(probe_after.current_todo_id, active.id)
            self.assertGreater(probe_after.revision, probe_before.revision)
            self.assertGreater(probe_after.state_revision, probe_before.state_revision)
            self.assertEqual(next(todo for todo in probe_after.todos if todo.id == decided.id).scope, new_key + "/f:name")
            self.assertTrue(any(item.historical_scope is not None for item in probe_after.history_refs))
            self.assertFalse(probe_after.actions_for_todo(approval.id))
        self.assertEqual(invalidations, [True])
        probe.close()

        started, release = asyncio.Event(), asyncio.Event()
        old_requests = []

        async def delayed(request):
            old_requests.append(request)
            started.set()
            await release.wait()
            return guide(focus=role)

        responses.append(delayed)
        pending = asyncio.create_task(helper.discuss(before.revision, before.state_revision, "이 인물의 역할을 계속 검토하자."))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            renamed = change(helper, kind="rename-record", key=first, title="항해사", confirmed=True)
        finally:
            release.set()
            with self.assertRaises(OutlineStale):
                await asyncio.wait_for(pending, timeout=5)
        self.assertEqual(renamed.text, before.text.replace("### 소년\n", "### 항해사\n", 1).replace(
            "- 보류 항목: " + first + "/f:goal", "- 보류 항목: " + new_key + "/f:goal", 1))
        self.assertEqual(helper.view().text, renamed.text)
        self.assertEqual(helper.view().todos, renamed.todos)
        self.assertEqual(renamed.current_todo_id, active.id)
        self.assertEqual(renamed.current_section, new_key + "/f:role")
        tasks = {todo.id: todo for todo in renamed.todos}
        self.assertEqual(tasks[decided.id].scope, new_key + "/f:name")
        self.assertEqual(tasks[decided.id].author_decision.action, "excluded")
        self.assertEqual(tasks[active.id].scope, new_key + "/f:role")
        self.assertEqual(tasks[resolved.id].scope, new_key + "/f:role")
        self.assertEqual(tasks[cross.id].scope, ending)
        for task in (resolved, cross):
            self.assertTrue(tasks[task.id].resolved)
            self.assertIsNone(tasks[task.id].author_decision)
        self.assertLessEqual(renamed.required_remaining, before.required_remaining)
        cross_review = next(item for item in renamed.review.scope_reviews if item.assessment.section == ending)
        self.assertEqual(cross_review.assessment, inspected_cross.assessment)
        self.assertEqual(cross_review.source_versions, inspected_cross.source_versions)
        self.assertEqual(next(item for item in renamed.section_states if item.section == ending).review_state, "stale")
        self.assertTrue(renamed.structure.is_deferred(second + "/f:name"))
        self.assertTrue(renamed.structure.is_deferred(new_key + "/f:goal"))
        self.assertFalse(renamed.structure.is_deferred(first + "/f:goal"))
        self.assertEqual(tuple(replace(item, historical_scope=prior.historical_scope)
                               for item, prior in zip(renamed.history_refs, prior_history)), prior_history)
        self.assertTrue(any(item.historical_scope is not None for item in renamed.history_refs))
        with self.assertRaises(OutlineStale):
            helper.apply_edit(renamed.revision, prior_proposal, state_revision=renamed.state_revision)
        self.assertFalse(renamed.actions_for_todo(approval.id))
        self.assertNotIn(approval.id, tasks)
        historical = next(todo for todo in renamed.review.retired_todos if todo.id == approval.id)
        self.assertEqual((historical.scope, historical.evidence, historical.author_decision.action),
                         (approval.scope, approval.evidence, "keep_detail"))
        self.assertEqual(decode_checkpoint(encode_checkpoint(helper._frame())).review, renamed.review)

        async def check_renamed_request(request):
            self.assertIn(new_key + "/f:role", request.reference_index.draft_ranges)
            self.assertNotIn(role, request.reference_index.draft_ranges)
            dispositions = request.output_schema["properties"]["todo_dispositions"]["properties"]
            self.assertIn(active.id, dispositions)
            self.assertNotIn(approval.id, dispositions)
            self.assertNotIn("이 인물의 역할을 계속 검토하자.", plot_fixture_source(request, "outline/history"))
            old_refs = {item.sha256 for item in old_requests[0].references if item.path == "outline/draft"}
            self.assertTrue(old_refs)
            self.assertTrue({item.sha256 for item in request.references if item.path == "outline/draft"} - old_refs)
            return guide(focus=new_key + "/f:role")

        responses.append(check_renamed_request)
        current = helper.view()
        await helper.discuss(current.revision, current.state_revision, "항해사의 역할을 검토한다.")
        self.assertEqual(helper.view().text, renamed.text)

        async def stale_reference(request):
            dispositions = {identity: None if {"type": "null"} in schema.get("anyOf", ()) else {
                "disposition": "continuing", "reason": "Keep the current work.", "evidence": None,
            } for identity, schema in request.output_schema["properties"]["todo_dispositions"]["properties"].items()}
            reply = guide(focus=new_key + "/f:role", todo_dispositions=dispositions)
            delivery = plot_fixture_result(request, reply)
            old_sha = next(item.sha256 for item in old_requests[0].references if item.path == "outline/draft")
            return replace(delivery, delivered=tuple(replace(item, sha256=old_sha) if item.path == "outline/draft" else item
                                                      for item in delivery.delivered))

        responses.append(stale_reference)
        current = helper.view()
        with self.assertRaisesRegex(OutlineError, "different source version"):
            await helper.discuss(current.revision, current.state_revision, "옛 원문 근거를 사용해 보자.")
        self.assertEqual((helper.view().text, helper.view().todos), (current.text, current.todos))

        # Recreate the old title with the same evidence. Historical approvals
        # cannot acquire authority on this new record just because the key matches.
        change(helper, kind="add-record", key=group, title="소년")
        change(helper, kind="set-field", key=name, value=name_quote)
        reused = change(helper, kind="set-field", key=role, value=role_quote)
        self.assertFalse(reused.actions_for_todo(approval.id))
        self.assertIn(dict(reused.todo_statuses).get(approval.id), (None, OutlineTodoStatus.WITHDRAWN))
        self.assertEqual(next(item for item in reused.section_states if item.section == ending).review_state, "stale")
        self.assertEqual(next(todo for todo in reused.todos if todo.id == decided.id).scope, new_key + "/f:name")
        # Old request and state revisions must not admit a new change.
        with self.assertRaises(OutlineStale):
            helper.edit_structured(renamed.revision, renamed.state_revision,
                                   {"kind": "set-field", "key": role, "value": "늦은 응답"})
        kept = helper.view()
        helper.leave(kept.revision, kept.state_revision)
        helper = session.open_outline_help(text)
        reopened = helper.view()
        self.assertTrue(reopened.restored_work)
        self.assertEqual((reopened.text, reopened.todos, reopened.history_refs), (kept.text, kept.todos, kept.history_refs))
        self.assertFalse(reopened.actions_for_todo(approval.id))
        self.assertEqual(reopened.current_todo_id, active.id)

        # Delete and recreate a confirmed record, then exercise the legacy raw
        # rename path without creating a new identity association.
        change(helper, kind="delete-record", key=new_key, confirmed=True)
        change(helper, kind="add-record", key=group, title="항해사")
        replaced_record = change(helper, kind="set-field", key=new_key + "/f:name", value=name_quote)
        self.assertNotEqual(replaced_record.current_todo_id, active.id)
        self.assertFalse(replaced_record.actions_for_todo(decided.id))
        self.assertFalse(replaced_record.structure.is_deferred(new_key + "/f:goal"))
        helper.edit(replaced_record.revision, replaced_record.text.replace("### 항해사\n", "### 새 항해사\n", 1))
        raw_changed = helper.view()
        self.assertIsNone(raw_changed.structure.target(new_key))
        self.assertTrue(raw_changed.structure.is_deferred(second + "/f:name"))
        self.assertFalse(any(todo.scope.startswith(group + "새 항해사/") and todo.author_decision for todo in raw_changed.todos))

        recreated_role_request = "다시 만든 소년 기록의 역할을 현재 원문에서 검토해 주세요."
        async def inspect_reused_scope(request):
            self.assertEqual(request.payload["author_input"], recreated_role_request)
            dispositions = request.output_schema["properties"]["todo_dispositions"]["properties"]
            self.assertNotIn(approval.id, dispositions)
            self.assertNotIn(active.id, dispositions)
            self.assertNotIn("이 인물의 역할을 계속 검토하자.", plot_fixture_source(request, "outline/history"))
            return guide(focus=role)

        responses.append(inspect_reused_scope)
        await helper.guide(raw_changed.revision, recreated_role_request, focus=role,
                           state_revision=raw_changed.state_revision)
        self.assertEqual(helper.view().text, raw_changed.text)
        self.assertFalse(helper.view().actions_for_todo(approval.id))
        from unittest.mock import patch
        from story_writing_agents.writing_outline_session_state import OutlineSessionState

        saved = session.load_document("core_documents/global_outline.md")
        checkpoint = (session.root / ".git" / "story-outline-work-v1"
                      / session.session_id / session._history._generation / "checkpoint.json")
        durable = checkpoint.read_bytes()
        with patch.object(OutlineSessionState, "_persist", side_effect=OSError("Fixture checkpoint failure")):
            failed = change(helper, kind="set-field", key=theme, value="보존 실패 후 재시도")
        self.assertEqual(projection(failed)[theme]["value"], "보존 실패 후 재시도")
        self.assertTrue(any(notice.area == "checkpoint" and notice.retryable for notice in failed.persistence_notices))
        self.assertEqual(checkpoint.read_bytes(), durable)
        self.assertEqual(session.load_document(saved.path), saved)
        helper.retry_checkpoint(failed.revision, failed.state_revision)
        self.assertFalse(any(notice.area == "checkpoint" for notice in helper.view().persistence_notices))
        self.assertNotEqual(checkpoint.read_bytes(), durable)
        helper.close()
        helper = session.open_outline_help(text)
        self.assertEqual(helper.view().text, failed.text)
        self.assertEqual(session.load_document(saved.path), saved)
        helper.discard(helper.view().revision)

    async def _exercise_field_policy(self, session, provider, queue, reject_wire, essay, evidence) -> None:
        """Verify local completion, authored scope agreements and deliberate omission."""
        from story_writing_agents.writing_outline import OutlineError, OutlineHelp
        from story_writing_agents.writing_outline._catalog import FIELD_SPEC_REVISION

        partial = essay.replace("## 경험 및 관찰", "### 부주제 — 고독\n\n- 부주제: 고독의 가치.\n\n## 경험 및 관찰")
        local = OutlineHelp(partial, provider)
        queue(evidence)
        await local.reevaluate(local.view().revision, local.view().state_revision)
        view = local.view()
        relation = "intent/r:subtheme:고독/f:relation"
        target = view.structure.target(relation)
        self.assertEqual((target.need, target.local_need, target.has_content), ("optional", "required", False))
        self.assertFalse(view.actual_required_unmet)
        self.assertEqual(view.required_remaining, 0)
        self.assertTrue(any(todo.scope == relation and todo.importance == "improvement" for todo in view.todos))
        self.assertTrue(next(state for state in view.section_states if state.section == relation.rsplit("/", 1)[0]).local_incomplete)
        local.discard(view.revision)

        direct = OutlineHelp(essay, provider)
        queue(evidence)
        await direct.reevaluate(direct.view().revision, direct.view().state_revision)
        view = direct.open_preview(direct.view().revision)
        self.assertFalse(view.todos)
        self.assertEqual(view.optional_action("intent/f:message"), "omit_optional")
        self.assertIsNone(view.optional_action("intent/f:theme"))
        omitted = direct.decide_optional(view.revision, view.state_revision, "intent/f:message", "omit_optional")
        self.assertEqual(omitted.optional_action("intent/f:message"), "reopen")
        self.assertTrue(omitted.complete)
        reopened = direct.decide_optional(omitted.revision, omitted.state_revision, "intent/f:message", "reopen")
        self.assertEqual(reopened.optional_action("intent/f:message"), "omit_optional")
        omitted = direct.decide_optional(reopened.revision, reopened.state_revision, "intent/f:message", "omit_optional")
        direct.edit(omitted.revision, essay.replace("- 핵심 주제: 주의 깊은 삶", "- 핵심 주제: 주의 깊은 삶\n- 전달 메시지: 일상을 살펴보자."))
        current = direct.view()
        self.assertIsNone(current.optional_action("intent/f:message"))
        retained = next(todo for todo in current.todos if todo.scope == "intent/f:message")
        self.assertEqual(retained.decision_history[-1].action, "omit_optional")
        direct.discard(current.revision)

        empty_intent = "# 전체 개요\n\n- 기본 조합: 에세이\n- 개요 형식: 구조화 1\n"
        creation = OutlineHelp(empty_intent, provider)
        view = creation.open_preview(creation.view().revision)
        view = creation.decide_optional(view.revision, view.state_revision, "intent/f:message", "omit_optional")
        proposal = {"operation": "create_section", "section": "intent", "reason": "Create the intent section.",
                    "values": {"theme": "주의 깊은 삶", "intention": "일상을 돌아본다.", "question": None,
                               "message": "작가가 작성하지 않기로 한 메시지.", "reader_experience": None}}
        queue(focus="intent", proposal=proposal)
        await creation.guide(view.revision, focus="intent")
        self.assertIsNone(creation.view().proposed_edit)
        self.assertEqual(creation.view().text, view.text)
        queue(focus="intent", proposal={**proposal, "values": {**proposal["values"], "message": None}})
        await creation.guide(creation.view().revision, focus="intent")
        view = creation.view()
        self.assertIsNotNone(view.proposed_edit)
        creation.discard(view.revision)

        excerpt = "각 발걸음에 맞추어 나뭇잎을 세 번 세고, 새 소리를 듣는 동작을 묘사한다."
        observed = "experience/r:observation:산책/f:observation"
        message = "intent/f:message"
        text = essay.replace("- 주목한 내용: 새의 노랫소리.", "- 주목한 내용: 새의 노랫소리. " + excerpt)
        excessive = {
            "issue_key": "scope_excess.scene_detail", "scope": observed, "related_sections": [observed],
            "task": "세부 동작은 본문으로 옮기거나 유지 여부를 결정한다.",
            "importance": "required",
            "reason": {"purpose_and_range": "관찰한 핵심 내용을 작성한다.", "why": "발걸음마다 동작을 설명하고 있다.",
                       "later_document": "본문", "condensed_version": "새의 노랫소리를 들었다."},
            "evidence": [excerpt],
        }
        omit = {
            "issue_key": "optional_omission.message", "scope": message, "related_sections": [message],
            "task": "전달 메시지를 작성할지 선택한다.", "importance": "improvement",
            "reason": "선택 정보인 전달 메시지를 작성할 수 있다.", "evidence": None,
        }
        alias = OutlineHelp(text, provider)
        queue(evidence, new_todos=[{**excessive, "issue_key": "scope-excess.alias",
                                   "importance": "improvement", "reason": "An ordinary improvement.",
                                   "evidence": [{"section": observed, "quote": excerpt}]}])
        await alias.reevaluate(alias.view().revision, alias.view().state_revision)
        ordinary = next(todo for todo in alias.view().todos if todo.scope == observed)
        self.assertFalse(ordinary.scope_excess)
        self.assertIsNone(ordinary.policy_version)
        self.assertIn("complete", alias.view().actions_for_todo(ordinary.id))
        alias.discard(alias.view().revision)

        helper = session.open_outline_help(text)
        await reject_wire(helper, observed, evidence, new_todos=[{**excessive, "importance": "improvement"}])
        await reject_wire(helper, observed, evidence, new_todos=[{**excessive, "reason": "Too detailed."}])
        for invalid_reason in (
            {key: value for key, value in excessive["reason"].items() if key != "why"},
            {**excessive["reason"], "why": ""},
            {**excessive["reason"], "extra": "Unexpected member."},
        ):
            await reject_wire(helper, observed, evidence, new_todos=[{**excessive, "reason": invalid_reason}])
        await reject_wire(helper, observed, evidence, new_todos=[{**excessive, "evidence": None}])
        queue(evidence, focus=observed, new_todos=[{**excessive,
            "evidence": ["주의 깊은 삶"]}])
        before = helper.view()
        with self.assertRaises(OutlineError):
            await helper.reevaluate(before.revision, before.state_revision)
        self.assertEqual(helper.view().todos, before.todos)
        self.assertEqual(helper.view().text, text)
        queue(evidence, new_todos=[excessive, omit])
        await helper.reevaluate(helper.view().revision, helper.view().state_revision)
        view = helper.open_preview(helper.view().revision)
        by_scope = {todo.scope: todo for todo in view.todos}
        scope_id = by_scope[observed].id
        omit_id = by_scope[message].id
        self.assertEqual(by_scope[observed].policy_version, FIELD_SPEC_REVISION)
        self.assertEqual(by_scope[observed].reason,
                         "Purpose and range: 관찰한 핵심 내용을 작성한다.\n"
                         "Why: 발걸음마다 동작을 설명하고 있다.\n"
                         "Later document: 본문\nCondensed version: 새의 노랫소리를 들었다.")
        self.assertEqual(view.required_remaining, 1)
        self.assertTrue(view.actual_required_unmet)
        self.assertFalse(view.complete)
        self.assertEqual(view.actions_for_todo(scope_id), ("start", "keep_detail", "defer"))
        self.assertIn("omit_optional", view.actions_for_todo(omit_id))
        for action in ("completed", "excluded"):
            with self.assertRaises((OutlineError, ValueError)):
                helper.decide_todo(view.revision, view.state_revision, scope_id, action, "기존 작업 처리")
            self.assertEqual(helper.view().text, text)
            self.assertTrue(helper.view().actual_required_unmet)
        helper.decide_todo(view.revision, view.state_revision, scope_id, "deferred", "나중에 확인한다.")
        view = helper.view()
        self.assertTrue(view.actual_required_unmet)
        self.assertEqual(view.deferred_remaining, 1)
        self.assertEqual(view.text, text)
        helper.decide_todo(view.revision, view.state_revision, scope_id, "reopen", None)
        view = helper.view()
        queue(evidence)
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertTrue(view.actual_required_unmet)
        helper.decide_todo(view.revision, view.state_revision, scope_id, "keep_detail", "이 묘사를 전체 개요에도 남긴다.")
        view = helper.view()
        self.assertEqual(view.required_remaining, 0)
        self.assertFalse(view.actual_required_unmet)
        self.assertEqual(view.text, text)
        helper.decide_todo(view.revision, view.state_revision, omit_id, "omit_optional", "전달 메시지를 의도적으로 정하지 않는다.")
        approved = helper.view()
        self.assertEqual(approved.improvement_remaining, 0)
        self.assertTrue(approved.complete)
        self.assertEqual(approved.review.evaluation.rule_version, FIELD_SPEC_REVISION)
        helper.leave(approved.revision, approved.state_revision)
        helper = session.open_outline_help(text)
        view = helper.view()
        self.assertEqual(view.todos, approved.todos)
        self.assertTrue(view.complete)
        queue(evidence, new_todos=[{**excessive, "issue_key": "scope_excess.same_excerpt"},
                                  {**omit, "issue_key": "optional_omission.same_message"}])
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertTrue(view.complete)
        self.assertEqual((view.required_remaining, view.improvement_remaining), (0, 0))
        self.assertEqual({todo.id for todo in view.todos}, {todo.id for todo in approved.todos})
        self.assertEqual({todo.id for todo in view.todos if todo.policy_version is not None}, {scope_id, omit_id})

        extra = "행동의 상세 순서를 추가한다."
        extended = text.replace(excerpt, excerpt + " " + extra)
        helper.edit(view.revision, extended)
        queue(evidence, new_todos=[{
            **excessive, "issue_key": "scope_excess.new_detail",
            "evidence": [extra],
        }])
        view = helper.view()
        await helper.reevaluate(view.revision, view.state_revision)
        view = helper.view()
        self.assertEqual(view.required_remaining, 1)
        self.assertTrue(view.actual_required_unmet)
        self.assertEqual(view.text, extended)
        self.assertEqual(view.improvement_remaining, 0)
        helper.decide_todo(view.revision, view.state_revision, omit_id, "reopen", "다시 작성하기로 했다.")
        reopened = helper.view()
        self.assertEqual(reopened.improvement_remaining, 1)
        self.assertEqual(next(todo for todo in reopened.todos if todo.id == omit_id).decision_history[-1].action, "omit_optional")
        from story_writing_agents.writing_outline._review import scope_excess_current

        previous_approval = next(todo for todo in reopened.todos if todo.id == scope_id)
        self.assertTrue(scope_excess_current(previous_approval, reopened.structure))
        self.assertFalse(scope_excess_current(replace(previous_approval, policy_version="old"), reopened.structure))
        helper.edit(reopened.revision, extended.replace(excerpt, "축약된 관찰."))
        modified = helper.view()
        self.assertFalse(scope_excess_current(previous_approval, modified.structure))
        self.assertFalse(modified.actions_for_todo(scope_id))
        with self.assertRaises(OutlineError):
            helper.decide_todo(modified.revision, modified.state_revision, scope_id, "keep_detail", "Stale approval.")
        helper.discard(helper.view().revision)

    async def _exercise_active_outline_review(self, session, responses, guide, judgment, calls) -> None:
        import asyncio
        from hashlib import sha256
        from pathlib import Path
        from subprocess import check_output

        from story_writing_agents import WritingSession
        from story_writing_agents.writing_commands import AuthoringTarget
        from story_writing_agents.writing_outline import (
            OutlineBusy, OutlineError, OutlineStale, OutlineUnavailable, OutlineWritingStatus, decode_checkpoint, inspect_outline,
        )

        text = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n\n"
            "## 주제 및 기획 의도\n\n산책의 의미.\n\n"
            "## 경험 또는 관찰\n\n빵 냄새.\n\n"
            "## 성찰\n\n새로운 관점.\n"
        )
        assessment = {
            "intent": judgment("산책의 의미."),
            "experience": judgment("빵 냄새."),
            "reflection": judgment("새로운 관점."),
        }
        required = {
            "issue_key": "cross-conflict", "scope": "overall", "related_sections": ["intent", "reflection"],
            "task": "Connect the reflection to the stated purpose.", "importance": "required",
            "reason": "The purpose and reflection do not yet agree.", "evidence": "새로운 관점.",
        }
        improvement = {
            "issue_key": "sensory-detail", "scope": "experience", "related_sections": ["experience"],
            "task": "Add sensory detail.", "importance": "improvement",
            "reason": "The observation could be more specific.", "evidence": "빵 냄새.",
        }
        proposal = {
            "operation": "append", "section": "experience", "detail": None,
            "replacement": "따뜻한 빵 냄새가 골목에 퍼졌다.", "reason": "Expand the existing observation.",
        }
        context = {"intent": "Keep the walk", "ideas": [], "open_questions": ["What changed?"], "next_direction": "Reflection"}
        author_input = "Keep the walk. Reject an invented ending."
        context_decisions = {
            **context,
            "ideas": [
                {"idea_id": None, "text": "Keep the walk", "status": "confirmed",
                 "reason": "Author accepted.", "author_evidence": "Keep the walk"},
                {"idea_id": None, "text": "Maybe the narrator leaves.", "status": "pending",
                 "reason": "Undecided alternative.", "author_evidence": None},
                {"idea_id": None, "text": "An invented ending", "status": "rejected",
                 "reason": "Author declined.", "author_evidence": "Reject an invented ending"},
            ],
        }
        raw_marker = "Unadopted raw remark."
        with WritingSession.create(session.root, "review-domain", codex_executable=Path("/fixture/codex")) as writer:
            saved = writer.load_document(AuthoringTarget.GLOBAL_OUTLINE.value)
            branch = "refs/heads/story/session/review-domain"
            head = check_output(["git", "rev-parse", branch], cwd=writer.root)
            checkpoint = (
                writer.root / ".git" / "story-outline-work-v1" / writer.session_id
                / writer._history._generation / "checkpoint.json"
            )
            def checkpoint_review():
                frame = decode_checkpoint(json.loads(checkpoint.read_text(encoding="utf-8"))["frame"])
                assert frame.review is not None
                return frame.review

            help_ = writer.open_outline_help(text)
            help_.open_preview(help_.view().revision)
            responses.append(guide(assessment, new_todos=[required, improvement]))
            initial = help_.view()
            await help_.reevaluate(initial.revision, initial.state_revision)
            responses.append(guide(assessment, context_updates=context_decisions, proposal=proposal))
            await help_.guide(help_.view().revision, author_input + " " + raw_marker)
            view = help_.view()
            self.assertNotEqual(view.evaluation_state, "current")
            responses.append(guide(assessment))
            await help_.reevaluate(view.revision, view.state_revision)
            view = help_.view()
            self.assertEqual(view.text, text)
            self.assertEqual(view.status, OutlineWritingStatus.IN_PROGRESS)
            self.assertEqual((view.counts.required_remaining, view.counts.improvement_remaining,
                              view.counts.deferred_remaining), (1, 1, 0))
            req, opt = view.todos
            self.assertEqual((req.scope, req.related_sections), ("overall", ("intent", "reflection")))
            self.assertEqual({row.section for row in view.section_states if req.id in row.related_todo_ids},
                             {"intent", "reflection"})
            self.assertEqual(sum(row.counts.required_remaining for row in view.section_states), 0)
            self.assertEqual({idea.status for idea in view.working_context.ideas}, {"confirmed", "pending", "rejected"})
            self.assertNotIn(raw_marker.encode(), checkpoint.read_bytes())
            raw = next(entry for entry in writer.list_history().entries if raw_marker in entry.title)
            self.assertIn(raw_marker, writer.read_history(raw.record_id).request["answer"])

            original_proposal = view.proposed_edit
            assert original_proposal is not None
            card = next(item for item in view.proposal_history if item.id == original_proposal.id)
            self.assertEqual(card.history_record_id, raw.record_id)
            self.assertTrue(next(ref for ref in view.history_refs if ref.record_id == raw.record_id).plot_accepted)
            from story_writing_agents.writing_outline import encode_checkpoint
            legacy_frame = encode_checkpoint(help_._frame())
            for item in legacy_frame["proposal_history"]:
                item.pop("history_record_id")
            decoded = decode_checkpoint(legacy_frame)
            self.assertIsNone(next(item for item in decoded.proposal_history if item.id == card.id).history_record_id)
            preview = help_.preview_edit(view.revision, view.state_revision, original_proposal.id)
            self.assertIn(proposal["replacement"], preview)
            self.assertEqual(help_.view().text, text)
            view = help_.view()
            help_.reject_edit(view.revision, view.state_revision, original_proposal.id)
            self.assertEqual(help_.view().text, text)
            with self.assertRaises(OutlineStale):
                help_.apply_edit(help_.view().revision, original_proposal.id)
            rejected = help_.view()
            self.assertTrue(rejected.feedback_pending)
            self.assertEqual(rejected.proposal_history[-1].status, "rejected")
            responses.append(guide(context_updates=context, question="What relationship should the observation convey?"))
            count = len(calls)
            await help_.follow_up(rejected.revision, rejected.state_revision)
            self.assertEqual(len(calls), count + 1)
            self.assertEqual(calls[-1].phase, "guide")
            self.assertFalse(help_.view().feedback_pending)
            self.assertEqual(help_.view().text, text)

            def decide(todo_id, action, reason):
                view = help_.view()
                before = view.revision
                help_.decide_todo(view.revision, view.state_revision, todo_id, action, reason)
                self.assertEqual(help_.view().revision, before)

            view = help_.view()
            responses.append(guide(assessment, context_updates=context))
            await help_.start_todo(view.revision, view.state_revision, opt.id)
            self.assertEqual(calls[-1].phase, "guide")
            self.assertEqual(calls[-1].payload["focus_requested"], "experience")
            self.assertEqual(calls[-1].payload["action"], {"kind": "start", "todo_id": opt.id})
            self.assertEqual(calls[-1].payload["previous_review"]["current_section"], "experience")
            self.assertIsNone(calls[-1].payload["author_input"])
            self.assertIsNone(calls[-1].writer_task["answer"])
            self.assertEqual(help_.view().current_todo_id, opt.id)
            decide(req.id, "deferred", "Focus on the observation.")
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.REQUIRED_DEFERRED)
            self.assertEqual((view.counts.required_remaining, view.counts.deferred_remaining), (1, 1))
            self.assertNotEqual(view.recommended_todo_id, req.id)
            pending = next(idea for idea in view.working_context.ideas if idea.status == "pending")
            forged = "The author never supplied this quote."
            advice = "관찰과 성찰이 만나는 지점을 비교해 봅시다."
            question = "그 장면에서 달라진 점은 무엇인가요?"
            held_idea = f"idea:{pending.id}"
            held_assessment = "assessment:reflection"
            held_task = f"todo:{req.id}"
            mixed = guide(
                message=advice, question=question, proposal={**proposal, "section": "reflection"},
                context_updates={**context, "existing_ideas": {pending.id: {
                    "text": pending.text, "status": "confirmed", "reason": "Plot inferred agreement.", "author_evidence": forged,
                }}},
                scope_assessments=[dict(assessment["reflection"], section="reflection", related_evidence=[])],
                todo_dispositions={req.id: {"disposition": "resolved", "reason": "The ending is supported.", "evidence": "새로운 관점."},
                                   opt.id: None},
                recommendation={"target_key": held_task, "reason": "Continue from the supported ending."},
                dependencies=[{"effect": "message", "requires": []}, {"effect": "question", "requires": []},
                              {"effect": held_assessment, "requires": [held_idea]},
                              {"effect": held_task, "requires": [held_assessment]},
                              {"effect": "recommendation", "requires": [held_task]},
                              {"effect": "proposal", "requires": [held_task]}],
            )
            responses.append(mixed)
            count = len(calls)
            prior = view
            view = await help_.guide(view.revision, "성찰을 예시로만 살펴보자.")
            self.assertEqual([str(call.phase) for call in calls[count:]], ["guide"])
            self.assertEqual((view.text, view.todos, view.counts, view.working_context.ideas),
                             (text, prior.todos, prior.counts, prior.working_context.ideas))
            self.assertEqual(view.review.scope_reviews, prior.review.scope_reviews)
            self.assertIsNone(view.proposed_edit)
            self.assertNotEqual(view.recommended_todo_id, req.id)
            displayed_message = advice + "\n\n원문 또는 현재 작업에 적용할 수 없는 결과: overall\n\n" + view.notice
            self.assertEqual((view.guidance.message, view.guidance.question), (displayed_message, question))
            for label in ("근거", "아이디어 변경", "항목 판정", "작업 변경", "작성안", "보류 상태"):
                self.assertIn(label, view.notice)
            mixed_entry = writer.list_history(activity="outline_guide").entries[0]
            mixed_record = writer.read_history(mixed_entry.record_id)
            mixed_raw, = (json.loads(event.content["text"]) for event in mixed_record.events if event.kind == "raw_response")
            self.assertEqual(mixed_raw["context_updates"]["existing_ideas"][pending.id]["author_evidence"], forged)
            self.assertEqual(mixed_raw["proposal"]["section"], "reflection")
            self.assertEqual(mixed_record.response["displayed"], {"message": displayed_message, "question": question})
            help_.leave(view.revision, view.state_revision)
            help_ = writer.open_outline_help(text)
            view = help_.view()
            self.assertEqual((view.todos, view.counts, view.working_context.ideas, view.proposed_edit),
                             (prior.todos, prior.counts, prior.working_context.ideas, None))
            self.assertTrue(next(ref for ref in view.history_refs if ref.record_id == mixed_entry.record_id).plot_accepted)
            restored_plot = next(row["text"] for row in help_._dialogue
                                 if row.get("history_record_id") == mixed_entry.record_id and row["role"] == "plot")
            self.assertEqual(restored_plot, displayed_message + "\n" + question)
            self.assertNotIn(forged, restored_plot)
            decide(req.id, "excluded", "Leave the reflection open.")
            self.assertEqual(help_.view().status, OutlineWritingStatus.REQUIRED_MET)
            decide(opt.id, "completed", "The current detail is sufficient.")
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.COMPLETE)
            self.assertTrue(view.complete)
            # A new label for the same normalized work cannot bypass exclusion.
            excluded = view.todos[0]
            responses.append(guide(assessment, context_updates=context, new_todos=[{
                **required, "issue_key": "new-label", "task": "  CONNECT   THE REFLECTION TO THE STATED PURPOSE. ",
            }]))
            with self.assertRaises(OutlineError):
                await help_.reevaluate(view.revision, view.state_revision)
            self.assertEqual(help_.view().todos[0], excluded)
            self.assertEqual(len(help_.view().todos), 2)
            self.assertEqual(help_.view().counts.required_remaining, 0)
            self.assertTrue(checkpoint_review().evaluation_failed)
            self.assertFalse(help_.view().persistence_notices)
            # Existing identities are keyed exactly once. New entries cannot
            # repeat an identity, and prior decisions cannot become pending
            # merely because Plot supplied an update without author evidence.
            prior_ideas = help_.view().working_context.ideas
            protected = next(idea for idea in prior_ideas if idea.status == "confirmed")
            unagreed = {"text": protected.text, "status": "pending",
                        "reason": "Plot reopened this choice.", "author_evidence": None}
            for answer, updates in (
                (None, {"ideas": [{**unagreed, "idea_id": protected.id}] * 2}),
                (None, {"ideas": [{**unagreed, "idea_id": None}]}),
                (None, {"existing_ideas": {protected.id: unagreed}}),
                ("Continue the walk.", {"existing_ideas": {protected.id: unagreed}}),
            ):
                responses.append(guide(assessment, context_updates={**context, **updates}))
                view = help_.view()
                with self.assertRaises(OutlineError):
                    await help_.guide(view.revision, answer)
                self.assertEqual(help_.view().working_context.ideas, prior_ideas)
                self.assertEqual(help_.view().text, text)
                schema = calls[-1].output_schema["properties"]["context_updates"]["properties"]["existing_ideas"]
                self.assertEqual(set(schema["required"]), {idea.id for idea in prior_ideas})
                self.assertFalse(schema["additionalProperties"])
            responses.append(guide(assessment, context_updates=context))
            view = help_.view()
            await help_.reevaluate(view.revision, view.state_revision)
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.COMPLETE)
            last_review = checkpoint_review()

            responses.append(guide(
                assessment, context_updates=context,
                evaluation={"coverage": "insufficient", "reason": "Partial review only.", "overall_observation": "No new conclusion."},
                new_todos=[{**required, "issue_key": "unsupported-new-task", "task": "Add an unsupported requirement."}],
                todo_dispositions={
                    req.id: {"disposition": "resolved", "reason": "Unsupported resolution.", "evidence": None},
                    opt.id: {"disposition": "continuing", "reason": "Retain author choice.", "evidence": None},
                },
                recommended_todo_id=req.id,
            ))
            await help_.reevaluate(view.revision, view.state_revision)
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            self.assertEqual(checkpoint_review().evaluation, last_review.evaluation)
            self.assertEqual(view.todos, last_review.todos)

            # Insufficient coverage at the exact same digest is still stale,
            # and the old evaluation and explicit author decisions survive.
            responses.append(guide(
                assessment, context_updates=context,
                evaluation={"coverage": "insufficient", "reason": "Partial review only.", "overall_observation": "No new conclusion."},
            ))
            await help_.reevaluate(view.revision, view.state_revision)
            self.assertIsNone(calls[-1].payload["author_input"])
            self.assertIsNone(calls[-1].writer_task["answer"])
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            self.assertFalse(view.complete)
            self.assertTrue(checkpoint_review().evaluation_needs_refresh)
            self.assertEqual(checkpoint_review().evaluation, last_review.evaluation)
            self.assertEqual(view.review.evaluation.overall_observation, last_review.evaluation.overall_observation)
            self.assertEqual(view.evaluation_state, "insufficient")
            self.assertIsNone(view.guidance.response_metadata)
            from story_writing_agents.writing_history_presentation import outline_dialogue_turn
            latest = writer.list_history(conversation_id=help_.history_group_id, activity="outline_review", limit=1).entries[0]
            projected = outline_dialogue_turn(writer.read_history(latest.record_id))
            self.assertIsNone(projected["response_metadata"])
            self.assertEqual(checkpoint_review().evaluation.outline_sha256, sha256(text.encode()).hexdigest())
            self.assertEqual(view.todos, last_review.todos)
            original_answer = next(answer for answer in view.answers if raw_marker in answer.text)
            help_.leave(view.revision, view.state_revision)
            help_ = writer.open_outline_help(text)
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            self.assertEqual(checkpoint_review().evaluation, last_review.evaluation)
            self.assertEqual(view.todos, last_review.todos)
            self.assertEqual(view.working_context.ideas, last_review.working_context.ideas)
            self.assertIn(original_answer, view.answers)
            self.assertIsNone(view.default_answer_id)

            correction = "Change the focus to shared moments."
            corrected_context = {**context, "intent": "Shared moments"}
            responses.append(guide(
                assessment, context_updates=corrected_context, todo_dispositions={
                    req.id: {"disposition": "reconsider", "reason": "The intention changed.", "evidence": "산책의 의미."},
                    opt.id: {"disposition": "continuing", "reason": "Retain author choice.", "evidence": None},
                },
            ))
            await help_.guide(view.revision, correction, focus="overall")
            view = help_.view()
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            self.assertEqual(view.working_context.intent, "Shared moments")
            self.assertEqual(view.working_context.ideas, last_review.working_context.ideas)
            self.assertEqual(view.todos[0].id, req.id)
            self.assertEqual(view.todos[0].author_decision, last_review.todos[0].author_decision)
            self.assertIsNotNone(view.todos[0].reopen_suggestion)
            decide(req.id, "reopen", "Reconsider the connection.")
            history = next(todo for todo in checkpoint_review().todos if todo.id == req.id).decision_history
            self.assertEqual([(item.action, item.reason) for item in history], [("deferred", "Focus on the observation."), ("excluded", "Leave the reflection open.")])
            responses.append(guide(assessment))
            view = help_.view()
            await help_.reevaluate(view.revision, view.state_revision)
            self.assertEqual(help_.view().status, OutlineWritingStatus.IN_PROGRESS)

            previous_ideas = help_.view().working_context.ideas
            confirmed = next(idea for idea in previous_ideas if idea.status == "confirmed")
            rejected = next(idea for idea in previous_ideas if idea.status == "rejected")
            withdrawal = ("I withdraw my earlier acceptance of the walk.",
                          "I withdraw my rejection of the invented ending.")
            responses.append(guide(assessment, context_updates={**corrected_context, "existing_ideas": {
                idea.id: {"text": idea.text, "status": "pending",
                 "reason": "Author withdrew the prior decision.", "author_evidence": quote}
                for idea, quote in zip((confirmed, rejected), withdrawal, strict=True)
            }}))
            view = help_.view()
            await help_.guide(view.revision, " ".join(withdrawal))
            ideas = {idea.id: idea for idea in help_.view().working_context.ideas}
            self.assertEqual(set(ideas), {idea.id for idea in previous_ideas})
            self.assertEqual(tuple(ideas[idea.id].status for idea in (confirmed, rejected)), ("pending", "pending"))
            self.assertEqual(tuple(ideas[idea.id].author_evidence for idea in (confirmed, rejected)), withdrawal)

            # The author can change direction to a section with no open TODO.
            # The earlier required work remains open and the new direction
            # governs subsequent guidance even across incomplete evaluation.
            responses.append(guide(assessment, focus="reflection", context_updates=corrected_context))
            view = help_.view()
            await help_.start_todo(view.revision, view.state_revision, req.id)
            view = help_.view()
            self.assertEqual(view.current_todo_id, req.id)
            route = "I want to work on the experience now."
            direction = "The encounter should matter more than the weather."
            scope_request = f"{route} {direction}"
            responses.append(guide(context_updates=corrected_context, work_transition={
                "work_key": "scope:experience", "author_evidence": route, "continuation_input": direction,
            }))
            responses.append(guide(assessment, focus="experience", context_updates=corrected_context))
            before = len(calls)
            await help_.guide(view.revision, scope_request)
            view = help_.view()
            self.assertEqual([str(call.phase) for call in calls[before:]], ["guide", "guide"])
            self.assertEqual((calls[-1].payload["action"]["source"], calls[-1].payload["action"]["work_key"]), ("author_transition", "scope:experience"))
            self.assertEqual(calls[-1].payload["author_input"], scope_request)
            self.assertEqual(view.current_section, "experience")
            self.assertEqual(view.guidance.focus.section, "experience")
            self.assertIsNone(view.current_todo_id)
            self.assertEqual(view.todos[0].id, req.id)
            self.assertEqual(view.todos[0].status.value, "open")
            self.assertEqual(view.todos[1].status.value, "completed")
            self.assertEqual(view.counts.required_remaining, 1)
            responses.append(guide(
                assessment, context_updates=corrected_context,
                evaluation={"coverage": "insufficient", "reason": "Partial review only.", "overall_observation": "No new conclusion."},
            ))
            await help_.reevaluate(view.revision, view.state_revision)
            view = help_.view()
            self.assertEqual(calls[-1].phase, "review")
            self.assertIsNone(calls[-1].payload["focus_requested"])
            self.assertEqual(calls[-1].payload["previous_review"]["current_section"], "experience")
            self.assertIsNone(calls[-1].payload["author_input"])
            self.assertEqual(view.current_section, "experience")
            self.assertIsNone(view.guidance.focus)
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            help_.leave(view.revision, view.state_revision)
            help_ = writer.open_outline_help(text)
            view = help_.view()
            self.assertEqual(view.current_section, "experience")
            self.assertEqual(view.todos[0].id, req.id)
            self.assertEqual(view.todos[0].status.value, "open")
            self.assertEqual(view.counts.required_remaining, 1)

            started, release = asyncio.Event(), asyncio.Event()

            async def delayed(_request):
                started.set()
                await release.wait()
                return guide(assessment, context_updates=corrected_context)

            responses.append(delayed)
            view = help_.view()
            pending = asyncio.create_task(help_.guide(view.revision))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                decide(req.id, "deferred", "Author's newer decision.")
                self.assertEqual(help_.view().text, text)
            finally:
                release.set()
                with self.assertRaises(OutlineStale):
                    await asyncio.wait_for(pending, timeout=5)
            self.assertFalse(help_.view().evaluating)
            self.assertEqual(help_.view().todos[0].author_decision.reason, "Author's newer decision.")
            self.assertEqual(help_.view().todos[0].status.value, "deferred")

            prior = checkpoint_review()
            for invalid in (
                guide(assessment, new_todos=[{**required, "issue_key": " CROSS-CONFLICT ", "task": "Rephrased duplicate."}],
                      context_updates=corrected_context),
                *(guide(assessment, context_updates=corrected_context, new_todos=[{
                    **required, "issue_key": key, "task": "A distinct task.", "reason": "Distinct reasoning.", "evidence": None,
                }]) for key in ("bad\0key", " -_ ")),
                guide(assessment, context_updates=corrected_context, message="Invalid\0message."),
                guide(assessment, context_updates={**corrected_context, "ideas": [{
                    "idea_id": None, "text": "Unagreed invention", "status": "confirmed",
                    "reason": "Plot invented it.", "author_evidence": None,
                }]}),
            ):
                responses.append(invalid)
                view = help_.view()
                with self.assertRaises(OutlineError):
                    if invalid["context_updates"].get("ideas"):
                        await help_.guide(view.revision)
                    else:
                        await help_.reevaluate(view.revision, view.state_revision)
                self.assertEqual(help_.view().todos, prior.todos)
                self.assertEqual(checkpoint_review().evaluation, prior.evaluation)
                self.assertEqual(help_.view().text, text)

            revision_request = "Please propose a clearer description of the bakery observation."
            async def wrong_target(request):
                from story_writing_agents.writing_outline._assembly import source_units
                self.assertEqual(request.payload["author_input"], revision_request)
                source = next(unit.id for unit in source_units(text, sentences=False)
                              if unit.section == "intent" and unit.kind == "text")
                # Read access and write authority have independent scopes.
                self.assertIn(source, [row["id"] for row in plot_fixture_index(request)["editable_sources"]])
                return guide(assessment, context_updates=corrected_context, proposal={
                    **proposal, "operation": "replace", "source_id": source,
                })

            for bad_proposal in (
                wrong_target,
                guide(assessment, context_updates=corrected_context, proposal={
                    "operation": "replace", "source_id": "unknown-source",
                    "replacement": "Invalid source.", "reason": "Outside selection.",
                }),
                guide(assessment, context_updates=corrected_context, proposal={**proposal, "preset": "commentary"}),
            ):
                responses.append(bad_proposal)
                view = help_.view()
                with self.assertRaises(OutlineError):
                    await help_.guide(view.revision, revision_request, focus="experience", state_revision=view.state_revision)
                self.assertEqual(help_.view().text, text)

            async def replace_source(request):
                self.assertEqual(request.payload["author_input"], revision_request)
                source = next(row["id"] for row in plot_fixture_index(request)["editable_sources"]
                              if row["section"] == "experience" and row["kind"] == "text")
                return guide(assessment, context_updates=corrected_context, proposal={
                    "operation": "replace", "source_id": source, "replacement": "고소한 빵 냄새.",
                    "reason": "Clarify the writer's wording.",
                })

            responses.append(replace_source)
            view = help_.view()
            await help_.guide(view.revision, revision_request, focus="experience", state_revision=view.state_revision)
            view = help_.view()
            replace_proposal = view.proposed_edit
            assert replace_proposal is not None
            self.assertEqual(replace_proposal.section, "experience")
            replacement_preview = help_.preview_edit(view.revision, view.state_revision, replace_proposal.id)
            self.assertEqual(replacement_preview, text.replace("빵 냄새.", "고소한 빵 냄새."))
            help_.reject_edit(view.revision, view.state_revision, replace_proposal.id)
            self.assertEqual(help_.view().text, text)
            view = help_.view()
            responses.append(guide(context_updates=corrected_context))
            await help_.follow_up(view.revision, view.state_revision)

            responses.append(guide(assessment, proposal=proposal, context_updates=corrected_context))
            view = help_.view()
            await help_.guide(view.revision, "Reconsider the earlier observation wording.",
                              focus="experience", state_revision=view.state_revision)
            view = help_.view()
            self.assertEqual(calls[-1].payload["previous_review"]["working_context"]["intent"], "Shared moments")
            self.assertFalse(calls[-1].payload["reevaluate"])
            renewed = view.proposed_edit
            assert renewed is not None
            expected = help_.preview_edit(view.revision, view.state_revision, renewed.id)
            help_.apply_edit(help_.view().revision, renewed.id)
            view = help_.view()
            self.assertEqual(view.text, expected)
            self.assertEqual(view.text.count(proposal["replacement"]), 1)
            self.assertEqual(view.structure.section("intent").text, inspect_outline(text).section("intent").text)
            self.assertEqual(view.structure.section("reflection").text, inspect_outline(text).section("reflection").text)
            self.assertEqual(view.status, OutlineWritingStatus.EVALUATION_NEEDED)
            with self.assertRaises(OutlineStale):
                help_.apply_edit(view.revision, renewed.id)
            self.assertEqual(writer.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
            self.assertIsNone(writer.read_saved_outline_review().content)

            prior = checkpoint_review()
            count = len(calls)
            help_.edit(view.revision, view.text + "\n" + "가" * (192 * 1024 // 3 + 1))
            view = help_.view()
            async def unread_large_draft(request):
                from story_writing_agents.writing_outline._references import OutlineProviderResult
                self.assertNotIn("draft", request.payload)
                self.assertGreater(len(plot_fixture_source(request, "outline/draft").encode()), 192 * 1024)
                # Preserve the prior review when Plot expressly reports insufficient coverage.
                reply = guide(assessment, todo_dispositions={
                    id_: {"disposition": "continuing", "reason": "Prior work.", "evidence": None}
                    for id_ in request.output_schema["properties"]["todo_dispositions"]["properties"]
                }, evaluation={"coverage": "insufficient", "reason": "Some target remains unverified.",
                               "overall_observation": "Prior result remains."})
                return OutlineProviderResult(plot_fixture_reply(request, reply), ())
            responses.append(unread_large_draft)
            await help_.reevaluate(view.revision, view.state_revision)
            self.assertEqual(len(calls), count + 1)
            self.assertEqual(checkpoint_review().evaluation, prior.evaluation)
            self.assertEqual(help_.view().todos, prior.todos)
            self.assertEqual(help_.view().status, OutlineWritingStatus.EVALUATION_NEEDED)
            help_.edit(help_.view().revision, expected)
            history = writer.list_history().entries
            help_.discard(help_.view().revision)
            self.assertEqual(writer.list_history().entries, history)
            await self._exercise_structural_outline_evidence(writer, responses, guide, judgment, calls)
            await self._exercise_outline_todo_corrections(writer, responses, guide, judgment, calls)
            self.assertEqual(writer.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
            self.assertEqual(check_output(["git", "rev-parse", branch], cwd=writer.root), head)

    async def _exercise_structural_outline_evidence(self, writer, responses, guide, judgment, calls) -> None:
        from story_writing_agents.writing_outline import OutlineUnavailable

        text = (
            "# 전체 개요\n\n- 기본 조합: 소설\n\n"
            "## 주제 및 기획 의도\n\n선택의 의미.\n\n"
            "## 주요 인물\n\n편지를 받은 여행자.\n\n"
            "## 줄거리 전개\n\n여행자가 기차역에 도착한다.\n"
        )
        assessment = {"intent": judgment("선택의 의미."), "characters": judgment("편지를 받은 여행자."),
                      "plot": judgment("여행자가 기차역에 도착한다."), "ending": judgment(None)}
        context = {"intent": None, "ideas": [], "open_questions": [], "next_direction": None}
        help_ = writer.open_outline_help(text)
        responses.append(guide(assessment))
        initial = help_.view()
        await help_.reevaluate(initial.revision, initial.state_revision)
        responses.append(guide(assessment, context_updates={**context, "ideas": [{
            "idea_id": None, "text": "An open ending", "status": "pending",
            "reason": "An option for discussion.", "author_evidence": None,
        }]}))
        await help_.guide(help_.view().revision, "Let's discuss possible endings.")
        view = help_.view()
        ending, = view.todos
        idea, = view.working_context.ideas
        self.assertEqual((ending.id, ending.status.value, ending.evidence), ("structure:ending", "open", None))
        author_choice = "I choose an open ending."
        decision = {**context, "existing_ideas": {idea.id: {
            "text": idea.text, "status": "confirmed", "reason": "Author chose the ending.", "author_evidence": author_choice,
        }}}
        disposition = {"disposition": "continuing", "reason": "The ending is unwritten.", "evidence": None}
        responses.append(guide(assessment, context_updates=decision, todo_dispositions={
            ending.id: {**disposition, "evidence": author_choice},
        }))
        with self.assertRaises(OutlineUnavailable):
            await help_.guide(view.revision, author_choice)
        self.assertEqual(help_.view().working_context.ideas, (idea,))
        schema = calls[-1].output_schema
        definition = schema["properties"]["todo_dispositions"]["properties"][ending.id]["$ref"].split("/")[-1]
        self.assertEqual(schema["$defs"][definition]["properties"]["evidence"], {"type": "null"})

        responses.append(guide(assessment, context_updates=decision, todo_dispositions={ending.id: disposition}))
        await help_.guide(help_.view().revision, author_choice)
        view = help_.view()
        confirmed, = view.working_context.ideas
        self.assertEqual((confirmed.id, confirmed.status, confirmed.author_evidence), (idea.id, "confirmed", author_choice))
        self.assertEqual((view.text, view.todos, view.counts.required_remaining), (text, (ending,), 1))
        help_.leave(view.revision, view.state_revision)
        help_ = writer.open_outline_help(text)
        self.assertEqual(help_.view().working_context.ideas, (confirmed,))
        self.assertEqual(help_.view().todos, (ending,))

        help_.open_preview(help_.view().revision)
        evidence = "여행자가 마지막 기차를 바라본다."
        help_.edit(help_.view().revision, text + "\n## 결말\n\n" + evidence + "\n")
        responses.append(guide({**assessment, "ending": {**judgment(evidence), "satisfied": False}}))
        view = help_.view()
        await help_.reevaluate(view.revision, view.state_revision)
        observed, = help_.view().todos
        self.assertEqual((observed.id, observed.status.value, observed.evidence), (ending.id, "open", evidence))
        responses.append(guide({**assessment, "ending": judgment(evidence)}))
        view = help_.view()
        await help_.reevaluate(view.revision, view.state_revision)
        view = help_.view()
        self.assertEqual((view.todos[0].id, view.todos[0].status.value), (ending.id, "completed"))
        self.assertTrue(view.complete)
        self.assertEqual(view.working_context.ideas, (confirmed,))
        help_.discard(view.revision)

    async def _exercise_outline_todo_corrections(self, writer, responses, guide, judgment, calls) -> None:
        from dataclasses import asdict

        from story_writing_agents.writing_outline import OutlineError, OutlineWritingStatus
        from story_writing_agents.writing_outline._review import MAX_TODO_EVIDENCE_QUOTES

        text = (
            "# 전체 개요\n\n- 기본 조합: 소설\n\n"
            "## 주제 및 기획 의도\n\n귀향의 의미.\n\n"
            "## 주요 인물\n\n편지를 받은 여행자.\n\n"
            "## 세계관 개요\n\n섬을 떠날 수 없다. 함께 기다린다.\n\n"
            "## 줄거리 전개\n\n편지를 읽고 기다린다.\n\n"
            "## 결말\n\n여행자들이 함께 귀항한다. 함께 기다린다.\n"
        )
        assessment = {section: judgment(quote) for section, quote in (
            ("intent", "귀향의 의미."), ("characters", "편지를 받은 여행자."),
            ("world", "섬을 떠날 수 없다."), ("plot", "편지를 읽고 기다린다."),
            ("ending", "여행자들이 함께 귀항한다."),
        )}
        evidence = [{"section": section, "quote": assessment[section]["evidence"]}
                    for section in ("world", "ending")]
        cross = {"issue_key": "return-conflict", "scope": "overall", "related_sections": ["characters"],
                 "task": "Explain why the travelers hesitate to leave.", "importance": "required",
                 "reason": "An unconfirmed explanation was assumed.", "evidence": evidence}
        optional = {"issue_key": "character-detail", "scope": "characters", "related_sections": ["characters"],
                    "task": "Add character detail.", "importance": "improvement", "reason": "Optional depth.",
                    "evidence": "편지를 받은 여행자."}
        context = {"intent": None, "ideas": [], "open_questions": [], "next_direction": None}
        help_ = writer.open_outline_help(text)
        responses.append(guide(assessment, new_todos=[cross, optional], context_updates=context))
        await help_.reevaluate(help_.view().revision, help_.view().state_revision)
        first = help_.view()
        req, opt = first.todos
        self.assertEqual((first.evaluation_state, first.counts.required_remaining), ("current", 1))
        self.assertEqual({state.section for state in first.section_states if req.id in state.related_todo_ids},
                         {"world", "ending", "characters"})
        initial_entry = writer.list_history(activity="outline_review").entries[0]
        initial_record = writer.read_history(initial_entry.record_id)
        initial_reply, = (json.loads(event.content["text"]) for event in initial_record.events
                          if event.kind == "raw_response")
        self.assertEqual(initial_reply["new_todos"][0]["evidence"], evidence)

        def wire_evidence(todo):
            return json.loads(json.dumps(asdict(todo)["evidence"]))

        def todo(identity):
            return next(item for item in help_.view().todos if item.id == identity)

        def decide(identity, action):
            view = help_.view()
            help_.decide_todo(view.revision, view.state_revision, identity, action, "Author's decision.")

        def disposition(action, reason, evidence=None, **changes):
            return {"disposition": action, "reason": reason, "evidence": evidence, **changes}

        async def evaluate(updates=None, *, judgments=assessment, new=()):
            view = help_.view()
            dispositions = {}
            for item in view.todos:
                action = "withdrawn" if item.withdrawn else "resolved" if item.resolved else "continuing"
                quote = None if item.id.startswith("structure:") else wire_evidence(item)
                dispositions[item.id] = disposition(action, item.reason, quote)
            dispositions.update(updates or {})
            responses.append(guide(judgments, todo_dispositions=dispositions, new_todos=list(new), context_updates=context))
            await help_.reevaluate(view.revision, view.state_revision)
            return help_.view()

        async def reject(updates=None, *, new=()):
            prior = help_.view()
            with self.assertRaises(OutlineError):
                await evaluate(updates, new=new)
            after = help_.view()
            self.assertEqual((after.text, after.todos, after.review.evaluation, after.working_context),
                             (prior.text, prior.todos, prior.review.evaluation, prior.working_context))
            self.assertEqual(after.status, OutlineWritingStatus.EVALUATION_NEEDED)

        self.assertEqual(wire_evidence(req), evidence)
        self.assertEqual(wire_evidence(opt), optional["evidence"])
        current = await evaluate({req.id: disposition("continuing", cross["reason"], evidence)})
        self.assertEqual((current.evaluation_state, tuple(item.id for item in current.todos)), ("current", (req.id, opt.id)))
        self.assertEqual(wire_evidence(todo(req.id)), evidence)
        previous = plot_fixture_payload(calls[-1])["previous_review"]["todos"][0]
        self.assertEqual(json.loads(json.dumps(previous["evidence"])), evidence)

        decide(opt.id, "completed")
        corrected = disposition("corrected", "The actual conflict is the departure restriction.", evidence,
                                task="Reconcile the departure restriction with the return.", importance="required",
                                related_sections=["world"], work_type="writing", prerequisite_issue_keys=[])
        for bad_quote in ({"section": "ending", "quote": "An invented journey."},
                          {"section": "ending", "quote": evidence[0]["quote"]}):
            await reject({req.id: {**corrected, "evidence": [evidence[0], bad_quote]}})
        for invalid_evidence in ([], [evidence[0]] * (MAX_TODO_EVIDENCE_QUOTES + 1)):
            await reject({req.id: disposition("continuing", cross["reason"], invalid_evidence)})
        await reject({req.id: disposition("continuing", cross["reason"], [evidence[0], {
            "section": "ending", "quote": evidence[0]["quote"],
        }])})
        await reject(new=[{**cross, "issue_key": "invalid-evidence", "task": "A distinct issue.",
                           "evidence": [evidence[0], {"section": "ending", "quote": "Not in the draft."}]}])
        view = await evaluate({req.id: corrected})
        changed = todo(req.id)
        self.assertEqual((changed.id, changed.issue_key, changed.scope, changed.task, changed.related_sections,
                          changed.reason, changed.importance, wire_evidence(changed)),
                         (req.id, req.issue_key, "overall", corrected["task"], ("world", "ending"),
                          corrected["reason"], "required", evidence))
        self.assertEqual((view.counts.required_remaining, view.recommended_todo_id), (1, req.id))
        self.assertEqual({state.section for state in view.section_states if req.id in state.related_todo_ids}, {"world", "ending"})
        correction_entry = writer.list_history(activity="outline_review").entries[0]
        correction_record = writer.read_history(correction_entry.record_id)
        correction_reply, = (json.loads(event.content["text"]) for event in correction_record.events
                             if event.kind == "raw_response")
        self.assertEqual(correction_reply["todo_dispositions"][req.id], corrected)
        await reject({req.id: disposition("continuing", changed.reason, [
            {"section": "characters", "quote": assessment["characters"]["evidence"]},
        ])})
        await reject(new=[{**cross, "issue_key": " RETURN-CONFLICT ", "task": "Same problem, new label."}])
        await reject(new=[{**cross, "issue_key": "different-key", "task": changed.task,
                           "related_sections": list(changed.related_sections)}])

        withdrawal = disposition("withdrawn", "The earlier interpretation was invalid.", evidence)
        view = await evaluate({req.id: withdrawal})
        self.assertEqual((todo(req.id).status.value, todo(req.id).resolved, todo(req.id).reason),
                         ("withdrawn", False, withdrawal["reason"]))
        self.assertEqual((view.status, view.counts.required_remaining, view.recommended_todo_id, view.current_todo_id),
                         (OutlineWritingStatus.COMPLETE, 0, None, None))
        self.assertEqual(wire_evidence(todo(req.id)), evidence)
        await reject(new=[{**cross, "task": changed.task}])
        view = await evaluate()
        help_.leave(view.revision, view.state_revision)
        help_ = writer.open_outline_help(text)
        self.assertEqual((help_.view().todos, help_.view().evaluation_state), (view.todos, "current"))
        self.assertEqual(writer.read_history(initial_entry.record_id), initial_record)
        self.assertEqual(writer.read_history(correction_entry.record_id), correction_record)
        self.assertEqual(wire_evidence(todo(req.id)), evidence)
        view = await evaluate({req.id: disposition("continuing", "The conflict recurred.", evidence)})
        self.assertEqual((todo(req.id).status.value, view.counts.required_remaining, len(view.todos)), ("open", 1, 2))
        decide(req.id, "deferred")
        await reject({req.id: disposition("reconsider", "Review the changed conflict.", [
            evidence[0], {"section": "ending", "quote": evidence[0]["quote"]},
        ])})
        view = await evaluate({req.id: disposition("reconsider", "Review the changed conflict.", evidence)})
        held = todo(req.id)
        self.assertEqual(held.status.value, "deferred")
        self.assertEqual(json.loads(json.dumps(asdict(held.reopen_suggestion)["evidence"])), evidence)
        self.assertEqual(view.counts.deferred_remaining, 1)
        decide(req.id, "reopen")
        help_.open_preview(view.revision)
        help_.edit(help_.view().revision, text + "\n구조선만 섬을 떠날 수 있다.\n")
        view = await evaluate({req.id: disposition("resolved", "The content now establishes an exception.", evidence)})
        self.assertEqual((todo(req.id).status.value, todo(req.id).resolved, view.counts.required_remaining), ("completed", True, 0))

        optional_correction = disposition("corrected", "Clarify the task.", optional["evidence"],
                                         task="Clarify the traveler's motivation.", importance="improvement",
                                         related_sections=["characters"])
        for action in ("deferred", "excluded", "completed"):
            decide(opt.id, "reopen")
            decide(opt.id, action)
            prior = todo(opt.id)
            await reject({opt.id: optional_correction})
            await reject({opt.id: disposition("withdrawn", "The task was invalid.")})
            self.assertEqual(todo(opt.id), prior)
        view = await evaluate({opt.id: disposition("reconsider", "A changed reason merits review.", optional["evidence"])})
        self.assertEqual(todo(opt.id).status.value, "completed")
        self.assertEqual(todo(opt.id).author_decision, prior.author_decision)
        self.assertEqual(todo(opt.id).reopen_suggestion.reason, "A changed reason merits review.")
        decide(opt.id, "reopen")
        view = await evaluate({opt.id: optional_correction})
        self.assertEqual((todo(opt.id).status.value, todo(opt.id).task, todo(opt.id).author_decision.action),
                         ("open", optional_correction["task"], "reopen"))

        # Structural work must be derived after applying the new semantic judgment.
        ending_evidence = assessment["ending"]["evidence"]
        incomplete = {**assessment, "ending": {**assessment["ending"], "satisfied": False}}
        ending = {"issue_key": "ending-detail", "scope": "ending", "related_sections": ["ending"],
                  "task": "Clarify the ending.", "importance": "required", "reason": "The ending lacks detail.",
                  "evidence": ending_evidence}
        view = await evaluate(judgments=incomplete, new=[ending])
        semantic, = (item for item in view.todos if item.issue_key == "ending detail")
        self.assertEqual(view.counts.required_remaining, 1)
        self.assertNotIn("structure:ending", {item.id for item in view.todos})
        for importance, expected_structure in (("improvement", "open"), ("required", "completed")):
            view = await evaluate({semantic.id: disposition("corrected", "Reassess the detail.", ending_evidence,
                                   task=ending["task"], importance=importance, related_sections=["ending"])}, judgments=incomplete)
            self.assertEqual((todo(semantic.id).importance, todo("structure:ending").status.value,
                              view.counts.required_remaining), (importance, expected_structure, 1))
        view = await evaluate({semantic.id: disposition("withdrawn", "The detail was misidentified.")}, judgments=incomplete)
        self.assertEqual((todo(semantic.id).status.value, todo("structure:ending").status.value,
                          view.counts.required_remaining), ("withdrawn", "open", 1))
        same_words = [{**cross, "issue_key": f"waiting-{section}", "task": f"Clarify waiting in {section}.",
                       "importance": "improvement", "reason": "Clarify the wait.", "related_sections": ["world", "ending"],
                       "evidence": [{"section": section, "quote": "함께 기다린다."}]} for section in ("world", "ending")]
        view = await evaluate(new=same_words)
        self.assertEqual({item.issue_key for item in view.todos if item.issue_key.startswith("waiting ")},
                         {"waiting world", "waiting ending"})
        await reject(new=[{**same_words[0], "issue_key": "relabelled-wait"}])
        pair = [{**same_words[0], "issue_key": key, "task": work}
                for key, work in (("waiting-person", "누가 기다리는가"), ("waiting-cause", "왜 기다리는가"))]
        previous_remaining = view.counts.improvement_remaining
        view = await evaluate(new=pair)
        person, cause = (next(item for item in view.todos if item.issue_key == label)
                         for label in ("waiting person", "waiting cause"))
        self.assertEqual(view.counts.improvement_remaining, previous_remaining + 2)
        decide(person.id, "completed")
        self.assertEqual((todo(person.id).status.value, todo(cause.id).status.value,
                          help_.view().counts.improvement_remaining), ("completed", "open", previous_remaining + 1))
        help_.discard(help_.view().revision)

    def _exercise_outline_recovery(self, session, worktree) -> None:
        from pathlib import Path
        from subprocess import check_output

        from story_writing_agents import WritingSession
        from story_writing_agents.writing_commands import AuthoringTarget
        from story_writing_agents.writing_outline import OutlineStale, decode_checkpoint

        saved = session.load_document(AuthoringTarget.GLOBAL_OUTLINE.value)
        original = saved.text
        assert original is not None
        head = check_output(["git", "rev-parse", "HEAD"], cwd=worktree)
        draft = original + "\nTemporary outline work.\n"
        latest = original + "\nIndependent editor edit.\n"
        newer = latest + "\nAnother editor edit.\n"
        history = session.list_history().entries
        saved_review = session.read_saved_outline_review()
        checkpoint = (
            session.root / ".git" / "story-outline-work-v1"
            / session.session_id / session._history._generation / "checkpoint.json"
        )

        help_ = session.open_outline_help(original)
        self.assertFalse(help_.view().restored_work)
        from story_writing_agents.writing_artifacts import ArtifactReference
        reference = ArtifactReference(AuthoringTarget.GLOBAL_OUTLINE.value)
        view = help_.view()
        self.assertEqual(help_.reference_selections(), ())
        help_.replace_reference_selections(view.revision, view.state_revision, (reference, reference))
        self.assertEqual(tuple(row.selection.reference for row in help_.reference_selections()), (reference,))
        help_.open_preview(help_.view().revision)
        help_.edit(help_.view().revision, draft)
        view = help_.view()
        help_.leave(view.revision, view.state_revision)
        self.assertTrue(help_.closed)
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(session.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
        self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree), head)

        restored = session.open_outline_help(original)
        self.assertTrue(restored.view().restored_work)
        self.assertEqual(restored.view().text, draft)
        self.assertEqual(restored.view().original, original)
        self.assertEqual(tuple(row.selection.reference for row in restored.reference_selections()), (reference,))
        restored.close()

        conflict = session.open_outline_help(latest)
        view = conflict.view()
        self.assertEqual(view.recovery, "conflict")
        self.assertFalse(view.restored_work)
        self.assertEqual(view.recovered_text, draft)
        self.assertEqual(view.text, draft)
        self.assertEqual(view.original, latest)
        conflict.resolve_recovery(view.revision, view.state_revision, "cancel", latest)
        self.assertTrue(conflict.closed)
        self.assertEqual(session.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)

        conflict = session.open_outline_help(latest)
        view = conflict.view()
        self.assertEqual(view.recovery, "conflict")
        self.assertEqual(view.text, draft)
        with self.assertRaises(OutlineStale):
            conflict.resolve_recovery(view.revision, view.state_revision, "resume", newer)
        conflict.resolve_recovery(view.revision, view.state_revision, "resume", latest)
        view = conflict.view()
        self.assertTrue(view.restored_work)
        self.assertEqual(view.text, draft)
        with self.assertRaises(OutlineStale):
            conflict.apply_to_editor(view.revision, newer)
        self.assertEqual(conflict.view().text, draft)
        self.assertEqual(conflict.apply_to_editor(conflict.view().revision, latest), draft)
        self.assertEqual(session.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
        self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree), head)

        # Opening a second attachment of the same physical session can restore
        # the handed-off draft even when it has not reached the saved file.
        options = {"codex_executable": Path("/fixture/codex")}
        with WritingSession(session.root, session.session_id, **options) as reopened:
            handed_off = reopened.open_outline_help(draft)
            self.assertTrue(handed_off.view().restored_work)
            self.assertEqual(handed_off.view().text, draft)
            self.assertEqual(reopened.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
            handed_off.close()
            conflict = reopened.open_outline_help(newer)
            view = conflict.view()
            self.assertEqual(view.recovery, "conflict")
            self.assertEqual(view.recovered_text, draft)
            prior = decode_checkpoint(json.loads(checkpoint.read_text(encoding="utf-8"))["frame"])
            conflict.resolve_recovery(view.revision, view.state_revision, "current", newer)
            self.assertEqual(conflict.view().text, newer)
            self.assertFalse(conflict.view().restored_work)
            self.assertEqual(conflict.view().recovery, "ready")
            self.assertNotIn("checkpoint_changed", {notice.code for notice in conflict.view().persistence_notices})
            restarted = decode_checkpoint(json.loads(checkpoint.read_text(encoding="utf-8"))["frame"])
            self.assertEqual((restarted.work_id, restarted.history_group_id), (prior.work_id, prior.history_group_id))
            self.assertEqual((restarted.original_utf8, restarted.draft_utf8), (newer.encode(), newer.encode()))
            self.assertIsNotNone(restarted.provider_work_id)
            self.assertNotEqual(restarted.provider_work_id, prior.provider_work_id or prior.work_id)
            conflict.close()
            current = reopened.open_outline_help(newer)
            self.assertTrue(current.view().restored_work)
            self.assertEqual((current.view().recovery, current.view().text), ("ready", newer))
            current.close()
            reentered = decode_checkpoint(json.loads(checkpoint.read_text(encoding="utf-8"))["frame"])
            self.assertEqual(reentered.provider_work_id, restarted.provider_work_id)
            current = reopened.open_outline_help(newer)
            current.discard(current.view().revision)
            fresh = reopened.open_outline_help(original)
            self.assertFalse(fresh.view().restored_work)
            self.assertEqual(fresh.view().text, original)
            self.assertEqual(fresh.reference_selections(), ())
            fresh.discard(fresh.view().revision)

        # Two live attachments have independent callback capabilities, but just
        # one exact checkpoint revision can own the durable update.
        with WritingSession(session.root, session.session_id, **options) as stale_writer:
            stale = stale_writer.open_outline_help(original)
            stale.open_preview(stale.view().revision)
            stale.edit(stale.view().revision, draft)
            with WritingSession(session.root, session.session_id, **options) as current_writer:
                current = current_writer.open_outline_help(original)
                self.assertEqual(current.view().text, draft)
                current.edit(current.view().revision, newer)
                authoritative = checkpoint.read_bytes()
                stale.edit(stale.view().revision, draft + "Stale attachment edit.\n")
                self.assertIn("checkpoint_changed", {notice.code for notice in stale.view().persistence_notices})
                self.assertEqual(checkpoint.read_bytes(), authoritative)
                stale.close()
                self.assertEqual(checkpoint.read_bytes(), authoritative)
                current.discard(current.view().revision)
        self.assertEqual(session.read_saved_outline_review(), saved_review)
        self.assertEqual(session.list_history().entries, history)
        self.assertEqual(session.load_document(AuthoringTarget.GLOBAL_OUTLINE.value), saved)
        self.assertEqual(check_output(["git", "rev-parse", "HEAD"], cwd=worktree), head)

    def _assert_outline_semantic_codecs(self) -> None:
        from hashlib import sha256
        from unittest.mock import patch

        from story_writing_agents.writing_outline import (
            OutlineAssessment, OutlineCheckpointFrame, OutlineEvaluation,
            OutlineHistoryRef, OutlineIdea, OutlinePreset, OutlineReviewState,
            OutlineTodo, OutlineTodoDecision, OutlineUnavailable, OutlineWorkingContext,
            decode_checkpoint, decode_saved_review, encode_checkpoint, encode_saved_review, inspect_outline,
        )
        from story_writing_agents.writing_outline import _plot
        from story_writing_agents.writing_outline._persistence import OutlineRetry

        original = (
            "# 전체 개요\r\n\r\n- 기본 조합: 에세이\r\n\r\n"
            "## 주제 및 기획 의도\r\n\r\n산책의 의미.\r\n"
            "## 경험 또는 관찰\r\n\r\n빵 냄새.\r\n"
            "## 성찰\r\n\r\n새로운 관점.\r\n"
        ).encode()
        draft = original + b"\r\nA later edit.\r\n"
        evaluation = OutlineEvaluation(
            sha256(original).hexdigest(), OutlinePreset.ESSAY,
            tuple(OutlineAssessment(section, True, "Verified.", evidence) for section, evidence in (
                ("intent", "산책의 의미."), ("experience", "빵 냄새."), ("reflection", "새로운 관점."),
            )),
            "Further work is optional.",
        )
        todo = OutlineTodo(
            "1" * 32, "connect-reflection", "overall", ("intent", "reflection"),
            "Connect reflection.", "improvement", "Clarify the connection.", "새로운 관점.",
            author_decision=OutlineTodoDecision("deferred", "Keep the opening."),
        )
        context = OutlineWorkingContext("Personal essay", (
            OutlineIdea("2" * 32, "Keep the walk", "confirmed", "Author chose it", "Keep the walk"),
            OutlineIdea("3" * 32, "A second walk", "pending", "Consider later", None),
            OutlineIdea("4" * 32, "Invented ending", "rejected", "Author declined", "No invented ending"),
        ), ("What changed?",), "Develop the reflection.")
        review = OutlineReviewState(evaluation, (todo,), context, None, None, current_section="reflection")
        frame = OutlineCheckpointFrame(
            "5" * 32, original, draft, evaluation.outline_sha256,
            1, 3, "handed_off", True, None, review, (), "6" * 32,
            (OutlineHistoryRef("7" * 32, "a1", True, True),),
        )
        encoded = encode_checkpoint(frame)
        self.assertEqual(decode_checkpoint(encoded), frame)
        self.assertNotIn("retries", encoded)
        retry = OutlineRetry(
            "9" * 32, "guide", frame.draft_revision, "scope:reflection", "a" * 64,
            state="failed", text="Keep the walk.", answer_id="a1", error="Fixture request failed.",
        )
        retry_frame = replace(frame, retries=(retry,))
        with_retry = encode_checkpoint(retry_frame)
        self.assertEqual(decode_checkpoint(with_retry), retry_frame)
        retry_wire, = with_retry["retries"]
        for retries in (
            [retry_wire, retry_wire],
            [{**retry_wire, "operation": "apply-edit"}],
            [{**retry_wire, "reference_basis": "unknown"}],
        ):
            with self.assertRaises(ValueError):
                decode_checkpoint({**with_retry, "retries": retries})
        restarted_frame = replace(frame, provider_work_id="8" * 32)
        self.assertEqual(decode_checkpoint(encode_checkpoint(restarted_frame)), restarted_frame)
        review_instructions = _plot.plot_instructions(_plot.OutlinePhase.REVIEW)
        self.assertIn("Never resolve a previously open writing issue", review_instructions)
        self.assertIn("An open decision task may resolve from an explicitly verified author decision", review_instructions)
        from story_writing_agents._plot_persona import PLOT_PERSONA_INSTRUCTIONS

        speaking_phases = {_plot.OutlinePhase.GUIDE, _plot.OutlinePhase.REVIEW, _plot.OutlinePhase.EDIT}
        for phase in _plot.OutlinePhase:
            self.assertEqual(_plot.plot_instructions(phase).count(PLOT_PERSONA_INSTRUCTIONS), int(phase in speaking_phases))
        self.assertEqual(_plot.plot_session_instructions().count(PLOT_PERSONA_INSTRUCTIONS), 1)
        legacy_todo = {key: value for key, value in encoded["review"]["todos"][0].items()
                       if key not in ("withdrawn", "policy_version", "decision_history")}
        legacy_evaluation = {key: value for key, value in encoded["review"]["evaluation"].items() if key != "rule_version"}
        legacy_review = {**encoded["review"], "todos": [legacy_todo], "evaluation": legacy_evaluation}
        self.assertEqual(decode_checkpoint({**encoded, "review": legacy_review}), frame)
        earlier_review = {key: value for key, value in encoded["review"].items() if key != "current_section"}
        self.assertIsNone(decode_checkpoint({**encoded, "review": earlier_review}).review.current_section)
        self.assertEqual((encoded["original_sha256"], encoded["draft_sha256"]),
                         (sha256(original).hexdigest(), sha256(draft).hexdigest()))
        legacy_history_refs = [{"record_id": "7" * 32, "answer_id": "a1", "plot_accepted": True, "applied": True}]
        self.assertEqual(encoded["history_refs"], [{**legacy_history_refs[0], "work_key": None}])
        legacy_checkpoint = {key: value for key, value in encoded.items() if key not in (
            "proposal_history", "feedback", "work_paused", "initial_evaluation_started", "pending_feedback", "provider_work_id", "reference_selections",
        )}
        self.assertEqual(decode_checkpoint({**legacy_checkpoint, "review": legacy_review,
                                          "history_refs": legacy_history_refs}), frame)
        for invalid in (
            {**encoded, "schema_version": True},
            {**encoded, "draft_sha256": "0" * 64},
            {**encoded, "state_revision": 0},
            {**encoded, "history_refs": encoded["history_refs"] * 2},
            {**encoded, "provider_work_id": "invalid"},
            {**encoded, "dialogue": ["Raw transcript does not belong here."]},
        ):
            with self.assertRaises(ValueError):
                decode_checkpoint(invalid)
        with self.assertRaises(ValueError):
            encode_saved_review(frame, saved_outline_sha256=frame.original_sha256)
        payload = encode_saved_review(frame, saved_outline_sha256=frame.draft_sha256)
        assert payload is not None
        self.assertEqual(encode_saved_review(retry_frame, saved_outline_sha256=frame.draft_sha256), payload)
        saved = decode_saved_review(payload)
        legacy_saved = {**json.loads(payload), "review": legacy_review}
        self.assertEqual(decode_saved_review(json.dumps(legacy_saved).encode()), saved)
        self.assertEqual(saved.outline_sha256, frame.draft_sha256)
        self.assertEqual(saved.review, review)
        self.assertEqual(saved.review.evaluation.outline_sha256, frame.original_sha256)
        quality = "필드별 역할 · 산책의 의미.\n\n핵심 연결 · 빵 냄새와 새로운 관점."
        updated = replace(evaluation, quality_observation=quality)
        updated_frame = replace(frame, review=replace(review, evaluation=updated))
        self.assertEqual(decode_checkpoint(encode_checkpoint(updated_frame)), updated_frame)
        updated_payload = encode_saved_review(updated_frame, saved_outline_sha256=frame.draft_sha256)
        self.assertEqual(decode_saved_review(updated_payload).review.evaluation, updated)
        self.assertEqual(updated.detail_observation, f"{evaluation.overall_observation}\n\n{quality}")
        with self.assertRaises(ValueError):
            decode_saved_review(json.dumps({
                "schema_version": 1, "outline_sha256": frame.draft_sha256, "review": {"unknown": True},
            }).encode())

        # Delivery observations remain qualified by logical version and exact range.
        # Whole creative reference authority is independent of the selected TODO.
        from story_writing_agents.writing_outline._references import (
            DRAFT, RULES, OutlineDeliveredRange, build_reference_index, relevant_scopes,
        )
        source = original.decode()
        structure = inspect_outline(source)
        allowed = relevant_scopes(structure, "experience", ())
        index = build_reference_index(structure, source, allowed, full=False)
        self.assertIn("experience", index.draft_ranges)
        self.assertIn("reflection", index.draft_ranges)
        index.validate_delivered(())
        delivered = tuple(OutlineDeliveredRange(
            ref.path, ref.sha256, ref.start_line, ref.last_line, "fixture-read",
        ) for ref in index.references)
        index.validate_delivered(delivered)
        index.validate_delivered(tuple(row for row in delivered if row.path != RULES))
        with self.assertRaises(ValueError):
            index.validate_delivered(tuple(OutlineDeliveredRange(
                row.path, "0" * 64, row.start_line, row.end_line, row.call_id,
            ) for row in delivered))
        with self.assertRaises(ValueError):
            index.validate_delivered((replace(delivered[0], end_line=delivered[0].end_line + 1),))
        full_index = build_reference_index(structure, source, relevant_scopes(structure, None, ()), full=True)
        self.assertEqual(tuple((ref.path, ref.sha256) for ref in index.references),
                         tuple((ref.path, ref.sha256) for ref in full_index.references))

        from story_writing_agents.advisory_native_read import NativeReadInvocation, NativeReadRequest, NativeVirtualSnapshot
        from story_writing_agents.writing_artifacts import ArtifactLineRange, MAX_REFERENCE_UTF8_BYTES

        dialogue = tuple({"id": f"a{number}", "role": "author",
                          "text": f"History marker {number}\n\u0085\u2028\u2029\"\\" + "산책." * 3000}
                         for number in range(1, 9))
        dialogue += ({"role": "plot", "text": "What did the visitor notice?"},)
        request = _plot.guide_request(structure, source, dialogue, "experience", ())
        from story_writing_agents.writing_outline.transport import _source_changes, _source_manifest
        switched = _plot.guide_request(structure, source, dialogue, "reflection", ())
        self.assertEqual(_source_changes(_source_manifest(request), _source_manifest(switched)), [])
        changed_source = source.replace("빵 냄새.", "고소한 빵 냄새.")
        changed_request = _plot.guide_request(inspect_outline(changed_source), changed_source, dialogue, "experience", ())
        changes = _source_changes(_source_manifest(request), _source_manifest(changed_request))
        draft_change, = (item for item in changes if item["path"] == "outline/draft")
        self.assertEqual(draft_change["location_status"], "changed_window")
        self.assertEqual(draft_change["previous_sha256"], hashlib.sha256(source.encode()).hexdigest())
        self.assertEqual(draft_change["sha256"], hashlib.sha256(changed_source.encode()).hexdigest())
        self.assertEqual(draft_change["current_lines"], draft_change["previous_lines"])
        self.assertEqual(draft_change["current_lines"][0], draft_change["current_lines"][1])
        self.assertEqual(next(item["location_status"] for item in _source_changes((), _source_manifest(request))
                              if item["path"] == "outline/draft"), "previous_location_unknown")
        history, = (ref for ref in request.references if ref.path == "outline/history")
        self.assertGreater(len(history.text.encode()), MAX_REFERENCE_UTF8_BYTES)
        self.assertNotIn("History marker", json.dumps(request.payload))
        midpoint = history.last_line // 2
        self.assertGreater(midpoint, 0)
        with NativeReadInvocation.capture_virtual(
            (NativeVirtualSnapshot(history.path, history.text.encode()),), max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES,
        ) as invocation:
            native_source, = invocation.approved_sources
            bodies = [invocation.serve(NativeReadRequest(read_id, native_source.source_id, selection)).split("\n", 1)[1]
                      for read_id, selection in zip(invocation.read_ids, (
                          ArtifactLineRange(1, midpoint), ArtifactLineRange(midpoint + 1, history.last_line),
                      ))]
        self.assertEqual("".join(bodies), history.text)
        self.assertEqual(plot_fixture_payload(request)["answers"], list(dialogue))

        # Partition a real card across the native source limit, and prove
        # complete reassembly using its actual indexed document-local ranges.
        from story_writing_agents.writing_outline import _references
        cards = tuple({"edit": {"id": f"{number:032x}", "replacement": "Earlier wording " + "x" * 7000},
                       "status": "rejected", "reason": "Writer chose a different direction.", "work_key": "experience"}
                      for number in (1, 2))
        serialized, proposal_ranges = _references.history_reference_json(list(dialogue[:1]), cards)
        with patch.object(_references, "MAX_VIEWER_UTF8_BYTES", 8192):
            partitioned = build_reference_index(structure, source, allowed, full=False, history=serialized,
                                                proposal_ranges=proposal_ranges)
        parts = tuple(ref for ref in partitioned.references
                      if ref.path == _references.HISTORY or ref.path.startswith(_references.HISTORY + "/"))
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(ref.text for ref in parts), serialized)
        self.assertIsNone(partitioned.history_notice)
        identity = cards[1]["edit"]["id"]
        locations = partitioned.proposal_locations[identity]
        self.assertGreaterEqual(len(locations), 2)
        with NativeReadInvocation.capture_virtual(tuple(NativeVirtualSnapshot(ref.path, ref.text.encode()) for ref in parts),
                                                  max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES) as invocation:
            bodies = []
            sources = {item.reference.path: item for item in invocation.approved_sources}
            for read_id, span in zip(invocation.read_ids, locations):
                data = invocation.serve(NativeReadRequest(read_id, sources[span.path].source_id,
                                                          ArtifactLineRange(span.start_line, span.end_line)))
                header, body = data.split("\n", 1)
                self.assertEqual(json.loads(header)["sha256"], next(ref.sha256 for ref in parts if ref.path == span.path))
                bodies.append(body)
        self.assertEqual(json.loads("".join(bodies).replace("\n", "")), cards[1])
        with patch.multiple(_references, MAX_VIEWER_UTF8_BYTES=8192, MAX_VIRTUAL_SOURCE_COUNT=5):
            partial = build_reference_index(structure, source, allowed, full=False, history=serialized,
                                            proposal_ranges=proposal_ranges)
        self.assertEqual(partial.history_notice["reason"], "native_source_count_limit")
        self.assertLess(partial.history_notice["available_through_line"], partial.history_notice["total_lines"])
        self.assertNotIn(identity, partial.proposal_locations)

        # Existing ideas are now object keys. Exercise the actual Guide
        # recommendation enum and isolate the total enum guard separately.
        text = original.decode()
        structure = inspect_outline(text)
        identities = tuple(f"{index:032x}" for index in range(1001))
        many = OutlineReviewState(todos=tuple(
            OutlineTodo(identity, f"x{index}", "overall", (), f"x{index}", "required", "x", None)
            for index, identity in enumerate(identities[:469])
        ))

        def guide_with_many_todos():
            return _plot.guide_request(structure, text, (), None, (), review=many)

        def total_enum_request():
            schema = _plot._object(identities=_plot._enum(identities))
            return _plot._request(_plot.OutlinePhase.GUIDE, {"draft": text}, schema, {})

        for build, size, diagnostic in (
            (guide_with_many_todos, 469, "character limit"),
            (total_enum_request, 1001, "enum limit"),
        ):
            with patch.multiple(_plot, _MAX_SCHEMA_ENUM_VALUES=10000, _MAX_LARGE_ENUM_CHARS=100000):
                request = build()
            wire = json.dumps([request.payload, request.output_schema], ensure_ascii=False, separators=(",", ":")).encode()
            self.assertLess(len(wire), 192 * 1024)
            enums = tuple(_plot._schema_enums(request.output_schema))
            count = sum(len(values) for values in enums)
            longest = max(sum(len(value) for value in values if isinstance(value, str)) for values in enums)
            self.assertGreater(longest, 15000)
            self.assertEqual(count > 1000, size == 1001)
            with self.assertRaisesRegex(OutlineUnavailable, diagnostic):
                build()

        def sized_request(phase, structured, limit, delta=0):
            payload = {"draft": text, "structured_format": structured, "previous_review": None}
            if structured:
                payload["structured_catalog"] = {"version": "fixture"}
            schema = _plot._object(message=_plot._guide_text())
            seed = _plot._request(phase, payload, schema, {})
            wire_size = len(json.dumps([seed.payload, schema], ensure_ascii=False, separators=(",", ":")).encode())
            # An ASCII padding string occupies exactly one byte per character.
            payload["previous_review"] = "x" * (limit + delta - wire_size + 2)
            return _plot._request(phase, payload, schema, {})

        for phase, structured, limit in (
            (_plot.OutlinePhase.GUIDE, True, 256 * 1024),
            (_plot.OutlinePhase.GUIDE, False, 192 * 1024),
            (_plot.OutlinePhase.TRANSFORM, True, 192 * 1024),
        ):
            admitted = sized_request(phase, structured, limit)
            self.assertEqual(len(json.dumps([admitted.payload, admitted.output_schema], ensure_ascii=False,
                                           separators=(",", ":")).encode()), limit)
            with self.assertRaisesRegex(OutlineUnavailable, "request is too large"):
                sized_request(phase, structured, limit, 1)
        with self.assertRaises(OutlineUnavailable):
            _plot._request(_plot.OutlinePhase.GUIDE, {"draft": "x" * (192 * 1024 + 1),
                "structured_format": True, "structured_catalog": {"version": "fixture"}}, {}, {})

    def test_confirmed_restart_requires_fresh_reconfirmation_without_authority(self,
    ) -> None:
        history, proposal = confirmed_history()
        batch = make_batch(
            history,
            "batch_reconfirmation",
            _state_draft('reconfirmation_event',
                proposal,
                CollaborationStepState.RECONFIRMATION_REQUIRED,
                confirmation_request_id='request_reconfirmation',
            ),
        )
        history = store_batch(history, batch)
        projection = project_collaboration_history(history)
        self.assertIs(
            projection.current_state,
            CollaborationStepState.RECONFIRMATION_REQUIRED,
        )
        self.assertEqual(projection.confirmation_request_id, "request_reconfirmation")
        self.assertEqual(projection.current_proposal, proposal)
        self.assertEqual(projection.current_proposal.proposal_digest,
            proposal.proposal_digest,
        )
        self.assertIs(
            projection.next_safe_action,
            CollaborationNextAction.SUBMIT_CONFIRMATION,
        )
        reused = make_batch(confirmed_history()[0],
            "batch_reused_request",
            _state_draft('reused_request_event',
                proposal,
                CollaborationStepState.RECONFIRMATION_REQUIRED,
                confirmation_request_id=REQUEST_ID,
            ),
        )
        _assert_invalid(self, confirmed_history()[0], reused)

    def test_running_restart_finalizes_known_result_or_enters_unknown_without_replay(self,
    ) -> None:
        executed, _, _ = executed_history()
        self.assertIs(project_collaboration_history(executed).next_safe_action,
            CollaborationNextAction.FINALIZE_RESULT,
        )

        running, proposal = running_history()
        unknown_batch = make_batch(running,
            "batch_unknown",
            make_draft("unknown_interruption",
                CollaborationEventKind.INTERRUPTION,
                RUNTIME,
                USER,
                CollaborationInterruptionPayload(ATTEMPT_ID, 'No authoritative result exists after restart.'),
            ),
            _state_draft('unknown_state',
                proposal,
                CollaborationStepState.OUTCOME_UNKNOWN,
                execution_attempt_id=ATTEMPT_ID,
            ),
        )
        unknown = store_batch(running, unknown_batch)
        projection = project_collaboration_history(unknown)
        self.assertIs(projection.current_state, CollaborationStepState.OUTCOME_UNKNOWN)
        self.assertIs(
            projection.next_safe_action,
            CollaborationNextAction.INSPECT_AND_RESOLVE_OUTCOME,
        )
        late_result, _ = result_batch(unknown, proposal)
        _assert_invalid(self, unknown, late_result)

        recovery = make_batch(unknown,
            "batch_recovery",
            _state_draft('recovery_state', proposal, CollaborationStepState.RECOVERY_REQUIRED),
        )
        recovered = store_batch(unknown, recovery)
        self.assertIs(
            project_collaboration_history(recovered).next_safe_action,
            CollaborationNextAction.REPAIR_AUTHORITATIVE_HISTORY,
        )

        baseline, scope, assignment = _review_recovery_fixture()
        policy = assignment.budget_policy
        key = review_round_key(
            session_id=SESSION_ID, scope=scope, assignments=(assignment,),
            inputs=baseline.basis.inputs, artifact_candidate=None,
        )
        review = replace_proposal(
            baseline, authoring_scope=scope, assignments=(assignment,),
            budget=replace(
                baseline.budget, budget_policy=policy, physical_call_limit=None,
                max_additional_physical_calls=None, synthesis_max_physical_calls=None,
                synthesis_required=False, review_key=key,
            ),
        )
        legacy_history, _ = running_history(baseline)
        legacy_dispatch = next(event.to_draft() for event in legacy_history if event.kind is CollaborationEventKind.ASSIGNMENT_DISPATCH)
        confirmed, _ = confirmed_history(review)
        dispatch = replace(legacy_dispatch, payload=replace(
            legacy_dispatch.payload, proposal_digest=review.proposal_digest, assignment=assignment,
        ))
        before_calls = store_batch(confirmed, make_batch(
            confirmed, "batch_exact_review_start",
            _state_draft("exact_review_running", review, CollaborationStepState.RUNNING, execution_attempt_id=ATTEMPT_ID),
            dispatch,
        ))
        first_call = next(event for event in legacy_history if type(event.payload) is CollaborationProviderCallPayload)
        self.assertIs(project_collaboration_history(before_calls).current_state, CollaborationStepState.RUNNING)
        self.assertEqual(review_rounds_started(before_calls, key), 1)
        with self.assertRaises(ValueError):
            validate_current_review_start(review, before_calls, before_calls)

        reconfirmation = replace(_state_draft(
            "review_reconfirmation", review, CollaborationStepState.RECONFIRMATION_REQUIRED,
            confirmation_request_id="request_review_reconfirmation",
        ), turn_id="turn_review_reconfirmation")
        restart_batch = make_batch(before_calls, "batch_review_restart", reconfirmation)
        new_prompt = validate_collaboration_candidate_batch(before_calls, restart_batch)
        after_restart = store_batch(before_calls, restart_batch)
        self.assertIs(new_prompt.current_state, CollaborationStepState.RECONFIRMATION_REQUIRED)
        self.assertIs(new_prompt.next_safe_action, CollaborationNextAction.SUBMIT_CONFIRMATION)
        self.assertEqual(review_rounds_started(after_restart, key), 1)
        validate_current_review_start(review, after_restart, after_restart)
        retry_turn = "turn_approve_recovered_review"
        decision = make_draft(
            "confirm_recovered_review", CollaborationEventKind.CONFIRMATION, USER, RUNTIME,
            CollaborationConfirmationPayload(
                new_prompt.confirmation_request_id, reconfirmation.event_id,
                review.proposal_id, review.proposal_revision, review.proposal_digest,
                CollaborationConfirmationDecision.CONFIRM,
            ),
            turn_id=retry_turn,
        )
        reapproved = store_batch(after_restart, make_batch(
            after_restart, "batch_confirm_recovered_review", decision,
            replace(_state_draft("review_reconfirmed", review, CollaborationStepState.CONFIRMED), turn_id=retry_turn),
        ))
        self.assertIs(project_collaboration_history(reapproved).current_state, CollaborationStepState.CONFIRMED)
        retry_attempt, execution_turn = "attempt_recovered_review", "turn_recovered_review_execution"
        rerunning = replace(_state_draft(
            "review_running_again", review, CollaborationStepState.RUNNING, execution_attempt_id=retry_attempt,
        ), turn_id=execution_turn)
        redispatch = replace(
            dispatch, event_id="dispatch_recovered_review", turn_id=execution_turn,
            payload=replace(dispatch.payload, execution_attempt_id=retry_attempt),
        )
        _assert_invalid(self, after_restart, make_batch(after_restart, "batch_unconfirmed_redispatch", rerunning, redispatch))
        _assert_invalid(self, reapproved, make_batch(reapproved, "batch_missing_redispatch", rerunning))
        _assert_invalid(self, reapproved, make_batch(
            reapproved, "batch_duplicate_redispatch", rerunning, redispatch,
            replace(redispatch, event_id="dispatch_recovered_review_duplicate"),
        ))
        resumed = store_batch(reapproved, make_batch(
            reapproved, "batch_restart_and_redispatch", rerunning, redispatch,
        ))
        resumed_view = project_collaboration_history(resumed)
        self.assertIs(resumed_view.current_state, CollaborationStepState.RUNNING)
        self.assertEqual(resumed_view.execution_attempt_id, retry_attempt)
        self.assertEqual(tuple(event.payload.assignment for event in resumed[len(reapproved):]
                               if event.kind is CollaborationEventKind.ASSIGNMENT_DISPATCH), review.assignments)
        self.assertFalse(any(type(event.payload) is CollaborationProviderCallPayload for event in resumed))
        self.assertEqual(review_rounds_started(resumed, key), 1)

        prepared = replace(
            first_call.to_draft(),
            payload=replace(
                first_call.payload, budget_policy=policy, invocation_kind=CollaborationInvocationKind.SPECIALIST_ADVISORY,
            ),
        )
        after_prepared = store_batch(before_calls, make_batch(before_calls, "batch_review_prepared", prepared))
        self.assertIs(project_collaboration_history(after_prepared).current_state, CollaborationStepState.RUNNING)
        self.assertEqual(review_rounds_started(after_prepared, key), 1)
        _assert_invalid(self, after_prepared, make_batch(after_prepared, "batch_unsafe_review_restart", reconfirmation))
        uncertain_batch = make_batch(
            after_prepared, "batch_uncertain_review",
            make_draft(
                "uncertain_review_interruption", CollaborationEventKind.INTERRUPTION, RUNTIME, USER,
                CollaborationInterruptionPayload(ATTEMPT_ID, "The prepared provider call may have been submitted."),
            ),
            _state_draft(
                "uncertain_review_state", review, CollaborationStepState.OUTCOME_UNKNOWN,
                execution_attempt_id=ATTEMPT_ID,
            ),
        )
        uncertain = validate_collaboration_candidate_batch(after_prepared, uncertain_batch)
        self.assertIs(uncertain.next_safe_action, CollaborationNextAction.INSPECT_AND_RESOLVE_OUTCOME)


class CollaborationAtomicBatchTests(unittest.TestCase):
    def test_exact_retry_and_all_fixed_conflicts_are_classified(self) -> None:
        history, _ = awaiting_history()
        original = batch_from_history(history, "batch_proposal")
        retry = validate_collaboration_candidate_batch(history, original)
        self.assertIsInstance(retry, CollaborationAppendReceipt)
        assert isinstance(retry, CollaborationAppendReceipt)
        self.assertIs(retry.status, CollaborationAppendStatus.ALREADY_COMMITTED)
        self.assertEqual(retry.first_sequence, 1)
        self.assertEqual(retry.last_sequence, len(history))
        self.assertEqual(
            retry.timestamps,
            tuple(event.timestamp for event in history),
        )

        conflicting_event = replace(original.events[0], event_id="different_event")
        batch_conflict = CollaborationEventBatch(
            original.batch_id,
            original.expected_last_sequence,
            (conflicting_event, *original.events[1:]),
        )
        _assert_invalid(
            self,
            history,
            batch_conflict,
            CollaborationAppendFailure.BATCH_ID_CONFLICT,
        )
        event_conflict = make_batch(
            history,
            "batch_event_conflict",
            _user_message_draft('proposal_event', 'Different event with a reused ID.'),
        )
        _assert_invalid(
            self,
            history,
            event_conflict,
            CollaborationAppendFailure.EVENT_ID_CONFLICT,
        )
        stale = CollaborationEventBatch(
                    'batch_stale', 0, (_user_message_draft('fresh_event', 'Fresh but stale.'),)
                )
        _assert_invalid(
            self,
            history,
            stale,
            CollaborationAppendFailure.STALE_SEQUENCE,
        )
        corrupt_event = replace(history[0], batch_digest="sha256:" + "0" * 64)
        _assert_invalid(
            self,
            (corrupt_event, *history[1:]),
            make_batch(
                history,
                "batch_after_corruption",
                _user_message_draft('after_corruption', 'Never appended.'),
            ),
            CollaborationAppendFailure.CORRUPT_HISTORY,
        )

    def test_all_required_co_batch_families_and_split_rejections(self) -> None:
        awaiting, proposal = awaiting_history()
        self.assertEqual(
            tuple(event.kind for event in awaiting),
            (
                CollaborationEventKind.PROVIDER_CALL_ACCOUNTING,
                CollaborationEventKind.PROVIDER_CALL_ACCOUNTING,
                CollaborationEventKind.MESSAGE,
                CollaborationEventKind.MESSAGE,
                CollaborationEventKind.STEP_STATE,
            ),
        )
        confirmed, _ = confirmed_history(proposal)
        self.assertEqual(
            tuple(
                event.kind
                for event in confirmed
                if event.batch_id == "batch_confirmation"
            ),
            (CollaborationEventKind.CONFIRMATION, CollaborationEventKind.STEP_STATE),
        )
        running, _ = running_history(proposal)
        running_group = tuple(
            event for event in running if event.batch_id == "batch_running"
        )
        self.assertEqual(running_group[0].kind, CollaborationEventKind.STEP_STATE)
        self.assertEqual(
            sum(
                event.kind is CollaborationEventKind.ASSIGNMENT_DISPATCH
                for event in running_group
            ),
            len(proposal.assignments),
        )
        call_states = tuple(
            event.payload.state
            for event in running_group
            if type(event.payload) is CollaborationProviderCallPayload
        )
        self.assertEqual(call_states, ())
        self.assertEqual(
            tuple(
                event.payload.state
                for event in running
                if event.batch_id == "batch_calls"
                and type(event.payload) is CollaborationProviderCallPayload
            ),
            (
                CollaborationProviderCallState.PREPARED,
                CollaborationProviderCallState.SUBMITTED,
            )
            * 3,
        )
        executed, _, _ = executed_history(proposal)
        result_group = tuple(
            event for event in executed if event.batch_id == "batch_result"
        )
        self.assertIs(result_group[-1].kind, CollaborationEventKind.EXECUTION_RESULT)
        self.assertTrue(
            all(
                event.kind
                in {
                    CollaborationEventKind.SPECIALIST_REPLY,
                    CollaborationEventKind.LEAD_SYNTHESIS,
                    CollaborationEventKind.TERMINAL_OUTCOME,
                }
                for event in result_group[:-1]
            )
        )
        completion = _terminal_state_batch(executed, proposal, CollaborationStepState.COMPLETED)
        self.assertEqual(
            tuple(event.kind for event in completion.events),
            (CollaborationEventKind.MESSAGE, CollaborationEventKind.STEP_STATE),
        )

        running_again, proposal = running_history(proposal)
        unknown = make_batch(
            running_again,
            "batch_unknown_contract",
            make_draft(
                "unknown_interruption_contract",
                CollaborationEventKind.INTERRUPTION,
                RUNTIME,
                USER,
                CollaborationInterruptionPayload(ATTEMPT_ID, "Unknown."),
            ),
            _state_draft(
                'unknown_state_contract',
                proposal,
                CollaborationStepState.OUTCOME_UNKNOWN,
                execution_attempt_id=ATTEMPT_ID,
            ),
        )
        self.assertIsInstance(
            validate_collaboration_candidate_batch(running_again, unknown),
            CollaborationHistoryProjection,
        )

        proposal_only = CollaborationEventBatch(
            "batch_proposal_only",
            0,
            (
                next(
                    event.to_draft()
                    for event in awaiting
                    if event.event_id == "proposal_event"
                ),
            ),
        )
        _assert_invalid(self, (), proposal_only)
        confirmation_only = CollaborationEventBatch(
            "batch_confirmation_only",
            len(awaiting),
            (
                next(
                    event.to_draft()
                    for event in confirmed
                    if event.event_id == "confirmation_event"
                ),
            ),
        )
        _assert_invalid(self, awaiting, confirmation_only)
        missing_dispatch = CollaborationEventBatch(
            "batch_missing_dispatch",
            len(confirmed),
            tuple(
                event.to_draft()
                for event in running[len(confirmed) :]
                if event.event_id != "dispatch_assignment_character"
            ),
        )
        _assert_invalid(self, confirmed, missing_dispatch)
        split_result = CollaborationEventBatch(
            "batch_split_result",
            len(running),
            (result_group[-1].to_draft(),),
        )
        _assert_invalid(self, running, split_result)
        state_without_notice = CollaborationEventBatch(
            "batch_state_without_notice",
            len(executed),
            (completion.events[-1],),
        )
        _assert_invalid(self, executed, state_without_notice)
        unknown_without_interruption = CollaborationEventBatch(
            "batch_unknown_without_interruption",
            len(running_again),
            (unknown.events[-1],),
        )
        _assert_invalid(self, running_again, unknown_without_interruption)


class CollaborationReadableProjectionTests(unittest.TestCase):
    def test_every_event_projects_once_with_complete_identity_and_closed_fields(
        self,
    ) -> None:
        history, proposal, _ = executed_history()
        records = project_collaboration_readable_history(history)

        self.assertEqual(len(records), len(history))
        self.assertEqual(
            tuple(record.sequence for record in records),
            tuple(range(1, len(history) + 1)),
        )
        for event, record in zip(history, records, strict=True):
            with self.subTest(event_id=event.event_id):
                self.assertEqual(
                    (
                        record.schema_version,
                        record.session_id,
                        record.conversation_id,
                        record.turn_id,
                        record.step_id,
                        record.event_id,
                        record.batch_id,
                        record.batch_ordinal,
                        record.batch_size,
                        record.batch_digest,
                        record.sequence,
                        record.timestamp,
                        record.sender,
                        record.recipient,
                        record.direction,
                        record.kind,
                        record.payload,
                    ),
                    (
                        event.schema_version,
                        event.session_id,
                        event.conversation_id,
                        event.turn_id,
                        event.step_id,
                        event.event_id,
                        event.batch_id,
                        event.batch_ordinal,
                        event.batch_size,
                        event.batch_digest,
                        event.sequence,
                        event.timestamp,
                        event.sender,
                        event.recipient,
                        event.direction,
                        event.kind,
                        event.payload,
                    ),
                )

        running, proposal = running_history()
        unknown = store_batch(
            running,
            make_batch(
                running,
                "batch_readable_interruption",
                make_draft(
                    "readable_interruption",
                    CollaborationEventKind.INTERRUPTION,
                    RUNTIME,
                    USER,
                    CollaborationInterruptionPayload(ATTEMPT_ID, 'Visible interruption for inspection.'),
                ),
                _state_draft(
                    'readable_unknown_state',
                    proposal,
                    CollaborationStepState.OUTCOME_UNKNOWN,
                    execution_attempt_id=ATTEMPT_ID,
                ),
            ),
        )
        completed = store_batch(
            history,
            _terminal_state_batch(history, proposal, CollaborationStepState.COMPLETED),
        )
        all_records = (
            records
            + project_collaboration_readable_history(unknown)
            + project_collaboration_readable_history(completed)
        )
        failure_history = store_batch(
            (),
            make_batch(
                (),
                "batch_lead_failure",
                *provider_call_drafts(
                    invocation_id="invocation_failure",
                    call_id="call_failure",
                    role="lead_orchestrator",
                    recipient=LEAD,
                    invocation_kind=CollaborationInvocationKind.LEAD,
                ),
                make_draft(
                    "lead_failure",
                    CollaborationEventKind.LEAD_OUTCOME_FAILURE,
                    RUNTIME,
                    USER,
                    CollaborationLeadOutcomeFailurePayload(
                        CollaborationLeadOutcomeFailureCode.EVIDENCE_VALIDATION_REJECTED,
                        "invocation_failure",
                        "call_failure",
                    ),
                ),
            ),
        )
        all_records += project_collaboration_readable_history(failure_history)
        memory = project_collaboration_readable_history(editorial_history())[0]
        observed_keys = {field.key for record in all_records + (memory,) for field in record.fields}
        artifact_keys = {
            CollaborationReadableFieldKey.LEAD_TASK_CONTROL,
            CollaborationReadableFieldKey.LEAD_SELECTED_MATERIAL,
            CollaborationReadableFieldKey.LEAD_DISCUSSION_TEXT,
            CollaborationReadableFieldKey.LEAD_PUBLIC_RESPONSE_TEXT,
            CollaborationReadableFieldKey.LEAD_PUBLIC_RESPONSE_STATUS,
            CollaborationReadableFieldKey.LEAD_PUBLIC_RESPONSE_DIAGNOSTICS,

            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_PURPOSE,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_INSTRUCTION,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_RESULT,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_IMPACT,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_DECISION,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_REVISION,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_STATE,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_SOURCES,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_TARGETS,
            CollaborationReadableFieldKey.LEAD_RECOMMENDATION_COST,
            CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_REQUEST,
            CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_ACTION,
            CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_NEXT_STEP,
            CollaborationReadableFieldKey.ARTIFACT_REVIEW_MESSAGE,
            CollaborationReadableFieldKey.ARTIFACT_REVIEW_DECISION,
            CollaborationReadableFieldKey.ARTIFACT_PROPOSAL_STATE,
            CollaborationReadableFieldKey.ARTIFACT_REVIEW_FAILURE,
        }
        self.assertEqual(
            observed_keys,
            set(CollaborationReadableFieldKey).difference(artifact_keys),
        )
        self.assertEqual(
            tuple(item.value for item in CollaborationReadableFieldKey),
            (
                'lead_task.control',
                'lead_task.selected_material',
                'lead_discussion.text',
                'lead_public_response.text',
                'lead_public_response.status',
                'lead_public_response.diagnostics',
                "message.content",
                "editorial.text",
                "editorial.reason",
                "editorial.transition_reason",
                "lead_judgment.kind",
                "lead_judgment.message",
                "lead_evidence.scope",
                "lead_evidence.status",
                "lead_outcome.failure",
                "specialist_reply.content",
                "specialist_reply.assessment",
                "lead_synthesis.message",
                "proposal.purpose",
                "proposal.user_impact",
                "proposal.assignment.instruction",
                "proposal.input.locator",
                "proposal.input.range",
                "proposal.call_usage",
                "proposal.assignment.call_limit",
                "proposal.synthesis.call_limit",
                "dispatch.instruction",
                "dispatch.call_limit",
                "interruption.content",
                "step.state",
                "confirmation.decision",
                "execution.outcome",
                "execution.assignment.outcome",
                "execution.assignment.call_usage",
                "execution.synthesis.outcome",
                "execution.synthesis.call_usage",
                "terminal.scope",
                "terminal.outcome",
                "terminal.call_usage",
                "artifact_review.message",
                "artifact_review.decision",
                "artifact_proposal.state",
                "artifact_review.failure",
                "artifact_objective.request",
                "artifact_objective.action",
                "artifact_objective.next_step",
                "lead_recommendation.purpose",
                "lead_recommendation.instruction",
                "lead_recommendation.result",
                "lead_recommendation.impact",
                "lead_recommendation.decision",
                "lead_recommendation.revision",
                "lead_recommendation.state",
                "lead_recommendation.sources",
                "lead_recommendation.targets",
                "lead_recommendation.cost",
            ),
        )
        searchable_names = " ".join(item.value for item in observed_keys)
        for forbidden in (
            "authority",
            "capability",
            "diagnostic",
            "private",
            "provider_session",
            "revision_digest",
        ):
            self.assertNotIn(forbidden, searchable_names)

        self.assertEqual({field.key.value: field.text for field in memory.fields},
                         {"editorial.text": memory.payload.record.draft.text, "editorial.reason": memory.payload.record.draft.reason, "editorial.transition_reason": memory.payload.record.request.transition_reason})

    def test_default_context_is_content_free_and_selection_is_bounded_additive(
        self,
    ) -> None:
        history, _, _ = executed_history()
        empty = select_bounded_collaboration_context(history)

        self.assertEqual(empty.records, ())
        self.assertEqual(empty.requested_records, 0)
        self.assertEqual(empty.bootstrap.total_records, len(history))
        self.assertEqual(empty.bootstrap.last_sequence, len(history))
        self.assertEqual(empty.bootstrap.tail_batch_digest, history[-1].batch_digest)
        self.assertEqual(
            tuple(field.name for field in dataclasses.fields(empty.bootstrap)),
            (
                "schema_version",
                "session_id",
                "conversation_id",
                "total_records",
                "last_sequence",
                "tail_batch_digest",
            ),
        )
        self.assertNotIn(
            "current_input",
            inspect.signature(select_bounded_collaboration_context).parameters,
        )

        event_ids = (history[-1].event_id, history[0].event_id)
        selected = select_bounded_collaboration_context(
            history,
            event_ids=event_ids,
            policy=CollaborationReadableContextPolicy(
                max_records=1,
                max_utf8_bytes=COLLABORATION_READABLE_CONTEXT_POLICY.max_utf8_bytes,
            ),
        )
        self.assertEqual(tuple(item.sequence for item in selected.records), (1,))
        self.assertEqual(selected.requested_records, 2)
        self.assertEqual(selected.retained_records, 1)
        self.assertEqual(selected.omitted_records, 1)
        self.assertTrue(selected.truncated)

        for event_ids in ((history[0].event_id,) * 2, ("unknown_event",)):
            with self.subTest(event_ids=event_ids):
                with self.assertRaises(ValueError):
                    select_bounded_collaboration_context(
                        history,
                        event_ids=event_ids,
                    )

    def test_readable_projection_rejects_v1_and_every_corrupt_history_shape(
        self,
    ) -> None:
        legacy = _legacy_rejection_input_fixture()
        with self.assertRaises(TypeError):
            project_collaboration_readable_history((legacy,))  # type: ignore[arg-type]

        history, _, _ = executed_history()
        corruptions = (
            (replace(history[0], sequence=2), *history[1:]),
            (*history[:-1], replace(history[-1], event_id=history[0].event_id)),
            (*history[:-1], replace(history[-1], batch_digest="sha256:" + "0" * 64)),
        )
        for corrupted in corruptions:
            with self.subTest(last_event=corrupted[-1].event_id):
                with self.assertRaises(ValueError):
                    project_collaboration_readable_history(corrupted)
        populated = next(
            record
            for record in project_collaboration_readable_history(history)
            if record.fields
        )
        with self.assertRaises(ValueError):
            replace(populated, fields=())


class CollaborationPortAndLegacyIsolationTests(unittest.TestCase):
    def test_unused_store_protocol_has_exact_methods_and_typing(self) -> None:
        self.assertTrue(getattr(CollaborationEventStore, "_is_protocol", False))
        methods = {
            name
            for name, member in vars(CollaborationEventStore).items()
            if not name.startswith("_") and callable(member)
        }
        self.assertEqual(methods, {"append_batch", "read", "read_context"})
        self.assertEqual(
            tuple(inspect.signature(CollaborationEventStore.append_batch).parameters),
            ("self", "batch"),
        )
        self.assertEqual(
            get_type_hints(CollaborationEventStore.append_batch)["return"],
            CollaborationAppendReceipt,
        )
        self.assertEqual(
            get_type_hints(CollaborationEventStore.read)["return"],
            tuple[CollaborationEvent, ...],
        )
        self.assertIs(
            get_type_hints(CollaborationEventStore.read_context)["return"],
            CollaborationHistoryProjection,
        )

    def test_schema_v1_values_are_rejected_without_migration_or_union(self) -> None:
        legacy = _legacy_rejection_input_fixture()
        with self.assertRaises(TypeError):
            project_collaboration_history((legacy,))  # type: ignore[arg-type]
        for forbidden in ("migrate", "convert", "upgrade", "legacy"):
            self.assertFalse(
                any(
                    forbidden in name.lower()
                    for name in (
                        *CollaborationEventStore.__dict__,
                        *CollaborationHistoryProjection.__dict__,
                    )
                )
            )


if __name__ == "__main__":
    unittest.main()
