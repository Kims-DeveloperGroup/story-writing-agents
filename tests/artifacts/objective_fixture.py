"""Fixture for document authoring objectives and retained history assertions."""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import asdict, replace
from unittest import mock

from story_writing_agents.orchestrator import StoryRuntime
from story_writing_agents.workspace import Workspace
from story_writing_agents import conversations as c
from story_writing_agents.agents import LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from story_writing_agents.conversations.event_vocabulary import CollaborationBudgetPolicy
from story_writing_agents.specialist_routing import AuthoringActivity
from story_writing_agents.workspace.session_resources import provision_session_resources
from story_writing_agents.writing_artifacts.catalog import CORE_ARTIFACT_PATHS
from story_writing_agents.writing_artifacts.repository import WritingArtifactRepository
from tests.helpers import pristine_initialized_workspace
from tests.lead_fixtures import artifact_review as artifact
from tests.lead_fixtures import decision_fixture as application
from tests.lead_fixtures import decision_fixture as commit
from tests.lead_fixtures import preparation_data, provider_responses, runtime_setup
from tests.provider_wire_fixture import selection_plan


OUTLINE = "core_documents/global_outline.md"


DRAFT = "1. A lantern vanishes.\n2. 민 finds its keeper.\n3. The lantern returns.\n[A641 synthetic]\n"


def digest(text: str | bytes) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8") if isinstance(text, str) else text).hexdigest()


def rewrite_history(events, event_id, **changes):
    """Change a semantic fact and re-sign its batch so lineage is what fails."""
    updated = tuple(replace(e, **changes) if e.event_id == event_id else e for e in events)
    result = []
    offset = 0
    while offset < len(updated):
        group = updated[offset:offset + updated[offset].batch_size]
        batch = c.CollaborationEventBatch(group[0].batch_id, offset, tuple(e.to_draft() for e in group))
        result.extend(replace(e, batch_digest=batch.batch_digest) for e in group)
        offset += len(group)
    return tuple(result)


def _native_objective_response(call, *, response_type, message, scope, update, branch, selection_group=None):
    from tests.provider_wire_fixture import ( lead_fixture_bound_scope, lead_fixture_result, lead_fixture_response)
    fields = {**({"planning_target": None} if response_type == "clarification_question" else {}),
              'task_scope': lead_fixture_bound_scope(call, scope, record=True),
              'response_type': response_type, 'response_text': message,'document_change_request_update': update}
    return lead_fixture_response(call, lead_fixture_result(fields), family=0,
        branch_key=branch if selection_group is None else branch + ":group:" + selection_group)


class ObjectiveCase(runtime_setup.LeadOrchestrationTestCase):
    """Shared setup only; importing it does not duplicate concrete test IDs."""

    def setUp(self):
        main = pristine_initialized_workspace(self)
        self.control_workspace = main
        self.session_id = "story_session"
        ready = provision_session_resources(main.root, self.session_id)
        self.session_resources = ready
        self.workspace = Workspace(ready.identity.worktree_root).require_ready()
        self.backend = provider_responses.LeadBackend(persist_context_threads=True, vendor="fixture", test_case=self)
        self.runtime = StoryRuntime(self.control_workspace, self.backend)
        self.objective_tasks = {}

    def projection(self, conversation_id):
        return c.project_collaboration_history(self.history(conversation_id))

    def objective(self, conversation_id):
        return self.projection(conversation_id).artifact_objectives[-1]

    def snapshots(self):
        return (
            tuple( (a.path, a.content) for a in WritingArtifactRepository( self.workspace.root ).capture_complete_state() ),
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.workspace.root),
            subprocess.check_output(["git", "diff", "--cached", "--binary"], cwd=self.workspace.root),
        )

    def question(self, *, intent=None, message=DRAFT, native_update=None, selection_group=None):
        def respond(call, _provider):
            if native_update is not None:
                return _native_objective_response(call, response_type='clarification_question', message=message,
                    scope={**self.scope(call, intent=intent, activity='draft'), 'domains': ['plot_structure']},
                    update=native_update, branch='lead-response-v8:family:1', selection_group=selection_group)
            return preparation_data.provider_envelope(call, {"recommended_action": None,
                "scope": "story_specific", "evidence_status": "empty",
                "evidence_ids": [artifact.artifact_evidence_status_id(_provider.callback_payload(call), OUTLINE)],
                "kind": "question", "message": message, "proposal": None,
                "artifact_intent": None, "objective_intent": intent,
                "authoring_scope": self.scope(call, intent=intent, activity="draft"),
            })
        return respond

    def scope(self, call, *, intent=None, activity="review"):
        return preparation_data.lead_fixture_authoring_scope(call, activity=activity, paths=(OUTLINE,))

    async def start(self, conversation_id=None, *, message=DRAFT, objective_id=None,
                    target_path=OUTLINE, specialist_ids=(PLOT_ARCHITECT,), authoring_paths=None,
            native_continuation=False, native_inputs=None, response_text=None):
        from tests.lead_fixtures.preparation_data import scoped_proposal
        from tests.recommendation_fixture import task_assessment

        native_start = (specialist_ids == (PLOT_ARCHITECT,)
                        and objective_id is None and target_path == OUTLINE and authoring_paths is None)
        conversation_id = conversation_id or self.conversation()
        paths = () if target_path is None else (target_path,)
        intent = {
            "action": "start", "request": "Prepare the approved synthetic outline.",
            "target_paths": list(paths), "next_step": "consult", "draft_source_event_ids": [], }
        if objective_id is not None:
            intent = {"action": "continue", "objective_id": objective_id,
                      "next_step": "consult", "draft_source_event_ids": []}
        elif target_path is None:
            intent = None
        def respond(call, provider):
            native = (native_inputs(call) if native_inputs is not None else {
                'input_choices': ('user_input',), 'anchors': {PLOT_ARCHITECT: 'user_input'},
                'recipients': {'user_input': PLOT_ARCHITECT},
                'source_choices': (dict(call.contract.semantic_index.policy.choices)['input_ids'] +
                    dict(call.contract.semantic_index.policy.choices)['historical_user_source_ids']), 'family': 0}
                if (native_start or native_continuation) else None)
            if native_start and native_inputs is None:
                choices = dict(call.contract.semantic_index.policy.choices)
                self.assertEqual(tuple(choices['required_input_ids']), ('user_input',))
                native.update(input_choices=choices['input_ids'], source_choices=choices['input_ids'] + choices['historical_user_source_ids'])
            def mutate(value, material):
                if native_start:
                    value['proposal'].update(objective_intent={
                        'action': 'start', 'target_paths': list(paths), 'next_step': 'consult'})
                elif native_continuation:
                    value['proposal'].update(objective_intent=preparation_data.compact_objective(intent))
                elif native_inputs is None or intent is not None:
                    value.update(objective_intent=intent)
                if response_text is not None:
                    value['message'] = response_text
            return scoped_proposal(
                *specialist_ids, native_inputs=native,
                paths=authoring_paths if authoring_paths is not None else paths,
                domains=(('plot_structure',) if (native_start or native_continuation) else ()
                    if target_path is not None and specialist_ids == (PLOT_ARCHITECT,) else tuple(
                    {'plot_architect': 'plot_structure', 'character_custodian': 'character_world',
                     'execution_specialist': 'tone_execution'}[agent] for agent in specialist_ids)),
                selected=self.objective_tasks.get(objective_id), mutate=mutate,
                authoring_assessment=task_assessment(foundation_ids=('user_input',),
                    actions=('scene transitions', 'supporting dialogue')))(call, provider)
        self.backend.enqueue(respond,
            control_plan=selection_plan('consultation.authoring.content'))
        proposed = await self.runtime.lead_turn(self.session_id, conversation_id,
            ((f"Draft {target_path or 'a synthetic scene'} from this brief: a lantern vanishes, its keeper is found, and it returns." + " Invent scene transitions and supporting dialogue; preserve the supplied brief facts."
            + (" Explicit authoring paths: " + ", ".join(authoring_paths) if authoring_paths is not None else ""))))
        self.assertIs(proposed.kind, c.LeadOutcomeKind.PROPOSAL, proposed); self.assertEqual(proposed.proposal.participants, specialist_ids)
        if intent is not None:
            self.objective_tasks[self.objective(conversation_id).facts.objective_id] = proposed.proposal.authoring_scope.task_id
        for agent in specialist_ids:
            self.backend.enqueue_for(agent, preparation_data.lead_specialist_outcome("drafted", message))
        self.backend.enqueue_for(LEAD_ORCHESTRATOR, preparation_data.synthesis_outcome(message=message))
        completed = await self.runtime.decide_lead_step(preparation_data.lead_confirmation_decision(proposed, c.CollaborationConfirmationDecision.CONFIRM))
        turn = completed.turn
        self.assertIs(turn.state, c.CollaborationStepState.COMPLETED, turn)
        self.assertEqual(turn.message, message + "\n\n"
            "Draft material is available for Lead integration and concrete review. "
            "Story authoring is not complete; no Apply is authorized.")
        synthesis = next(e for e in reversed(self.history(conversation_id))
                         if isinstance(e.payload, c.CollaborationLeadSynthesisPayload))
        self.assertEqual(synthesis.payload.message, message)
        source = self.projection(conversation_id).offered_draft_sources[-1]
        self.assertEqual(source.event_id, synthesis.event_id)
        self.assertEqual(source.content_digest, digest(message))
        return conversation_id, turn

    async def clarify(self, conversation_id=None, *, message="Which consequence should close the outline?"):
        conversation_id = conversation_id or self.conversation()
        self.backend.enqueue(self.question(
                intent={'action': 'start',
                    'request': 'Prepare the approved synthetic outline.','target_paths': [OUTLINE],
                    'next_step': 'clarify',
                    'draft_source_event_ids': [],}, message=message,
                native_update={'update_type': 'start_request',
                    'target_artifact_paths': [OUTLINE],'requested_workflow_step': 'ask_clarification'}, selection_group='question.authoring'),
                             control_plan=selection_plan("question.authoring"))
        turn = await self.runtime.lead_turn(self.session_id, conversation_id, f"Help me clarify the ending before drafting {OUTLINE}.")
        self.assertIs(turn.kind, c.LeadOutcomeKind.QUESTION)
        judgment = next(e.payload for e in reversed(self.history(conversation_id))
                        if isinstance(e.payload, c.CollaborationLeadJudgmentPayload))
        self.objective_tasks[self.objective(conversation_id).facts.objective_id] = judgment.authoring_scope.task_id
        return conversation_id, turn

    async def prepare(self, conversation_id, *, text=DRAFT, select=True, new=False, attached=False):
        if new:
            await self.start(conversation_id, message=text, native_continuation=True)
        objective = self.objective(conversation_id)
        source = self.projection(conversation_id).offered_draft_sources[-1]
        from tests.recommendation_fixture import action, recommendation, decision, preparation_close_observer, task_assessment
        scope = next(event.payload.authoring_scope for event in self.history(conversation_id) if event.event_id == source.event_id)
        self.assertEqual((scope.schema_version, scope.activity), (3, AuthoringActivity.DRAFT))
        intent = {"action": "continue", "objective_id": objective.facts.objective_id,
                  "next_step": "prepare", "draft_source_event_ids": [source.event_id] if select else []}
        evidence = (lambda call, material, *, input_payload: artifact._reference_ids(material)) if attached else (
            lambda call, _material, *, input_payload: [artifact.artifact_evidence_status_id(input_payload, OUTLINE)])
        def offer_current_task(call, provider):
            sources = ((source.event_id,) if select else ("user_input",)) + (
                tuple(evidence(call, provider_responses.workflow_material(provider.callback_payload(call)), input_payload=provider.callback_payload(call))) if attached else ())
            return recommendation(message=scope.interpretation, authoring_scope=c.authoring_scope_to_dict(scope),
                recommended_action=action(source_ids=sources, objective_id=objective.facts.objective_id, target_paths=objective.facts.target_paths),
                authoring_assessment=task_assessment(foundation_ids=("user_input",), actions=('candidate preparation', 'separate proposal preparation')))(call, provider)
        self.backend.enqueue(offer_current_task,
            control_plan=selection_plan('prepare.artifact'))
        prompt = f"Prepare the next revision using ${{{OUTLINE}}}." if attached else "네, 그 초안 그대로 문서로 준비해 줘."
        offered = await self.runtime.lead_turn(self.session_id, conversation_id, ("Finished candidate:\n" + text + "\nYou may prepare this candidate and a separate proposal; preserve supplied facts.\n" + prompt))
        self.assertIs(offered.kind, c.LeadOutcomeKind.RECOMMENDATION, offered)
        request = offered.recommendation_request
        self.assertIsNotNone(request, offered)
        prepare_current_task = artifact.artifact_review_outcome(operations=lambda call, material, *, input_payload: [{"kind": "replace",
                "evidence_id": evidence(call, material, input_payload=input_payload)[0], "new_text": text}],
            evidence_status='verified' if attached else 'empty', evidence_ids=evidence,
            objective_intent=intent,authoring_scope=c.authoring_scope_to_dict(scope),
            authoring_assessment=asdict(
                request.basis.authoring_admission.assessment),)
        self.backend.enqueue(prepare_current_task)
        preparation_failures = []
        observer = preparation_close_observer(self.runtime, preparation_failures)
        with mock.patch.object(self.runtime, "_close_failed_lead_attempt", side_effect=observer):
            result = await self.runtime.decide_lead_recommendation(decision(offered))
        self.assertIs(result.kind, c.LeadOutcomeKind.PROPOSAL, (result, result.validation_details, preparation_failures))
        self.assertIsNotNone(result.artifact_proposal)
        budget = result.proposal.budget
        self.assertIs(budget.budget_policy, request.budget_policy)
        self.assertEqual(budget.rounds_added, 1)
        if request.budget_policy is CollaborationBudgetPolicy.REVIEW_ROUNDS_ONLY:
            self.assertEqual(budget.rounds_spent, 0)
            self.assertIsNotNone(budget.review_key)
            self.assertIsNone(request.max_preparation_physical_calls)
            self.assertEqual(
                (budget.physical_call_limit, budget.max_additional_physical_calls, budget.synthesis_max_physical_calls),
                (None, None, None),
            )
        else:
            self.assertEqual(budget.rounds_spent, 1)
            review_calls = (len(result.proposal.participants) + 1) * (1 + int(attached))
            self.assertLessEqual(
                request.physical_calls_spent + request.max_preparation_physical_calls + review_calls,
                budget.physical_call_limit,
            )
        return result

    async def review(self, proposed, *, expect_apply=True):
        for assignment in proposed.proposal.assignments:
            self.backend.enqueue_for(assignment.specialist_id, preparation_data.lead_specialist_outcome("supports"))
        self.backend.enqueue_for(LEAD_ORCHESTRATOR, artifact._artifact_synthesis_outcome("propose"))
        result = await self.runtime.decide_lead_step(preparation_data.lead_confirmation_decision(proposed, c.CollaborationConfirmationDecision.CONFIRM))
        if expect_apply:
            self.assertIsNotNone(result.turn.artifact_application_request, result.turn)
        else:
            self.assertIsNone(result.turn.artifact_application_request, result.turn)
        return result.turn

    async def apply(self, reviewed, kind=c.ArtifactApplicationDecisionKind.APPLY):
        return await self.runtime.decide_artifact_application(application._application_decision(reviewed, kind))

    async def reject_commit(self, applied):
        return await self.runtime.decide_story_commit(commit._commit_decision(applied, commit.StoryCommitDecision.REJECT))

    def assert_unbuilt_outline_targets(self, conversation_id):
        projection = self.projection(conversation_id)
        assessment = projection.synchronization.assessment_for_review(projection.current_reviewed_artifact_proposal)
        self.assertIsNotNone(assessment)
        self.assertTrue(assessment.ready)
        self.assertEqual({(finding.changed_path, finding.target_path, finding.judgment.value, finding.reads)
                          for finding in assessment.findings},
                         {(OUTLINE, path, "initial", ()) for path in CORE_ARTIFACT_PATHS if path != OUTLINE})
