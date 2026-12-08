---
name: subagent-routing
description: >-
  Route and validate scoped development subagents for clear parallel gain or specialized
  runtime, test, design, and response-schema work. Excludes story-runtime agents
  and root-only GitHub workflow.
---

Root handles requirements, workflow/general documentation, GitHub orchestration,
integration, and small changes. Delegate only when work can proceed independently with clear time/budget gain or
needs the specialized owner below. Do not delegate deterministic commands, create a generic
reviewer role, or split one file across owners.

| Role | Use for | Never use for |
| --- | --- | --- |
| `runtime_implementer` | Production/configuration implementation; modularity decisions and review; module-index updates. | Tests or root-only GitHub operations. |
| `test_engineer` | Runtime-test design/edit/run/coverage; regression reproduction and diagnosis. | Production edits or documentation ownership. |
| `designer` | Assigned Figma/UI/design-system work and design documents; read-only design analysis/review. | Production/configuration/test edits, workflow/general docs, GitHub lifecycle operations. |
| `response_schema_reviewer` | Required read-only review of structured agent responses and related discussions. | Implementation, test ownership, or GitHub lifecycle operations. |

Use `designer` only after Root identifies design work under the
[Figma workflow](../../../docs/design/figma-workflow.md). General development and
output-preserving refactors skip that role and Figma discovery. For design/UI
implementation, assign read-only QA to a designer who did not author the approved
design or implement the UI. Root owns the corresponding PR checklist and routes
reported mismatches and rechecks. Use the existing `acceptance` and `evidence`
fields to carry the same visual criterion IDs between designer, runtime implementer,
and test engineer, with the approved values, candidate identity, and applicable evidence.

Prefer one subagent for a cohesive slice. Parallelize runtime and test analysis only when they
do not write the same inputs. Reuse the same role thread while its context and identity remain
valid.

Before work, the child confirms role, mode, repository, worktree, branch, base/HEAD ancestry,
exclusive targets, and disposition. One owner edits each file. Never reset, checkout, clean,
revert, or overwrite another owner's changes. Pause on scope expansion, ownership conflict,
unexpected boundary impact, or identity mismatch.

Use a concise packet:

| `task_packet` | Required content |
| --- | --- |
| `mode` | `analysis`, `implementation`, or `review`. |
| `objective` | Concrete outcome. |
| `scope` | Included and excluded targets. |
| `acceptance` | Observable criteria and compatibility constraints. |
| `ownership` | Read-only or exclusive files/responsibilities. |
| `gates` | Planning, modularity, and accepted decisions. |
| `identity` | Repo, worktree, branch, base/HEAD, and `remove_after_integration|retain_with_reason|authorization_required`. |
| `verification` | Authorized static/runtime checks, evidence shape, and budget. |
| `design_context` | Required only for designer: target IDs/ownership, contracts/source, comparison baseline, allowed operations, Figma session, and evidence under the Figma workflow. |
| `upstream_decisions` | Stable facts the child may rely on. |
| `stop_conditions` | Conflicts or decisions that return control to root. |

Require a concise result:

| `result_packet` | Required content |
| --- | --- |
| `outcome` | Completed, stopped, or blocked state. |
| `findings` | Decisions, changed files, and boundary/index consistency. |
| `changed_inputs` | Relevant source, tests, fixtures, config, policy, docs, or environment. |
| `evidence` | Exact checks, IDs/outcomes when runtime tests ran, duration, identity, and cleanup/recoverability. |
| `risks` | Residual ambiguity, blocker, or proposed expansion. |
| `next_action` | Owner and concrete next step. |

Root validates the packet and diff before integration. Retry only a transient delivery failure
once; never retry a policy, capability, identity, schema, or scope conflict. Preserve possible
writes and resume the same thread after a safe interruption.

## Agent response schema review

Root assigns `response_schema_reviewer` whenever work changes or can affect
structured response behavior, or when a discussion asks about that behavior.
This covers provider requests, response prompts and schemas, validation and
decoding, and prerequisite, repair, or fallback paths that affect the response.
Apply the rule to read-only design, diagnosis, and explanation. Subagents that
find an indirect impact report it to root for routing.

Use `mode = review` and read-only ownership. Include the question or current
diff, affected providers, versions and stages when known, and available
schema, guide, validator, and example evidence in the existing packet.
Wait for the specialist's findings before concluding the discussion or marking
implementation complete. For implementation, review the actual candidate and
recheck relevant changes since the last review. Reuse reviews for identical inputs.

Root requires official evidence for the affected provider surface, schema
enforcement of validator-required keys and values, and a reachable action
path with guidance or enforcement for every required prerequisite. Resolve
failed criteria before completion. If the specialist result is unavailable or
a material dependency lacks official support evidence, keep the affected
implementation incomplete and disclose verified facts and gaps in discussion.

## Test impact handoff

For work covered by the [test impact review](../../../GITHUB_WORKFLOW.md#test-impact-review),
the root uses the existing packets with `mode = analysis`:

For package impact review, the assigned `test_engineer` follows
[`$test-shard-impact`](../test-shard-impact/SKILL.md) and uses the same analysis
artifact as CI. The root includes the test plan, the initial change and execution
scope, and material scope changes in the working-status report before the
next related normal run.


- Before the first code edit, put the accepted base in `identity` and the
  planned symbol, contract, and fixture changes in `upstream_decisions`.
  In `findings`, map each relevant change through its actual consumers to the
  exact existing test IDs to update or retain and run. Record the reason for
  each disposition and the first normal selection. Put unresolved coverage in
  `risks`.
- For the first runnable candidate, provide the actual diff from the accepted
  base. For later checks, batch changes since the last reviewed state, including
  review fixes. Include HEAD and a reproducible reference to the staged and
  unstaged diff and in-scope untracked contents in `identity`. Identify the
  previous analysis in `upstream_decisions`. Report the reviewed state in
  `changed_inputs`, revised test dispositions and exact IDs in `findings`,
  and unresolved inputs or coverage in `risks`.
- When shared fixture or test import dependencies change, use the read-only
  `PYTHONPATH=src python -m tests.runner.owner_map` check. When imports, module
  ownership, or exports change, compare the affected graph and public-surface
  assertions. The root routes fixes to the assigned owners, compares the
  resulting usage map with the existing `tests.runner list` output, and confirms
  the smallest valid normal selection with exact IDs before execution.
- Reuse prior findings for identical verification inputs. When relevant
  inputs change, reconcile the delta before the next related normal run,
  including after code review fixes. Keep the existing verification commands,
  report paths, budgets, and assignment boundaries in `verification`.
