"""Lead proposal decisions and exact execution authority."""

from __future__ import annotations

import unittest
from tests.provider_wire_fixture import lead_fixture_response
from tests.provider_wire_fixture import selection_plan
from tests.provider_wire_fixture import lead_fixture_scope, finite_fixture_selection
from tests.collaboration.editorial_fixture import editorial, editorial_request
import json
import story_writing_agents.lead_task_transitions as task
from dataclasses import replace, asdict
from story_writing_agents import ReplyTraceOrigin
from story_writing_agents.orchestrator import StoryRuntime
from story_writing_agents.agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from story_writing_agents.conversations import (
    CollaborationAssignmentDispatchPayload,
    CollaborationConfirmationDecision,
    CollaborationEventKind,
    CollaborationLeadJudgmentPayload,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationMessagePayload,
    CollaborationNextAction,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    CollaborationStepState,
    LeadOutcomeKind,
    project_collaboration_history,
)
from story_writing_agents.errors import BackendProtocolError
from tests.provider_wire_fixture import (
    result as wire_result,
)
from story_writing_agents.specialist_routing import (
    ArtifactReviewDomain,
)
from tests.lead_fixtures.runtime_setup import (
    LeadOrchestrationTestCase,
    task_fixture as _task_fixture,
)
from tests.lead_fixtures.preparation_data import (
    compact_recommended as _compact_recommended,
    current_proposal_outcome as _current_proposal_outcome,
    submitted_calls as _submitted_calls,
    synthesis_outcome as _synthesis_outcome,
    visible_outcome as _visible_outcome,
    lead_confirmation_decision,
    lead_specialist_outcome,
)
from tests.lead.orchestration_fixture import _REVIEW_USER_INPUT


class LeadDecisionAuthorityTests(LeadOrchestrationTestCase):
    async def test_confirm_is_exact_single_use_and_executes_without_artifact_effect(self) -> None:
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment(foundation_ids=("user_input",), user_id="user_input"))
        conversation_id = self.conversation("Confirm")
        proposed = await self.proposal(conversation_id, text=_REVIEW_USER_INPUT, authoring_assessment=assessment,)
        calls_before = len(self.backend.calls)
        self.backend.enqueue_for(PLOT_ARCHITECT, lead_specialist_outcome())
        self.backend.enqueue_for(LEAD_ORCHESTRATOR, _synthesis_outcome())
        artifacts_before = {path: path.read_bytes() for path in self.workspace.root.rglob("*.md")}
        confirmed = await self._decide(proposed, CollaborationConfirmationDecision.CONFIRM)
        history = self.history(conversation_id)
        diagnostic_events = [(event.kind.value,
            event.payload.state if event.kind is CollaborationEventKind.STEP_STATE or type(event.payload) is CollaborationProviderCallPayload else None,
            event.payload.code if type(event.payload) is CollaborationLeadOutcomeFailurePayload else None) for event in history[-32:]]
        self.assertIs(confirmed.turn.state, CollaborationStepState.COMPLETED, msg={
            "events": diagnostic_events, "new_calls": len(self.backend.calls) - calls_before,
            "submitted_outcome_uncertain": any(event.kind is CollaborationEventKind.INTERRUPTION and event.payload.content ==
                "A submitted provider outcome is uncertain; known sibling facts were preserved and this attempt will not be replayed."
                for event in history[-32:]),
            "agents": [agent if agent in (PLOT_ARCHITECT, LEAD_ORCHESTRATOR) else "other"
                       for agent, _ in self.backend.call_records[calls_before:calls_before + 8]],})
        self.assertIs(confirmed.turn.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD,)
        self.assertEqual(len(self.backend.calls), calls_before + 2)
        self.assertEqual({path: path.read_bytes() for path in artifacts_before}, artifacts_before,)
        self.assertTrue({CollaborationEventKind.ASSIGNMENT_DISPATCH, CollaborationEventKind.SPECIALIST_REPLY,
                        CollaborationEventKind.LEAD_SYNTHESIS, CollaborationEventKind.EXECUTION_RESULT}.issubset({event.kind for event in history}))
        with self.assertRaises(ValueError):
            await self._decide(proposed, CollaborationConfirmationDecision.CONFIRM)


    async def test_mismatch_reject_revise_and_free_text_are_non_authorizing(self) -> None:
        from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment())
        qualified_request = _ADMISSION_BRIEF + "\nPlease check story direction."
        mismatch_id = self.conversation("Mismatch")
        mismatch = await self.proposal(mismatch_id, text=qualified_request, authoring_assessment=assessment,)
        self.assertIsNotNone(mismatch.proposal, (
            mismatch.kind, mismatch.next_action, mismatch.state, mismatch.validation_details,
            any(type(event.payload) is CollaborationLeadJudgmentPayload and
                event.payload.core_document_readiness is not None for event in self.history(mismatch_id))))
        calls = len(self.backend.calls)
        for changes in (({'confirmation_request_id': 'wrong_request'},
            {'proposal_id': 'wrong_proposal'}, {'proposal_revision': 2},{'proposal_digest': 'sha256:' + '0' * 64})):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError): await self.runtime.decide_lead_step(lead_confirmation_decision(mismatch,
                        CollaborationConfirmationDecision.CONFIRM, **changes))
                self.assertEqual(len(self.backend.calls), calls)

        reject_id = self.conversation("Reject")
        rejected_proposal = await self.proposal(reject_id, text=qualified_request, authoring_assessment=assessment)
        calls = len(self.backend.calls)
        rejected = await self._decide(rejected_proposal, CollaborationConfirmationDecision.REJECT)
        self.assertIs(rejected.turn.state, CollaborationStepState.REJECTED)
        self.assertEqual(len(self.backend.calls), calls)

        revise_id = self.conversation("Revise")
        revised_source = await self.proposal(revise_id, text=qualified_request, authoring_assessment=assessment,)
        revision_fixture = _current_proposal_outcome([{'agent_id': PLOT_ARCHITECT,
            'instruction': 'Perform the revised plot check.', 'input_ids': ['user_input']}], domains=('plot_structure',
            ), relation='revise_pending', authoring_assessment=assessment, author_review_basis=True)
        def checked_revision(call, provider):
            from tests.recommendation_fixture import action, recommendation
            scope = asdict(revised_source.proposal.authoring_scope)
            scope['task_revision'] += 1
            recommend = recommendation(authoring_scope=scope, authoring_assessment=_fixture_assessment(), recommended_action=action(
                kind='prepare_consultation', source_ids=('user_input',), specialist_ids=(PLOT_ARCHITECT,)))
            self._require_revision_fixture(call, recommend(call, provider), revised_source.proposal.authoring_scope)
            return self._require_revision_fixture(call, revision_fixture(call, provider), revised_source.proposal.authoring_scope)
        self.backend.enqueue(checked_revision)
        revised = await self._decide(revised_source, CollaborationConfirmationDecision.REVISE)
        replacement = revised.turn.proposal
        assert replacement is not None, getattr(self, '_revision_fixture_failure', None)
        self.assertEqual(replacement.step_id, revised_source.step_id)
        self.assertEqual(replacement.proposal_revision, revised_source.proposal.proposal_revision + 1,)
        self.assertNotEqual(replacement.proposal_id, revised_source.proposal.proposal_id)
        self.assertNotEqual(replacement.proposal_digest, revised_source.proposal.proposal_digest,)

        free_id = self.conversation("Free text")
        pending = await self.proposal(free_id, text=qualified_request, authoring_assessment=assessment,)
        self.backend.enqueue(_visible_outcome("answer", "Yes is ordinary prose."), control_plan=selection_plan("answer.workflow"))
        answered = await self.runtime.lead_turn(self.session_id, free_id, "Yes")
        self.assertIs(answered.kind, LeadOutcomeKind.ANSWER)
        self.assertIs(answered.trace.origin, ReplyTraceOrigin.PROVIDER, (answered.message, answered.validation_details, answered.public_responses))
        history = self.history(free_id)
        yes_event = next((event for event in history if type(
            event.payload) is CollaborationMessagePayload and event.payload.content == 'Yes'))
        superseded = next((event for event in history if getattr(event.payload, 'state',
            None) is CollaborationStepState.SUPERSEDED))
        next_prepared = next((event for event in history if event.sequence > yes_event.sequence and type(
            event.payload) is CollaborationProviderCallPayload))
        self.assertEqual(superseded.batch_id, yes_event.batch_id)
        self.assertLess(superseded.sequence, next_prepared.sequence)
        self.assertEqual(pending.step_id, superseded.step_id)

        memory_id = self.conversation("Editorial pending proposal")
        selected = await self.runtime.record_editorial_decision(self.session_id, memory_id, editorial_request("proposal_selected_memory"))
        stale = await self.proposal(memory_id, text=qualified_request, authoring_assessment=assessment,)
        self.assertEqual(stale.proposal.basis.editorial_refs, (selected.record_ref,))
        other = self.conversation("Changed editorial choice")
        await self.runtime.record_editorial_decision(self.session_id, other, editorial.EditorialRecordRequest("reject_proposal_memory", editorial.EditorialAction.REJECT, "Changed explicitly.", expected_ref=selected.record_ref))
        before, calls = self.history(memory_id), len(self.backend.calls)
        with self.assertRaises(ValueError):
            await self.runtime.decide_lead_step(lead_confirmation_decision(stale, CollaborationConfirmationDecision.CONFIRM))
        self.assertEqual((self.history(memory_id), len(self.backend.calls)), (before, calls))

        from tests.lead_fixtures.preparation_data import OUTLINE, scoped_proposal
        from tests.recommendation_fixture import task_assessment
        case = _task_fixture(self)
        await case.record_book_readiness()
        conversation = case.conversation("Explicit task lifecycle")
        pending = await case.proposal(conversation, text=qualified_request, authoring_assessment=assessment,)
        view = case.runtime.inspect_lead_collaboration(case.session_id, conversation)
        original = next(item for item in view.available_tasks if item.ref.task_id == pending.proposal.authoring_scope.task_id)
        hold = task.LeadTaskDecision.from_task(original.ref, task.LeadTaskAction.HOLD)
        prefix, spent = case.history(conversation), len(case.backend.calls)
        held = await case.runtime.decide_lead_task(hold)
        repeated = await case.runtime.decide_lead_task(hold)
        self.assertEqual(repeated.transition_event_id, held.transition_event_id)
        self.assertEqual(len(case.backend.calls), spent)
        self.assertEqual(case.history(conversation)[:len(prefix)], prefix)
        current = next(item for item in case.runtime.inspect_lead_collaboration(case.session_id, conversation).available_tasks
                       if item.ref.task_id == original.ref.task_id)
        self.assertEqual((current.status, current.scope), ("held", original.scope))
        resume = task.LeadTaskDecision.from_task(current.ref, task.LeadTaskAction.RESUME, text="Resume with a fresh plan.")
        unchanged = case.history(conversation)
        with self.assertRaises(ValueError):
            await case.runtime.decide_lead_task(replace(resume, request_id=hold.request_id))
        self.assertEqual(case.history(conversation), unchanged)
        self.assertEqual(len(case.backend.calls), spent)
        def native_scoped(agent, **values):
            def respond(call, provider):
                choices = dict(call.contract.semantic_index.policy.choices)
                inputs = {'family': 0, 'input_choices': choices['input_ids'], 'source_choices': choices['input_ids'],
                          'anchors': {agent: 'user_input'}, 'recipients': {'user_input': agent}}
                return scoped_proposal(agent, native_inputs=inputs, **values)(call, provider)
            return respond

        case.backend.enqueue(lambda call, _provider: lead_fixture_response(call, {
            'response_type': 'clarification_question',
            'response_text': "Which direction should the resumed task pursue?",
            'response_details': {'used_evidence_ids': {}}}, family=0))
        case.backend.enqueue(native_scoped(PLOT_ARCHITECT, paths=(OUTLINE,), domains=(
            'plot_structure',), activity='draft', mutate=lambda value, _: value.update(
            message=original.goal), authoring_assessment=_fixture_assessment()))
        resumed = await case.runtime.decide_lead_task(resume)
        self.assertIsNone(resumed.turn.proposal)
        receipt = case.runtime.inspect_lead_collaboration(case.session_id, conversation).discussion_context
        self.assertEqual((receipt.target_task_id, receipt.target_task_revision),
                         (original.ref.task_id, original.ref.task_revision + 1))
        question_prefix = case.history(conversation)
        repeated = await case.runtime.decide_lead_task(resume)
        self.assertEqual(repeated.transition_event_id, resumed.transition_event_id)
        self.assertEqual(case.history(conversation), question_prefix)
        self.assertEqual(len(case.backend.calls), spent + 1)
        resumed = replace(resumed, turn=await case.runtime.lead_turn(
            case.session_id, conversation,
            _ADMISSION_BRIEF + "\n" + ("The selected direction stays on this same fresh revision. "
            "Draft the three outline scenes at core_documents/global_outline.md; execution needs separate confirmation."),
        ))
        self.assertEqual(len(_submitted_calls(case.history(conversation)[len(unchanged):])), 2)
        self.assertEqual({event.step_id for event in case.history(conversation)[len(unchanged):]
            if type(event.payload) is CollaborationProviderCallPayload
            and event.payload.state is CollaborationProviderCallState.SUBMITTED}, {receipt.planning_step_id})
        self.assertEqual((resumed.turn.proposal.authoring_scope.task_id, resumed.turn.proposal.authoring_scope.task_revision)
                         if resumed.turn.proposal else None, (original.ref.task_id, original.ref.task_revision + 1),
                         (resumed.turn.kind, resumed.turn.next_action, resumed.turn.state,
                          resumed.turn.validation_details, resumed.turn.proposal is not None))
        self.assertIs(resumed.turn.state, CollaborationStepState.AWAITING_CONFIRMATION)
        view = case.runtime.inspect_lead_collaboration(case.session_id, conversation)
        self.assertEqual(next(item.status for item in view.available_tasks
                              if item.ref.task_id == current.ref.task_id), "active")
        self.assertIsNone(case.runtime.inspect_lead_collaboration( case.session_id, conversation).discussion_context)
        self.assertEqual(len(case.backend.calls), spent + 2)
        current_prefix = case.history(conversation)
        with self.assertRaises(ValueError):
            await case.runtime.decide_lead_task(task.LeadTaskDecision.from_task(original.ref, task.LeadTaskAction.HOLD))
        self.assertEqual(case.history(conversation), current_prefix)
        self.assertEqual(len(case.backend.calls), spent + 2)
        await case._decide(resumed.turn, CollaborationConfirmationDecision.REJECT)
        current = next(item for item in case.runtime.inspect_lead_collaboration(case.session_id, conversation).available_tasks
                       if item.ref.task_id == original.ref.task_id)
        discarded = await case.runtime.decide_lead_task(task.LeadTaskDecision.from_task(current.ref, task.LeadTaskAction.DISCARD))
        self.assertIsNone(discarded.turn)
        retired = next(item for item in case.runtime.inspect_lead_collaboration(case.session_id, conversation).available_tasks
                       if item.ref.task_id == original.ref.task_id)
        self.assertEqual(retired.status, "discarded")
        with self.assertRaises(ValueError):
            await case.runtime.decide_lead_task(task.LeadTaskDecision.from_task(retired.ref, task.LeadTaskAction.RESUME,
                                                                             text="Cannot revive discarded authority."))
        case.backend.enqueue(native_scoped(
            EXECUTION_SPECIALIST, paths=("manuscript/part-01/opening.md",), domains=("tone_execution",), activity="draft",
            authoring_assessment=task_assessment(foundation_ids=("user_input",), actions=("bounded prose drafting",)),))
        created = await case.runtime.decide_lead_task(task.LeadTaskDecision.from_task(
            retired.ref, task.LeadTaskAction.NEW_TASK,
            text=_ADMISSION_BRIEF + "\n" + ("Start separate prose work. Draft the opening prose at "
            "manuscript/part-01/opening.md, preserving Nora's motive and the no-magic rule. " "Invent dialogue and minor places; leave the ending unresolved. Execution needs separate confirmation.")))
        self.assertNotEqual(created.turn.proposal.authoring_scope.task_id, retired.ref.task_id)
        self.assertEqual(created.turn.proposal.authoring_scope.task_revision, 1)
        self.assertEqual(created.turn.proposal.authoring_scope.domains, (ArtifactReviewDomain.TONE_EXECUTION,))
        self.assertEqual(next(item for item in case.runtime.inspect_lead_collaboration(case.session_id, conversation).available_tasks
                              if item.ref.task_id == retired.ref.task_id).status, "discarded")
        self.assertEqual(len(_submitted_calls(case.history(conversation))), len(_submitted_calls(prefix)) + 3)
        self.assertEqual(len(case.backend.calls), spent + 3)
        revision_calls = case.backend.calls[spent:]
        self.assertEqual(tuple(call.contract.factory.rule_seed.contract_id for call in revision_calls),
                         ("lead-response-v9",) * 3)
        self.assertEqual(tuple(call.contract.factory.schema_group_protocol for call in revision_calls),
                         (False,) * 3)
        self.assertEqual(tuple(call.contract.schema_group_phase for call in revision_calls),
                         (None,) * 3)
        self.assertEqual(StoryRuntime(case.control_workspace, case.backend).inspect_lead_collaboration(
            case.session_id, conversation), case.runtime.inspect_lead_collaboration(case.session_id, conversation))

    async def test_reference_drift_blocks_confirmation_without_calls(self) -> None:
        from tests.recommendation_fixture import task_assessment
        conversation_id = self.conversation("Drift")
        proposed = await self.proposal( conversation_id,
            text=("Check ${core_documents/global_outline.md}" + (
                '\nSupplied story facts: Mara wants safety and fears exposure. Review the story direction against '
                'those facts and the exact requested references. You may give bounded story-direction review '
                'judgments; preserve supplied facts and do not write files. Execution requires separate exact '
                'confirmation.')),
            assignments=[ { "agent_id" : PLOT_ARCHITECT , "instruction" : "Check the exact outline revision." , "input_ids" : [ "user_input" , "reference_1" ] , } ],
        authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))),
                         )
        calls = len(self.backend.calls)
        self.workspace.path('core_documents/global_outline.md').write_text(
            'A different outline revision.\n', encoding='utf-8')

        with self.assertRaises(BackendProtocolError):
            await self._decide(proposed, CollaborationConfirmationDecision.CONFIRM)

        self.assertEqual(len(self.backend.calls), calls)
        self.assertIs(project_collaboration_history(self.history(conversation_id)).current_state,
            CollaborationStepState.AWAITING_CONFIRMATION)

        from unittest.mock import Mock

        from story_writing_agents import writing_commands as commands
        from story_writing_agents.writing_artifacts import ArtifactLineRange, ArtifactReference

        outline = commands.DocumentRevision(commands.AuthoringTarget.GLOBAL_OUTLINE.value, "# Conflict\rRivals.\r")
        saved = commands.CommandInspection("head", "worktree-revision", (outline,))
        changed_outline = commands.DocumentRevision(outline.path, "# Conflict\rNew rivals.\r")
        host = Mock(spec=commands.WritingCommandHost)
        session = commands.WritingCommandSession("session", "worktree", host)
        selected = ArtifactReference(outline.path, ArtifactLineRange(2, 2))
        review = commands.ReviewDocument(PLOT_ARCHITECT, selected, outline.sha256)
        for changed in (replace(saved, head="new-head"), replace(saved, documents=(changed_outline,))):
            host.inspect.return_value = saved
            pending = session.submit(review)
            self.assertIs(pending.status, commands.CommandStatus.AWAITING_DECISION)
            decision = commands.CommandDecision(pending.pending_id, commands.DecisionChoice.IGNORE)
            host.inspect.return_value = changed
            stale = session.decide(decision)
            self.assertIs(stale.status, commands.CommandStatus.STALE)
            self.assertIsNone(stale.pending_id)
            self.assertIs(session.decide(decision).status, commands.CommandStatus.STALE)

        host.inspect.return_value = saved
        too_far = replace(review, target=ArtifactReference(outline.path, ArtifactLineRange(3, 3)))
        self.assertIs(session.submit(too_far).status, commands.CommandStatus.NEEDS_INPUT)
        host.execute.assert_not_called()

    async def test_revision_direct_workflow_cannot_erase_selected_story_scope(self) -> None:
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment(foundation_ids=("user_input",), user_id="user_input"))
        from tests.recommendation_fixture import action
        for kind in ("answer", "question", "critique", "recommendation"):
            with self.subTest(kind=kind):
                conversation_id = self.conversation(f"Direct {kind} revision outcome")
                proposed = await self.proposal(conversation_id, text=_REVIEW_USER_INPUT,
                    authoring_assessment=assessment)
                prefix, scope = self.history(conversation_id), proposed.proposal.authoring_scope
                before = len(_submitted_calls(prefix))
                prior = next(item for item in self.runtime.inspect_lead_collaboration(
                    self.session_id, conversation_id).available_tasks if item.ref.task_id == scope.task_id)
                checked = set()
                def invalid(call, _provider):
                    baseline = {'response_type': 'clarification_question' if kind == 'question' else 'answer',
                        'response_text': 'The revised direction is safe without another consultation.',
                        'response_details': {'used_evidence_ids': {}}}
                    packet = json.loads(lead_fixture_response(call, baseline, family=0))
                    if kind in ('answer', 'question') and not checked:
                        self._require_revision_fixture(call, json.dumps(packet), proposed.proposal.authoring_scope)
                        checked.add(kind)
                    body = packet['agent_action']['task_result']
                    body['response_type'] = {'answer': 'answer', 'question': 'clarification_question',
                        'critique': 'critique', 'recommendation': 'proposal_drafting_recommendation'}[kind]
                    body['response_details']['task_scope'] = lead_fixture_scope({"interpretation": "Inspect the declared synthetic scope.",  'writing_intent': 'authoring',
                        'activity_type': 'workflow_guidance', 'target_artifact_paths': [],
                        'specialist_domains': [], 'contributions': [], 'dependency_slots': []})
                    if kind == 'recommendation':
                        requested = action(kind='prepare_consultation', source_ids=('user_input',))
                        drafting = wire_result({'kind': 'recommendation',
                            'recommended_action': _compact_recommended(requested)},
                            'lead-response-v9')['proposal_drafting_request']
                        drafting['unique_source_ids'] = drafting.pop('source_ids')
                        agents = (PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST)
                        drafting['specialist_ids'] = finite_fixture_selection(agents, tuple(drafting['specialist_ids']))
                        body['response_details']['proposal_drafting_request'] = drafting
                    return json.dumps(packet)
                self.backend.enqueue(invalid)
                if kind not in ('answer', 'question'):
                    self.backend.enqueue(invalid)

                revised = await self._decide(proposed, CollaborationConfirmationDecision.REVISE)

                self.assertIs(revised.turn.next_action, CollaborationNextAction.REPLY_TO_LEAD
                              if kind == 'question' else CollaborationNextAction.CONTINUE_WITH_LEAD, getattr(self, '_revision_fixture_failure', None))
                if kind in ('answer', 'question'):
                    # The undeclared discussion extension cannot change the selected story task or grant authority.
                    self.assertIs(revised.turn.kind, LeadOutcomeKind.DISCUSSION)
                    self.assertIsNone(revised.turn.state)
                    self.assertEqual(revised.turn.discussion.response_kind, kind)
                    self.assertEqual(revised.turn.discussion.response_text,
                                     'The revised direction is safe without another consultation.')
                    self.assertEqual(revised.turn.discussion.associated_task_ref, prior.ref)
                    saved = next(item for item in self.runtime.inspect_lead_collaboration(
                        self.session_id, conversation_id).available_tasks if item.ref.task_id == scope.task_id)
                    self.assertEqual(saved.ref, prior.ref)
                    self.assertEqual(saved.scope, scope)
                    self.assertEqual(self.history(conversation_id)[:len(prefix)], prefix)
                    self.assertEqual(len(_submitted_calls(self.history(conversation_id))) - before, 1)
                    self.assertIsNone(revised.turn.confirmation_request_id)
                    self.assertIsNone(revised.turn.artifact_proposal)
                    self.assertIsNone(revised.turn.artifact_application_request)
                    self.assertIsNone(revised.turn.story_commit_request)
                    self.assertIsNone(revised.turn.story_commit_preparation_request)
                    self.assertFalse(any(isinstance(event.payload, CollaborationAssignmentDispatchPayload)
                                         for event in self.history(conversation_id)))
                else:
                    self.assertIs(revised.turn.state, CollaborationStepState.SUPERSEDED,)
                    notice = json.loads(revised.turn.message)
                    self.assertEqual((notice['code'], notice['language'], notice['state']), ('LEAD_CONTRACT_REJECTED', 'KO', 'superseded'))
                    self.assertNotIn("task_revisions", notice)
                    self.assertTrue(notice['paths'])
                    self.assertTrue(all(path.startswith('$.agent_action.task_result') for path in notice['paths']))
                    self.assertEqual(len(_submitted_calls(self.history(conversation_id))) - before, 2)
                    projection = project_collaboration_history(self.history(conversation_id))
                    self.assertIs(projection.current_state, CollaborationStepState.SUPERSEDED)
                self.assertIsNone(revised.turn.proposal)
                self.assertIsNone(revised.turn.recommendation_request)

        case = _task_fixture(self)
        conversation = case.conversation("Independent Revise discussion")
        pending = await case.proposal(conversation, text=_REVIEW_USER_INPUT, authoring_assessment=assessment,)
        prefix, scope = case.history(conversation), pending.proposal.authoring_scope
        case.backend.enqueue(lambda call, _provider: lead_fixture_response(call, {
            'response_type': 'answer', 'response_text': "Plot owns outlines; the selected draft remains unchanged.",
            'response_details': {'used_evidence_ids': {}}}, family=0))
        revised = await case._decide(pending, CollaborationConfirmationDecision.REVISE)
        self.assertIsNone(revised.turn.proposal)
        self.assertEqual(revised.turn.discussion.response_text, "Plot owns outlines; the selected draft remains unchanged.")
        self.assertEqual(revised.turn.discussion.associated_task_ref.task_id, scope.task_id)
        for text in ("How do these roles cooperate?", "Unrelated scheduling question."):
            case.backend.enqueue(lambda call, _provider: lead_fixture_response(call, {
            'response_type': 'clarification_question', 'response_text': text,
            'response_details': {'used_evidence_ids': {}}}, family=0))
            discussed = await case.runtime.lead_turn(case.session_id, conversation, text)
            self.assertEqual(discussed.discussion.response_text, text)
            self.assertEqual(discussed.discussion.used_evidence, ())
            self.assertIsNone(discussed.proposal)
        view = case.runtime.inspect_lead_collaboration(case.session_id, conversation)
        saved = next(item for item in view.available_tasks if item.ref.task_id == scope.task_id)
        self.assertEqual(saved.scope, scope)
        self.assertEqual(case.history(conversation)[:len(prefix)], prefix)
        self.assertEqual(len(_submitted_calls(case.history(conversation))), len(case.backend.calls))
        self.assertEqual(len(case.backend.calls), 5)
        self.assertFalse(any(isinstance(event.payload, CollaborationAssignmentDispatchPayload)
                             for event in case.history(conversation)))


if __name__ == "__main__":
    unittest.main()
