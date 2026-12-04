"""Independent wire-v11 writers for existing typed-domain provider scenarios."""
from __future__ import annotations
import copy
from collections.abc import Mapping
import json
from dataclasses import dataclass, field, replace
from story_writing_agents.lead_provider_contracts import LeadResultContractOwner
from story_writing_agents.lead_schema_groups import LeadGroupRequestBasis, SchemaGroupControlOwner
from story_writing_agents.agent_context.contracts import bound_call as ctx_bound_call




@dataclass(frozen=True)
class FixedBusinessFactory(ctx_bound_call.BoundCallFactory):
    """Fixed current business-owner unit fixture; no SELECT state is claimed."""
    original: ctx_bound_call.BoundCallFactory
    business_group: str
    _identity: tuple = field(init=False, repr=False, compare=False)
    def __post_init__(self):
        if (not isinstance(self.original, ctx_bound_call.BoundCallFactory) or self.original.schema_group_protocol is not True
                or self.business_group not in ('answer.workflow', 'consultation.authoring.content', 'prepare.artifact')):
            raise ValueError('fixed-business unit fixture requires the current declared business group')
        self.original.require_declaration()
        object.__setattr__(self, '_identity', (self.original, self.business_group))
    @property
    def contract_id(self):
        return self.original.contract_id
    @property
    def constraints(self):
        return self.original.constraints
    @property
    def rule_seed(self):
        return self.original.rule_seed
    def require_declaration(self):
        if self.original is not self._identity[0] or self.business_group != self._identity[1]:
            raise ValueError('fixed-business unit fixture declaration changed')
        self.original.require_declaration()
    def declare_result_owners(self, offers):
        self.require_declaration()
        stage = self.original.declare_schema_groups(offers,
            LeadGroupRequestBasis('fixed-business-unit', 'fixed-business-result', 'fixed-business-scope'))
        if stage is None:
            raise ValueError('fixed-business unit fixture requires the current frozen group compiler')
        policy = stage.result_policy(self.business_group)
        owners = tuple(owner for owner in policy.owner_declarations if type(owner) is LeadResultContractOwner)
        if (not owners or any(owner.variant.group_id != self.business_group for owner in owners)
                or any(type(owner) not in (LeadResultContractOwner, SchemaGroupControlOwner)
                       for owner in policy.owner_declarations)):
            raise ValueError('fixed-business unit fixture must retain exactly the original business owners')
        return replace(policy, owner_declarations=owners)


_FIELDS = {'message': 'response_text', 'authoring_scope': 'writing_task_scope',
    'activity': 'activity_type', 'intent': 'writing_intent', 'domains': 'specialist_domains',
    'target_paths': 'target_artifact_paths', 'proposal': 'specialist_consultation_proposal',
    'artifact_intent': 'artifact_change_proposal', 'next_intent': 'follow_up_consultation',
    'instruction': 'task_instructions', 'input_ids': 'input_source_ids', 'mode': 'assignment_type',
    'purpose': 'consultation_purpose', 'assessment': 'assignment_status',
    'decision': 'review_outcome', 'operations': 'artifact_changes',
    'suggested_path': 'proposed_artifact_path',
    'suggested_destination': 'proposed_destination_path', 'new_text': 'new_content_text',
    'replacement_text': 'replacement_content_text',
    'recommended_action': 'proposal_drafting_request',
    'objective_intent': 'document_change_request_update',
    'objective_id': 'document_change_request_id', 'next_step': 'requested_workflow_step'}


_VALUES = {
    "activity": {"workflow": "workflow_guidance", "draft": "draft_writing", "revise": "revise_writing", "review": "review_writing"},
    "mode": {"draft": "draft_content", "review": "review_content", "constraint_assessment": "assess_constraints", "premise_analysis": "analyze_premise"},
    "assessment": {"drafted": "draft_completed", "supports": "supports_proposal", "concern": "concerns_found", "conflict": "conflicts_found", "constraints_assessed": "constraints_assessed"},
    "decision": {"propose": "ready_for_apply_confirmation", "revise": "revision_required", "reject": "rejected"},
    "next_step": {"clarify": "ask_clarification", "consult": "consult_specialists", "prepare": "draft_document_change_proposal"},
}


_CHANGE = {"create": "create_artifact", "patch": "patch_artifact_text", "replace": "replace_artifact_text", "rename": "rename_artifact", "delete": "delete_artifact"}


_DRAFTING = {"prepare_artifact": "draft_document_change_proposal", "prepare_consultation": "draft_specialist_consultation_proposal"}


_UPDATES = {"start": "start_request", "continue": "continue_request", "cancel": "cancel_request"}


_LEAD_TYPES = {"answer": "answer", "question": "clarification_question", "critique": "critique", "recommendation": "proposal_drafting_recommendation"}


_FAMILIES = {'lead-response-v7': 'lead', 'lead-response-v6': 'lead',
    'specialist-assignment-response-v4': 'specialist_assignment_result',
    'specialist-assignment-response-v3': 'specialist_assignment_result',
    'consultation-summary-v4': 'consultation_summary',
             'consultation-synchronization-summary-v1': 'consultation_summary',
             'artifact-review-summary-v4': 'artifact_review_summary',
             'artifact-review-summary-v5': 'artifact_review_summary', 'lead-response-v8': 'lead',
    'lead-response-v9': 'lead', 'specialist-assignment-response-v5': 'specialist_assignment_result',
    'premise-analysis-response-v1': 'premise_analysis_result',
    'premise-decision-summary-v1': 'premise_decision_summary'}


def result(value, contract_id, *, native_types=None):
    """Write independently specified wire names from a domain scenario result."""
    family = "lead" if native_types is not None else _FAMILIES.get(contract_id)
    if family is None or not isinstance(value, dict):
        return copy.deepcopy(value)

    def project(item, shape=""):
        if isinstance(item, list):
            return [project(child, shape) for child in item]
        if not isinstance(item, dict):
            return item
        output = {}
        for key, child in item.items():
            if shape in {"authoring_scope", "stage_plan", "questions", "preliminary_review"} and key in {"task", "task_reference", "task_id", "task_revision"}:
                continue
            name = _FIELDS.get(key, key)
            if native_types is not None and key != name and name in item:
                output[key] = copy.deepcopy(child)
                continue
            if key == "kind" and not shape and native_types is not None:
                if "response_type" not in item:
                    name = "response_type"
                    if isinstance(child, str):
                        child = native_types.get(child, child)
            if key == "kind" and shape == "operations":
                name, child = "change_type", _CHANGE.get(child, child)
            elif key == "kind" and shape == "recommended_action":
                name, child = "action_type", _DRAFTING.get(child, child)
            elif key == "action" and shape == "objective_intent":
                name, child = "update_type", _UPDATES.get(child, child)
            elif isinstance(child, str):
                child = _VALUES.get(key, {}).get(child, child)
            output[name] = copy.deepcopy(child) if key == "authoring_assessment" else project(child, key)
        return output

    output = project(value)
    if native_types is not None:
        return output
    if family == "lead":
        kind = output.pop("kind", "answer")
        response_type = ("artifact_change_proposal" if "artifact_change_proposal" in output else "specialist_consultation_proposal") if kind == "proposal" else _LEAD_TYPES.get(kind, kind)
    else:
        response_type = family
    return {"response_type": response_type, **output}


def answer(value, contract_id):
    return json.dumps({"agent_action": {"action_type": "submit_result", "task_result": result(value, contract_id)}}, ensure_ascii=False, separators=(",", ":"))


def contract_id(payload):
    return payload["response_contract"]["result_contract_id"]


def scenario_input(value):
    """View runtime fields as domain scenario names; string content stays literal."""
    reverse = {new: old for old, new in _FIELDS.items()}
    reverse.update({"workflow_type": "workflow", "user_request_text": "command", "available_writing_tasks": "authoring_tasks", "available_input_sources": "input_aliases", "document_change_requests": "artifact_objectives", "confirmed_proposal_drafting_context": "structured_recommendation_execution", "input_source_id": "input_id", "confirmed_proposal_drafting_constraints": "preparation", "current_writing_task_scope": "current_scope", "current_writing_scope": "current_scope", "input_source_type": "kind", "decision_type": "kind"})
    def visit(item, shape=""):
        if isinstance(item, list):
            return [visit(child, shape) for child in item]
        if not isinstance(item, dict):
            return item
        output = {}
        for key, child in item.items():
            name = reverse.get(key, key)
            if shape in {"input_aliases", "inputs", "selected_inputs"}:
                name = {"content_text": "text", "source_locator": "locator"}.get(key, name)
            if shape in {"assignment", "assignments"} and key == "assignment_round_number":
                name = "round"
            if key == "input_source_type":
                child = {"story_document": "writing_artifact", "agent_work_history": "agent_state"}.get(child, child)
            if key == "task_reference" and isinstance(child, dict):
                output.update(child)
                continue
            if isinstance(child, str):
                child = {new: old for old, new in _VALUES.get(name, {}).items()}.get(child, child)
                if name == "workflow":
                    child = {"lead_user_turn": "lead_front_channel", "specialist_task": "specialist_assignment", "consultation_summary": "lead_synthesis", "specialist_consultation": "lead_specialist_consultation", "specialist_advice": "specialist_advisory", "artifact_change_review": "artifact_mutation"}.get(child, child)
            output[name] = visit(child, name)
        return output
    return visit(value)


def response(text, result_contract):
    """Serialize a fake's domain action; malformed JSON and unknown fields survive."""
    def unique_pairs(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate JSON property")
        return value
    try:
        body = json.loads(text, object_pairs_hook=unique_pairs)
    except (TypeError, ValueError):
        return text
    if not isinstance(body, dict):
        return text
    action = body.pop("action", body.get("agent_action"))
    if not isinstance(action, dict):
        return text
    action.pop("used_handles", None)
    action_type = action.pop("kind", action.get("action_type"))
    action["action_type"] = {"search": "search_context", "read": "read_context", "answer": "submit_result"}.get(action_type, action_type)
    for old, new in (("result", "task_result"), ("handles", "read_handles"), ("path_prefix", "artifact_directory_prefix")):
        if old in action:
            action[new] = action.pop(old)
    for query in action.get("queries", []) if isinstance(action.get("queries", []), list) else []:
        if isinstance(query, dict):
            if "text" in query:
                query["search_text"] = query.pop("text")
            if "path_prefix" in query:
                query["artifact_directory_prefix"] = query.pop("path_prefix")
            if "source_kinds" in query:
                query["source_types"] = [{"writing_artifact": "story_document", "conversation": "conversation_history", "active_debate": "current_consensus_run", "own_agent_state": "agent_work_history"}.get(kind, kind) for kind in query.pop("source_kinds")]
    value = action.get("task_result")
    if action["action_type"] == "submit_result" and isinstance(value, dict) and "response_type" not in value:
        action["task_result"] = result(value, result_contract)
    body["agent_action"] = action
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def indexed_response(action, *, outer_schema_id, inner_schema_id, contract=None):
    """Write explicit fixture bindings without choosing or repairing action values."""
    value = copy.deepcopy(action)
    if "schema_id" in value:
        raise ValueError("Supply the outer ID through its explicit fixture binding")
    value["schema_id"] = outer_schema_id
    if inner_schema_id is not None and type(value.get("task_result")) is dict:
        if "schema_id" in value["task_result"]:
            raise ValueError("Supply the inner ID through its explicit fixture binding")
        if contract is not None:
            owner = next(row for row in contract.semantic_index.contracts if row.schema_id == inner_schema_id)
            value["task_result"] = fixture_variant_value(owner.rule_graph.schema_value(), value["task_result"])
        value["task_result"]["schema_id"] = inner_schema_id
    return json.dumps({"agent_action": value}, ensure_ascii=False, separators=(",", ":"))


def direct_response(text, payload):
    """Encode deterministic direct-call domain scenarios without runtime helpers."""
    def unique_pairs(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate JSON property")
        return value
    try:
        value = json.loads(text, object_pairs_hook=unique_pairs)
    except (TypeError, ValueError):
        return text
    if not isinstance(value, dict):
        return text
    if not isinstance(value, dict) or "response_type" in value or "agent_action" in value:
        return text
    phase = payload.get("consensus_phase")
    if payload.get("request_type") == "answer_with_conversation_history" and isinstance(value.get("action"), dict):
        action = value["action"].copy()
        kind = action.pop("kind", None)
        action["action_type"] = {"search_conversations": "search_conversation_history", "read_history": "read_conversation_history", "answer": "submit_result"}.get(kind, kind)
        for old, new in (("query", "search_query"), ("start_sequence", "start_sequence_number"), ("end_sequence", "end_sequence_number")):
            if old in action:
                action[new] = action.pop(old)
        if kind == "answer":
            action = {"action_type": "submit_result", "task_result": {"response_type": "conversation_answer", "response_text": action.pop("message", None), **{key: item for key, item in action.items() if key != "action_type"}}}
        value = {"agent_action": action, **{key: item for key, item in value.items() if key != "action"}}
    elif "response_contract" in payload:
        return text
    elif phase is not None or "conversation_id" in payload:
        value = value.copy()
        value["response_type"] = {"draft_candidate": "candidate_draft", "review_candidate": "candidate_review", "revise_candidate": "candidate_revision", "synthesize_reviews": "consensus_next_step", "confirm_reviewed_proposal": "reviewed_proposal_confirmation"}.get(phase, "conversation_reply")
        if "message" in value:
            value["response_text"] = value.pop("message")
        if "verdict" in value:
            verdict = value.pop("verdict")
            value["candidate_review_status"] = {"approve": "no_conflicts_found", "conflict": "conflicts_found"}.get(verdict, verdict)
        if "next" in value:
            next_step = value.pop("next")
            value["next_consensus_step"] = {"repair": "revise_candidate", "finalization": "finalize_reviewed_proposal", "review_completion": "complete_review", "deadlock": "report_deadlock"}.get(next_step, next_step)
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def assert_guidance(test, payload, schema):
    """Check independently observable guidance, not the runtime's catalog helper."""
    test.assertEqual(payload["protocol_version"], "agent-provider-wire-v11")
    guide = payload["contract_guidance"]
    test.assertEqual(set(guide), {"input_fields", "response_rules"})
    for name in payload:
        if name != "contract_guidance":
            test.assertTrue(guide["input_fields"]["$." + name].strip())
    test.assertIn("schema", " ".join(guide["response_rules"]).lower())
    assert_schema_descriptions(test, schema)


def assert_schema_descriptions(test, schema):
    """Inspect schema positions independently; property names are caller data."""
    def visit(node, required=False, refs=()):
        if not isinstance(node, Mapping):
            return
        if "$ref" in node:
            reference = node["$ref"]
            test.assertIsInstance(reference, str)
            test.assertTrue(reference.startswith("#/"))
            test.assertNotIn(reference, refs)
            target = schema
            for part in reference[2:].split("/"):
                test.assertNotRegex(part, r"~(?![01])")
                name = part.replace("~1", "/").replace("~0", "~")
                test.assertIsInstance(target, Mapping)
                test.assertIn(name, target)
                target = target[name]
            test.assertIsInstance(target, Mapping)
            visit(target, required and "description" not in node, (*refs, reference))
            required = required and "description" in node
        if required:
            test.assertIsInstance(node.get("description"), str)
            test.assertTrue(node["description"].strip())
        for keyword in ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas"):
            for child in node.get(keyword, {}).values():
                visit(child, refs=refs)
        for keyword in ("items", "additionalProperties", "contains", "not", "if", "then", "else", "propertyNames"):
            visit(node.get(keyword), refs=refs)
        for keyword in ("anyOf", "allOf", "oneOf", "prefixItems"):
            for child in node.get(keyword, ()):
                visit(child, keyword == "anyOf", refs)
    visit(schema, True)


def capture_sample(call, name=None):
    """Optional synthetic fixture evidence, enabled only for an assigned test run."""
    import os
    from pathlib import Path
    directory = os.environ.get("STORY_WIRE_TEST_CAPTURE_DIR")
    if directory is None:
        return
    payload = call["payload"] if isinstance(call, Mapping) else call.payload
    schema = call["schema"] if isinstance(call, Mapping) else call.schema
    name = name or payload.get("response_contract", {}).get("result_contract_id")
    if name not in {"lead-response-v6", "specialist-assignment-response-v3", "consultation-summary-v4", "artifact-review-summary-v4", "direct-conversation", "lead-response-v7", "specialist-assignment-response-v4"}:
        return
    destination = Path(directory) / (name + ".json")
    try:
        with destination.open("x", encoding="utf-8") as stream:
            json.dump({"payload": payload, "schema": schema}, stream, ensure_ascii=False, default=dict)
    except FileExistsError:
        pass


def direct_story_context(value):
    """Independent expected wire view of typed, public story-session context."""
    if isinstance(value, list):
        return [direct_story_context(item) for item in value]
    if not isinstance(value, dict):
        return value
    names = {"scope": "context_scope", "mode": "context_mode", "kind": "outcome_type" if "debate_id" in value else "message_type", "content": "content_text", "sequence": "sequence_number", "phase": "consensus_phase", "round": "consensus_round_number", "revision": "candidate_revision_id"}
    phases = {"draft": "draft_candidate", "audit": "review_candidate", "synthesize": "synthesize_reviews", "propose_revision": "revise_candidate", "finalize": "confirm_reviewed_proposal"}
    return {names.get(key, key): phases.get(item, item) if key == "phase" else direct_story_context(item) for key, item in value.items()}


def retrieval_observation(frame):
    """Encode known typed observation facts without reading runtime wire helpers."""
    begin, body, end = frame.split("\n", 2)
    value = json.loads(body)
    names = {"kind": "observation_type", "action_index": "retrieval_action_number", "hits": "search_results", "records": "history_records", "details": "readable_fields", "snippet": "snippet_text", "sequence": "sequence_number", "key": "field_key", "text": "field_text"}
    def visit(item, slot=""):
        if isinstance(item, list):
            return [visit(child, slot) for child in item]
        if not isinstance(item, dict):
            return item
        result = {}
        for key, child in item.items():
            name = "record_type" if key == "kind" and slot == "records" else names.get(key, key)
            if key == "kind" and not slot:
                child = {"search_conversations": "conversation_search_results", "read_history": "conversation_history_records"}[child]
            result[name] = visit(child, key)
        return result
    return begin + "\n" + json.dumps(visit(value), ensure_ascii=False, separators=(",", ":")) + "\n" + end


def direct_reply(value, phase):
    if phase == "conversation":
        return direct_response(json.dumps(value), {"conversation_id": "fixture"})
    phases = {"draft": "draft_candidate", "audit": "review_candidate", "synthesize": "synthesize_reviews", "propose_revision": "revise_candidate", "finalize": "confirm_reviewed_proposal"}
    return direct_response(json.dumps(value, ensure_ascii=False), {"consensus_phase": phases[phase]})


def artifact_candidate(value):
    """Independent named encoding for the immutable candidate fixture records."""
    names = {"change_set": "artifact_change_set", "operations": "artifact_changes",
             "operation": "change_type", "kind": "artifact_type", "path": "artifact_path",
             "source_path": "source_artifact_path", "destination_path": "destination_artifact_path",
             "content": "content_text", "base_digest": "base_content_digest",
             "projected_digest": "proposed_content_digest", "hunks": "text_patches",
             "old_text": "expected_content_text", "new_text": "new_content_text",
             "added_edges": "added_document_links", "removed_edges": "removed_document_links",
             "retained_edges": "retained_document_links", "projected_dangling_edges": "unresolved_document_links",
             "review_facts": "required_review_reasons", "domain": "review_domain",
             "reason": "review_reason", "operation_index": "artifact_change_index",
             "target_path": "target_artifact_path", "fragment": "target_fragment",
             "relationship_kind": "relationship_type"}
    reasons = {"touched_core": "core_document_changed", "manuscript_operation": "manuscript_changed",
               "attached_core_evidence": "attached_core_document_evidence", "relationship_core_evidence": "linked_core_document_evidence"}
    if isinstance(value, (tuple, list)): return [artifact_candidate(item) for item in value]
    if not isinstance(value, Mapping): return value
    return {names.get(key, key): _CHANGE[item] if key == "operation" else reasons[item]
            if key == "reason" else artifact_candidate(item) for key, item in value.items()}


def fixture_schema_node(schema, node):
    """Follow an offered schema pointer without validating a fixture payload."""
    while '$ref' in node:
        pointer = node['$ref']
        if not pointer.startswith('#/'):
            raise ValueError('Fixture bindings require local offered schema references')
        node = schema
        for part in pointer[2:].split('/'):
            node = node[part.replace('~1', '/').replace('~0', '~')]
    return node


def _fixture_partition_matches(schema, value):
    """Match finite action and scope selectors within one complete detail arm."""
    def choices(node):
        node = fixture_schema_node(schema, node)
        if 'anyOf' in node:
            return tuple(choice for branch in node['anyOf'] for choice in choices(branch))
        return (node,)
    def literals(node):
        return tuple(item for choice in choices(node) for item in choice.get('enum', ()))
    details = value.get('response_details', {}) if isinstance(value, Mapping) else {}
    request = details.get('proposal_drafting_request') if isinstance(details, Mapping) else None
    scope = details.get('task_scope', {}) if isinstance(details, Mapping) else {}
    if not isinstance(scope, Mapping):
        return False
    root = fixture_schema_node(schema, schema)
    for detail in choices(root['properties']['response_details']):
        if isinstance(request, Mapping) and isinstance(request.get('action_type'), str) and not any(
            request['action_type'] in literals(option.get('properties', {}).get('action_type', {}))
            for option in choices(detail.get('properties', {}).get('proposal_drafting_request', {}))):
            continue
        scope_node = detail.get('properties', {}).get('task_scope')
        if scope_node is None:
            continue
        for declared in choices(scope_node):
            props = declared.get('properties', {})
            if any(name in scope and (name not in props or scope[name] not in literals(props[name]))
                   for name in ('intent', 'activity')):
                continue
            if any(name in scope and (not isinstance(scope[name], Mapping) or set(scope[name]) !=
                   set(fixture_schema_node(schema, props.get(name, {})).get('properties', {})))
                   for name in ('domains', 'roles')):
                continue
            roles = scope.get('roles', {})
            role_nodes = fixture_schema_node(schema, props.get('roles', {})).get('properties', {})
            if any(not isinstance(row, Mapping) or domain not in role_nodes or ('role' in row and
                   row['role'] not in literals(fixture_schema_node(schema, role_nodes[domain]).get(
                       'properties', {}).get('role', {}))) for domain, row in roles.items()):
                continue
            return True
    return False


def fixture_variant_value(schema, value):
    """Copy one offered routing literal during construction, never during mutation replay."""
    result = copy.deepcopy(value)
    details = result.get('response_details')
    if not isinstance(details, dict) or 'variant_id' in details:
        return result

    def choices(node):
        node = fixture_schema_node(schema, node)
        return tuple(arm for child in node['anyOf'] for arm in choices(child)) if 'anyOf' in node else (node,)

    def matches(node, supplied):
        node = fixture_schema_node(schema, node)
        if 'anyOf' in node:
            return any(matches(arm, supplied) for arm in node['anyOf'])
        if 'enum' in node and supplied not in node['enum']:
            return False
        if isinstance(supplied, dict) and isinstance(node.get('properties'), dict):
            props = node['properties']
            if node.get('x-swa-property-policy') == 'closed-map' and set(supplied) != set(props):
                return False
            return all(matches(props[key], item) for key, item in supplied.items() if key in props)
        if isinstance(supplied, list) and isinstance(node.get('items'), dict):
            return all(matches(node['items'], item) for item in supplied)
        return True

    root = fixture_schema_node(schema, schema)
    arms = tuple(arm for arm in choices(root.get('properties', {}).get('response_details', {}))
                 if 'variant_id' in arm.get('properties', {}))
    if arms:
        # Malformed fixtures keep their authored values; only the offered route is supplied.
        arm = next((arm for arm in arms if matches(arm, details)), arms[0])
        literals = fixture_schema_node(schema, arm['properties']['variant_id']).get('enum', ())
        if len(literals) != 1 or type(literals[0]) is not str:
            raise ValueError('Fixture variant requires one offered routing literal')
        details['variant_id'] = literals[0]
    return result


def offered_fixture_bindings(
    request, *, action_type, response_type, family, branch_key=None,
    logical_root=None, value=None):
    """Look up an explicit original family, then route its unchanged finite fixture selectors."""
    if logical_root is not None and (action_type != 'submit_result' or branch_key is not None
            or type(logical_root) is not int or logical_root < 0):
        raise ValueError('Choose one explicit issued logical root for a business result')
    if action_type != 'submit_result' and response_type is not None:
        raise ValueError('Context-action fixtures have no semantic result family')
    bound = request.contract
    pairs = dict(bound.outer_inner_schema_ids)
    results = {member.schema_id: member for member in bound.semantic_index.contracts}
    offered = {}
    for member in bound.action_index.contracts:
        if member.rule_graph.literal_at(('action_type',)) != action_type:
            continue
        inner = pairs[member.schema_id]
        if inner is None:
            response_types = (None,)
        else:
            graph = results[inner].rule_graph.schema_value()
            root = fixture_schema_node(graph, graph)
            declared = fixture_schema_node(graph, root['properties']['response_type'])
            response_types = tuple(declared['enum'])
        if response_type in response_types:
            if logical_root is not None and (inner is None or type(results[inner].owner) is not LeadResultContractOwner
                    or results[inner].owner.variant.logical_root != logical_root):
                continue
            key = member.schema_id if inner is None else results[inner].owner.variant.branch_key
            original = key.partition(':partition:')[0] if logical_root is None else logical_root
            if branch_key is not None and (inner is None or branch_key not in (key, original)):
                continue
            offered.setdefault(original, []).append((member.schema_id, inner))
    position = family if logical_root is None else 0
    if type(family) is not int or not 0 <= position < len(offered):
        raise ValueError('The explicitly intended fixture family was not offered')
    choices = list(offered.values())[position]
    if len(choices) > 1 and value is not None:
        for pair in choices:
            if _fixture_partition_matches(results[pair[1]].rule_graph.schema_value(), value):
                return pair
    return choices[0]


def finite_fixture_selection(choices, selected):
    """Encode one explicit valid selection in issued order, including false leaves."""
    choices, selected = tuple(choices), tuple(selected)
    if len(set(choices)) != len(choices) or len(set(selected)) != len(selected):
        raise ValueError('Finite fixture selections must not conceal duplicates')
    if not set(selected) <= set(choices):
        raise ValueError('Finite fixture selections must not conceal unoffered identities')
    def tree(names):
        if not names:
            return {}
        if len(names) == 1:
            return {names[0]: names[0] in selected}
        middle = len(names) // 2
        return {'left': tree(names[:middle]), 'right': tree(names[middle:])}
    return tree(choices)


def lead_fixture_assessment(value, *, source_choices=(), array_sources=False):
    """Encode supplied assessment rows; preserve omissions and malformed values."""
    encoded = copy.deepcopy(value)
    if type(encoded) is not dict:
        return encoded
    rows = [encoded[name] for name in ('direction', 'creative_scope')
            if type(encoded.get(name)) is dict]
    for name in ('foundations', 'decisions'):
        supplied = encoded.get(name)
        if type(supplied) in (list, tuple):
            rows.extend(row for row in supplied if type(row) is dict)
    for row in rows:
        if array_sources:
            if 'source_ids' in row and 'unique_source_ids' not in row:
                row['unique_source_ids'] = row.pop('source_ids')
            continue
        selected = row.get('source_ids')
        if (type(selected) in (list, tuple)
                and all(type(item) is str for item in selected)
                and len(set(selected)) == len(selected)
                and set(selected).issubset(source_choices)):
            row['source_ids'] = finite_fixture_selection(source_choices, tuple(selected))
    return encoded


def lead_fixture_scope_record(record, *, fixed_targets=False, fixed_dependencies=False):
    """Encode only fields present in the caller's explicit domain scope declaration."""
    if type(record) is not dict:
        return copy.deepcopy(record)
    names = {'activity': 'activity_type', 'intent': 'writing_intent',
             'target_paths': 'target_artifact_paths', 'domains': 'specialist_domains',
             'contributions': 'contributions', 'dependency_slots': 'dependency_slots'}
    native = {names.get(name, name): copy.deepcopy(value) for name, value in record.items()
              if name not in ('schema_version', 'task_id', 'task_revision')}
    if 'activity_type' in native:
        native['activity_type'] = {'workflow': 'workflow_guidance', 'draft': 'draft_writing',
            'review': 'review_writing', 'revise': 'revise_writing'}.get(
                native['activity_type'], native['activity_type'])
    return lead_fixture_scope(native, fixed_targets=fixed_targets, fixed_dependencies=fixed_dependencies)


def lead_fixture_scope(scope, *, fixed_targets=False, fixed_dependencies=False):
    """Encode supplied valid cells; preserve omitted fields and malformed values for rejection."""
    if type(scope) is not dict:
        return copy.deepcopy(scope)
    scope = copy.deepcopy(scope)
    for name in ('task', 'task_reference', 'task_id', 'task_revision'):
        scope.pop(name, None)
    workflow = scope.get('activity_type', scope.get('activity')) == 'workflow_guidance'
    domains = scope.get('specialist_domains')
    if type(domains) in (list, tuple):
        if len(set(domains)) != len(domains):
            raise ValueError('Use a raw frame for intentionally duplicate scope')
        scope['specialist_domains'] = {domain: True for domain in domains}
    rows = scope.get('contributions')
    if not workflow and type(rows) in (list, tuple) and all((type(row) is dict for row in rows)):
        if len({row['domain'] for row in rows}) != len(rows):
            raise ValueError('Use a raw frame for intentionally duplicate contribution')
        scope['contributions'] = {row['domain']: row for row in rows}
    targets = scope.get('target_artifact_paths')
    if fixed_targets and type(targets) in (list, tuple):
        if len(set(targets)) != len(targets):
            raise ValueError('Use a raw frame for intentionally duplicate target')
        scope['target_artifact_paths'] = {target: True for target in targets}
    slots = scope.get('dependency_slots')
    if (not workflow and type(slots) in (list, tuple)
            and all(type(slot) is dict for slot in slots)):
        if fixed_dependencies:
            scope['dependency_slots'] = {slot['slot_id']: {**slot, 'dependent_domains': {
                domain: True for domain in slot['dependent_domains']}} for slot in slots}
        elif slots and type(rows) in (list, tuple):
            drafts = tuple(row['domain'] for row in rows if row['role'] == 'draft_owner')
            for item in slots:
                selected = tuple(item['dependent_domains'])
                finite_fixture_selection(drafts, selected)
                item['dependent_domains'] = dict.fromkeys(selected, True)
    names = {'activity_type': 'activity', 'writing_intent': 'intent',
             'specialist_domains': 'domains', 'target_artifact_paths': 'paths',
             'contributions': 'roles', 'dependency_slots': 'slots'}
    # A deliberate mixed old/new input remains mixed and invalid; collisions are never discarded.
    compact = {name if names.get(name, name) in scope and names.get(name, name) != name else
               names.get(name, name): value for name, value in scope.items()}
    if 'slots' in compact and not workflow:
        def slot(value):
            if type(value) is not dict:
                return value
            names = {'slot_id': 'id', 'dependent_domains': 'domains'}
            return {name if names.get(name, name) in value and names.get(name, name) != name else
                    names.get(name, name): item for name, item in value.items()}
        rows = compact['slots']
        if type(rows) is dict:
            compact['slots'] = {name: slot(value) for name, value in rows.items()}
        elif type(rows) in (list, tuple):
            compact['slots'] = [slot(value) for value in rows]
    return compact


def lead_fixture_bound_scope(request, scope, *, record=False):
    """Encode supplied scope fields using the frozen declaration presence only."""
    constraints = request.contract.factory.constraints
    writer = lead_fixture_scope_record if record else lead_fixture_scope
    return writer(
        scope, fixed_targets=(constraints.document_target_paths is not None or constraints.scope is not None
                              or constraints.adoption_intent is not None
                              or constraints.narrative_rule_target_paths is not None),
        fixed_dependencies=constraints.scope is not None)


def lead_fixture_result(value):
    """Group explicitly supplied wire fields; no defaults, binding or branch inference."""
    value = copy.deepcopy(value)
    if type(value) is not dict:
        return value
    for name in ('task_scope', 'writing_task_scope'):
        if type(value.get(name)) is dict:
            for field in ('task', 'task_reference', 'task_id', 'task_revision'):
                value[name].pop(field, None)
    if 'response_details' in value:
        raise ValueError('Supply either grouped or ungrouped fixture fields explicitly')
    common = {'schema_id', 'response_type', 'response_text'}
    common.update(key for key in value if key.endswith('_result_type'))
    result = {key: child for key, child in value.items() if key in common}
    result['response_details'] = {key: child for key, child in value.items() if key not in common}
    return result


def author_positive_fixture_review_bases(rows, *, candidate_choices):
    """Author the selected-input/instruction basis for explicitly opted positive fixtures."""
    authored = copy.deepcopy(rows)
    for row in authored:
        if 'review_basis' in row:
            continue
        if row['assignment_type'] != 'review_content':
            row['review_basis'] = None
            continue
        selected = row['input_source_ids']
        criteria = row['task_instructions']
        if (type(selected) not in (list, tuple) or not selected
                or any(type(item) is not str for item in selected)
                or len(set(selected)) != len(selected)
                or any(item not in candidate_choices for item in selected)
                or type(criteria) is not str or not criteria.strip()):
            raise ValueError('positive review authoring requires eligible edges and criterion')
        row['review_basis'] = {
            'candidate_input_ids': list(selected), 'criteria': criteria}
    return authored


def lead_fixture_assignments(rows, *, input_choices, review_choices, anchors, recipients):
    """Encode authored edges and basis without inventing a missing review value."""
    if (type(rows) not in (list, tuple)
            or any(type(row) is not dict or type(row.get('agent_id')) is not str for row in rows)):
        return {'assignments': copy.deepcopy(rows), 'required_input_recipients': copy.deepcopy(recipients)}
    if len({row['agent_id'] for row in rows}) != len(rows):
        raise ValueError('Use a raw frame for an intentionally duplicate assignment')
    assignments = {}
    for row in rows:
        identity = row['agent_id']
        native = {key: copy.deepcopy(value) for key, value in row.items()
                  if key not in ('agent_id', 'input_source_ids')}
        if 'review_basis' not in native:
            raise ValueError('fixture allocation requires an authored review_basis value')
        basis = native['review_basis']
        if type(basis) is dict:
            if set(basis) != {'candidate_input_ids', 'criteria'}:
                raise ValueError('fixture review basis requires its closed native semantic fields')
            native['review_basis'] = {
                'candidate_input_ids': finite_fixture_selection(
                    review_choices, tuple(basis['candidate_input_ids'])),
                'criteria': copy.deepcopy(basis['criteria']),
            }
        elif basis is not None:
            raise ValueError('fixture review basis must be an authored object or null')
        selected = row.get('input_source_ids')
        required = ([source for source, agent in recipients.items() if agent == identity]
                    if type(recipients) is dict else [])
        anchor = native.get('input_anchor_id', anchors.get(identity))
        if (type(selected) in (list, tuple) and all(type(item) is str for item in selected)
                and len(set(selected)) == len(selected) and anchor in selected
                and all(source in selected for source in required)):
            if 'input_anchor_id' not in native:
                native['input_anchor_id'] = copy.deepcopy(anchor)
            if 'optional_inputs' not in native:
                native['optional_inputs'] = {
                    source: source in selected
                    for source in dict.fromkeys((*input_choices, *selected))}
            else:
                native['input_source_ids'] = copy.deepcopy(selected)
        elif 'input_source_ids' in row:
            native['input_source_ids'] = copy.deepcopy(selected)
        assignments[identity] = native
    return {'assignments': assignments, 'required_input_recipients': copy.deepcopy(recipients)}


def lead_fixture_response(request, value, *, family, branch_key=None, response_type=None,
                          logical_root=None):
    """Pair caller-authored current wire values with one explicitly intended issued family."""
    outer, inner = offered_fixture_bindings(
        request, action_type='submit_result',
        response_type=value['response_type'] if response_type is None else response_type,
        family=family, branch_key=branch_key, logical_root=logical_root, value=value)
    return indexed_response({'action_type': 'submit_result', 'task_result': value},
                            outer_schema_id=outer, inner_schema_id=inner, contract=request.contract)


def finite_fixture_read_selection(choices, selected):
    """Encode caller-supplied READ choices; no count or value repair."""
    if not choices:
        raise ValueError('READ fixtures require actual offered handles')
    return finite_fixture_selection(choices, selected)


def field_neighbor_cases(packet, property_policies, required_fields):
    """Describe each original mutation once; no case shares a changed payload."""
    details = ('agent_action', 'task_result', 'response_details')
    nullable = (details + ('recommended_option_key',), details + ('authoring_assessment',),
                details + ('authoring_assessment', 'direction'), details + ('authoring_assessment', 'creative_scope'),
                details + ('specialist_consultation_proposal', 'shared_premises', '*', 'selected_premise'))
    closed_literals = {'schema_id', 'variant_id', 'action_type', 'response_type', 'activity', 'intent', 'role',
        'assignment_type', 'update_type', 'change_type', 'status', 'idea_kind', 'book_scope_status',
        'book_unit_coverage', 'author_decision_coverage', 'criterion_judgment', 'author_fact_coverage',
        'document_path', 'criterion_id', 'objective_id', 'agent_id', 'input_anchor_id',
        'requested_workflow_step', 'document_change_request_id'}
    def nodes(value, path=()):
        yield path, value
        if type(value) is dict:
            for key, child in value.items(): yield from nodes(child, path + (key,))
        elif type(value) is list:
            for index, child in enumerate(value): yield from nodes(child, path + (index,))
    cases = []
    for path, value in nodes(packet):
        if type(value) is dict:
            for key in value:
                association = key == 'document_change_request_id' and path[-1:] == ('proposal_drafting_request',)
                optional = association or (not property_policies[path] and key not in required_fields[path])
                cases.append(((path, key, 'missing'), path + (key,), 'delete', None, optional, None))
            cases.append(((path, 'foreign'), path + ('foreign_branch_field',), 'set', None, False, path))
        if path:
            wrong = '' if type(value) in (dict, list) else {} if type(value) is str else 'wrong'
            for replacement in ((wrong, None) if value is not None else ('wrong', {})):
                cases.append(((path, type(replacement)), path, 'set', replacement,
                              replacement is None and tuple('*' if type(part) is int else part
                                                            for part in path) in nullable, None))
        if path and isinstance(value, str) and path[-1] in closed_literals:
            cases.append((path, path, 'set', 'unoffered-closed-enum-or-literal', False, None))
        if path and isinstance(value, str) and (path[-1] in ('path_prefix', 'artifact_directory_prefix')
                                               or path[-2:-1] == ('paths',)):
            cases.append(((path, 'forbidden final newline'), path, 'set', value + '\n', False, None))
        if path == details + ('task_scope', 'paths') and type(value) is dict:
            for key in value:
                cases.append(((path, 'path-key-newline'), path + (key,), 'rename', key + '\n', False, None))
    return tuple(cases)


def field_neighbor_value(packet, case):
    """Materialize one independent value, shared by the three validation passes."""
    _coordinate, path, operation, replacement, _native_valid, _foreign_path = case
    changed = copy.deepcopy(packet); node = changed
    for key in path[:-1]: node = node[key]
    if operation == 'delete': del node[path[-1]]
    elif operation == 'rename': node[replacement] = node.pop(path[-1])
    else: node[path[-1]] = copy.deepcopy(replacement)
    return changed


def fixture_property_policies(packet, schema):
    """Locate declared map policies in the valid packet without runtime-private tables."""
    policies, required, seen = {}, {}, set()
    def resolved(rule):
        refs = set()
        while '$ref' in rule:
            ref = rule['$ref']
            if ref in refs or not ref.startswith('#/'):
                raise AssertionError('fixture requires an acyclic local reference')
            refs.add(ref); rule = schema
            for part in ref[2:].split('/'): rule = rule[part.replace('~1', '/').replace('~0', '~')]
        return rule
    def literals_match(rule, value):
        rule = resolved(rule)
        if type(value) is dict:
            for key, child in rule.get('properties', {}).items():
                child = resolved(child)
                if key in value and 'enum' in child and value[key] not in child['enum']: return False
        return True
    def visit(rule, value, path):
        rule = resolved(rule)
        key = (id(rule), id(value), path)
        if key in seen: return
        seen.add(key)
        if 'anyOf' in rule:
            for alternative in rule['anyOf']:
                if literals_match(alternative, value): visit(alternative, value, path)
        if type(value) is dict and rule.get('type') == 'object':
            policy = rule.get('x-swa-property-policy') == 'closed-map'
            if path in policies and policies[path] != policy:
                raise AssertionError(('ambiguous fixture property policy', path))
            policies[path] = policy
            required.setdefault(path, set()).update(rule.get('required', ()))
            for name, child in value.items():
                if name in rule.get('properties', {}): visit(rule['properties'][name], child, path + (name,))
                elif type(rule.get('additionalProperties')) is dict:
                    visit(rule['additionalProperties'], child, path + (name,))
        elif type(value) is list and type(rule.get('items')) is dict:
            for index, child in enumerate(value): visit(rule['items'], child, path + (index,))
    visit(schema, packet, ())
    return policies, required


class FixturePhasePlanError(AssertionError):
    """runtime 업무 거절과 구분하며 cleanup에서도 보존할 fixture 실패다."""


_ORIGINAL_SCRIPT_RESPONSE = object()


class CallbackContextViews:
    """실제로 받은 입력만 합성하며 현재 계약이나 native 보존 증거를 만들지 않는다."""

    _fresh = {"protocol_version", "request_correlation_token", "response_contract", "contract_guidance"}

    def __init__(self):
        self.scopes = {}
        self.requests = {}
        self.fixture_error_code = None

    def fail_fixture(self, code):
        if self.fixture_error_code is None:
            self.fixture_error_code = code
        raise FixturePhasePlanError("fixture-callback-context:" + self.fixture_error_code)

    @staticmethod
    def key(request):
        basis = getattr(getattr(request, "contract", None), "request_basis", None)
        correlation = None if basis is None else (basis.operation_id, basis.result_correlation_id, basis.scope_ref)
        return request.scope, request.policy_fingerprint, correlation

    def observe(self, request):
        try:
            self._observe(request)
        except FixturePhasePlanError:
            raise
        except (KeyError, TypeError, ValueError, IndexError):
            self.fail_fixture("invalid_input_view")

    def _observe(self, request):
        from tests.lead_fixtures.material_values import (
            expanded_context_payload as _expanded_context_payload,
        )
        raw = copy.deepcopy(dict(request.payload))
        key = self.key(request)
        state = self.scopes.setdefault(key, {"views": {}, "latest": {}})

        def expand(piece):
            current = copy.deepcopy(piece)
            if "shared_context_objects" in raw:
                current.update({name: copy.deepcopy(raw[name]) for name in ("shared_context_objects", "context_reuse")})
            return _expanded_context_payload(current)

        selection = raw.get("response_contract", {}).get("schema_selection")
        if selection is not None:
            delivery = selection["context_delivery"]
            if delivery["mode"] == "delta":
                base = state["views"].get(delivery["base_context_ref"])
                if base is None:
                    self.fail_fixture("unknown_base")
                components = json.loads(base)
                changes = raw.get("context_changes")
                if type(changes) is not dict or set(changes) != {"add", "replace", "remove"}:
                    self.fail_fixture("invalid_changes")
                added, changed, removed = changes["add"], changes["replace"], changes["remove"]
                if type(added) is not dict or type(changed) is not dict or type(removed) is not list:
                    self.fail_fixture("invalid_change_types")
                keys = [*added, *changed, *removed]
                if any(type(name) is not str or name in self._fresh for name in keys) or len(set(keys)) != len(keys):
                    self.fail_fixture("overlapping_changes")
                latest = state["latest"]
                for name in set(components) | set(latest):
                    if (name in components) != (name in latest) or components.get(name) != latest.get(name):
                        if name not in keys:
                            self.fail_fixture("unrestored_transport_component")
                if any(name in components for name in added):
                    self.fail_fixture("add_existing_component")
                if any(name not in components and name not in latest for name in (*changed, *removed)):
                    self.fail_fixture("change_unknown_component")
                components.update(expand(added))
                components.update(expand(changed))
                for name in removed:
                    components.pop(name, None)
                view = {**components, **{name: raw[name] for name in self._fresh if name in raw}}
            elif delivery["mode"] == "bootstrap" and "context_changes" not in raw:
                view = expand(raw)
                components = {name: value for name, value in view.items() if name not in self._fresh}
            else:
                self.fail_fixture("invalid_delivery")
            encoded = json.dumps(components, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            state["views"][delivery["context_ref"]] = encoded
            state["latest"] = json.loads(encoded)
        else:
            view = expand(raw)
        self.requests[id(request)] = (request, key, json.dumps(view, ensure_ascii=False))

    def for_request(self, request):
        recorded = self.requests.get(id(request))
        if recorded is None or recorded[0] is not request or recorded[1] != self.key(request):
            self.fail_fixture("unobserved_request")
        view = json.loads(recorded[2])
        observations = view.get("context_observations")
        if observations:
            if type(observations) is not list or type(observations[-1]) is not dict or "observation" not in observations[-1]:
                self.fail_fixture("invalid_observation")
            # 단수는 최신 실제 전송 observation의 callback 전용 alias다.
            view["context_observation"] = copy.deepcopy(observations[-1]["observation"])
        return view

    def require_fixture_valid(self):
        if self.fixture_error_code is not None:
            self.fail_fixture(self.fixture_error_code)


def selection_plan(group_id, *, before_script_response=0):
    """사례가 선언한 원래 script 위치와 유효한 SELECT 국면만 연결한다."""
    from story_writing_agents.lead_schema_groups import LeadGroupPhase, SchemaGroupControlOwner
    from tests.agent_context.fixtures.execution_fixture import make_group_control as _group_control
    if type(before_script_response) is not int or before_script_response < 0:
        raise FixturePhasePlanError("fixture-phase-plan:invalid_cursor")
    def select(call, provider):
        owners = tuple(member.owner for member in call.contract.semantic_index.contracts
                       if type(member.owner) is SchemaGroupControlOwner)
        assert len(owners) == 1
        assert group_id in owners[0].catalog.group_ids
        return _group_control(group_id)(call, provider)
    context = tuple((index, LeadGroupPhase.SELECT, _ORIGINAL_SCRIPT_RESPONSE)
                    for index in range(before_script_response))
    return (*context, (before_script_response, LeadGroupPhase.SELECT, select))


class ExplicitPhaseScript:
    """원래 script 응답 소비 위치와 별도 제어 계획을 보존한다."""

    def __init__(self, responses, controls=None):
        self.responses = list(responses)
        self.controls = list(controls or ())
        self.planned = controls is not None
        self.script_responses_consumed = 0
        self.fixture_error_code = None
        self.callback_exception_site = None
        for entry in self.controls:
            if type(entry) is not tuple or len(entry) != 3 or type(entry[0]) is not int or entry[0] < 0:
                self.fail_fixture("invalid_entry")

    def fail_fixture(self, code):
        if self.fixture_error_code is None:
            self.fixture_error_code = code
        detail = "" if self.callback_exception_site is None else " " + ":".join(map(str, self.callback_exception_site))
        raise FixturePhasePlanError("fixture-phase-plan:" + self.fixture_error_code + detail) from None

    def callback_failed(self, error):
        trace = error.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        self.callback_exception_site = (type(error).__module__, type(error).__qualname__,
            "" if trace is None else trace.tb_frame.f_globals.get("__name__", ""), 0 if trace is None else trace.tb_lineno)
        self.fail_fixture("callback_exception")

    def next_response(self, request, *, missing_message="unexpected provider call"):
        from story_writing_agents.agent_context.invocation.provider import BoundContextProviderCallRequest
        from story_writing_agents.lead_schema_groups import LeadGroupPhase, SchemaGroupControlOwner
        grouped = isinstance(request, BoundContextProviderCallRequest) and request.contract.schema_group_phase is not None
        if grouped and request.contract.schema_group_phase is LeadGroupPhase.SELECT:
            if not self.planned:
                self.fail_fixture("missing_explicit_plan")
            if not self.controls or self.controls[0][0] != self.script_responses_consumed:
                self.fail_fixture("wrong_select_cursor")
        if self.controls:
            if not grouped:
                self.fail_fixture("plan_on_single_phase")
            after_script_responses, phase, response = self.controls[0]
            if after_script_responses < self.script_responses_consumed:
                self.fail_fixture("missed_cursor")
            if after_script_responses == self.script_responses_consumed:
                if type(phase) is not LeadGroupPhase or request.contract.schema_group_phase is not phase:
                    self.fail_fixture("wrong_phase")
                owners = tuple(member.owner for member in request.contract.semantic_index.contracts
                               if type(member.owner) is SchemaGroupControlOwner)
                if len(owners) != 1:
                    self.fail_fixture("missing_control_owner")
                self.controls.pop(0)
                if response is not _ORIGINAL_SCRIPT_RESPONSE:
                    return response
        if not self.responses:
            self.fail_fixture("script_exhausted")
        self.script_responses_consumed += 1
        return self.responses.pop(0)

    def require_fixture_valid(self):
        if self.fixture_error_code is not None:
            self.fail_fixture(self.fixture_error_code)
        if self.controls:
            self.fail_fixture("extra_plan")

    def require_controls_consumed(self):
        self.require_fixture_valid()


class OwnedNativeHistory:
    """공개 reader가 검증하는 소유 fixture이며 native 실행 성공 증거가 아니다."""

    def __init__(self, case, *, thread_id="33333333-3333-4333-8333-333333333333"):
        import tempfile
        from pathlib import Path
        import sqlite3
        self.case = case
        temporary = tempfile.TemporaryDirectory()
        case.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.root.chmod(0o700)
        self.thread_id = thread_id
        self.rollout_id = "44444444-4444-4444-8444-444444444444"
        self.path = self.root / "sessions" / "2026" / "10" / "30" / f"rollout-2026-10-30T00-00-00-{self.thread_id}_{self.rollout_id}.jsonl"
        self.path.parent.mkdir(parents=True, mode=0o700)
        database = self.root / "state_5.sqlite"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, rollout_path TEXT, archived INTEGER)")
            connection.execute("INSERT INTO threads VALUES (?, ?, 0)", (self.thread_id, str(self.path)))
        database.chmod(0o600)
        self.records = []
        self.witnesses = []

    def complete(self, invocation, *, token_usage=None, after_write=None, expect_unavailable=False, failure_message=None):
        from story_writing_agents.codex_native_context import inspect_codex_context_witness
        if self.records:
            self.case.assertEqual(invocation.thread_id, self.thread_id)
            previous = inspect_codex_context_witness(self.root, invocation, self.thread_id,
                previous=invocation.context_witness, anchor=invocation.context_anchor, before=True)
            self.case.assertIs(previous, invocation.context_witness)
        else:
            self.case.assertIsNone(invocation.thread_id)
            self.records.append({"type": "session_meta", "payload": {
                "id": self.thread_id, "session_id": "different-session-id", "cli_version": "0.164.0",
                "originator": "codex_exec", "source": "exec", "history_mode": "paginated",
                "cwd": str(invocation.execution_workspace.worktree_root)}})
        turn = "turn_" + str(len(self.witnesses) + 1)
        self.records.extend([
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}},
            {"type": "turn_context", "payload": {"model": "fixture-model", "comp_hash": "fixture-config", "multi_agent_version": None}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": invocation.payload_json.decode("utf-8")}]}},
            {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": turn}}])
        if failure_message is not None:
            self.records[-1]["payload"]["error"] = {"message": failure_message}
        if token_usage is not None:
            self.records.insert(len(self.records) - 1, {
                "type": "event_msg", "payload": {"type": "token_count", "info": token_usage}})
        self.path.write_bytes(b"".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n" for row in self.records))
        self.path.chmod(0o600)
        if after_write is not None:
            self.case.assertIsNone(after_write(self))
        witness = inspect_codex_context_witness(self.root, invocation, self.thread_id,
            previous=invocation.context_witness, anchor=invocation.context_anchor)
        if expect_unavailable:
            self.case.assertIsNone(witness)
        else:
            self.case.assertIsNotNone(witness)
        self.witnesses.append(witness)
        return witness


def assert_phase_guide(case, request, expected_phase):
    """원하는 typed 국면을 먼저 고정하고 신뢰된 안내 슬롯만 대조한다."""
    from story_writing_agents.lead_schema_groups import LeadGroupPhase
    guides = {
        LeadGroupPhase.SELECT: "현재 단계는 Phase 1(그룹 선택)입니다. Phase 2에서는 선택한 그룹의 상세 계약에 따라 실제 답변을 작성합니다.",
        LeadGroupPhase.GENERATE: "현재 단계는 Phase 2(답변 생성)입니다. 선택한 그룹의 상세 계약에 따라 실제 답변을 작성하세요.",
    }
    case.assertIs(request.contract.schema_group_phase, expected_phase)
    rules = request.payload["contract_guidance"]["response_rules"]
    case.assertEqual(rules.count(guides[expected_phase]), 1)
    case.assertEqual(sum(rule.startswith("현재 단계는 Phase ") for rule in rules), 1)
    case.assertNotIn(guides[next(phase for phase in guides if phase is not expected_phase)], rules)
    from story_writing_agents.provider_schema_selection import SchemaSelectionInput
    wire = request.payload["response_contract"]["schema_selection"]
    selection = SchemaSelectionInput.from_value(wire)
    case.assertEqual(selection.phase, expected_phase.value)
    case.assertEqual(selection.call_id, request.call_id)
    case.assertEqual(selection.contracts, request.contract.outer_inner_schema_ids)
    case.assertEqual(selection.remaining_provider_calls, request.contract.offers.remaining_provider_calls)
    case.assertEqual(set(wire["issued_contract"]), {"call_id", "contracts"})
    case.assertEqual(wire["issued_contract"]["contracts"], [
        {"outer_schema_id": outer, "result_schema_id": inner}
        for outer, inner in request.contract.outer_inner_schema_ids])
    catalog = request.contract.group_stage.catalog
    if "catalog" in wire:
        case.assertEqual(wire["catalog"], catalog.as_object())
    else:
        case.assertEqual(wire["catalog_id"], catalog.catalog_id)
    if expected_phase is LeadGroupPhase.GENERATE:
        active = request.contract.group_workflow.active_selection
        case.assertEqual(wire["active_selection"], {
            "origin_catalog_id": active.catalog.catalog_id, "group_id": active.group_id})
    else:
        case.assertNotIn("active_selection", wire)
