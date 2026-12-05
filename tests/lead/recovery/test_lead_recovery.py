"""Lead recovery, accounting, and submitted failures."""

from __future__ import annotations

import unittest
from tests.provider_wire_fixture import assert_phase_guide, selection_plan
from tests.provider_wire_fixture import indexed_response, lead_fixture_result, offered_fixture_bindings
from tests.provider_wire_fixture import lead_fixture_bound_scope
import asyncio
from story_writing_agents import lead_premise_decisions as premise
import json
from story_writing_agents.lead_schema_groups import LeadGroupPhase
import story_writing_agents.lead_task_transitions as task
import pickle
from dataclasses import replace, asdict
from unittest import mock
from story_writing_agents.orchestrator import RuntimeSession, StoryRuntime
from story_writing_agents import orchestrator as orchestrator_module
from story_writing_agents.conversations.event_vocabulary import CollaborationBudgetPolicy
from story_writing_agents.lead_execution import confirmed_step_execution as confirmed_execution
from story_writing_agents.lead_preparation import call_rule_factory, outcome_decoding, reply_contract_values
from story_writing_agents.agent_context.accounting import ProviderCallState
from story_writing_agents.agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from story_writing_agents.conversations import (
    CollaborationConfirmationDecision,
    CollaborationEventKind,
    CollaborationLeadJudgmentPayload,
    CollaborationLeadOutcomeFailureCode,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationMessagePayload,
    CollaborationNextAction,
    CollaborationProposal,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    CollaborationStepState,
    LeadOutcomeKind,
    LeadOutcomeScope,
    project_collaboration_history,
)
from story_writing_agents.conversation_storage import compose_filesystem_conversation_storage
from story_writing_agents.errors import BackendProtocolError, SessionIdError
from story_writing_agents.structured_output_validation import DomainValidationRule as Rule, failure_issues
from story_writing_agents.lead_provider_contracts import LeadContractError, LeadProviderConstraints
from story_writing_agents import lead_exploration as exploration
from tests.provider_wire_fixture import (
    answer as wire_answer,
    contract_id as wire_contract_id,
)
from tests.collaboration_contract_fixture import contract_batches
from story_writing_agents.specialist_routing import (
    ArtifactReviewDomain,
    AuthoringActivity,
    AuthoringScope,
)
from story_writing_agents.agent_context.invocation import provider as ctx_provider
from story_writing_agents.runtime_resources import provider_call_accounting
from tests.lead_fixtures.runtime_setup import (
    LeadOrchestrationTestCase,
    capture_execution_inputs as _capture_execution_inputs,
    task_fixture as _task_fixture,
)
from tests.lead_fixtures.preparation_data import (
    compact_scope as _compact_scope,
    confirmed_premise as _confirmed_premise,
    current_proposal_outcome as _current_proposal_outcome,
    discussion_reply as _discussion_reply,
    event_payloads as _event_payloads,
    live_task as _live_task,
    premise_choice as _premise_choice,
    search_history as _search_history,
    selected_premise_proposal as _selected_premise_proposal,
    submitted_calls as _submitted_calls,
    synthesis_outcome as _synthesis_outcome,
    visible_outcome as _visible_outcome,
    lead_confirmation_decision,
    lead_fixture_authoring_scope,
    lead_specialist_outcome,
)
from tests.lead_fixtures.provider_responses import (
    LeadBackend as _LeadBackend,
    LeadContextProvider as _LeadContextProvider,
    SubmittedFailure as _SubmittedFailure,
    workflow_material as _workflow_material,
)


def _history_validation_details(history):
    return tuple(detail for event in history if type(event.payload) is CollaborationMessagePayload for detail in event.payload.validation_details)


def _object_positional_patch(target, attribute, value):
    return mock.patch.object(target, attribute, value)


def _bound_rejection_envelope(call, value):
    """Bind explicitly intended answer IDs while retaining the supplied violation."""
    outer, inner = offered_fixture_bindings(call, action_type='submit_result', response_type='answer', family=0)
    return indexed_response({'action_type': 'submit_result', 'task_result': value},
                            outer_schema_id=outer, inner_schema_id=inner, contract=call.contract)


class LeadRecoveryAndAccountingTests(LeadOrchestrationTestCase):
    def setUp(self) -> None:
        self._execution_inputs = _capture_execution_inputs(super().setUp)

    async def test_domain_rejection_without_repair_persists_safe_notice(self) -> None:
        conversation_id = self.conversation("Direct lead domain rejection")
        self.backend.enqueue(_visible_outcome("answer", ""), control_plan=selection_plan("answer.workflow"))
        with (
            mock.patch.object(orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY),
            _object_positional_patch(orchestrator_module, "COLLABORATION_PHYSICAL_CALL_LIMIT", 2),
        ):
            result = await self.runtime.lead_turn(self.session_id, conversation_id, "Reject an empty answer.",)
        self.assertIs(result.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
        self.assertEqual(len(self.backend.calls), 2)
        self.assertTrue(result.validation_details)
        self.assertIn(("$.agent_action.task_result.response_text: "
                      "expected at least 1 characters, got 0"), result.validation_details[0])
        self.assertNotIn("\"message\"", result.validation_details[0])
        facts = LeadProviderConstraints(source_ids=("current_response",), objective_ids=("objective",))
        action = {"kind": "prepare_consultation", "instruction": "Review.",
                  "source_ids": ["current_response"], "specialist_ids": [PLOT_ARCHITECT]}
        for field, value, rule in (("instruction", "", Rule.RECOMMENDATION_INSTRUCTION), ("source_ids", [],
            Rule.RECOMMENDATION_SOURCES), ("source_ids", ["current_response"] * 2, Rule.RECOMMENDATION_SOURCES),
            ("source_ids", ["PRIVATE_SOURCE"], Rule.SOURCE_NOT_OFFERED), ("specialist_ids", [PLOT_ARCHITECT] * 2,
            Rule.RECOMMENDATION_SPECIALISTS), ("objective_id", "PRIVATE_OBJECTIVE",
            Rule.RECOMMENDATION_OBJECTIVE_NOT_OFFERED)):
            rules = facts.diagnose(json.dumps({"message": "Visible.", "recommended_action": {**action, field: value}}))
            self.assertIn(rule, rules)
            self.assertNotIn("PRIVATE", repr(rules))
        for paths in ([], ["core_documents/global_outline.md"] * 2):
            self.assertIn(Rule.RECOMMENDATION_TARGETS, facts.diagnose(json.dumps({"message": "Visible.",
                "recommended_action": {**action, "kind": "prepare_artifact", "target_paths": paths}})))
        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        submitted = _submitted_calls(history)
        self.assertEqual(len(submitted), 2)
        self.assertEqual(submitted[1].validation_details, result.validation_details)
        notices = _history_validation_details(history)
        self.assertEqual(notices, result.validation_details)
        self.assertEqual(project_collaboration_history(history).physical_calls_spent, 2)
        def rejected(value, path, requirement, error=BackendProtocolError):
            with self.assertRaises(error) as caught: outcome_decoding.decode_lead_outcome(json.dumps(value))
            issues = failure_issues(caught.exception, path="$.action.result")
            self.assertEqual(issues, (f"$.action.result{path}: {requirement}",))
            self.assertNotIn("PRIVATE", repr(issues))
        scope = _compact_scope(lead_fixture_authoring_scope(self.backend.calls[0]))
        host_task = _live_task(self.backend.calls[0])
        scope["task"] = f"{host_task['task_id']}@{host_task['task_revision']}"
        base = {"message": "Visible.", "authoring_scope": scope}
        identifier = "expected identifier matching [A-Za-z0-9][A-Za-z0-9_-]{0,63}"
        artifact_path = ("expected one of core_documents/global_outline.md, core_documents/part_outlines.md, "
            "core_documents/character_sheets.md, core_documents/narrative_rules.md, or manuscript/PART/PATH.md; "
            "PART must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}; every remaining path component must match "
            "[A-Za-z0-9][A-Za-z0-9_.-]{0,127}, and the final component must end in lowercase .md; "
            "paths must be normalized workspace-relative POSIX text without backslash, NUL, . or .. components, "
            "and fit 1024 strict UTF-8 bytes" )
        for field, value, path, requirement in ( ("task", "PRIVATE/task@1", "task", identifier),
            ("task", "task@PRIVATE_revision", "task", "expected a decimal integer"),
            ("target_paths", ["PRIVATE_target.md"], "target_paths[0]", artifact_path),
            ("domains", ["PRIVATE_domain"], "domains[0]",
             'expected one of ["plot_structure", "character_world", "tone_execution"]; got string'),
        ):
            rejected({**base, "authoring_scope": {**scope, field: value}}, ".authoring_scope." + path, requirement)
        action = {"kind": "prepare_consultation", "instruction": "Review.",
                  "source_ids": ["user_input"], "specialist_ids": [PLOT_ARCHITECT]}
        for (field, value, requirement) in ((('instruction', '', 'expected nonempty text'),
            ('source_ids', [], 'expected at least one runtime-offered source_id'),('specialist_ids', ['PRIVATE_agent'],
            'expected specialist identifiers from: ' + ', '.join((PLOT_ARCHITECT,
            CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST))))):
            rejected({**base, "kind": "recommendation", "recommended_action": {**action, field: value}},
                     ".recommended_action." + field, requirement)
        story = {**base, 'kind': 'proposal', 'authoring_scope': {"interpretation": "Inspect the declared synthetic scope.", **scope, 'activity': 'draft',
            'domains': ['plot_structure'], 'contributions': [{'domain': 'plot_structure',
            'role': 'draft_owner'}], 'target_paths': ['core_documents/global_outline.md']}}
        assignment = {'agent_id': PLOT_ARCHITECT, 'mode': 'draft', 'instruction': 'Draft.', 'input_ids': ['user_input']}
        for field, value, requirement in ( ("instruction", "", "expected nonempty text"), ("input_ids",
            ["user_input", "user_input"], "expected unique array items"), ("mode", "PRIVATE_mode",
            'expected one of ["draft", "review", "constraint_assessment", "premise_analysis"]; got string'), ):
            rejected({**story, "proposal": {"shared_premises": [], "assignments": [{**assignment, field: value}]}},
                     ".proposal.assignments[0]." + field, requirement)
        for (operation, field, requirement) in ((({'kind': 'create', 'suggested_path': 'manuscript/part/chapter.md',
            'new_text': '\ud800'}, 'new_text', 'expected strict UTF-8 text'), ({'kind': 'patch',
            'evidence_id': 'PRIVATE/id', 'replacement_text': 'Draft.'}, 'evidence_id', identifier), ({'kind': 'replace',
            'evidence_id': 'reference_1', 'new_text': 4}, 'new_text', 'expected text'), ({'kind': 'rename',
            'evidence_id': 'reference_1', 'suggested_destination': 'PRIVATE.md'}, 'suggested_destination',
            artifact_path), ({'kind': 'delete', 'evidence_id': 'PRIVATE/id'}, 'evidence_id', identifier))):
            rejected({**story, "artifact_intent": {"operations": [operation]}},
                     ".artifact_intent.operations[0]." + field, requirement)
        rejected({**base, "kind": "answer", "objective_intent": {"action": "cancel", "objective_id": "PRIVATE/id"}},
                 ".objective_intent.objective_id", identifier, SessionIdError)

        from story_writing_agents.structured_output_validation import carry_validation
        from story_writing_agents.provider_contract_guidance import diagnostic_to_wire
        from story_writing_agents.provider_schema_projection import project_lead_scope_diagnostic
        owned = LeadContractError((Rule.RECOMMENDATION_SPECIALISTS,))
        carried = carry_validation(ValueError("PRIVATE_CARRIER"), owned)
        issues = failure_issues(carried, path="$.agent_action.task_result")
        native = tuple(project_lead_scope_diagnostic(diagnostic_to_wire(item)) for item in issues)
        self.assertEqual(native, (
            "$.agent_action.task_result.response_details.proposal_drafting_request."
            "specialist_ids: select unique offered specialist IDs and include every "
            "required authoring domain",))
        self.assertEqual(tuple(project_lead_scope_diagnostic(item) for item in native), native)
        for invalid in ((Rule.RECOMMENDATION_SPECIALISTS.value, ), (Rule.RECOMMENDATION_SPECIALISTS,
            "PRIVATE_CARRIER"), (Rule.RECOMMENDATION_SPECIALISTS, carried.provider_validation_findings[0])):
            owned.provider_validation_findings = invalid
            rejected = carry_validation(ValueError("PRIVATE_CARRIER"), owned)
            self.assertEqual(failure_issues(rejected), ())

    async def test_republishing_domain_notice_is_idempotent(self) -> None:
        conversation_id = self.conversation("Idempotent domain notice")
        self.backend.enqueue(_visible_outcome("answer", ""), control_plan=selection_plan("answer.workflow"))
        self.backend.enqueue(_visible_outcome("answer", "Accepted after repair."), control_plan=())
        original_publish = provider_call_accounting.AccountingContextProvider.publish_validation_messages
        publish_attempts = 0

        def publish_twice(provider: object) -> None:
            nonlocal publish_attempts
            publish_attempts += 1
            original_publish(provider)
            original_publish(provider)

        with (_object_positional_patch(provider_call_accounting.AccountingContextProvider,
            'publish_validation_messages', publish_twice)):
            result = await self.runtime.lead_turn(self.session_id, conversation_id, "Repair an empty answer.",)
        self.assertEqual(publish_attempts, 1)
        self.assertEqual(result.message, "Accepted after repair.")
        self.assertEqual(len(self.backend.calls), 3)
        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        notices = _history_validation_details(history)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices, result.validation_details)
        self.assertEqual(project_collaboration_history(history).physical_calls_spent, 3)

    async def _leave_genuine_confirmation_before_dispatch(self, proposed) -> None:
        with (mock.patch.object(confirmed_execution.ConfirmedStepExecution, '_execute_confirmed_step_locked',
            side_effect=RuntimeError('test stopped before specialist dispatch'))):
            with self.assertRaisesRegex(RuntimeError, "test stopped before specialist dispatch"):
                await self._decide(proposed, CollaborationConfirmationDecision.CONFIRM)
        self.assertIs(project_collaboration_history(self.history(
            proposed.conversation_id)).current_state, CollaborationStepState.CONFIRMED)

    async def test_confirmed_restart_preserves_evidence_and_requires_fresh_authority(self) -> None:
        from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment())
        qualified_request = _ADMISSION_BRIEF + "\nPlease check story direction."
        conversation_id = self.conversation("Confirmed restart evidence")
        proposed = await self.proposal(conversation_id, text=qualified_request, authoring_assessment=assessment,)
        self.assertIsNotNone(proposed.proposal.basis.evidence)
        before_calls = len(self.backend.calls)
        artifacts = {path: path.read_bytes() for path in self.workspace.root.rglob("*.md")}
        await self._leave_genuine_confirmation_before_dispatch(proposed)
        self.assertEqual(len(self.backend.calls), before_calls)
        confirmed_history = self.history(conversation_id)
        restart_backend = _LeadBackend(test_case=self)
        restarted = StoryRuntime(self.control_workspace, restart_backend)  # type: ignore[arg-type]

        restored = await restarted.lead_turn(self.session_id, conversation_id, "Resume safely.")

        self.assertIs(restored.state, CollaborationStepState.RECONFIRMATION_REQUIRED)
        self.assertEqual(restored.evidence, proposed.proposal.basis.evidence)
        self.assertEqual(restored.proposal, proposed.proposal)
        self.assertNotEqual(restored.confirmation_request_id, proposed.confirmation_request_id)
        self.assertEqual(restart_backend.calls, [])
        restored_history = self.history(conversation_id)
        self.assertEqual(restored_history[:len(confirmed_history)], confirmed_history)
        with self.assertRaises(ValueError):
            await restarted.decide_lead_step(lead_confirmation_decision(proposed, CollaborationConfirmationDecision.CONFIRM))
        self.assertEqual(self.history(conversation_id), restored_history)
        self.assertEqual(restart_backend.calls, [])
        restart_backend.enqueue_for(PLOT_ARCHITECT, lead_specialist_outcome())
        restart_backend.enqueue_for(LEAD_ORCHESTRATOR, _synthesis_outcome())
        completed = await restarted.decide_lead_step(lead_confirmation_decision(restored, CollaborationConfirmationDecision.CONFIRM))
        self.assertIs(completed.turn.state, CollaborationStepState.COMPLETED)
        self.assertEqual(len(restart_backend.calls), 2)
        self.assertEqual({path: path.read_bytes() for path in artifacts}, artifacts)
        with self.assertRaises(ValueError):
            await restarted.decide_lead_step(lead_confirmation_decision(restored, CollaborationConfirmationDecision.CONFIRM))
        self.assertEqual(len(restart_backend.calls), 2)

    async def test_confirmed_live_capability_preserves_exact_evidence_without_dispatch(self) -> None:
        from tests.recommendation_fixture import task_assessment
        conversation_id = self.conversation("Live confirmation evidence")
        proposed = await self.proposal(conversation_id, text=(
                'Please check the story direction.\nSupplied story facts: Mara wants safety and fears exposure. '
                'Review the story direction against those facts and the exact requested references. You may give '
                'bounded story-direction review judgments; preserve supplied facts and do not write files. Execution '
                'requires separate exact confirmation.'
            ), authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))))
        await self._leave_genuine_confirmation_before_dispatch(proposed)
        history = self.history(conversation_id)
        calls = len(self.backend.calls)
        capabilities = dict(self._execution_inputs[1])
        for _ in range(2):
            restored = await self.runtime.lead_turn(self.session_id, conversation_id, 'Inspect the confirmed step.')
            self.assertIs(restored.state, CollaborationStepState.CONFIRMED)
            self.assertIs(restored.next_action, CollaborationNextAction.START_OR_RECONFIRM)
            self.assertEqual(restored.evidence, proposed.proposal.basis.evidence)
            self.assertEqual(restored.proposal, proposed.proposal)
            self.assertIsNone(restored.confirmation_request_id)
            self.assertEqual(self.history(conversation_id), history)
            self.assertEqual(len(self.backend.calls), calls)
            self.assertEqual(self._execution_inputs[1], capabilities)

    async def test_restored_results_keep_strict_evidence_and_provider_free_compatibility(self) -> None:
        from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment())
        qualified_request = _ADMISSION_BRIEF + "\nPlease check story direction."
        for advisory in (False, True):
            with self.subTest(provider_free=advisory):
                conversation_id = self.conversation(f"Evidence contract {advisory}")
                calls_before = len(self.backend.calls)
                if advisory:
                    proposed = await self.runtime.propose_specialist_advisory(
                        self.session_id, conversation_id, PLOT_ARCHITECT,
                        _ADMISSION_BRIEF + "\n" + "Draft from the current synthetic causal brief.",
                        authoring_scope=AuthoringScope(AuthoringActivity.DRAFT, ("core_documents/global_outline.md",), (ArtifactReviewDomain.PLOT_STRUCTURE,),
                                                      "Draft from a synthetic causal brief.", "advisory_task", 1),
                        authoring_assessment=_fixture_assessment(),)
                    self.assertEqual(len(self.backend.calls), calls_before)
                    self.assertIsNone(proposed.proposal.basis.evidence)
                    # Advisory-only history has a separate Lead resume guard. Check
                    # None compatibility on these genuine API-derived typed values.
                    confirmed = replace(proposed, kind=LeadOutcomeKind.RECOMMENDATION,
                        state=CollaborationStepState.CONFIRMED, confirmation_request_id=None,
                        next_action=CollaborationNextAction.START_OR_RECONFIRM, evidence=None)
                    reconfirmation = replace(confirmed, state=CollaborationStepState.RECONFIRMATION_REQUIRED,
                        confirmation_request_id='fresh_advisory_request',
                        next_action=CollaborationNextAction.SUBMIT_CONFIRMATION)
                    for result in (confirmed, reconfirmation):
                        self.assertIsNone(result.evidence)
                        self.assertEqual(result.proposal, proposed.proposal)
                    self.assertEqual(len(self.backend.calls), calls_before)
                    continue
                else: proposed = await self.proposal(conversation_id, text=qualified_request,
                        authoring_assessment=assessment)
                await self._leave_genuine_confirmation_before_dispatch(proposed)
                calls = len(self.backend.calls)
                retained = await self.runtime.lead_turn(self.session_id, conversation_id, "Inspect confirmation.")
                restart_backend = _LeadBackend(test_case=self)
                restarted = StoryRuntime(self.control_workspace, restart_backend)  # type: ignore[arg-type]
                restored = await restarted.lead_turn(self.session_id, conversation_id, "Resume confirmation.")
                self.assertEqual(len(self.backend.calls), calls)
                self.assertEqual(restart_backend.calls, [])
                for result, state in ((retained, CollaborationStepState.CONFIRMED),
                                      (restored, CollaborationStepState.RECONFIRMATION_REQUIRED)):
                    self.assertIs(result.state, state)
                    self.assertEqual(result.evidence, proposed.proposal.basis.evidence)
                    if advisory: self.assertIsNone(replace(result, evidence=None).evidence)
                    else:
                        with self.assertRaisesRegex(ValueError, "requires exact evidence"):
                            replace(result, evidence=None)
                        different_scope = (LeadOutcomeScope.STORY_SPECIFIC
                                           if result.evidence.scope is LeadOutcomeScope.WORKFLOW_META
                                           else LeadOutcomeScope.WORKFLOW_META)
                        mismatched = replace(result.evidence, scope=different_scope)
                        with self.assertRaisesRegex(ValueError, "must match its proposal"):
                            replace(result, evidence=mismatched)

    async def test_rejected_returned_result_closes_and_next_turn_uses_one_fresh_call(self) -> None:
        from tests.lead_fixtures.specialist_routing import _ADOPTION_DIRECTION
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        def complete_value(message: str) -> dict[str, object]:
            return {'recommended_action': None, 'kind': 'answer', 'message': message,
                'scope': 'workflow_meta', 'evidence_status': 'not_applicable', 'evidence_ids': [],
                'artifact_intent': None, 'objective_intent': None, 'proposal': None}

        def malformed(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return _bound_rejection_envelope(call, [complete_value(rejected_body)])

        def offered_identity_mismatch(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            response = json.loads(_visible_outcome('answer', rejected_body)(call, _provider))
            response['agent_action']['schema_id'] = 'not_an_offered_schema'
            return json.dumps(response, separators=(',', ':'))

        def semantic_rejection(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            native = {"response_type": "answer", "response_text": rejected_body,
                "task_scope": lead_fixture_bound_scope(call, lead_fixture_authoring_scope(
                    call, activity="workflow", domains=()), record=True)}
            response = _bound_rejection_envelope(call, lead_fixture_result(native))
            complete = json.loads(response)
            task_result = complete['agent_action']['task_result']
            member = next(item for item in call.contract.semantic_index.contracts
                          if item.schema_id == task_result['schema_id'])
            self.assertEqual(member.owner.variant.branch_key.partition(":partition:")[0], "lead-response-v8:family:0:group:answer.workflow")
            self.assertEqual(member.rule_graph.findings(task_result), ())
            call.contract.decode_response(response)
            task_result['response_details']['task_scope'] = lead_fixture_bound_scope(
                call, lead_fixture_authoring_scope(call, activity="review", domains=("plot_structure",)),
                record=True)
            self.assertTrue(member.rule_graph.findings(task_result))
            response = json.dumps(complete, ensure_ascii=False, separators=(',', ':'))
            with self.assertRaises(ValueError): call.contract.decode_response(response)
            return response

        cases = (
            ("malformed",(malformed,), ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE,),
            ("correlation",(offered_identity_mismatch,), ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE,),
            ("semantic",(semantic_rejection,),
                ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE,),
        )
        for label, initial_script, rejection_code in cases:
            with self.subTest(label=label):
                rejected_body = f"REJECTED_BODY_MUST_NOT_PERSIST_OR_BE_RESENT_{label}"
                backend = _LeadBackend(persist_context_threads=True, test_case=self)
                runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
                conversation_id = self.conversation(f"Same-turn correction {label}")
                backend.enqueue(*initial_script, control_plan=selection_plan("answer.workflow"))
                correction_records: list[tuple[str, str, str]] = []

                def corrected(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
                    material = _workflow_material(_provider.callback_payload(call))
                    correction = material["response_correction"]
                    failed = backend.calls[-2]
                    self.assertEqual((call.contract.phase, call.contract.logical_origin_call_id), ("repair", failed.call_id))
                    self.assertIs(call.contract.eligibility_offers, failed.contract.eligibility_offers)
                    self.assertEqual((correction["bound_contract"]["current_physical_call_id"],
                                      correction["bound_contract"]["current_offer_digest"]),
                                     (failed.call_id, failed.contract.offers.offer_digest))
                    call.contract.require_submission(call.payload, call.schema)
                    assert_phase_guide(self, call, LeadGroupPhase.GENERATE)
                    correction_records.append( (
                            correction["rejection_code"],  # type: ignore[index]
                            correction["instruction"],  # type: ignore[index]
                            call.payload["response_contract"]["allowed_action_types"],  # type: ignore[index]
                        ))
                    return _visible_outcome('answer', f'Corrected {label} answer.')(call, _provider)

                backend.enqueue(corrected, control_plan=())
                result = await runtime.lead_turn(self.session_id, conversation_id, "One ordinary user message.",)

                history = self.history(conversation_id)
                call_events = _event_payloads(history, CollaborationProviderCallPayload)
                submitted = _submitted_calls(history)
                failed = backend.calls[-2]
                expected_actions = list(dict.fromkeys(member.rule_graph.literal_at(("action_type",))
                    for member in failed.contract.action_index.contracts))
                self.assertEqual(correction_records, [(rejection_code.value, mock.ANY, expected_actions)],
                    (result, tuple((item.calls for item in backend.finalizers)),
                    tuple((call.payload['response_contract'] for call in backend.calls))))
                self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
                self.assertEqual(result.message, f"Corrected {label} answer.")
                self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD,)
                self.assertEqual(len(backend.calls), len(initial_script) + 2)
                self.assertEqual(len(backend.providers), 2)
                instruction = correction_records[0][1]
                self.assertIn("current native output schema", instruction)
                self.assertIn("exact frozen guidance in response_correction.bound_contract", instruction)
                self.assertIn("only the actions currently offered for this call", instruction)
                self.assertIn("actual task constraints", instruction)
                self.assertIn("do not invent completion or authority", instruction)
                self.assertNotIn("without search_context or read_context", instruction)
                self.assertNotIn("Preserve the selected draft_document_change_proposal step", instruction)
                self.assertIsNone(backend.calls[-1].expected_thread_id)
                self.assertEqual(backend.finalizers[0].calls, [("accepted", None)])
                self.assertEqual(backend.finalizers[-2].calls, [("rejected", rejection_code)],)
                self.assertEqual(backend.finalizers[-1].calls, [("accepted", None)])
                self.assertEqual(backend.tainted_thread_ids, ["thread-lead-1"])
                self.assertEqual(tuple(event.ordinal for event in submitted), tuple(range(1, len(submitted) + 1)),)
                self.assertEqual(len({event.invocation_id for event in submitted}), 1)
                self.assertEqual(
                    tuple( event.payload.content
                        for event in history if type(event.payload) is CollaborationMessagePayload
                        and event.sender.kind.value == "user"), ("One ordinary user message.",),)
                self.assertEqual(
                    tuple( event.payload.message
                        for event in history
                        if type(event.payload) is CollaborationLeadJudgmentPayload),
                    (f"Corrected {label} answer.",),)
                self.assertFalse(any((type(
                    event.payload) is CollaborationLeadOutcomeFailurePayload for event in history)))
                self.assertNotIn(rejected_body, repr(tuple( event for event in history
                    if event.kind is not CollaborationEventKind.LEAD_PUBLIC_RESPONSE)))
                expected_public = () if label == "malformed" else (("rejected", rejected_body),)
                self.assertEqual(tuple(((item.response.acceptance.value,
                    item.response.response_text) for item in result.public_responses)),
                    expected_public + (('accepted', f'Corrected {label} answer.'),))
                self.assertNotIn(rejected_body, repr(tuple(
                    item.response.validation_details for item in result.public_responses)))
                self.assertNotIn(rejected_body, json.dumps(dict(backend.calls[-1].payload), ensure_ascii=False),)

        backend = _LeadBackend(test_case=self)
        runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
        conversation_id = self.conversation("No correction needed")
        backend.enqueue(_visible_outcome("answer", "First response accepted."), control_plan=selection_plan("answer.workflow"))
        result = await runtime.lead_turn(self.session_id, conversation_id, "Accept the first valid answer.",)
        self.assertEqual(result.message, "First response accepted.")
        self.assertEqual(len(backend.calls), 2)
        self.assertEqual([item.calls for item in backend.finalizers], [[("accepted", None)], [("accepted", None)]])


        for failure in (_SubmittedFailure(RuntimeError("known selected-premise failure")), _SubmittedFailure(asyncio.CancelledError("selected-premise cancellation"))):
            conversation = self.conversation()
            _, reported = await _confirmed_premise(self, conversation)
            selection = _premise_choice(reported, ("core_documents/global_outline.md",))
            prefix = self.history(conversation)
            self.backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, failure),))
            if isinstance(failure.failure, asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    await self.runtime.lead_turn(self.session_id, conversation, "Draft from the selected premise.", premise_selection=selection)
            failed = await self.runtime.lead_turn(self.session_id, conversation, "Draft from the selected premise.", premise_selection=selection)
            self.assertIs(failed.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
            history = self.history(conversation)
            self.assertEqual(len(_submitted_calls(history[len(prefix):])), 1)
            self.assertIsNotNone(project_collaboration_history(history).premise_selection)
            with self.assertRaises(ValueError):
                project_collaboration_history(tuple(event for event in history if event.kind is not CollaborationEventKind.PREMISE_SELECTION))
            self.backend.enqueue(_visible_outcome("answer", "The known failure is closed; this is a fresh ordinary turn."), control_plan=selection_plan("answer.workflow"))
            continued = await self.runtime.lead_turn(self.session_id, conversation, "Report current workflow state.")
            self.assertIs(continued.kind, LeadOutcomeKind.ANSWER)
            self.assertEqual(len(_submitted_calls(self.history(conversation)[len(history):])), 2)
            self.assertEqual(self.history(conversation)[:len(history)], history)


            previous_capture = project_collaboration_history(history).premise_selection
            recovery_prefix = self.history(conversation)
            renewed = replace(selection, request_id="renew-" + failure.__class__.__name__)
            if isinstance(failure.failure, asyncio.CancelledError):
                renewed = replace(renewed, choice_policy=premise.PremiseChoicePolicy.DELEGATED_MINOR, option_id=None, material_digest=None, allowed_choices=(premise.PremiseAllowedChoice(reported.premise_report.options[0].option_id, reported.premise_report.options[0].material_digest),))
            self.backend.enqueue(_selected_premise_proposal(renewed,
                authoring_assessment=_fixture_assessment(foundation_ids=('selected_premise',))), control_plan=selection_plan("consultation.authoring.content"))
            recovered = await self.runtime.lead_turn(self.session_id, conversation,
                'Fresh proposal from the same whole report.' + '\n' + _ADOPTION_DIRECTION,premise_selection=renewed)
            self.assertIs(recovered.kind, LeadOutcomeKind.PROPOSAL, recovered)
            self.assertIsNotNone(recovered.confirmation_request_id)
            capture = project_collaboration_history(self.history(conversation)).premise_selection
            self.assertEqual((capture.selection.report_event_id, capture.selected_text), (previous_capture.selection.report_event_id, previous_capture.selected_text))
            self.assertEqual(recovered.proposal.authoring_scope.task_revision, 1)
            self.assertNotEqual(capture.authoring_task_id, previous_capture.authoring_task_id)
            self.assertEqual(recovered.proposal.basis.shared_premises[0].selected_premise, capture.selected_text)
            self.assertEqual(self.history(conversation)[:len(recovery_prefix)], recovery_prefix)
            self.assertEqual(len(_submitted_calls(self.history(conversation)[len(recovery_prefix):])), 2)
            conflict = premise.PremiseConflict(capture.slot_id, capture.capture_digest, "The owner cannot draft this selected whole premise consistently.")
            self.backend.enqueue_for(PLOT_ARCHITECT, lambda call, provider: wire_answer({"assessment": "conflict", "message": conflict.reason, "premise_conflicts": premise.premise_value_to_dict((conflict,))}, wire_contract_id(call.payload)))
            self.backend.enqueue_for(CHARACTER_CUSTODIAN, lambda call, provider: wire_answer({"assessment": "drafted", "message": capture.selected_text, "premise_conflicts": []}, wire_contract_id(call.payload)))
            self.backend.enqueue_for(EXECUTION_SPECIALIST, lead_specialist_outcome("constraints_assessed"))
            self.backend.enqueue_for(LEAD_ORCHESTRATOR, _synthesis_outcome(message="Resolve the exact USER premise conflict before any candidate."))
            held = await self.runtime.decide_lead_step(lead_confirmation_decision(recovered, CollaborationConfirmationDecision.CONFIRM))
            replies = [event.payload for event in self.history(conversation)[len(recovery_prefix):] if event.kind is CollaborationEventKind.SPECIALIST_REPLY]
            self.assertEqual(replies[0].premise_conflicts, (conflict,))
            self.assertEqual(replies[0].assessment.value, "conflict")
            self.assertIsNone(held.turn.artifact_application_request)
            self.assertIsNone(held.turn.story_commit_request)

    async def test_pre_submission_correction_failure_closes_first_rejected_call(self) -> None:
        backend = _LeadBackend(persist_context_threads=True, test_case=self)
        runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
        conversation_id = self.conversation("Pre-submission correction failure")
        rejected_body = "PRE_SUBMISSION_REJECTED_BODY"

        def malformed(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return json.dumps({'action': {'kind': 'answer', 'result': [{'message': rejected_body}],
                'used_handles': []}}, separators=(',', ':'))

        backend.enqueue(malformed, control_plan=selection_plan("answer.workflow"))
        backend.enqueue(RuntimeError("corrective call failed before submission"), control_plan=())
        result = await runtime.lead_turn(self.session_id, conversation_id, 'Close the rejected result without replay.')

        history = self.history(conversation_id)
        prepared = tuple( event.payload for event in history if type(event.payload) is CollaborationProviderCallPayload
            and event.payload.state is CollaborationProviderCallState.PREPARED)
        submitted = _submitted_calls(history)
        failures = _event_payloads(history, CollaborationLeadOutcomeFailurePayload)
        self.assertIsNone(result.state)
        self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
        self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
        self.assertEqual(len(backend.calls), 3)
        self.assertEqual(len(backend.providers), 2)
        self.assertEqual(tuple(event.ordinal for event in prepared), (1, 2, 3))
        self.assertEqual(tuple(event.ordinal for event in submitted), (1, 2))
        self.assertEqual(prepared[1].call_id, submitted[1].call_id)
        self.assertNotEqual(prepared[2].call_id, submitted[1].call_id)
        self.assertEqual(len(failures), 1)
        self.assertIs(failures[0].code, CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,)
        self.assertEqual(failures[0].invocation_id, submitted[1].invocation_id)
        self.assertEqual(failures[0].call_id, submitted[1].call_id)
        self.assertEqual(project_collaboration_history(history).physical_calls_spent, 2,)
        self.assertEqual(tuple((finalizer.calls for finalizer in backend.finalizers)), ([('accepted', None)], [(
            'rejected', ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE)],))
        self.assertEqual(backend.tainted_thread_ids, ["thread-lead-1"])
        self.assertNotIn(rejected_body, repr(history))

        backend.enqueue(_visible_outcome("answer", "Fresh turn accepted."), control_plan=selection_plan("answer.workflow"))
        fresh_result = await runtime.lead_turn(self.session_id, conversation_id, "Proceed with one fresh turn.",)
        fresh_history = self.history(conversation_id)
        self.assertIs(fresh_result.kind, LeadOutcomeKind.ANSWER)
        self.assertEqual(fresh_result.message, "Fresh turn accepted.")
        self.assertEqual(len(backend.calls), 5)
        self.assertIsNone(backend.calls[-2].expected_thread_id)
        self.assertEqual(backend.finalizers[-1].calls, [("accepted", None)])
        self.assertEqual(backend.tainted_thread_ids, ["thread-lead-1"])
        self.assertEqual(tuple((event.payload.content for event in fresh_history if type(
            event.payload) is CollaborationMessagePayload and event.sender.kind.value == 'user')), (
            'Close the rejected result without replay.', 'Proceed with one fresh turn.'))
        self.assertNotIn(rejected_body, repr(fresh_history))
        self.assertNotIn(rejected_body, json.dumps(dict(backend.calls[-1].payload), ensure_ascii=False),)

    async def test_second_returned_rejection_closes_against_last_call(self) -> None:
        backend = _LeadBackend(persist_context_threads=True, test_case=self)
        runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
        conversation_id = self.conversation("Second rejection closes")

        def malformed(message: str):
            def respond(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
                return json.dumps({'action': {'kind': 'answer', 'result': [{'message': message}],
                    'used_handles': []}}, separators=(',', ':'))

            return respond

        backend.enqueue(malformed("FIRST_REJECTED_BODY"), control_plan=selection_plan("answer.workflow"))
        backend.enqueue(malformed("SECOND_REJECTED_BODY"), control_plan=())
        result = await runtime.lead_turn(self.session_id, conversation_id, 'One message with two rejected results.')

        history = self.history(conversation_id)
        submitted = _submitted_calls(history)
        failures = _event_payloads(history, CollaborationLeadOutcomeFailurePayload)
        self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
        self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
        self.assertEqual(len(backend.calls), 3)
        self.assertEqual(len(backend.providers), 2)
        self.assertEqual(tuple(event.ordinal for event in submitted), (1, 2, 3))
        self.assertEqual(len({event.invocation_id for event in submitted}), 1)
        self.assertEqual(len(failures), 1)
        self.assertIs(failures[0].code, CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,)
        self.assertEqual(failures[0].invocation_id, submitted[-1].invocation_id)
        self.assertEqual(failures[0].call_id, submitted[-1].call_id)
        self.assertEqual(tuple((finalizer.calls for finalizer in backend.finalizers)), ([('accepted', None)], [(
            'rejected', ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE)], [('rejected',
            ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE)]))
        self.assertEqual(tuple(call.contract.schema_group_phase for call in backend.calls),
                         (LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE, LeadGroupPhase.GENERATE))
        self.assertEqual(tuple(call.expected_thread_id for call in backend.calls),
                         (None, "thread-lead-1", None))
        self.assertEqual(backend.tainted_thread_ids, ["thread-lead-1", "thread-lead-3"])
        self.assertNotIn("FIRST_REJECTED_BODY", repr(history))
        self.assertNotIn("SECOND_REJECTED_BODY", repr(history))

    async def test_original_and_repair_validation_details_persist_across_restart(self) -> None:
        conversation_id = self.conversation("Persist both validation reports")
        secrets = ("PRIVATE_ORIGINAL_VALUE", "PRIVATE_REPAIR_VALUE")

        def invalid(value: object):
            def respond(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
                return _bound_rejection_envelope(call, value)
            return respond

        self.backend.enqueue(invalid([secrets[0]]), control_plan=selection_plan("answer.workflow"))
        self.backend.enqueue(invalid({"unknown": secrets[1]}), control_plan=())
        with mock.patch.object(orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY):
            result = await self._lead_turn(conversation_id, 'A rejected response grants no action.')
        self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
        self.assertEqual(len(self.backend.calls), 3)
        self.assertGreaterEqual(len(result.validation_details), 2)
        self.assertTrue(result.validation_details[0].startswith("Original response"))
        self.assertTrue(result.validation_details[-1].startswith("Repair response"))
        self.assertIn("$.agent_action.task_result", "\n".join(result.validation_details))
        self.assertFalse(any(type(event.payload) is CollaborationProposal for event in self.history(conversation_id)))

        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        projected = project_collaboration_history(history)
        self.assertEqual(projected.physical_calls_spent, 3)
        prepared = tuple(event.payload for event in history if type(event.payload) is CollaborationProviderCallPayload
                         and event.payload.state is CollaborationProviderCallState.PREPARED)
        submitted = _submitted_calls(history)
        self.assertEqual(len(prepared), 3)
        self.assertEqual(len(submitted), 3)
        self.assertTrue(all(not payload.validation_details for payload in prepared))
        for before, after in zip(prepared, submitted, strict=True):
            self.assertIsNone(before.accounting)
            self.assertIs(after.accounting.state, ProviderCallState.SUBMITTED)
            self.assertEqual(before, replace(after, state=CollaborationProviderCallState.PREPARED,
                validation_details=(), accounting=None))
        self.assertTrue(submitted[1].validation_details[0].startswith("Original response"))
        self.assertTrue(submitted[2].validation_details[0].startswith("Repair response"))
        self.assertEqual(tuple((chunk for payload in submitted for chunk in payload.validation_details)),
            result.validation_details)
        messages = tuple(event.payload.content for event in history
                         if type(event.payload) is CollaborationMessagePayload)
        self.assertTrue(any("Original response" in message for message in messages))
        self.assertTrue(any("Repair response" in message for message in messages))
        for secret in secrets:
            self.assertNotIn(secret, repr(result.validation_details))
            self.assertNotIn(secret, repr(history))

        case = _task_fixture(self)
        conversation = case.conversation("Original and corrected public responses")
        invalid = json.loads(_discussion_reply("Original rejected public text."))
        invalid["agent_action"]["action_type"] = "read"
        invalid["agent_action"]["task_result"]["used_evidence_ids"] = "invalid array"
        case.backend.enqueue(json.dumps(invalid))
        def current_discussion(call, _provider):
            body = lead_fixture_result(json.loads(
                _discussion_reply("Corrected visible answer."))['agent_action']['task_result'])
            body['response_details']['used_evidence_ids'] = {}
            outer, inner = offered_fixture_bindings(call, action_type='submit_result', response_type='answer', family=0)
            return indexed_response({'action_type': 'submit_result', 'task_result': body},
                                    outer_schema_id=outer, inner_schema_id=inner, contract=call.contract)
        case.backend.enqueue(current_discussion)
        decision = task.LeadTaskDecision.for_conversation(case.session_id, conversation, task.LeadTaskAction.DISCUSS,
                                                         text="Discuss the role boundaries without authoring.")
        result = await case.runtime.session(case.session_id).decide_lead_task(decision)
        self.assertEqual(len(result.turn.public_responses), 2, result.turn.validation_details)
        original, corrected = result.turn.public_responses
        self.assertEqual((original.response.response_text, corrected.response.response_text),
                         ("Original rejected public text.", "Corrected visible answer."))
        self.assertEqual((original.response.acceptance, corrected.response.acceptance),
                         (task.LeadPublicResponseAcceptance.REJECTED, task.LeadPublicResponseAcceptance.ACCEPTED))
        self.assertTrue(original.response.validation_details)
        self.assertEqual(original.response.validation_details, result.turn.validation_details)
        calls = _submitted_calls(case.history(conversation))
        self.assertEqual([(item.response.invocation_id, item.response.call_id) for item in (original, corrected)],
                         [(item.invocation_id, item.call_id) for item in calls])
        self.assertEqual(corrected.response.repair_of_call_id, original.response.call_id)
        self.assertEqual((original.response.call_kind, corrected.response.call_kind), ("initial", "initial"))
        self.assertEqual(len(calls), 2)
        self.assertIsNone(result.turn.proposal)
        prefix = case.history(conversation)
        replayed = await case.runtime.decide_lead_task(decision)
        self.assertEqual(replayed.transition_event_id, result.transition_event_id)
        self.assertEqual(case.history(conversation), prefix)
        self.assertEqual(len(case.backend.calls), 2)
        restarted = StoryRuntime(case.control_workspace, case.backend)
        restored = restarted.session(case.session_id).inspect_lead_collaboration(conversation)
        self.assertEqual(restored.public_responses, result.turn.public_responses)
        selected = next(item for item in restored.selectable_materials if item.ref == original.ref)
        self.assertEqual((selected.text, selected.acceptance), (original.response.response_text, "rejected"))
        unchanged = case.history(conversation)
        forged = task.LeadTaskDecision.for_conversation(case.session_id, conversation, task.LeadTaskAction.NEW_TASK,
            text="Use only an exact whole message.", material_refs=(replace(selected.ref, material_digest="0" * 64),))
        with self.assertRaises(ValueError): await restarted.decide_lead_task(forged)
        self.assertEqual(case.history(conversation), unchanged)
        self.assertEqual(len(case.backend.calls), 2)

        for ref in (replace(selected.ref, session_id="foreign_session"),
                    replace(selected.ref, event_id="stale_public_event")):
            with self.assertRaises(ValueError):
                refused = task.LeadTaskDecision.for_conversation(
                    case.session_id, conversation, task.LeadTaskAction.NEW_TASK,
                    text="Require the original current-session whole message.", material_refs=(ref,), )
                await restarted.decide_lead_task(refused)
            self.assertEqual(case.history(conversation), unchanged)
            self.assertEqual(len(case.backend.calls), 2)

    async def test_search_before_first_rejection_uses_attempt_labels(self) -> None:
        private = "PRIVATE_LATE_RETRIEVAL_REJECTION_한🙂"

        def malformed(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return _bound_rejection_envelope(call, [private])

        def invalid_object(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return _bound_rejection_envelope(call, {"unknown": private})

        cases = (('malformed_then_repaired', malformed, _visible_outcome('answer',
            'Accepted after search.'), False), ('invalid_object_then_rejected', invalid_object,invalid_object, True))
        for label, original, repair, rejected_repair in cases:
            with self.subTest(label=label):
                backend = _LeadBackend(test_case=self)
                runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
                conversation_id = self.conversation(label)
                backend.enqueue(_search_history, original, control_plan=selection_plan("answer.workflow", before_script_response=1))
                backend.enqueue(repair, control_plan=())
                result = await runtime.lead_turn(self.session_id, conversation_id, 'Search before a rejected answer.')
                reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
                history = reopened.read(self.session_id, conversation_id)
                project_collaboration_history(history)
                submitted = _submitted_calls(history)
                self.assertEqual(len(backend.calls), 4)
                self.assertEqual(len(submitted), 4)
                self.assertEqual(submitted[0].validation_details, ())
                self.assertTrue(submitted[2].validation_details[0].startswith("Original response"))
                if rejected_repair:
                    self.assertTrue(submitted[3].validation_details[0].startswith("Repair response"))
                else:
                    self.assertEqual(submitted[3].validation_details, ())
                    self.assertEqual(result.message, "Accepted after search.")
                expected = tuple(chunk for payload in submitted for chunk in payload.validation_details)
                self.assertEqual(result.validation_details, expected)
                notices = _history_validation_details(history)
                self.assertEqual(notices, expected)
                self.assertNotIn(private, repr(result.validation_details))
                self.assertNotIn(private, repr(history))

    async def test_validation_details_do_not_grant_action_authority(self) -> None:
        conversation_id = self.conversation("Diagnostics grant no authority")

        def invalid_proposal(call, _provider):
            response = json.loads(_current_proposal_outcome([{
                'agent_id': PLOT_ARCHITECT, 'instruction': 'Review request.',
                'input_ids': ['user_input']}], domains=('plot_structure',), author_review_basis=True)(call, _provider))
            value = response['agent_action']['task_result']
            value['response_details']['specialist_consultation_proposal']['assignments'] = []
            value['response_text'] = 'PRIVATE_PROPOSAL_TEXT'
            return json.dumps(response, separators=(',', ':'))

        self.backend.enqueue(invalid_proposal, control_plan=selection_plan("consultation.authoring.review"))
        self.backend.enqueue(invalid_proposal, control_plan=())
        result = await self.runtime.lead_turn(self.session_id, conversation_id, "Propose specialist work.",)
        self.assertTrue(result.validation_details)
        self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
        history = self.history(conversation_id)
        self.assertFalse(any(type(event.payload) is CollaborationProposal for event in history))
        self.assertNotIn("PRIVATE_PROPOSAL_TEXT", repr(result.validation_details))
        self.assertEqual(len(self.backend.calls), 3)

    async def test_untrusted_answer_diagnostic_cannot_publish_private_text(self) -> None:
        private = "PRIVATE_CALLBACK_SECRET_한🙂"
        failure = BackendProtocolError(private)
        failure.provider_validation_findings = (private,)
        for label, error, findings in (("metadata", failure, (Rule.LEAD_OUTCOME_REJECTED,)),
                                       ("callback", ValueError(), (private,))):
            conversation_id = self.conversation(f"Diagnostic {label} privacy")
            call_start = len(self.backend.calls)
            response = _visible_outcome("answer", "Schema-valid workflow response.")
            self.backend.enqueue(response, control_plan=selection_plan("answer.workflow"))
            self.backend.enqueue(response, control_plan=())
            def reject_decode(*_args, **_kwargs):
                fresh = type(error)(*error.args)
                if label == "metadata":
                    fresh.provider_validation_findings = error.provider_validation_findings
                raise fresh
            with (mock.patch.object(outcome_decoding, "decode_lead_outcome", side_effect=reject_decode) as decoder,
                  mock.patch.object(outcome_decoding, "lead_outcome_validation_details",
                                    return_value=findings) as diagnostic):
                result = await self.runtime.lead_turn(self.session_id, conversation_id, "Propose review.")
            self.assertGreaterEqual(decoder.call_count, 1)
            self.assertEqual(decoder.call_count, 2)
            self.assertEqual(tuple(call.contract.schema_group_phase for call in self.backend.calls[call_start:]),
                             (LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE, LeadGroupPhase.GENERATE))
            diagnostic.assert_not_called()
            self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
            self.assertTrue(result.validation_details)
            self.assertIn("$.agent_action.task_result: " + ("rejected by a domain result rule" if label == "metadata"
                else "current authorized owner requirements"), result.validation_details[0])
            self.assertNotIn(private, repr(result.validation_details))
            self.assertNotIn(private, repr(self.history(conversation_id)))
            self.assertFalse(any(type(event.payload) is CollaborationProposal for event in self.history(conversation_id)))

    async def test_long_validation_details_survive_history_restart_in_chunks(self) -> None:
        conversation_id = self.conversation("Long validation report")

        def many_independent_issues(call: ctx_provider.ContextProviderCallRequest,
            provider: _LeadContextProvider) -> str:
            value = json.loads(_visible_outcome("answer")(call, provider))
            details = value['agent_action']['task_result']['response_details']
            details['task_scope']['paths'] = [7] * 1500
            return json.dumps(value, separators=(",", ":"))

        self.backend.enqueue(many_independent_issues, control_plan=selection_plan("answer.workflow"))
        self.backend.enqueue(_visible_outcome("answer", "Accepted after repair."), control_plan=())
        result = await self.runtime.lead_turn(
            self.session_id, conversation_id, "Explain the workflow.",)
        self.assertEqual(result.message, "Accepted after repair.")
        self.assertGreater(len(result.validation_details), 1)
        self.assertGreater(sum(len(item.encode()) for item in result.validation_details), 32_768)
        self.assertTrue(all(len(item.encode()) < 32_768 for item in result.validation_details))
        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        submitted = _submitted_calls(history)
        self.assertEqual(len(submitted), 3)
        self.assertEqual(submitted[1].validation_details, result.validation_details)
        self.assertEqual(submitted[2].validation_details, ())
        self.assertIn('$.agent_action.task_result.response_details.task_scope.paths[1499]',
                      "\n".join(result.validation_details))

    async def test_huge_invalid_array_truncates_safe_durable_report(self) -> None:
        conversation_id = self.conversation("Huge validation report")
        secret = "PRIVATE_HUGE_REJECTED_RESPONSE_한🙂"

        def huge_invalid_array(call: ctx_provider.ContextProviderCallRequest,
            provider: _LeadContextProvider) -> str:
            value = json.loads(_visible_outcome("answer", secret)(call, provider))
            details = value['agent_action']['task_result']['response_details']
            details['task_scope']['paths'] = [7] * 12000
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

        self.backend.enqueue(huge_invalid_array, control_plan=selection_plan("answer.workflow"))
        self.backend.enqueue(_visible_outcome("answer", "Accepted after repair."), control_plan=())
        result = await self.runtime.lead_turn(
            self.session_id, conversation_id, "Explain the workflow.",)
        self.assertEqual(result.message, "Accepted after repair.")
        self.assertEqual(len(self.backend.calls), 3)
        details = result.validation_details
        report = "\n".join(details)
        self.assertTrue(details)
        self.assertLessEqual(len(details), 8)
        self.assertLess(sum(len(chunk.encode("utf-8")) for chunk in details), 256_000)
        self.assertTrue(all(len(chunk.encode("utf-8")) < 32_768 for chunk in details))
        self.assertIn('$.agent_action.task_result.response_details.task_scope.paths[0]', report)
        notice_note = "bounded report lacks the omitted-issues notice"
        if '$: additional validation issues omitted' not in report:
            if (type(details) is tuple and len(details) <= 8 and type(report) is str
                    and all(type(chunk) is str for chunk in details)):
                sizes = tuple(len(chunk.encode('utf-8')) for chunk in details)
                index_path = '$.agent_action.task_result.response_details.task_scope.paths'
                notice_note = (
                    notice_note, 'huge_array_report_v1', True, len(details),
                    sum(sizes), max(sizes, default=0),
                    '$.agent_action: additional validation issues omitted' in report,
                    'omitted-issues' in report,
                    '$: additional validation issues omitted' in report,
                    index_path + '[0]' in report, index_path + '[11999]' in report,
                    secret in report)
            else:
                notice_note = (notice_note, 'unsupported-shape')
        self.assertTrue('$: additional validation issues omitted' in report,
                        notice_note)
        self.assertFalse('$.agent_action.task_result.response_details.task_scope.paths[11999]' in report,
                         "bounded report includes an out-of-budget array index")
        self.assertFalse(secret in report, "bounded report contains provider text")

        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        submitted = _submitted_calls(history)
        self.assertEqual(len(submitted), 3)
        self.assertTrue(submitted[1].validation_details == details,
                        "durable provider report differs from returned report")
        self.assertEqual(submitted[2].validation_details, ())
        notices = tuple((event.payload for event in history if type(
            event.payload) is CollaborationMessagePayload and event.payload.validation_details))
        self.assertEqual(len(notices), len(details))
        self.assertLessEqual(len(notices), 8)
        self.assertTrue(tuple(item.validation_details[0] for item in notices) == details,
                        "durable notices differ from returned report")
        self.assertNotIn(secret, repr(tuple(
            event for event in history if event.kind is not CollaborationEventKind.LEAD_PUBLIC_RESPONSE)))
        self.assertEqual(tuple(((item.response.acceptance.value,
            item.response.response_text) for item in result.public_responses)), (('rejected',
            secret), ('accepted', 'Accepted after repair.')))
        self.assertNotIn(secret, repr(tuple(item.response.validation_details for item in result.public_responses)))

    async def test_minimal_reference_answer_needs_no_provider_correction(self) -> None:
        backend = _LeadBackend(persist_context_threads=True, test_case=self)
        runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
        conversation_id = self.conversation("Referenced correction")

        def incomplete(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return _visible_outcome('answer', 'Incomplete referenced result.')(call, _provider)

        backend.enqueue(incomplete, control_plan=selection_plan("answer.workflow"))
        result = await runtime.lead_turn(self.session_id, conversation_id,
            'Review ${core_documents/global_outline.md} before answering.')

        history = self.history(conversation_id)
        submitted = _submitted_calls(history)
        self.assertEqual(result.message, "Incomplete referenced result.")
        self.assertEqual(len(backend.providers), 1)
        self.assertEqual(len(backend.calls), 2)
        self.assertEqual(len(backend.reference_contexts), 1)
        self.assertEqual(tuple(event.ordinal for event in submitted), (1, 2))
        self.assertEqual(len({event.invocation_id for event in submitted}), 1)
        self.assertEqual(len(backend.reference_calls), 1)
        self.assertEqual(backend.finalizers[0].calls, [("accepted", None)])
        self.assertEqual(backend.finalizers[1].calls, [("accepted", None)])
        self.assertFalse(any(type(event.payload) is CollaborationLeadOutcomeFailurePayload for event in history))

    async def test_response_correction_requires_capacity(self) -> None:
        from contextlib import nullcontext
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        from tests.provider_wire_fixture import FixedBusinessFactory
        original_factory = call_rule_factory.lead_call_contract_factory
        def fixed_business_factory(*args, **kwargs):
            original = original_factory(*args, **kwargs)
            return FixedBusinessFactory(original, 'answer.workflow') if original.schema_group_protocol else original
        def malformed(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return json.dumps({'action': {'kind': 'answer', 'result': [], 'used_handles': []}}, separators=(',', ':'))

        cases = (('correctable_without_capacity', malformed, ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE),
            ('action_exhausted', _search_history, ctx_provider.ContextProviderTerminalCode.ACTION_EXHAUSTED))
        for label, response, expected_code in cases:
            with self.subTest(label=label):
                backend = _LeadBackend(test_case=self)
                runtime = StoryRuntime(self.control_workspace, backend)  # type: ignore[arg-type]
                conversation_id = self.conversation(label)
                if label == "action_exhausted":
                    backend.enqueue(malformed, control_plan=())
                    backend.enqueue(response, control_plan=())
                else:
                    backend.enqueue(response, control_plan=selection_plan("answer.workflow"))
                # Fixed-owner unit boundary; the other row exercises ordinary SELECT to GENERATE.
                boundary = (mock.patch.object(call_rule_factory, "lead_call_contract_factory",
                    side_effect=fixed_business_factory) if label == 'action_exhausted' else nullcontext())
                with mock.patch.object(orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY), \
                        _object_positional_patch(orchestrator_module, "COLLABORATION_PHYSICAL_CALL_LIMIT", 2), boundary:
                    result = await runtime.lead_turn(self.session_id, conversation_id,
                        'Do not exceed the remaining capacity.')
                self.assertIs(result.next_action, CollaborationNextAction.RETRY_LEAD_TURN,)
                self.assertEqual(len(backend.calls), 2)
                self.assertEqual(len(backend.providers), 2 if label == "action_exhausted" else 1)
                self.assertIs(call_rule_factory.lead_call_contract_factory, original_factory)
                self.assertEqual(tuple(call.contract.schema_group_phase for call in backend.calls),
                    (None, None) if label == "action_exhausted" else (LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE))
                finalized = [[("rejected", expected_code)]]
                if label != "action_exhausted":
                    finalized.insert(0, [("accepted", None)])
                if label == "action_exhausted":
                    finalized.insert(0, [("rejected", ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE)])
                self.assertEqual([item.calls for item in backend.finalizers], finalized)
                failures = tuple((event.payload for event in self.history(conversation_id) if type(
                    event.payload) is CollaborationLeadOutcomeFailurePayload))
                self.assertEqual(len(failures), 1)

    async def test_no_repair_capacity_preserves_validation_notice_without_authority(self) -> None:
        conversation_id = self.conversation("No repair capacity diagnostics")
        private = "PRIVATE_NO_REPAIR_PROVIDER_VALUE_한🙂"

        def malformed(_call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            outer, inner = offered_fixture_bindings(
                _call, action_type="submit_result", response_type="answer", family=0)
            return indexed_response({"action_type": "submit_result", "task_result": [private]},
                outer_schema_id=outer, inner_schema_id=inner, contract=_call.contract)

        self.backend.enqueue(malformed, control_plan=selection_plan("answer.workflow"))
        with mock.patch.object(orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY), \
                _object_positional_patch(orchestrator_module, "COLLABORATION_PHYSICAL_CALL_LIMIT", 2), \
                mock.patch.object(reply_contract_values, "CONTEXT_INVOCATION_CALL_LIMIT", 2):
            result = await self._lead_turn(conversation_id, 'Reject an invalid result without another provider call.')
        self.assertIs(result.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
        self.assertEqual(len(self.backend.calls), 2)
        self.assertEqual(len(self.backend.providers), 1)
        self.assertEqual(len(result.validation_details), 1)
        self.assertTrue(result.validation_details[0].startswith("Original response"))
        self.assertIn("$.agent_action.task_result", result.validation_details[0])
        self.assertNotIn(private, repr(result.validation_details))

        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        history = reopened.read(self.session_id, conversation_id)
        self.assertEqual(project_collaboration_history(history).physical_calls_spent, 2)
        submitted = _submitted_calls(history)
        self.assertEqual(len(submitted), 2)
        self.assertEqual(submitted[1].validation_details, result.validation_details)
        messages = tuple(event.payload.content for event in history
                         if type(event.payload) is CollaborationMessagePayload)
        self.assertTrue(any("Original response" in message for message in messages))
        self.assertFalse(any(type(event.payload) is CollaborationProposal for event in history))
        self.assertNotIn(private, repr(history))

        from dataclasses import replace
        from story_writing_agents.agent_context.invocation.context_execution import AgentContextService
        from story_writing_agents.agent_context.invocation.provider import context_provider_failure_facts
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        from tests.agent_context.fixtures.execution_fixture import make_group_control as _group_control
        original_factory = call_rule_factory.lead_call_contract_factory
        def grouped_factory(*args, **kwargs):
            return replace(original_factory(*args, **kwargs), schema_group_protocol=True)
        private_group = "PRIVATE_GROUP_REJECTION_한🙂"
        def rejected_select(call, provider):
            packet = json.loads(_group_control("answer.workflow")(call, provider))
            packet["agent_action"]["task_result"]["group_id"] = private_group
            return json.dumps(packet)
        def rejected_generate(call, provider):
            packet = json.loads(_visible_outcome("answer", grouped=True)(call, provider))
            packet["agent_action"]["task_result"]["response_text"] = {"private": private_group}
            return json.dumps(packet)
        original_invoke = AgentContextService.invoke
        failures, invoked_limits = [], []
        async def retain_failure(service, request, provider, **kwargs):
            invoked_limits.append(request.physical_call_limit)
            try:
                return await original_invoke(service, request, provider, **kwargs)
            except BaseException as failure:
                facts = context_provider_failure_facts(failure)
                if facts is not None and facts.group_state is not None:
                    failures.append(failure)
                raise
        for label, responses, expected_calls, history_count, limit in (
                ("select", (rejected_select,), 1, 0, 2),
                ("select-frozen-context", (rejected_select,), 1, 0, 3),
                ("generate", (_group_control("answer.workflow"), rejected_generate), 2, 1, 2)):
            conversation = self.conversation("Grouped exhausted correction " + label)
            start = len(self.backend.calls)
            failures.clear()
            invoked_limits.clear()
            if label == "generate":
                self.backend.enqueue(responses[1], control_plan=selection_plan("answer.workflow"))
            else:
                self.backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, responses[0]),))
            if label == "select-frozen-context":
                self.backend.enqueue()
            with mock.patch.object(call_rule_factory, "lead_call_contract_factory", side_effect=grouped_factory), \
                    mock.patch.object(AgentContextService, "invoke", retain_failure), \
                    mock.patch.object(orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY), \
                    mock.patch.object(orchestrator_module, "COLLABORATION_PHYSICAL_CALL_LIMIT", limit):
                exhausted = await self.runtime.lead_turn(self.session_id, conversation, "Explain bounded group workflow.")

            reports = self.runtime.lead_group_reports(self.session_id, conversation)
            self.assertEqual(len(reports), 1)
            report = reports[0]
            self.assertEqual(report["submitted_calls"], expected_calls, label)
            self.assertEqual(report["observed_repair_calls"], 0, label)
            self.assertFalse(report["result_accepted"], label)
            self.assertNotEqual(report["terminal_code"], "accepted", label)
            self.assertIsNone(report["task_completion"])
            self.assertIsNone(report["objective_completion"])
            terminal_event = next(event for event in self.history(conversation)
                                  if event.event_id == report["terminal_result"]["source_event_id"])
            self.assertEqual(report["terminal_result"]["failure_code"], terminal_event.payload.code.value)
            self.assertEqual(report["rates"]["accepted_results_per_logical_invocation"],
                             {"numerator": 0, "denominator": 1, "fraction": 0.0})
            self.assertTrue(invoked_limits, label)
            self.assertEqual(invoked_limits[0], limit, label)
            self.assertIs(exhausted.next_action, CollaborationNextAction.RETRY_LEAD_TURN, (label, tuple(invoked_limits)))
            self.assertEqual(len(self.backend.calls) - start, expected_calls)
            self.assertTrue(exhausted.validation_details)
            self.assertTrue(exhausted.validation_details[0].startswith("Original"))
            self.assertNotIn(private_group, repr(exhausted.validation_details))
            stopped_states = tuple(context_provider_failure_facts(failure).group_state
                                   for failure in failures)
            self.assertTrue(any(state.workflow.phase is LeadGroupPhase.STOP and
                                len(state.workflow.history) == history_count for state in stopped_states))
            if label == "select-frozen-context":
                self.assertTrue(any(state.workflow.stop_reason == "frozen_contract_budget_exhausted"
                                    for state in stopped_states))
            history = self.history(conversation)
            self.assertEqual(project_collaboration_history(history).physical_calls_spent, expected_calls)
            self.assertFalse(any(type(event.payload) is CollaborationProposal for event in history))
            self.assertTrue(all(value is None for value in (exhausted.proposal, exhausted.recommendation_request,
                exhausted.artifact_application_request, exhausted.story_commit_request)))

    async def test_restart_after_completed_execution_accepts_a_new_lead_turn(self) -> None:
        from tests.recommendation_fixture import task_assessment
        conversation_id = self.conversation("Restart completed")
        proposed = await self.proposal(conversation_id, text=(
                'Please check the story direction.\nSupplied story facts: Mara wants safety and fears exposure. '
                'Review the story direction against those facts and the exact requested references. You may give '
                'bounded story-direction review judgments; preserve supplied facts and do not write files. Execution '
                'requires separate exact confirmation.'
            ), authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))))
        self.backend.enqueue_for(PLOT_ARCHITECT, lead_specialist_outcome())
        self.backend.enqueue_for(LEAD_ORCHESTRATOR, _synthesis_outcome())
        await self._decide(proposed, CollaborationConfirmationDecision.CONFIRM)
        restart_backend = _LeadBackend(test_case=self)
        restart_backend.enqueue(_visible_outcome("answer"), control_plan=selection_plan("answer.workflow"))
        restarted = StoryRuntime(self.control_workspace, restart_backend)  # type: ignore[arg-type]

        result = await restarted.lead_turn(self.session_id, conversation_id,
            'Continue after the completed consultation.')

        self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
        self.assertIsNone(result.state)
        self.assertEqual(len(restart_backend.calls), 2)

    async def test_unstarted_prepared_and_submitted_requests_never_replay(self) -> None:
        for stage in ("unstarted", "prepared"):
            with self.subTest(stage=stage):
                conversation = self.conversation(stage)
                backend = _LeadBackend(bind_failure=RuntimeError("bind failed") if stage == "unstarted" else None, test_case=self)
                runtime = StoryRuntime(self.control_workspace, backend)
                if stage == "unstarted":
                    with self.assertRaisesRegex(RuntimeError, "bind failed"):
                        await runtime.lead_turn(self.session_id, conversation, "Retain the original request.")
                else:
                    backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, BackendProtocolError("failed before submission")),))
                    result = await runtime.lead_turn(self.session_id, conversation, "Retain the original request.")
                    self.assertIs(result.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
                    self.assertEqual(json.loads(result.message), {
                    "code": "provider_failed", "language": None, "state": "rejected", "paths": []})

                    # Non-protocol unexpected errors must NOT leak raw exception text into result.message
                    unredacted_backend = _LeadBackend(test_case=self)
                    unredacted_backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, RuntimeError("/sensitive/file/path.db")),))
                    unredacted_runtime = StoryRuntime(self.control_workspace, unredacted_backend)
                    unredacted_conv = self.conversation("unredacted_check")
                    unredacted_result = await unredacted_runtime.lead_turn(self.session_id, unredacted_conv, "Request with unredacted failure.")
                    self.assertIs(unredacted_result.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
                    self.assertNotIn("/sensitive/file/path.db", unredacted_result.message)
                    self.assertEqual(unredacted_result.message, result.message)
                prefix = self.history(conversation)
                closure = [event.payload for event in prefix if type(event.payload) is CollaborationLeadOutcomeFailurePayload]
                self.assertEqual(len(closure), 1)
                self.assertIs(closure[0].code, CollaborationLeadOutcomeFailureCode.REQUEST_NOT_SUBMITTED
                              if stage == "unstarted" else CollaborationLeadOutcomeFailureCode.PROVIDER_FAILED)
                self.assertEqual(project_collaboration_history(prefix).physical_calls_spent, 0)
                restarted_backend = _LeadBackend(test_case=self)
                restarted_backend.enqueue(_visible_outcome("answer"), control_plan=selection_plan("answer.workflow"))
                restarted = StoryRuntime(self.control_workspace, restarted_backend)
                result = await restarted.lead_turn(self.session_id, conversation, "Explicit new request.")
                self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
                self.assertEqual(len(restarted_backend.calls), 2)
                self.assertEqual(self.history(conversation)[:len(prefix)], prefix)
        case = _task_fixture(self)
        conversation = case.conversation("Unknown discussion submission")
        case.backend.enqueue(_SubmittedFailure(RuntimeError("uncertain discussion"), submission_uncertain=True))
        decision = task.LeadTaskDecision.for_conversation(case.session_id, conversation,
            task.LeadTaskAction.DISCUSS, text='Discuss without writing.')
        with self.assertRaisesRegex(RuntimeError, "^uncertain discussion$"):
            await case.runtime.decide_lead_task(decision)
        prefix = case.history(conversation)
        self.assertEqual(len(_submitted_calls(prefix)), 1)
        restarted = StoryRuntime(case.control_workspace, case.backend)
        view = restarted.inspect_lead_collaboration(case.session_id, conversation)
        self.assertIs(view.next_safe_action, CollaborationNextAction.INSPECT_AND_RESOLVE_OUTCOME)
        with self.assertRaises(ValueError):
            await restarted.decide_lead_task(task.LeadTaskDecision.for_conversation(case.session_id,
                conversation, task.LeadTaskAction.DISCUSS, text='Never replay unknown work.'))
        self.assertEqual(case.history(conversation), prefix)
        self.assertEqual(len(case.backend.calls), 1)

    async def test_unresolved_running_becomes_outcome_unknown_without_provider(self) -> None:
        conversation_id = self.conversation("Running restart")
        batches = contract_batches(conversation_id)
        store = self.runtime.conversation_storage_services.event_store
        for name in ("proposal", "confirmation", "running", "calls"):
            batch = batches[name]
            store.append_batch(replace(batch, events=tuple((replace(event,
                session_id=self.session_id) for event in batch.events))))

        result = await self.runtime.lead_turn(self.session_id, conversation_id, "Never replay running work.",)

        self.assertIs(result.state, CollaborationStepState.OUTCOME_UNKNOWN)
        self.assertIs(result.next_action, CollaborationNextAction.INSPECT_AND_RESOLVE_OUTCOME,)
        self.assertEqual(self.backend.calls, [])
        self.assertIs(project_collaboration_history(self.history(conversation_id)).current_state,
            CollaborationStepState.OUTCOME_UNKNOWN)

        prefix = self.history(conversation_id)
        inspected = self.runtime.inspect_lead_collaboration(self.session_id, conversation_id)
        self.assertIs(inspected.current_state, CollaborationStepState.OUTCOME_UNKNOWN)
        for action in (task.LeadTaskAction.DISCUSS, task.LeadTaskAction.NEW_TASK):
            decision = task.LeadTaskDecision.for_conversation(self.session_id, conversation_id, action,
                                                              text="Do not replay uncertain work.")
            with self.assertRaises(ValueError): await self.runtime.decide_lead_task(decision)
        self.assertEqual(self.history(conversation_id), prefix)
        self.assertEqual(self.backend.calls, [])

        other_owner = self.conversation("Exploration cannot replay another owner")
        with self.assertRaisesRegex(BackendProtocolError, conversation_id):
            await self.runtime.lead_turn(self.session_id, other_owner, "Explore uncertain work.",
                                         interaction_mode=exploration.LeadInteractionMode.EXPLORATION)
        self.assertEqual(self.history(other_owner), ())
        self.assertEqual(self.backend.calls, [])

    def test_capability_is_private_nonserializable_and_single_use(self) -> None:
        capability = confirmed_execution._ConfirmedStepCapability(session_id='session', conversation_id='conversation',
            step_id='step', proposal_id='proposal', proposal_revision=1, proposal_digest='sha256:' + '1' * 64,
            basis_digest='sha256:' + '2' * 64, tail_event_id='tail', tail_sequence=1)
        self.assertNotIn("1" * 64, repr(capability))
        with self.assertRaises(TypeError): pickle.dumps(capability)
        capability.consume()
        with self.assertRaises(BackendProtocolError): capability.consume()
        self.assertFalse(hasattr(RuntimeSession, "execution_capability"))
        self.assertFalse(hasattr(StoryRuntime, "execution_capability"))


class LeadSubmittedFailureRecoveryTests(LeadOrchestrationTestCase):
    def setUp(self) -> None:
        self._set_up_workspace()
        self._set_up_fake_provider_boundary()

    async def _assert_submitted_failure_never_replays(self, label, corrective, failure_factory):
        def malformed(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return _bound_rejection_envelope(call, [])
        with self.subTest(corrective=corrective, failure=label):
            backend = _LeadBackend(persist_context_threads=True, test_case=self)
            runtime = StoryRuntime(self.control_workspace, backend)
            self.runtime = runtime
            conversation = self.conversation(f"{corrective}-{label}")
            original = f"Retain original {corrective}-{label} request."
            if corrective:
                backend.enqueue(malformed, control_plan=selection_plan("answer.workflow"))
                backend.enqueue(failure_factory(), control_plan=())
            else:
                backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, failure_factory()),))
            if label == "cancelled":
                with self.assertRaises(asyncio.CancelledError):
                    await runtime.lead_turn(self.session_id, conversation, original)
            else:
                result = await runtime.lead_turn(self.session_id, conversation, original)
                self.assertIsNone(result.state)
                self.assertIs(result.next_action, CollaborationNextAction.RETRY_LEAD_TURN)
            prefix = self.history(conversation)
            submitted = list(_submitted_calls(prefix))
            closure = [event.payload for event in prefix
                       if type(event.payload) is CollaborationLeadOutcomeFailurePayload]
            self.assertEqual(len(backend.calls), 3 if corrective else 1)
            self.assertEqual(len(submitted), len(backend.calls))
            self.assertEqual(len(closure), 1)
            self.assertEqual(closure[0].call_id, submitted[-1].call_id)
            self.assertEqual(closure[0].invocation_id, submitted[-1].invocation_id)
            traces = tuple(event for event in prefix
                           if event.kind is CollaborationEventKind.LEAD_GROUP_TRACE)
            terminal_event = next(event for event in prefix
                if type(event.payload) is CollaborationLeadOutcomeFailurePayload)
            self.assertEqual(len(traces), 1)
            self.assertEqual((traces[0].batch_id, traces[0].turn_id, traces[0].step_id),
                             (terminal_event.batch_id, terminal_event.turn_id, terminal_event.step_id))
            reports = runtime.lead_group_reports(self.session_id, conversation)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]["invocation_id"], closure[0].invocation_id)
            self.assertEqual(reports[0]["trace"], traces[0].payload.trace.as_object())
            self.assertFalse(reports[0]["result_accepted"])
            self.assertEqual(reports[0]["submitted_calls"], len(submitted))
            self.assertEqual(reports[0]["submission_coverage"]["known_submitted_call_ids"],
                             [item.call_id for item in submitted])
            self.assertIs(closure[0].code, { "cancelled": CollaborationLeadOutcomeFailureCode.CANCELLED,
                "timed_out": CollaborationLeadOutcomeFailureCode.PROVIDER_TIMED_OUT,
            }.get(label, CollaborationLeadOutcomeFailureCode.PROVIDER_FAILED))
            if corrective:
                self.assertEqual(backend.finalizers[0].calls, [("accepted", None)])
                self.assertEqual(backend.finalizers[1].calls, [
                    ("rejected", ctx_provider.ContextProviderTerminalCode.MALFORMED_STRUCTURED_RESPONSE)])
                self.assertEqual(backend.tainted_thread_ids, ["thread-lead-1"])
            restarted_backend = _LeadBackend(test_case=self)
            restarted_backend.enqueue(_visible_outcome("answer"), control_plan=selection_plan("answer.workflow"))
            restarted = StoryRuntime(self.control_workspace, restarted_backend)
            result = await restarted.lead_turn(self.session_id, conversation, "Explicit retry after failure.")
            self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
            self.assertEqual(len(restarted_backend.calls), 2)
            self.assertEqual(self.history(conversation)[:len(prefix)], prefix)
            self.assertEqual(sum(type(event.payload) is CollaborationMessagePayload
                                 and event.payload.content == original for event in self.history(conversation)), 1)

    async def test_submitted_missing_before_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('missing', False,
            lambda: _SubmittedFailure(EOFError('missing response')))

    async def test_submitted_cancelled_before_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('cancelled', False,
            lambda: _SubmittedFailure(asyncio.CancelledError()))

    async def test_submitted_timed_out_before_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('timed_out', False,
            lambda: _SubmittedFailure(TimeoutError('provider timed out'), timed_out=True))

    async def test_submitted_crashed_before_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('crashed', False,
            lambda: _SubmittedFailure(ConnectionError('provider crashed')))

    async def test_submitted_submission_uncertain_before_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('submission_uncertain', False,
            lambda: _SubmittedFailure(RuntimeError('submission uncertain'), submission_uncertain=True))

    async def test_submitted_missing_during_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('missing', True,
            lambda: _SubmittedFailure(EOFError('missing response')))

    async def test_submitted_cancelled_during_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('cancelled', True,
            lambda: _SubmittedFailure(asyncio.CancelledError()))

    async def test_submitted_timed_out_during_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('timed_out', True,
            lambda: _SubmittedFailure(TimeoutError('provider timed out'), timed_out=True))

    async def test_submitted_crashed_during_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('crashed', True,
            lambda: _SubmittedFailure(ConnectionError('provider crashed')))

    async def test_submitted_submission_uncertain_during_correction_never_replays(self) -> None:
        await self._assert_submitted_failure_never_replays('submission_uncertain', True,
            lambda: _SubmittedFailure(RuntimeError('submission uncertain'), submission_uncertain=True))


if __name__ == "__main__":
    unittest.main()
