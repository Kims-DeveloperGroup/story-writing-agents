"""Native document-plan responses shared by live and schema cases."""

from __future__ import annotations

import json
from dataclasses import asdict

from story_writing_agents.agents import PLOT_ARCHITECT
from story_writing_agents.core_document_readiness import AuthoringTarget
from tests.lead_fixtures import artifact_review as artifact, preparation_data
from tests.recommendation_fixture import action, recommendation, task_assessment


def _document_plan_native_response(call, value):
    """Encode only the explicitly authored current document-plan positive cases."""
    from tests.provider_wire_fixture import (result, lead_fixture_bound_scope, lead_fixture_assessment,
        author_positive_fixture_review_bases, lead_fixture_assignments, lead_fixture_result, indexed_response)
    from story_writing_agents.lead_provider_contracts import LeadResultContractOwner
    logical = preparation_data.live_result(call, value)
    native = result(logical, "lead-response-v9")
    native.pop("writing_task_scope")
    native["task_scope"] = lead_fixture_bound_scope(call, logical["authoring_scope"], record=True)
    choices = dict(call.contract.semantic_index.policy.choices)
    if isinstance(native.get("authoring_assessment"), dict):
        native["authoring_assessment"] = lead_fixture_assessment(native["authoring_assessment"], source_choices=choices["input_ids"],
            array_sources=native["response_type"] == "specialist_consultation_proposal")
    proposal = native.get("specialist_consultation_proposal")
    if isinstance(proposal, dict):
        proposal.setdefault("shared_premises", [])
        rows = author_positive_fixture_review_bases(proposal["assignments"], candidate_choices=choices["review_candidate_ids"])
        anchors = {row["agent_id"]: row["input_source_ids"][0] for row in rows}
        recipients = {
            source: next(row["agent_id"] for row in rows if source in row["input_source_ids"])
            for source in choices["required_input_ids"] if not (logical["authoring_scope"]["intent"] == "review_only" and source == "user_input")
            and any(source in row["input_source_ids"] for row in rows)}
        proposal.update(lead_fixture_assignments(rows, input_choices=choices["allocation_input_ids"],
            review_choices=choices["review_candidate_ids"], anchors=anchors, recipients=recipients))
    current = call.contract
    frames = []
    for member in current.semantic_index.contracts:
        if type(member.owner) is not LeadResultContractOwner:
            continue
        outer, = (outer for outer, inner in current.outer_inner_schema_ids if inner == member.schema_id)
        frame = indexed_response({"action_type": "submit_result", "task_result": lead_fixture_result(native)},
            outer_schema_id=outer, inner_schema_id=member.schema_id, contract=current)
        if not current.rule_graph.findings(json.loads(frame)):
            frames.append(frame)
    if len(frames) != 1:
        raise ValueError("Positive document fixture requires exactly one current offered member: " + str(len(frames)))
    return frames[0]


def _document_global_candidate_script(target_path, old_global_bytes, updated_global):
    return artifact.artifact_review_outcome(
        operations=lambda _call, material, input_payload: [{"kind": "replace", "evidence_id": material["qualified_read_ids"][target_path], "new_text": updated_global}],
        authoring_scope=lambda call: preparation_data.lead_fixture_authoring_scope(call, activity="review", domains=("plot_structure",), paths=(target_path,),
            contributions=[{"domain": "plot_structure", "role": "constraint_assessor"}]),
        authoring_assessment=asdict(task_assessment(foundation_ids=("user_input",), actions=('Review only the exact USER-supplied global-outline replacement; do not Apply or resolve the chapter ending.',))),
        read_queries=((target_path, old_global_bytes.decode("utf-8").splitlines()[0]),), read_prefix="core_documents/")


def _document_global_draft_recommendation_script(target_path, purpose, chosen_ending):
    """Reuse the exact explicitly authored Global DRAFT recommendation callback."""
    def respond(call, provider):
        scope = preparation_data.lead_fixture_authoring_scope(call, activity="draft", domains=("plot_structure",), paths=(target_path,), contributions=[{"domain": "plot_structure", "role": "draft_owner"}])
        return recommendation(message=purpose,
            recommended_action=action(kind="prepare_consultation", source_ids=("user_input",), purpose=purpose,
                instruction=purpose + " " + chosen_ending, specialist_ids=(PLOT_ARCHITECT,)),
            authoring_scope=scope, authoring_assessment=task_assessment(foundation_ids=("user_input",), actions=(purpose,)))(call, provider)
    return respond


def _planning_question_response(call, _provider):
    return _document_plan_native_response(call, {
        "kind": "question", "message": "Next Plot step: resolve the ending decision, then update the global outline before the part outline.",
        "authoring_scope": preparation_data.lead_fixture_authoring_scope(call, activity="draft", domains=("plot_structure",), paths=()),
        "planning_target": AuthoringTarget.MANUSCRIPT.value})
