"""Shared specialist execution and result publication fixtures."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import asdict
from unittest import mock

from story_writing_agents.orchestrator import StoryRuntime
from story_writing_agents import agents, conversations
from story_writing_agents.workspace import session_artifact_binding
from tests.lead_fixtures import preparation_data, runtime_setup
from tests.lead_fixtures import specialist_accounting as accounting
from tests.lead_fixtures.preparation_data import events_of_kind as _events
from tests.lead_fixtures.provider_responses import specialist_assignments as _assignments


_SYNCHRONIZATION_TIMEOUT_SECONDS = 60

def _three_way_proposal_fixture(case, conversation_id):
    return case.proposal(conversation_id, domains=('plot_structure', 'character_world', 'tone_execution'),
        assignments=_assignments(agents.PLOT_ARCHITECT, agents.CHARACTER_CUSTODIAN, agents.EXECUTION_SPECIALIST),
        text=accounting._REVIEW_BRIEF + '\n\nPlease check the story direction.', authoring_assessment=asdict(
        accounting._review_assessment()))

def _confirmed_execution_task_fixture(runtime, proposed):
    return asyncio.create_task(runtime.decide_lead_step(preparation_data.lead_confirmation_decision(proposed,
        conversations.CollaborationConfirmationDecision.CONFIRM)))

def stop_after_durable_result_patch(runtime):
    return mock.patch.object(runtime.known_result_finalization, 'finalize_known_result', side_effect=RuntimeError(
        'test stopped after durable execution result'))



def _submitted_specialist_calls(history):
    return tuple(call for call in preparation_data.submitted_calls(history) if call.invocation_kind is conversations.CollaborationInvocationKind.SPECIALIST_ASSIGNMENT)


@contextmanager
def _fast_prevalidated_session_binding(runtime, session_id):
    """Keep concurrency tests focused on the guard/await boundary."""

    binding = runtime.bind_session_artifacts(session_id)
    with (mock.patch.object(StoryRuntime, 'bind_session_artifacts', return_value=binding),
        mock.patch.object(session_artifact_binding, '_require_ready_locked_git_session_resources',
        return_value=binding.resources)):
        yield

class ExecutionInputFixture:
    def setUp(self) -> None:
        self._execution_inputs = runtime_setup.capture_execution_inputs(super().setUp)
