"""Shared document plan used by routing and interactive view tests."""

from story_writing_agents import core_document_readiness as readiness
from story_writing_agents import document_plan as documents
from story_writing_agents import editorial_scope as editorial
from story_writing_agents import specialist_routing as routing
from story_writing_agents.specialist_routing import (
    ArtifactReviewDomain as Domain,
    AuthoringActivity as Activity,
    AuthoringContribution as Contribution,
    AuthoringContributionRole as Role,
    AuthoringIntent as Intent,
)


@staticmethod
def _document_plan_fixture():
    paths = ("core_documents/global_outline.md", "core_documents/part_outlines.md",
             "core_documents/character_sheets.md", "core_documents/narrative_rules.md",
             "manuscript/part-03/chapter-03.md")
    domains = (Domain.PLOT_STRUCTURE, Domain.PLOT_STRUCTURE, Domain.CHARACTER_WORLD,
               Domain.TONE_EXECUTION, Domain.TONE_EXECUTION)
    predecessors = ((), (0,), (0, 1), (0, 1), (0, 1, 2, 3))
    nodes = tuple(documents.DocumentNodeSpec(
        node_id=f"node_{index}",
        target_kind=readiness.AuthoringTarget.MANUSCRIPT if index == 4 else readiness.AuthoringTarget(path),
        target_path=path,
        coverage=editorial.EditorialScopeCoverage(editorial.EditorialScope(
            editorial.EditorialScopeKind.KNOWN, (editorial.EditorialScopeTarget(path),))),
        book_unit_ids=("chapter-03",),
        predecessor_node_ids=tuple(f"node_{number}" for number in predecessors[index]),
        scope_rule=routing.authoring_scope_rules(Activity.DRAFT, Intent.AUTHORING, (domain,),
            (Contribution(domain, Role.DRAFT_OWNER),), target_paths=(path,)),
        source_input_ids=("user_input",), required_condition_ids=("user_input",),
        preservation_conditions=("Preserve Mina's promise to protect her brother — 약속.",),
        expected_result=f"One exact candidate for {path}")
        for index, (path, domain) in enumerate(zip(paths, domains)))
    goal = {"request": "Write chapter 3 while preserving the promise.",
            "target_paths": [paths[-1], "manuscript/part-04/chapter-04.md"]}
    return documents.DocumentPlan.create(plan_id="plan_chapters", plan_revision=1,
        goal_objective_id="objective_chapters", goal_facts_digest=documents.document_value_digest(goal),
        nodes=nodes, remaining_target_paths=(goal["target_paths"][1],))
