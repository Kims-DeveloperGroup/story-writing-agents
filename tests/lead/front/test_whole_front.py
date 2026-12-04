"""End-to-end Whole Front schema and provider contract test."""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace

from story_writing_agents import orchestrator as orchestrator_module
from story_writing_agents import provider_response_mapping as wire
from story_writing_agents.agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, PLOT_ARCHITECT, SPECIALIST_IDS
from story_writing_agents.conversations import COLLABORATION_VISIBLE_TEXT_MAX_UTF8_BYTES
from story_writing_agents.lead_preparation import collaboration_response_contracts, response_rules
from story_writing_agents.lead_provider_contracts import LeadContractError, LeadProviderConstraints, canonical_assignments, canonical_scope
from story_writing_agents.structured_output_validation import DomainValidationRule as Rule
from story_writing_agents.structured_output_validation import diagnose_json_text, failure_issues
from tests.lead_fixtures import runtime_setup
from tests.lead_fixtures.preparation_data import (
    discussion_reply as _discussion_reply,
    live_task as _live_task,
    visible_outcome as _visible_outcome,
)
from tests.provider_wire_fixture import (
    assert_guidance,
    assert_schema_descriptions,
    finite_fixture_read_selection,
    fixture_schema_node,
    indexed_response,
    lead_fixture_bound_scope,
    lead_fixture_scope,
    lead_fixture_scope_record,
    offered_fixture_bindings,
    result as wire_result,
    selection_plan,
)


class LeadOutcomeAndProposalTests(runtime_setup.LeadOrchestrationTestCase):
    async def test_front_schema_is_minimal_closed_and_provider_strict(self) -> None:
        from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF
        pending_assessment = {'status': 'needs_information', 'foundations': [], 'direction': None,
            'creative_scope': None, 'allowed_creative_actions': [], 'protected_constraints': [],
            'decisions': [], 'missing_information': ['Choose the substantive direction.'],
            'rationale': 'The workflow request supplies no creative permission.'}
        from story_writing_agents.provider_schema_projection import require_schema_projection
        from story_writing_agents.provider_message_catalog import WireShapeError
        from story_writing_agents.structured_output_validation import SchemaRules

        conversation_id = self.conversation("Minimal schema"); self.backend.enqueue(_visible_outcome("answer"), control_plan=selection_plan("answer.workflow"))
        from story_writing_agents.agent_context.invocation.context_execution import AgentContextService
        from unittest import mock; front_results = []; original_invoke = AgentContextService.invoke; front_failures = []
        async def retain_front_authority(service, *args, **kwargs):
            try:
                result = await original_invoke(service, *args, **kwargs)
            except Exception as error:
                import traceback
                code = getattr(error, 'code', None); code = getattr(code, 'value', code)
                if (type(code) not in (str, int, bool, type(None)) or (type(code) is str and len(code) > 128)): code = None
                frames = tuple((frame.filename.rsplit('/', 1)[-1], frame.name, frame.lineno) for frame in traceback.extract_tb(error.__traceback__, limit=-8))
                schema_metrics = None; trace = error.__traceback__
                while trace is not None and trace.tb_next is not None:
                    trace = trace.tb_next
                if trace is not None and trace.tb_frame.f_code is SchemaRules.provider_schema_value.__code__:
                    values = trace.tb_frame.f_locals; rules, schema_root, sizer = (values.get(name) for name in ('self', 'root', 'encoded_size'))
                    if (type(rules) is SchemaRules and type(schema_root) is dict and inspect.isfunction(sizer)
                            and sizer.__code__.co_name == 'encoded_size'
                            and sizer.__globals__ is SchemaRules.provider_schema_value.__globals__
                            and any(sizer.__code__ is item for item in trace.tb_frame.f_code.co_consts)):
                        from tests.providers.fixtures.test_provider_schema_spec import check_schema
                        schema_metrics = (sizer(schema_root), rules.maximum_bytes, tuple(sorted({rule for _, rule in check_schema(schema_root)})[:32]))
                front_failures.append((type(error).__module__, type(error).__name__, code, frames, schema_metrics))
                raise
            front_results.append(result)
            return result
        with mock.patch.object(AgentContextService, 'invoke', retain_front_authority):
            outcome = await self.runtime.lead_turn( self.session_id, conversation_id, "Explain collaboration workflow.\nLiteral synthetic USER grounds for separately declared authoring fixtures:\n" + _ADMISSION_BRIEF + "\nExplain workflow only now; do not draft or dispatch.")
        self.assertTrue(self.backend.calls, (outcome, front_failures)); self.assertEqual(len(self.backend.calls), 2, (outcome, front_failures))
        def plain(value):
            if isinstance(value, Mapping): return {key: plain(item) for key, item in value.items()}
            return [plain(item) for item in value] if type(value) in (tuple, list) else value
        from tests.providers.fixtures.test_provider_schema_spec import check_schema
        from collections import Counter
        from types import SimpleNamespace
        from story_writing_agents.lead_provider_contracts import LeadResultContractOwner
        from story_writing_agents.lead_schema_groups import ( LEAD_SCHEMA_GROUPS, LeadGroupRequestBasis, SchemaGroupControlOwner, LeadGroupPhase)
        group_contexts, typed_groups = {}, set(); semantic_examples = {}
        expected_groups = {"answer.workflow", "answer.observed_facts", "question.workflow", "question.authoring",
            "question.review_only", "critique.workflow", "prepare.artifact", "prepare.consultation.authoring",
            "prepare.consultation.review_only", "consultation.authoring.content", "consultation.authoring.review",
            "consultation.review_only", "artifact.changes", "premise.analysis", "readiness.core_documents"}
        self.assertEqual({group.group_id for group in LEAD_SCHEMA_GROUPS}, expected_groups)
        for group in LEAD_SCHEMA_GROUPS:
            self.assertEqual(set(group.card()), {"group_id", "definition", "selection_criteria", "result_effect"}); self.assertTrue(all(group.card().values()))
        def require_census(bound, expected_families):
            from collections import Counter
            from story_writing_agents.agent_context.manifest import ContextSourceKind
            self.assertEqual({bound.factory.rule_seed.contract_id + ':family:' + str(item.owner.variant.logical_root)
                              for item in bound.semantic_index.contracts if type(item.owner) is LeadResultContractOwner}, expected_families)
            pairs = dict(bound.outer_inner_schema_ids); self.assertEqual(set(pairs), set(bound.action_index.expected_schema_ids))
            actions = Counter((item.owner.rules.literal_at(('action_type',)), item.owner.rules.property_names()) for item in bound.action_index.contracts)
            signatures = {'search': ('search_context', ('action_type', 'queries')),
                          'read': ('read_context', ('action_type', 'read_handles')),
                          'answer': ('submit_result', ('action_type', 'task_result'))}
            offers = bound.eligibility_offers; physical_results = len(bound.semantic_index.expected_schema_ids)
            expected = Counter({signatures[name]: (physical_results if name == 'answer' else 1) for name in offers.allowed_actions})
            if ('search' in offers.allowed_actions
                    and ContextSourceKind.WRITING_ARTIFACT in offers.search_source_kinds):
                expected['search_context', ('action_type', 'artifact_directory_prefix', 'queries')] = 1
            self.assertEqual(actions, expected)
            self.assertEqual(Counter(value for value in pairs.values() if value is not None), Counter(bound.semantic_index.expected_schema_ids))
            self.assertEqual(sum(value is None for value in pairs.values()), sum(total for (action, _), total in expected.items() if action != 'submit_result'))
        docs = tuple("core_documents/" + name + ".md" for name in ("global_outline", "part_outlines", "character_sheets", "narrative_rules"))
        logical_optional_fields, native_schemas = set(), {}
        def require_current_native(binding, exported=None):
            full_schema = plain(binding.schema_value() if exported is None else exported); native_schemas[id(binding)] = full_schema
            self.assertEqual(check_schema(full_schema), ()); action_schema = fixture_schema_node( full_schema, full_schema["properties"]["agent_action"])
            branches = (fixture_schema_node(full_schema, branch) for branch in action_schema["anyOf"])
            result_schemas = tuple(fixture_schema_node(full_schema, branch["properties"]["task_result"])
                for branch in branches if fixture_schema_node(full_schema, branch["properties"]["action_type"]).get("enum")
                == ["submit_result"] )
            result_index = binding.semantic_index
            family_by_id = {member.schema_id: member.owner.variant.group_id for member in result_index.contracts if type(member.owner) is LeadResultContractOwner}
            scope_profiles = {f'lead-response-v8:family:{number}': ('task_scope', 'object') for number in range(8)}
            scope_profiles.update({f'lead-response-v8:family:{number}': ('writing_task_scope', 'null') for number in (9, 10)})
            scope_profiles.update({f'lead-response-v8:family:{number}': ('task_scope', 'object') for number in (11, 12, 13)})
            schema_by_id = {fixture_schema_node(full_schema, schema['properties']['schema_id'])['enum'][0]: schema
                            for schema in result_schemas
                            if fixture_schema_node(full_schema, schema['properties']['schema_id'])['enum'][0] in family_by_id}
            self.assertEqual(set(schema_by_id), set(family_by_id)); self.assertEqual(len(result_schemas), len(result_index.contracts))
            def native_leaves(node):
                node = fixture_schema_node(full_schema, node)
                if 'anyOf' in node:
                    for alternative in node['anyOf']: yield from native_leaves(alternative)
                else: yield node
            for schema_id, schema in schema_by_id.items():
                family = binding.factory.rule_seed.contract_id + ':family:' + str(result_index.select(schema_id).owner.variant.logical_root)
                self.assertEqual(set(schema['required']), {'schema_id', 'response_type', 'response_text', 'response_details'})
                self.assertEqual(set(schema['properties']), set(schema['required']))
                if binding.prepared_compilation is not initial_plan: continue
                scope_field, scope_type = scope_profiles[family]; details = fixture_schema_node(full_schema, schema['properties']['response_details'])
                for branch in native_leaves(details):
                    self.assertEqual(branch['type'], 'object'); self.assertIn(scope_field, branch['required'])
                    if family == 'lead-response-v8:family:11':
                        self.assertIn('preliminary_review', branch['required'])
                    elif family in {'lead-response-v8:family:12', 'lead-response-v8:family:13'}:
                        for allocation in native_leaves(branch['properties']['specialist_consultation_proposal']):
                            self.assertIn('stage_plan', allocation['required'])
                    scope_choices = tuple(native_leaves(branch['properties'][scope_field])); self.assertTrue(scope_choices)
                    for scope_choice in scope_choices: self.assertEqual(scope_choice['type'], scope_type)
            logical_schema = plain(result_index.rule_graph.schema_value()); encoded = json.dumps(logical_schema, separators=(",", ":"))
            self.assertLessEqual(max(len(member.rule_graph.canonical_bytes) for member in result_index.contracts), 64 * 1024)
            authoring_groups = ('prepare.artifact', 'prepare.consultation.authoring', 'consultation.authoring.content', 'consultation.authoring.review', 'artifact.changes')
            consultation_groups = ('consultation.authoring.content', 'consultation.authoring.review', 'consultation.review_only')
            null_slots = {"response_details." + key: owners for key, owners in (
            ("planning_target", ("question.workflow", "question.authoring", "question.review_only")),
                ("writing_task_scope", ('premise.analysis', 'readiness.core_documents')),
                ("authoring_assessment", ()),
                ("authoring_assessment.direction", authoring_groups),
                ("authoring_assessment.creative_scope", authoring_groups),
                ("specialist_consultation_proposal.shared_premises.*.selected_premise", consultation_groups),
                ("specialist_consultation_proposal.stage_plan.agreed_direction", consultation_groups),
                ("core_document_assessment.document_judgments.*.document_read_source_id", ('readiness.core_documents',)),
            )}
            document_map = ("response_details", "core_document_assessment", "document_judgments")
            assignment_paths = tuple( ("response_details", "specialist_consultation_proposal", "assignments", agent)
                for agent in ("plot_architect", "character_custodian", "execution_specialist"))
            basis_paths = tuple(path + ("review_basis",) for path in assignment_paths)
            basis_types = {"review_content": "object", "draft_content": "null", "assess_constraints": "null", "analyze_premise": "null"}
            def resolve_arm_field(node, refs):
                self.assertIsInstance(node, Mapping)
                while "$ref" in node:
                    ref = node["$ref"]
                    self.assertTrue(isinstance(ref, str) and ref.startswith("#/$defs/"))
                    name = ref.removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
                    self.assertTrue(name in definitions and name not in refs)
                    refs += (name,)
                    node = definitions[name]; self.assertIsInstance(node, Mapping)
                return node
            def assert_strict(node, owner=None, path=(), refs=(), basis_mode=None, *, native=True):
                if isinstance(node, Mapping):
                    self.assertNotIn("null", node)
                    if node.get("type") == "array": self.assertIs(type(node.get("minItems")), int)
                    if node.get("type") == "object":
                        if path[-3:] == ("response_details", "specialist_consultation_proposal", "stage_plan"):
                            self.assertIn("expected_result", node["required"])
                        else:
                            self.assertNotIn("expected_result", node["properties"])
                        self.assertLessEqual(set(node["required"]), set(node["properties"]))
                        if native: self.assertEqual(set(node["required"]), set(node["properties"]))
                        else:
                            optional = set(node["properties"]) - set(node["required"])
                            self.assertLessEqual(optional, {"document_change_request_update", "document_change_request_id"}); logical_optional_fields.update(optional)
                        self.assertIs(node["additionalProperties"], False)
                    if (owner is not None and path in assignment_paths and node.get("type") == "object"):
                        properties = node["properties"]; self.assertIn("assignment_type", properties); self.assertIn("review_basis", properties)
                        mode_rule = resolve_arm_field(properties["assignment_type"], refs); self.assertEqual(mode_rule.get("type"), "string")
                        modes = mode_rule.get("enum"); self.assertIs(type(modes), list); self.assertEqual(len(modes), 1)
                        basis_mode = modes[0]; self.assertIs(type(basis_mode), str); self.assertIn(basis_mode, basis_types)
                        basis_rule = resolve_arm_field(properties["review_basis"], refs)
                        self.assertEqual(basis_rule.get("type"), basis_types[basis_mode], ("assignment_basis_type", owner, path, basis_mode))
                        if basis_mode == "review_content": self.assertEqual(set(basis_rule["properties"]), {"candidate_input_ids", "criteria"})
                    if "$ref" in node:
                        ref = node["$ref"]
                        self.assertTrue(isinstance(ref, str) and ref.startswith("#/$defs/"))
                        name = ref.removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
                        self.assertTrue(name in definitions and name not in refs); assert_strict(definitions[name], owner, path, refs + (name,), basis_mode, native=native)
                    for name, value in node.get("properties", {}).items():
                        component = "*" if path == document_map and name in docs else name; assert_strict(value, owner, path + (component,), refs, basis_mode, native=native)
                    for key in ("anyOf", "items", "type"):
                        if key in node:
                            child_path = path + ("*",) if key == "items" else path; assert_strict(node[key], owner, child_path, refs, basis_mode, native=native)
                elif isinstance(node, (list, tuple)):
                    for value in node: assert_strict(value, owner, path, refs, basis_mode, native=native)
                elif node == "null" and owner is not None:
                    if path in basis_paths:
                        self.assertIsNotNone(basis_mode, ("assignment_basis_mode", owner, path))
                        self.assertEqual(basis_types[basis_mode], "null", ("assignment_basis_type", owner, path, basis_mode))
                        return
                    self.assertIn(owner, null_slots.get(".".join(path), ()), ("nullable_native_slot", owner, ".".join(path)))
            definitions = logical_schema.get("$defs", {}); assert_strict(logical_schema, native=False)
            definitions = full_schema.get("$defs", {}); assert_strict(full_schema)
            self.assertEqual(len(family_by_id), len(schema_by_id))
            for member in result_index.contracts:
                if member.schema_id in family_by_id: assert_strict(schema_by_id[member.schema_id], family_by_id[member.schema_id])
            for compiled_member in binding.semantic_index.contracts:
                self.assertEqual(compiled_member.rule_graph.maximum_bytes, 65536)
                family_bytes = ( len(json.dumps(plain(compiled_member.rule_graph.schema_value()), separators=(',', ':'), ensure_ascii=False).encode('utf-8')) )
                self.assertLessEqual(family_bytes, 65536, (compiled_member.schema_id, family_bytes))
            self.assertEqual(binding.semantic_index.policy.maximum_schema_bytes, 65536); self.assertEqual(binding.action_index.policy.maximum_schema_bytes, 262144)
            self.assertEqual(binding.rule_graph.maximum_bytes, 524288)
            for budget_index, index_cap in ( (binding.semantic_index, 524288), (binding.action_index, 524288)):
                self.assertEqual(budget_index.policy.maximum_index_schema_bytes, index_cap); self.assertEqual(budget_index.rule_graph.maximum_bytes, index_cap)
                budget_index_bytes = len(json.dumps(plain(budget_index.rule_graph.schema_value()), separators=(',', ':'), ensure_ascii=False).encode('utf-8'))
                self.assertLessEqual(budget_index_bytes, index_cap, budget_index_bytes)
            request_schema_bytes = len(json.dumps(full_schema, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))
            self.assertLessEqual(request_schema_bytes, 524288, request_schema_bytes); binding.require_projection(full_schema)
        def group_control_packet(binding, group):
            control, = (member for member in binding.semantic_index.contracts if type(member.owner) is SchemaGroupControlOwner)
            choices = [name for name in binding.group_stage.catalog.group_ids if binding.schema_group_phase
                       is LeadGroupPhase.SELECT or name != binding.group_workflow.active_selection.group_id]
            self.assertEqual(control.owner.declare_rules().schema_value()["properties"]["group_id"]["enum"], choices)
            outer, = (outer for outer, inner in binding.outer_inner_schema_ids if inner == control.schema_id)
            return {"agent_action": {"schema_id": outer, "action_type": "submit_result", "task_result": {
                "schema_id": control.schema_id, "response_type": control.rule_graph.literal_at(("response_type",)),
                "catalog_id": binding.group_stage.catalog.catalog_id, "group_id": group,
                "selection_reason": "Use the explicitly authored fixture's result meaning."}}}
        def detail_nodes(schema, node):
            node = fixture_schema_node(schema, node); yield node
            for child in (*node.get("properties", {}).values(), *node.get("anyOf", ())):
                yield from detail_nodes(schema, child)
        def require_generation_members(selector, members, current, group):
            self.assertIs(current.prepared_compilation, selector.prepared_compilation)
            binding = current.generation_binding()
            self.assertEqual(len(binding.member_bindings), len(current.semantic_index.contracts) - int(len(current.group_stage.catalog.groups) > 1))
            represented = []
            for outer, inner in binding.member_bindings:
                self.assertEqual(inner.owner.variant.group_id, group)
                self.assertEqual(dict(current.outer_inner_schema_ids)[outer.schema_id], inner.schema_id)
                if current is not call.contract: self.assertNotIn(inner.schema_id, call.contract.semantic_index.expected_schema_ids)
                graph = inner.rule_graph.schema_value()
                identities = {literal for node in detail_nodes(graph, graph)
                    if "variant_id" in node.get("properties", {})
                    for literal in fixture_schema_node(graph, node["properties"]["variant_id"])["enum"]}
                if not identities:
                    identities = {item.branch_key for item in selector.prepared_compilation.semantic_variants
                        if item.group_id == group and item.logical_root == inner.owner.variant.logical_root}
                    self.assertEqual(len(identities), 1, (group, inner.owner.variant.logical_root))
                represented.extend(identities)
            self.assertEqual(Counter(represented), Counter(members[group]), f"{group}: advertised semantic members must survive selected GENERATE")
        def current_group(owner, offers, group):
            key = (owner.rule_seed.contract_id, owner.rule_seed.domain_rules, repr(owner.constraints), offers.offer_digest)
            if key not in group_contexts:
                grouped_owner = replace(owner, schema_group_protocol=True)
                basis = LeadGroupRequestBasis("group-fixture", "group-result", "group-scope")
                selector = grouped_owner.for_offer(offers, request_basis=basis)
                require_current_native(selector)
                self.assertEqual(tuple(type(member.owner) for member in selector.semantic_index.contracts), (SchemaGroupControlOwner,))
                plan = selector.prepared_compilation
                plan.require_provenance()
                members = {name: tuple(item.branch_key for item in plan.semantic_variants if item.group_id == name) for name in expected_groups}
                self.assertEqual(Counter(branch for values in members.values() for branch in values), Counter(item.branch_key for item in plan.semantic_variants))
                self.assertEqual({name for name, values in members.items() if values}, set(selector.group_stage.catalog.group_ids))
                group_contexts[key] = (selector, members, {})
            selector, members, generations = group_contexts[key]
            self.assertEqual(selector.factory.constraints, owner.constraints)
            self.assertEqual(selector.factory.rule_seed, owner.rule_seed)
            if group not in generations:
                record = selector.record_group_control(selector.decode_value(group_control_packet(selector, group)))
                state = selector.group_workflow.accept(record, remaining_calls=1)
                current = selector.factory.for_offer(replace(offers, call_id="group-" + str(len(group_contexts)) + "-" + group,
                    action_index=offers.action_index + 1), request_basis=selector.request_basis, group_workflow=state,
                    prepared_compilation=selector.prepared_compilation)
                require_generation_members(selector, members, current, group)
                require_current_native(current)
                generations[group] = current
            return generations[group]
        def require_group_case(owner, offers, supplied, expected, group, *, logical_root, typed=True, with_frame=False):
            current = current_group(owner, offers, group)
            frame = lead_fixture_response(SimpleNamespace(contract=current), supplied, family=0, logical_root=logical_root)
            self.assertFalse(current.rule_graph.findings(json.loads(frame)), (group, expected))
            semantic_examples.setdefault(group, (current, json.loads(frame), expected))
            if typed and group not in typed_groups:
                self.assertEqual(check_schema(native_schemas[id(current)]), ())
                self._require_fixture_projections(current)
                decoded_group = current.decode_response(frame)
                self.assertIsNone(decoded_group.group_control)
                self.assertEqual(json.loads(decoded_group.answer_json), expected)
                self.assertIs(current.group_workflow.complete( current.generation_binding(), decoded_group.selected_result).phase, LeadGroupPhase.DONE)
                typed_groups.add(group)
            return (current, frame) if with_frame else current
        call, selector_call = self.backend.calls[-1], self.backend.calls[-2]
        self.assertEqual(tuple(item.contract.schema_group_phase for item in (selector_call, call)), (LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE))
        front_selector = selector_call.contract
        initial_plan = front_selector.prepared_compilation
        initial_plan.require_provenance()
        self.assertLessEqual(len(initial_plan.rule_seed.domain_rules), 524288)
        self.assertIs(call.contract.prepared_compilation, initial_plan)
        self.assertEqual(len(front_results), 1)
        front_authorization = front_results[0].authorization
        full_schema = plain(call.schema)
        frozen_variants = initial_plan.semantic_variants
        frozen_families = {front_selector.factory.rule_seed.contract_id + ':family:' + str(item.logical_root) for item in frozen_variants}
        scope_profiles = {f'lead-response-v8:family:{number}': ('task_scope', 'object') for number in range(8)}
        scope_profiles.update({f'lead-response-v8:family:{number}': ('writing_task_scope', 'null') for number in (9, 10)})
        scope_profiles.update({f'lead-response-v8:family:{number}': ('task_scope', 'object') for number in (11, 12, 13)})
        self.assertEqual(frozen_families, set(scope_profiles))
        def frozen_leaves(schema_root, node):
            node = fixture_schema_node(schema_root, node)
            if 'anyOf' in node:
                for alternative in node['anyOf']:
                    yield from frozen_leaves(schema_root, alternative)
            else:
                yield node
        for variant in frozen_variants:
            member_schema = plain(variant.rules.schema_value())
            schema = fixture_schema_node(member_schema, member_schema)
            family = front_selector.factory.rule_seed.contract_id + ':family:' + str(variant.logical_root)
            scope_field, scope_type = scope_profiles[family]
            self.assertLessEqual({'response_type', 'response_text'}, set(schema['required']))
            self.assertLessEqual(set(schema['required']), set(schema['properties']))
            self.assertIn('writing_task_scope', schema['required'])
            if family == 'lead-response-v8:family:11': self.assertIn('preliminary_review', schema['required'])
            if family in {'lead-response-v8:family:12', 'lead-response-v8:family:13'}:
                for allocation in frozen_leaves(member_schema, schema['properties']['specialist_consultation_proposal']):
                    self.assertIn('stage_plan', allocation['required'])
            scope_choices = tuple(frozen_leaves(member_schema, schema['properties']['writing_task_scope']))
            self.assertTrue(scope_choices)
            for scope_choice in scope_choices:
                self.assertEqual(scope_choice['type'], scope_type)
        encoded = '\n'.join(item.rules.canonical_bytes.decode('utf-8') for item in frozen_variants)
        # PRE clauses carry [G] aliases; the actual GEN owns the shared glossary.
        self.assertIn("concrete deliverable and success criteria", json.dumps(full_schema, ensure_ascii=False))
        for metadata in ("correlation", "schema_version", "evidence_status", "evidence_ids", "review_basis", "additional_review_domains"):
            if metadata == 'review_basis':
                self.assertIn(f'"{metadata}"', encoded)
            else:
                self.assertNotIn(f'"{metadata}"', encoded)
        require_current_native(front_selector, selector_call.schema)
        require_current_native(call.contract, call.schema)
        initial_key = (call.contract.factory.rule_seed.contract_id, call.contract.factory.rule_seed.domain_rules,
                       repr(call.contract.factory.constraints), call.contract.offers.offer_digest)
        initial_members = {name: tuple(item.branch_key for item in frozen_variants if item.group_id == name) for name in expected_groups}
        require_generation_members(front_selector, initial_members, call.contract, "answer.workflow")
        group_contexts[initial_key] = (front_selector, initial_members, {"answer.workflow": call.contract})
        from story_writing_agents.structured_output_validation import ( SchemaRules, decode_finite_selection, finite_selection_rule)
        physical = json.loads(_visible_outcome('answer', 'Independent workflow response.')(call, None))
        selected = call.contract.rule_graph.provider_projection(plain(call.schema))
        self.assertEqual(selected.findings(physical), ())
        self.assertEqual(set(physical), {'agent_action'})
        result = physical['agent_action']['task_result']
        expected_scope = {"interpretation": "Inspect the declared synthetic scope.", 'intent': 'authoring', 'activity': 'workflow_guidance', 'paths': [], 'domains': {},
            'roles': [], 'slots': []}
        self.assertEqual(result['response_details'], {'task_scope': expected_scope})
        self.assertEqual(result['response_type'], 'answer')
        self.assertEqual(result['response_text'], 'Independent workflow response.')
        for path in ((), ('agent_action', ), ('agent_action', 'task_result'), ('agent_action', 'task_result',
            'response_details'), ('agent_action', 'task_result', 'response_details', 'task_scope')):
            value = physical
            for key in path: value = value[key]
            for key in value:
                missing = copy.deepcopy(physical); node = missing
                for part in path: node = node[part]
                del node[key]
                self.assertTrue(selected.findings(missing), (path, key))
            foreign = copy.deepcopy(physical); node = foreign
            for part in path: node = node[part]
            node['foreign_field'] = 'private fixture text'
            self.assertTrue(selected.findings(foreign), path)
        for bad in (None, False, 1, '', 'unknown_schema_id'):
            for path in (('agent_action',), ('agent_action', 'task_result')):
                invalid = copy.deepcopy(physical); node = invalid
                for part in path: node = node[part]
                node['schema_id'] = bad
                self.assertTrue(selected.findings(invalid), (path, type(bad)))
        search_call = call if any(member.rule_graph.literal_at(('action_type',)) == 'search_context' for member in call.contract.action_index.contracts) else selector_call
        search_bound = search_call.contract
        action_packet = physical if search_call is call else group_control_packet(front_selector, "answer.workflow")
        action_projection = selected if search_call is call else front_selector.rule_graph
        search_id, _ = offered_fixture_bindings(search_call, action_type='search_context', response_type=None, family=0)
        mismatched = copy.deepcopy(action_packet); mismatched['agent_action']['schema_id'] = search_id
        self.assertTrue(action_projection.findings(mismatched))
        from story_writing_agents.structured_output_validation import BoundContract, ContractOwner
        from story_writing_agents.agent_context.contracts.bound_call import BoundCallContract
        for method in ('schema', 'schema_value', 'validate', 'validate_authorized', 'repair',
                       'repair_input', 'corrective_input', 'decode_and_validate'):
            with self.assertRaises(TypeError): type('SeparatelyComposedOwner', (ContractOwner,), {method: lambda self: None})
        for sealed in (BoundContract, BoundCallContract):
            with self.assertRaises(TypeError): type('OverriddenBinding', (sealed,), {})
        bound = call.contract
        member = next(item for item in bound.semantic_index.contracts if item.schema_id == result['schema_id'])
        for field in ('schema_id', 'rule_graph'):
            with self.assertRaises(ValueError): replace(member, **{field: None})
        for field in ('semantic_index', 'action_index', 'rule_graph', 'outer_inner_schema_ids'):
            with self.assertRaises(ValueError): replace(bound, **{field: None})
        with self.assertRaises(TypeError): BoundContract(member.owner, member.identity, rule_graph=member.rule_graph)
        with self.assertRaises(TypeError): BoundCallContract(bound.factory, bound.offers, semantic_index=bound.semantic_index)
        for hook in ('decode', 'check'):
            owner = member.owner
            if hook == 'decode':
                original = owner.variant.decode
                def changed(value, original=original, marker='unchanged'): return original(value)
                owner = replace(owner, variant=replace(owner.variant, decode=changed))
            else:
                original = owner.checks[0].check
                def changed(value, context, original=original, *, marker='unchanged'):
                    return original(value, context)
                owner = replace(owner, checks=(replace(owner.checks[0], check=changed),))
            current = BoundContract.bind(owner, member.identity)
            current.require_owner_provenance()
            self.assertNotEqual(current.schema_id, member.schema_id)
            self.assertEqual(BoundContract.bind(owner, member.identity).schema_id, current.schema_id)
            defaults = changed.__defaults__, changed.__kwdefaults__
            try:
                if hook == 'decode': changed.__defaults__ = (original, 'changed')
                else: changed.__kwdefaults__ = {'marker': 'changed'}
                refreshed_owner = owner if hook == 'decode' else replace(owner, checks=(replace(owner.checks[0]),))
                self.assertNotEqual(BoundContract.bind(refreshed_owner, member.identity).schema_id, current.schema_id)
                with self.assertRaises(ValueError): current.require_owner_provenance()
            finally: changed.__defaults__, changed.__kwdefaults__ = defaults
            current.require_owner_provenance()

        action_member = bound.action_index.select(physical['agent_action']['schema_id'])
        self.assertEqual( BoundContract.bind(action_member.owner, action_member.identity).schema_id, action_member.schema_id)
        action_owner = action_member.owner
        for field, replacement in ( ('rules', replace(action_owner.rules)),
                ('eligibility_offers', replace(action_owner.eligibility_offers, call_id='changed_owner_call'))):
            original = getattr(action_owner, field)
            try:
                object.__setattr__(action_owner, field, replacement)
                with self.assertRaisesRegex(ValueError, '^frozen context action owner declaration changed$'): BoundContract.bind(action_owner, action_member.identity)
            finally: object.__setattr__(action_owner, field, original)
            self.assertEqual(BoundContract.bind(action_owner, action_member.identity).schema_id, action_member.schema_id)

        from story_writing_agents.lead_provider_contracts import LeadContractRejection
        def require_current_correction(binding, failure, outer_id=None, inner_id=None):
            self.assertIs(type(failure), LeadContractRejection)
            correction = json.loads(binding.corrective_input(failure))
            self.assertEqual(correction['current_physical_call_id'], binding.offers.call_id)
            self.assertEqual(correction['current_offer_digest'], binding.offers.offer_digest)
            self.assertEqual(correction['logical_origin_call_id'], binding.logical_origin_call_id)
            self.assertEqual(correction['phase'], binding.phase)
            self.assertNotIn("task_revisions", correction)
            self.assertEqual(correction['offered_schema_ids'], list(binding.action_index.expected_schema_ids))
            self.assertEqual(correction['selected_schema_id'], outer_id)
            requirements = correction['requirements']
            self.assertNotIn('schema_unoffered', json.dumps(correction))
            self.assertNotIn('unoffered-semantic-id', json.dumps(correction))
            if outer_id is None:
                self.assertEqual(requirements['binding_id'], 'lead.current_offer_selection')
                self.assertEqual(requirements['schema_requirements'], [ {'path': '$.agent_action',
                    'rule': 'STRICT_CURRENT_CONTRACT_ENVELOPE', 'expected': {'type': 'object'}},
                    {'path': '$.agent_action.schema_id', 'rule': 'CURRENT_OFFERED_SCHEMA_ID',
                    'expected': {'type': 'string', 'enum': list(binding.action_index.expected_schema_ids)}}])
                self.assertNotIn('paired_semantic_requirements', correction)
                return
            self.assertEqual(dict(binding.outer_inner_schema_ids)[outer_id], inner_id)
            paired = correction['paired_semantic_requirements']
            for rule, member in ((requirements, binding.action_index.select(outer_id)),
                                 (paired, binding.semantic_index.select(inner_id))):
                digest = hashlib.sha256(member.rule_graph.canonical_bytes).hexdigest()
                self.assertEqual(rule['binding_id'], 'lead.selected_rule_repair')
                self.assertEqual(rule['rule_digest'], digest)
                self.assertEqual(rule['wire_root_path'], member.identity.wire_root_path)
                complete = [fact for fact in rule['schema_requirements'] if fact['rule'] == 'COMPLETE_SELECTED_GRAPH']
                self.assertEqual([fact['expected']['sha256'] for fact in complete], [digest])
            if failure.schema_id not in binding.semantic_index.expected_schema_ids:
                self.assertTrue(any('response_type' in fact['expected'].get('required', ()) for fact in paired['schema_requirements']))
        from tests.provider_wire_fixture import lead_fixture_assignments, lead_fixture_response
        self._require_fixture_field_neighbors(bound, physical)
        physical_decoded = bound.decode_response(json.dumps(physical))
        self._require_fixture_text_boundaries(bound, physical, authorization=front_authorization)
        scope_names = ( {'activity': 'activity_type', 'intent': 'writing_intent',
            'domains': 'specialist_domains', 'paths': 'target_artifact_paths',
            'roles': 'contributions', 'slots': 'dependency_slots'} )
        for current_name, old_name in scope_names.items():
            for replace_current in (True, False):
                old_native = copy.deepcopy(physical)
                scoped_native = old_native['agent_action']['task_result']['response_details']['task_scope']
                scoped_native[old_name] = scoped_native[current_name]
                if replace_current: del scoped_native[current_name]
                self.assertTrue(bound.rule_graph.findings(old_native))
                if replace_current:
                    with self.assertRaises(ValueError): bound.decode_response(json.dumps(old_native))
                else:
                    scope_extended = bound.decode_response(json.dumps(old_native))
                    self.assertTrue(scope_extended.belongs_to(bound))
                    self.assertEqual(scope_extended.domain_value(), physical_decoded.domain_value())
        for field, value in (('specialist_domains', {'tone_execution': True}),
                             ('target_artifact_paths', ['manuscript/part-01/neighbor.md'])):
            bad = copy.deepcopy(physical); details = bad['agent_action']['task_result']['response_details']
            details['task_scope'][field] = value
            self.assertTrue(bound.rule_graph.findings(bad), field)
        # Current workflow scope is empty; the requested future work has its own target owner.
        future_path = 'manuscript/part-02/future.md'; future_message = 'Clarify the next prospective document request.'
        workflow_scope = {"interpretation": "Inspect the declared synthetic scope.",  'writing_intent': 'authoring', 'activity_type': 'workflow_guidance',
            'target_artifact_paths': [], 'specialist_domains': [], 'contributions': [], 'dependency_slots': [], }
        question_bound = current_group(bound.factory, bound.offers, "question.workflow")
        question_call = SimpleNamespace(contract=question_bound)
        prospective = lead_fixture_response(question_call, {
            'response_type': 'clarification_question', 'response_text': future_message,
            'response_details': { 'planning_target': None, 'task_scope': lead_fixture_scope(workflow_scope), 'document_change_request_update': {
                    'update_type': 'start_request', 'target_artifact_paths': [future_path],
                    'requested_workflow_step': 'ask_clarification'}}}, family=0,
            logical_root=1)
        self.assertEqual(json.loads(question_bound.decode_response(prospective).answer_json), { 'planning_target': None, 'kind': 'question',
            'message': future_message, 'authoring_scope': {"interpretation": "Inspect the declared synthetic scope.", 'intent': 'authoring', 'activity': 'workflow',
            'target_paths': [], 'domains': [], 'contributions': [],
            'dependency_slots': []}, 'objective_intent': {'action': 'start', 'target_paths': [future_path],
            'next_step': 'clarify'}})
        self._require_fixture_field_neighbors(question_bound, json.loads(prospective))
        misplaced = copy.deepcopy(physical); misplaced['schema_id'] = misplaced['agent_action'].pop('schema_id')
        with self.assertRaises(ValueError): bound.decode_response(json.dumps(misplaced))
        for mixed_marker in (False, True):
            stale_marker = copy.deepcopy(physical)
            stale_details = stale_marker['agent_action']['task_result']['response_details']
            stale_details['writing_task_scope'] = stale_details['task_scope']
            if not mixed_marker: del stale_details['task_scope']
            self.assertTrue(bound.rule_graph.findings(stale_marker))
            if not mixed_marker:
                with self.assertRaises(ValueError): bound.decode_response(json.dumps(stale_marker))
            else:
                marker_extended = bound.decode_response(json.dumps(stale_marker))
                self.assertTrue(marker_extended.belongs_to(bound))
                self.assertEqual(marker_extended.domain_value(), physical_decoded.domain_value())
        for intent, activity, role, mode in (('authoring', 'review_writing', 'constraint_assessor', 'review_content'),
                ('review_only', 'review_writing', 'constraint_assessor', 'review_content'),
                ('authoring', 'draft_writing', 'draft_owner', 'draft_content')):
            proposal_bound = current_group(bound.factory, bound.offers,
                "consultation.review_only" if intent == "review_only" else
                "consultation.authoring.review" if activity == "review_writing" else "consultation.authoring.content")
            proposal_call = SimpleNamespace(contract=proposal_bound)
            writing_scope = {"interpretation": "Inspect the declared synthetic scope.", 'writing_intent': intent, 'activity_type': activity, 'target_artifact_paths': [],
                'specialist_domains': ['plot_structure'],
                'contributions': [{'domain': 'plot_structure', 'role': role}], 'dependency_slots': [], }
            if activity == 'draft_writing': writing_scope['target_artifact_paths'] = [docs[0]]
            assigned = lead_fixture_assignments(
                [{'agent_id': PLOT_ARCHITECT, 'task_instructions': 'Review supplied material.',
                  'assignment_type': mode, 'input_source_ids': ['user_input'],
             'review_basis': None if mode != 'review_content' else { 'candidate_input_ids': ['user_input'],
                 'criteria': 'Review supplied material.'}}],
                input_choices=('user_input',), review_choices=('user_input',), anchors={PLOT_ARCHITECT: 'user_input'},
                recipients={} if intent == 'review_only' else {'user_input': PLOT_ARCHITECT})
            details = {'task_scope': lead_fixture_scope(writing_scope), 'specialist_consultation_proposal': {**assigned, 'shared_premises': []}}
            if intent == 'authoring': details['authoring_assessment'] = pending_assessment
            encoded = lead_fixture_response(proposal_call, {'response_type': 'specialist_consultation_proposal',
                'response_text': 'Prepare explicit selected work.',
                'response_details': details}, family=0, logical_root=6 if intent == 'review_only' else 5)
            native = json.loads(encoded)
            allocation = native['agent_action']['task_result']['response_details'][ 'specialist_consultation_proposal']['assignments'][PLOT_ARCHITECT]
            self.assertEqual(set(allocation), {'task_instructions', 'assignment_type', 'review_basis', 'input_anchor_id', 'optional_inputs'})
            valid_basis = {'candidate_input_ids': {'user_input': True}, 'criteria': 'Review supplied material.'}
            self.assertEqual(allocation['review_basis'], valid_basis if mode == 'review_content' else None)
            for invalid_basis in (None if mode == 'review_content' else valid_basis,
                    {'candidate_input_ids': {'user_input': False}, 'criteria': 'Review supplied material.'},
                    {'candidate_input_ids': {'user_input': True}, 'criteria': ''}):
                bad_basis = copy.deepcopy(native)
                bad_basis['agent_action']['task_result']['response_details'][
                    'specialist_consultation_proposal']['assignments'][PLOT_ARCHITECT][ 'review_basis'] = invalid_basis
                self.assertTrue(proposal_bound.rule_graph.findings(bad_basis))
                with self.assertRaises(ValueError): proposal_bound.decode_response(json.dumps(bad_basis))
            if mode == 'draft_content':
                empty_owner = replace(call.contract.factory, constraints=replace( call.contract.factory.constraints, review_candidate_ids=()))
                empty_bound = current_group(empty_owner, call.contract.offers, "consultation.authoring.content")
                available_modes, pending_modes = set(), [native_schemas[id(empty_bound)]]
                while pending_modes:
                    node = pending_modes.pop()
                    if type(node) is dict:
                        field = node.get('properties', {}).get('assignment_type', {})
                        available_modes.update(field.get('enum', ()))
                        pending_modes.extend(node.values())
                    elif type(node) is list: pending_modes.extend(node)
                self.assertNotIn('review_content', available_modes)
                self.assertIn('draft_content', available_modes)
                self.assertEqual(dict(empty_bound.semantic_index.policy.choices)[ 'review_candidate_ids'], ())
            self._require_fixture_field_neighbors(proposal_bound, native)
            self._require_fixture_text_boundaries(proposal_bound, native, authorization=front_authorization)
            with self.assertRaises(TypeError): bound.require_authorized_answer(proposal_bound.decode_response(encoded), front_authorization)
            import sys
            query_members = (proposal_bound.action_index.select(native['agent_action']['schema_id']),
                             proposal_bound.semantic_index.select( native['agent_action']['task_result']['schema_id']))
            query_hooks = [(entry._decode.decode, True) for entry in query_members]
            query_hooks += [(check.check, check.phase == 'selected')
                            for entry in query_members for check in entry.host_checks]
            def hook_key(hook):
                return (getattr(hook, '__func__', hook).__code__, id(getattr(hook, '__self__', None)))
            hook_calls = {hook_key(hook): 0 for hook, _active in query_hooks}
            hook_expected = {key: sum(int(active) for hook, active in query_hooks if hook_key(hook) == key) for key in hook_calls}
            hook_codes = {key[0] for key in hook_calls}
            def hook_profile(frame, event, _arg):
                if event == 'call' and frame.f_code in hook_codes:
                    key = (frame.f_code, id(frame.f_locals.get(frame.f_code.co_varnames[0])))
                    if key not in hook_calls: key = (frame.f_code, id(None))
                    if key in hook_calls: hook_calls[key] += 1
            invalid_query_frame = copy.deepcopy(native)
            invalid_query_frame['agent_action']['task_result']['response_text'] = ''; profile_before = sys.getprofile()
            try:
                sys.setprofile(hook_profile)
                self.assertEqual(proposal_bound.structural_findings(encoded), ())
                self.assertTrue(proposal_bound.structural_findings(json.dumps(invalid_query_frame)))
                for member_kind in ('outer', 'inner'):
                    old_id_frame = copy.deepcopy(native); old_member = old_id_frame['agent_action']
                    if member_kind == 'inner': old_member = old_member['task_result']
                    current_id = old_member['schema_id']
                    self.assertTrue(current_id.startswith('lead_v11_'))
                    old_member['schema_id'] = 'lead_v10_' + current_id[len('lead_v11_'):]
                    self.assertNotIn(old_member['schema_id'], tuple( identity for pair in proposal_bound.outer_inner_schema_ids for identity in pair))
                    self.assertTrue(proposal_bound.structural_findings(json.dumps(old_id_frame)))
                    with self.assertRaises(ValueError): proposal_bound.decode_response(json.dumps(old_id_frame))
                self.assertEqual(tuple(hook_calls.values()), (0,) * len(hook_calls))
                decoded = proposal_bound.decode_response(encoded)
            finally: sys.setprofile(profile_before)
            self.assertEqual(hook_calls, hook_expected)
            expected_scope = {"interpretation": "Inspect the declared synthetic scope.", 'intent': intent, 'activity': 'draft' if activity == 'draft_writing' else 'review',
                'target_paths': [docs[0]] if activity == 'draft_writing' else [],
                'domains': ['plot_structure'], 'contributions': [{'domain': 'plot_structure', 'role': role}], 'dependency_slots': [], }
            expected = {'kind': 'proposal', 'message': 'Prepare explicit selected work.',
                'authoring_scope': expected_scope,'proposal': {'assignments': [{'agent_id': PLOT_ARCHITECT,
                    'instruction': 'Review supplied material.',
                    'mode': 'draft' if mode == 'draft_content' else 'review',
                    'input_ids': ['user_input']}], 'shared_premises': []}, }
            if mode == 'review_content': expected['proposal']['assignments'][0]['review_basis'] = { 'candidate_input_ids': ['user_input'], 'criteria': 'Review supplied material.'}
            if intent == 'authoring': expected['authoring_assessment'] = pending_assessment
            self.assertEqual(json.loads(decoded.answer_json), expected)
            for path, replacement in ((('specialist_consultation_proposal', 'required_input_recipients',
                'user_input'), CHARACTER_CUSTODIAN), (('specialist_consultation_proposal', 'assignments',
                PLOT_ARCHITECT, 'input_anchor_id'), 'unoffered_source')):
                bad = copy.deepcopy(native); node = bad['agent_action']['task_result']['response_details']
                for part in path[:-1]: node = node[part]
                node[path[-1]] = replacement
                # Keep the authored native frame intact during rejection checks.
                raw = json.dumps(bad)
                with self.assertRaises(ValueError): proposal_bound.decode_response(raw)
            if intent == 'review_only':
                for wrong_activity in ('workflow_guidance', 'draft_writing', 'revise_writing'):
                    bad = copy.deepcopy(native)
                    bad['agent_action']['task_result']['response_details']['task_scope']['activity'] = wrong_activity
                    self.assertTrue(proposal_bound.rule_graph.findings(bad))
                bad = copy.deepcopy(native); bad_details = bad['agent_action']['task_result']['response_details']
                bad_details['authoring_assessment'] = None
                self.assertTrue(proposal_bound.rule_graph.findings(bad))
            self.assertFalse({'task', 'task_reference', 'task_id', 'task_revision'} & native['agent_action']['task_result']['response_details']['task_scope'].keys())
            self.assertEqual(proposal_bound.semantic_index.policy.task_revisions, call.contract.semantic_index.policy.task_revisions)
        # These are actual CURRENT work owners, not prospective request targets or future rosters.
        literal_operations = [{'change_type': 'create_artifact', 'proposed_artifact_path': future_path,'new_content_text': 'Literal supplied candidate.\n'}]
        artifact_scope = {"interpretation": "Inspect the declared synthetic scope.", 'writing_intent': 'authoring', 'activity_type': 'review_writing',
            'target_artifact_paths': [future_path], 'specialist_domains': ['tone_execution'],
            'contributions': [{'domain': 'tone_execution', 'role': 'constraint_assessor'}], 'dependency_slots': []}
        artifact_value = {'response_type': 'artifact_change_proposal',
            'response_text': 'Preserve the literal candidate before separate review.',
            'response_details': {'task_scope': lead_fixture_scope(artifact_scope),
                'artifact_change_proposal': {'artifact_changes': literal_operations},'authoring_assessment': pending_assessment}}
        artifact_bound = current_group(bound.factory, bound.offers, "artifact.changes")
        artifact_native = json.loads(lead_fixture_response(SimpleNamespace(contract=artifact_bound), artifact_value, family=0, logical_root=7))
        self.assertFalse(artifact_bound.rule_graph.findings(artifact_native))
        self._require_fixture_field_neighbors(artifact_bound, artifact_native)
        self.assertEqual(json.loads(artifact_bound.decode_response(json.dumps(artifact_native)).answer_json), {
                'kind': 'proposal', 'message': 'Preserve the literal candidate before separate review.',
                'authoring_scope': {"interpretation": "Inspect the declared synthetic scope.", 'intent': 'authoring', 'activity': 'review',
                    'target_paths': [future_path], 'domains': ['tone_execution'],'contributions': [
                        {'domain': 'tone_execution', 'role': 'constraint_assessor'}],
                    'dependency_slots': []}, 'authoring_assessment': pending_assessment,
                'artifact_intent': {'operations': [{'kind': 'create',
                    'suggested_path': future_path, 'new_text': 'Literal supplied candidate.\n'}]}})
        for invalid_scope in (workflow_scope, {**artifact_scope, 'writing_intent': 'review_only'}, {**artifact_scope, 'target_artifact_paths': []}):
            bad = copy.deepcopy(artifact_native); details = bad['agent_action']['task_result']['response_details']
            details['task_scope'] = lead_fixture_scope(invalid_scope)
            if invalid_scope['writing_intent'] == 'review_only': details.pop('authoring_assessment')
            self.assertTrue(artifact_bound.rule_graph.findings(bad))
        current_assignments = lead_fixture_assignments(
            [{'agent_id': PLOT_ARCHITECT, 'task_instructions': 'Review supplied material.',
              'assignment_type': 'review_content', 'input_source_ids': ['user_input'],
             'review_basis': {'candidate_input_ids': ['user_input'], 'criteria': 'Review supplied material.'}}],
            input_choices=('user_input',), review_choices=('user_input',), anchors={PLOT_ARCHITECT: 'user_input'},
            recipients={'user_input': PLOT_ARCHITECT})
        workflow_bound = current_group(bound.factory, bound.offers, "consultation.authoring.content")
        workflow_work = lead_fixture_response(SimpleNamespace(contract=workflow_bound), {'response_type': 'specialist_consultation_proposal',
            'response_text': 'Invalid current work.',
            'response_details': {'task_scope': lead_fixture_scope(workflow_scope),
                'specialist_consultation_proposal': {**current_assignments, 'shared_premises': []}}}, family=0, logical_root=5)
        self.assertTrue(workflow_bound.rule_graph.findings(json.loads(workflow_work)))
        from story_writing_agents.provider_schema_projection import require_schema_projection
        from story_writing_agents.provider_message_catalog import WireShapeError
        integer = {'type': 'object', 'properties': {'n': {'type': 'integer', 'enum': [1]}}, 'required': ['n'], 'additionalProperties': False}
        lowered = {'type': 'object', 'properties': {'n': {'type': 'integer', 'minimum': 1, 'maximum': 1}}, 'required': ['n'], 'additionalProperties': False}
        require_schema_projection(integer, lowered, declared_lowering='integer_singleton_bounds')
        integer_rules, lowered_rules = SchemaRules.declare(integer), SchemaRules.declare(lowered)
        for spelling in ('1', '1.0', '1e0'):
            self.assertFalse(diagnose_json_text('{"n":' + spelling + '}', integer_rules))
            self.assertFalse(diagnose_json_text('{"n":' + spelling + '}', lowered_rules))
        nullable = copy.deepcopy(integer); nullable['properties']['n']['type'] = ['integer', 'null']
        require_schema_projection(nullable, nullable, declared_lowering='integer_singleton_bounds')
        nullable_rules = SchemaRules.declare(nullable)
        self.assertFalse(nullable_rules.findings({'n': 1}))
        self.assertTrue(nullable_rules.findings({'n': None}))
        unsafe = copy.deepcopy(lowered); unsafe['properties']['n']['type'] = ['integer', 'null']
        with self.assertRaises(WireShapeError): require_schema_projection(nullable, unsafe, declared_lowering='integer_singleton_bounds')
        for lost in ('type', 'enum'):
            bad = copy.deepcopy(integer)
            del bad['properties']['n'][lost]
            with self.assertRaises(WireShapeError): require_schema_projection(integer, bad)
        for lost in ('required', 'additionalProperties'):
            bad = copy.deepcopy(integer)
            del bad[lost]
            with self.assertRaises(WireShapeError): require_schema_projection(integer, bad)
        strings = SchemaRules.declare({'type': 'object', 'properties': { 's': {'type': 'string', 'minLength': 2,
            'maxLength': 3, 'pattern': '^a+b$'}}, 'required': ['s'], 'additionalProperties': False})
        for value in ('ab', 'aab'): self.assertFalse(strings.findings({'s': value}))
        for value in ('b', 'aaab', 'aac', None, 1): self.assertTrue(strings.findings({'s': value}), value)
        unsupported = copy.deepcopy(integer); unsupported['properties']['n']['exclusiveMinimum'] = 0
        with self.assertRaises(ValueError): SchemaRules.declare(unsupported)
        search_id, _ = offered_fixture_bindings(search_call, action_type='search_context', response_type=None, family=0)
        for query, valid in (('  A  ', True), ('a' * 200, True), ('a' * 201, False), ('   ', False), ('a\x00b', False)):
            encoded_search = indexed_response({'action_type': 'search_context', 'queries': [{'search_text': query,
                             'source_types': {'conversation_history': True}}]},
                outer_schema_id=search_id, inner_schema_id=None)
            if valid: search_bound.decode_response(encoded_search)
            else:
                with self.assertRaises(ValueError): search_bound.decode_response(encoded_search)
        wrong_slot_id = search_id if search_call is call else physical['agent_action']['schema_id']
        missing_id = object()
        for bad_id in (missing_id, None, False, 1, '', 'schema_unoffered', wrong_slot_id):
            bad = copy.deepcopy(physical)
            if bad_id is missing_id: del bad['agent_action']['task_result']['schema_id']
            else: bad['agent_action']['task_result']['schema_id'] = bad_id
            with self.assertRaises(LeadContractRejection) as rejected: bound.decode_response(json.dumps(bad))
            require_current_correction(bound, rejected.exception, physical['agent_action']['schema_id'], physical['agent_action']['task_result']['schema_id'])
        for bad_id in (missing_id, None, False, 1, '', 'schema_unoffered'):
            bad = copy.deepcopy(physical)
            if bad_id is missing_id: del bad['agent_action']['schema_id']
            else: bad['agent_action']['schema_id'] = bad_id
            with self.assertRaises(LeadContractRejection) as rejected: bound.decode_response(json.dumps(bad))
            require_current_correction(bound, rejected.exception)
        bound.require_current_offer(bound.offers)
        calls_before = len(self.backend.calls)
        self.assertEqual(len(self.backend.calls), calls_before)
        self.assertEqual(plain(call.schema), full_schema)
        with self.assertRaises(ValueError): bound.require_current_offer(replace(bound.offers, call_id='another_physical_call'))
        from story_writing_agents.lead_provider_contracts import TypedDecoder
        class MutableReceiver:
            def __init__(self): self.marker = "current"
            def decode(self, value): return value if self.marker == "current" else None
        with self.assertRaises(TypeError): TypedDecoder("mutable-receiver", "receiver-v1", MutableReceiver().decode)
        @dataclass(frozen=True, slots=True)
        class FrozenReceiver:
            marker: str
            def decode(self, value, original=member.owner.variant.decode):
                if self.marker != "current": raise AssertionError("changed receiver reached the decoder")
                return original(value)
        def hidden_decode(receiver, value, original=FrozenReceiver.decode):
            if receiver.hidden: raise AssertionError("hidden receiver state reached the decoder")
            return original(receiver, value)
        class DictionarySubclass(FrozenReceiver): decode = hidden_decode
        class ExtraSlotSubclass(FrozenReceiver): __slots__ = ("hidden",); decode = hidden_decode
        @dataclass(frozen=True)
        class DictionaryFrozenReceiver:
            marker: str
            decode = hidden_decode
        for receiver_type in (DictionarySubclass, ExtraSlotSubclass, DictionaryFrozenReceiver):
            hidden_receiver = receiver_type("current")
            object.__setattr__(hidden_receiver, "hidden", ["unattested"])
            self.assertEqual(asdict(hidden_receiver), {"marker": "current"})
            with self.assertRaises(TypeError): TypedDecoder("hidden-receiver", "receiver-v1", hidden_receiver.decode)
        receiver = FrozenReceiver("current")
        owner = replace(member.owner, variant=replace(member.owner.variant, decode=receiver.decode))
        current = BoundContract.bind(owner, member.identity)
        current_value = copy.deepcopy(physical["agent_action"]["task_result"])
        current_value["schema_id"] = current.schema_id
        self.assertTrue(current.decode_selected(current_value).belongs_to(current))
        self.assertTrue(current.decode_selected(current_value).belongs_to(current))
        # A bound production owner cannot replace the decoder captured by an issued contract.
        owner = replace(member.owner); current = BoundContract.bind(owner, member.identity)
        current_value = copy.deepcopy(physical["agent_action"]["task_result"])
        current_value["schema_id"] = current.schema_id; original_value = current.decode_selected(current_value).value
        original_variant = owner.variant
        def replaced_owner_decode(_value): raise AssertionError("replaced owner field reached the decoder")
        try:
            object.__setattr__(owner, "variant", replace(original_variant, decode=replaced_owner_decode))
            with self.assertRaisesRegex(ValueError, '^frozen Lead owner declaration changed$'): BoundContract.bind(owner, member.identity)
        finally: object.__setattr__(owner, "variant", original_variant)
        self.assertEqual(current.decode_selected(current_value).value, original_value)
        # Pure decoder captures are frozen, including captures reached through defaults.
        for through_default in (False, True):
            captured = {"choices": ["current"]}
            def captured_decode(value, original=member.owner.variant.decode):
                if captured != {"choices": ["current"]}: raise AssertionError("changed capture reached the decoder")
                return original(value)
            def default_decode(value, decoder=captured_decode): return decoder(value)
            owner = replace(member.owner, variant=replace(member.owner.variant, decode=default_decode if through_default else captured_decode))
            current = BoundContract.bind(owner, member.identity)
            current_value = copy.deepcopy(physical["agent_action"]["task_result"])
            current_value["schema_id"] = current.schema_id
            self.assertTrue(current.decode_selected(current_value).belongs_to(current))
            self.assertTrue(current.decode_selected(current_value).belongs_to(current))
            self.assertTrue(current.decode_selected(current_value).belongs_to(current))
        # Equivalent replacements retain semantics; unsafe transitions retain exact public errors.
        stable_capture = ("current",)
        def stable_decode(value, choices=("current",)): return value if choices == stable_capture else None
        stable_decoder = TypedDecoder("equal-replacements", "guard-v1", stable_decode, dependencies=(stable_decode, stable_decode))
        guard_defaults, guard_capture_before = stable_decode.__defaults__, stable_capture
        for attribute, guard_replacement in (("__code__", stable_decode.__code__.replace()),
                                       ("__defaults__", (tuple(["current"]),))):
            self.assertIsNot(getattr(stable_decode, attribute), guard_replacement)
            setattr(stable_decode, attribute, guard_replacement)
            stable_decoder.require_provenance()
        stable_capture = tuple(["current"])
        self.assertIsNot(stable_capture, guard_capture_before)
        stable_decoder.require_provenance()
        guard_cycle = []
        guard_cycle.append(guard_cycle)
        unsafe_values = ((guard_cycle, "hook default declarations cannot be cyclic"),
                         (object(), "unsupported semantic hook default declaration"),
                         (float("nan"), "hook defaults cannot contain nonfinite values"),
                         (float("inf"), "hook defaults cannot contain nonfinite values"))
        for unsafe_value, guard_message in unsafe_values:
            for in_default in (False, True):
                stable_decode.__defaults__ = (unsafe_value,) if in_default else guard_defaults
                stable_capture = guard_capture_before if in_default else unsafe_value
                with self.assertRaises(TypeError) as guard_unsafe_error: stable_decoder.require_provenance()
                self.assertIs(type(guard_unsafe_error.exception), TypeError)
                self.assertEqual(str(guard_unsafe_error.exception), guard_message)
                stable_decode.__defaults__, stable_capture = guard_defaults, guard_capture_before
                stable_decoder.require_provenance()
        del stable_capture
        with self.assertRaisesRegex(TypeError, "^typed decoder closures must contain bound values$"): stable_decoder.require_provenance()
        stable_capture = guard_capture_before
        stable_decoder.require_provenance()
        # Named host checks deliberately consult live context after typed selection.
        from story_writing_agents.structured_output_validation import SelectedHostContext
        live_context = {"ready": False}
        def live_check(_value, _context):
            if not live_context["ready"]: raise ValueError("live context is not ready")
        live_owner = replace(member.owner, checks=(replace(member.owner.checks[0], check=live_check, context_type=SelectedHostContext),))
        current = BoundContract.bind(live_owner, member.identity)
        current_value = copy.deepcopy(physical["agent_action"]["task_result"])
        current_value["schema_id"] = current.schema_id
        selected = current.decode_selected(current_value)
        with self.assertRaisesRegex(ValueError, "live context is not ready"): current.require_host_checks(selected, "authorized", SelectedHostContext())
        live_context["ready"] = True
        current.require_host_checks(selected, "authorized", SelectedHostContext())
        current.require_owner_provenance()
        self.assertEqual(len(self.backend.calls), calls_before)
        # Guard tuples cannot be transplanted from another valid declaration.
        def forbidden_hook(*_args): raise AssertionError("replacement hook must never execute")
        for declaration, guard_replacement, guard_message in ( (stable_decoder, TypedDecoder("foreign",
            "guard-v1", forbidden_hook), "frozen typed decoder hook provenance changed"), (current.host_checks[0],
            replace(current.host_checks[0], check=forbidden_hook), "frozen named owner hook provenance changed")):
            original_guards = declaration._hook_guards
            self.assertIsNot(original_guards, guard_replacement._hook_guards)
            try:
                object.__setattr__(declaration, "_hook_guards", guard_replacement._hook_guards)
                with self.assertRaisesRegex(ValueError, "^" + guard_message + "$") as guard_stale: declaration.require_provenance()
                self.assertIs(type(guard_stale.exception), ValueError)
            finally: object.__setattr__(declaration, "_hook_guards", original_guards)
            declaration.require_provenance()
        # Nested declarations attest excluded proof metadata on both pure and mutable-state paths.
        for nested_state in ((), []):
            def nested_decode(value, inner=stable_decoder, state=nested_state): return inner.decode(value)
            nested_decoder = TypedDecoder("nested", "guard-v1", nested_decode)
            nested_decoder.require_provenance()
            for nested_target, nested_field, nested_replacement in ( (stable_decoder, "_hook_guards",
                 TypedDecoder("nested-foreign", "guard-v1", forbidden_hook)._hook_guards),
                (stable_decoder, "revision", "changed-revision"), (stable_decode, "__defaults__", ("changed",))):
                nested_original = getattr(nested_target, nested_field)
                try:
                    object.__setattr__(nested_target, nested_field, nested_replacement)
                    with self.assertRaises(ValueError) as nested_error: nested_decoder.require_provenance()
                    self.assertIs(type(nested_error.exception), ValueError)
                    self.assertEqual(str(nested_error.exception), "frozen typed decoder hook provenance changed")
                finally: object.__setattr__(nested_target, nested_field, nested_original)
                nested_decoder.require_provenance()
        # Dependency defaults are first read by guard capture, after the top-level arity check.
        from enum import Enum
        def enum_decode(value): return value
        for enum_attribute in ("value", "_value_"):
            class RestoringEnum(Enum): CURRENT = "current"
            canonical_enum_value = Enum.__dict__["value"]
            def restore_enum_value(member):
                if enum_attribute == "value": type(member).value = canonical_enum_value
                else: delattr(type(member), "_value_")
                return "transient"
            setattr(RestoringEnum, enum_attribute, property(restore_enum_value))
            def enum_dependency(member=RestoringEnum.CURRENT): return member
            self.assertIs(vars(RestoringEnum)[enum_attribute].fget, restore_enum_value)
            enum_decoder = TypedDecoder("enum-coherence", "guard-v1", enum_decode, dependencies=(enum_dependency,))
            self.assertIs(vars(RestoringEnum).get("value", canonical_enum_value), canonical_enum_value)
            self.assertNotIn("_value_", vars(RestoringEnum))
            self.assertEqual(RestoringEnum.CURRENT.value, "current")
            with self.assertRaises(ValueError) as enum_error: enum_decoder.require_provenance()
            self.assertIs(type(enum_error.exception), ValueError)
            self.assertEqual(str(enum_error.exception), "frozen typed decoder hook provenance changed")
            TypedDecoder("restored-enum", "guard-v1", enum_decode, dependencies=(enum_dependency,)).require_provenance()
        # Repeated public hook identities share one guard operation, not a cross-call cache.
        import marshal
        for memo_kind in ('flat', 'tuple', 'nested_code', 'immutable'):
            memo_leaf = []
            def memo_decode(value, unused=None): return value
            memo_code, memo_defaults = memo_decode.__code__, memo_decode.__defaults__
            class MemoDefault(dict):
                armed = False
                def items(self):
                    if self.armed:
                        memo_leaf.append(1)
                        self.armed = False
                    return ()
            memo_trigger = MemoDefault()
            memo_nested = memo_code.replace(co_consts=memo_code.co_consts + (memo_leaf,))
            memo_constant = {'flat': memo_leaf, 'tuple': (memo_leaf,), 'nested_code': memo_nested, 'immutable': (1, (2,))}[memo_kind]
            try:
                memo_decode.__code__ = memo_code.replace(co_consts=memo_code.co_consts + (memo_constant,))
                memo_decode.__defaults__ = (memo_trigger,)
                memo_decoder = TypedDecoder('memo-' + memo_kind, 'memo-v1', memo_decode, dependencies=(memo_decode,))
                memo_decoder.require_provenance()
                memo_before = hashlib.sha256(marshal.dumps(memo_decode.__code__, 2)).digest()
                memo_trigger.armed = True
                if memo_kind == 'immutable': memo_decoder.require_provenance()
                else:
                    with self.assertRaises(ValueError): memo_decoder.require_provenance()
                memo_after = hashlib.sha256(marshal.dumps(memo_decode.__code__, 2)).digest()
                self.assertEqual(memo_before != memo_after, memo_kind != 'immutable')
            finally:
                memo_decode.__code__, memo_decode.__defaults__ = memo_code, memo_defaults
                memo_trigger.armed = False

        from story_writing_agents import structured_output_validation as validation_module
        matcher = validation_module._hook_guard_matches
        matcher_defaults, matcher_calls = matcher.__defaults__, []
        def matcher_callback(*_args): matcher_calls.append(True)
        for declaration, args, message in ( (TypedDecoder("matcher-defaults", "guard-v1", matcher_callback),
            (None, ), "frozen typed decoder hook provenance changed"), (replace(current.host_checks[0],
            check=matcher_callback), (None, None), "frozen named owner hook provenance changed")):
            try:
                matcher.__defaults__ = tuple(list(matcher_defaults))
                self.assertIsNot(matcher.__defaults__, matcher_defaults)
                with self.assertRaisesRegex(ValueError, "^" + message + "$") as changed_matcher:
                    declaration.require_provenance()
                    matcher_callback(*args)
                self.assertIs(type(changed_matcher.exception), ValueError)
                self.assertEqual(matcher_calls, [])
            finally: matcher.__defaults__ = matcher_defaults
            declaration.require_provenance()
        dependency_state = ["current"]
        def matcher_dependency(value, choices=dependency_state):
            return value if choices == ["current"] else None
        class MatcherMutation(dict):
            armed = False
            def items(self):
                if self.armed:
                    self.armed = False
                    matcher.__defaults__ = (lambda *_: True, *matcher_defaults[1:])
                    dependency_state[0] = "changed"
                return ()
        matcher_trigger = MatcherMutation()
        def fallback_decode(value, trigger=matcher_trigger): return value
        for nested_fallback in (False, True):
            fallback_capture = (TypedDecoder("nested-matcher", "guard-v1", fallback_decode) if nested_fallback else matcher_trigger)
            def guarded_decode(value, capture=fallback_capture): return value
            guarded = TypedDecoder("matcher-fallback", "guard-v1", guarded_decode, dependencies=(matcher_dependency,))
            guarded.require_provenance()
            matcher_trigger.armed = True
            try:
                with self.assertRaisesRegex(ValueError, "^frozen typed decoder hook provenance changed$") as changed_matcher: guarded.require_provenance()
                self.assertIs(type(changed_matcher.exception), ValueError)
                self.assertFalse(matcher_trigger.armed)
                self.assertEqual(dependency_state, ["changed"])
                self.assertIsNot(matcher.__defaults__, matcher_defaults)
            finally:
                matcher.__defaults__ = matcher_defaults
                dependency_state[0], matcher_trigger.armed = "current", False
            guarded.require_provenance()

        def segment_decode(value, callbacks=(stable_decode, stable_decode, matcher_dependency)):
            raise AssertionError("changed segment capture reached decoder")
        segment_decoder = TypedDecoder("segment-captures", "guard-v1", segment_decode)
        segment_decoder.require_provenance()
        segment_defaults, segment_input = stable_decode.__defaults__, dependency_state[0]
        for change_shared in (True, False):
            try:
                stable_decode.__defaults__ = ("changed",) if change_shared else segment_defaults
                dependency_state[0] = segment_input if change_shared else "changed"
                with self.assertRaisesRegex(ValueError, "^frozen typed decoder hook provenance changed$") as stale:
                    segment_decoder.require_provenance()
                    segment_decoder.decode(None)
                self.assertIs(type(stale.exception), ValueError)
            finally: stable_decode.__defaults__, dependency_state[0] = segment_defaults, segment_input
            segment_decoder.require_provenance()
        segment_compact = validation_module._compact_hook_metadata
        segment_before, segment_after = "before", "after"
        segment_state = [segment_before]
        segment_first = ("sequence", segment_state, list, (segment_before,))
        segment_conflict = ("sequence", segment_state, list, (segment_after,))
        segment_unique = ("code", stable_decode, stable_decode.__code__)
        segment_records = segment_compact([segment_first, segment_first, segment_unique, segment_conflict])
        self.assertEqual(tuple(map(id, segment_records)), tuple(map(id, (segment_first, segment_unique, segment_conflict))))
        for segment_value in (segment_before, segment_after):
            segment_state[0] = segment_value
            self.assertFalse(matcher(segment_records))
        segment_guards, segment_anchor = (), object()
        class SegmentBarrier:
            _hook_guard_anchor = segment_anchor
            @property
            def _hook_guards(self):
                segment_state[0] = segment_after
                return segment_guards
        segment_barrier = ("declaration", SegmentBarrier(), segment_guards, segment_anchor)
        self.assertTrue(matcher((segment_barrier, segment_conflict)))
        for segment_middle in (segment_barrier, ("unknown-record",)):
            segment_state[0] = segment_before
            segment_records = segment_compact([segment_first, segment_first, segment_middle, segment_first])
            self.assertEqual(tuple(map(id, segment_records)), tuple(map(id, (segment_first, segment_middle, segment_first))))
            self.assertFalse(matcher(segment_records))
            if segment_middle is segment_barrier: self.assertIs(segment_state[0], segment_after)
        segment_state[0] = segment_before
        self.assertTrue(matcher(segment_compact([segment_first, segment_first, segment_unique])))

        repaired_offers = replace(bound.offers, call_id='fixture_repair_physical',
            action_index=bound.offers.action_index + 1, action_limits=tuple((name, min(limit, 1))
                                for name, limit in bound.offers.action_limits))
        repaired = BoundCallContract.bind(bound.factory, repaired_offers, bound.repair_lineage(rejected.exception))
        repaired.require_current_offer(repaired_offers)
        self.assertEqual(repaired.phase, 'repair')
        self.assertIs(repaired.semantic_index, bound.semantic_index)
        self.assertIs(repaired.action_index, bound.action_index)
        self.assertEqual(repaired.eligibility_offers, bound.eligibility_offers)
        self.assertEqual(repaired.logical_origin_call_id, bound.logical_origin_call_id)
        self.assertEqual(repaired.outer_inner_schema_ids, bound.outer_inner_schema_ids)
        self.assertEqual(repaired.decode_response(json.dumps(physical)).answer_json, bound.decode_response(json.dumps(physical)).answer_json)
        replay_offers = replace(repaired_offers, call_id='fixture_replay_physical', action_index=repaired_offers.action_index + 1)
        replayed = BoundCallContract.bind(bound.factory, replay_offers, repaired.replay_lineage())
        replayed.require_current_offer(replay_offers)
        self.assertEqual(replayed.phase, 'replay_repair')
        self.assertEqual(replayed.eligibility_offers, bound.eligibility_offers)
        self.assertEqual(replayed.logical_origin_call_id, bound.logical_origin_call_id)
        self.assertEqual(replayed.semantic_index.policy.physical_call_id, replay_offers.call_id)
        self.assertEqual(replayed.semantic_index.policy.offer_digest, replay_offers.offer_digest)
        self.assertEqual(tuple(map(id, replayed.semantic_index.owners)), tuple(map(id, bound.semantic_index.owners)))
        self.assertIs(replayed.prepared_compilation, bound.prepared_compilation)
        self.assertIs(replayed.schema_group_phase, bound.schema_group_phase)
        pair_index = bound.semantic_index; pair_contracts = pair_index.contracts; pair_replacement = replace(pair_index)
        self.assertIsNot(pair_replacement, pair_index)
        self.assertEqual(pair_replacement.expected_schema_ids, pair_index.expected_schema_ids)
        for pair_mutation in ("index", "tuple"):
            try:
                if pair_mutation == "index": object.__setattr__(bound, "semantic_index", pair_replacement)
                else: object.__setattr__(pair_index, "contracts", pair_contracts[1:])
                with self.assertRaises(ValueError): bound.require_current_offer(bound.offers)
            finally:
                object.__setattr__(bound, "semantic_index", pair_index)
                object.__setattr__(pair_index, "contracts", pair_contracts)
            self.assertEqual(plain(call.schema), full_schema)
            self.assertEqual(len(self.backend.calls), calls_before)
        certificate_graph = query_members[0].rule_graph
        self.assertEqual(certificate_graph.literal_at(("action_type",)), "submit_result")
        previous_final = bound.factory.authorized_validator
        def different_final(result, authorization): return previous_final(result, authorization)
        for changed_factory in (replace(bound.factory, language=bound.factory.language + ' fixture'),
                replace(bound.factory, authorized_validator=different_final)):
            for lineage in (bound.repair_lineage(rejected.exception), repaired.replay_lineage()):
                with self.assertRaises(ValueError): BoundCallContract.bind(changed_factory, replay_offers, lineage)
        wrong_scope = replace(replay_offers.scope, subject_id='another_conversation')
        with self.assertRaises(ValueError): BoundCallContract.bind(bound.factory, replace(replay_offers, scope=wrong_scope), repaired.replay_lineage())
        for size in range(5):
            choices = tuple(f'h{index}' for index in range(size))
            rule = finite_selection_rule(choices, minimum=0, maximum=min(2, size)); finite = SchemaRules.declare(rule)
            for mask in range(1 << size):
                chosen = tuple(key for index, key in enumerate(choices) if mask & (1 << index))
                encoded = finite_fixture_read_selection(choices, chosen) if choices else {}
                if len(chosen) <= 2:
                    self.assertEqual(finite.findings(encoded), ())
                    self.assertEqual(decode_finite_selection(encoded, choices, minimum=0, maximum=min(2, size)), chosen)
                else:
                    self.assertTrue(finite.findings(encoded))
                    with self.assertRaises(ValueError): decode_finite_selection(encoded, choices, minimum=0, maximum=min(2, size))
        choices = ('first', 'second', 'third')
        finite = SchemaRules.declare(finite_selection_rule(choices, minimum=1, maximum=2))
        cases = (((), (False, False, False), False), (('first', ), (True, False, False), True), (('second', ),
            (False, True, False), True), (('third', ), (False, False, True), True), (('first', 'second'), (True,
            True, False), True), (('first', 'third'), (True, False, True), True), (('second', 'third'), (False,
            True, True), True), (('first', 'second', 'third'), (True, True, True), False), )
        for chosen, (first, second, third), accepted in cases:
            expected = {'left': {'first': first}, 'right': {'left': {'second': second}, 'right': {'third': third}}}
            self.assertEqual(finite_fixture_read_selection(choices, chosen), expected)
            self.assertEqual(not bool(finite.findings(expected)), accepted)
            if accepted:
                self.assertEqual(decode_finite_selection(expected, choices, minimum=1, maximum=2), chosen)
            else:
                with self.assertRaises(ValueError): decode_finite_selection(expected, choices, minimum=1, maximum=2)
        golden = {'left': {'first': True}, 'right': {'left': {'second': False}, 'right': {'third': False}}}
        malformed = ( {**golden, 'count': 1}, {**golden, 'left': {'first': 1}}, {**golden, 'left': {'unknown': True}}, {'left': {'first': True}}, )
        for value in malformed:
            self.assertTrue(finite.findings(value))
            with self.assertRaises(ValueError): decode_finite_selection(value, choices, minimum=1, maximum=2)
        assert_guidance(self, dict(call.payload), dict(call.schema))
        from story_writing_agents.provider_contract_guidance import add_contract_guidance, describe_schema
        self.assertEqual(add_contract_guidance(dict(call.payload), call.schema), dict(call.payload))
        with self.assertRaisesRegex(ValueError, "no field"):
            describe_schema({"type": "object", "description": "Return the runtime-owned response.", "properties": {"unknown_runtime_wire_field": {"type": "string"}}})
        with self.assertRaisesRegex(ValueError, "no enum meaning"):
            describe_schema({"type": "string", "description": "Choose the runtime-owned value.", "enum": ["unknown_static_wire_choice"]})
        catalog_leaf = {'type': 'boolean', 'enum': [True], 'description': 'Select the issued story document.'}
        catalog_schema = {'type': 'object', 'description': 'Search declared source types.',
            'properties': {'action_type': {'type': 'string', 'enum': ['search_context']},
                'queries': {'type': 'array', 'items': {'type': 'object', 'properties': {
                    'source_types': {'type': 'object', 'properties': {'story_document': catalog_leaf}}}}}}}
        catalog_described = describe_schema(catalog_schema)
        self.assertEqual(catalog_described['properties']['queries']['items']['properties'][ 'source_types']['properties']['story_document'], catalog_leaf)
        for catalog_scalar_type, catalog_choices in (('boolean', [False]), ('boolean', [1]), ('string', [True])):
            catalog_malformed = copy.deepcopy(catalog_schema)
            catalog_member = catalog_malformed['properties']['queries']['items']['properties'][ 'source_types']['properties']['story_document']
            catalog_member.update(type=catalog_scalar_type, enum=catalog_choices)
            with self.assertRaisesRegex(ValueError, 'no enum meaning for story_document'): describe_schema(catalog_malformed)
        catalog_unknown = copy.deepcopy(catalog_schema)
        catalog_fields = catalog_unknown['properties']['queries']['items']['properties'][ 'source_types']['properties']
        catalog_fields['unknown_runtime_wire_field'] = catalog_fields.pop('story_document')
        with self.assertRaisesRegex(ValueError, 'no field: unknown_runtime_wire_field'): describe_schema(catalog_unknown)
        catalog_wrong_action = copy.deepcopy(catalog_schema)
        catalog_wrong_action['properties']['action_type']['enum'] = ['read_context']
        with self.assertRaisesRegex(ValueError, 'no field: story_document'): describe_schema(catalog_wrong_action)
        catalog_wrong_path = copy.deepcopy(catalog_schema)
        catalog_wrong_path['properties']['source_types'] = catalog_wrong_path['properties'][ 'queries']['items']['properties'].pop('source_types')
        with self.assertRaisesRegex(ValueError, 'no field: story_document'): describe_schema(catalog_wrong_path)
        catalog_ordinary = copy.deepcopy(catalog_schema)
        catalog_items = {'type': 'string', 'enum': ['story_document'], 'description': 'Choose the issued story document.'}
        catalog_ordinary['properties']['queries']['items']['properties']['source_types'] = { 'type': 'array', 'items': catalog_items}
        catalog_ordinary_described = describe_schema(catalog_ordinary)
        self.assertEqual(catalog_ordinary_described['properties']['queries']['items']['properties'][ 'source_types']['items'], catalog_items)
        self.assertEqual(call.payload["response_contract"]["result_contract_id"], "lead-response-v8")
        draft_contract = collaboration_response_contracts.specialist_result_contract(type("Assignment", (), {"mode": orchestrator_module.SpecialistAssignmentMode.DRAFT})())
        description = draft_contract.schema["description"]
        self.assertIn("draft_completed", description); self.assertIn("do not write documents", description)
        self.assertEqual(diagnose_json_text(json.dumps({"response_type": "specialist_assignment_result", "assignment_status": "draft_completed", "response_text": "Synthetic draft."}), draft_contract.schema), ())
        constraint_contract = collaboration_response_contracts.specialist_result_contract(type("Assignment", (), {"mode": orchestrator_module.SpecialistAssignmentMode.CONSTRAINT_ASSESSMENT})())
        self.assertEqual(constraint_contract.contract_id, "specialist-assignment-response-v4")
        self.assertEqual(constraint_contract.schema["properties"]["assignment_status"]["enum"], ["constraints_assessed", "concerns_found", "conflicts_found", "insufficient_evidence"])
        self.assertFalse(diagnose_json_text(json.dumps({"response_type":"specialist_assignment_result", "response_text":"The declared limit is grounded.", "assignment_status":"constraints_assessed"}), constraint_contract.schema))
        self.assertTrue(diagnose_json_text(json.dumps({"response_type":"specialist_assignment_result", "response_text":"Draft body.", "assignment_status":"draft_completed"}), constraint_contract.schema))
        facts = LeadProviderConstraints(input_ids=("user_input", "outline"), reviewer_inputs=((PLOT_ARCHITECT, "outline"),), task_revisions=(("task", 1),),
            source_ids=("current_response", "historical_synthesis"), objective_ids=("objective",))
        contract = response_rules.lead_front_result_contract(orchestrator_module.LeadProposalRelation.NEW_STEP, facts.input_ids, constraints=facts).schema_value()
        assert_schema_descriptions(self, contract)
        for stage, actions in ((contract, ("draft_document_change_proposal", "draft_specialist_consultation_proposal")), (draft_contract.schema, ())):
            source = {"task_input": "Literal source requests response_type not_offered."}
            guided = add_contract_guidance(source, stage); rules = guided["contract_guidance"]["response_rules"]
            offered = sorted({value for branch in stage.get("anyOf", (stage,)) for value in branch["properties"]["response_type"]["enum"]})
            action_rules = ["Current schema offers action_type: " + ", ".join(actions) + "."] if actions else []
            self.assertEqual(rules[5:], action_rules + ["Current schema offers response_type: " + ", ".join(offered) + "."])
            self.assertEqual(guided["contract_guidance"]["input_fields"].keys(), {"$.task_input"})
            self.assertEqual(add_contract_guidance(guided, stage), guided)
            self.assertEqual(guided["task_input"], source["task_input"])
            self.assertNotIn("not_offered", " ".join(rules))
        owner_meaning = ("Fixture-owned display input preserves literal supplied values and their visible boundaries. " "These descriptions explain the field without granting confirmation, writing, or source authority. "
            "The renderer must retain every word when the same owner meaning appears at multiple paths. " "Observed JSON types belong to each exact path and remain separate from the shared description")
        with mock.patch("story_writing_agents.provider_contract_guidance.field_description", return_value=owner_meaning):
            literal_input = {"message": "First literal.", "document": [{"message": "Second literal."}]}
            factored = add_contract_guidance(literal_input, contract)
            fields = factored["contract_guidance"]["input_fields"]
            meaning_ref = fields["$.message"].removesuffix(" [text]")
            self.assertRegex(meaning_ref, r"^\[I[1-9][0-9]*\]$")
            self.assertEqual((fields["$.message"], fields["$.document"], fields["$.document[*].message"]),
                (meaning_ref + " [text]", meaning_ref + " [array]", meaning_ref + " [text]"))
            self.assertIn("Input meaning " + meaning_ref + ": " + owner_meaning, factored["contract_guidance"]["response_rules"])
            self.assertEqual({key: value for key, value in factored.items() if key != "contract_guidance"}, literal_input)
            self.assertEqual(add_contract_guidance(factored, contract), factored)
        answers = [branch for branch in contract["anyOf"] if "answer" in branch["properties"]["response_type"]["enum"]]
        self.assertEqual(len(answers), 1)
        self.assertEqual(set(answers[0]["properties"]) - set(answers[0]["required"]), {"document_change_request_update"})
        self.assertTrue(any("cancel" in branch["description"].lower() for branch in answers))
        self.assertTrue(any("status" in branch["description"].lower() for branch in answers))
        expanded = response_rules.lead_front_result_contract(orchestrator_module.LeadProposalRelation.NEW_STEP, facts.input_ids, constraints=replace(facts, task_revisions=(("task", 1), ("task", 2)))).schema_value()
        assert_schema_descriptions(self, expanded)
        identity_free = json.dumps((contract, expanded))
        self.assertNotIn("task_reference", identity_free)
        self.assertNotIn("task_id", identity_free)
        self.assertNotIn("task_revision", identity_free)
        value = {"kind": "proposal", "message": "Review.", "authoring_scope": {"interpretation": "Inspect the declared synthetic scope.", "contributions": [{'domain': 'plot_structure', 'role': 'draft_owner'}], "dependency_slots": [],
            "activity": "review", "intent": "authoring", "domains": ["plot_structure"], "target_paths": []},
            "proposal": {"shared_premises": [], "assignments": [{"agent_id": PLOT_ARCHITECT, "mode": "review", "instruction": "Review sources.", "input_ids": ["user_input", "outline"]}]}}
        from tests.lead_fixtures.preparation_data import (
            fixture_assessment as _fixture_assessment,
        )
        assessment = asdict(_fixture_assessment(foundation_ids=("user_input",), user_id="user_input"))
        native_authoring_value = {**value, "authoring_assessment": assessment}
        self.assertEqual(diagnose_json_text(json.dumps(wire_result(native_authoring_value, 'lead-response-v7')), contract), ())
        self.assertEqual(facts.diagnose(json.dumps(value)), ())
        from story_writing_agents.provider_request_mapping import project_runtime_object
        from story_writing_agents.writing_artifacts.catalog import canonical_artifact_kind
        native = project_runtime_object(facts.prompt_facts(), "provider_constraints")
        self.assertEqual(native["available_assignment_input_source_ids"], ["user_input", "outline"])
        self.assertEqual(native["available_proposal_drafting_source_ids"], ["current_response", "historical_synthesis"])
        self.assertNotIn("available_source_ids", native)
        self.assertNotEqual(native["source_membership"], native["recommendation_source_membership"])
        self.assertIn("manuscript/PART/PATH.md", native["artifact_path_rule"])
        self.assertIsNone(canonical_artifact_kind("essays/approved-draft.md"))
        bad = copy.deepcopy(value)
        bad["proposal"]["assignments"][0]["input_ids"].append("historical_synthesis")
        self.assertEqual(facts.diagnose(json.dumps(bad)), (Rule.INPUT_NOT_OFFERED,))
        read_facts = replace(facts, allow_read_sources=True, input_ids=("user_input",), reviewer_inputs=())
        legacy = {"kind": "proposal", "message": "Prepare the approved draft.", "authoring_scope": {"interpretation": "Inspect the declared synthetic scope.", "contributions": [{'domain': 'plot_structure', 'role': 'draft_owner'}, {'domain': 'character_world', 'role': 'draft_owner'}, {'domain': 'tone_execution', 'role': 'draft_owner'}], "dependency_slots": [],
            "activity": "draft", "intent": "authoring", "domains": ["plot_structure", "character_world", "tone_execution"],
            "target_paths": []}, "proposal": {"shared_premises": [], "assignments": [
                {"agent_id": agent, "mode": "draft", "instruction": "Use the approved draft.", "input_ids": ["user_input", "historical_synthesis"]}
                for agent in (PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST)]}}
        read_contract = response_rules.lead_front_result_contract(orchestrator_module.LeadProposalRelation.NEW_STEP, read_facts.input_ids, constraints=read_facts).schema_value()
        native_read_value = {**legacy, "authoring_assessment": pending_assessment}
        native_read_value["authoring_scope"] = {**legacy["authoring_scope"], "target_paths": [docs[0]]}
        self.assertEqual(diagnose_json_text(json.dumps(wire_result(native_read_value, 'lead-response-v7')), read_contract), ())
        self.assertEqual(read_facts.diagnose(json.dumps(legacy)), (Rule.INPUT_NOT_OFFERED,))
        recommendation_value = {"kind": "recommendation", "message": "Prepare approved material.",
            "recommended_action": {"kind": "prepare_artifact", "instruction": "Use the approved draft.", "source_ids": ["historical_synthesis"], "target_paths": ["manuscript/part-01/approved.md"]}}
        self.assertEqual(facts.diagnose(json.dumps(recommendation_value)), ())
        recommendation_value["recommended_action"]["source_ids"] = ["foreign_synthesis"]
        self.assertEqual(facts.diagnose(json.dumps(recommendation_value)), (Rule.SOURCE_NOT_OFFERED,))
        self.assertIn("assignment", facts.assignment_schema()["anyOf"][0]["properties"]["input_ids"]["description"])
        self.assertIn("recommendation", facts.recommendation_schema()["anyOf"][0]["properties"]["source_ids"]["description"].lower())
        for (field, replacement, rule) in ((('input_ids', ['user_input'], Rule.INPUT_COVERAGE),
            ('input_ids', ['user_input', 'outline', 'outline'], Rule.INPUT_DUPLICATE), ('input_ids',
            [], Rule.ASSIGNMENT_INPUTS_REQUIRED), ('instruction', '', Rule.INSTRUCTION_REQUIRED),
            ('mode', 'draft', Rule.ASSIGNMENT_MODE))):
            bad = copy.deepcopy(value); bad["proposal"]["assignments"][0][field] = replacement
            self.assertIn(rule, facts.diagnose(json.dumps(bad)))
        for assignments, rule in (([], Rule.INPUT_COVERAGE),
            (value["proposal"]["assignments"] * 2, Rule.SPECIALIST_DUPLICATE),
            ([{**value["proposal"]["assignments"][0], "agent_id": CHARACTER_CUSTODIAN}], Rule.REVIEWER_INPUT)):
            self.assertIn(rule, facts.diagnose(json.dumps({**value, "proposal": {"assignments": assignments}})))
        reversed_scope = {**value["authoring_scope"], "domains": ["character_world", "plot_structure"], "contributions": [{"domain": domain, "role": "draft_owner"} for domain in ("character_world", "plot_structure")]}
        self.assertEqual(canonical_scope(reversed_scope)["domains"], ["plot_structure", "character_world"])
        with self.assertRaises(LeadContractError): canonical_scope({**reversed_scope, "domains": ["plot_structure"] * 2})
        with self.assertRaises(LeadContractError): canonical_assignments(value["proposal"]["assignments"] * 2)
        extra = {**value["proposal"]["assignments"][0], "agent_id": CHARACTER_CUSTODIAN}
        self.assertEqual([a["agent_id"] for a in canonical_assignments([extra, *value["proposal"]["assignments"]])], [PLOT_ARCHITECT, CHARACTER_CUSTODIAN])
        for nested, step in (("proposal", "consult"), ("artifact_intent", "prepare"), (None, "clarify")):
            objective = {"action": "continue", "objective_id": "objective", "next_step": step}
            body = {"kind": "proposal" if nested else "question", "message": "Visible.", **({nested: {"objective_intent": objective}} if nested else {"objective_intent": objective})}
            self.assertNotIn(Rule.OBJECTIVE_BRANCH, facts.diagnose(json.dumps(body)))
            objective["next_step"] = "prepare" if step != "prepare" else "consult"
            self.assertIn(Rule.OBJECTIVE_BRANCH, facts.diagnose(json.dumps(body)))
        question = {"kind": "question", "message": "Clarify.", "authoring_scope": value["authoring_scope"], "objective_intent": {"action": "continue", "objective_id": "objective", "next_step": "clarify"}}
        self.assertEqual(diagnose_json_text(json.dumps(wire_result({**question, "planning_target": None}, "lead-response-v7")), contract), ())
        self.assertEqual(facts.diagnose(json.dumps(question)), ())
        for kind in ("answer", "critique"):
            bad = json.dumps({**question, "kind": kind})
            self.assertTrue(diagnose_json_text(json.dumps(wire_result(json.loads(bad), "lead-response-v7")), contract))
            self.assertIn(Rule.OBJECTIVE_BRANCH, facts.diagnose(bad))
        cancelled = json.dumps({**question, "kind": "answer", "objective_intent": {"action": "cancel", "objective_id": "objective"}})
        self.assertEqual(diagnose_json_text(json.dumps(wire_result(json.loads(cancelled), "lead-response-v7")), contract), ())
        self.assertEqual(facts.diagnose(cancelled), ())
        cancel_question = json.dumps({**json.loads(cancelled), "kind": "question"})
        self.assertTrue(diagnose_json_text(json.dumps(wire_result(json.loads(cancel_question), "lead-response-v7")), contract))
        self.assertIn(Rule.OBJECTIVE_BRANCH, facts.diagnose(cancel_question))
        duplicated = {"message": "Visible.", "kind": "proposal", "artifact_intent": {"objective_intent": {"action": "start", "next_step": "prepare", "target_paths": ["core_documents/global_outline.md"] * 2}}}
        self.assertIn(Rule.ARTIFACT_OBJECTIVE_TARGETS, facts.diagnose(json.dumps(duplicated)))


        limit = COLLABORATION_VISIBLE_TEXT_MAX_UTF8_BYTES
        def recover(raw):
            return wire.recover_lead_public_response(raw, "lead-discussion-response-v1", maximum_utf8_bytes=limit,)
        public = _discussion_reply("Literal e\u0301\r\n")
        for decode in (member.decode_selected, bound.semantic_index.decode_and_validate):
            with self.assertRaises(orchestrator_module.LeadContractRejection) as rejected: decode(public[:-1] + ', "duplicate":1, "duplicate":2}')
            self.assertEqual(failure_issues(rejected.exception), ("$: duplicate object key",))
        exact = public + " " * (262144 - len(public.encode("utf-8")))
        self.assertEqual(recover(exact), "Literal e\u0301\r\n")
        self.assertIsNone(recover(exact + " "))
        native = json.loads(public); value_prefix = "Public response value (not a literal response_text string):\n"
        for value in (None, 1, "\ud800", "\0"):
            changed = json.loads(public); changed["agent_action"]["task_result"]["response_text"] = value
            expected = None if isinstance(value, str) else value_prefix + json.dumps(value)
            self.assertEqual(recover(json.dumps(changed)), expected)
        for (raw, expected) in ((('{', None), ('{"analysis":{"response_text":"PRIVATE"}}', None),
            (public[:-1] + ', "duplicate":1, "duplicate":2}', 'Literal é\r\n'), (public[:-1] + ', "debug":NaN}',
            'Literal é\r\n'), (public[:-1] + ', "debug":Infinity}', 'Literal é\r\n'), ('Direct final é\r\n',
            'Direct final é\r\n'), (json.dumps('Direct final é\r\n'), 'Direct final é\r\n'), ('42',
            'Public final value (not a structured Lead result):\n42'), ('```json\n' + public + '\n```',
            'Literal é\r\n'), ('```json\n{"analysis":{"response_text":"PRIVATE"}}\n```', None),
            ('```json\n[{"privateThought":"PRIVATE"}]\n```', None))): self.assertEqual(recover(raw), expected)
        native["agent_action"]["task_result"]["response_type"] = 7
        self.assertEqual(recover(json.dumps(native)), "Literal e\u0301\r\n")
        self.assertIsNone(recover('{"response_text":{"private":"SECRET"}}'))
        native["agent_action"]["action_type"] = "read"
        self.assertEqual(recover(json.dumps(native)), "Literal e\u0301\r\n")
        # These isolated selected-phase cases grant no final host authorization or READ authority.
        budget_index = bound.semantic_index; budget_policy = budget_index.policy
        budget_owner_id = budget_index.owners[0].owner_id; budget_identity = budget_policy.identity_for(budget_owner_id)
        budget_rules = budget_index.rule_graph; budget_owners = budget_index.owners
        budget_original_limit = budget_policy.maximum_index_schema_bytes
        with self.assertRaises(ValueError): replace(budget_policy, maximum_index_schema_bytes=65536)
        try:
            object.__setattr__(budget_policy, 'maximum_index_schema_bytes', 65536)
            self.assertNotEqual(budget_policy.identity_for(budget_owner_id), budget_identity)
            self.assertEqual(budget_policy.maximum_schema_bytes, 65536)
            self.assertIs(budget_index.rule_graph, budget_rules)
            self.assertIs(budget_index.owners, budget_owners)
        finally: object.__setattr__(budget_policy, 'maximum_index_schema_bytes', budget_original_limit)
        self.assertEqual(budget_policy.maximum_index_schema_bytes, 524288)
        self.assertEqual(budget_policy.identity_for(budget_owner_id), budget_identity)
        bound.require_submission(call.payload, call.schema)
        from types import SimpleNamespace
        from story_writing_agents.conversations import ( CollaborationLeadEvidence, LeadEvidenceStatus, LeadOutcomeScope, authoring_scope_from_dict,)
        from story_writing_agents.lead_provider_contracts import ( LeadDiscussionConstraints, LeadExplorationConstraints, PremiseDecisionConstraints,)
        from story_writing_agents.lead_preparation.reply_contract_values import lead_discussion_result_contract, lead_result_rule_seed
        from story_writing_agents.lead_preparation.collaboration_response_contracts import lead_synthesis_result_contract
        from tests.provider_wire_fixture import lead_fixture_result, lead_fixture_assessment, finite_fixture_selection
        factory = call.contract.factory
        host_task = _live_task(call, 0)
        declared = replace(factory.constraints, input_ids=('user_input', ), premise_question_id=None,
            required_input_ids=('user_input', ), per_assignment_input_ids=('user_input', ), reviewer_inputs=(),
            source_ids=('user_input', ), objective_ids=(), scope=None, scope_rule=None, preparation_kind=None,
            preparation_targets=(), preparation_specialists=(), task_revisions=((host_task['task_id'], 1), ))
        offered_owner = replace(factory, constraints=declared)
        offered_review = current_group(offered_owner, call.contract.offers, "consultation.authoring.review")
        offered_choices = dict(offered_review.semantic_index.policy.choices)
        fixed_owner = replace(factory, constraints=replace(declared, input_ids=offered_choices['input_ids'], review_candidate_ids=offered_choices['input_ids']))
        fixed_review = current_group(fixed_owner, call.contract.offers, "consultation.authoring.review")
        fixed_choices = dict(fixed_review.semantic_index.policy.choices)
        self.assertEqual(offered_choices['review_candidate_ids'], fixed_choices['review_candidate_ids'])
        self.assertEqual(offered_choices['review_candidate_binding'], ('offered',))
        self.assertEqual(fixed_choices['review_candidate_binding'], ('bound',))
        owner_id = offered_review.semantic_index.owners[0].owner_id
        self.assertEqual(fixed_review.semantic_index.owners[0].owner_id, owner_id)
        self.assertNotEqual(offered_review.semantic_index.policy.identity_for(owner_id), fixed_review.semantic_index.policy.identity_for(owner_id))
        ordered_facts = replace(declared, input_ids=('user_input', 'outline', 'draft_reply'),
            required_input_ids=('draft_reply', 'user_input'), per_assignment_input_ids=(),
            reviewer_inputs=(), review_candidate_ids=('draft_reply',))
        front_choices = dict(ordered_facts.choice_snapshot())
        continuation_choices = dict(replace(ordered_facts, continuation=True).choice_snapshot())
        self.assertEqual(front_choices['allocation_input_ids'], ('user_input', 'outline', 'draft_reply'))
        self.assertEqual(continuation_choices['allocation_input_ids'], ('user_input', 'draft_reply'))
        self.assertEqual(continuation_choices['required_input_ids'], ('draft_reply', 'user_input'))
        self.assertEqual(continuation_choices['review_candidate_ids'], ('draft_reply',))
        self.assertEqual(continuation_choices['input_ids'], front_choices['input_ids'])
        with self.assertRaises(ValueError): replace(ordered_facts, continuation=True, review_candidate_ids=('outline',)).choice_snapshot()
        with self.assertRaises(ValueError): replace(ordered_facts, continuation=True, per_assignment_input_ids=('outline',)).choice_snapshot()
        with self.assertRaisesRegex(ValueError, 'assignment obligations exceed current allocation'):
            replace(factory, schema_group_protocol=False, constraints=replace(ordered_facts, continuation=True,
                reviewer_inputs=((PLOT_ARCHITECT, 'outline'),))).for_offer(call.contract.offers)


        from collections import Counter
        def require_final_case(seed, supplied, expected, *, branch=None, logical_root=None, constraints=declared,
                               offers=call.contract.offers, group=None):
            owner = replace(factory, rule_seed=seed, constraints=constraints, schema_group_protocol=group is not None)
            selected = current_group(owner, offers, group) if group is not None else owner.for_offer(offers)
            family_counts = {'lead-discussion-response-v1': 1, 'lead-exploration-response-v1': 3, 'lead-response-v8': 1,
                'premise-decision-summary-v1': 2, 'consultation-summary-v4': 3, 'artifact-review-summary-v4': 1}
            if seed.contract_id == 'lead-response-v7':
                family_numbers = ((0,) if constraints.recommendation_only
                    else (0, 1, 2) if constraints.preparation_kind == 'prepare_consultation'
                    else (0, 1) if constraints.preparation_kind
                    else (0, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12) if constraints.scope is None
                    and constraints.readiness_source_basis_ref else (0, 1, 2, 3))
            elif seed.contract_id == 'lead-exploration-response-v1':
                has_writing_read = any(fact.source_kind is ContextSourceKind.WRITING_ARTIFACT for fact in offers.completed_read_facts + offers.delivery_read_facts)
                family_numbers = (0, 1, 2) if has_writing_read else (0, 2)
            else: family_numbers = range(family_counts[seed.contract_id])
            if (seed.contract_id == 'lead-response-v7' and constraints.scope is not None
                    and constraints.scope.intent.value == 'authoring' and constraints.scope.activity.value == 'workflow'
                    and not constraints.preparation_kind and not constraints.recommendation_only):
                family_numbers = tuple(number for number in family_numbers if number != 3)
            if group is not None:
                plan = selected.prepared_compilation
                self.assertEqual({item.logical_root for item in plan.semantic_variants}, set(family_numbers))
                family_numbers = {item.logical_root for item in plan.semantic_variants if item.group_id == group}
            require_census(selected, {seed.contract_id + ':family:' + str(i) for i in family_numbers})
            fixture_call = SimpleNamespace(contract=selected)
            native = json.loads(lead_fixture_response(fixture_call, supplied, family=0, branch_key=branch, logical_root=logical_root))
            self.assertFalse(selected.rule_graph.findings(native))
            self._require_fixture_field_neighbors(selected, native)
            message_utf8_budget = 32768
            if seed.contract_id == 'premise-decision-summary-v1':
                other_text = [text for option in expected['options']
                    for text in (option['premise_text'], option['rationale'],
                        *(text for reply in option['reply_dispositions']
                          for text in (reply['reason'], reply['residual_cost'])))]
                message_utf8_budget -= sum(len(text.encode('utf-8')) for text in other_text)
            self._require_fixture_text_boundaries(selected, native, message_utf8_budget=message_utf8_budget)
            decoded = selected.decode_response(json.dumps(native, ensure_ascii=False))
            self.maxDiff = None
            self.assertEqual(json.loads(decoded.answer_json), expected)
            from story_writing_agents.lead_provider_contracts import LeadDecodedResult
            self.assertIs(type(decoded.selected_result.value), LeadDecodedResult)
            self.assertTrue(decoded.belongs_to(selected))
            issued = next(item for item in selected.semantic_index.contracts if item.schema_id == decoded.selected_result.schema_id)
            self.assertTrue(decoded.selected_result.belongs_to(issued))
            # Complete offered IDs are selected, never inferred from acceptance of the payload.
            self.assertIn(decoded.selected_result.schema_id, selected.semantic_index.expected_schema_ids)
            self.assertEqual(dict(selected.outer_inner_schema_ids)[ native['agent_action']['schema_id']], decoded.selected_result.schema_id)
            bad = copy.deepcopy(native); bad['agent_action']['task_result']['schema_id'] = 'unoffered-semantic-id'
            with self.assertRaises(LeadContractRejection) as rejected: selected.decode_response(json.dumps(bad))
            require_current_correction(selected, rejected.exception, native['agent_action']['schema_id'], native['agent_action']['task_result']['schema_id'])
            if group is not None: require_group_case(owner, offers, supplied, expected, group, logical_root=logical_root)
            return selected, native
        # Handwritten semantic expectations; schemas only supply current issued identities.
        profile_record = { 'schema_version': 3, 'activity': 'review', 'intent': 'authoring', 'target_paths': [],
            'domains': ['tone_execution'], 'interpretation': 'Assess the supplied editorial constraint.',
            'task_id': host_task['task_id'], 'task_revision': 1, 'contributions': [{'domain': 'tone_execution',
            'role': 'constraint_assessor'}], 'dependency_slots': []}
        profile_scope = authoring_scope_from_dict(profile_record)
        profile_facts = replace(declared, scope=profile_scope, source_ids=('user_input',), objective_ids=('fixture-objective',))
        expected_profile_scope = {"interpretation": 'Assess the supplied editorial constraint.', 'intent': 'authoring', 'activity': 'review', 'target_paths': [],
            'domains': ['tone_execution'], 'contributions': [{'domain': 'tone_execution', 'role': 'constraint_assessor'}], 'dependency_slots': []}
        fixed_empty = lead_fixture_scope_record(profile_record, fixed_targets=True, fixed_dependencies=True)
        self.assertEqual(fixed_empty['paths'], {})
        self.assertEqual(fixed_empty['slots'], {})
        unspecified = lead_fixture_scope_record(profile_record)
        self.assertEqual(unspecified['paths'], [])
        self.assertEqual(unspecified['slots'], [])
        recommendation_facts = replace(profile_facts, recommendation_only=True)
        recommendation_seed = response_rules.lead_front_result_contract(
            orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=recommendation_facts)
        with self.assertRaises(LeadContractRejection):
            current_group(replace(factory, rule_seed=recommendation_seed, constraints=recommendation_facts), call.contract.offers, 'prepare.artifact')
        recommendation_record = {**profile_record, 'target_paths': [future_path]}
        recommendation_expected_scope = {**expected_profile_scope, 'target_paths': [future_path]}
        recommendation_facts = replace(recommendation_facts, scope=authoring_scope_from_dict(recommendation_record))
        recommendation_seed = response_rules.lead_front_result_contract(
            orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=recommendation_facts)
        complete_assessment = json.loads(json.dumps(asdict(_fixture_assessment())))
        complete_native_assessment = lead_fixture_assessment(complete_assessment, source_choices=('user_input',), array_sources=True)
        recommendation_native = lead_fixture_scope_record(recommendation_record, fixed_targets=True, fixed_dependencies=True)
        for kind, native_kind, selector, selected, choices in (('prepare_artifact', 'draft_document_change_proposal',
                 'target_artifact_paths', [future_path], None),
                ('prepare_consultation', 'draft_specialist_consultation_proposal',
                 'specialist_ids', [EXECUTION_SPECIALIST], tuple(SPECIALIST_IDS))):
            request = {'action_type': native_kind, 'task_instructions': 'Use supplied concern.',
                       'unique_source_ids': ['user_input'],
                       selector: (selected if choices is None else finite_fixture_selection(choices, selected))}
            selected_bound, selected_packet = require_final_case( recommendation_seed,
                {'response_type': 'proposal_drafting_recommendation',
                 'response_text': 'Retain the supplied recommendation.', 'response_details': {
                     'task_scope': recommendation_native, 'proposal_drafting_request': request, 'authoring_assessment': complete_native_assessment}},
                {'kind': 'recommendation', 'message': 'Retain the supplied recommendation.',
                 'authoring_scope': recommendation_expected_scope, 'authoring_assessment': complete_assessment,
                 'recommended_action': {'kind': kind, 'instruction': 'Use supplied concern.',
                                        'source_ids': ['user_input'],
                                        'target_paths' if choices is None else selector: selected}},
                logical_root=0, constraints=recommendation_facts,
                group={'prepare_artifact': 'prepare.artifact',
                       'prepare_consultation': 'prepare.consultation.authoring'}[kind])
            incomplete = copy.deepcopy(selected_packet)
            incomplete['agent_action']['task_result']['response_details']['authoring_assessment'] = pending_assessment
            self.assertTrue(selected_bound.rule_graph.findings(incomplete))
            with self.assertRaises(ValueError): selected_bound.decode_response(json.dumps(incomplete))
            self.assertEqual({selected_bound.factory.rule_seed.contract_id + ':family:' +
                              str(item.owner.variant.logical_root) for item in selected_bound.semantic_index.contracts
                              if type(item.owner) is LeadResultContractOwner}, {'lead-response-v7:family:0'})
            for field, wrong in (('task_instructions', ''), ('task_instructions', ' '),
                                 ('action_type', 'unoffered_recommendation_kind')):
                bad = copy.deepcopy(selected_packet)
                bad['agent_action']['task_result']['response_details'][ 'proposal_drafting_request'][field] = wrong
                self.assertEqual(bool(selected_bound.rule_graph.findings(bad)), wrong != ' ')
                if wrong == ' ':
                    self.assertTrue(selected_bound.decode_response(json.dumps(bad)).belongs_to( selected_bound))
                else: self.assertRaises(ValueError, selected_bound.decode_response, json.dumps(bad))
            for field in ('paths', 'slots'):
                bad = copy.deepcopy(selected_packet)
                bad['agent_action']['task_result']['response_details']['task_scope'][field] = []
                self.assertTrue(selected_bound.rule_graph.findings(bad))
            for empty_field in ('unique_source_ids', selector):
                empty = copy.deepcopy(selected_packet)
                member = empty['agent_action']['task_result']['response_details'][ 'proposal_drafting_request']
                member[empty_field] = (finite_fixture_selection(tuple(SPECIALIST_IDS), ())
                                       if empty_field == 'specialist_ids' else [])
                self.assertTrue(selected_bound.rule_graph.findings(empty))
                with self.assertRaises(ValueError): selected_bound.decode_response(json.dumps(empty))
            too_many = copy.deepcopy(selected_packet)
            too_many['agent_action']['task_result']['response_details'][
                'proposal_drafting_request']['unique_source_ids'] = ['user_input', 'user_input']
            self.assertTrue(selected_bound.rule_graph.findings(too_many))
            with self.assertRaises(LeadContractRejection):
                selected_bound.decode_response(json.dumps(too_many))
            if choices is not None:
                maximum = copy.deepcopy(selected_packet)
                maximum['agent_action']['task_result']['response_details'][
                    'proposal_drafting_request']['specialist_ids'] = finite_fixture_selection(
                        tuple(SPECIALIST_IDS), tuple(SPECIALIST_IDS))
                self.assertFalse(selected_bound.rule_graph.findings(maximum))
                maximum_result = json.loads(selected_bound.decode_response(json.dumps(maximum)).answer_json)
                self.assertEqual(maximum_result['recommended_action']['specialist_ids'], list(SPECIALIST_IDS))
            linked_facts = replace(recommendation_facts, objective_ids=('fixture-objective',))
            linked_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=linked_facts)
            require_final_case(linked_seed, {'response_type': 'proposal_drafting_recommendation',
                 'response_text': 'Continue this exact pending request.',
                 'response_details': {'task_scope': lead_fixture_scope_record(
                     recommendation_record, fixed_targets=True, fixed_dependencies=True), 'authoring_assessment': complete_native_assessment,
                     'proposal_drafting_request': {**request, 'document_change_request_id': 'fixture-objective'}}},
                {'kind': 'recommendation', 'message': 'Continue this exact pending request.',
                 'authoring_scope': recommendation_expected_scope, 'authoring_assessment': complete_assessment,
                 'recommended_action': {'kind': kind, 'instruction': 'Use supplied concern.',
                     'source_ids': ['user_input'], 'objective_id': 'fixture-objective',
                     'target_paths' if choices is None else selector: selected}},
                logical_root=0, constraints=linked_facts,
                group={'prepare_artifact': 'prepare.artifact', 'prepare_consultation': 'prepare.consultation.authoring'}[kind])
        recommendation_bound = current_group(bound.factory, bound.offers, "prepare.consultation.authoring")
        recommendation_call = SimpleNamespace(contract=recommendation_bound)
        actual_recommendation = json.loads(lead_fixture_response(recommendation_call, {
            'response_type': 'proposal_drafting_recommendation',
            'response_text': 'Retain the supplied recommendation.', 'response_details': {
                'task_scope': lead_fixture_bound_scope(recommendation_call, recommendation_record, record=True),
                'proposal_drafting_request': { 'action_type': 'draft_specialist_consultation_proposal',
                    'task_instructions': 'Use supplied concern.',
                    'unique_source_ids': ['user_input'],
                    'specialist_ids': finite_fixture_selection(tuple(SPECIALIST_IDS), (EXECUTION_SPECIALIST,))},
                'authoring_assessment': complete_native_assessment}}, family=0, logical_root=3))
        self.assertFalse(recommendation_bound.rule_graph.findings(actual_recommendation))
        actual_decoded = recommendation_bound.decode_response(json.dumps(actual_recommendation, ensure_ascii=False))
        self.assertEqual(json.loads(actual_decoded.answer_json), {
            'kind': 'recommendation', 'message': 'Retain the supplied recommendation.',
            'authoring_scope': recommendation_expected_scope, 'authoring_assessment': complete_assessment, 'recommended_action': {
                'kind': 'prepare_consultation', 'instruction': 'Use supplied concern.',
                'source_ids': ['user_input'], 'specialist_ids': [EXECUTION_SPECIALIST]}})
        recommendation_bound.require_authorized_answer(actual_decoded, front_authorization)
        self._require_fixture_text_boundaries(recommendation_bound, actual_recommendation, authorization=front_authorization)
        source_path = '$.agent_action.task_result.response_details.proposal_drafting_request.unique_source_ids'
        for replacement in ({'user_input': True}, [True], ['foreign_input']):
            bad = copy.deepcopy(actual_recommendation)
            request = bad['agent_action']['task_result']['response_details']['proposal_drafting_request']
            request['unique_source_ids'] = replacement
            self.assertTrue(recommendation_bound.rule_graph.findings(bad))
            with self.assertRaises(LeadContractRejection) as rejected:
                recommendation_bound.decode_response(json.dumps(bad))
            correction = recommendation_bound.corrective_input(rejected.exception)
            self.assertIn(source_path, correction)
            self.assertNotIn('proposal_drafting_request.source_ids', correction)
        changed = copy.deepcopy(actual_recommendation)
        request = changed['agent_action']['task_result']['response_details']['proposal_drafting_request']
        request['source_ids'] = {'foreign_input': True}
        self.assertTrue(recommendation_bound.rule_graph.findings(changed))
        self.assertEqual(recommendation_bound.decode_response(json.dumps(changed)).domain_value(),
                         actual_decoded.domain_value())
        del request['unique_source_ids']
        self.assertTrue(recommendation_bound.rule_graph.findings(changed))
        with self.assertRaises(LeadContractRejection):
            recommendation_bound.decode_response(json.dumps(changed))
        replacement_calls, before_authorization_calls = [], len(self.backend.calls)
        def replaced_authorization(_result, _authorization): replacement_calls.append(True)
        original_authorization = bound.factory.authorized_validator
        object.__setattr__(bound.factory, 'authorized_validator', replaced_authorization)
        try:
            for operation in (lambda: bound.require_submission(call.payload, call.schema),
                              lambda: bound.require_authorized_answer(physical_decoded, front_authorization)):
                self.assertIsNone(operation())
            self.assertEqual(replacement_calls, [])
            self.assertEqual(len(self.backend.calls), before_authorization_calls)
        finally: object.__setattr__(bound.factory, 'authorized_validator', original_authorization)
        bound.require_submission(call.payload, call.schema)
        bound.require_authorized_answer(physical_decoded, front_authorization)
        workflow_record = {**profile_record, 'activity': 'workflow', 'domains': [], 'contributions': [], 'interpretation': 'Track the pending request.'}
        workflow_value = authoring_scope_from_dict(workflow_record)
        workflow_facts = replace(profile_facts, scope=workflow_value)
        from story_writing_agents import specialist_routing as routing_module
        objective_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=workflow_facts)
        for kind in ('answer', 'critique'):
            require_final_case(objective_seed, {'response_type': kind, 'response_text': 'Cancel this request only.',
                 'response_details': { 'task_scope': lead_fixture_scope_record(
                         workflow_record, fixed_targets=True, fixed_dependencies=True),
                     'document_change_request_update': {'update_type': 'cancel_request', 'document_change_request_id':
                                                       'fixture-objective'}}},
                {'kind': kind, 'message': 'Cancel this request only.', 'authoring_scope': {"interpretation": 'Track the pending request.',
                    'intent': 'authoring', 'activity': 'workflow', 'target_paths': [],
                    'domains': [], 'contributions': [], 'dependency_slots': []},
                 'objective_intent': {'action': 'cancel', 'objective_id': 'fixture-objective'}},
                logical_root=0 if kind == 'answer' else 2, constraints=workflow_facts,
                group={'answer': 'answer.workflow', 'critique': 'critique.workflow'}[kind])
        workflow_expected = {"interpretation": 'Track the pending request.',  'intent': 'authoring', 'activity': 'workflow', 'target_paths': [],
            'domains': [], 'contributions': [], 'dependency_slots': []}
        objective_updates = (({'update_type': 'start_request', 'target_artifact_paths': [future_path],
            'requested_workflow_step': 'ask_clarification'}, {'action': 'start', 'target_paths': [future_path],
            'next_step': 'clarify'}), ({'update_type': 'continue_request',
            'document_change_request_id': 'fixture-objective', 'requested_workflow_step': 'ask_clarification'},
            {'action': 'continue', 'objective_id': 'fixture-objective', 'next_step': 'clarify'}))
        for native_update, expected_update in objective_updates:
            clarify_owner, clarify_packet = require_final_case( objective_seed,
                {'response_type': 'clarification_question', 'response_text': 'Clarify the pending target.',
                'response_details': { 'planning_target': None, 'task_scope': lead_fixture_scope_record( workflow_record,
                fixed_targets=True, fixed_dependencies=True), 'document_change_request_update': native_update}},
                {'planning_target': None, 'kind': 'question', 'message': 'Clarify the pending target.',
                'authoring_scope': workflow_expected, 'objective_intent': expected_update},
                logical_root=1, constraints=workflow_facts, group='question.workflow')
            wrong_step = copy.deepcopy(clarify_packet)
            wrong_step['agent_action']['task_result']['response_details'][ 'document_change_request_update'][ 'requested_workflow_step'] = 'draft_document_change_proposal'
            self.assertTrue(clarify_owner.rule_graph.findings(wrong_step))
        from story_writing_agents.antigravity_adapter import AntigravityAdapter
        from itertools import combinations, product
        with self.assertRaises(ValueError):
            replace(factory, rule_seed=objective_seed, constraints=replace(workflow_facts,
                scope=replace(workflow_value, schema_version=2))).for_offer(call.contract.offers, request_basis=front_selector.request_basis)
        old_rule = routing_module.authoring_scope_rules(routing_module.AuthoringActivity.WORKFLOW, routing_module.AuthoringIntent.AUTHORING, (), schema_version=2)
        with self.assertRaises(ValueError):
            replace(factory, rule_seed=objective_seed, constraints=replace(profile_facts,
                scope=None, scope_rule=old_rule)).for_offer(call.contract.offers, request_basis=front_selector.request_basis)
        profile_binding = current_group(replace(factory, rule_seed=objective_seed, constraints=workflow_facts), call.contract.offers, "answer.workflow")
        stem = objective_seed.contract_id
        self.assertEqual({item.logical_root for item in profile_binding.prepared_compilation.semantic_variants}, set(range(3)))
        self.assertTrue({'prepare.artifact', 'prepare.consultation.authoring'}.isdisjoint(profile_binding.group_workflow.catalog.group_ids))
        free_facts = replace(workflow_facts, scope=None, scope_rule=None)
        free_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=free_facts)
        profile_owner = replace(factory, rule_seed=free_seed, constraints=free_facts)
        profile_binding = current_group(profile_owner, call.contract.offers, "question.workflow")
        profile_native_cache, plain_scope_members = {}, []
        def profile_context(group):
            binding = current_group(profile_owner, call.contract.offers, group)
            if group not in profile_native_cache:
                profile_schema = native_schemas[id(binding)]
                for member in binding.semantic_index.contracts:
                    if type(member.owner) is not LeadResultContractOwner or member.owner.variant.logical_root not in (0, 1, 2): continue
                    original_key = free_seed.contract_id + ':family:' + str(member.owner.variant.logical_root)
                    group_schema = member.rule_graph.schema_value(); root = fixture_schema_node(group_schema, group_schema)
                    types = fixture_schema_node(group_schema, root['properties']['response_type'])['enum']
                    plain_scope_members.append((original_key, group_schema, tuple(types)))
                projections = (('codex', profile_schema), ('antigravity', AntigravityAdapter.native_output_schema(profile_schema)))
                projections = tuple((vendor, schema, binding.rule_graph.provider_projection(schema,
                    declared_lowering='integer_singleton_bounds' if vendor == 'antigravity' else 'identity'))
                    for vendor, schema in projections)
                profile_native_cache[group] = (projections, self._require_fixture_projections(binding, projections))
            return binding, *profile_native_cache[group]
        profile_binding, profile_projections, prepared_profile_projections = profile_context("question.workflow")
        stem = free_seed.contract_id
        free_reads = profile_binding.offers.completed_read_facts + profile_binding.offers.delivery_read_facts
        free_inputs = tuple(dict.fromkeys(free_facts.input_ids + tuple(row.evidence_id for row in free_reads)))
        free_choices = dict(profile_binding.semantic_index.policy.choices)
        required_reviewers = {item.split(':', 1)[0] for item in free_choices['reviewer_inputs']}
        preparation_specialists = free_choices['preparation_specialists']
        artifact_domains = {'core_documents/global_outline.md': 'plot_structure',
            'core_documents/part_outlines.md': 'plot_structure',
            'core_documents/character_sheets.md': 'character_world',
            'core_documents/narrative_rules.md': 'tone_execution'}
        empty_digest = 'sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
        artifact_receipts = tuple(dict.fromkeys(tuple(
            (row.evidence_id, row.artifact_locator, row.whole_source) for row in free_reads
            if row.source_kind.value == 'writing_artifact') + tuple(
            (row.evidence_id, row.locator, True) for row in profile_binding.offers.core_status_facts
            if row.locator in artifact_domains and row.status.value != 'absent'
            and row.source_utf8_bytes == 0 and row.source_digest == empty_digest)))
        literal_text = literal_operations[0]['new_content_text']
        receipt_operations = (('patch_artifact_text', 'patch', 'replacement_content_text', 'replacement_text', False),
            ('replace_artifact_text', 'replace', 'new_content_text', 'new_text', True),
            ('rename_artifact', 'rename', 'proposed_destination_path', 'suggested_destination', True),
            ('delete_artifact', 'delete', None, None, True))
        incomplete_assessment = {
            'status': 'needs_information', 'foundations': [{'requirement': 'Retain supplied workflow request.',
                'source_ids': ['user_input'], 'justification': 'Only the supplied USER instruction is used.'}],
            'direction': None, 'creative_scope': None, 'allowed_creative_actions': [],
            'protected_constraints': ['No execution authority.'], 'decisions': [{
                'decision': 'Authoring direction', 'coverage': 'missing', 'source_ids': [],
                'explanation': 'No substantive writing decision was supplied.'}],
            'missing_information': ['Authoring direction and creative scope are not supplied.'],
            'rationale': 'The workflow request grants no creative delegation.'}
        assessed_sources = free_inputs + free_choices['historical_user_source_ids']
        native_assessment = lead_fixture_assessment(incomplete_assessment, source_choices=assessed_sources)
        array_assessment = lead_fixture_assessment(incomplete_assessment, source_choices=assessed_sources, array_sources=True)
        complete_profile_assessment = lead_fixture_assessment(complete_assessment,
            source_choices=assessed_sources, array_sources=True)
        native_modes = {'draft': 'draft_content', 'review': 'review_content', 'constraint_assessment': 'assess_constraints'}
        domain_order = ('plot_structure', 'character_world', 'tone_execution')
        role_order = ('draft_owner', 'constraint_assessor')
        profile_roster = {'plot_structure': 'plot_architect', 'character_world': 'character_custodian', 'tone_execution': 'execution_specialist'}
        for fact in profile_binding.offers.completed_read_facts + profile_binding.offers.delivery_read_facts:
            if fact.source_kind.value != 'writing_artifact': continue
            domain = artifact_domains.get(fact.artifact_locator, 'tone_execution' if fact.artifact_locator.startswith('manuscript/') else None)
            self.assertIsNotNone(domain)
            reviewer = profile_roster[domain]
            self.assertIn(reviewer + ':' + fact.evidence_id, free_choices['reviewer_inputs'])
            self.assertNotIn(fact.evidence_id + ':' + reviewer, free_choices['reviewer_inputs'])
        from tests.provider_wire_fixture import _fixture_partition_matches
        free_record = {**profile_record, 'activity': 'draft', 'domains': list(domain_order),
            'contributions': [{'domain': domain, 'role': role} for domain, role in zip(
                domain_order, ('draft_owner', 'draft_owner', 'constraint_assessor'))],
            'dependency_slots': [{'slot_id': 'shared', 'dependent_domains': ['plot_structure', 'character_world']}]}
        free_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=declared)
        free_bound = current_group(replace(factory, rule_seed=free_seed, constraints=declared), call.contract.offers, "question.authoring")
        free_packet = json.loads(lead_fixture_response(SimpleNamespace(contract=free_bound), {
            'response_type': 'clarification_question', 'response_text': 'Retain the declared dependency subset.',
            'response_details': {'planning_target': None, 'task_scope': lead_fixture_scope_record(free_record)}},
            family=0, logical_root=1))
        free_schema = native_schemas[id(free_bound)]
        free_native = (free_schema, AntigravityAdapter.native_output_schema(free_schema))
        for schema, lowering in zip(free_native, ('identity', 'integer_singleton_bounds')):
            free_bound.require_projection(schema, declared_lowering=lowering)
        for duplicate_domains in ({'plot_structure': True, 'character_world': True}, {'plot_structure': True}):
            duplicated = copy.deepcopy(free_packet)
            slots = duplicated['agent_action']['task_result']['response_details']['task_scope']['slots']
            self.assertIs(type(slots), list)
            slots.append({'id': slots[0]['id'], 'domains': duplicate_domains})
            self.assertFalse(free_bound.rule_graph.findings(duplicated))
            self.assertTrue(all(not diagnose_json_text(json.dumps(duplicated), schema) for schema in free_native))
            with self.assertRaises(LeadContractRejection) as rejected_slot: free_bound.decode_response(json.dumps(duplicated))
            self.assertEqual(rejected_slot.exception.code, 'LEAD_OWNER_RULE_REJECTED')
            self.assertEqual(rejected_slot.exception.requirements, (
                '$.response_details.task_scope.slots[1].id: dependency slot IDs must be unique within one authoring scope',))
            require_current_correction(free_bound, rejected_slot.exception, duplicated['agent_action']['schema_id'], duplicated['agent_action']['task_result']['schema_id'])
            self._require_slot_repair(json.loads(free_bound.corrective_input(rejected_slot.exception)))
            slots[1]['id'] = 'another_arbitrary_dependency'
            self.assertFalse(free_bound.rule_graph.findings(duplicated))
            self.assertTrue(all(not diagnose_json_text(json.dumps(duplicated), schema) for schema in free_native))
            self.assertTrue(free_bound.decode_response(json.dumps(duplicated)).belongs_to(free_bound))
        for free_selection, free_expected in (({'plot_structure': True, 'character_world': True},
            ['plot_structure', 'character_world']), ({'plot_structure': True}, ['plot_structure']),
            ({'character_world': True}, ['character_world']), ({}, None), ({'plot_structure': True,
            'foreign_domain': True}, None), ({'plot_structure': True, 'tone_execution': True}, None)):
            free_changed = copy.deepcopy(free_packet)
            free_changed['agent_action']['task_result']['response_details']['task_scope'][ 'slots'][0]['domains'] = free_selection
            self.assertEqual(bool(free_bound.rule_graph.findings(free_changed)), free_expected is None)
            free_encoded = json.dumps(free_changed)
            for free_native_schema in free_native:
                self.assertEqual(not bool(diagnose_json_text(free_encoded, free_native_schema)), free_expected is not None)
            if free_expected is None: self.assertRaises(ValueError, free_bound.decode_response, free_encoded)
            else:
                free_decoded = free_bound.decode_response(free_encoded)
                self.assertEqual(json.loads(free_decoded.answer_json)['authoring_scope'][ 'dependency_slots'][0]['dependent_domains'], free_expected)
        review_basis_control = None; nonreview_basis_controls = {}; accepted_profiles = set()
        for intent, activity in product(('authoring', 'review_only'), ('workflow', 'draft', 'revise', 'review')):
            for size in range(4):
                for domains in combinations(domain_order, size):
                    for roles in product(role_order, repeat=size):
                        legal = ((activity == 'workflow') == (not domains)
                                 and (intent != 'review_only' or activity == 'review')
                                 and (activity not in ('draft', 'revise') or 'draft_owner' in roles))
                        duties = [{'domain': domain, 'role': role} for domain, role in zip(domains, roles)]
                        supplied_scope = {'schema_version': 3, 'activity': activity, 'intent': intent,
                            'target_paths': [], 'domains': list(domains),
                            'interpretation': 'Use the explicit current duty profile.',
                            'task_id': host_task['task_id'], 'task_revision': 1,
                            'contributions': duties, 'dependency_slots': []}
                        native_scope = lead_fixture_scope_record(supplied_scope)
                        base = {'response_type': 'clarification_question',
                                'response_text': 'Current free-scope profile.',
                                'response_details': {'planning_target': None, 'task_scope': native_scope}}
                        profile_binding, profile_projections, prepared_profile_projections = profile_context(
                            "question.workflow" if activity == "workflow" else "question." + intent)
                        fixture_call = SimpleNamespace(contract=profile_binding)
                        complete_bound, complete = profile_binding, json.loads(lead_fixture_response( fixture_call, base, family=0, logical_root=1))
                        self.assertEqual(not bool(profile_binding.rule_graph.findings( complete)), legal, (intent, activity, domains, roles))
                        if not legal: continue
                        accepted_profiles.add((intent, activity, domains, roles))
                        expected_scope = {"interpretation": 'Use the explicit current duty profile.', 'intent': intent, 'activity': activity, 'target_paths': [],
                            'domains': list(domains), 'contributions': duties, 'dependency_slots': []}
                        decoded_profile = profile_binding.decode_response(json.dumps(complete))
                        self.assertEqual(json.loads(decoded_profile.answer_json),
                            {'planning_target': None, 'kind': 'question', 'message': base['response_text'], 'authoring_scope': expected_scope})
                        self._require_fixture_field_neighbors(profile_binding, complete,
                            prepared_projections=prepared_profile_projections)
                        required_agents = tuple(agent for domain, agent in profile_roster.items() if domain in domains)
                        selected_agents = tuple(agent for agent in profile_roster.values()
                                                if agent == 'execution_specialist' or agent in required_agents)
                        profile_cases = [(1, 'clarification_question', 'question', {'planning_target': None}, {'planning_target': None}),
                                         (2, 'critique', 'critique', {}, {})]
                        profile_cases.extend((1, 'clarification_question', 'question',
                                              {'planning_target': None, 'document_change_request_update': native_update},
                                              {'planning_target': None, 'objective_intent': expected_update})
                                         for native_update, expected_update in objective_updates)
                        for response_kind in ('answer', 'critique'):
                            profile_cases.append((0 if response_kind == 'answer' else 2, response_kind, response_kind,
                                {'document_change_request_update': { 'update_type': 'cancel_request',
                                    'document_change_request_id': 'fixture-objective'}},
                                {'objective_intent': {'action': 'cancel', 'objective_id': 'fixture-objective'}}))
                        profile_cases.append((3 if intent == 'authoring' else 4, 'proposal_drafting_recommendation',
                            'recommendation', {'proposal_drafting_request': {
                                'action_type': 'draft_specialist_consultation_proposal',
                                'task_instructions': 'Use supplied concern.', 'unique_source_ids': ['user_input'],
                                'specialist_ids': (dict.fromkeys(required_agents, True)
                                    if required_agents == tuple(profile_roster.values()) else
                                    finite_fixture_selection(tuple(profile_roster.values()), selected_agents))}},
                            {'recommended_action': {'kind': 'prepare_consultation',
                                'instruction': 'Use supplied concern.',
                                'source_ids': ['user_input'], 'specialist_ids': list(selected_agents)}}))
                        consultation_rosters = (tuple(roster for count in range(1, len(profile_roster) + 1)
                            for roster in combinations(tuple(profile_roster.values()), count)
                            if set(required_agents).issubset(roster)) if activity == 'review'
                            else (required_agents,) if domains else ())
                        for active in consultation_rosters:
                            if not required_reviewers.issubset(active) or ( preparation_specialists and active != preparation_specialists): continue
                            modes = {profile_roster[domain]: ('draft' if role == 'draft_owner' else 'constraint_assessment') for domain, role in zip(domains, roles)}
                            assignments = [{'agent_id': agent, 'instruction': 'Assess supplied concern.',
                                'mode': 'review' if activity == 'review' else modes[agent],
                                'input_ids': list(free_inputs),
                                **({'review_basis': {'candidate_input_ids': list(free_inputs),
                                    'criteria': 'Assess supplied concern.'}}
                                   if activity == 'review' else {})} for agent in active]
                            native_proposal = {'assignments': {row['agent_id']: {
                                'task_instructions': row['instruction'], 'assignment_type': native_modes[row['mode']],
                                'input_anchor_id': 'user_input', 'optional_inputs': dict.fromkeys(free_inputs, True),
                                'review_basis': ({ 'candidate_input_ids': finite_fixture_selection(
                                        free_choices['review_candidate_ids'], tuple(free_inputs)),
                                    'criteria': 'Assess supplied concern.'} if activity == 'review' else None)}
                                for row in assignments}, 'required_input_recipients': (
                                    {identity: active[0] for identity in free_choices['required_input_ids']
                                     if intent == 'authoring' or identity != 'user_input'}), 'shared_premises': []}
                            extra = {'specialist_consultation_proposal': native_proposal}
                            semantic_extra = {'proposal': {'assignments': assignments, 'shared_premises': []}}
                            if intent == 'authoring':
                                extra['authoring_assessment'] = array_assessment
                                semantic_extra['authoring_assessment'] = incomplete_assessment
                            if active != required_agents:
                                if (required_reviewers.issubset(required_agents) and (not preparation_specialists
                                             or required_agents == preparation_specialists)):
                                    invalid_scope = copy.deepcopy(native_scope)
                                    if intent == 'authoring' and activity in ('draft', 'revise'):
                                        invalid_scope['paths'] = [next(path for path, owner in artifact_domains.items() if owner == domain) for domain in domains]
                                    invalid_group = ("consultation.review_only" if intent == "review_only" else
                                        "consultation.authoring.review" if activity == "review" else "consultation.authoring.content")
                                    invalid_binding, invalid_projections, _prepared = profile_context(invalid_group)
                                    invalid = json.loads(lead_fixture_response(SimpleNamespace(contract=invalid_binding), {**base,
                                        'response_type': 'specialist_consultation_proposal',
                                        'response_details': {'task_scope': invalid_scope, **extra}}, family=0,
                                        logical_root=5 if intent == 'authoring' else 6))
                                    self.assertTrue(invalid_binding.rule_graph.findings(invalid))
                                    with self.assertRaises(ValueError): invalid_binding.decode_response(json.dumps(invalid))
                                continue
                            profile_cases.append((5 if intent == 'authoring' else 6, 'specialist_consultation_proposal', 'proposal', extra, semantic_extra))
                        if intent == 'authoring':
                            artifact_cases = ([(literal_operations[0], {'kind': 'create',
                                'suggested_path': future_path, 'new_text': literal_text})]
                                if 'tone_execution' in domains else [])
                            for identity, locator, whole in artifact_receipts:
                                domain = artifact_domains.get(locator, 'tone_execution' if locator.startswith('manuscript/') else None)
                                if domain not in domains: continue
                                for native_kind, kind, native_field, field, needs_whole in receipt_operations:
                                    if (needs_whole and not whole
                                            or kind in ('rename', 'delete') and locator in artifact_domains
                                            or kind == 'rename' and domain != 'tone_execution'): continue
                                    native_operation = {'change_type': native_kind, 'evidence_id': identity}
                                    operation = {'kind': kind, 'evidence_id': identity}
                                    if native_field is not None:
                                        text = future_path if kind == 'rename' else literal_text
                                        native_operation[native_field] = text; operation[field] = text
                                    artifact_cases.append((native_operation, operation))
                            for native_operation, operation in artifact_cases:
                                profile_cases.append((7, 'artifact_change_proposal', 'proposal', {
                                    'artifact_change_proposal': {'artifact_changes': [native_operation]},
                                    'authoring_assessment': native_assessment}, {
                                    'artifact_intent': {'operations': [operation]},
                                    'authoring_assessment': incomplete_assessment}))
                        checked_profile_cases = []
                        for (family, response_kind, semantic_kind, extra, semantic_extra) in profile_cases:
                            case_native_scope, case_expected_scope = copy.deepcopy(native_scope), copy.deepcopy(expected_scope)
                            requires_current_paths = (intent == 'authoring' and activity != 'workflow' and (
                                'artifact_change_proposal' in extra
                                or extra.get('proposal_drafting_request', {}).get('action_type') == 'draft_document_change_proposal'
                                or activity in ('draft', 'revise') and any(
                                    key in extra for key in ('specialist_consultation_proposal', 'proposal_drafting_request'))))
                            if requires_current_paths:
                                paths = [next(path for path, owner in artifact_domains.items() if owner == domain) for domain in domains]
                                case_native_scope['paths'], case_expected_scope['target_paths'] = paths, paths
                            checked_profile_cases.append((family, response_kind))
                            if activity != 'workflow' and response_kind in ('answer', 'critique'):
                                compared_families = (family, 1) if not extra else (family,)
                                compatible_types = {kind for key, schema, kinds in plain_scope_members
                                    if key in {stem + ':family:' + str(number) for number in compared_families}
                                    and _fixture_partition_matches(schema, base) for kind in kinds}
                                self.assertNotIn(response_kind, compatible_types)
                                if not extra: self.assertIn('clarification_question', compatible_types)
                                else: self.assertFalse(compatible_types)
                                continue
                            if semantic_kind == 'recommendation' and intent == 'authoring':
                                extra['authoring_assessment'] = array_assessment if activity == 'workflow' else complete_profile_assessment
                                semantic_extra['authoring_assessment'] = incomplete_assessment if activity == 'workflow' else complete_assessment
                            profile_group = ({'answer': 'answer.workflow', 'critique': 'critique.workflow',
                                'question': 'question.workflow'}[semantic_kind] if activity == 'workflow'
                                and semantic_kind in ('answer', 'critique', 'question') else
                                'question.' + intent if semantic_kind == 'question' else
                                'prepare.consultation.' + intent if semantic_kind == 'recommendation' else
                                'artifact.changes' if family == 7 else 'consultation.review_only'
                                if intent == 'review_only' else 'consultation.authoring.'
                                + ('review' if activity == 'review' else 'content'))
                            profile_binding, profile_projections, prepared_profile_projections = profile_context(profile_group)
                            fixture_call = SimpleNamespace(contract=profile_binding)
                            packet = json.loads(lead_fixture_response(fixture_call,
                                {**base, 'response_type': response_kind,
                                 'response_details': {'task_scope': case_native_scope, **extra}},
                                family=0, logical_root=family))
                            if semantic_kind == 'recommendation' and intent == 'authoring':
                                if activity == 'workflow':
                                    self.assertTrue(profile_binding.rule_graph.findings(packet))
                                    with self.assertRaises(ValueError): profile_binding.decode_response(json.dumps(packet))
                                    continue
                                incomplete = copy.deepcopy(packet)
                                incomplete['agent_action']['task_result']['response_details']['authoring_assessment'] = array_assessment
                                self.assertTrue(profile_binding.rule_graph.findings(incomplete))
                                with self.assertRaises(ValueError): profile_binding.decode_response(json.dumps(incomplete))
                            if requires_current_paths:
                                empty_target = copy.deepcopy(packet)
                                empty_target['agent_action']['task_result']['response_details']['task_scope']['paths'] = []
                                self.assertTrue(profile_binding.rule_graph.findings(empty_target))
                                with self.assertRaises(ValueError): profile_binding.decode_response(json.dumps(empty_target))
                            self.assertFalse(profile_binding.rule_graph.findings(packet))
                            decoded_profile = profile_binding.decode_response(json.dumps(packet))
                            self.assertEqual(json.loads(decoded_profile.answer_json),
                                {'kind': semantic_kind, 'message': base['response_text'],
                                 'authoring_scope': case_expected_scope, **semantic_extra})
                            require_group_case(profile_owner, call.contract.offers,
                                {**base, 'response_type': response_kind,
                                 'response_details': {'task_scope': case_native_scope, **extra}},
                                {'kind': semantic_kind, 'message': base['response_text'],
                                 'authoring_scope': case_expected_scope, **semantic_extra}, profile_group, typed=family != 7, logical_root=family)
                            if family in (5, 6):
                                profile_assignments = packet["agent_action"]["task_result"][ "response_details"]["specialist_consultation_proposal"][ "assignments"]
                                for agent, assignment in profile_assignments.items():
                                    mode = assignment["assignment_type"]
                                    if mode == "review_content" and review_basis_control is None:
                                        review_basis_control = (profile_binding, copy.deepcopy(packet), copy.deepcopy(assignment["review_basis"]))
                                    elif mode in ("draft_content", "assess_constraints"):
                                        nonreview_basis_controls.setdefault( mode, (profile_binding, copy.deepcopy(packet), agent))
                            if (semantic_kind == 'proposal' and 'artifact_intent' in semantic_extra
                                    and semantic_extra['artifact_intent']['operations'][0]['kind'] == 'rename'):
                                wrong_kind = copy.deepcopy(packet)
                                wrong_kind['agent_action']['task_result']['response_details'][
                                    'artifact_change_proposal']['artifact_changes'][0][
                                    'proposed_destination_path'] = 'core_documents/global_outline.md'
                                self.assertTrue(profile_binding.rule_graph.findings(wrong_kind))
                                with self.assertRaises(ValueError): profile_binding.decode_response(json.dumps(wrong_kind))
                            if family in (5, 6, 7): self._require_fixture_field_neighbors(profile_binding, packet, prepared_projections=prepared_profile_projections)
                            if family in (3, 4) and required_agents == tuple(profile_roster.values()):
                                for required_agent in required_agents:
                                    missing_specialist = copy.deepcopy(packet)
                                    details = missing_specialist['agent_action']['task_result']['response_details']
                                    details['proposal_drafting_request']['specialist_ids'][required_agent] = False
                                    self.assertTrue(profile_binding.rule_graph.findings(missing_specialist))
                                    with self.assertRaises(ValueError): profile_binding.decode_response(json.dumps(missing_specialist))
                                    for _vendor, _schema, projected_rules in profile_projections:
                                        self.assertTrue(projected_rules.findings(missing_specialist))
                        self.assertEqual(checked_profile_cases, [(case[0], case[1]) for case in profile_cases])
                        if intent == 'authoring':
                            for identity, locator, whole in artifact_receipts:
                                if artifact_domains.get(locator) not in domains or not whole: continue
                                for kind in ('rename_artifact', 'delete_artifact'):
                                    operation = {'change_type': kind, 'evidence_id': identity}
                                    if kind == 'rename_artifact': operation['proposed_destination_path'] = future_path
                                    receipt_bound = current_group(profile_owner, call.contract.offers, 'artifact.changes')
                                    invalid = json.loads(lead_fixture_response(SimpleNamespace(contract=receipt_bound), {**base,
                                        'response_type': 'artifact_change_proposal', 'response_details': {
                                            'task_scope': case_native_scope, 'authoring_assessment': native_assessment,
                                            'artifact_change_proposal': {'artifact_changes': [operation]}}},
                                        family=0, logical_root=7))
                                    self.assertTrue(receipt_bound.rule_graph.findings(invalid))
                                    with self.assertRaises(ValueError): receipt_bound.decode_response(json.dumps(invalid))
                        bad_task = copy.deepcopy(complete)
                        bad_task['agent_action']['task_result']['response_details']['task_scope']['interpretation'] = ''
                        self.assertTrue(complete_bound.rule_graph.findings(bad_task))
        self.assertEqual(len(accepted_profiles), 91)
        self.assertIsNotNone(review_basis_control)
        self.assertEqual(set(nonreview_basis_controls), {"draft_content", "assess_constraints"})
        review_bound, review_packet, current_review_basis = review_basis_control
        for mode in ("draft_content", "assess_constraints"):
            positive_bound, positive, agent = nonreview_basis_controls[mode]
            for control_bound, control in ((review_bound, review_packet), (positive_bound, positive)):
                self.assertFalse(control_bound.rule_graph.findings(control))
                self.assertTrue(control_bound.decode_response( json.dumps(control)).belongs_to(control_bound))
            invalid_basis = copy.deepcopy(positive)
            assignment = invalid_basis["agent_action"]["task_result"]["response_details"][ "specialist_consultation_proposal"]["assignments"][agent]
            self.assertEqual(assignment["assignment_type"], mode)
            self.assertIsNone(assignment["review_basis"])
            assignment["review_basis"] = copy.deepcopy(current_review_basis)
            self.assertTrue(positive_bound.rule_graph.findings(invalid_basis))
            with self.assertRaises(orchestrator_module.LeadContractRejection) as rejected: positive_bound.decode_response(json.dumps(invalid_basis))
            self.assertIs(type(rejected.exception), orchestrator_module.LeadContractRejection)
            self.assertEqual(rejected.exception.code, "LEAD_SCHEMA_RULE_REJECTED")
            self.assertTrue(rejected.exception.requirements)
        from story_writing_agents.agent_context.actions import ContextCallReadFact
        from story_writing_agents.agent_context.manifest import ContextSourceKind
        unit_metadata = dict(evidence_id='unit-read', source_id='unit-source', revision='unit-v1', source_digest='a' * 64, boundary_digest='a' * 64, whole_source=True)
        unit_writing = ContextCallReadFact(**unit_metadata, source_kind=ContextSourceKind.WRITING_ARTIFACT, artifact_locator='core_documents/global_outline.md')
        unit_generic = ContextCallReadFact(**unit_metadata, source_kind=ContextSourceKind.CONVERSATION, artifact_locator=None)
        unit_cases = (((), 'review', 'plot_structure', (), False), ((unit_generic, ), 'review', 'plot_structure',
            (), False), ((unit_writing, ), 'review', 'plot_structure', (), True), ((unit_writing, ), 'draft',
            'plot_structure', (), False), ((unit_writing, ), 'revise', 'plot_structure', (), False),
            ((unit_writing, ), 'review', 'character_world', (), False), ((unit_writing, ), 'review',
            'plot_structure', ('core_documents/part_outlines.md', ), False))
        for facts, activity, domain, targets, answer_available in unit_cases:
            unit_record = {'schema_version': 3, 'intent': 'authoring', 'activity': activity,
                'interpretation': 'Check current READ eligibility for the declared unit scope.',
                'target_paths': list(targets), 'domains': [domain], 'task_id': host_task['task_id'],
                'task_revision': 1, 'contributions': [{'domain': domain, 'role': 'draft_owner'}],
                'dependency_slots': []}
            unit_constraints = replace(declared, scope=authoring_scope_from_dict(unit_record), recommendation_only=False, readiness_source_basis_ref=None)
            unit_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=unit_constraints)
            unit_offers = replace(call.contract.offers, completed_read_facts=facts, delivery_read_facts=())
            unit_owner = replace(factory, rule_seed=unit_seed, constraints=unit_constraints)
            unit_bound = current_group(unit_owner, unit_offers, "question.authoring")
            unit_call = SimpleNamespace(contract=unit_bound)
            unit_native_scope = lead_fixture_scope_record(unit_record, fixed_targets=True, fixed_dependencies=True)
            unit_question = json.loads(lead_fixture_response(unit_call, { 'response_type': 'clarification_question',
                'response_text': 'Inspect the READ scope.',
                'response_details': {'planning_target': None, 'task_scope': unit_native_scope}}, family=0,
                logical_root=1))
            self.assertFalse(unit_bound.rule_graph.findings(unit_question))
            unit_decoded = unit_bound.decode_response(json.dumps(unit_question))
            self.assertEqual(json.loads(unit_decoded.answer_json)['kind'], 'question')
            unit_schema = native_schemas[id(unit_bound)]
            unit_native_schemas = (unit_schema, AntigravityAdapter.native_output_schema(unit_schema))
            for schema in unit_native_schemas:
                self.assertFalse(diagnose_json_text(json.dumps(unit_question), schema))
            unit_answer_members = []
            for variant in unit_bound.prepared_compilation.semantic_variants:
                if variant.logical_root != 0: continue
                member_schema = variant.rules.schema_value()
                member_root = fixture_schema_node(member_schema, member_schema)
                types = fixture_schema_node(member_schema, member_root['properties']['response_type'])['enum']
                if 'answer' in types: unit_answer_members.append(variant.branch_key)
            self.assertEqual(bool(unit_answer_members), answer_available)
            if not answer_available: continue
            unit_bound = current_group(unit_owner, unit_offers, "answer.observed_facts")
            unit_call = SimpleNamespace(contract=unit_bound)
            unit_schema = native_schemas[id(unit_bound)]
            unit_native_schemas = (unit_schema, AntigravityAdapter.native_output_schema(unit_schema))
            unit_answer = json.loads(lead_fixture_response(unit_call, { 'response_type': 'answer',
                'response_text': 'The canonical READ supports inspection.',
                'response_details': {'task_scope': unit_native_scope}}, family=0,
                logical_root=0))
            self.assertFalse(unit_bound.rule_graph.findings(unit_answer))
            unit_decoded = unit_bound.decode_response(json.dumps(unit_answer))
            self.assertEqual(json.loads(unit_decoded.answer_json),
                {'message': 'The canonical READ supports inspection.', 'authoring_scope': {"interpretation": 'Check current READ eligibility for the declared unit scope.',
                    'intent': 'authoring', 'activity': 'review', 'target_paths': [],
                    'domains': ['plot_structure'], 'contributions': [{'domain': 'plot_structure', 'role': 'draft_owner'}], 'dependency_slots': []}})
            observed_generation = require_group_case(unit_bound.factory, unit_offers,
                {'response_type': 'answer', 'response_text': 'The canonical READ supports inspection.',
                 'response_details': {'task_scope': unit_native_scope}}, json.loads(unit_decoded.answer_json),
                'answer.observed_facts', logical_root=0)
            for schema in unit_native_schemas:
                self.assertFalse(diagnose_json_text(json.dumps(unit_answer), schema))
            for authority in ('proposal_drafting_request', 'assignments',
                              'artifact_change_proposal', 'document_change_request_update'):
                authority_frame = copy.deepcopy(unit_answer)
                authority_frame['agent_action']['task_result']['response_details'][authority] = {}
                self.assertTrue(unit_bound.rule_graph.findings(authority_frame))
                for schema in unit_native_schemas:
                    self.assertTrue(diagnose_json_text(json.dumps(authority_frame), schema))
                if authority == 'document_change_request_update':
                    with self.assertRaises(ValueError): unit_bound.decode_response(json.dumps(authority_frame))
                else:
                    authority_decoded = unit_bound.decode_response(json.dumps(authority_frame))
                    self.assertTrue(authority_decoded.belongs_to(unit_bound))
                    self.assertEqual(authority_decoded.domain_value(), unit_decoded.domain_value())

        original_selection = observed_generation.group_workflow.active_selection
        original_record = original_selection.as_object()
        original_catalog = observed_generation.group_stage.catalog
        exported_catalog = original_catalog.as_object()
        exported_catalog["groups"][0]["definition"] = "Changed detached export."
        self.assertNotEqual(exported_catalog, original_catalog.as_object())
        read_plan = observed_generation.prepared_compilation
        self.assertRaises(ValueError, replace, read_plan, read_facts=())
        self.assertRaises(ValueError, replace, read_plan, read_facts=(replace(unit_writing, evidence_id="foreign"),))
        for field, value in (("revision", "unit-v2"), ("source_digest", "c" * 64), ("boundary_digest", "d" * 64)):
            changes = {field: value}
            if field != "revision":
                self.assertRaises(ValueError, replace, unit_writing, **changes)
                changes.update(source_digest=value, boundary_digest=value)
            changed_fact = replace(unit_writing, **changes)
            changed_offers = replace(observed_generation.offers, call_id="read-update-" + field, completed_read_facts=(changed_fact,), delivery_read_facts=())
            refreshed = observed_generation.factory.for_offer(changed_offers,
                request_basis=observed_generation.request_basis, group_workflow=observed_generation.group_workflow,
                prepared_compilation=read_plan)
            self.assertIsNot(refreshed.prepared_compilation, read_plan)
            self.assertNotEqual(refreshed.group_stage.catalog.catalog_id, original_catalog.catalog_id)
            self.assertEqual(refreshed.group_stage.catalog.request_basis_ref, original_catalog.request_basis_ref)
            self.assertIs(refreshed.group_workflow.active_selection, original_selection)
            self.assertEqual(original_selection.as_object(), original_record)
            other = next(name for name in refreshed.group_stage.catalog.group_ids if name != original_selection.group_id)
            stale = group_control_packet(refreshed, other)
            stale["agent_action"]["task_result"]["catalog_id"] = original_catalog.catalog_id
            self.assertRaises(ValueError, refreshed.decode_value, stale)
        for owner, basis in ((observed_generation.factory, replace(observed_generation.request_basis,
                scope_ref="new-owner-scope-revision")), (replace(observed_generation.factory,
                authorized_validator=replaced_authorization), observed_generation.request_basis)):
            refreshed = owner.for_offer(replace(observed_generation.offers, call_id="authority-update"),
                request_basis=basis, group_workflow=observed_generation.group_workflow, prepared_compilation=read_plan)
            self.assertIs(refreshed.prepared_compilation, read_plan)
            self.assertIs(refreshed.group_workflow.phase, LeadGroupPhase.SELECT)
            self.assertNotEqual(refreshed.group_stage.catalog.request_basis_ref, original_catalog.request_basis_ref)
            self.assertEqual(original_selection.as_object(), original_record)
        read_plan.require_provenance()
        review_record = {**unit_record, "intent": "review_only", "target_paths": []}
        review_facts = replace(unit_constraints, scope=authoring_scope_from_dict(review_record))
        review_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, review_facts.input_ids, constraints=review_facts)
        require_group_case(replace(factory, constraints=review_facts, rule_seed=review_seed), unit_offers,
            {"response_type": "answer", "response_text": "Report this supplied fact only.", "response_details": {
                "task_scope": lead_fixture_scope_record(review_record, fixed_targets=True, fixed_dependencies=True)}},
            {"message": "Report this supplied fact only.", "authoring_scope": {"interpretation": "Inspect the declared synthetic scope.", "intent": "review_only",
                "activity": "review", "target_paths": [], "domains": ["plot_structure"],
                "contributions": [{"domain": "plot_structure",
                    "role": "draft_owner"}], "dependency_slots": []}}, "answer.observed_facts", logical_root=0)

        operation_record = copy.deepcopy(profile_record); operation_record['target_paths'] = [future_path]
        operation_facts = replace(declared, scope=authoring_scope_from_dict(operation_record))
        operation_seed = response_rules.lead_front_result_contract(
            orchestrator_module.LeadProposalRelation.NEW_STEP, operation_facts.input_ids, constraints=operation_facts)
        operation_reads = tuple(replace(unit_writing, evidence_id="operation-" + kind, source_id="source-" + kind,
            artifact_locator="manuscript/part-01/" + kind + ".md") for _, kind, *_ in receipt_operations)
        operation_offers = replace(call.contract.offers, call_id="mixed-operations", completed_read_facts=operation_reads, delivery_read_facts=())
        native_changes = [copy.deepcopy(literal_operations[0])]
        domain_changes = [{"kind": "create", "suggested_path": future_path, "new_text": literal_text}]
        for fact, (native_kind, kind, native_field, field, _whole) in zip(operation_reads, receipt_operations):
            native_change, domain_change = {"change_type": native_kind, "evidence_id": fact.evidence_id}, { "kind": kind, "evidence_id": fact.evidence_id}
            if field is not None:
                value = "manuscript/part-01/renamed.md" if kind == "rename" else "Literal replacement.\n"
                native_change[native_field] = value; domain_change[field] = value
            native_changes.append(native_change); domain_changes.append(domain_change)
        mixed_supplied = {"response_type": "artifact_change_proposal", "response_text": "Review five distinct changes.",
            "response_details": {"task_scope": lead_fixture_scope_record(
                operation_record, fixed_targets=True, fixed_dependencies=True),
                "artifact_change_proposal": {"artifact_changes": native_changes}, "authoring_assessment": pending_assessment}}
        mixed_domain = {"kind": "proposal", "message": "Review five distinct changes.", "authoring_scope": {
            **expected_profile_scope, "domains": ["tone_execution"], "target_paths": [future_path]},
            "artifact_intent": {"operations": domain_changes}, "authoring_assessment": pending_assessment}
        operation_owner = replace(factory, constraints=operation_facts, rule_seed=operation_seed)
        legacy_operations = current_group(operation_owner, operation_offers, "artifact.changes")
        operation_root, = {member.owner.variant.logical_root for member in legacy_operations.semantic_index.contracts if type(member.owner) is LeadResultContractOwner}
        mixed_group, legacy_base = require_group_case(operation_owner, operation_offers, mixed_supplied, mixed_domain, "artifact.changes", logical_root=operation_root, with_frame=True)
        self.assertFalse(legacy_operations.rule_graph.findings(json.loads(legacy_base)))
        self.assertEqual(mixed_group.prepared_compilation.constraints.diagnose(json.dumps(mixed_domain)), ())
        preparation_record = {**profile_record, 'activity': 'draft', 'target_paths': [future_path], 'contributions': [ {'domain': 'tone_execution', 'role': 'draft_owner'}]}
        preparation_scope = authoring_scope_from_dict(preparation_record)
        preparation_facts = replace(profile_facts, scope=preparation_scope, preparation_kind='prepare_artifact', preparation_targets=(future_path,), objective_ids=())
        preparation_seed = response_rules.lead_front_result_contract(
            orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=preparation_facts)
        preparation_native = lead_fixture_scope_record(preparation_record, fixed_targets=True, fixed_dependencies=True)
        expected_preparation_scope = {**expected_profile_scope, 'activity': 'draft', 'target_paths': [future_path],
            'contributions': [{'domain': 'tone_execution', 'role': 'draft_owner'}]}
        prepared_question_bound, _ = require_final_case(preparation_seed,
            {'response_type': 'clarification_question', 'response_text': 'Clarify this scope.',
             'response_details': {'planning_target': None, 'task_scope': preparation_native}},
            {'planning_target': None, 'kind': 'question', 'message': 'Clarify this scope.', 'authoring_scope': expected_preparation_scope},
            branch='lead-response-v7:family:0', constraints=preparation_facts)
        self.assertEqual({item.owner.variant.branch_key for item in prepared_question_bound.semantic_index.contracts},
                         {'lead-response-v7:family:0', 'lead-response-v7:family:1'})
        require_final_case(preparation_seed, {'response_type': 'artifact_change_proposal',
            'response_text': 'Create exact text.', 'response_details': {'task_scope': preparation_native,
            'artifact_change_proposal': {'artifact_changes': [ {'change_type': 'create_artifact',
            'proposed_artifact_path': future_path, 'new_content_text': 'Literal candidate.\n'}],
            'document_change_request_update': {'update_type': 'start_request',
                'target_artifact_paths': finite_fixture_selection((future_path,), (future_path,)), 'requested_workflow_step': 'draft_document_change_proposal'}},
            'authoring_assessment': pending_assessment}}, {'kind': 'proposal', 'message': 'Create exact text.',
            'authoring_scope': expected_preparation_scope, 'authoring_assessment': pending_assessment,
            'artifact_intent': {'operations': [{'kind': 'create', 'suggested_path': future_path,
            'new_text': 'Literal candidate.\n'}], 'objective_intent': {'action': 'start',
                'target_paths': [future_path], 'next_step': 'prepare'}}}, branch='lead-response-v7:family:1',
            constraints=preparation_facts)
        consultation_facts = replace(profile_facts, preparation_kind='prepare_consultation', preparation_specialists=(EXECUTION_SPECIALIST,))
        consultation_seed = response_rules.lead_front_result_contract(
            orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=consultation_facts)
        consultation = lead_fixture_assignments([{
            'agent_id': EXECUTION_SPECIALIST, 'task_instructions': 'Assess supplied constraint.',
            'assignment_type': 'review_content', 'input_source_ids': ['user_input'],
             'review_basis': {'candidate_input_ids': ['user_input'], 'criteria': 'Assess supplied constraint.'}}],
            input_choices=('user_input',), review_choices=('user_input',), anchors={EXECUTION_SPECIALIST: 'user_input'},
            recipients={'user_input': EXECUTION_SPECIALIST})
        require_final_case(consultation_seed, {'response_type': 'specialist_consultation_proposal',
            'response_text': 'Prepare exact consultation.', 'response_details': { 'task_scope': fixed_empty,
            'specialist_consultation_proposal': { **consultation, 'shared_premises': []},
            'authoring_assessment': pending_assessment}}, {'kind': 'proposal', 'message': 'Prepare exact consultation.',
            'authoring_scope': expected_profile_scope, 'authoring_assessment': pending_assessment,
            'proposal': {'assignments': [{'agent_id': EXECUTION_SPECIALIST,
            'instruction': 'Assess supplied constraint.', 'mode': 'review', 'input_ids': ['user_input'], 'review_basis': {'candidate_input_ids': ['user_input'],
                    'criteria': 'Assess supplied constraint.'}}],
            'shared_premises': []}}, branch='lead-response-v7:family:1', constraints=consultation_facts)
        mixed_record = {**profile_record, 'contributions': [ {'domain': 'tone_execution', 'role': 'draft_owner'}],
            'dependency_slots': [ {'slot_id': 'setting', 'dependent_domains': ['tone_execution']}]}
        mixed_scope = authoring_scope_from_dict(mixed_record)
        mixed_facts = replace(consultation_facts, scope=mixed_scope, scope_rule=None)
        mixed_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=mixed_facts)
        evidence_values = {'justification': 'The user supplied the bounded material.', 'requirement': 'Supplied brief'}
        wire_evidence = {**evidence_values, 'unique_source_ids': ['user_input']}
        typed_evidence = {**evidence_values, 'source_ids': ['user_input']}
        assessment_values = {'allowed_creative_actions': ['bounded description'],
         'missing_information': ['The ending choice is missing.'], 'protected_constraints': ['preserve supplied facts'],
         'rationale': 'Literal mixed-row selection fixture.', 'status': 'needs_information'}
        mixed_rows = (('Supplied setting', 'supplied', ['user_input'], 'The user supplied this choice.'),
            ('Delegated voice', 'delegated', ['user_input'], 'The user delegated this bounded choice.'),
            ('Missing ending', 'missing', [], 'The required choice remains missing.'),
            ('Missing choice identified', 'missing', ['user_input'], 'The supplied request identifies an unresolved choice.'))
        wire_decisions, typed_decisions = (
            [{'decision': decision, 'coverage': coverage, key: selected, 'explanation': explanation}
             for decision, coverage, selected, explanation in mixed_rows]
            for key in ('unique_source_ids', 'source_ids'))
        wire_assessment = {**assessment_values, 'foundations': [wire_evidence], 'direction': wire_evidence, 'creative_scope': wire_evidence, 'decisions': wire_decisions}
        typed_assessment = {**assessment_values, 'foundations': [typed_evidence],
                            'direction': typed_evidence, 'creative_scope': typed_evidence, 'decisions': typed_decisions}
        wire_shared = {'basis_input_ids': {'user_input': True}, 'selected_premise': 'Keep the supplied setting grounded.', 'slot_id': 'setting'}
        typed_shared = {'basis_input_ids': ['user_input'], 'selected_premise': 'Keep the supplied setting grounded.', 'slot_id': 'setting'}
        mixed_expected = {'kind': 'proposal', 'message': 'Prepare exact consultation.',
                          'authoring_scope': {**expected_profile_scope, 'contributions': [
                 {'domain': 'tone_execution', 'role': 'draft_owner'}],
                                             'dependency_slots': [{'slot_id': 'setting',
                                                 'dependent_domains': ['tone_execution']}]},
                          'authoring_assessment': typed_assessment, 'proposal': {'assignments': [{
                              'agent_id': EXECUTION_SPECIALIST, 'instruction': 'Assess supplied constraint.',
                              'mode': 'review',
                              'input_ids': ['user_input'], 'review_basis': {'candidate_input_ids': ['user_input'],
                    'criteria': 'Assess supplied constraint.'},}], 'shared_premises': [typed_shared]}}
        mixed_selected, mixed_native = require_final_case(mixed_seed,
            { 'response_type': 'specialist_consultation_proposal', 'response_text': 'Prepare exact consultation.',
            'response_details': {'task_scope': lead_fixture_scope_record( mixed_record, fixed_targets=True,
            fixed_dependencies=True), 'specialist_consultation_proposal': {**consultation,
            'shared_premises': [wire_shared]}, 'authoring_assessment': wire_assessment}}, mixed_expected,
            branch='lead-response-v7:family:1', constraints=mixed_facts)
        zero_native = copy.deepcopy(mixed_native)
        zero_native['agent_action']['task_result']['response_details'][
            'specialist_consultation_proposal']['shared_premises'][0][ 'basis_input_ids'] = {'user_input': False}
        zero_expected = copy.deepcopy(mixed_expected)
        zero_expected['proposal']['shared_premises'][0]['basis_input_ids'] = []
        self.assertFalse(mixed_selected.rule_graph.findings(zero_native))
        self.assertEqual(json.loads(mixed_selected.decode_response( json.dumps(zero_native, ensure_ascii=False)).answer_json), zero_expected)
        for location, row, field, replacement in (('assessment', 0, 'unique_source_ids', []),
            ('assessment', 1, 'unique_source_ids', []), ('assessment', 0, 'unique_source_ids', [True]),
            ('assessment', 0, 'unique_source_ids', ['foreign_input']),
            ('shared', 0, 'basis_input_ids', 'user_input'), ('shared', 0, 'basis_input_ids', {'user_input': True,
            'foreign_input': True})):
            bad = copy.deepcopy(mixed_native); details = bad['agent_action']['task_result']['response_details']
            target_rows = (details['authoring_assessment']['decisions'] if location == 'assessment' else details['specialist_consultation_proposal']['shared_premises'])
            target_rows[row][field] = replacement
            self.assertTrue(mixed_selected.rule_graph.findings(bad))
            with self.assertRaises(LeadContractRejection) as rejected:
                mixed_selected.decode_response(json.dumps(bad, ensure_ascii=False))
            if location == 'assessment':
                correction = mixed_selected.corrective_input(rejected.exception)
                self.assertIn('authoring_assessment.decisions', correction)
                self.assertIn('.unique_source_ids', correction)
        readiness_facts = replace(declared, readiness_source_basis_ref='fixture-readiness-basis')
        readiness_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=readiness_facts)
        criterion_groups = ( ('core_documents/global_outline.md',
             ('plot_progression', 'conflict', 'ending', 'required_setup')),
            ('core_documents/part_outlines.md', ('all_units', 'transitions', 'late_progression')),
            ('core_documents/character_sheets.md',
             ('roles', 'relationships', 'motivation', 'character_settings', 'character_change')),
            ('core_documents/narrative_rules.md', ('point_of_view', 'tone', 'expression', 'narration', 'exceptions')))
        expected_book = {'book_scope_status': 'needs_scope_decision',
            'whole_book_scope': 'The USER must decide the remaining whole-book scope.',
            'source_ids': ['user_input'], 'direction_source_ids': ['user_input'], 'whole_book_units': [{
                'book_unit_id': 'opening', 'book_unit_extent': 'The supplied opening.',
                'book_unit_coverage': 'missing', 'source_ids': [],
                'explanation': 'The USER has not supplied this unit.'}], 'author_decisions': [{
                'author_decision_id': 'ending-choice', 'author_decision_text': 'Choose the ending.',
                'author_decision_coverage': 'missing', 'decision_scope_unit_ids': ['opening'],
                'source_ids': [], 'explanation': 'The author has not decided the ending.'}],
            'allowed_creative_actions': [], 'protected_constraints': ['Preserve the supplied opening.']}
        expected_documents = []
        for path, criteria in criterion_groups:
            expected_documents.append({ 'document_path': path, 'document_read_source_id': None,
                'covered_whole_book_unit_ids': ['opening'], 'criteria_findings': [{
                    'criterion_id': criterion, 'criterion_judgment': 'criteria_unknown', 'source_ids': ['user_input'],
                    'depends_on_author_decision_ids': ['ending-choice'],
                    'explanation': 'No qualified document READ has established this criterion.'}
                    for criterion in criteria],
                'dependency_source_ids': [], 'remaining_author_decision_ids': ['ending-choice'],
                'intentional_reader_secrets': [{ 'secret_matter': 'The ending remains undecided.',
                    'secret_scope_unit_ids': ['opening'], 'source_ids': ['user_input'],
                    'author_side_fact': 'No author-side ending is supplied.',
                    'author_fact_source_ids': [], 'author_fact_coverage': 'missing',
                    'explanation': 'This is missing author information, not a readiness claim.'}],
                'missing_information': ['A qualified READ and the author decision are missing.'],
                'rationale': 'Retain uncertainty and grant no readiness or execution authority.'})
        expected_readiness = {'source_basis_ref': 'fixture-readiness-basis', 'book_basis': expected_book,
            'document_judgments': expected_documents,
            'missing_information': ['The complete current documents have not been READ.'],
            'rationale': 'This fixture reports unknown criteria without claiming completion.'}
        native_readiness = copy.deepcopy(expected_readiness)
        def encode_readiness_sources(value, choices=('user_input',)):
            if isinstance(value, dict):
                for key, item in tuple(value.items()):
                    if key in ('source_ids', 'dependency_source_ids'):
                        value[key] = finite_fixture_selection(choices, item)
                    else: encode_readiness_sources(item, choices)
            elif isinstance(value, list):
                for item in value: encode_readiness_sources(item, choices)
        encode_readiness_sources(native_readiness)
        native_readiness['document_judgments'] = { row['document_path']: {**row, 'criteria_findings': {
                criterion['criterion_id']: criterion for criterion in row['criteria_findings']}}
            for row in native_readiness['document_judgments']}
        readiness_bound, readiness_packet = require_final_case(readiness_seed, {
            'response_type': 'core_document_readiness_assessment',
            'response_text': 'Report current missing readiness facts.', 'response_details': {
                'writing_task_scope': None, 'core_document_assessment': native_readiness}}, {
            'kind': 'answer', 'message': 'Report current missing readiness facts.',
            'authoring_scope': None, 'core_document_assessment': expected_readiness},
            logical_root=9, constraints=readiness_facts, group='readiness.core_documents')
        readiness_details = readiness_packet['agent_action']['task_result']['response_details']
        assessment_path = ('agent_action', 'task_result', 'response_details', 'core_document_assessment')
        readiness_invalid = ((('source_basis_ref',), 'a-different-source-basis'),
            (('book_basis', 'book_scope_status'), 'ready'),
            (('book_basis', 'whole_book_units', 0, 'book_unit_coverage'), 'complete'),
            (('book_basis', 'author_decisions', 0, 'author_decision_coverage'), 'complete'),
            (('document_judgments', 'core_documents/global_outline.md', 'document_path'),
             'core_documents/part_outlines.md'),
            (('document_judgments', 'core_documents/global_outline.md', 'document_read_source_id'),
             'unread-document-id'), (('document_judgments', 'core_documents/global_outline.md', 'criteria_findings',
              'ending', 'criterion_id'), 'conflict'),
            (('document_judgments', 'core_documents/global_outline.md', 'criteria_findings',
              'ending', 'criterion_judgment'), 'ready'), (('document_judgments', 'core_documents/global_outline.md',
              'intentional_reader_secrets', 0, 'author_fact_coverage'), 'complete'))
        for relative_path, invalid in readiness_invalid:
            bad = copy.deepcopy(readiness_packet); node = bad
            for part in assessment_path + relative_path[:-1]: node = node[part]
            node[relative_path[-1]] = invalid
            self.assertTrue(readiness_bound.rule_graph.findings(bad), relative_path)
        for omitted in ('ending',):
            bad = copy.deepcopy(readiness_packet)
            del bad['agent_action']['task_result']['response_details']['core_document_assessment'][
                'document_judgments']['core_documents/global_outline.md']['criteria_findings'][ omitted]
            self.assertTrue(readiness_bound.rule_graph.findings(bad))
        self.assertIsNone(readiness_details['writing_task_scope'])
        self.assertEqual(tuple(native_readiness['document_judgments']), tuple(path for path, _ in criterion_groups))
        free_readiness = {**copy.deepcopy(expected_readiness), 'source_basis_ref': free_facts.readiness_source_basis_ref}
        free_native_readiness = copy.deepcopy(free_readiness)
        encode_readiness_sources(free_native_readiness, free_inputs)
        free_native_readiness['document_judgments'] = { row['document_path']: {**row, 'criteria_findings': {
                criterion['criterion_id']: criterion for criterion in row['criteria_findings']}}
            for row in free_native_readiness['document_judgments']}
        free_ready_bound = current_group(profile_owner, call.contract.offers, 'readiness.core_documents')
        free_ready_packet = json.loads(lead_fixture_response(SimpleNamespace(contract=free_ready_bound), {
            'response_type': 'core_document_readiness_assessment',
            'response_text': 'Report current missing readiness facts.',
            'response_details': {'writing_task_scope': None, 'core_document_assessment': free_native_readiness}},
            family=0, logical_root=9))
        self.assertFalse(free_ready_bound.rule_graph.findings(free_ready_packet))
        self.assertEqual(json.loads(free_ready_bound.decode_response(json.dumps(free_ready_packet)).answer_json), {
            'kind': 'answer', 'message': 'Report current missing readiness facts.',
            'authoring_scope': None, 'core_document_assessment': free_readiness})
        self._require_fixture_field_neighbors(free_ready_bound, free_ready_packet)
        for relative_path, replacement in readiness_invalid:
            bad = copy.deepcopy(free_ready_packet)
            node = bad['agent_action']['task_result']['response_details']['core_document_assessment']
            for part in relative_path[:-1]: node = node[part]
            node[relative_path[-1]] = replacement
            self.assertTrue(free_ready_bound.rule_graph.findings(bad), relative_path)
        discussion_seed = lead_discussion_result_contract( LeadDiscussionConstraints('test-discussion-control', host_task['task_id'], 1))
        for kind, response_type in (('answer', 'answer'), ('question', 'clarification_question')):
            message = 'Literal discussion with no task, candidate, or dispatch authority.'
            require_final_case(discussion_seed, {'response_type': response_type,
                'response_text': message, 'response_details': {'used_evidence_ids': {}}},
                {'message': message, 'used_evidence_ids': [],
                 **({'kind': kind} if kind == 'question' else {})},
                branch='lead-discussion-response-v1:family:0')
        exploration_seed = lead_result_rule_seed('lead-exploration-response-v1', LeadExplorationConstraints(input_ids=('user_input',)).schema())
        for idea_kind in ('hypothesis', 'alternative', 'short_example'):
            message, material = 'Provisional only.', 'A deliberately supplied tentative example.'
            require_final_case(exploration_seed, {'response_type': 'lead_exploration', 'response_text': message,
                'response_details': {'status': 'ideas', 'ideas': [{'idea_kind': idea_kind,
                'material_text': material, 'basis_input_ids': {'user_input': True}}],
                'grounded_observations': []}}, {'kind': 'exploration', 'message': message, 'status': 'ideas',
                'ideas': [{'kind': idea_kind, 'material_text': material, 'basis_input_ids': ['user_input']}],
                'grounded_observations': []}, branch='lead-exploration-response-v1:family:0')
        require_final_case(exploration_seed, {'response_type': 'lead_exploration',
            'response_text': 'Which provisional direction?', 'response_details': { 'status': 'clarification'}},
            {'kind': 'exploration', 'message': 'Which provisional direction?',
             'status': 'clarification'}, branch='lead-exploration-response-v1:family:2')
        premise = PremiseDecisionConstraints(question_id='fixture-question', input_ids=('user_input',))
        observation_packet_binding, observation_packet = require_final_case( exploration_seed,
            {'response_type': 'lead_exploration',
             'response_text': 'Retain the stated request without inventing material.',
             'response_details': {'status': 'ideas', 'ideas': [], 'grounded_observations': [{
                     'text': 'The offered outline is available as a whole-source READ.',
                     'evidence_input_ids': {'unit-read': True}}]}}, {'kind': 'exploration',
             'message': 'Retain the stated request without inventing material.',
             'status': 'ideas', 'ideas': [], 'grounded_observations': [{
                 'text': 'The offered outline is available as a whole-source READ.',
                 'evidence_input_ids': ['unit-read']}]}, branch='lead-exploration-response-v1:family:1',
            offers=replace(call.contract.offers, completed_read_facts=(unit_writing,), delivery_read_facts=()))
        empty_observation = copy.deepcopy(observation_packet)
        empty_observation['agent_action']['task_result']['response_details'][ 'grounded_observations'] = []
        self.assertTrue(observation_packet_binding.rule_graph.findings(empty_observation))
        with self.assertRaises(ValueError): observation_packet_binding.decode_response(json.dumps(empty_observation))
        premise_seed = lead_result_rule_seed('lead-response-v8', premise.front_schema())
        premise_rows = [{'agent_id': PLOT_ARCHITECT, 'task_instructions': 'Assess this premise only.',
                         'assignment_type': 'analyze_premise', 'input_source_ids': ['user_input'],
                         'review_basis': None}]
        premise_allocations = lead_fixture_assignments(premise_rows,
            input_choices=('user_input',), review_choices=('user_input',), anchors={PLOT_ARCHITECT: 'user_input'},
            recipients={'user_input': PLOT_ARCHITECT})
        premise_message = 'Separately confirm provisional premise analysis.'
        require_final_case(premise_seed, {'response_type': 'specialist_consultation_proposal',
            'response_text': premise_message, 'response_details': {'writing_task_scope': None,
                'specialist_consultation_proposal': {**premise_allocations, 'premise_decision': {
                    'question_id': 'fixture-question', 'slot_id': 'choice',
                        'question': 'Which route?', 'dependent_domains': {'plot_structure': True}}}}},
            {'kind': 'proposal', 'message': premise_message, 'authoring_scope': None,
                'proposal': {'assignments': [{'agent_id': PLOT_ARCHITECT,
                    'instruction': 'Assess this premise only.', 'mode': 'premise_analysis',
                    'input_ids': ['user_input']}], 'premise_decision': {
                    'question_id': 'fixture-question', 'slot_id': 'choice', 'question': 'Which route?',
                    'dependent_domains': ['plot_structure']}}}, logical_root=0, group='premise.analysis')
        premise_summary = PremiseDecisionConstraints(question_id='fixture-question',
            reply_alternatives=(('reply-A', ('first', 'second')), ('reply-B', ()),
                                ('reply-C', ('support',))), unavailable_reply_ids=('reply-B',))
        summary_seed = lead_result_rule_seed('premise-decision-summary-v1', premise_summary.summary_schema())
        require_final_case(summary_seed, {'response_type': 'premise_decision_summary',
            'response_text': 'Ask USER; retain choice authority.', 'response_details': {
                'status': 'clarification', 'options': [], 'recommended_option_key': None}},
            {'message': 'Ask USER; retain choice authority.', 'status': 'clarification',
             'options': [], 'recommended_option_key': None}, branch='premise-decision-summary-v1:family:0')
        for disposition in ('used', 'modified', 'deferred', 'rejected'):
            chosen = ['first'] if disposition in {'used', 'modified'} else []
            native_replies = { 'reply-A': {'reply_event_id': 'reply-A', 'alternative_keys': finite_fixture_selection(('first', 'second'),
                    chosen), 'disposition': disposition, 'reason': 'Literal disposition.',
                    'residual_cost': 'Preserve this remaining concern.'},
                'reply-B': {'reply_event_id': 'reply-B', 'alternative_keys': {}, 'disposition': 'unavailable',
                    'reason': 'The actual offered reply is unavailable.', 'residual_cost': 'Unknown.'},
                'reply-C': {'reply_event_id': 'reply-C', 'alternative_keys': {'support': True}, 'disposition': 'used',
                    'reason': 'Use the independently offered supporting alternative.',
                    'residual_cost': 'Retain the stated uncertainty.'}, }
            expected_replies = [ {'reply_event_id': 'reply-A', 'alternative_keys': chosen,
                    'disposition': disposition, 'reason': 'Literal disposition.',
                     'residual_cost': 'Preserve this remaining concern.'},
                {'reply_event_id': 'reply-B', 'alternative_keys': [], 'disposition': 'unavailable',
                 'reason': 'The actual offered reply is unavailable.', 'residual_cost': 'Unknown.'},
                {'reply_event_id': 'reply-C', 'alternative_keys': ['support'], 'disposition': 'used',
                 'reason': 'Use the independently offered supporting alternative.',
                 'residual_cost': 'Retain the stated uncertainty.'},]
            selected, native = require_final_case(summary_seed, { 'response_type': 'premise_decision_summary',
                    'response_text': 'Provisional options.',
                'response_details': {'status': 'options', 'recommended_option_key': 'route',
                    'options': [{'option_key': 'route', 'premise_text': 'A supplied provisional route.',
                        'rationale': 'A supplied reason.', 'reply_dispositions': native_replies}]}},
                {'status': 'options', 'message': 'Provisional options.',
                    'recommended_option_key': 'route', 'options': [{'option_key': 'route',
                        'premise_text': 'A supplied provisional route.', 'rationale': 'A supplied reason.',
                        'reply_dispositions': expected_replies}]}, branch='premise-decision-summary-v1:family:1')
            bad = copy.deepcopy(native)
            bad['agent_action']['task_result']['response_details'][ 'recommended_option_key'] = 'absent'
            with self.assertRaises(ValueError): selected.decode_response(json.dumps(bad))
            bad = copy.deepcopy(native)
            replies = bad['agent_action']['task_result']['response_details']['options'][0][ 'reply_dispositions']
            replies['reply-A']['disposition'] = 'unavailable'
            self.assertTrue(selected.rule_graph.findings(bad))
            unexpected = copy.deepcopy(native)
            reply_map = unexpected['agent_action']['task_result']['response_details']['options'][0][ 'reply_dispositions']
            self.assertNotIn('not-offered-reply', reply_map)
            reply_map['not-offered-reply'] = copy.deepcopy(reply_map['reply-A'])
            self.assertTrue(selected.rule_graph.findings(unexpected))
            self.assertTrue(selected.rule_graph.provider_projection().findings(unexpected))
            with self.assertRaises(ValueError): selected.decode_response(json.dumps(unexpected, ensure_ascii=False))
        scope_record = {'activity': 'review', 'intent': 'authoring', 'schema_version': 3,
            'target_paths': [], 'domains': ['tone_execution'], 'interpretation': 'Literal test scope.',
            'task_id': host_task['task_id'], 'task_revision': 1,
            'contributions': [{'domain': 'tone_execution', 'role': 'constraint_assessor'}], 'dependency_slots': []}
        scope_value = authoring_scope_from_dict(scope_record)
        synthesis_constraints = replace( declared, scope=scope_value, continuation=True, review_candidate_ids=('user_input',))
        evidence = CollaborationLeadEvidence(LeadOutcomeScope.STORY_SPECIFIC, LeadEvidenceStatus.EMPTY, ())
        synthesis_seed = lead_synthesis_result_contract(evidence=evidence, input_ids=('user_input',
            ), reply_event_ids=(), allow_next_intent=True, artifact_review=False,
            authoring_scope=scope_value, constraints=synthesis_constraints)
        with self.assertRaisesRegex(ValueError, 'physical continuation requires frozen review'):
            replace(factory, rule_seed=synthesis_seed, schema_group_protocol=False, constraints=replace(synthesis_constraints,
                review_candidate_ids=None) ).for_offer(call.contract.offers)

        require_final_case(synthesis_seed, {'response_type': 'consultation_summary',
            'response_text': 'Literal independent synthesis.', 'response_details': {}},
            {'message': 'Literal independent synthesis.'},
            branch='consultation-summary-v4:family:0', constraints=synthesis_constraints)
        followup = lead_fixture_assignments([{'agent_id': EXECUTION_SPECIALIST,
            'task_instructions': 'Review the remaining supplied concern.',
            'assignment_type': 'review_content', 'input_source_ids': ['user_input'],
             'review_basis': {'candidate_input_ids': ['user_input'],
                 'criteria': 'Review the remaining supplied concern.'}}],
            input_choices=('user_input',), review_choices=('user_input',), anchors={EXECUTION_SPECIALIST: 'user_input'},
            recipients={'user_input': EXECUTION_SPECIALIST})
        require_final_case(synthesis_seed, {'response_type': 'consultation_summary',
            'response_text': 'Retain the remaining concern.', 'response_details': {
                'follow_up_consultation': {**followup, 'consultation_purpose': 'Resolve this concern.'}}},
            {'message': 'Retain the remaining concern.', 'next_intent': { 'purpose': 'Resolve this concern.',
                    'assignments': [{'agent_id': EXECUTION_SPECIALIST,
                    'instruction': 'Review the remaining supplied concern.', 'mode': 'review',
                    'input_ids': ['user_input'], 'review_basis': {'candidate_input_ids': ['user_input'],
                    'criteria': 'Review the remaining supplied concern.'}}]}}, branch='consultation-summary-v4:family:1',
            constraints=synthesis_constraints)
        require_final_case(synthesis_seed, {'response_type': 'consultation_summary',
             'response_text': 'Confirm one exact consultation preparation next.',
             'response_details': {'proposal_drafting_request': {
                 'action_type': 'draft_specialist_consultation_proposal',
                 'task_instructions': 'Retain the exact remaining concern.',
                 'unique_source_ids': ['user_input'],
                 'specialist_ids': finite_fixture_selection( tuple(SPECIALIST_IDS), (EXECUTION_SPECIALIST,))}}},
            {'message': 'Confirm one exact consultation preparation next.',
             'recommended_action': {'kind': 'prepare_consultation',
                 'instruction': 'Retain the exact remaining concern.',
                 'source_ids': ['user_input'], 'specialist_ids': [EXECUTION_SPECIALIST]}},
            branch='consultation-summary-v4:family:2', constraints=synthesis_constraints)
        review_seed = lead_synthesis_result_contract(evidence=evidence, input_ids=('user_input',),
            reply_event_ids=(), allow_next_intent=False, artifact_review=True,
            authoring_scope=scope_value, constraints=synthesis_constraints)
        for native_decision, expected_decision in (
                ('ready_for_apply_confirmation', 'propose'), ('revision_required', 'revise'),
                ('rejected', 'reject')):
            require_final_case(review_seed, {'response_type': 'artifact_review_summary',
                'response_text': 'Separate Apply and Commit authority.',
                'response_details': {'review_outcome': native_decision}},
                {'decision': expected_decision, 'message': 'Separate Apply and Commit authority.'},
                branch='artifact-review-summary-v4:family:0', constraints=synthesis_constraints)

        # Final GENERATE bindings, not legacy exports: native projections and typed assessment agree.
        from story_writing_agents import authoring_admission as admission
        sufficient = admission.assessment_to_dict(_fixture_assessment())
        with self.assertRaises(ValueError): admission.assessment_schema((), require_admission=True)
        assessment_cases = [(sufficient, True)]
        for status in ('needs_information', 'analysis_only'):
            assessment_cases.append(({**pending_assessment, 'status': status}, True))
            assessment_cases.append(({**pending_assessment, 'status': status, 'missing_information': [],
                'rationale': 'Internal source-linking or pending approval needs explanation, not another USER request.'}, True))
        assessment_cases.extend((({**sufficient, 'creative_scope': None}, True),
            ({**sufficient, 'allowed_creative_actions': []}, True),
            ({**sufficient, 'creative_scope': None, 'allowed_creative_actions': []}, False)))
        for field in sufficient:
            absent = copy.deepcopy(sufficient); del absent[field]; assessment_cases.append((absent, False))
            for replacement in (None, 7):
                assessment_cases.append(({**sufficient, field: replacement}, field == 'creative_scope' and replacement is None))
        for field in ('foundations', 'decisions'):
            assessment_cases.extend((({**sufficient, field: []}, False), ({**sufficient, field: sufficient[field] * 33}, False)))
        for field in ('allowed_creative_actions', 'protected_constraints', 'missing_information'):
            for replacement in ([' '], ['x'] * 33): assessment_cases.append(({**sufficient, field: replacement}, False))
        assessment_cases.extend((({**sufficient, 'status': 'unknown'}, False),
            ({**sufficient, 'missing_information': ['Undecided.']}, False),
            ({**sufficient, 'rationale': ' '}, False), ({**sufficient, 'rationale': 'x' * 4097}, False)))
        for container, fields in (('foundations', ('requirement', 'source_ids', 'justification')),
                ('direction', ('requirement', 'source_ids', 'justification')),
                ('creative_scope', ('requirement', 'source_ids', 'justification')),
                ('decisions', ('decision', 'coverage', 'source_ids', 'explanation'))):
            for field in fields:
                for replacement in (None, 7, [], '', ' '):
                    changed = copy.deepcopy(sufficient); row = changed[container]
                    row = row[0] if isinstance(row, list) else row; row[field] = replacement
                    assessment_cases.append((changed, False))
                changed = copy.deepcopy(sufficient); row = changed[container]
                row = row[0] if isinstance(row, list) else row; del row[field]; assessment_cases.append((changed, False))
        for coverage, sources, valid in (('supplied', ['user_input'], True), ('delegated', ['user_input'], True),
                ('missing', [], False), ('unknown', ['user_input'], False), ('delegated', [], False)):
            changed = copy.deepcopy(sufficient); changed['decisions'][0].update(coverage=coverage, source_ids=sources)
            assessment_cases.append((changed, valid))
        for container, field, maximum in (('direction', 'requirement', 256), ('decisions', 'decision', 256),
                ('direction', 'justification', 4096), ('decisions', 'explanation', 4096)):
            for length in (maximum, maximum + 1):
                changed = copy.deepcopy(sufficient); row = changed[container]
                (row[0] if isinstance(row, list) else row)[field] = 'x' * length; assessment_cases.append((changed, length == maximum))
        for group in ('consultation.authoring.content', 'prepare.consultation.authoring'):
            current, original, _expected = semantic_examples[group]; native_projections = self._require_fixture_projections(current)[1]
            choices = dict(current.semantic_index.policy.choices)['input_ids'] + dict(current.semantic_index.policy.choices)['historical_user_source_ids']
            self.assertIn('user_input', choices)
            # BEGIN #939 delivered assessment guide assertions
            guide_specs = {
                'status': ('sufficient', 'needs_information', 'analysis_only'),
                'foundations': ('story', 'material', 'procedur'),
                'direction': ('user', 'deliverable', 'direction'),
                'creative_scope': ('user', 'no-invention', 'boundary', 'content', 'transformations'),
                'allowed_creative_actions': ('facts', 'without invent', 'feelings', 'content', 'transformations', 'procedural steps'),
                'protected_constraints': ('constraints', 'creative_scope', 'actions'),
                'decisions': ('supplied', 'delegated', 'missing'),
                'missing_information': ('retrieval', 'source-linking', 'unavailable',
                    'user must explicitly provide or decide now', '[]', 'rationale', 'confirm/apply/commit'),
                'rationale': ('grounds', 'constraints', 'user requests', 'source-linking', 'approval', '[]'),
                'requirement': ('foundation', 'direction', 'boundary'),
                'source_ids': ('offered', 'literal user', 'lead/rejected'),
                'justification': ('requirement', 'interpretation', 'unknowns'),
                'decision': ('choice', 'user', 'delegated'),
                'coverage': ('supplied', 'delegated', 'missing'),
                'explanation': ('decision', 'missing', 'user'),
            }
            import re
            def expand_guide_node(guide_node, guide_scopes=(), guide_refs=()):
                guide_key = (id(guide_node), guide_scopes)
                if guide_key in guide_cache:
                    return guide_cache[guide_key]
                guide_text = guide_node.get('description', '')
                for guide_entries in guide_scopes:
                    guide_table = dict(guide_entries)
                    guide_text = re.sub('|'.join(map(re.escape, guide_table)), lambda match: guide_table[match.group()], guide_text)
                guide_present = 'description' in guide_node
                while '\n[SWA-DESCRIPTIONS ' in guide_text:
                    guide_text, _guide_marker, guide_dictionary = guide_text.rpartition('\n[SWA-DESCRIPTIONS ')
                    guide_header, guide_dictionary = guide_dictionary.split('\n', 2)[2].split('\n', 1)
                    guide_present, guide_count = map(int, guide_header.split())
                    self.assertIn(guide_present, (0, 1))
                    self.assertGreater(guide_count, 0)
                    guide_table = {}
                    for _ in range(guide_count):
                        guide_header, guide_dictionary = guide_dictionary.split(':', 1)
                        guide_token, guide_length = guide_header.rsplit(' ', 1)
                        guide_length = int(guide_length)
                        self.assertGreaterEqual(guide_length, 0)
                        self.assertNotIn(guide_token, guide_table)
                        self.assertTrue(guide_token)
                        self.assertGreaterEqual(len(guide_dictionary), guide_length + 1)
                        guide_table[guide_token], guide_dictionary = guide_dictionary[:guide_length], guide_dictionary[guide_length:]
                        self.assertTrue(guide_dictionary.startswith('\n'))
                        guide_dictionary = guide_dictionary[1:]
                    self.assertEqual(len(guide_table), guide_count)
                    self.assertEqual(guide_dictionary, '')
                    guide_text = re.sub('|'.join(map(re.escape, guide_table)), lambda match: guide_table[match.group()], guide_text)
                    guide_scopes += (tuple(guide_table.items()),)
                guide_result = {key: value for key, value in guide_node.items() if key not in ('$ref', '$defs', 'description')}
                if '$ref' in guide_node:
                    guide_ref = guide_node['$ref']
                    self.assertTrue(guide_ref.startswith('#/'))
                    self.assertNotIn(guide_ref, guide_refs)
                    guide_target = guide_document
                    for guide_part in guide_ref[2:].split('/'):
                        guide_target = guide_target[guide_part.replace('~1', '/').replace('~0', '~')]
                    guide_result = dict(expand_guide_node(guide_target, guide_scopes, guide_refs + (guide_ref,)), **guide_result)
                if guide_present:
                    guide_result['description'] = guide_text
                if 'properties' in guide_node:
                    guide_result['properties'] = {name: expand_guide_node(rule, guide_scopes, guide_refs)
                        for name, rule in guide_node['properties'].items()}
                if 'anyOf' in guide_node:
                    guide_result['anyOf'] = [expand_guide_node(rule, guide_scopes, guide_refs) for rule in guide_node['anyOf']]
                if isinstance(guide_node.get('items'), Mapping):
                    guide_result['items'] = expand_guide_node(guide_node['items'], guide_scopes, guide_refs)
                guide_cache[guide_key] = guide_result
                return guide_result
            for guide_provider, guide_schema, _guide_owner in native_projections:
                guide_document, guide_cache = guide_schema, {}; guide_decoded = expand_guide_node(guide_schema)
                guide_fields = [guide_arm['properties'] for guide_node in detail_nodes(guide_decoded, guide_decoded)
                    if 'authoring_assessment' in guide_node.get('properties', {})
                    for guide_arm in frozen_leaves(guide_decoded, guide_node['properties']['authoring_assessment'])]
                self.assertTrue(guide_fields, guide_provider)
                guide_descriptions = []
                for guide_props in guide_fields:
                    guide_descriptions.extend(guide_props.items())
                    for guide_name in ('foundations', 'direction', 'creative_scope', 'decisions'):
                        guide_container = fixture_schema_node(guide_decoded, guide_props[guide_name])
                        for guide_record in frozen_leaves(guide_decoded, guide_container.get('items', guide_container)):
                            guide_descriptions.extend(guide_record.get('properties', {}).items())
                guide_seen = set()
                for guide_name, guide_rule in guide_descriptions:
                    if guide_name == 'unique_source_ids': guide_name = 'source_ids'
                    if guide_name not in guide_specs: continue
                    guide_variants = tuple(frozen_leaves(guide_decoded, guide_rule)); self.assertTrue(guide_variants, guide_name)
                    for guide_resolved in guide_variants:
                        guide_text = guide_rule.get('description', guide_resolved.get('description', '')).casefold()
                        guide_tokens = guide_specs[guide_name]
                        if guide_name == 'status': guide_tokens += ('actually offered', 'not only')
                        if guide_name == 'coverage':
                            guide_tokens = {'supplied': ('decision', 'cited', 'inputs'),
                                'delegated': ('literal user', 'bounded')}.get(guide_resolved.get('enum', [None])[0], guide_tokens)
                        self.assertTrue(all(token in guide_text for token in guide_tokens), (guide_provider, guide_name, guide_text))
                    guide_seen.add(guide_name)
                self.assertEqual(guide_seen, set(guide_specs), guide_provider)
                input_guide = add_contract_guidance({'authoring_assessment': copy.deepcopy(sufficient)}, guide_schema)['contract_guidance']
                guide_seen = set()
                for guide_path, guide_value in input_guide['input_fields'].items():
                    guide_name = guide_path.rsplit('.', 1)[-1]
                    if guide_name not in guide_specs: continue
                    guide_marker = guide_value.partition(' ')[0]
                    guide_text = next((rule.partition(': ')[2] + guide_value[len(guide_marker):]
                        for rule in input_guide['response_rules'] if rule.startswith('Input meaning ' + guide_marker + ': ')), guide_value).casefold()
                    self.assertTrue(all(token in guide_text for token in guide_specs[guide_name]), (guide_provider, guide_path, guide_text))
                    guide_seen.add(guide_name)
                self.assertEqual(guide_seen, set(guide_specs), guide_provider)
                for guide_parent in ('foundations[*]', 'direction', 'creative_scope'):
                    self.assertTrue(all('$.authoring_assessment.' + guide_parent + '.' + name in input_guide['input_fields']
                        for name in ('requirement', 'source_ids', 'justification')), (guide_provider, guide_parent))
                self.assertTrue(all('$.authoring_assessment.decisions[*].' + name in input_guide['input_fields']
                    for name in ('decision', 'coverage', 'source_ids', 'explanation')), guide_provider)
            # END #939 delivered assessment guide assertions
            generic_assessment_rules = SchemaRules.declare(admission.assessment_schema(choices))
            for value, valid in assessment_cases:
                packet = copy.deepcopy(original); details = packet['agent_action']['task_result']['response_details']
                details['authoring_assessment'] = lead_fixture_assessment(value, source_choices=choices, array_sources=True)
                wire_valid = valid and (group != 'prepare.consultation.authoring' or (
                    value.get('status') == 'sufficient' and value.get('creative_scope') is not None and bool(value.get('allowed_creative_actions'))))
                self.assertEqual(not bool(generic_assessment_rules.findings(value)), valid, value)
                self.assertEqual(not bool(current.rule_graph.findings(packet)), wire_valid, (group, value))
                for vendor, _schema, owner in native_projections:
                    self.assertEqual(not bool(owner.findings(packet)), wire_valid, (group, vendor, value))
                if wire_valid:
                    decoded = current.decode_response(json.dumps(packet)); self.assertTrue(decoded.belongs_to(current))
                    self.assertEqual(json.loads(decoded.answer_json)['authoring_assessment'], value)
                else:
                    with self.assertRaises(ValueError): current.decode_response(json.dumps(packet))
                if valid:
                    self.assertEqual(admission.assessment_to_dict(admission.assessment_from_dict(value)), value)
                else:
                    with self.assertRaises(ValueError): admission.assessment_from_dict(value)
            utf8 = copy.deepcopy(sufficient); utf8['direction']['requirement'] = '한' * 86
            packet = copy.deepcopy(original); packet['agent_action']['task_result']['response_details']['authoring_assessment'] = lead_fixture_assessment(utf8, source_choices=choices, array_sources=True)
            self.assertFalse(current.rule_graph.findings(packet))
            for _vendor, _schema, owner in native_projections: self.assertFalse(owner.findings(packet))
            with self.assertRaises(ValueError): admission.assessment_from_dict(utf8)
            with self.assertRaises(ValueError): current.decode_response(json.dumps(packet))
            foreign = copy.deepcopy(original); details = foreign['agent_action']['task_result']['response_details']
            details['authoring_assessment'] = lead_fixture_assessment(sufficient, source_choices=choices, array_sources=True)
            details['authoring_assessment']['direction']['unique_source_ids'] = ['unoffered_source']
            self.assertTrue(current.rule_graph.findings(foreign))
            for _vendor, _schema, owner in native_projections: self.assertTrue(owner.findings(foreign))
            with self.assertRaises(ValueError): current.decode_response(json.dumps(foreign))
            for missing in (False, True):
                packet = copy.deepcopy(original); details = packet['agent_action']['task_result']['response_details']
                if missing: del details['authoring_assessment']
                else: details['authoring_assessment'] = None
                self.assertTrue(current.rule_graph.findings(packet))
                for _vendor, _schema, owner in native_projections: self.assertTrue(owner.findings(packet))
                with self.assertRaises(LeadContractRejection) as rejected: current.decode_response(json.dumps(packet))
                require_current_correction(current, rejected.exception, packet['agent_action']['schema_id'], packet['agent_action']['task_result']['schema_id'])
            if group in ('consultation.authoring.content', 'prepare.consultation.authoring'):
                for paths in ('missing', None, []):
                    packet = copy.deepcopy(original); scope = packet['agent_action']['task_result']['response_details']['task_scope']
                    if paths == 'missing': del scope['paths']
                    else: scope['paths'] = paths
                    self.assertTrue(current.rule_graph.findings(packet))
                    for _vendor, _schema, owner in native_projections: self.assertTrue(owner.findings(packet))
                    with self.assertRaises(ValueError): current.decode_response(json.dumps(packet))
        self.assertEqual(typed_groups, expected_groups)
        self.assertEqual(logical_optional_fields, {"document_change_request_update", "document_change_request_id"})
        # 설계의 16 JSON 중 1~5는 위 전체 schema/선택/업무 frame과 B1 full 입력으로 검증한다.
        # 6~9, 11~14는 실제 준비된 동일 그룹 binding을 재사용하며 자연어 분류기를 만들지 않는다.
        for label, group, native_type in (
                ("원문 평가와 개선 의견", "consultation.review_only", "specialist_consultation_proposal"),
                ("개정 작업 안의 검토", "consultation.authoring.review", "specialist_consultation_proposal"),
                ("변경안 준비 추천", "prepare.artifact", "proposal_drafting_recommendation"),
                ("직접 변경 제안", "artifact.changes", "artifact_change_proposal"),
                ("위임된 전환과 조연 이름", "consultation.authoring.content", "specialist_consultation_proposal"),
                ("사용자가 정할 화자 미정", "question.authoring", "clarification_question"),
                ("실제 완료된 개요 READ", "answer.observed_facts", "answer"),
                ("전체 핵심문서 준비도", "readiness.core_documents", "core_document_readiness_assessment")):
            current, complete, expected = semantic_examples[group]
            native_types = {member.rule_graph.literal_at(("response_type",))
                for member in current.semantic_index.contracts if type(member.owner) is not SchemaGroupControlOwner}
            self.assertEqual(native_types, {native_type}, label)
            selector = next(context[0] for context in group_contexts.values() if context[2].get(group) is current)
            raw = group_control_packet(selector, group)
            raw["agent_action"]["task_result"]["selection_reason"] = label + "에 해당하는 현재 계약을 선택합니다."
            record = selector.record_group_control(selector.decode_value(raw))
            self.assertEqual((record.group_id, record.catalog.catalog_id), (group, selector.group_stage.catalog.catalog_id))
            self.assertIs(selector.group_workflow.accept(record, remaining_calls=1).phase, LeadGroupPhase.GENERATE)
        # 예시 10의 operation 조각은 현재 정확한 IDs가 있어도 필수 전체 scope를 대신하지 못한다.
        artifact_binding, complete, _expected = semantic_examples["artifact.changes"]
        partial = copy.deepcopy(complete)
        del partial["agent_action"]["task_result"]["response_details"]["task_scope"]
        self.assertTrue(artifact_binding.rule_graph.findings(partial))
        self.assertRaises(ValueError, artifact_binding.decode_response, json.dumps(partial))
        # 예시 15는 같은 catalog에서 둘 다 유효하며 단일 정답으로 축소하지 않는다.
        alternatives = {"prepare.consultation.authoring", "consultation.authoring.review"}
        shared = [context for context in group_contexts.values() if alternatives <= set(context[0].group_stage.catalog.group_ids)]
        self.assertTrue(shared)
        selector, _members, generations = shared[0]
        for group in sorted(alternatives):
            record = selector.record_group_control(selector.decode_value(group_control_packet(selector, group)))
            self.assertEqual(record.group_id, group)
        # 예시 16은 이미 선택한 생성 계약에서 다른 그룹의 직접 재선택이다.
        current = next(context[2]["prepare.consultation.authoring"] for context in shared if "prepare.consultation.authoring" in context[2])
        record = current.record_group_control(current.decode_value(group_control_packet(current, "consultation.authoring.review")))
        original = current.group_workflow.active_selection
        reselected = current.group_workflow.accept(record, remaining_calls=1)
        self.assertEqual(tuple(item.group_id for item in reselected.history), (original.group_id, "consultation.authoring.review"))
        self.assertIs(reselected.history[0], original)
        self.assertIs(reselected.phase, LeadGroupPhase.GENERATE)

        # Native preliminary intent selects inspection only; host snapshots supply all identity.
        from story_writing_agents import review_contracts as review
        preliminary_offers = replace(call.contract.offers, completed_read_facts=(unit_writing,), delivery_read_facts=())
        provided = factory.constraints.preliminary_targets
        self.assertEqual(tuple(item.input_id for item in provided if item.availability is review.ReviewTargetAvailability.SUPPLIED), ('user_input',))
        current_reads = (preliminary_offers.completed_read_facts + preliminary_offers.delivery_read_facts)
        read_facts = tuple({item.evidence_id: item for item in current_reads}.values())
        self.assertTrue(read_facts)
        target_records = [{
            'input_id': item.input_id, 'kind': item.kind.value, 'target_id': item.target_id,
            'revision': item.revision, 'content_digest': item.content_digest,
            'source_digest': item.source_digest, 'boundary_digest': item.boundary_digest,
            'whole_source': item.whole_source, 'boundary_kind': item.boundary_kind,
            'boundary_start': item.boundary_start, 'boundary_end': item.boundary_end,
            'availability': item.availability.value, 'source_status': item.source_status,
            'source_manifest_digest': item.source_manifest_digest,
        } for item in provided if item.availability is not review.ReviewTargetAvailability.UNREAD] + [{
            'input_id': item.evidence_id,
            'kind': 'writing_artifact' if item.source_kind is ContextSourceKind.WRITING_ARTIFACT
                    else 'read_source',
            'target_id': item.artifact_locator or item.source_id, 'revision': item.revision,
            'content_digest': item.boundary_digest, 'source_digest': item.source_digest,
            'boundary_digest': item.boundary_digest, 'whole_source': item.whole_source,
            'boundary_kind': item.boundary_kind, 'boundary_start': item.boundary_start,
            'boundary_end': item.boundary_end,
            'availability': 'completed_read', 'source_status': None, 'source_manifest_digest': None,
        } for item in read_facts]
        target_ids = tuple(item['input_id'] for item in target_records)
        excluded_id = read_facts[-1].evidence_id
        preliminary_facts = replace(declared, scope=profile_scope, preliminary_targets=provided)
        preliminary_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=preliminary_facts)
        preliminary_bound = current_group(replace(factory, rule_seed=preliminary_seed, constraints=preliminary_facts), preliminary_offers, "answer.observed_facts")
        preliminary_roots = set()
        for candidate_member in preliminary_bound.semantic_index.contracts:
            if type(candidate_member.owner) is not LeadResultContractOwner: continue
            graph = candidate_member.rule_graph.schema_value()
            details = fixture_schema_node(graph, graph['properties']['response_details'])
            details = fixture_schema_node(graph, details.get('anyOf', (details,))[0])
            if 'preliminary_review' in details['properties']: preliminary_roots.add( candidate_member.owner.variant.logical_root)
        self.assertEqual(len(preliminary_roots), 1)
        preliminary_root, = preliminary_roots
        offered_targets = tuple(map(json.loads, dict(preliminary_bound.semantic_index.policy.choices)["preliminary_targets"]))
        effective_targets = tuple(review.review_target_from_dict(item) for item in offered_targets)
        native_target_ids = tuple(item["input_id"] for item in offered_targets)
        unread_ids = {item["input_id"] for item in offered_targets if item["availability"] == review.ReviewTargetAvailability.UNREAD.value}
        intent = {
            'stage': 'lead_preliminary_review',
            'inspection': {identity: 'excluded' if identity == excluded_id or identity in unread_ids else 'inspected'
                           for identity in native_target_ids},
            'findings': [{'message': 'The supplied premise discloses a motive.',
                          'evidence_input_ids': ['user_input']}],
            'conflicts': [], 'missing_information': ['The excluded source was not inspected.'],
            'further_review_required': True, 'next_action': 'request_information',
        }
        preliminary_choices = tuple(item["input_id"] for item in offered_targets if item["availability"] != review.ReviewTargetAvailability.UNREAD.value)
        def preliminary_frame(record):
            record = copy.deepcopy(record)
            for finding in record["findings"] + record["conflicts"]:
                finding["evidence_input_ids"] = finite_fixture_selection( preliminary_choices, finding["evidence_input_ids"])
            return json.loads(lead_fixture_response(SimpleNamespace(contract=preliminary_bound), {
                'response_type': 'answer',
                'response_text': 'This is a bounded preliminary finding.',
                'response_details': {'task_scope': lead_fixture_scope_record(profile_record,
                    fixed_targets=True, fixed_dependencies=True), 'preliminary_review': record}},
                family=0, logical_root=preliminary_root))
        native_preliminary = preliminary_frame(intent)
        self.assertEqual(preliminary_bound.rule_graph.findings(native_preliminary), ())
        expected_bound_preliminary = {
            'message': 'This is a bounded preliminary finding.',
            'authoring_scope': expected_profile_scope,
            'preliminary_review': {
                'task_id': host_task['task_id'], 'task_revision': 1, 'targets': target_records,
                'inspected_input_ids': [identity for identity in target_ids
                                        if identity != excluded_id],
                'excluded_input_ids': [excluded_id], 'findings': intent['findings'],
                'conflicts': [], 'missing_information': intent['missing_information'],
                'further_review_required': True, 'next_action': 'request_information',
                'stage': 'lead_preliminary_review',
            },
        }
        expected_preliminary = {**expected_bound_preliminary, 'preliminary_review': copy.deepcopy(intent)}
        decoded_preliminary = preliminary_bound.decode_response(json.dumps(native_preliminary))
        self.assertEqual(json.loads(decoded_preliminary.answer_json), expected_preliminary)
        typed_preliminary = review.preliminary_review_from_dict( expected_bound_preliminary['preliminary_review'])
        self.assertEqual(review.bind_preliminary_intent(json.loads(decoded_preliminary.answer_json)['preliminary_review'],
            effective_targets, profile_scope.task_id, profile_scope.task_revision, target_paths=profile_scope.target_paths), typed_preliminary)
        self.assertFalse(typed_preliminary.whole_target_coverage)
        self.assertEqual(typed_preliminary.task_id, profile_scope.task_id)
        # Ordinary undeclared record properties may be omitted; an offered-ID map may not.
        extended = copy.deepcopy(native_preliminary)
        extended['agent_action']['task_result']['response_details']['ordinary_extension'] = True
        extended_result = preliminary_bound.decode_response(json.dumps(extended))
        self.assertEqual(json.loads(extended_result.answer_json), expected_preliminary)
        for map_change in ('fabricated', 'missing', 'invalid_status'):
            bad = copy.deepcopy(native_preliminary)
            inspection = bad['agent_action']['task_result']['response_details'][ 'preliminary_review']['inspection']
            if map_change == 'fabricated':
                inspection['unoffered_input'] = 'inspected'
            elif map_change == 'missing':
                del inspection['user_input']
            else:
                inspection['user_input'] = 'unknown'
            self.assertTrue(preliminary_bound.rule_graph.findings(bad))
            with self.assertRaises(LeadContractRejection): preliminary_bound.decode_response(json.dumps(bad))
        for invalid_intent in (
            {**intent, 'findings': [{'message': 'Excluded evidence cannot support a finding.',
                                   'evidence_input_ids': [excluded_id]}]},
            {**intent, 'conflicts': [{'message': 'A conflict requires two inspected sources.',
                                    'evidence_input_ids': ['user_input']}]},
        ):
            with self.assertRaises(LeadContractRejection): preliminary_bound.decode_response(json.dumps(preliminary_frame(invalid_intent)))

        # A focused review changes participants, while the declared semantic domains remain intact.
        staged_record = {**profile_record, 'intent': 'review_only',
            'domains': ['plot_structure', 'character_world', 'tone_execution'],
            'contributions': [{'domain': domain, 'role': 'constraint_assessor'}
                              for domain in ('plot_structure', 'character_world',
                                             'tone_execution')]}
        staged_scope = authoring_scope_from_dict(staged_record)
        staged_facts = replace(declared, scope=staged_scope)
        staged_seed = response_rules.lead_front_result_contract( orchestrator_module.LeadProposalRelation.NEW_STEP, ('user_input',), constraints=staged_facts)
        staged_bound = current_group(replace(factory, rule_seed=staged_seed, constraints=staged_facts), call.contract.offers, "consultation.review_only")
        stage_roots = set()
        for candidate_member in staged_bound.semantic_index.contracts:
            if type(candidate_member.owner) is not LeadResultContractOwner: continue
            graph = candidate_member.rule_graph.schema_value()
            details = fixture_schema_node(graph, graph['properties']['response_details'])
            details = fixture_schema_node(graph, details.get('anyOf', (details,))[0])
            proposal_rule = details['properties'].get('specialist_consultation_proposal')
            if proposal_rule is None: continue
            proposal_rule = fixture_schema_node(graph, proposal_rule)
            proposal_rule = fixture_schema_node(graph, proposal_rule.get('anyOf', (proposal_rule,))[0])
            plan_rule = proposal_rule['properties'].get('stage_plan')
            if plan_rule is None: continue
            plan_rule = fixture_schema_node(graph, plan_rule)
            work_rule = fixture_schema_node(graph, plan_rule['properties']['work_kind'])
            if 'deep_review' in work_rule['enum']: stage_roots.add( candidate_member.owner.variant.logical_root)
        self.assertEqual(len(stage_roots), 1)
        stage_root, = stage_roots
        stage_plan = {
            'stage': 'specialist_work', 'work_kind': 'deep_review',
            'focus_domains': ['character_world'], 'specialist_ids': [CHARACTER_CUSTODIAN],
            'questions': [{'question_id': 'motive',
                'question': 'Explain the supplied motive conflict and its consequences.',
                'source_input_ids': ['user_input'], 'required_condition_ids': ['user_input']}],
            'required_condition_ids': ['user_input'],
            'agreed_direction': 'Preserve the supplied premise.',
            'unresolved_questions': ['Which conflicting motive does the USER prefer?'],
            'expected_result': 'Character-focused judgment, without drafting or final approval.',
        }
        stage_choices = dict(staged_bound.semantic_index.policy.choices)
        stage_selections = {"focus_domains": tuple(stage_plan["focus_domains"]),
            "specialist_ids": tuple(stage_plan["specialist_ids"]),
            "source_input_ids": stage_choices["allocation_input_ids"],
            "required_condition_ids": stage_choices["required_input_ids"]}
        native_stage_plan = {key: finite_fixture_selection(stage_selections[key], value)
            if key in stage_selections else value for key, value in stage_plan.items()
            if key != 'questions'}
        native_stage_plan['questions'] = [{key: finite_fixture_selection(stage_selections[key], value)
            if key in stage_selections else value for key, value in question.items()} for question in stage_plan['questions']]
        stage_choices = dict(staged_bound.semantic_index.policy.choices)
        stage_inputs = stage_choices['allocation_input_ids']
        allocation = lead_fixture_assignments([{
            'agent_id': CHARACTER_CUSTODIAN,
            'task_instructions': 'Assess the disclosed motive conflict.',
            'assignment_type': 'review_content', 'input_source_ids': list(stage_inputs),
            'review_basis': {'candidate_input_ids': ['user_input'],
                             'criteria': 'Preserve the supplied motive; explain unresolved conflict.'},
        }], input_choices=stage_inputs, review_choices=stage_choices['review_candidate_ids'],
            anchors={CHARACTER_CUSTODIAN: 'user_input'},
            recipients={})
        allocation.update({'shared_premises': [], 'stage_plan': native_stage_plan})
        staged_packet = json.loads(lead_fixture_response(SimpleNamespace(contract=staged_bound), {
            'response_type': 'specialist_consultation_proposal',
            'response_text': 'Review the motive before deciding whether to change the story.',
            'response_details': {'task_scope': lead_fixture_scope_record(staged_record,
                fixed_targets=True, fixed_dependencies=True),
                'specialist_consultation_proposal': allocation}}, family=0, logical_root=stage_root))
        self.assertEqual(staged_bound.rule_graph.findings(staged_packet), ())
        staged_decoded = staged_bound.decode_response(json.dumps(staged_packet))
        staged_value = json.loads(staged_decoded.answer_json)
        self.assertIn((staged_scope.task_id, staged_scope.task_revision), staged_bound.semantic_index.policy.task_revisions)
        self.assertEqual(staged_value['authoring_scope']['domains'], staged_record['domains'])
        self.assertEqual(staged_value['proposal']['stage_plan'], stage_plan)
        self.assertEqual([row['agent_id'] for row in staged_value['proposal']['assignments']], [CHARACTER_CUSTODIAN])
        for field, value in (('task_id', 'foreign_task'), ('task_revision', 2),
                             ('stage', 'final_candidate_review')):
            invalid = copy.deepcopy(staged_packet)
            invalid['agent_action']['task_result']['response_details'][ 'specialist_consultation_proposal']['stage_plan'][field] = value
            self.assertTrue(staged_bound.rule_graph.findings(invalid))
            with self.assertRaises(ValueError): staged_bound.rule_graph.require(invalid)
            if field == 'stage':
                with self.assertRaises(LeadContractRejection): staged_bound.decode_response(json.dumps(invalid))
            else:
                self.assertEqual(json.loads(staged_bound.decode_response(json.dumps(invalid)).answer_json) ['proposal']['stage_plan'], stage_plan)
        invalid = copy.deepcopy(staged_packet)
        question = invalid['agent_action']['task_result']['response_details'][ 'specialist_consultation_proposal']['stage_plan']['questions'][0]
        question['task_id'] = 'foreign_task'
        self.assertTrue(staged_bound.rule_graph.findings(invalid))
        with self.assertRaises(ValueError): staged_bound.rule_graph.require(invalid)
        self.assertEqual(json.loads(staged_bound.decode_response(json.dumps(invalid)).answer_json) ['proposal']['stage_plan'], stage_plan)
