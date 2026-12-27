---
name: Work item
about: Describe a useful outcome, concrete examples, and a plan for completing it.
title: ""
labels: ""
assignees: ""
---

<!--
Read the authoring guide and this complete source before writing:
../../.agents/skills/github-task-lifecycle/references/issue-pr-authoring.md

Write for a contributor who has not read earlier discussion. Explain the current limitation,
the useful outcome, concrete actions and results, issue-specific completion conditions, and
how the affected components will produce them. Common workflow rules do not replace these
details.

Keep one delivery unit on one Issue. Use native Project, sub-Issue, dependency, Development,
milestone, and owner fields as their authoritative records; prose explains the work and why
a relation matters.

Use paragraphs, lists, or a small table according to the work. No particular table, number
of scenarios, or number of components is required. Preserve every visible heading and its
meaning. Remove this comment, unused placeholder items, and every placeholder before
publication.

During initial planning, identify unresolved material facts or choices with their impact
and next owner/action. Label new designs as proposals until established; do not present an
unverified design as an accepted decision or invent existing paths, test IDs, measurements,
or completed checks. Before first implementation, resolve material planning gaps and verify the
existing readiness requirements in GITHUB_WORKFLOW.md. Routine implementation choices do
not require a separate approval.

Keep the detailed plan in Implementation plan. When updating an existing Issue, preserve
its material requirements, examples, failure cases, constraints, and verification mappings.
Summarize important issue-specific decisions above; do not replace the detailed plan with
generic instructions to inspect, move code, run tests, and merge.

Runtime or test changes follow the canonical verification policy. Documentation, templates,
skills, development-agent configuration, and module-index-only changes use static validation
and diff review. Distinguish planned verification from observed results.
-->

## Objective

{{Explain the current limitation and the useful behavior or repository outcome in one or two sentences. Identify whose work or which operation improves. Qualify unverified assumptions rather than presenting them as observed facts.}}

## Use cases and expected results

{{Name concrete scenarios. For each, state the relevant starting conditions, a realistic user or contributor action, and the expected observable result. Include a material failure or recovery case when relevant. Label constructed examples as illustrative. For a refactor, show a representative maintenance or verification action and state the behavior or boundary that must remain unchanged.}}

### Design and specifications

<!-- For substantive work, keep this subsection and read the design and specification
baseline procedure in GITHUB_WORKFLOW.md. For a mechanical change with no material
design decision, omit this subsection and explain why in Boundaries and dependencies. -->

{{State the applicable technical design, behavior specification and UI design.
Identify reused or changed sections, important decisions, and any material open
question and its owner. Preserve the accepted text in a linked Issue snapshot when
planning new or changed documents. Link exact versions, including any Figma reference.}}

<!-- Record discovery under GITHUB_WORKFLOW.md#planning-discovery-verification,
including a no-impact/accepted-criteria rationale for skip/reuse and actual
assessment for a user-approved fallback. Record the Requirement Gate's specification
path and rationale, the decision owner and applicable delegation evidence, and the
actual one-time reconfirmation outcome if asked. Include the exact combination
and rationale shared for a new analyst call. Put the same records in Boundaries
and dependencies when the design subsection is omitted. -->
{{Requirement Gate results and evidence}}

Requirements discovery: {{delegated|reused|skipped|root_fallback}}

Discovery rationale: {{Why the selected path applies}}

Discovery collaboration: {{COMPLETED|NEEDS_INPUT|SUSPENDED|NOT_APPLICABLE (reuse or skip)}}

Discovery evidence: {{Actual declaration/verification, accepted criteria, or exception and assessment}}

Specification baseline: {{GitHub permalink to a commit-pinned document or this Issue's accepted snapshot}}

Specification mapping: SPEC-1 AC-1

{{Repeat one mapping line per pair. Replace the example IDs and map all required
criteria. Link each local SPEC ID to its source or give its text here and in the snapshot.}}

## Implementation summary

<!-- Record Design impact: required|not_required and the reason. For required work,
apply the delivery-unit and target rules in docs/design/figma-workflow.md. -->

{{Briefly explain the issue-specific mechanisms or responsibility changes that produce the expected results. Surface the most important design decision or preserved boundary here. Distinguish confirmed decisions from proposals; label new paths or APIs as proposed. Keep the detailed steps below.}}

[Detailed implementation plan](#implementation-plan)

## Acceptance criteria

<!-- Give each required checkbox a stable bold ID and use it in PR Verification.
Map each applicable approved source AC individually, preserving the actual input/condition,
expected result and verification method. For long lists, repeat the details/summary group
below with meaningful feature labels and unindented checkboxes. Keep the section heading
and machine-readable fields outside the groups. For a short list, unwrap the group.
Leave unmet criteria open and check only after the evidence supports completion.
See GITHUB_WORKFLOW.md#acceptance-gate for completion evidence. -->

<!-- For design/UI implementation, assign stable IDs to the affected visual criteria.
Record component/state, accepted Figma node and revision, expected value, and comparison
environment. Use the same IDs in the design/UI PR and Evidence. -->
<!-- With Design impact: required, include UI-BIND-01. Identify the affected
Figma nodes, shared text styles and color variables, appearance baseline, and
approved exceptions. See docs/design/figma-workflow.md#shared-asset-bindings. -->

<details>

<summary>{{Feature or scenario group}}</summary>

- [ ] **AC-1** {{A source AC or named scenario states the starting condition, action/input method and observable result.}}
- [ ] **AC-2** {{A separate input method, condition, failure, recovery, compatibility, or preserved-boundary result has its own observable criterion.}}

</details>

{{Add criteria for the actual delivery as needed. Common CI, review, and integration requirements remain applicable, but do not substitute them for issue-specific criteria. Use stable IDs for every required checkbox; connect each to its planned verification.}}

## Boundaries and dependencies

{{Identify included and excluded work, affected responsibilities, applicable constraints, material risks, and prerequisites. Explain why a dependency matters and link the actual related Issue when known; internal plan identifiers alone are insufficient navigation. Native relations remain authoritative.}}

{{If initial planning has unresolved material facts or choices, state what is unresolved, what it affects, and the next owner/action. Distinguish these gaps from routine implementation choices. Resolve material gaps under the existing readiness policy before first implementation. Omit this paragraph when none remain.}}

## Related work and verification plan

{{Link the owning context or parent and relevant native records. Identify the accepted base and the inspected source revision used for factual design claims. Describe relevant dependencies without duplicating their authoritative native metadata.}}

{{Map the applicable specification IDs, scenarios and acceptance criteria to planned verification. Name inspected existing test IDs or selectors where relevant, or the specific static checks for non-runtime work. Explain material selection or expansion conditions. Identify the Evidence destination. Do not imply a planned, historical, unexecuted, or stale check has passed.}}

{{Reference canonical common policies instead of copying their complete contents. If a numeric constraint or historical measurement is necessary here, state its unit, scope, source revision, and whether it is an applicable constraint or a baseline observation. Omit unrelated metrics and policy detail.}}

## Implementation plan

1. {{Name an affected component and its current responsibility. Describe the intended change, resulting responsibility or interface, material preserved boundary, and the specification and criterion it enables.}}
2. {{Describe the next necessary component change or integration step, its ordering reason, and any relevant failure or recovery handling. Mark proposed paths or APIs as proposals until established.}}
3. {{Map the implemented changes to the planned verification and necessary documentation or index updates. Retain detailed scenarios, mappings, examples, and constraints that are necessary to implement and review the work.}}

{{Scale and repeat these steps to the work. A small change may need only one concrete step. For a substantial refactor, explain responsibility ownership and interactions between affected components; include a mapping table only when it improves comprehension. Do not substitute the common inspect/test/review/merge procedure for this implementation plan.}}
