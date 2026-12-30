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
| `webkit_client_tester` | Selected real Story window scenarios on macOS; screenshots and behavioral observations. | Product edits, suite ownership, GitHub operations or production installation. |
| `response_schema_reviewer` | Required read-only review and simplification proposals for structured agent responses and related discussions. | Implementation, test ownership, or GitHub lifecycle operations. |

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

## WebKit client handoff

Call `webkit_client_tester` when the user explicitly requests client testing or
an accepted criterion needs the actual product WKWebView DOM and bridge
(for example opening or saving a document). Select only the named
or affected scenarios. Keep canonical tests and independent design QA under
their existing owners. Use only background DOM actions in the real product
WKWebView. Record actual OS input, native picker, IME and native focus criteria
as outside this client tester's coverage. Stable scripted scenarios must use
the same background DOM interface.

In the existing packet, give the pinned specification and SC/FR/AC IDs, start
state, exact user actions and input method, expected observations, PNG checkpoint,
candidate identity, absolute executable, disposable workspace/config paths,
evidence destination and time budget. Where an older specification lacks an SC
entry, map its accepted actions and outcomes to the same fields. Root prepares
the [worktree environment](../../../GITHUB_WORKFLOW.md#delivery-worktree-environment).
Run each assigned scenario once per candidate; reuse applicable evidence and
repeat only when an affected input changes or the user explicitly requests it.
Root checks the PNG and any independent file or Git observation, attaches the
evidence to the criterion and routes a mismatch to its owner. Missing capture or
host access leaves the criterion unverified. Keep verified artifact links
reachable after cleanup.

**Background DOM execution.** Prepare a private `mktemp -d` run directory with a
ready synthetic Story workspace at `workspace`. Verify it can be opened before
launch. From the worktree use its absolute Python and
[scripts/story-dom.py](scripts/story-dom.py) with RUN as the first argument.
`RUN launch` executes the candidate CLI using a temporary copy of the host
with local DOM instrumentation. Product HTML, JS, styles, the Python bridge,
and the production host file stay intact. Only the temporary host uses
accessory activation, an un-ordered window and an explicit unsupported native
picker response. The launch isolates HOME, XDG config and executable lookup. Use `RUN eval 'EXPRESSION'` to inspect rendered state
or operate an observed, visible, enabled element using its DOM handler. Wait for
the resulting state; take a snapshot with `RUN eval 'OBSERVATION' --capture`.
For a specified CSS viewport, launch with `RUN launch --viewport WIDTHxHEIGHT`
(for example `--viewport 650x740`). Omit the option for the existing default.
Every response reports the measured CSS viewport and requested size; the helper
rejects mismatches and unsafe host state before running a DOM command. Record
the measured viewport with each capture, independently of PNG pixel dimensions.
The response identifies the actual WKWebView PNG and native host state
(`active`, `key`, `visible` must all be false). Copy the PNG outside the run.
Treat `unsupportedNativeAction` or unexpected host state as blocked. Never
activate or raise the window, synthesize global input, or open a native picker.
A DOM click establishes the handler and resulting state; it cannot certify
OS hit testing, keyboard dispatch, native focus or IME.

## Accepted specification handoff

Root reads the owning Issue's accepted baseline and the applicable requirements
before planning or assigning dependent work. Use the pinned feature document or
accepted Issue snapshot and its linked sources. Identify the exact revision and
the relevant requirement IDs or sections, scenarios, and exact source AC IDs or sections
mapped to individual Issue acceptance criteria. Preserve distinct input methods, expected
outcomes and independent judgments in each assigned criterion and its evidence. The
specification revision is separate from the source revision in `identity`. Preserve the scope of the owning Issue when a specification covers
other work.

For an assigned `runtime_implementer`, `test_engineer`, `webkit_client_tester`, or `designer`, include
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

At entry to authorized Planning, root runs the
[Requirement Gate](../../../GITHUB_WORKFLOW.md#requirement-gate) to determine the
specification path, analyst route, and decision authority. Use the same handoff
in project-plan, the coordinator's Planning stage, and direct implementation's
planning preparation. Reevaluate affected decisions on product scope changes or
user-reported acceptance failure during delivery. Follow the user's explicit
call or skip preference. Call `requirements_analyst` for new or changed
product behavior or acceptance-failure reopening. Reuse an accepted specification
that covers the current scope with no pending decision or acceptance failure.
Skip a defect correction only when existing expected behavior and observable criteria
cover it, and skip automatic calls for work without product behavior impact.
Record the applicable existing criteria or no-impact rationale for a skip. Apply
the Requirement Gate's decision authority before starting new discovery. When the
user has not previously made or been asked for a delegation choice for this task,
send one nonblocking question and proceed with the user as decision owner.
Delegated decision authority leaves the discovery and review obligations in effect.

Use analysis mode and one role thread per discovery. Before the initial call, root reads
the [five-option selection table in FR-03](../../../docs/project-workflow/requirements-analyst.md#모델과-추론-수준-선택),
evaluates the whole discovery scope and chooses the first matching option from top to
bottom. Apply the higher option when conditions overlap or the boundary is uncertain.
Before the initial call, share the chosen option, exact model ID, reasoning effort,
and selection reason with the user. Proceed with that combination after sharing it.
In the Codex `spawn_agent` call, set `agent_type="requirements_analyst"`,
`model` to the selected exact model ID, `reasoning_effort` to the selected effort and
`fork_turns="none"`. Keep the selected combination on the same thread when resuming;
evaluate again for a new independent discovery. If the selected combination is unavailable
or the call fails, apply the existing analyst failure procedure below.
Record the option, model ID, effort and reason at the call and in the owning Issue under
[Planning discovery verification](../../../GITHUB_WORKFLOW.md#planning-discovery-verification).

Send scope, current behavior,
existing decisions, issue context, applicable specifications and the project
[requirements-discovery skill](../requirements-discovery/SKILL.md).
Root finishes its own initial discovery list before viewing the analyst's new list.
Supply the same evidence to the analyst and request its initial list and priority
topic, withholding root's new list until the analyst returns its own. A material
question about the handoff belongs in that priority topic. Start a fresh analyst context
without the root's new list; do not
claim independent lists if they were exposed before being completed. The analyst integrates both lists,
identifies missing, duplicate or over-grouped decisions, and owns the evolving list,
topic investigation and drafting. Root verifies the unified scope and disposition of
each initial entry. Reuse prior agreed decisions with their evidence.

Discuss one independently decidable material policy at a time. Group dependent
criteria with their decision. The analyst checks the initial and later root requests
against current behavior, agreed decisions and scope. When a vague term, unsupported
assumption, scope boundary, conflicting decision, or omitted exception changes the
observable outcome or acceptance, the analyst asks root one focused question. Include
a concrete case or counterexample, how interpretations differ, and relevant evidence.
Use existing decisions where they resolve the case. Keep material unresolved questions
open while other independent work can proceed.

The analyst proposes a scenario, options where useful, impacts and a recommendation.
Root independently evaluates behavior, exceptions, consistency, and acceptance.
Root responds with the applicable evidence, a reasoned choice
or finding, or the decision to ask the user. The analyst checks that the reply resolves
the case and confirms incorporation before closing the topic. Root uses
existing decisions or the explicit authority recorded by the Requirement Gate.
If a new decision is outside that authority, relay one user decision question
and the answer with its conditions. Count one root review and
analyst reply per topic, at most two rounds; stop upon agreement. Outstanding
disagreement after round 2 goes to the user even under delegation. Confirm the
ruling's incorporation without a third topic round.

Apply the [derived-topic criteria](../../../docs/project-workflow/requirements-analyst.md#fr-20-파생-쟁점-통제)
to necessary omissions and targeted improvements. An improvement may advance an agreed
goal even if the baseline works. The analyst connects it to the originating decision
and explains the observable benefit, smallest change and added burden within the
agreed scope. Use existing decisions where they cover the case. Add an independent
derived topic to review when both agents agree it needs exploration. If the scope
boundary is unclear, resolve it through a focused question. Defer candidates with
unsubstantiated benefit or impact. Send actual scope expansion through existing
scope-change procedures.

Exploration agreement opens a proposal. Adopt it only after an authorized decision
under the Requirement Gate, then link independent behavior to its acceptance criteria.
Record the reason for adoption, rejection or deferral in the existing topic record.
Address prerequisites within the current topic and defer independent derived topics
until it closes. Disputes over a necessary decision remain open for resolution within
the existing topic and user decision procedure. Preserve topic identity and round
counts across reclassification, revisions and resumption. Leave technical
implementation choices to planning.

The analyst maintains topic states (UNEXPLORED, IN_DISCUSSION, NEEDS_INPUT, AGREED,
REUSED, EXCLUDED or DEFERRED). Only the final four permit discovery completion.
It declares discovery complete with the unified list disposition and DC-01–07
evidence from the [requirements](../../../docs/project-workflow/requirements-analyst.md#fr-21-탐색-완료-선언과-검증).
Root verifies this declaration and sends back specific missing work; request a
missing declaration. Proceed to final specification drafting only after root
accepts discovery coverage. Use findings for the lists, material questions and
replies, proposal dispositions, draft/version, and DC and RC results. Use risks for
open topics and next_action for the next question or step.
No provider response fields are required. Root preserves the actual work messages
and decisions under [history policy](../../../GITHUB_WORKFLOW.md#requirements-discussion-history).

The analyst submits the evaluated version and RC-01–10 dispositions. Root checks
that same version against user decisions, consistency, feasibility of planning and
observable acceptance criteria. Include the RC ID, affected requirement or scenario,
and material impact with each finding. Batch round 1 findings, review fixes and
consequences in round 2, and residual issues in round 3. Count each root review and
reply; preserve the count across draft revisions and resumption. Keep this count
separate from topic discovery and self-assessment. Handle new in-scope requirements
and omissions found during specification review within these three rounds. Stop
reviewing as soon as both accept the same version.
After round 3, ask the user to resolve remaining product disagreements one at a time,
with options, impacts and recommendations. Both agents verify incorporation in the
same version without another review round.

For analyst call failure, retry a transient delivery error once; report persistent
or nontransient failure and ask the user to select recovery/resumption, root
substitution using the project requirements-discovery skill, or suspension. Do not
infer substitution from delegated product decisions. Preserve prior decisions and
counts, identify actual participants and any approved exception or single-agent
assessment. Do not invent dialogue or bilateral evidence.

Record COMPLETED after agreement or verified incorporation of all user rulings.
Record NEEDS_INPUT for a material pending decision or fallback choice and SUSPENDED
when the user stops or defers. Preserve scope, list disposition, draft version,
decisions, questions and round counts for resumption. Defer dependent plan
finalization while material decisions or required discovery work remain. These states
describe collaboration; Project status follows repository policy. Apply the
[Planning discovery verification](../../../GITHUB_WORKFLOW.md#planning-discovery-verification)
and history policy; local recording, advisory validation or publication failure
alone adds no gate.

## Agent response schema review

Root assigns `response_schema_reviewer` whenever work changes or can affect
structured response behavior, or when a discussion asks about that behavior.
This covers provider requests, response prompts and schemas, validation and
decoding, and prerequisite, repair, or fallback paths that affect the response.
Apply the rule to read-only design, diagnosis, and explanation. Subagents that
find an indirect impact report it to root for routing.

Apply the [response schema review policy](../../../docs/project-workflow/response-schema-review.md).
Use `mode = review` and read-only ownership. Include the question or current
diff, affected providers, versions and stages when known, and available
schema, guide, validator, and example evidence in the existing packet. For
a concrete comparison, include baseline and candidate identities, current
offers, and comparable provider requests and settings. Include existing
phase, handoff, authority, and call-budget evidence when comparing flows.

Ask the reviewer for required fixes and for a scoped simplification proposal or
a reason to retain the current shape. Use the existing `findings`, `evidence`,
`risks`, and `next_action` fields to distinguish findings, measured or
unverified benefits, and the next owner's action. Root decides whether to
adopt a proposal, accounting for whole-flow effects when splitting calls.

Wait for the specialist's findings before concluding the discussion or marking
implementation complete. For implementation, review the actual candidate and
recheck relevant changes since the last review. Reuse reviews for identical inputs.

Root requires official evidence for the affected provider surface, schema
enforcement of validator-required keys and values, and a reachable action
path with guidance or enforcement for every required prerequisite. Resolve
failed criteria, including applicable limits and authority checks, before
completion. Optimization opportunities are recommendations. If the specialist
result is unavailable or a material dependency lacks official support evidence,
keep the affected implementation incomplete and disclose verified facts and
gaps in discussion. Policy and development-profile changes use static checks
and applicable synthetic review scenarios. Actual schema producer, provider
projection, or pattern changes use the final-schema checks and native
verification in [TEST_POLICY](../../../TEST_POLICY.md#provider-schema-changes).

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
