<!--
Read the authoring guide and this complete source before writing:
../.agents/skills/github-task-lifecycle/references/issue-pr-authoring.md

Describe final behavior, the same action before/after, actual mechanisms, evidence and gaps,
limits, and the correct Issue relationship. Write for a developer new to the repository:
include necessary background and explain unfamiliar terms without relying on the linked Issue.
Repeat the Before and after scenario labels for distinct actions when needed. Repeat the
Implementation component subsection for each major changed responsibility, replacing its
heading with a descriptive name. Group supporting helpers with their component and omit
trivial edits; do not turn the section into a file inventory. The authoring guide explains
how to handle refactors and non-runtime changes and includes an illustrative PR #757 example.

Record review rounds and CI runs against exact head SHAs. Runtime and test changes require
full-suite CI; runtime-code changes also require affected tests. Other changes report static
validation. Remove this comment and every placeholder before publication. Preserve the six
top-level headings and their meaning, and the labeled explanations within each component.
-->

## What changed

{{Briefly explain the problem, the background a new reader needs, and the delivered outcome.}}

### Design conformance

<!-- Keep this subsection for a delivery governed by the Issue specification baseline.
For a mechanical change without a specification, omit this subsection and explain
the omission under Limitations and follow-ups. -->

Specification baseline: {{Use the same GitHub permalink as the owning Issue}}

Specification mapping: SPEC-1 AC-1

{{Copy all specification-to-criterion mapping pairs from the Issue using their real
IDs. Link applicable implementation and canonical document updates, or link the already
current documents. Explain any difference from the accepted design, affected criteria,
decision and current verification. Report unresolved discrepancies with their impact.}}

## Before and after

**Action:** {{A concrete user or contributor action, with relevant input or conditions.}}

**Before:** {{The previous result of this action and the limitation it exposed.}}

**After:** {{The new result of the same action, distinguishing implemented from verified behavior.}}

## Implementation

### {{Major component name}}

**Purpose:** {{What this component does and where it fits in the affected workflow.}}

**Previous behavior:** {{How it handled the relevant scenario before this change.}}

**New behavior:** {{How it handles that scenario now, including important conditions or
unchanged behavior when the change is structural.}}

**Major code changes:** {{Significant additions, removals, or reorganizations, with useful
code references. Explain how they produce the new behavior, including interactions with
other major components and tradeoffs that matter to the reader.}}

## Verification

<!-- Root records Candidate head: FULL_SHA and adds a checkbox for every required Issue
criterion with the same bold ID, independently stating the observed result and evidence.
For long lists, repeat the details/summary group below using meaningful labels and
unindented checkboxes. Keep Candidate head, design QA, review fields and section headings
outside groups. Unwrap the group for short lists. Checked items link GitHub evidence. Use
Prior evidence: URL for an already integrated criterion and Owner: @login Next: action
for an open partial-delivery item. See GITHUB_WORKFLOW.md#acceptance-gate. -->

<!-- For design/UI implementation, Root adds and maintains a task-list item here for
each Issue visual criterion. Include its ID, expected value, implementation reference,
observed result, and independent designer QA evidence. Record the applicable Figma
revision and PR head. Add Independent design QA: URL. Check verified passes and reopen
affected items when inputs change. For other required design work, link the applicable
structural and visual evidence.
For Design impact: required, include UI-BIND-01 and link a collaborator comment
on this PR. The comment records Design asset bindings verified: FULL_SHA and
Figma binding scope: NODE_URL on separate lines, plus the review results.
See docs/design/figma-workflow.md. -->

Candidate head: {{FULL_SHA}}

<details>

<summary>{{Feature or scenario group}}</summary>

- [ ] **AC-1** {{Individual Issue criterion result, exact test/scenario or static check, GitHub evidence or remaining owner/action.}}
- [ ] **AC-2** {{Individual Issue criterion result, exact test/scenario or static check, GitHub evidence or remaining owner/action.}}

</details>

{{Results mapped to applicable specification and criterion IDs, with exact runtime IDs or named static checks. Keep material gaps visible outside the groups.}}

**Review selection:** codex (matching `review:codex` label).

**Review rationale:** {{Concrete scope, affected behavior, and risk for Codex review.}}

**Review rounds:** {{Number, Codex (historical provider/actual effort when applicable), reviewed base/head, reconciliation links, and state.}}

**Verified closure:** {{Blocking finding dispositions, final base/head and diff inspection,
current checks/approvals, later local verification, and closure record; or remaining work.}}

{{Link detailed Evidence and name failures, skips, unexecuted cases, or stale evidence.}}

## Limitations and follow-ups

{{Material limits, compatibility effects, and blocking/nonblocking follow-ups, or none known.}}

## Related Issue

Refs #{{Owning Issue number}}

Delivery: {{complete or partial}}
