"""Lead front outcomes and proposal behavior."""

from __future__ import annotations

import unittest
from tests.provider_wire_fixture import lead_fixture_response
from tests.provider_wire_fixture import assert_phase_guide, selection_plan
from tests.provider_wire_fixture import fixture_schema_node, indexed_response, lead_fixture_result, offered_fixture_bindings, finite_fixture_selection
from tests.provider_wire_fixture import lead_fixture_bound_scope
import hashlib
from story_writing_agents import core_document_readiness as core_readiness
from tests.collaboration.editorial_fixture import editorial
import copy
import json
from story_writing_agents.lead_schema_groups import LeadGroupPhase
import story_writing_agents.lead_task_transitions as task
from story_writing_agents import provider_response_mapping as wire
from story_writing_agents.conversations import CollaborationConfirmationPayload
from dataclasses import replace, asdict
from unittest import mock
from story_writing_agents import ReplyTraceOrigin, StoryRuntime
from story_writing_agents.lead_preparation import call_rule_factory
from story_writing_agents.agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT, behavior_policy_files
from story_writing_agents.conversations import (
    CollaborationAssignmentDispatchPayload,
    CollaborationInputKind,
    CollaborationInvocationKind,
    CollaborationLeadJudgmentPayload,
    CollaborationLeadOutcomeFailureCode,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationMessagePayload,
    CollaborationNextAction,
    CollaborationProposal,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    CollaborationSideEffect,
    LeadOutcomeKind,
    LeadOutcomeScope,
    project_collaboration_history,
)
from story_writing_agents.conversation_storage import compose_filesystem_conversation_storage
from story_writing_agents.structured_output_validation import diagnose_json_text
from story_writing_agents import lead_exploration as exploration
from tests.provider_wire_fixture import (
    result as wire_result,
    assert_guidance,
)
from story_writing_agents.agent_context.invocation import provider as ctx_provider
from tests.lead_fixtures.runtime_setup import (
    LeadOrchestrationTestCase,
)
from tests.lead_preparation.test_ordinary_turn_outcomes import OrdinaryLeadTurnOutcomeCases
from tests.lead_fixtures.preparation_data import (
    LEAD_FIXTURE_READINESS_DOCUMENTS,
    READINESS_USER as _READINESS_USER,
    answer_from_history as _answer_from_history,
    compact_scope as _compact_scope,
    current_exploration_outcome as _current_exploration_outcome,
    event_payloads as _event_payloads,
    exploration_outcome as _exploration_outcome,
    live_material as _live_material,
    proposal_outcome as _proposal_outcome,
    read_history_hit as _read_history_hit,
    search_history as _search_history,
    submitted_calls as _submitted_calls,
    visible_outcome as _visible_outcome,
    whole_book_assessment as _whole_book_assessment,
    lead_fixture_authoring_scope,
)
from tests.lead_fixtures.provider_responses import (
    LeadContextProvider as _LeadContextProvider,
    Response as _Response,
    workflow_material as _workflow_material,
)
from tests.lead.orchestration_fixture import _REVIEW_USER_INPUT


class LeadOutcomeAndProposalTests(LeadOrchestrationTestCase):
    test_all_five_outcomes_have_exact_visible_next_actions = (
        OrdinaryLeadTurnOutcomeCases.test_all_five_outcomes_have_exact_visible_next_actions
    )
    async def test_direct_search_read_answer_uses_bounded_history_without_proposal(self) -> None:
        self.backend.context_threads = {}
        conversation_id = self.conversation("Searchable lead history")
        self.backend.enqueue(_visible_outcome("answer", "A prior lead response"), control_plan=selection_plan("answer.workflow"))
        await self.runtime.lead_turn(self.session_id, conversation_id, "Create one prior visible answer.",)
        session_definition = self.backend.definitions[-1]
        control_policy = self.control_workspace.path(behavior_policy_files(LEAD_ORCHESTRATOR)[-1])
        legacy_build = self.runtime.prompts.build_contextual_definition
        def poisoned_legacy_build(*args, **kwargs):
            control_policy.write_bytes(control_policy.read_bytes() + b"\nCONTROL_ROOT_INJECTION\n")
            return legacy_build(*args, **kwargs)
        first_call_count = len(self.backend.calls)
        book_user = _READINESS_USER
        document_texts = LEAD_FIXTURE_READINESS_DOCUMENTS
        for path, content in document_texts:
            self.workspace.path(path).write_text(content, encoding="utf-8")
        offered_inputs = []
        def search_with_offered_inputs(call, provider, **search_options):
            offered_inputs[:] = provider.callback_payload(call)["task_input"]["available_input_sources"]
            return _search_history(call, provider, **search_options)
        def assessed_book(call, provider):
            return _whole_book_assessment(call, _answer_from_history(call, provider, message_only=True),
                                          offered_inputs=offered_inputs)
        self.backend.enqueue(search_with_offered_inputs, _read_history_hit, assessed_book, control_plan=selection_plan("readiness.core_documents", before_script_response=2))

        with mock.patch.object(self.runtime.prompts, "build_contextual_definition", side_effect=poisoned_legacy_build):
            result = await self._lead_turn(conversation_id,
                book_user + ' ' + ' '.join(('${' + path + '}' for path, _ in document_texts)))

        calls = self.backend.calls[first_call_count:]
        self.assertEqual(self.backend.definitions[-1], session_definition)
        self.assertNotIn(b"CONTROL_ROOT_INJECTION", self.backend.definitions[-1].system_prompt_file.content)
        self.assertIsNone(calls[0].expected_thread_id)
        self.assertIsNotNone(calls[1].expected_thread_id)
        self.assertNotEqual(calls[1].expected_thread_id,
                            self.backend.calls[first_call_count - 1].expected_thread_id)
        self.assertEqual({call.expected_thread_id for call in calls[1:]}, {calls[1].expected_thread_id})
        self.assertEqual(tuple(call.payload["response_contract"]["schema_selection"]["context_delivery"]["mode"]
                               for call in calls), ("bootstrap",) * 4)
        self.assertTrue(all(call.context_witness is None and call.context_anchor is None for call in calls))
        self.assertEqual(len(calls), 4)
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        self.assertEqual(tuple(item.contract.schema_group_phase for item in calls),
            (LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE))
        from story_writing_agents.agent_context.invocation.provider import BoundContextProviderCallRequest
        for physical in calls:
            self.assertIs(type(physical), BoundContextProviderCallRequest)
            current = physical.contract
            current.require_current_offer(current.offers)
            current.require_projection(physical.schema)
            self.assertEqual(current.offers.call_id, physical.call_id)
            self.assertEqual(current.action_index.policy.physical_call_id, physical.call_id)
            self.assertEqual(current.semantic_index.policy.physical_call_id, physical.call_id)
            current_inputs = dict(current.semantic_index.policy.choices)['input_ids']
            for fact in current.offers.completed_read_facts + current.offers.delivery_read_facts:
                self.assertIn(fact.evidence_id, current_inputs)
        preflight = calls[0].contract.offers.completed_read_facts
        self.assertEqual(
            tuple((fact.source_kind.value, fact.artifact_locator, fact.whole_source) for fact in preflight),
            tuple(('writing_artifact', path, True) for path, _ in document_texts))
        self.assertFalse(calls[0].contract.offers.delivery_read_facts)
        self.assertTrue(calls[1].contract.offers.issued_handle_aliases)
        self.assertEqual(calls[1].contract.offers.completed_read_facts, preflight)
        self.assertTrue(calls[2].contract.offers.delivery_read_facts)
        self.assertFalse(calls[3].contract.offers.delivery_read_facts)
        self.assertEqual(calls[3].contract.offers.completed_read_facts,
            preflight + calls[2].contract.offers.delivery_read_facts)
        read_bound = calls[3].contract
        read_choices = dict(read_bound.semantic_index.policy.choices)
        original_candidates = dict(calls[0].contract.semantic_index.policy.choices)['review_candidate_ids']
        fixed_read_owner = replace(read_bound.factory, constraints=replace(
            read_bound.factory.constraints, input_ids=read_choices['input_ids'],
            required_input_ids=read_choices['required_input_ids'], review_candidate_ids=original_candidates))
        fixed_read = fixed_read_owner.for_offer(read_bound.offers, request_basis=read_bound.request_basis)
        fixed_read_choices = dict(fixed_read.semantic_index.policy.choices)
        self.assertEqual(read_choices['review_candidate_ids'], read_choices['input_ids'])
        self.assertEqual(fixed_read_choices['review_candidate_ids'], original_candidates)
        self.assertEqual(fixed_read_choices['review_candidate_binding'], ('bound',))
        self.assertEqual(fixed_read_choices['input_ids'], read_choices['input_ids'])
        self.assertEqual(fixed_read_choices['required_input_ids'],
                         read_choices['required_input_ids'])
        self.assertEqual(fixed_read.offers, read_bound.offers)
        self.assertEqual(fixed_read.offers.delivery_read_facts,
                         read_bound.offers.delivery_read_facts)
        delivered = tuple(row['evidence_id'] for row in self.backend.callback_payload(calls[2])['context_observation']['read_results'])
        self.assertEqual(tuple(fact.evidence_id for fact in calls[2].contract.offers.delivery_read_facts), delivered)
        current_frame = json.loads(assessed_book(calls[3], self.backend.providers[-1]))
        earlier = {outer for outer, _ in calls[0].contract.outer_inner_schema_ids}
        current_ids = {outer for outer, _ in calls[3].contract.outer_inner_schema_ids}
        stale_ids = earlier - current_ids
        self.assertTrue(stale_ids)
        for stale_id in stale_ids:
            wrong_binding = copy.deepcopy(current_frame)
            wrong_binding['agent_action']['schema_id'] = stale_id
            with self.assertRaises(ValueError):
                calls[3].contract.decode_response(json.dumps(wrong_binding))
        self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
        self.assertIsNone(result.proposal)
        self.assertIsNone(result.confirmation_request_id)
        self.assertEqual(
            tuple(call.payload["response_contract"]["allowed_action_types"] for call in calls),
            (["search_context", "submit_result"], ["search_context", "read_context", "submit_result"], ["search_context", "read_context", "submit_result"], ["search_context", "read_context", "submit_result"]),
        )
        self.assertIn("A prior lead response",
                      json.dumps(dict(calls[0].payload), ensure_ascii=False),)
        self.assertIn("a prior lead response",
                      json.dumps(dict(calls[1].payload), ensure_ascii=False).lower(),)
        self.assertEqual(project_collaboration_history(self.history(conversation_id)).physical_calls_spent, 4,)
        self.assertEqual(len(_submitted_calls(self.history(conversation_id))), 6,)
        basis = _event_payloads(
            self.history(conversation_id), CollaborationLeadJudgmentPayload)[-1].core_document_readiness
        self.assertIsNotNone(basis, result)
        self.assertEqual(core_readiness.project_readiness(basis, basis.sources).complete_documents,
                         tuple(path for path, _ in document_texts))
        self.assertEqual(core_readiness.basis_from_dict(core_readiness.basis_to_dict(basis)), basis)
        self.assertIsNone(_event_payloads(self.history(conversation_id), CollaborationLeadJudgmentPayload)[-1].authoring_scope)
        self.assertEqual(len(self.backend.reference_contexts[-1]), 4)
        for path, content in document_texts:
            read = next(source for source in basis.sources if source.document_path == path)
            self.assertEqual((read.kind.value, read.whole_document, read.utf8_bytes),
                             ("read", True, len(content.encode("utf-8"))))
            self.assertEqual(read.content_digest, "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest())
            self.assertEqual(self.workspace.path(path).read_text(encoding="utf-8"), content)
        user = next(source for source in basis.sources if source.source_id == "user_input")
        self.assertGreater(user.utf8_bytes, 0)
        from story_writing_agents.agent_context.sources.session_history import SessionHistorySourceAdapter
        from story_writing_agents.conversation_storage import (
            ConversationStorageBackend, ConversationStorageCapability, WorkspaceConversationStorageMutationCoordinator)
        from story_writing_agents.conversation_storage.migration import (
            ConversationStorageTransferOutcome, transfer_conversation_storage)
        from story_writing_agents.conversation_storage.sqlite import (
            compose_sqlite_conversation_storage, provision_sqlite_conversation_storage)
        from story_writing_agents.conversation_storage.archive import (
            deserialize_conversation_archive, serialize_conversation_archive)
        from tests.conversation_archive_fixture import archive_conversation, archive_from_conversations

        stored = self.history(conversation_id)
        archive = archive_from_conversations(archive_conversation(
            session_id=self.session_id, conversation_id=conversation_id, events=stored))
        wire = serialize_conversation_archive(archive)
        self.assertEqual(serialize_conversation_archive(deserialize_conversation_archive(wire)), wire)
        services = self.runtime.conversation_storage_services
        services.catalog.rename(self.session_id, conversation_id, "Renamed whole-book assessment")
        services.catalog.archive(self.session_id, conversation_id)
        snapshot = SessionHistorySourceAdapter(services.catalog, services.event_store, self.session_id).capture()
        self.assertEqual(tuple(record.payload.core_document_readiness for record in snapshot.readiness_heads()), (basis,))
        coordinator = WorkspaceConversationStorageMutationCoordinator(self.control_workspace)
        with coordinator.borrow(timeout_seconds=2.0) as lease:
            provisioned = provision_sqlite_conversation_storage(self.control_workspace, lease=lease)
            self.assertIs(provisioned.capability, ConversationStorageCapability.READY)
        transferred = transfer_conversation_storage(self.control_workspace,
            source_backend=ConversationStorageBackend.FILESYSTEM, destination_backend=ConversationStorageBackend.SQLITE)
        self.assertIs(transferred.outcome, ConversationStorageTransferOutcome.COMPLETED)
        sqlite = compose_sqlite_conversation_storage(self.control_workspace)
        self.assertEqual(sqlite.event_store.read(self.session_id, conversation_id), stored)
        restarted = StoryRuntime(self.control_workspace, self.backend)
        services = restarted.conversation_storage_services
        replay = SessionHistorySourceAdapter(services.catalog, services.event_store, self.session_id).capture()
        self.assertEqual(tuple(record.payload.core_document_readiness for record in replay.readiness_heads()), (basis,))
        self.assertEqual(services.event_store.read(self.session_id, conversation_id), stored)
        self.assertIn("conversation/", user.source_identity)
        character = next(source for source in basis.sources
                         if source.document_path == "core_documents/character_sheets.md")
        changed_sources = tuple( replace(source,
            revision_digest="sha256:" + "0" * 64) if source == character else source for source in basis.sources)
        changed = core_readiness.project_readiness(basis, changed_sources)
        self.assertIsNone( core_readiness.require_readiness(core_readiness.AuthoringTarget.NARRATIVE_RULES, changed))
        self.assertEqual(core_readiness.require_readiness(core_readiness.AuthoringTarget.MANUSCRIPT,
            changed).required_documents, (character.document_path,))
        rows = basis.assessment.document_judgments
        partial_parts = replace(basis, assessment=replace(basis.assessment, document_judgments=tuple(
            replace(row, covered_whole_book_unit_ids=("departure", "crossing"))
            if row.document_path.endswith("part_outlines.md") else row for row in rows)))
        self.assertNotIn("core_documents/part_outlines.md",
                         core_readiness.project_readiness(partial_parts, basis.sources).complete_documents)
        unresolved_secret = replace(rows[0].intentional_reader_secrets[0], author_fact_coverage="delegated",
                                    author_fact_source_ids=("user_input",))
        unresolved = replace(basis, assessment=replace(basis.assessment, document_judgments=(
            replace(rows[0], intentional_reader_secrets=(unresolved_secret,)), *rows[1:])))
        self.assertNotIn("core_documents/global_outline.md",
                         core_readiness.project_readiness(unresolved, basis.sources).complete_documents)
        choice = core_readiness.AuthorDecision("reveal_choice", "Additional reveal authorization", "missing",
                                               ("crossing",), (), "No decision supplied for this negative fixture.")
        blocked_finding = replace(rows[0].criteria_findings[0], depends_on_author_decision_ids=(choice.author_decision_id,))
        contradiction = replace(basis.assessment, book_basis=replace(basis.assessment.book_basis,
            author_decisions=(choice, )), document_judgments=(replace(rows[0], criteria_findings=(blocked_finding,
            *rows[0].criteria_findings[1:]), remaining_author_decision_ids=()), *rows[1:]))
        with self.assertRaisesRegex(ValueError, "satisfied criterion cannot depend on an unresolved author decision"):
            core_readiness.qualify_assessment(contradiction, basis.sources, basis.request_digest)
        self.workspace.path(character.document_path).write_text("Changed current character document.\n", encoding="utf-8")
        current = restarted.inspect_core_document_readiness(self.session_id)
        self.assertIn("core_documents/narrative_rules.md", current.complete_documents)
        self.assertNotIn(character.document_path, current.complete_documents)
        self.assertIsInstance(core_readiness.require_readiness(core_readiness.AuthoringTarget.MANUSCRIPT, current),
                              core_readiness.CoreDocumentReadinessNeeded)
        from story_writing_agents import editorial_state as editorial
        self.workspace.path(character.document_path).write_text(dict(LEAD_FIXTURE_READINESS_DOCUMENTS)[character.document_path],
                                                                 encoding="utf-8")
        plan_owner = services.catalog.create(self.session_id, "USER-selected character plan").conversation_id
        plan_text = "Nora is a determined courier who returns the letter."
        selection = await restarted.record_editorial_decision(self.session_id, plan_owner,
            editorial.EditorialRecordRequest.directive(editorial.EditorialRecordDraft(
                editorial.EditorialRecordKind.DIRECTION, plan_text, "Explicit USER character choice.",
                scope=editorial.EditorialScope.whole(character.document_path)),
                transition_reason="USER selects this exact character direction.", request_id="select_courier_plan"))
        self.assertIs(selection.record.approval_state, editorial.EditorialApprovalState.SELECTED)

        def assess_selected_plan(call, provider):
            receipt = provider.callback_payload(call)["context_observation"]["read_results"][0]["evidence_id"]
            choice = core_readiness.AuthorDecision( "courier_plan", plan_text, "supplied", ("departure",),
                (receipt,), "Actual READ of the USER-selected character plan.")
            def with_selected_plan(value):
                rows = tuple(replace(row, criteria_findings=( replace(row.criteria_findings[0],
                            source_ids=(*row.criteria_findings[0].source_ids, receipt),
                            depends_on_author_decision_ids=(choice.author_decision_id,)),
                    *row.criteria_findings[1:])) if row.document_path == character.document_path
                    else row for row in value.document_judgments)
                return replace(value,
                    book_basis=replace(value.book_basis, author_decisions=(choice,)),
                    document_judgments=rows)
            answer = json.loads(_whole_book_assessment( call, _answer_from_history(call, provider, message_only=True),
                offered_inputs=offered_inputs, logical_transform=with_selected_plan))
            result = answer['agent_action']['task_result']
            result['response_text'] = ( 'Readiness includes the acquired USER-selected'
                ' character plan.')
            return json.dumps(answer)

        assessment_owner = services.catalog.create(self.session_id, "Read selected character plan").conversation_id
        physical_before, references_before = len(self.backend.calls), len(self.backend.reference_calls)
        self.backend.enqueue(lambda call, provider: search_with_offered_inputs(call, provider, text=plan_text),
                             _read_history_hit, assess_selected_plan, control_plan=selection_plan("readiness.core_documents", before_script_response=2))
        planned = await restarted.lead_turn(self.session_id, assessment_owner,
            _READINESS_USER + " " + " ".join("${" + path + "}" for path, _ in LEAD_FIXTURE_READINESS_DOCUMENTS))
        self.assertIs(planned.kind, LeadOutcomeKind.ANSWER)
        self.assertIsNone(planned.proposal)
        self.assertEqual((len(self.backend.calls) - physical_before,
                          len(self.backend.reference_calls) - references_before), (4, 1))
        captured_event = next(event for event in services.event_store.read(self.session_id, assessment_owner)
                              if getattr(event.payload, "core_document_readiness", None) is not None)
        captured = captured_event.payload.core_document_readiness
        selected_ref = captured.assessment.book_basis.author_decisions[0].source_ids[0]
        selected_source = next(source for source in captured.sources if source.source_id == selected_ref)
        receipt = next(value for value in captured_event.payload.evidence.receipts if value.evidence_id == selected_ref)
        self.assertEqual(receipt.locator, "conversation/" + plan_owner)
        self.assertEqual((selected_source.kind.value, selected_source.source_identity),
                         ("read", receipt.operation_id + "/" + receipt.result_correlation_id + "/" + receipt.evidence_id))
        original_plan = next(event for event in services.event_store.read(self.session_id, plan_owner)
            if getattr(event.payload, "record", None) is not None and event.payload.record.ref == selection.record_ref)
        self.assertLessEqual(receipt.boundary_start, original_plan.sequence)
        self.assertGreaterEqual(receipt.boundary_end, original_plan.sequence)
        selected_ready = restarted.inspect_core_document_readiness(self.session_id)
        self.assertEqual(selected_ready.complete_documents, tuple(path for path, _ in LEAD_FIXTURE_READINESS_DOCUMENTS))
        await restarted.record_editorial_decision(self.session_id, plan_owner,
            editorial.EditorialRecordRequest.revise(selection.record_ref, editorial.EditorialRecordDraft(
                editorial.EditorialRecordKind.DIRECTION, "Nora chooses caution rather than boldness.",
                "Explicit new USER character choice.", scope=editorial.EditorialScope.whole(character.document_path)),
                transition_reason="USER supersedes the prior character selection.",
                approval=editorial.EditorialApprovalState.SELECTED, request_id="supersede_courier_plan"))
        superseded = restarted.inspect_core_document_readiness(self.session_id)
        self.assertEqual(superseded.complete_documents, tuple(path for path, _ in LEAD_FIXTURE_READINESS_DOCUMENTS
                                                              if path != character.document_path))
        self.assertIsInstance(core_readiness.require_readiness(core_readiness.AuthoringTarget.MANUSCRIPT, superseded),
                              core_readiness.CoreDocumentReadinessNeeded)


    async def test_strict_provider_outcomes_reject_unknown_private_mixed_and_duplicate(self,
    ) -> None:
        def duplicate(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            scope = json.dumps(_compact_scope(lead_fixture_authoring_scope(call)))
            return ( '{"action":{"kind":"answer","result":' + '{"kind":"answer","kind":"question",'
                '"message":"Visible.","authoring_scope":' + scope
                + '}' + ',"used_handles":[]}}'
            )

        invalid_values: tuple[object, ...] = ({'kind': 'unknown', 'message': 'Visible.'}, {
            'kind': 'answer', 'message': 'Visible.', 'private_reasoning': 'PRIVATE'}, {
            'kind': 'answer', 'message': 'Visible.', 'proposal': {'assignments': []}}, ['answer','Visible.'])
        def invalid_response(value: object) -> _Response:
            def respond(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
                result = value
                if type(result) is dict:
                    result = {** result, "authoring_scope": _compact_scope(lead_fixture_authoring_scope(call)),}
                return json.dumps({"action": {"kind": "answer", "result": result, "used_handles": [],}})
            return respond

        scripts: tuple[_Response, ...] = tuple(invalid_response(value) for value in invalid_values) + (duplicate,)
        for index, script in enumerate(scripts):
            with self.subTest(index=index):
                conversation_id = self.conversation(f"Invalid {index}")
                self.backend.enqueue(script, control_plan=selection_plan("answer.workflow"))
                self.backend.enqueue(script, control_plan=())
                result = await self.runtime.lead_turn(self.session_id, conversation_id,
                    'Reject a noncanonical outcome.')
                self.assertIsNone(result.state)
                self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD, result.message,)
                self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
                notice = json.loads(result.message)
                self.assertEqual(notice["code"], "LEAD_CONTRACT_REJECTED")
                self.assertEqual(notice["state"], result.state)
                self.assertEqual(notice["language"], "KO")
                self.assertNotIn("task_revisions", notice)
                self.assertNotIn("PRIVATE", result.message)
                history = self.history(conversation_id)
                self.assertFalse(any(type(event.payload) is CollaborationProposal for event in history))
                failures = _event_payloads(history, CollaborationLeadOutcomeFailurePayload)
                self.assertEqual(len(failures), 1)
                self.assertIs(failures[0].code, CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,)
                visible = tuple( event.payload for event in history if (
                    type(event.payload) is CollaborationMessagePayload and event.sender.agent_id == LEAD_ORCHESTRATOR))
                self.assertEqual(len(visible), 1)
                self.assertEqual(visible[0].content, result.message)

    async def test_kind_bearing_lead_result_reports_common_anyof_issues(self) -> None:
        conversation_id = self.conversation("Lead result schema diagnostics")
        self.backend.enqueue(_visible_outcome("answer", grouped=True), control_plan=selection_plan("answer.workflow"))
        await self._lead_turn(conversation_id, 'Explain the collaboration workflow.')
        result_schema = self.backend.calls[-1].contract.semantic_index.schema_value()
        result_schema["anyOf"] = [
            fixture_schema_node(result_schema, row) for row in result_schema["anyOf"]]
        self.assertTrue(all("response_type" in variant["required"] and "kind" not in variant["properties"]
                            for variant in result_schema["anyOf"]))
        call = self.backend.calls[-1]
        selected = json.loads(_visible_outcome("answer")(call, self.backend))['agent_action']['task_result']
        self.assertEqual(diagnose_json_text(json.dumps(selected), result_schema), ())
        selected.update(response_type='unknown_kind', response_text=7)
        issues = diagnose_json_text(json.dumps(selected), result_schema)
        # schema_id selects one owner; findings follow its canonical property order.
        self.assertEqual(issues, ("$.response_text: expected string, got integer",
            '$.response_type: expected one of ["answer"] (string), got string',))

    async def test_non_string_lead_kind_reports_exact_type_and_common_issues(self) -> None:
        conversation_id = self.conversation("Non-string Lead result discriminator")
        self.backend.enqueue(_visible_outcome("answer", grouped=True), control_plan=selection_plan("answer.workflow"))
        await self.runtime.lead_turn(self.session_id, conversation_id, 'Explain the collaboration workflow.')
        result_schema = self.backend.calls[-1].contract.semantic_index.schema_value()
        result_schema["anyOf"] = [
            fixture_schema_node(result_schema, row) for row in result_schema["anyOf"]]
        secret = "PRIVATE_NON_STRING_LEAD_KIND_한🙂"
        call = self.backend.calls[-1]
        selected = json.loads(_visible_outcome("answer")(call, self.backend))['agent_action']['task_result']
        self.assertEqual(diagnose_json_text(json.dumps(selected), result_schema), ())
        selected.update(response_type={'private': secret}, response_text=7)
        issues = diagnose_json_text(json.dumps(selected), result_schema)
        self.assertEqual(issues, ("$.response_text: expected string, got integer",
            '$.response_type: expected string, got object',))
        self.assertNotIn(secret, repr(issues))
        self.assertNotIn("private", repr(issues))

    async def test_front_schema_rejection_is_repaired_once(self) -> None:
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        from tests.agent_context.invocation.execution_fixture import make_group_control as _group_control
        def select(group):
            return ((0, LeadGroupPhase.SELECT, _group_control(group)),)
        conversation_id = self.conversation("Repair schema")

        def missing_message(call: ctx_provider.ContextProviderCallRequest, _provider: object) -> str:
            return json.dumps({'action': {'kind': 'answer', 'result': {'kind': 'answer',
                'authoring_scope': _compact_scope(lead_fixture_authoring_scope(call))}, 'used_handles': []}})

        self.backend.enqueue(missing_message, control_plan=select("answer.workflow"))
        self.backend.enqueue(_visible_outcome("answer", "Repaired visible answer.", grouped=True), control_plan=())
        result = await self._lead_turn(conversation_id, 'Explain the collaboration workflow.')
        self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
        self.assertEqual(result.message, "Repaired visible answer.")
        self.assertIs(result.trace.origin, ReplyTraceOrigin.RECOVERED)
        self.assertEqual(result.trace.action, "answer")
        self.assertEqual(result.trace.recovered_fields, ("structured_reply",))
        reopened = compose_filesystem_conversation_storage(self.control_workspace).event_store
        persisted = next((event.payload for event in reopened.read(self.session_id,
            conversation_id) if type(event.payload) is CollaborationLeadJudgmentPayload))
        self.assertEqual(persisted.trace, result.trace)
        self.assertEqual(len(self.backend.calls), 3)
        self.assertEqual(result.public_responses[0].response.call_id, self.backend.calls[2].call_id)
        self.assertEqual(result.public_responses[0].response.repair_of_call_id, self.backend.calls[1].call_id)
        for call in self.backend.calls: assert_guidance(self, dict(call.payload), dict(call.schema))
        repair = _workflow_material(self.backend.callback_payload(self.backend.calls[-1]))
        self.assertIn("response_correction", repair)
        exploration_conversation = self.conversation("Repair provisional exploration")
        def invalid_exploration(call, provider):
            invalid = json.loads(_current_exploration_outcome()(call, provider))
            invalid["agent_action"]["task_result"]["response_details"]["ideas"] = "not an array"
            return json.dumps(invalid)
        self.backend.enqueue(invalid_exploration)
        self.backend.enqueue(_current_exploration_outcome("Repaired provisional idea."))
        explored = await self.runtime.lead_turn(self.session_id, exploration_conversation, "Explore possibilities.", interaction_mode=exploration.LeadInteractionMode.EXPLORATION)
        self.assertIs(explored.kind, LeadOutcomeKind.EXPLORATION)
        self.assertIsNone(explored.trace)
        self.assertEqual(explored.exploration.ideas[0].material_text, "Repaired provisional idea.")
        calls = _submitted_calls(self.history(exploration_conversation))
        self.assertEqual(len(calls), 2)
        self.assertTrue(explored.validation_details)
        diagnostics = tuple(part for event in self.history(exploration_conversation) if type(event.payload) is CollaborationMessagePayload and (event.payload.validation_invocation_id, event.payload.validation_call_id) == (calls[0].invocation_id, calls[0].call_id) for part in event.payload.validation_details)
        self.assertEqual(explored.validation_details, diagnostics)

        from tests.artifacts.objective_fixture import ObjectiveCase, OUTLINE
        from story_writing_agents import conversations as collaboration
        case = ObjectiveCase()
        case.addCleanup = self.addCleanup
        case.setUp()
        initial_question_text = "Which ending should the outline use?"
        original_enqueue = case.backend.enqueue
        def enqueue_initial_question(*responses, control_plan):
            return original_enqueue(*responses, control_plan=control_plan)
        with mock.patch.object(case.backend, "enqueue", side_effect=enqueue_initial_question):
            pending_conversation, _ = await case.clarify(message=initial_question_text)
        pending = case.objective(pending_conversation)
        prefix = case.history(pending_conversation)
        initial_judgment = next(event for event in reversed(prefix)
                                if type(event.payload) is CollaborationLeadJudgmentPayload)
        initial_scope = initial_judgment.payload.authoring_scope
        self.assertEqual(initial_judgment.payload.message, initial_question_text)
        before = case.snapshots()
        intent = {'action': 'continue', 'objective_id': pending.facts.objective_id,
                  'next_step': 'clarify', 'draft_source_event_ids': []}
        captured_scopes = []
        rejected_text = "Prepare the requested outline before its ending has been supplied."
        question_text = "Which ending should the outline use before I prepare its draft?"
        def current_pending_scope(call):
            scope = {**case.scope(call, intent=intent, activity='draft'), 'domains': ['plot_structure']}
            self.assertFalse({'task_id', 'task_revision'} & scope.keys())
            self.assertIn((initial_scope.task_id, initial_scope.task_revision),
                          call.contract.semantic_index.policy.task_revisions)
            self.assertEqual(scope['target_paths'], [OUTLINE])
            return scope
        def invalid_pending_proposal(call, _provider):
            scope = current_pending_scope(call)
            captured_scopes.append(scope)
            native = json.loads(lead_fixture_response(call, { 'response_type': 'specialist_consultation_proposal',
                'response_text': rejected_text,
                'response_details': {'task_scope': lead_fixture_bound_scope(call, scope, record=True)}, }, family=0))
            self.assertNotIn('authoring_assessment', native['agent_action']['task_result']['response_details'])
            self.assertTrue(call.contract.rule_graph.findings(native))
            return json.dumps(native)
        clarify_pending = case.question(intent=intent, message=question_text, native_update={
            'update_type': 'continue_request', 'document_change_request_id': pending.facts.objective_id,
            'requested_workflow_step': 'ask_clarification'}, selection_group="question.authoring")
        def repair_pending_question(call, provider):
            self.assertEqual(current_pending_scope(call), captured_scopes[0])
            return clarify_pending(call, provider)
        call_start = len(case.backend.calls)
        # Schema repair starts a new provider invocation with its own script.
        case.backend.enqueue(invalid_pending_proposal, control_plan=select("consultation.authoring.content"))
        case.backend.enqueue(repair_pending_question, control_plan=(
            (0, LeadGroupPhase.GENERATE, _group_control("question.authoring")),))
        repaired = await case.runtime.lead_turn(case.session_id, pending_conversation,
            "Continue the pending outline request; the ending is still unspecified.")
        self.assertIs(repaired.kind, LeadOutcomeKind.QUESTION)
        self.assertEqual(repaired.message, question_text)
        self.assertIs(repaired.trace.origin, ReplyTraceOrigin.RECOVERED)
        self.assertEqual(len(case.backend.calls) - call_start, 4)
        self.assertEqual(len(_submitted_calls(case.history(pending_conversation))), 6)
        current = case.objective(pending_conversation)
        self.assertEqual(current.facts, pending.facts)
        self.assertEqual(current.draft_sources, pending.draft_sources + (
            collaboration.ArtifactDraftSource(
                pending_conversation, initial_judgment.event_id,
                "sha256:" + hashlib.sha256(initial_question_text.encode("utf-8")).hexdigest()),))
        self.assertIs(current.state, collaboration.ArtifactObjectiveState.OPEN)
        self.assertEqual(current.next_step, collaboration.ArtifactObjectiveNextStep.CLARIFY)
        self.assertTrue(all(request is None for request in (
            repaired.proposal, repaired.recommendation_request,
            repaired.artifact_application_request, repaired.story_commit_request)))
        history = case.history(pending_conversation)
        self.assertEqual(history[:len(prefix)], prefix)
        source_event_ids = {source.event_id for source in current.draft_sources}
        self.assertTrue(source_event_ids.isdisjoint(event.event_id for event in history[len(prefix):]))
        self.assertTrue(source_event_ids.isdisjoint(item.ref.event_id for item in repaired.public_responses))
        self.assertFalse(any(type(event.payload) is CollaborationAssignmentDispatchPayload
                             for event in history[len(prefix):]))
        self.assertEqual(case.snapshots(), before)
        judgment = next(event.payload for event in reversed(history)
                        if type(event.payload) is CollaborationLeadJudgmentPayload)
        self.assertEqual((judgment.authoring_scope.task_id, judgment.authoring_scope.task_revision), (initial_scope.task_id, initial_scope.task_revision))
        self.assertEqual(len(repaired.public_responses), 2)
        original, correction = (item.response for item in repaired.public_responses)
        self.assertEqual((original.response_text, correction.response_text), (rejected_text, question_text))
        self.assertEqual((original.acceptance, correction.acceptance), (task.LeadPublicResponseAcceptance.REJECTED, task.LeadPublicResponseAcceptance.ACCEPTED))
        self.assertTrue(original.validation_details)
        self.assertEqual(correction.repair_of_call_id, original.call_id)
        slot_calls, slot_repairs, slot_rejected_text = [], [], 'Retain this outline request with the declared dependency slots.'
        slot_basis = next(event for event in reversed(history) if type(event.payload) is CollaborationLeadJudgmentPayload)
        self.assertEqual(slot_basis.payload.message, question_text)
        def duplicate_slot_question(call, provider):
            packet = json.loads(clarify_pending(call, provider))
            result = packet['agent_action']['task_result']
            self.assertIs(type(result['response_details']['task_scope']['slots']), list)
            result['response_details']['task_scope']['slots'] = [
                {'id': 'shared', 'domains': {'plot_structure': True}} for _ in range(2)]
            result['response_text'] = slot_rejected_text
            self.assertFalse(call.contract.rule_graph.findings(packet))
            slot_calls.append((call, packet))
            return json.dumps(packet)
        def repair_slot_question(call, provider):
            guidance = _workflow_material(provider.callback_payload(call))['response_correction']['bound_contract']
            corrected = json.loads(clarify_pending(call, provider))
            slot_repairs.append((call, guidance, corrected))
            return json.dumps(corrected)
        call_start = len(case.backend.calls)
        case.backend.enqueue(duplicate_slot_question, control_plan=select("question.authoring"))
        case.backend.enqueue(repair_slot_question, control_plan=())
        slot_repaired = await case.runtime.lead_turn(case.session_id, pending_conversation, 'Retain the pending outline and clarify its ending.')
        repair_call, guidance, corrected = slot_repairs[0]
        failed, packet = slot_calls[0]
        self.assertEqual((guidance['current_physical_call_id'], guidance['current_offer_digest'], guidance['selected_schema_id']), (failed.call_id, failed.contract.offers.offer_digest, packet['agent_action']['schema_id']))
        self.assertNotIn('task_revisions', guidance)
        self.assertEqual(repair_call.contract.action_index.policy.task_revisions, failed.contract.action_index.policy.task_revisions)
        self.assertEqual((repair_call.contract.phase, repair_call.contract.logical_origin_call_id), ('repair', failed.call_id))
        self.assertNotEqual(repair_call.call_id, failed.call_id)
        self.assertEqual(current_pending_scope(repair_call), captured_scopes[0])
        self._require_slot_repair(guidance)
        self.assertIn((corrected['agent_action']['schema_id'], corrected['agent_action']['task_result']['schema_id']), repair_call.contract.outer_inner_schema_ids)
        self.assertTrue(repair_call.contract.decode_response(json.dumps(corrected)).belongs_to(repair_call.contract))
        self.assertEqual((slot_repaired.kind, slot_repaired.message, getattr(slot_repaired.trace, 'origin', None)), (LeadOutcomeKind.QUESTION, question_text, ReplyTraceOrigin.RECOVERED))
        self.assertEqual(len(case.backend.calls) - call_start, 3)
        retained, slot_history = case.objective(pending_conversation), case.history(pending_conversation)
        self.assertEqual(retained.facts, pending.facts)
        self.assertEqual((retained.state, retained.next_step), (collaboration.ArtifactObjectiveState.OPEN, collaboration.ArtifactObjectiveNextStep.CLARIFY))
        self.assertEqual(retained.draft_sources, current.draft_sources + (collaboration.ArtifactDraftSource( pending_conversation, slot_basis.event_id, 'sha256:' + hashlib.sha256(question_text.encode('utf-8')).hexdigest()),))
        self.assertEqual(slot_history[:len(history)], history)
        self.assertFalse(any(type(event.payload) is CollaborationAssignmentDispatchPayload for event in slot_history[len(history):]))
        self.assertTrue(all(value is None for value in (slot_repaired.proposal, slot_repaired.recommendation_request,
                                                       slot_repaired.artifact_application_request, slot_repaired.story_commit_request)))
        self.assertEqual(case.snapshots(), before)
        slot_judgment = next(event.payload for event in reversed(slot_history) if type(event.payload) is CollaborationLeadJudgmentPayload)
        self.assertEqual((slot_judgment.authoring_scope.task_id, slot_judgment.authoring_scope.task_revision), (initial_scope.task_id, initial_scope.task_revision))
        self.assertEqual(len(slot_repaired.public_responses), 2)
        original, correction = (item.response for item in slot_repaired.public_responses)
        self.assertEqual((original.response_text, correction.response_text), (slot_rejected_text, question_text))
        self.assertEqual((original.acceptance, correction.acceptance), (task.LeadPublicResponseAcceptance.REJECTED, task.LeadPublicResponseAcceptance.ACCEPTED))
        self.assertEqual((original.call_id, correction.call_id, correction.repair_of_call_id), (slot_calls[0][0].call_id, case.backend.calls[-1].call_id, slot_calls[0][0].call_id))
        self.assertTrue(any('$.agent_action.task_result.response_details.task_scope.slots[1].id' in item and
            'dependency slot IDs must be unique within one authoring scope' in item for item in original.validation_details))

        from dataclasses import replace
        from story_writing_agents.agent_context.invocation.context_execution import AgentContextService
        from tests.agent_context.invocation.execution_fixture import make_group_control as _group_control
        original_factory = call_rule_factory.lead_call_contract_factory
        def grouped_factory(*args, **kwargs):
            return replace(original_factory(*args, **kwargs), schema_group_protocol=True)
        def invalid_selection(call, provider):
            packet = json.loads(_group_control("answer.workflow")(call, provider))
            packet["agent_action"]["task_result"]["group_id"] = "not-in-current-catalog"
            return json.dumps(packet)
        def invalid_generation(call, provider):
            packet = json.loads(_visible_outcome("answer", grouped=True)(call, provider))
            del packet["agent_action"]["task_result"]["response_text"]
            return json.dumps(packet)
        original_invoke = AgentContextService.invoke
        invocations, context_results = [], []
        async def capture_grouped(service, request, provider, **kwargs):
            invocations.append(request)
            result = await original_invoke(service, request, provider, **kwargs)
            context_results.append(result)
            return result
        for label, responses, failed_index in (
                ("select", (invalid_selection, _group_control("answer.workflow"), _visible_outcome("answer", grouped=True)), 0),
                ("generate", (_group_control("answer.workflow"), invalid_generation, _visible_outcome("answer", grouped=True)), 1)):
            conversation = self.conversation("Grouped repair " + label)
            start = len(self.backend.calls)
            if label == "select":
                self.backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT, responses[0]),))
                self.backend.enqueue(responses[2], control_plan=((0, LeadGroupPhase.SELECT, responses[1]),))
            else:
                self.backend.enqueue(responses[1], control_plan=select("answer.workflow"))
                self.backend.enqueue(responses[2], control_plan=())
            with mock.patch.object(call_rule_factory, "lead_call_contract_factory", side_effect=grouped_factory), \
                    mock.patch.object(AgentContextService, "invoke", capture_grouped):
                repaired_group = await self.runtime.lead_turn(self.session_id, conversation, "Explain group workflow.")
            calls = self.backend.calls[start:]

            reports = self.runtime.lead_group_reports(self.session_id, conversation)
            self.assertEqual(len(reports), 1)
            report = reports[0]
            self.assertEqual(report["submitted_calls"], 3)
            self.assertEqual(report["observed_repair_calls"], 1)
            self.assertEqual(report["prepared_only_repairs"], 0)
            self.assertEqual(report["rejected_responses"], 1)
            self.assertTrue(report["result_accepted"])
            self.assertEqual(report["terminal_result"]["outcome_kind"], "answer")
            self.assertEqual(report["rates"]["repair_calls_per_submitted_call"], {"numerator": 1, "denominator": 3, "fraction": 1 / 3})
            self.assertEqual(report["rates"]["invocations_with_submitted_repair"], {"numerator": 1, "denominator": 1, "fraction": 1.0})
            self.assertIsNone(report["task_completion"])
            self.assertIsNone(report["objective_completion"])
            self.assertIsNone(report["rates"]["max_output_tokens_failures"])
            self.assertIs(repaired_group.kind, LeadOutcomeKind.ANSWER)
            self.assertEqual(len(calls), 3)
            phases = (LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE) if label == "select" else (
                LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE, LeadGroupPhase.GENERATE)
            for call, phase in zip(calls, phases, strict=True):
                assert_phase_guide(self, call, phase)
            failed, correction = calls[failed_index].contract, calls[failed_index + 1].contract
            self.assertEqual(correction.phase, "repair")
            self.assertEqual(correction.logical_origin_call_id, failed.offers.call_id)
            self.assertEqual(correction.eligibility_offers, failed.eligibility_offers)
            self.assertEqual(tuple(member.owner.declare_rules().canonical_bytes for member in correction.semantic_index.contracts),
                             tuple(member.owner.declare_rules().canonical_bytes for member in failed.semantic_index.contracts))
            self.assertEqual(len(context_results[-1].group_state.workflow.history), 1)
        real_request = invocations[-1]
        constraints = real_request.result_contract.constraints
        self.assertTrue(constraints.task_revisions)
        revised_scope = None if constraints.scope is None else replace(
            constraints.scope, task_revision=constraints.scope.task_revision + 1)
        revised = replace(constraints, scope=revised_scope,
                          task_revisions=tuple((task, revision + 1) for task, revision in constraints.task_revisions))
        revised_factory = replace(real_request.result_contract, constraints=revised)
        revised_request = replace(real_request, result_contract=revised_factory)
        minted = call_rule_factory.lead_group_invocation_state(
            revised_request, original_text="Explain group workflow.", constraints=revised)
        self.assertNotEqual(minted.request_basis.scope_ref, real_request.group_state.request_basis.scope_ref)
        self.assertIs(minted.workflow, real_request.group_state.workflow)
        self.assertIs(minted.prepared_compilation, real_request.group_state.prepared_compilation)
        with self.assertRaises(ValueError):
            failed.factory.for_offer(failed.offers, failed.repair_lineage(), request_basis=minted.request_basis)
        reading = self.conversation("Context during grouped repair")
        from tests.recommendation_fixture import action, recommendation, task_assessment
        from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF
        old_brief, new_brief = 'Draft after choosing the target.', 'Draft the supplied bounded outline at the first target.'
        def scope_question(call, provider, *, paths=(), brief=old_brief):
            return lead_fixture_response(call, {'response_type': 'clarification_question', 'response_text': 'A prior lead response for grouped repair.', 'response_details': {'planning_target': None,
                'task_scope': lead_fixture_bound_scope(call, {**lead_fixture_authoring_scope(call, activity='draft', domains=('plot_structure',), paths=paths), 'interpretation': brief}, record=True)}}, family=0)
        self.backend.enqueue(scope_question, control_plan=select("question.authoring"))
        seeded = await self.runtime.lead_turn(self.session_id, reading, "Clarify the writing target before drafting.")
        self.assertIs(seeded.kind, LeadOutcomeKind.QUESTION, (seeded.message, seeded.validation_details, seeded.provider_invocation_id, seeded.public_responses))
        old_scope = next(event.payload.authoring_scope for event in reversed(self.history(reading))
                         if type(event.payload) is CollaborationLeadJudgmentPayload)
        self.assertEqual((old_scope.target_paths, old_scope.interpretation), ((), old_brief))
        self.assertFalse(any(type(event.payload) is CollaborationConfirmationPayload for event in self.history(reading)))
        refined_recommendation = recommendation(recommended_action=action(kind='prepare_consultation', source_ids=('user_input',)),
            authoring_scope=lambda call: {**lead_fixture_authoring_scope(call, activity='draft', domains=('plot_structure',), paths=(OUTLINE,)), 'interpretation': new_brief},
            authoring_assessment=task_assessment(foundation_ids=('user_input',), actions=('scene transitions', 'supporting dialogue')))
        retained = []
        def reject_with_snapshot(call, provider):
            selected = call.contract.group_workflow.active_selection
            retained.append((call.contract, selected, selected.as_object(), call.contract.prepared_compilation))
            packet = json.loads(refined_recommendation(call, provider))
            del packet['agent_action']['task_result']['response_text']
            return json.dumps(packet)
        read_reports_before = self.runtime.lead_group_reports(self.session_id, reading)
        start = len(self.backend.calls)
        self.backend.enqueue(reject_with_snapshot, control_plan=select("prepare.consultation.authoring"))
        self.backend.enqueue(_search_history, _read_history_hit, refined_recommendation)
        with mock.patch.object(call_rule_factory, "lead_call_contract_factory", side_effect=grouped_factory):
            refreshed = await self.runtime.lead_turn(self.session_id, reading, "Use the global outline as the first target.\n" + _ADMISSION_BRIEF)
        self.assertIs(refreshed.kind, LeadOutcomeKind.RECOMMENDATION, (refreshed.message, refreshed.validation_details, refreshed.public_responses))
        calls = self.backend.calls[start:]

        read_reports = self.runtime.lead_group_reports(self.session_id, reading)
        self.assertEqual(read_reports[:-1], read_reports_before)
        self.assertEqual(len(read_reports), len(read_reports_before) + 1)
        read_report = read_reports[-1]
        self.assertEqual(tuple(row["call_id"] for row in read_report["physical_calls"]),
                         tuple(call.call_id for call in calls))
        self.assertEqual(read_report["submitted_calls"], 5)
        self.assertEqual(read_report["rejected_responses"], 1, (refreshed.message, refreshed.validation_details, refreshed.public_responses))
        self.assertTrue(read_report["result_accepted"])
        self.assertEqual((read_report["full_deliveries"], read_report["delta_deliveries"]), (5, 0))
        self.assertEqual(read_report["rates"]["full_redeliveries_per_followup_submitted_call"],
                         {"numerator": 4, "denominator": 4, "fraction": 1.0})
        failed, selection, snapshot, old_plan = retained[0]
        new_scope = refreshed.recommendation_request.authoring_scope
        self.assertEqual((new_scope.task_id, new_scope.task_revision, new_scope.target_paths, new_scope.interpretation),
                         (old_scope.task_id, old_scope.task_revision, (OUTLINE,), new_brief))
        self.assertEqual(len(calls), 5)
        phases = (LeadGroupPhase.SELECT,) + (LeadGroupPhase.GENERATE,) * 4
        for call, phase in zip(calls, phases, strict=True):
            assert_phase_guide(self, call, phase)
        self.assertEqual(calls[2].contract.phase, "repair")
        self.assertEqual(calls[2].contract.eligibility_offers, failed.eligibility_offers)
        self.assertIs(calls[-1].contract.group_workflow.active_selection, selection)
        self.assertEqual(selection.as_object(), snapshot)
        self.assertIsNot(calls[-1].contract.prepared_compilation, old_plan)
        self.assertEqual(calls[-1].contract.offers.completed_read_facts, ())
        self.assertEqual(len(calls[-1].contract.offers.delivery_read_facts), 1)
        self.assertEqual(calls[-1].contract.prepared_compilation.read_facts, calls[-1].contract.offers.delivery_read_facts)

    async def test_direct_scope_is_required_and_substantive_outcomes_cannot_bypass_routing(
        self,
    ) -> None:
        from tests.agent_context.invocation.execution_fixture import make_group_control as _group_control
        defaults = json.loads(self.control_workspace.path("config/system_defaults.json").read_text(encoding="utf-8"))
        overrides = json.loads(self.control_workspace.path("config/agent_configs.json").read_text(encoding="utf-8"))
        self.assertEqual(defaults["language"], "KO")
        self.assertIsNone(overrides["lead_orchestrator"]["language"])
        notice_tasks = []
        def record_notice_tasks(call):
            self.assertNotIn("authoring_tasks", _live_material(call))


        def require_terminal_notice(result, *, paths=None):
            notice = json.loads(result.message)
            self.assertEqual(notice["code"], "LEAD_CONTRACT_REJECTED")
            self.assertEqual(notice["state"], None)
            self.assertEqual(notice["language"], "KO")
            self.assertNotIn("task_revisions", notice)
            if paths is not None: self.assertEqual(notice["paths"], paths)

        def current_result(value, response_type, family_number):
            def respond(call: ctx_provider.ContextProviderCallRequest, _provider: _LeadContextProvider) -> str:
                record_notice_tasks(call)
                outer, inner = offered_fixture_bindings(call, action_type='submit_result', response_type=response_type,
                    family=family_number)
                member = next(item for item in call.contract.semantic_index.contracts if item.schema_id == inner)
                self.assertEqual(member.owner.variant.branch_key.partition(":partition:")[0], {
                        "answer": "lead-response-v8:family:0:group:answer.workflow", "clarification_question": "lead-response-v8:family:1:group:question.workflow",
                        "critique": "lead-response-v8:family:2:group:critique.workflow"}[response_type])
                self.assertIn((outer, inner), call.contract.outer_inner_schema_ids)
                native = {'response_type': response_type, 'response_text': value['message'], **({'planning_target': None} if response_type == 'clarification_question' else {})}
                scope = _compact_scope(lead_fixture_authoring_scope(call, activity='workflow', domains=(), paths=()))
                scope = wire_result(dict(authoring_scope=scope), None, native_types={})
                native['task_scope'] = lead_fixture_bound_scope(call, scope['writing_task_scope'])
                response = indexed_response( {'action_type': 'submit_result',
                    'task_result': lead_fixture_result(native)}, outer_schema_id=outer, inner_schema_id=inner, contract=call.contract)
                complete = json.loads(response)
                task_result = complete['agent_action']['task_result']
                self.assertEqual(member.rule_graph.findings(task_result), ())
                call.contract.decode_response(response)
                if 'authoring_scope' in value:
                    invalid_scope = wire_result(dict(authoring_scope=value['authoring_scope']), None, native_types={})
                    task_result['response_details']['task_scope'] = lead_fixture_bound_scope(
                        call, invalid_scope['writing_task_scope'])
                    self.assertTrue(member.rule_graph.findings(task_result))
                    response = json.dumps(complete, ensure_ascii=False, separators=(',', ':'))
                    with self.assertRaises(ValueError): call.contract.decode_response(response)
                if 'authoring_scope' not in value:
                    del task_result['response_details']['task_scope']
                    self.assertEqual(member.rule_graph.findings(task_result), (
                        '$.response_details.task_scope: required property is missing',))
                    response = json.dumps(complete, ensure_ascii=False, separators=(',', ':'))
                    with self.assertRaises(ValueError): call.contract.decode_response(response)
                return response
            return respond

        for label, response_type, family_number, value, selection_group in (('answer', 'answer', 0, {"message": "Unscoped answer."}, "answer.workflow"),
            ('question', 'clarification_question', 0,
             {"kind": "question", "message": "Unscoped question?"}, "question.workflow"),
            ('critique', 'critique', 0, {"kind": "critique", "message": "Unscoped critique."}, "critique.workflow"),):
            with self.subTest(label=label):
                conversation_id = self.conversation(f"Unscoped {label}")
                response = current_result(value, response_type, family_number)
                result = await self._rejected_pair(conversation_id, 'Explain the collaboration workflow.', response, selection_group=selection_group)
                require_terminal_notice(result, paths=["$.agent_action.task_result.response_details.task_scope"])
                self.assertFalse(any((type(event.payload) is CollaborationLeadJudgmentPayload for event in self.history(
                    conversation_id))))
                correction = _workflow_material(self.backend.callback_payload(self.backend.calls[-1]))
                self.assertIn("response_correction", correction)
                hint = correction['response_correction']
                self.assertIn('response_correction.bound_contract', hint['instruction'])
                requirements = hint['bound_contract']['requirements']['schema_requirements']
                self.assertIn('task_scope', json.dumps(requirements))
                self.backend.enqueue(_visible_outcome("answer", "Scoped workflow answer.", grouped=True),
                    control_plan=selection_plan("answer.workflow"))
                await self.runtime.lead_turn(self.session_id, conversation_id, "Explain collaboration workflow.")

        conversation_id = self.conversation("Scoped workflow answer")
        self.backend.enqueue(_visible_outcome("answer", "Scoped workflow answer.", grouped=True),
                    control_plan=selection_plan("answer.workflow"))
        before = len(self.backend.calls)
        accepted = await self._lead_turn(conversation_id, 'Explain the collaboration workflow.')
        self.assertEqual(len(self.backend.calls) - before, 2)
        self.assertEqual(accepted.message, "Scoped workflow answer.")
        self.assertIs(accepted.trace.origin, ReplyTraceOrigin.PROVIDER)
        self.assertIs(accepted.evidence.scope, LeadOutcomeScope.WORKFLOW_META)
        from tests.agent_exchanges.viewer_fixture import _assert_typed_history_phase
        phase_judgment = next(event.payload for event in self.history(conversation_id)
                              if type(event.payload) is CollaborationLeadJudgmentPayload
                              and event.payload.provider_invocation_id == accepted.provider_invocation_id)
        _assert_typed_history_phase(self, self.history(conversation_id), accepted.provider_invocation_id,
                                   LEAD_ORCHESTRATOR, "procedure_status", phase_judgment.authoring_scope)

        def substantive(kind: str, activity: str):
            def respond(call: ctx_provider.ContextProviderCallRequest, _provider: _LeadContextProvider) -> str:
                record_notice_tasks(call)
                value: dict[str, object] = {'message': f'Direct {kind} attempted story work.',
                    'authoring_scope': _compact_scope(lead_fixture_authoring_scope(call, activity=activity, domains=(
                    'plot_structure',), paths=('core_documents/global_outline.md',)))}
                if kind != "answer": value["kind"] = kind
                return current_result(value, kind, 0)(call, _provider)

            return respond

        for kind, activity, selection_group in (("answer", "draft", "answer.workflow"), ("critique", "review", "critique.workflow")):
            with self.subTest(substantive_kind=kind):
                conversation_id = self.conversation(f"Substantive {kind}")
                response = substantive(kind, activity)
                rejected = await self._rejected_pair(conversation_id,
                    'Draft core_documents/global_outline.md as three beats.', response, selection_group=selection_group)
                self.assertIsNone(rejected.proposal)
                require_terminal_notice(rejected)
                self.backend.enqueue(_visible_outcome("answer", "Scoped workflow answer.", grouped=True),
                    control_plan=selection_plan("answer.workflow"))
                await self.runtime.lead_turn(self.session_id, conversation_id, "Explain collaboration workflow.")
        ordinary_conversation = self.conversation("Mode cannot be provider-selected")
        ordinary = await self._rejected_pair(
            ordinary_conversation, "Explore possible directions.", _exploration_outcome(), selection_group="answer.workflow")
        self.assertEqual(ordinary.trace.origin, ReplyTraceOrigin.RUNTIME_FALLBACK)
        self.assertIsNone(ordinary.exploration)
        self.backend.enqueue(_visible_outcome("answer", "Scoped workflow answer.", grouped=True),
                    control_plan=selection_plan("answer.workflow"))
        await self.runtime.lead_turn(self.session_id, ordinary_conversation, "Explain collaboration workflow.")
        self.backend.enqueue(lambda call, _provider: lead_fixture_response(call, { "response_type": "lead_exploration",
            "response_text": "Which ending should we explore?", "response_details": {"status": "clarification"}},
            family=0, branch_key="lead-exploration-response-v1:family:2"))
        clarified = await self.runtime.lead_turn(self.session_id, self.conversation("Explicit clarification"), "Explore endings.", interaction_mode=exploration.LeadInteractionMode.EXPLORATION)
        self.assertEqual((clarified.kind, clarified.exploration.status, clarified.exploration.ideas), (LeadOutcomeKind.EXPLORATION, exploration.ExplorationReportStatus.CLARIFICATION, ()))

    async def test_runtime_constructs_complete_ordered_content_free_proposal(self) -> None:
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment(foundation_ids=("user_input",), user_id="user_input"))
        conversation_id = self.conversation("Cross-domain proposal")
        text = ( ( _REVIEW_USER_INPUT + "\n"
            + "Check sources in order: ${core_documents/global_outline.md} "
            + "${core_documents/character_sheets.md} ${manuscript/part-01/opening.md}#L2-L3")
        )
        assignments = [
            { "agent_id" : PLOT_ARCHITECT , "instruction" : "Check outline causality and the opening range." , "input_ids" : [ "user_input" , "reference_1" , "reference_3" ] , },
            { "agent_id" : CHARACTER_CUSTODIAN , "instruction" : "Check the established character motivation." , "input_ids" : [ "reference_2" ] , },
            {"agent_id": EXECUTION_SPECIALIST, "instruction": "Assess the supplied opening prose.",
             "input_ids": ["reference_3"]},]

        result = ( await self.proposal(conversation_id, text=text, assignments=assignments,
            authoring_assessment=assessment, domains=('plot_structure', 'character_world',
            'tone_execution')))

        proposal = result.proposal
        assert isinstance(proposal, CollaborationProposal)
        self.assertEqual(tuple((item.specialist_id for item in proposal.assignments)), (
            PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST))
        self.assertEqual( tuple(item.locator for item in proposal.basis.inputs[1:]),
            ( "${core_documents/global_outline.md}",
                "${core_documents/character_sheets.md}",
                "${manuscript/part-01/opening.md}#L2-L3",),)
        self.assertEqual(tuple(((item.start_line,
            item.end_line) for item in proposal.basis.inputs)), ((None, None), (None, None), (None,None), (2, 3)))
        self.assertEqual(tuple((item.kind for item in proposal.basis.inputs)), (
            CollaborationInputKind.USER_INPUT, CollaborationInputKind.CORE_DOCUMENT,
            CollaborationInputKind.CORE_DOCUMENT, CollaborationInputKind.MANUSCRIPT))
        self.assertEqual(proposal.side_effects, (CollaborationSideEffect.PROVIDER_INVOCATION,))
        self.assertIn("cannot change writing artifacts", proposal.user_impact.lower())
        self.assertEqual(proposal.budget.physical_calls_spent, 2)
        self.assertLessEqual(proposal.budget.physical_calls_spent + proposal.budget.max_additional_physical_calls,
            proposal.budget.physical_call_limit)
        self.assertEqual(tuple((item.agent_id for item in proposal.basis.agent_profiles)), (
            LEAD_ORCHESTRATOR, PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST))
        self.assertEqual(len(self.backend.reference_contexts), 1)
        self.assertEqual(len(self.backend.reference_contexts[0]), 3)
        self.assertIn("Outline first line", self.backend.reference_contexts[0][0]["content"])
        self.assertNotIn("Outline first line", repr(proposal))
        history = self.history(conversation_id)
        call_payloads = _event_payloads(history, CollaborationProviderCallPayload)
        self.assertEqual(tuple((item.state for item in call_payloads)), (
            CollaborationProviderCallState.PREPARED, CollaborationProviderCallState.SUBMITTED) * 2)
        self.assertEqual(tuple((item.invocation_kind for item in call_payloads)), (
            CollaborationInvocationKind.LEAD,) * 4)

    async def test_runtime_repairs_then_safely_ignores_invalid_proposals(self) -> None:
        from tests.recommendation_fixture import task_assessment
        assignment = {"agent_id": PLOT_ARCHITECT, "instruction": "Review the input.", "input_ids": ["user_input"]}
        control_basis = {'candidate_input_ids': {'user_input': True}, 'criteria': assignment['instruction']}

        rules = {"duplicate-specialist": ("$: duplicate object key",), "missing-reviewer": (
                '$.agent_action.task_result.response_details.specialist_consultation_proposal.'
                'assignments.plot_architect: required property is missing',), }
        cases = (('lead-specialist', 'Plain request.', [{**assignment, 'agent_id': LEAD_ORCHESTRATOR}]),
            ('duplicate-specialist', 'Plain request.', [dict( assignment), dict(assignment)]), ('duplicate-input',
            'Plain request.', [{**assignment, 'input_ids': ['user_input'] * 2}]), ('unknown-alias',
            'Plain request.', [{**assignment, 'input_ids': ['unknown']}]), ('omitted-user-input',
            'Check ${core_documents/global_outline.md}', [{**assignment, 'input_ids': [ 'reference_1']}]),
            ('missing-reviewer', 'Check ${core_documents/global_outline.md}', [{ **assignment,
            'agent_id': CHARACTER_CUSTODIAN, 'input_ids': ['user_input', 'reference_1']}]))
        def duplicate_control(label):
            def respond(call, provider):
                from tests.provider_wire_fixture import lead_fixture_response, lead_fixture_assessment
                scope = lead_fixture_bound_scope(call, {"interpretation": "Inspect the declared synthetic scope.",  'writing_intent': 'authoring',
                    'activity_type': 'review_writing', 'target_artifact_paths': [],
                    'specialist_domains': ['plot_structure'], 'contributions': [{'domain': 'plot_structure',
                    'role': 'constraint_assessor'}], 'dependency_slots': []})
                leaf = {'task_instructions': 'Review input.', 'assignment_type': 'review_content',
                        'input_anchor_id': 'user_input', 'optional_inputs': {'user_input': True}}
                leaf['review_basis'] = copy.deepcopy(control_basis)
                sources = {'user_input': PLOT_ARCHITECT}
                native = ( lead_fixture_response(call,
                    {'response_type': 'specialist_consultation_proposal',
                    'response_text': 'Specialist review would resolve the open question.',
                    'response_details': {'task_scope': scope,'authoring_assessment': lead_fixture_assessment(
                        asdict(task_assessment(foundation_ids=('user_input',),
                    actions=('bounded story-direction review judgments',))),
                        source_choices=dict(call.contract.semantic_index.policy.choices)["input_ids"] + dict(call.contract.semantic_index.policy.choices)["historical_user_source_ids"]),
                    'specialist_consultation_proposal': {

                    'assignments': {PLOT_ARCHITECT: leaf}, 'shared_premises': [],
                    'required_input_recipients': sources}}}, family=0))
                golden = json.loads(native)
                self.assertFalse(call.contract.rule_graph.findings(golden))
                selected = call.contract.decode_response(native)
                expected_assignment = json.loads(selected.answer_json)['proposal']['assignments'][0]
                self.assertEqual(expected_assignment['agent_id'], PLOT_ARCHITECT)
                self.assertEqual(expected_assignment['instruction'], 'Review input.')
                self.assertEqual(expected_assignment['input_ids'], ['user_input'])
                (self.assertEqual(len(json.loads(selected.answer_json)['proposal']['assignments']
                    ), 1))
                if label == 'duplicate-specialist':
                    field, identity, value = 'assignments', PLOT_ARCHITECT, leaf
                else: field, identity, value = ('required_input_recipients', 'user_input', PLOT_ARCHITECT)
                encoded_key = json.dumps(identity, ensure_ascii=False)
                encoded_value = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                pair = encoded_key + ':' + encoded_value
                property_key = json.dumps(field, ensure_ascii=False) + ':'
                single = property_key + '{' + pair + '}'
                double = property_key + '{' + pair + ',' + pair + '}'
                self.assertEqual(native.count(single), 1)
                raw_duplicate = native.replace(single, double, 1)
                self.assertEqual(raw_duplicate.count(double), 1)
                return raw_duplicate
            return respond
        def value_control(label, assignments):
            def respond(call, provider):
                from tests.provider_wire_fixture import (
                    lead_fixture_response, lead_fixture_assessment, finite_fixture_selection)
                domains = ('plot_structure', 'character_world') if label == 'missing-reviewer' else ('plot_structure',)
                scope = lead_fixture_bound_scope(call, {"interpretation": "Inspect the declared synthetic scope.",  'writing_intent': 'authoring',
                    'activity_type': 'review_writing', 'target_artifact_paths': [],
                    'specialist_domains': list(domains), 'contributions': [ {'domain': domain,
                    'role': 'constraint_assessor'} for domain in domains], 'dependency_slots': []})
                offered = dict(call.contract.semantic_index.policy.choices)
                wire_assignments, recipients = {}, {}
                for row in assignments:
                    supplied = tuple(row['input_ids'])
                    selected = {identity: identity in supplied for identity in offered['input_ids']}
                    for unknown in set(supplied) - set(offered['input_ids']): selected[unknown] = True
                    wire_assignments[row['agent_id']] = ( {'task_instructions': row['instruction'],
                        'assignment_type': 'review_content', 'input_anchor_id': supplied[0],'optional_inputs': selected}
                    )
                for entry in wire_assignments.values():
                    entry['review_basis'] = {
                        'candidate_input_ids': finite_fixture_selection(
                            offered['input_ids'], ('reference_1',) if label ==
                            'omitted-user-input' else ('user_input',)),
                        'criteria': control_basis['criteria']}
                    for required in offered['required_input_ids']:
                        if required in supplied: recipients[required] = row['agent_id']
                if label == 'missing-reviewer':
                    wire_assignments[PLOT_ARCHITECT] = {'task_instructions': 'Review the input.',
                        'assignment_type': 'review_content', 'input_anchor_id': 'reference_1',
                        'optional_inputs': {source: source == 'reference_1' for source in offered['input_ids']}}
                    wire_assignments[PLOT_ARCHITECT]['review_basis'] = {
                        'candidate_input_ids': finite_fixture_selection(
                            offered['input_ids'], ('reference_1',)),
                        'criteria': control_basis['criteria']}
                    recipients['reference_1'] = PLOT_ARCHITECT
                frame = lead_fixture_response(call, {'response_type': 'specialist_consultation_proposal',
                    'response_text': 'Specialist review would resolve the open question.',
                    'response_details': {'task_scope': scope,
                        'authoring_assessment': lead_fixture_assessment(asdict(task_assessment(
                            foundation_ids=('user_input',),
                            actions=('bounded story-direction review judgments',))),
                            source_choices=offered["input_ids"] + offered["historical_user_source_ids"]), 'specialist_consultation_proposal': {


                            'assignments': wire_assignments, 'shared_premises': [],
                            'required_input_recipients': recipients}}}, family=0)
                if label == 'missing-reviewer':
                    neighbor = json.loads(frame)
                    missing = json.loads(frame)
                    missing_proposal = missing['agent_action']['task_result']['response_details'][
                        'specialist_consultation_proposal']
                    del missing_proposal['assignments'][PLOT_ARCHITECT]
                    missing_proposal['required_input_recipients']['reference_1'] = CHARACTER_CUSTODIAN
                    recipients['reference_1'] = CHARACTER_CUSTODIAN
                    frame = json.dumps(missing)
                declared = json.loads(frame)['agent_action']['task_result']['response_details']
                projected = declared['specialist_consultation_proposal']['assignments']
                self.assertEqual(set(projected), {row['agent_id'] for row in assignments})
                for row in assignments:
                    actual = projected[row['agent_id']]
                    self.assertEqual(actual['task_instructions'], row['instruction'])
                    self.assertEqual(actual['input_anchor_id'], row['input_ids'][0])
                    self.assertEqual({identity for identity, enabled in
                                      actual['optional_inputs'].items() if enabled}, set(row['input_ids']))
                if label == 'omitted-user-input':
                    self.assertNotIn('user_input', recipients)
                    self.assertFalse(projected[PLOT_ARCHITECT]['optional_inputs']['user_input'])
                elif label == 'unknown-alias':
                    self.assertTrue(projected[PLOT_ARCHITECT]['optional_inputs']['unknown'])
                    self.assertNotIn('unknown', offered['input_ids'])
                elif label == 'missing-reviewer':
                    self.assertNotIn(PLOT_ARCHITECT, projected)
                    self.assertEqual(recipients['reference_1'], CHARACTER_CUSTODIAN)
                else: self.assertIn(LEAD_ORCHESTRATOR, projected)
                if label == 'missing-reviewer':
                    proposal = neighbor['agent_action']['task_result']['response_details'][
                        'specialist_consultation_proposal']
                    self.assertEqual(proposal['assignments'][CHARACTER_CUSTODIAN], projected[CHARACTER_CUSTODIAN])
                    self.assertFalse(call.contract.rule_graph.findings(neighbor))
                    decoded = call.contract.decode_response(json.dumps(neighbor))
                    expected = [{'agent_id': PLOT_ARCHITECT, 'instruction': 'Review the input.',
                        'mode': 'review', 'input_ids': ['reference_1'],
                        'review_basis': {'candidate_input_ids': ['reference_1'], 'criteria': 'Review the input.'}},
                        {'agent_id': CHARACTER_CUSTODIAN, 'instruction': 'Review the input.',
                            'mode': 'review', 'input_ids': ['user_input', 'reference_1'],
                            'review_basis': {'candidate_input_ids': ['user_input'], 'criteria': 'Review the input.'}}]
                    self.assertEqual(json.loads(decoded.answer_json)['proposal']['assignments'], expected)
                return frame
            return respond
        for label, text, assignments in cases:
            with self.subTest(label=label):
                conversation_id = self.conversation(label)
                response = _proposal_outcome(assignments, authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))))
                if label in ('duplicate-specialist', 'duplicate-input'): response = duplicate_control(label)
                else: response = value_control(label, assignments)
                self.backend.enqueue(response, control_plan=selection_plan("consultation.authoring.review"))
                self.backend.enqueue(response, control_plan=())
                calls = len(self.backend.calls)
                result = await self.runtime.lead_turn(self.session_id, conversation_id, (text + (
                '\nSupplied story facts: Mara wants safety and fears exposure. Review the story direction against '
                'those facts and the exact requested references. You may give bounded story-direction review '
                'judgments; preserve supplied facts and do not write files. Execution requires separate exact '
                'confirmation.')))
                self.assertIs(result.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
                self.assertIs(result.kind, LeadOutcomeKind.ANSWER)
                self.assertEqual(len(self.backend.calls) - calls, 3)
                self.assertFalse(any(type(e.payload) is CollaborationProposal for e in self.history(conversation_id)))
                failures = tuple(e.payload for e in self.history(conversation_id)
                                 if type(e.payload) is CollaborationLeadOutcomeFailurePayload)
                self.assertEqual(len(failures), 1)
                self.assertIn(failures[0].code, {CollaborationLeadOutcomeFailureCode.PROVIDER_RESULT_REJECTED,
                                               CollaborationLeadOutcomeFailureCode.EVIDENCE_VALIDATION_REJECTED})
                self.assertTrue(result.validation_details)
                if label == 'duplicate-input':
                    self.assertEqual(result.validation_details, tuple(
                        prefix + "\n$: duplicate object key"
                        for prefix in ("Original response", "Repair response")))
                if label in rules: self.assertEqual(result.validation_details, tuple(
                        prefix + "\n" + "\n".join(rules[label]) for prefix in ("Original response", "Repair response")))


if __name__ == "__main__":
    unittest.main()
