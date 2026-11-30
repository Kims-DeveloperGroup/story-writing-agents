from __future__ import annotations
import json
from dataclasses import asdict
from story_writing_agents import agents, conversations, models
from tests.lead_fixtures import preparation_data, runtime_setup
from tests.lead_fixtures.specialist_accounting import _REVIEW_BRIEF, _review_assessment


class SpecialistAccountingAcceptanceTests(runtime_setup.LeadOrchestrationTestCase):
    def setUp(self) -> None:
        self._execution_inputs = runtime_setup.capture_execution_inputs(super().setUp)

    async def test_local_reference_and_search_answer_count_only_provider_calls(self) -> None:
        conversation_id = self.conversation("Specialist accounting")
        self.workspace.append_agent_state(models.AgentStateEntry(agents.PLOT_ARCHITECT, self.session_id, 'debate',
            'audit', 1, 'r1', 'outcome', 'own plot state needle', '2026-09-01T00:00:00+00:00'))
        self.workspace.append_agent_state(models.AgentStateEntry(agents.CHARACTER_CUSTODIAN, self.session_id,
            'debate', 'audit', 1, 'r1', 'outcome', 'sibling reply secret', '2026-09-01T00:00:01+00:00'))
        proposed = await self.proposal( conversation_id,
            text=_REVIEW_BRIEF + "\n\n" + "Check ${core_documents/global_outline.md}#L1-L2.",
            assignments=[ {
                    "agent_id": agents.PLOT_ARCHITECT,
                    "instruction": "Search only the bounded assignment context.",
                    "input_ids": ["user_input", "reference_1"],}
            ], authoring_assessment=asdict(_review_assessment()))

        assignment = proposed.proposal.assignments[0]

        def answer_after_read(call, provider):
            self.assertNotIn("sibling reply secret", json.dumps(dict(call.payload)))
            return preparation_data.provider_envelope(call, {'assessment': 'supports',
                'assignment_id': assignment.assignment_id, 'input_ids': list(assignment.input_ids),
                'message': 'The bounded evidence supports the direction.'}, used_handles=provider.used_handles)

        def search_current_proposal(call, _provider):
            return json.dumps({'agent_action': {'action_type': 'search_context', 'queries': [
                {'search_text': 'own plot state needle', 'source_types': ['agent_work_history']},
                {'search_text': 'sibling reply secret', 'source_types': ['agent_work_history']},
            ]}}, separators=(',', ':'))

        def read_current_proposal(call, provider):
            observation = provider.callback_payload(call)["context_observation"]
            assert (isinstance(observation, dict) and
                    observation["observation_type"] == "context_search_results")
            handle = observation["search_results"][0]["read_handle"]
            provider.used_handles = (handle,)
            return json.dumps({'agent_action': {'action_type': 'read_context',
                'read_handles': [handle]}}, separators=(',', ':'))

        self.backend.enqueue_for(agents.PLOT_ARCHITECT, search_current_proposal,
                                 read_current_proposal, answer_after_read)
        self.backend.enqueue_for(agents.LEAD_ORCHESTRATOR, preparation_data.synthesis_outcome())
        decision = await self.runtime.decide_lead_step(
            preparation_data.lead_confirmation_decision(proposed, conversations.CollaborationConfirmationDecision.CONFIRM)
        )

        self.assertIs(decision.turn.state, conversations.CollaborationStepState.COMPLETED)
        history = self.history(conversation_id)
        specialist_calls = tuple(
            payload
            for payload in preparation_data.event_payloads(history, conversations.CollaborationProviderCallPayload)
            if payload.invocation_kind
            is conversations.CollaborationInvocationKind.SPECIALIST_ASSIGNMENT )
        self.assertEqual(tuple(((item.call_kind, item.state) for item in specialist_calls)), ((
            conversations.CollaborationProviderCallKind.INITIAL, conversations.CollaborationProviderCallState.PREPARED), (
            conversations.CollaborationProviderCallKind.INITIAL, conversations.CollaborationProviderCallState.SUBMITTED), (
            conversations.CollaborationProviderCallKind.CONTINUATION, conversations.CollaborationProviderCallState.PREPARED), (
            conversations.CollaborationProviderCallKind.CONTINUATION, conversations.CollaborationProviderCallState.SUBMITTED), (
            conversations.CollaborationProviderCallKind.CONTINUATION, conversations.CollaborationProviderCallState.PREPARED), (
            conversations.CollaborationProviderCallKind.CONTINUATION, conversations.CollaborationProviderCallState.SUBMITTED)))
        result = preparation_data.event_payloads(history, conversations.CollaborationExecutionResult)[0]
        self.assertEqual(result.assignment_outcomes[0].submitted_physical_calls, 3)
        self.assertEqual(result.synthesis_submitted_physical_calls, 1)
        projection = conversations.project_collaboration_history(history)
        self.assertEqual(projection.physical_calls_spent, 6)
        self.assertLessEqual(projection.physical_calls_spent, 12)
