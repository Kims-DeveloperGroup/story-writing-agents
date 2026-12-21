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
| `requirements_analyst` | Read-only requirements discovery and specification during Project planning. | Technical implementation design, direct user handoff, repository or GitHub writes. |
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

## Accepted specification handoff

Root reads the owning Issue's accepted baseline and the applicable requirements
before planning or assigning dependent work. Use the pinned feature document or
accepted Issue snapshot and its linked sources. Identify the exact revision and
the relevant requirement IDs or sections, scenarios, and mapped Issue acceptance
criteria. The specification revision is separate from the source revision in
`identity`. Preserve the scope of the owning Issue when a specification covers
other work.

For an assigned `runtime_implementer`, `test_engineer`, or `designer`, include
the pinned reference and applicable requirements in `upstream_decisions` and
their mapped criteria in `acceptance`. Use `design_context` for the existing
Figma references and visual criteria when applicable. The assigned specialist
reads the relevant material before work, then cites the revision and applicable
IDs or sections in `findings` and ties results to criteria in `evidence`. Report
affected or unverified criteria in `risks`. Root checks those results against
the accepted baseline before accepting verification or closing criteria.

If the specialist cannot open a reference, root supplies the relevant excerpt
from the same verified revision with its provenance. Report material omissions,
conflicts or revision mismatches to root and defer the affected decisions,
changes or verdicts until they are resolved. Continue independently scoped work.
If the approved baseline changes, root sends the new revision and affected
criteria to assigned specialists, rechecks only affected work and evidence,
and preserves the revision attached to previous observations. A draft may
inform exploratory analysis and must be identified as such in its results.

For work where the [baseline policy](../../../GITHUB_WORKFLOW.md#design-and-specification-baseline)
allows a short Issue specification or an omission, provide that accepted Issue
scope and criteria and the rationale when applicable. Assignment criteria,
role ownership, and lifecycle authority follow their existing rules.

## Requirements discovery handoff

At entry to authorized planning, root checks the request, current behavior, existing
decisions and the applicable specification. Apply this policy in project-plan,
the coordinator's Planning stage, and direct implementation's planning preparation.
A valid accepted specification is reusable. Call the analyst for a new feature
without one. Select the `requirements_analyst` profile explicitly. For major changes to an existing feature or cross-feature policy,
root judges impact and unresolved product choices. Skip automatic calls for
clear fixes, internal refactors, routine docs/configuration and tests. Follow
the user's explicit call or skip preference during planning. Root resolves
material requirements even when it skips delegation. Finish delegated discovery
before planning implementation. Later delivery stages reuse the accepted work.

Use analysis mode and a single role thread per discovery, reusing it as answers
arrive. Send scope, current behavior, decisions, issue context, applicable
specification and the project [skill](../requirements-discovery/SKILL.md).
Root retains actual assignments, submissions, findings, replies and relayed user
choices in the conversation under the [history policy](../../../GITHUB_WORKFLOW.md#requirements-discussion-history).
Track independently decidable topics, including major proposals accepted without
changes, and keep their review rounds and requirement IDs together. This adds no
provider response fields or analyst GitHub authority.
The analyst owns discovery and drafting throughout. Root relays the next material
question, alternatives and their impacts to the user, and relays the decision
back to the analyst. Use the existing packet; place draft/version and RC results
in findings, and unresolved items in risks and next_action. Use readable Markdown.

The analyst submits the evaluated version and its RC dispositions. Root checks
that same version against user decisions, consistency, feasibility of planning
and observable acceptance criteria. Include the RC ID, affected requirement or
scenario, and material impact with each finding. Batch first-round findings.
Round 2 checks fixes and
consequences. Round 3 checks residual issues. Count each root review and reply;
the count survives draft revisions and resumption. Exclude discovery dialogue
and analyst self-assessment. Stop reviewing as soon as both accept the same version.

Resolve differences from existing decisions when possible. Leave implementation
choices to implementation planning and record out-of-scope proposals separately.
After round 3, root asks the user to decide remaining product disagreements one
at a time, explaining options, impacts, the disagreement and recommendations.
The user decision prevails. Both agents check its incorporation in the same
version, without opening another review round.

Record COMPLETED after agreement or verified incorporation of all user rulings.
Record NEEDS_INPUT for a material pending decision and SUSPENDED when the user
stops or defers the work. Preserve the draft reference and version, decisions,
questions and round count for resumption. Defer dependent plan finalization while a material question
remains. These states describe collaboration; Project status follows repository policy.
Root uses those states to publish the history at agreement or suspension, defers
publication during NEEDS_INPUT, and preserves the existing comments on resumption.
Use the canonical policy for templates, missing Issues, truncation and nonblocking
publication recovery. Discovery and review counting rules above remain applicable.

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
