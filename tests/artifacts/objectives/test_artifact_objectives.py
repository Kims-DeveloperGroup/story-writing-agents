"""Canonical contextual objective history, with real storage and fake providers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from story_writing_agents import document_plan as documents
from unittest import mock

from story_writing_agents import StoryRuntime
from story_writing_agents import conversations as c
from story_writing_agents.agents import PLOT_ARCHITECT
from story_writing_agents.writing_artifacts.catalog import CORE_ARTIFACT_PATHS
from tests.artifacts.objective_fixture import (
    DRAFT,
    OUTLINE,
    ObjectiveCase,
    _native_objective_response,
    digest,
    rewrite_history,
)
from tests.lead_fixtures import preparation_data
from tests.provider_wire_fixture import FixedBusinessFactory as _SourceOnlyFactory, selection_plan
from tests.lead_fixtures import artifact_review as artifact

def _assert_source_only_call(case, call, group):
    from story_writing_agents.agent_context.accounting import canonical_provider_json
    from tests.providers.fixtures.test_provider_schema_spec import check_schema
    case.assertIs(type(call.contract.factory), _SourceOnlyFactory)
    case.assertTrue(call.contract.factory.original.schema_group_protocol)
    case.assertEqual(call.contract.factory.business_group, group)
    case.assertEqual({owner.variant.group_id for owner in call.contract.semantic_index.owners}, {group})
    case.assertIsNone(call.contract.schema_group_phase)
    encoded = canonical_provider_json(call.schema)
    case.assertLessEqual(len(encoded), 524288)
    case.assertEqual(check_schema(json.loads(encoded)), ())


class ArtifactObjectiveContractTests(ObjectiveCase):
    async def test_intent_variants_and_objective_values_are_closed_and_content_safe(self):
        conversation_id, _ = await self.start()
        facts = self.objective(conversation_id).facts
        self.assertNotIn(facts.request, repr(facts))
        self.assertEqual(tuple(c.LeadObjectiveAction), (c.LeadObjectiveAction.START, c.LeadObjectiveAction.CONTINUE, c.LeadObjectiveAction.CANCEL))
        valid = c.LeadObjectiveIntent(c.LeadObjectiveAction.START, request="Synthetic", target_paths=(OUTLINE,), next_step=c.ArtifactObjectiveNextStep.CLARIFY)
        for change in ({"action": "start"}, {"target_paths": ()}, {"target_paths": ("../escape.md",)}, {"target_paths": (OUTLINE, OUTLINE)}, {"objective_id": "provider_owned"}):
            with self.subTest(change=change), self.assertRaises((TypeError, ValueError)):
                replace(valid, **change)
        continuation = c.LeadObjectiveIntent(c.LeadObjectiveAction.CONTINUE, objective_id=facts.objective_id, next_step=c.ArtifactObjectiveNextStep.PREPARE)
        with self.assertRaises(ValueError):
            replace(continuation, request="Rewrite immutable origin")
        with self.assertRaises(ValueError):
            c.LeadObjectiveIntent(c.LeadObjectiveAction.CANCEL, objective_id=facts.objective_id, next_step=c.ArtifactObjectiveNextStep.CLARIFY)
        plan = self.objective(conversation_id).document_plan
        self.assertIsNotNone(plan)
        self.assertEqual(plan.goal_objective_id, facts.objective_id)
        self.assertEqual(plan.goal_facts_digest, documents.document_value_digest(asdict(facts)))
        self.assertEqual(tuple(node.target_path for node in plan.nodes), facts.target_paths)
        self.assertEqual(plan.remaining_target_paths, ())
        writing = next(event.payload for event in self.history(conversation_id) if type(event.payload) is c.CollaborationProposal)
        self.assertIsNotNone(writing.document_node)
        self.assertEqual(writing.document_node.plan_ref, plan.ref)
        self.assertEqual(writing.document_node.node_id, plan.nodes[0].node_id)
        draft_dispatches = tuple(event.payload for event in self.history(conversation_id)
            if type(event.payload) is c.CollaborationAssignmentDispatchPayload and event.payload.assignment.mode.value == "draft")
        self.assertEqual(tuple(dispatch.assignment.specialist_id for dispatch in draft_dispatches), (PLOT_ARCHITECT,))
        written_view = next(view for view in self.runtime.inspect_document_plans(self.session_id) if view.plan.ref == plan.ref)
        self.assertEqual(written_view.current_node_id, writing.document_node.node_id)
        self.assertIsNot(written_view.nodes[0].state, c.DocumentNodeState.COMPLETE)
        self.assertEqual(written_view.nodes[0].completion_event_ids, ())
        event = next(event for event in self.history(conversation_id)
                     if isinstance(event.payload, (c.ArtifactObjectivePayload, c.ArtifactObjectivePayloadV2))
                     and event.payload.facts == facts and event.payload.document_plan == plan)
        self.assertEqual(c.decode_collaboration_event(c.encode_collaboration_event(event)).payload.document_plan, plan)
        arguments = dict(plan_id=plan.ref.plan_id, plan_revision=plan.ref.plan_revision,
            goal_objective_id=plan.goal_objective_id, goal_facts_digest=plan.goal_facts_digest,
            nodes=plan.nodes, remaining_target_paths=plan.remaining_target_paths,
            planning_goal=plan.planning_goal, unresolved_target=plan.unresolved_target)
        for changes in ({"goal_objective_id": "foreign_objective"},
                        {"goal_facts_digest": documents.document_value_digest("foreign origin")},
                        {"remaining_target_paths": ("manuscript/unrequested.md",)}):
            foreign = documents.DocumentPlan.create(**{**arguments, **changes})
            with self.assertRaises(ValueError): replace(event.payload, document_plan=foreign)

    async def test_v1_objective_wire_round_trips_without_changing_legacy_bytes(self):
        conversation_id, _ = await self.start()
        events = self.history(conversation_id)
        event = next(e for e in events if isinstance(e.payload, c.ArtifactObjectivePayload))
        wire = c.encode_collaboration_event(event)
        self.assertIn(b'"payload_type":"artifact_objective_v1"', wire)
        self.assertEqual(c.decode_collaboration_event(wire), event)
        self.assertEqual(c.encode_collaboration_event(c.decode_collaboration_event(wire)), wire)
        original = tuple(c.encode_collaboration_event(e) for e in events)
        await self.prepare(conversation_id)
        self.assertEqual(tuple(c.encode_collaboration_event(e) for e in self.history(conversation_id)[:len(events)]), original)
        value = json.loads(wire)
        value["payload"]["extra_authority"] = True
        with self.assertRaises((TypeError, ValueError)):
            c.decode_collaboration_event(json.dumps(value).encode())

    async def test_history_rejects_foreign_or_changed_origin_predecessor_sources_and_targets(self):
        conversation_id, _ = await self.start()
        await self.prepare(conversation_id)
        events = self.history(conversation_id)
        transition = [e for e in events if isinstance(e.payload, c.ArtifactObjectivePayload)][-1]
        payload = transition.payload
        for facts in (replace(payload.facts, origin_user_event_id="foreign_user"),
                      replace(payload.facts, request="changed origin"),
                      replace(payload.facts, target_paths=("core_documents/narrative_rules.md",))):
            with self.assertRaisesRegex(ValueError, "document plan differs from its exact immutable original goal"):
                replace(payload, facts=facts)
        # Omit the optional declaration to reach the independent durable-facts replay guard.
        bad_payloads = [replace(payload, previous_objective_event_id="not_the_predecessor"),
            replace(payload, document_plan=None, facts=replace(payload.facts, origin_user_event_id="foreign_user")),
            replace(payload, document_plan=None, facts=replace(payload.facts, request="changed origin")),
            replace(payload, document_plan=None, facts=replace(payload.facts, target_paths=("core_documents/narrative_rules.md",))),
            replace(payload, draft_sources=(replace(payload.draft_sources[0], content_digest=digest("altered")),)),
            replace(payload, candidate_binding=replace(payload.candidate_binding, candidate_event_id="foreign_candidate")),
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                c.project_collaboration_history(rewrite_history(events, transition.event_id, payload=payload))
        with self.assertRaises(ValueError):
            replace(transition.payload.facts, offered_draft_sources=(c.ArtifactDraftSource("another_conversation", "draft", digest(DRAFT)),))

    async def test_question_and_synthesis_sources_preserve_exact_whole_message_digests(self):
        message = "초안\r\n" + DRAFT + "\nApprove this whole message?"
        question = "확인\r\nWhich consequence should close the outline?"
        conversation_id, _ = await self.clarify(message=question)
        question_event = next(e for e in reversed(self.history(conversation_id))
                              if isinstance(e.payload, c.CollaborationLeadJudgmentPayload))
        historical = rewrite_history(self.history(conversation_id), question_event.event_id,
            payload=replace(question_event.payload, authoring_scope=None))
        historical_wire = c.encode_collaboration_event(historical[question_event.sequence - 1])
        self.assertNotIn(b'"authoring_scope"', historical_wire)
        self.assertEqual(c.encode_collaboration_event(c.decode_collaboration_event(historical_wire)), historical_wire)
        self.assertEqual(c.project_collaboration_history(historical).offered_draft_sources[-1].content_digest, digest(question))
        await self.start(conversation_id, message=message,
            objective_id=self.objective(conversation_id).facts.objective_id, native_continuation=True)
        sources = self.projection(conversation_id).offered_draft_sources
        self.assertEqual(sources[-1].content_digest, digest(message))
        self.assertNotEqual(sources[-1].content_digest, digest(message.replace("\r\n", "\n")))
        prepared = await self.prepare(conversation_id, text=message)
        reviewed = await self.review(prepared)
        events = self.history(conversation_id)
        syntheses = [e for e in events if isinstance(e.payload, c.CollaborationLeadSynthesisPayload)]
        self.assertTrue(syntheses)
        source_by_id = {s.event_id: s for s in self.projection(conversation_id).offered_draft_sources}
        for event in syntheses:
            self.assertEqual(source_by_id[event.event_id].content_digest, digest(event.payload.message))
        self.assertIsNotNone(reviewed.artifact_application_request)
        self.assert_unbuilt_outline_targets(conversation_id)
        self.assertNotIn(prepared.turn_id, source_by_id)

    async def test_empty_continuation_retains_selection_and_cancel_is_terminal(self):
        from story_writing_agents.lead_preparation import call_rule_factory
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        factory, enqueue = call_rule_factory.lead_call_contract_factory, self.backend.enqueue
        source_front_flags, source_enqueues = [], []
        def source_factory(**values):
            if values["stage"] == "lead.front":
                source_front_flags.append(values["schema_group_protocol"])
                if values["schema_group_protocol"]:
                    self.assertIn(len(source_front_flags), (1, 2, 4))
                    original = factory(**values)
                    group = 'consultation.authoring.content' if len(source_front_flags) == 1 else 'prepare.artifact'
                    return _SourceOnlyFactory(original, group)
                else:
                    self.assertIn(len(source_front_flags), (3, 5))
            return factory(**values)
        def source_enqueue(*responses, **values):
            ordinal = len(source_enqueues)
            source_enqueues.append(ordinal)
            if ordinal in (0, 1, 3):
                self.assertEqual(tuple((cursor, phase) for cursor, phase, _response in values["control_plan"]), ((0, LeadGroupPhase.SELECT),))
                values = {**values, "control_plan": ()}
            else:
                self.assertIn(ordinal, (2, 4))
                self.assertNotIn("control_plan", values)
            return enqueue(*responses, **values)
        source_call_start = len(self.backend.calls)
        with (mock.patch.object(call_rule_factory, "lead_call_contract_factory", new=source_factory),
              mock.patch.object(self.backend, "enqueue", new=source_enqueue)):
            conversation_id, _ = await self.start()
            self.assertEqual(len(self.backend.calls) - source_call_start, 3)
            first = await self.prepare(conversation_id)
            self.assertEqual(len(self.backend.calls) - source_call_start, 5)
            selected = self.objective(conversation_id).draft_sources
            await self.runtime.decide_lead_step(preparation_data.lead_confirmation_decision(first, c.CollaborationConfirmationDecision.REJECT))
            second = await self.prepare(conversation_id, select=False)
            self.assertEqual(len(self.backend.calls) - source_call_start, 7)
            self.assertEqual(self.objective(conversation_id).draft_sources, selected)
        self.assertIs(call_rule_factory.lead_call_contract_factory, factory)
        self.assertEqual(self.backend.enqueue, enqueue)
        self.assertEqual(source_front_flags, [True, True, False, True, False])
        self.assertEqual(source_enqueues, [0, 1, 2, 3, 4])
        requests = [event.payload for event in self.history(conversation_id) if type(event.payload) is c.LeadRecommendationRequestPayload]
        self.assertEqual(len(requests), 2)
        for prepared, request in zip((first, second), requests):
            basis = prepared.proposal.basis.authoring_admission
            self.assertEqual(replace(basis, scope_digest=request.basis.authoring_admission.scope_digest), request.basis.authoring_admission)
            self.assertEqual(prepared.proposal.authoring_scope.schema_version, 3)
            self.assertEqual(basis.scope_digest, 'sha256:' + hashlib.sha256(json.dumps(asdict(prepared.proposal.authoring_scope),
                ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest())
            self.assertEqual(sum(source.kind is c.CollaborationInputKind.USER_INPUT for source in request.basis.inputs), 1)
        for index, group in ((0, 'consultation.authoring.content'), (3, 'prepare.artifact'), (5, 'prepare.artifact')):
            _assert_source_only_call(self, self.backend.calls[source_call_start + index], group)
        self.assertEqual(tuple(self.backend.calls[source_call_start + index].contract.schema_group_phase for index in (0, 3, 4, 5, 6)), (None,) * 5)
        objective_id = self.objective(conversation_id).facts.objective_id
        self.backend.enqueue(lambda call, _provider: _native_objective_response(call, response_type='answer',
            message='Objective cancelled.', scope=preparation_data.lead_fixture_authoring_scope(call),
            update={'update_type': 'cancel_request', 'document_change_request_id': objective_id},
            branch='lead-response-v8:family:0', selection_group='answer.workflow'),
                             control_plan=selection_plan("answer.workflow"))
        cancel_call_start = len(self.backend.calls)
        cancel_event_start = len(self.history(conversation_id))
        cancelled = await self.runtime.lead_turn(self.session_id, conversation_id, "Cancel this writing objective.")
        selects = [call for call in self.backend.calls[cancel_call_start:] if call.contract.group_workflow is not None and call.contract.group_workflow.phase.value == "select"]
        current = selects[-1] if selects else None
        diagnostic = None if current is None else {
            "catalog_group_ids": current.contract.group_workflow.catalog.group_ids,
            "result_contract_id": current.payload["response_contract"]["result_contract_id"],
            "remaining_provider_calls": current.contract.offers.remaining_provider_calls,
        }
        self.assertIs(self.objective(conversation_id).state, c.ArtifactObjectiveState.CANCELLED, diagnostic)
        self.assertEqual(tuple(call.contract.schema_group_phase for call in self.backend.calls[cancel_call_start:]), (LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE))
        self.assertEqual(len(preparation_data.submitted_calls(self.history(conversation_id)[cancel_event_start:])), 2)
        before = self.objective(conversation_id)
        bad = self.question(intent={"action": "continue", "objective_id": objective_id, "next_step": "clarify", "draft_source_event_ids": []})
        self.backend.enqueue(bad, control_plan=selection_plan("question.authoring"))
        self.backend.enqueue(bad, control_plan=())
        await self.runtime.lead_turn(self.session_id, conversation_id, "Try the closed ID.")
        self.assertEqual(self.objective(conversation_id), before)
        self.assertEqual([event.payload for event in self.history(conversation_id) if type(event.payload) is c.LeadRecommendationRequestPayload], requests)

    async def test_projection_retains_satisfaction_across_later_apply_commit_cycles(self):
        conversation_id, _ = await self.start()
        applied = await self.apply(await self.review(await self.prepare(conversation_id)))
        satisfied = self.objective(conversation_id)
        self.assertIs(satisfied.state, c.ArtifactObjectiveState.SATISFIED)
        await self.reject_commit(applied)
        next_review = await self.review(await self.prepare(conversation_id, new=True, attached=True, text=DRAFT + "Second revision.\n"))
        self.assert_unbuilt_outline_targets(conversation_id)
        await self.apply(next_review, c.ArtifactApplicationDecisionKind.REJECT)
        self.assertEqual(self.projection(conversation_id).artifact_objectives[0], satisfied)
        self.assertIs(self.objective(conversation_id).state, c.ArtifactObjectiveState.OPEN)

    async def test_objective_history_round_trips_through_filesystem_sqlite_and_archive(self):
        from story_writing_agents.conversation_storage import ConversationStorageBackend, ConversationStorageCapability, WorkspaceConversationStorageMutationCoordinator
        from story_writing_agents.conversation_storage.migration import transfer_conversation_storage, ConversationStorageTransferOutcome
        from story_writing_agents.conversation_storage.sqlite import provision_sqlite_conversation_storage, compose_sqlite_conversation_storage
        from story_writing_agents.conversation_storage.archive import serialize_conversation_archive, deserialize_conversation_archive
        from tests.conversation_archive_fixture import archive_conversation, archive_from_conversations
        conversation_id, _ = await self.start()
        reviewed = await self.review(await self.prepare(conversation_id))
        applied = await self.apply(reviewed)
        request = applied.commit_request
        self.assertIsNotNone(request, applied.message)
        self.assertIsNotNone(request.candidate.qualification_digest)
        rejected = await self.reject_commit(applied)
        self.assertIs(rejected.outcome.outcome, c.StoryCommitOutcomeKind.REJECTED)
        before = self.history(conversation_id)
        plans_before = self.projection(conversation_id).document_plans
        self.assertTrue(plans_before)
        self.assertEqual(plans_before[-1].plan, self.objective(conversation_id).document_plan)
        from story_writing_agents.interactive_terminal._collaboration_view import project_lead_confirmation
        from tests.known_result_finalization_fixture import seed_narrative_rule_impact, seed_reviewed_artifact

        rules_path = artifact.ARTIFACT_FIXTURE_RULES_PATH
        self.workspace.path(rules_path).write_text("Use omniscient narration.\n", encoding="utf-8")
        distant_path = "manuscript/part-09/epilogue.md"
        self.workspace.path(distant_path).parent.mkdir(parents=True)
        self.workspace.path(distant_path).write_text("Mara closes the archive and leaves by the bridge.\n", encoding="utf-8")
        repair_conversation = self.conversation("Retain conditional Apply history")
        authoring_selection = await seed_narrative_rule_impact(self, "Adopt restrained close-third narration.")
        impact_ref = authoring_selection.impact
        self.assertIsNotNone(impact_ref)
        impact_history = self.history(impact_ref.conversation_id)
        impact = dict(self.runtime.inspect_narrative_rule_impacts(self.session_id))[impact_ref]
        self.assertIsNone(impact.basis.candidate)
        distant, = (finding for finding in impact.findings if finding.pair == (rules_path, distant_path))
        self.assertEqual({read.document.path for read in distant.reads}, {rules_path, distant_path})
        decision_turn = await seed_reviewed_artifact(
            self, repair_conversation, (("replace", rules_path, "Use close-third narration.\n"),),
            extra_core_evidence=tuple(CORE_ARTIFACT_PATHS),
            discrepancy_pair=(rules_path, OUTLINE),
            narrative_rule_revision=authoring_selection,
        )
        self.assertIsNotNone(decision_turn.artifact_application_request, decision_turn.message)
        disclosed, = decision_turn.artifact_application_request.conditional.issues
        summary = project_lead_confirmation(decision_turn)["summary"]
        field, = (item for item in summary if item.label == f"{rules_path} → {OUTLINE}")
        self.assertIn(disclosed.condition.discrepancy, field.value)
        self.assertIn(disclosed.condition.action, field.value)
        accepted = await self.apply(decision_turn)
        self.assertIs(accepted.outcome.outcome, c.ArtifactApplicationOutcomeKind.APPLIED)
        self.assertIsNone(accepted.commit_request)
        self.assertEqual(self.runtime.inspect_narrative_rule_impacts(self.session_id), ())
        repair_events = self.history(repair_conversation)
        expected_work = self.runtime.inspect_synchronization_repair(self.session_id)
        self.assertEqual(len(expected_work), 1)
        archive = archive_from_conversations(
            archive_conversation(session_id=self.session_id, conversation_id=conversation_id, events=before),
            archive_conversation(session_id=self.session_id, conversation_id=repair_conversation, events=repair_events),
            archive_conversation(session_id=self.session_id, conversation_id=impact_ref.conversation_id, events=impact_history),
        )
        wire = serialize_conversation_archive(archive)
        self.assertEqual(serialize_conversation_archive(deserialize_conversation_archive(wire)), wire)
        coordinator = WorkspaceConversationStorageMutationCoordinator(self.control_workspace)
        with coordinator.borrow(timeout_seconds=2.0) as lease:
            result = provision_sqlite_conversation_storage(self.control_workspace, lease=lease)
        self.assertIs(result.capability, ConversationStorageCapability.READY)
        transferred = transfer_conversation_storage(self.control_workspace, source_backend=ConversationStorageBackend.FILESYSTEM, destination_backend=ConversationStorageBackend.SQLITE)
        self.assertIs(transferred.outcome, ConversationStorageTransferOutcome.COMPLETED)
        services = compose_sqlite_conversation_storage(self.control_workspace)
        after = services.event_store.read(self.session_id, conversation_id)
        self.assertEqual(after, before)
        self.assertEqual(tuple(c.encode_collaboration_event(e) for e in after), tuple(c.encode_collaboration_event(e) for e in before))
        restored = c.project_collaboration_history(after)
        self.assertEqual(restored, self.projection(conversation_id))
        self.assertEqual(restored.document_plans, plans_before)
        self.assertEqual(restored.current_story_commit_request, request)
        self.assertEqual(restored.current_story_commit_result, rejected.outcome)
        after_repair = services.event_store.read(self.session_id, repair_conversation)
        self.assertEqual(after_repair, repair_events)
        self.assertEqual(services.event_store.read(self.session_id, impact_ref.conversation_id), impact_history)
        restarted = StoryRuntime(self.control_workspace, self.backend, conversation_storage_services=services)
        self.assertEqual(restarted.inspect_narrative_rule_impacts(self.session_id), ())
        self.assertEqual(restarted.inspect_synchronization_repair(self.session_id), expected_work)
        restored_repair = restarted.inspect_lead_collaboration(self.session_id, repair_conversation)
        self.assertIs(restored_repair.next_safe_action, c.CollaborationNextAction.CONTINUE_SYNCHRONIZATION_REPAIR)
        self.assertEqual(restored_repair.current_artifact_application_request.conditional, accepted.request.conditional)
        self.assertEqual(restored_repair.current_artifact_application_result, accepted.outcome)

    async def test_readable_and_session_context_include_objectives_without_new_records(self):
        from story_writing_agents.agent_context.sources.session_history import SessionHistorySourceAdapter
        conversation_id, _ = await self.start()
        before = self.history(conversation_id)
        readable = c.project_collaboration_readable_history(before)
        objective_record = next(item for item in readable if isinstance(item.payload, c.ArtifactObjectivePayload))
        self.assertEqual({field.key: field.text for field in objective_record.fields}, {
            c.CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_REQUEST: (
                "Draft core_documents/global_outline.md from this brief: a lantern "
                "vanishes, its keeper is found, and it returns. Invent scene transitions and supporting dialogue; preserve the supplied brief facts."
            ),
            c.CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_ACTION: "start",
            c.CollaborationReadableFieldKey.ARTIFACT_OBJECTIVE_NEXT_STEP: "consult",
        })
        services = self.runtime.conversation_storage_services
        snapshot = SessionHistorySourceAdapter(services.catalog, services.event_store, self.session_id).capture()
        value = snapshot.delivery()
        self.assertIn(self.objective(conversation_id).facts.objective_id, json.dumps(value, default=str))
        self.assertNotIn("apply_authorized", json.dumps(c.artifact_objective_context(self.projection(conversation_id))))
        self.assertEqual(self.history(conversation_id), before)
