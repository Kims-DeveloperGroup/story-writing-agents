---
name: project-plan
description: >-
  Root-only, explicit-invocation Project planning skill that prepares the owning Issue's
  detailed implementation plan and readiness metadata, then stops before implementation.
---

# Project plan

Use when the user explicitly invokes `$project-plan`, or when the root coordinator loads it
under an active `$project-workflow` invocation. Only the root may load or execute this skill;
never delegate GitHub operations or lifecycle authority.

Invocation authorizes Issue/Project planning records and native relationships.
After a passed gate, it also authorizes the narrowly scoped
[specification publication](../../../GITHUB_WORKFLOW.md#planning-specification-publication).
The stage ends at verified Planning completion. A natural language
planning request does not invoke this authority by itself.

Follow [GITHUB_WORKFLOW.md](../../../GITHUB_WORKFLOW.md), especially the
[planning and implementation boundary](../../../GITHUB_WORKFLOW.md#planning-and-implementation-boundary).
Before authoring records, read the
[authoring guide](../github-task-lifecycle/references/issue-pr-authoring.md) and each relevant
raw template. Preserve all visible headings and their meanings. Keep dependencies subject to
[DEPENDENCY_POLICY.md](../../../DEPENDENCY_POLICY.md); invocation grants no policy exception.

For design-related scope, apply only this stage's conditional handoff in the
[Figma workflow](../../../docs/design/figma-workflow.md#project-handoffs).
Root decides applicability; ordinary development skips Figma and designer work.
This adds no lifecycle authority or extra approval stage.

## Prepare the plan

1. Inspect current behavior, the user's objective, scope, constraints, acceptance criteria,
   and verification needs. Run the [Requirement Gate](../../../GITHUB_WORKFLOW.md#requirement-gate)
   through the [requirements discovery handoff](../subagent-routing/SKILL.md#requirements-discovery-handoff)
   to obtain or reuse the accepted requirements before the implementation plan.
2. Record the planning gate with its reason. While pending, write only authorized Issue/Project
   planning records; a blocked gate is read-only. Search open and closed Issues before creating
   anything. Reuse the owning Issue and successful record IDs instead of duplicating them.
3. Establish the [design and specification baseline](../../../GITHUB_WORKFLOW.md#design-and-specification-baseline)
   in the owning Issue, then derive acceptance criteria and verification. Account for every
   applicable specification AC as an independent Issue checkbox with its exact source
   reference, expected outcome and verification; verify the owning Issue for criteria in
   split deliveries. Reuse pinned
   material where applicable and record new or changed specifications before planning their
   implementation. Resolve material design decisions under the existing Ready criteria.
   Write the detailed plan in the owning Issue's existing `## Implementation plan` section.
   Name affected components, intended behavior and interface changes, implementation order,
   relevant failure cases, and verification mapped to acceptance criteria. Keep
   `## Implementation summary` brief and the template's verification section current.
   Confirm that these details are specific to this delivery unit and that significant
   planned changes can be traced to its scenarios and acceptance criteria. Keep completed
   analysis, accepted design decisions, unresolved questions, and future implementation or
   verification distinguishable; analysis alone is not execution evidence.
4. Keep one delivery unit on one Issue. Use native sub-Issue/dependency relations only when
   justified. Never create a sole child or wrapper; known children must be at least two
   independently useful, necessary siblings, created and verified together.
5. Complete Project #1 membership, type/area labels, native Issue Requirement, Project Size
   and Iteration, milestone, owner, accepted base, dependencies, and status. Verify an
   executable leaf is unblocked `Ready` before first implementation. For resumed work,
   verify equivalent readiness without
   regressing its current status. Preserve successful mutations and repair only missing state.
6. Record the [discovery verification](../../../GITHUB_WORKFLOW.md#planning-discovery-verification)
   outcome and a passed gate only after actual discovery/accepted requirements, the plan, and required readiness state are verified,
   accounting for any explicit maintainer-approved mechanical exception. Scope expansion,
   missing material decisions, or unmet dependencies stop dependent writes; report the owner/action.
7. When the accepted feature specification requires a repository change, apply the
   [Planning publication rule](../../../GITHUB_WORKFLOW.md#planning-specification-publication)
   and confirm the pushed revision and Issue link before marking the stage complete.

## Finish and hand off

Start with whether planning is ready or blocked, the agreed outcome, and the next
owner/action. Report the owning Issue and Project item, the detailed plan's Issue-section
link, applicable specification baseline, accepted base, scope/criteria, and readiness metadata, gate
result, any published specification and reused or created work environment, and any
exceptions or blockers. Stop before implementation. A standalone invocation does not advance to `$project-implement`; the full
coordinator may continue under its existing authority. Workflow planning authority never
overrides Codex Plan Mode's read-only restriction.
