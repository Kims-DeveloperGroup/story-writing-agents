---
name: project-workflow
description: >-
  Root-only, explicit-invocation coordinator that runs the independent Project planning,
  implementation, PR/review, and completion skills through the full in-scope lifecycle.
---

# Project workflow

Use this skill only when the user explicitly invokes `$project-workflow`. Only the root agent
may load or execute it; never delegate its GitHub operations or lifecycle authority. A natural
language request to implement, open a PR, or continue does not invoke this skill by itself.

Invocation authorizes the root to complete the full in-scope lifecycle without pausing for
step-by-step approval: Issue/Project planning, native relationships, Development-linked branch
and worktree, staging, commit, push, PR, review rounds, gated squash merge, closure,
Project completion, and safe cleanup. The authority ends at the accepted scope and never
covers force operations, bypassed protections, unrelated work, Project-schema changes,
dependency-policy exceptions, or destructive cleanup that lacks verified recoverability.

Follow [GITHUB_WORKFLOW.md](../../../GITHUB_WORKFLOW.md),
[COMMIT_POLICY.md](../../../COMMIT_POLICY.md), and
[DEPENDENCY_POLICY.md](../../../DEPENDENCY_POLICY.md). Before authoring records, read the
[authoring guide](../github-task-lifecycle/references/issue-pr-authoring.md) and each raw
template. Preserve all visible Issue, PR, evidence, and status-comment headings and semantics.

For design-related scope, apply only this stage's conditional handoff in the
[Figma workflow](../../../docs/design/figma-workflow.md#project-handoffs).
Root decides applicability; ordinary development skips Figma and designer work.
This adds no lifecycle authority or extra approval stage.

## Live agent test environment

When this workflow tests a real Story agent call, use model `gpt-6.1-sol` with
reasoning effort `low`. Confirm the selected settings before the call and record
the actual model and effort with the test evidence. If the combination is
unavailable or its use cannot be verified, record the cause and leave the
affected criterion unverified; do not count a substitute model as a pass.

This constraint does not change Story's default settings, deterministic tests,
or the selection of development requirements analysts and PR reviewers. Run actual
agent calls and actual client scenarios directly when verifying them locally, and stop
the owned run when done. Follow the existing provider authorization and source
requirements for live calls.

## Coordinate the stages

Load each independent skill when its stage is reached. The active invocation supplies the
root's full-lifecycle authority; no separate stage invocation or approval checkpoint is needed.

| Order | Skill | Required handoff before continuing |
| --- | --- | --- |
| 1. Plan | [project-plan](../project-plan/SKILL.md) | [Requirement Gate](../../../GITHUB_WORKFLOW.md#requirement-gate) result, applicable specification baseline, detailed Issue plan, passed Planning Gate, and verified specification publication when required. |
| 2. Implement | [project-implement](../project-implement/SKILL.md) | Verified accepted change, coherent commits, and normal push. |
| 3. PR/review | [project-pr-review](../project-pr-review/SKILL.md) | Verified review closure and passing current required checks/approvals. |
| 4. Integrate/close/cleanup | [project-complete](../project-complete/SKILL.md) | Verified integration/closure and safe cleanup, with preserved state reported. |

Revalidate existing handoff evidence when resuming; reuse verified records/resources instead
of duplicating them. The detailed implementation plan lives in the owning Issue's
`## Implementation plan` section. A standalone `$project-implement` invocation may prepare
missing planning prerequisites directly; the coordinator still keeps the four stages explicit.

At each handoff, carry the applicable specification baseline, any published feature requirements and linked work environment, and a concise account
of the current result, material changes since
the prior handoff, remaining criteria or blockers, and the next owner/action. Link the
owning Issue for scope and the relevant Evidence for provenance instead of repeating
the full plan, policy, or execution log. Apply the authoring guide under the active stage's
authority; this introduces no additional stage or approval checkpoint.

Stop dependent writes for material ambiguity, scope expansion, blocked prerequisites, or
missing exceptional authority. Do not advance past an unmet stage gate or claim completion
while required work remains. Report the exact owner/action and preserve successful state.
The workflow does not override Codex Plan Mode's read-only restriction.
