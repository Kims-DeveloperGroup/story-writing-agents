"""Lead budget finalization and reference failure precedence."""

from __future__ import annotations

import unittest
from tests.known_result_finalization_fixture import finalize_known_result
from tests.provider_wire_fixture import selection_plan
import asyncio
from story_writing_agents.lead_schema_groups import LeadGroupPhase
from unittest import mock
from story_writing_agents.orchestrator import StoryRuntime
from story_writing_agents import orchestrator as orchestrator_module
from story_writing_agents.lead_preparation import authoring_authority
from story_writing_agents.conversations import (
    COLLABORATION_VISIBLE_TEXT_MAX_UTF8_BYTES,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationNextAction,
    CollaborationProposal,
    CollaborationStepState,
    LeadOutcomeKind,
    project_collaboration_history,
)
from story_writing_agents.errors import BackendProtocolError
from story_writing_agents.writing_artifacts.authorization import ReferenceAuthorizationErrorCode
from story_writing_agents.specialist_routing import (
    ArtifactReviewDomain,
)
from story_writing_agents.runtime_resources import provider_call_accounting
from tests.lead_fixtures.runtime_setup import (
    BudgetConsultationFixture,
    LeadOrchestrationTestCase,
)
from tests.lead_fixtures.preparation_data import (
    visible_outcome as _visible_outcome,
)
from tests.lead_fixtures.provider_responses import (
    LeadBackend as _LeadBackend,
    SubmittedFailure as _SubmittedFailure,
)


class LeadBudgetFinalizationTests(BudgetConsultationFixture, LeadOrchestrationTestCase):
    """Budget exhaustion preserves real completed work and closes authority."""



    async def test_restart_and_repeated_known_result_finalization_are_idempotent(self):
        conversation, proposed, _, known, synthesis, result = await self._budget_consultation(
            pause_before_finalization=True)
        projection = project_collaboration_history(known)
        self.assertIs(projection.current_state, CollaborationStepState.RUNNING)
        backend = _LeadBackend(test_case=self)
        restarted = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
        restored = await restarted.lead_turn(self.session_id, conversation, "Recover completed work.")
        self.assertIs(restored.state, CollaborationStepState.COMPLETED)
        self.assertEqual(backend.calls, [])
        complete = self.history(conversation)
        self.assertEqual(complete[:len(known)], known)
        self.assertEqual(len(complete), len(known) + 2)
        repeated = finalize_known_result(restarted, self.session_id, known, projection,)
        self.assertEqual(repeated, restored)
        self.assertEqual(self.history(conversation), complete)
        self.assertEqual(backend.calls, [])
        backend.enqueue(_visible_outcome("answer", "A new independent answer."), control_plan=selection_plan("answer.workflow"))
        fresh = await restarted.lead_turn(self.session_id, conversation, "Answer a fresh question.")
        self.assertIs(fresh.kind, LeadOutcomeKind.ANSWER)
        self.assertEqual(len(backend.calls), 2)
        self.assertEqual(self.history(conversation)[:len(complete)], complete)

    async def test_budget_notice_preserves_maximum_utf8_synthesis(self):
        notice = ("The provider round ended. The requested second specialist "
            "round exceeds its remaining call budget. Start a new request "
            "with the lead to continue. The completed replies and synthesis " "remain in the conversation history.")
        limit = COLLABORATION_VISIBLE_TEXT_MAX_UTF8_BYTES
        suffix = f"\n\n{notice}"
        boundary = limit - len(suffix.encode())
        for byte_count in (boundary, boundary + 1, limit):
            with self.subTest(synthesis_utf8_bytes=byte_count):
                message = "한" * (byte_count // 3) + "x" * (byte_count % 3)
                self.assertEqual(len(message.encode()), byte_count)
                _, _, decision_result, _, synthesis, _ = await self._budget_consultation(message=message)
                self.assertEqual(synthesis.payload.message.encode(), message.encode())
                if byte_count == boundary: expected = message + suffix
                elif byte_count == limit: expected = notice
                else: expected = notice
                self.assertEqual(decision_result.turn.message, expected)
                self.assertLessEqual(len(decision_result.turn.message.encode()), limit)

    async def test_only_budget_subtype_is_caught_after_successful_result(self):
        for error in (BackendProtocolError("different continuation defect"), ValueError("malformed continuation")):
            with self.subTest(error=type(error).__name__):
                _, _, _, history, _, _ = await self._budget_consultation(build_failure=error)
                self.assertIs(project_collaboration_history(history).current_state, CollaborationStepState.RUNNING)
                self.assertEqual(len([e for e in history if type(e.payload) is CollaborationProposal]), 1)

    async def test_initial_budget_rejection_remains_failure(self):
        for spent in (11, 12):
            with self.subTest(already_spent=spent):
                with self.assertRaises(BackendProtocolError) as raised:
                    authoring_authority.proposal_call_reservations(inputs=(), assignment_input_ids=((
                        'user_input',),), physical_calls_spent=spent)
                self.assertIs(type(raised.exception), provider_call_accounting.LeadCallBudgetExceeded)
        limits, synthesis, minimum = authoring_authority.proposal_call_reservations(
            inputs=(), assignment_input_ids=(("user_input",),), physical_calls_spent=10)
        self.assertEqual((limits, synthesis, minimum), ((1,), 1, 2))
        self.assertEqual(self.backend.calls, [])
        from story_writing_agents.specialist_routing import AuthoringContribution, AuthoringContributionRole, ArtifactReviewDomain
        scope = orchestrator_module.AuthoringScope(activity=orchestrator_module.AuthoringActivity.DRAFT, target_paths=(), domains=(ArtifactReviewDomain.PLOT_STRUCTURE,), interpretation="Exact draft.", task_id="task", task_revision=1, schema_version=3, contributions=(AuthoringContribution(ArtifactReviewDomain.PLOT_STRUCTURE, AuthoringContributionRole.DRAFT_OWNER),))
        reference = orchestrator_module.CollaborationInputRevision("reference", orchestrator_module.CollaborationInputKind.CORE_DOCUMENT, "${core_documents/global_outline.md}", orchestrator_module.CollaborationInputState.PRESENT, "sha256:" + "a" * 64, 1, 2)
        self.assertEqual(authoring_authority.final_review_floor(scope, (), preparation=True), 4)
        self.assertEqual(authoring_authority.final_review_floor(scope, (reference,), preparation=True), 8)
        self.assertEqual(authoring_authority.proposal_call_reservations(inputs=(reference,), assignment_input_ids=(("reference",),), physical_calls_spent=0, authoring_scope=scope), ((2,), 2, 4))
        with self.assertRaises(provider_call_accounting.LeadCallBudgetExceeded):
            authoring_authority.proposal_call_reservations(inputs=(reference,), assignment_input_ids=(("reference",),), physical_calls_spent=1, authoring_scope=scope)


class LeadReferenceFailurePrecedenceTests(LeadOrchestrationTestCase):
    """Exercise retry precedence through real reference and Lead owner records."""

    def reference_case(self, subject):
        backend = _LeadBackend(persist_context_threads=True, test_case=self)
        runtime = StoryRuntime(self.control_workspace, backend)
        conversation_id = self.conversation(subject)
        return runtime, backend, conversation_id

    async def test_primary_reference_and_capacity_errors_are_not_reclassified(self):
        from story_writing_agents.conversations.session_context import SessionContextCapacityError
        from story_writing_agents.writing_artifacts.authorization import (
            ReferenceAuthorizationError, ReferenceOperationFailure, )

        class StopControl(BaseException): pass

        errors = [ReferenceAuthorizationError(code) for code in ( ReferenceAuthorizationErrorCode.DRIFT,
            ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
            ReferenceAuthorizationErrorCode.CAPABILITY_CONSUMED,ReferenceAuthorizationErrorCode.EVIDENCE_CORRUPT)]
        errors.extend((SessionContextCapacityError(), asyncio.CancelledError(), StopControl()))
        for failure in errors:
            with self.subTest(failure=type(failure).__name__, code=getattr(failure, "code", None)):
                runtime, backend, conversation_id = self.reference_case("Primary reference failure")
                backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, _SubmittedFailure(failure)),))
                expected = (ReferenceOperationFailure if isinstance(failure, ReferenceAuthorizationError)
                            else type(failure))
                with self.assertRaises(expected) as raised:
                    await runtime.lead_turn(self.session_id, conversation_id,
                        "Read ${core_documents/global_outline.md} before answering.")
                if isinstance(failure, ReferenceAuthorizationError):
                    self.assertIs(raised.exception.__cause__, failure)
                    self.assertIs(raised.exception.code, failure.code)
                else: self.assertIs(raised.exception, failure)
                self.assertEqual((len(backend.reference_calls), len(backend.calls)), (1, 1))
                self.assertIsNotNone(runtime.inspect_reference_operation( backend.providers[-1].reference_operation_id))

    async def test_reference_failure_with_unwritable_history_stays_recovery_required(self):
        runtime, backend, conversation_id = self.reference_case("Unwritable reference closure")
        backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT,
            _SubmittedFailure(BackendProtocolError("Synthetic native failure"))),))
        store_type = type(runtime.conversation_storage_services.event_store)
        append = store_type.append_batch

        def fail_closure(store, batch):
            if any(type(event.payload) is CollaborationLeadOutcomeFailurePayload for event in batch.events):
                raise OSError("Synthetic unavailable authoritative history")
            return append(store, batch)

        with mock.patch.object(store_type, "append_batch", new=fail_closure):
            result = await runtime.lead_turn(self.session_id, conversation_id,
                "Read ${core_documents/global_outline.md} before answering.")
            self.assertIs(result.state, CollaborationStepState.RECOVERY_REQUIRED)
            self.assertIs(result.next_action, CollaborationNextAction.REPAIR_AUTHORITATIVE_HISTORY)
            prefix = self.history(conversation_id)
            restarted = StoryRuntime(self.control_workspace, backend)
            blocked = await restarted.lead_turn(self.session_id, conversation_id,
                "Wait until the failure can be recorded.")
            self.assertIs(blocked.state, CollaborationStepState.RECOVERY_REQUIRED)
            self.assertEqual(self.history(conversation_id), prefix)
        self.assertEqual((len(backend.reference_calls), len(backend.calls)), (1, 1))
        self.assertFalse(any(type(event.payload) is CollaborationLeadOutcomeFailurePayload
                             for event in prefix))
        for value in (result.proposal, result.artifact_proposal,
                      result.artifact_application_request, result.story_commit_request): self.assertIsNone(value)


if __name__ == "__main__":
    unittest.main()
