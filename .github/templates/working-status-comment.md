<!--
Read the authoring guide and this complete raw source before preparing a meaningful progress,
evidence-linked update, blocker/decision, or completion comment:
../../.agents/skills/github-task-lifecycle/references/issue-pr-authoring.md

Lead with the conclusion and practical effect. Distinguish implementation, verification,
review, and integration. Report changes since the previous relevant record; on the first
report, identify the starting state. Preserve necessary detail through links and details
blocks instead of deleting requirements, removing spaces, or compressing unrelated claims.

A parent report summarizes delivered child outcomes, remaining dependencies, and shared
risks. A child report explains its own criteria, implementation, verification, and next
action. Link the child evidence rather than copying the entire child report into the parent.

Use only observed facts. Do not run checks, create Issues/PRs, request approval, or start a
review round merely to fill this template. Apply existing authority and verification rules
when substantive work requires those actions. A comment does not update native Project state.
Keep protocol-constrained review triggers and machine markers in their exact canonical form.
Write the report's prose in the language requested by the authoring task.

Remove this instructional comment and all placeholders before publication. Preserve all six
visible headings and their meaning. The optional metadata details block may be omitted when
it adds no relevant information. Keep material failures, uncertainty, and decisions visible.

For delegated test impact review, include the test engineer's initial plan and reviewed
change and execution scope under Current status and What remains. Record material scope
changes, their reasons, and observed results under What works now. Identify reruns and
reusable evidence under What remains and link the analysis under Evidence links.
-->

## Current status

**Conclusion:** {{Lead with the current stage and the result that matters to the reader. Distinguish implementation, verification, review, and integration completion; state incomplete or blocked status explicitly.}}

**Scope:** {{Identify the Issue, behavior, or verification scope and the observed short head SHA when it affects the conclusion. Label historical scope explicitly.}}

## What works now

- **Changes since the previous report:** {{Describe the changes and their effect. For the first report, identify the starting state. Do not repeat the entire existing plan.}}
- **Observed results:** {{Report the actual result for each relevant scenario. Distinguish implemented behavior from executed verification. Identify each number's population, unit, denominator where relevant, and observation scope; link the evidence.}}

## What remains

{{Identify unmet acceptance criteria and unexecuted, failed, or unestablished verification. Explain their effect on current use, dependent work, or integration. In a completion report, distinguish this delivery's remaining work from the parent's later work.}}

## Blocker or decision

**Blocker:** {{State the cause, impact, unblock condition, and owner, or state that there is no current blocker.}}

**Decision requested:** {{State none, or identify the actual decision, why it is needed, options and recommendation, and decision owner. Do not request new approval for routine work already covered by existing authority and policy.}}

## Next step

{{Name one owner or role, the next concrete action, and the condition it resolves. If no further action is needed, say so and link only relevant subsequent work.}}

## Evidence links

{{Provide descriptive links matched to the main claims. Label partial, historical, private, or inaccessible scope. When applicability changes, identify the affected claims as Valid, Partially valid, Superseded, Excluded, or Not established and link the current assessment. These descriptive labels are separate from pass/fail: Excluded means unusable for the named decision, while Superseded does not erase a historical observation.}}

<details>
<summary>Supporting traceability information, when relevant</summary>

{{Provide full SHAs, hashes, exact identifiers, environment details, or administrative state needed for reproduction or traceability. Keep the main conclusion, blockers, and requested decisions outside this block. Link extensive tables and execution ledgers in Evidence.}}

</details>
