---
name: project-complete
description: >-
  Root-only, explicit-invocation Project completion skill that audits integration readiness,
  manually squash-merges, verifies closure, and performs recoverable cleanup.
---

# Project complete

Use when the user explicitly invokes `$project-complete`, or when the root coordinator loads
it under an active `$project-workflow` invocation. Only the root may load or execute this
skill; never delegate GitHub operations or lifecycle authority.

Invocation authorizes in-scope integration, conditional Issue closure and Project completion, durable
status/evidence records, and safe branch/worktree cleanup after verified integration.
It does not authorize implementation fixes, new review requests, force operations, bypassed
protections, unrelated scope, Project-schema changes, or dependency-policy exceptions.

Follow [GITHUB_WORKFLOW.md](../../../GITHUB_WORKFLOW.md),
[COMMIT_POLICY.md](../../../COMMIT_POLICY.md), and
[DEPENDENCY_POLICY.md](../../../DEPENDENCY_POLICY.md). Before authoring records, read the
[authoring guide](../github-task-lifecycle/references/issue-pr-authoring.md) and each raw
evidence/status template being used. Preserve all visible headings and meanings.

For design-related scope, apply only this stage's conditional handoff in the
[Figma workflow](../../../docs/design/figma-workflow.md#project-handoffs).
Root decides applicability; ordinary development skips Figma and designer work.
This adds no lifecycle authority or extra approval stage.

## Integrate and close

1. Verify the owning Issue's accepted scope/detailed plan, Project item, accepted base,
   PR/current head, native Development links, and verified review closure. Record or revalidate
   the planning gate. Missing prerequisites stop dependent writes and identify the owner/action;
   do not automatically invoke another stage. Resume an already merged PR at post-merge
   verification instead of attempting integration again.
   Before any closure transition, classify the PR as completing or partial against every
   remaining acceptance criterion of the owning Issue and evidence already integrated on the
   accepted base. Review closure, mergeability, or an Issue keyword alone does not prove
   completing delivery. A partial PR may integrate within its accepted scope, but cannot
   close unfinished work or move it to `Done`.
2. Immediately before integration, recheck accepted base, current head, changed behavior since
   provider review, every review thread/blocking finding, applicable CI evidence, enforced
   required approvals/checks, and mergeability. If fresh verification or review fixes are needed, stop integration and report
   the action needed from PR/review. Do not enable auto-merge or merge queue.
   Run the [acceptance preflight](../../../GITHUB_WORKFLOW.md#acceptance-gate) on
   the current PR and use its checked head as the squash merge guard.
   Confirmed Actions non-execution may use complete passing local CI and root-recorded review
   closure under the canonical [fallback](../../../GITHUB_WORKFLOW.md#actions-non-execution-fallback).
   Recheck its exact base/head/checkout and artifacts. It never satisfies an enforced hosted
   check or required approval by itself; keep failed hosted records visible and stop if those
   gates remain unmet.
3. Manually use GitHub **Squash and merge**. Include the owning Issue number in the squash
   commit. Never bypass protection or treat historical/stale checks as a current pass.
4. Verify the merged SHA on the target, Development links, and remote branch disposition.
   When applicable, confirm the merged code, documented specification, and accepted criteria
   agree, and link the permanent document revision under the
   [baseline policy](../../../GITHUB_WORKFLOW.md#design-and-specification-baseline).
   Only a completing delivery with every remaining owning-Issue criterion satisfied may
   close that Issue and move its Project item to `Done`; verify the resulting closure and
   milestone disposition. Record completion evidence and rerun the Issue preflight against
   the integrated work before closing. After partial integration, keep the Issue open and its Project
   item `In progress`, and record remaining criteria and their owner/action. A child PR never
   closes its parent; parents close only after all required children are integrated.
   Keep failed checks visible and repair authorized post-merge record updates without
   repeating successful operations.
5. Post or update preserved status/evidence templates when a durable record is useful,
   such as when integration, closure, remaining criteria, or a blocker materially changes
   the assessment. State whether the delivery is completing or partial, what is integrated,
   what remains, and the responsible next action. Keep detailed validation and reconciliation
   history in Evidence and link it without erasing earlier failures or unresolved limitations.

## Clean up and finish

1. Inventory worktree, branch, HEAD, porcelain, PR/Issue state, integration, recoverability,
   and cleanup authority. Preserve resources needed by an unfinished owning Issue and
   parent/release worktrees until their integration completes.
   Preserve client screenshots and verify removal of the owned worktree environment under the [environment policy](../../../GITHUB_WORKFLOW.md#delivery-worktree-environment).
2. Remove only a clean, integrated worktree without force. Delete local and remote branches
   separately only after their state and recoverability are verified. Never reset, clean,
   rebase, force-push, or force-remove to manufacture safe cleanup.
3. Preserve unexpected changes or unverified resources, and report the exact recovery owner
   and next action. Verify absence of resources actually removed; do not claim cleanup passed
   for preserved resources.
4. Start with the verified completion or partial-integration result and any unfinished
   acceptance criteria. Summarize Issue, Project, PR, current base/head, merge SHA,
   review/integration/closure verification, milestone and branch disposition, cleanup,
   and residual follow-ups. Report partial failures and preserved state explicitly.
   Codex Plan Mode remains read-only.
