# GitHub Workflow Policy

This policy governs tracked work and supplements [AGENTS.md](AGENTS.md),
[COMMIT_POLICY.md](COMMIT_POLICY.md), and [DEPENDENCY_POLICY.md](DEPENDENCY_POLICY.md).

Use [`$github-task-lifecycle`](.agents/skills/github-task-lifecycle/SKILL.md) for normal tracked work.
Explicit Project-stage and full-workflow invocations use the root-only skills below.

## Authority

Code, tests, and docs define behavior; Issues define scope, completion, and native Requirement;
Project fields hold Size/Iteration/Status; PRs hold the diff, review, and evidence.
Read-only inspection is always allowed.
Outside explicit Project-skill invocation, each mutating GitHub or Git delivery step needs
its own authority as described by `$github-task-lifecycle`. Natural language implementation,
planning, review, or continuation requests do not implicitly invoke a Project skill.

Explicit invocation authorizes the root to complete the named stage within accepted scope
without repeated approval. The root coordinator may load stages under its existing authority.
Subagents cannot load these skills or receive their GitHub/lifecycle authority.

| Invocation | Authorized work | Stop point |
| --- | --- | --- |
| [`$project-plan`](.agents/skills/project-plan/SKILL.md) | Issue/Project planning records and native relationships, plus [specification-only Git work](#planning-specification-publication) after the gate when needed. | Verified Planning completion, including required specification publication. |
| [`$project-implement`](.agents/skills/project-implement/SKILL.md) | Necessary Issue/Project preparation, linked branch/worktree, implementation, verification, staging, coherent commits, and normal push. | Verified committed/pushed change, before PR creation or external review requests. |
| [`$project-pr-review`](.agents/skills/project-pr-review/SKILL.md) | PR/review records, managed review requests, scoped local branch/worktree restoration for the existing linked PR branch, in-scope fixes, verification, commits/pushes, and reconciliation. | Verified review closure, before integration. |
| [`$project-complete`](.agents/skills/project-complete/SKILL.md) | Final integration audit, manual squash merge, closure, Project completion, durable records, and safe cleanup. | Verified completion with preserved residual state reported. |
| [`$project-workflow`](.agents/skills/project-workflow/SKILL.md) | All four stages in sequence. | Full in-scope lifecycle completion. |

Standalone stages do not automatically advance to another stage. Direct `$project-implement`
invocation includes preparing missing planning prerequisites: it requires neither a prior
`$project-plan` invocation nor separate approval of the prepared plan. This does not waive
readiness, dependency, verification, or protection gates. Scope expansion and missing material
requirements require a decision; routine in-scope planning preparation does not.

No invocation authorizes unrelated work, force operations, bypassed protections,
Project-schema changes, dependency-policy exceptions, or destructive cleanup without verified
recoverability. Project-schema changes and unrelated scope always require a maintainer decision.
Codex Plan Mode remains read-only regardless of skill invocation.

## Browser access

Use Ego Browser for all web browser operations in the Project workflow, including
GitHub web UI inspection, settings, form changes, and browser-based verification.
Keep using the existing CLI and API paths for operations they support. Follow the
[Figma desktop access policy](docs/design/figma-workflow.md#desktop-access) for Figma work.

Before each browser task, load the `$ego-browser` skill supplied by the installed
Ego Lite application, run `ego-browser skill`, and follow its complete version-matched
usage guide. Reread it after upgrades, conversation compaction, or when
the guide requires it. Use one TaskSpace per goal, reuse it on resumption, and
verify the signed-in account, target repository/record, and current state before
acting. Verify the result of authorized changes, hand off control for login or
other user-required authentication, and finish the TaskSpace according to the
guide after completing the goal. Preserve the user's pages and control.

On access or operation failure, inspect the existing TaskSpace and attempt
recovery there. If recovery fails, stop the dependent browser work, record the
cause, recovery owner and action, and continue independent authorized work.
Never automatically switch to another browser. Existing stage and mutation
authority still governs each action.

## Planning Gate

Record `github_planning_gate=not_required|pending|passed|blocked` with its reason before writes.
A pending gate permits only explicitly authorized Issue/Project planning writes needed to
establish readiness. A blocked gate is read-only. Neither permits branch/worktree creation or
tracked-file edits. Record a passed gate only after required readiness is verified, accounting
for any explicitly approved mechanical exception; never infer an exception or waive unrelated
readiness requirements.

Nontrivial tracked work needs one complete Issue and Project item unless the maintainer
explicitly grants a mechanical exception. Large work needs its known Issue graph before
implementation. Use [Project #1](https://github.com/orgs/Kims-DeveloperGroup/projects/1).
Each executable leaf must have required type/area labels, native Issue Requirement, Size, Iteration,
milestone, owner, accepted base, dependencies, and `Ready` status before first implementation.
Preserve successful mutations and repair missing metadata instead of duplicating records.
New scope repeats the planning gate.

Keep a single delivery unit on its owning Issue. Children are allowed only when at least two
independent, necessary sibling slices are known and created/verified together. Use native
sub-Issues and `blocked by`; never replace them with prose links.

## Planning and Implementation Boundary

Establish the applicable [design and specification baseline](#design-and-specification-baseline)
before writing the implementation plan. Apply the same baseline on each planning entry
point, including direct implementation.

The durable detailed implementation plan belongs in the owning Issue's existing
`## Implementation plan` section, using the raw Issue template. It records affected
components, intended behavior and interface changes, implementation order, relevant failure
cases, and verification mapped to acceptance criteria. Keep `## Implementation summary`
brief and the template's verification section current.

Keep issue-specific decisions, material constraints, exceptions, and the mapping from
planned changes to acceptance criteria explicit. Reference shared workflow and verification
policies instead of reproducing their full text in every Issue. A policy reference or a
generic sequence of inspect, implement, test, and merge does not replace the owning
Issue's detailed plan.

Planning resolves scope, constraints, criteria, and readiness. Run the
[Requirement Gate](#requirement-gate) at the start of Planning through the
[requirements discovery handoff](.agents/skills/subagent-routing/SKILL.md#requirements-discovery-handoff).
Before the Planning Gate passes, write only authorized Issue and
Project records and native relationships. The applicable baseline, detailed plan,
metadata, unblocked dependencies, and Ready status for new work support the gate
decision. Planning completes after the gate passes and applicable specification
publication is verified.

Implementation verifies and reuses the linked branch/worktree when available,
creating them under its existing authority otherwise. It sets In progress at
implementation start. On resumption, preserve the appropriate current status.

`$project-plan` stops at that boundary. `$project-implement` prepares missing planning records
itself and automatically continues after readiness, without loading `$project-plan` or asking
for a separate plan approval. Neither path may bypass a blocked dependency or missing material
scope decision. The other standalone stages validate their prerequisites and report missing
owner/actions instead of automatically executing earlier stages.

### Requirement Gate

At entry to authorized Planning, root reads the request, current behavior, and
existing decisions. Apply the same procedure in standalone Planning, the
coordinator's Planning stage, and direct implementation's planning preparation.
Reevaluate affected decisions on material scope changes or acceptance-failure
reopening. Reuse verified decisions and inquiry history on resumption.

1. **Specification path.** Apply the [specification baseline](#design-and-specification-baseline)
   and determine which document work is needed.

   | Path | When it applies |
   | --- | --- |
   | Create | New durable requirements lack an owning specification. |
   | Update | The accepted requirements in an existing specification change. |
   | Reuse | A pinned approved specification and its applicable criteria cover the requested scope. |
   | Omit | A mechanical change has no material behavior, contract, or design decision. Record the reason and applicable Issue criteria. |

   Recheck the path if discovery changes the applicable requirements.
2. **Analyst and model.** Decide whether to call the analyst separately from the
   document path. Use the [discovery handoff](.agents/skills/subagent-routing/SKILL.md#requirements-discovery-handoff)
   for the call and reuse criteria. For a new call, root selects the model and
   reasoning level from the existing table, shares the selection and reason with
   the user before the call, and proceeds with the selected combination.
3. **Requirements decision authority.** Apply explicit delegation only to the
   named scope. Otherwise record the user as the decision owner. If new
   discovery is needed and the user has not already made or been asked for a
   delegation choice for this task, ask once before starting. Continue discovery
   with the user as decision owner while the answer is outstanding. If a new
   product decision falls outside delegated scope and an existing agreement
   cannot resolve it, ask the user about that decision and defer only dependent
   plan finalization. Apply late delegation to remaining decisions within the
   granted scope and preserve earlier user decisions. Keep the record of the one inquiry across the same
   task's resumption and scope reevaluation. Escalate remaining disagreements
   under the [discovery handoff](.agents/skills/subagent-routing/SKILL.md#requirements-discovery-handoff).

Record the result through [Planning discovery verification](#planning-discovery-verification).
Use the resulting requirements and criteria in the implementation plan and
[Planning Gate](#planning-gate) evaluation. The Planning Gate governs repository
write access. Publish required specifications only under the
[Planning publication rule](#planning-specification-publication).

### Planning discovery verification

Root verifies the [Requirement Gate](#requirement-gate) outcome and the common
[discovery handoff](.agents/skills/subagent-routing/SKILL.md#requirements-discovery-handoff)
evidence before finalizing the implementation plan. In the owning Issue's design subsection
(or boundaries when that subsection is omitted), record the specification path
and rationale, the decision owner and the scope and basis of any explicit delegation,
and any reconfirmation with its actual outcome. Preserve these facts before Issue
creation and carry them into that Issue. Record the applicable
`Requirements discovery: delegated|reused|skipped|root_fallback` and
`Discovery rationale: ...`, `Discovery collaboration: ...`, and
`Discovery evidence: ...` lines. Use the actual collaboration state or
`NOT_APPLICABLE` for reuse or skip. For delegated work, identify the actual
DC-01–07 declaration, root verification, agreed version and RC-01–10 result.
For reuse, skip or user-approved fallback, identify the applicable accepted
criteria, no-impact rationale or explicit user decision and actual assessment.
For each new analyst discovery, root shares the option, exact model ID, reasoning
effort and selection rationale before the call and records the actual invocation.
Include the record in the owning Issue's design subsection with the discovery
evidence, for example
`Requirements analyst: P3 — gpt-6.3-astra / high — writing quality directly affected`.
If the Issue has yet to be created, preserve the call record and add it when authoring
the Issue. Retain earlier selections on resumption and append selections for new
independent discoveries. Record actual failure or substitution alongside the selected
combination. For reuse or skip without a call, record the actual disposition.
Follow the existing record recovery policy on publication failure.
Capture the current outcome before passing the planning gate, without creating
an independent approval checkpoint.

Use the [advisory verification specification](docs/project-workflow/discovery-verification.md)
and run `node .github/scripts/requirements-discovery-check.mjs ISSUE_FILE [SUMMARY_FILE]`
on the available local Issue draft and completed or suspended summary. Use a local
summary prepared from conversation evidence, independent of GitHub publication.
Reconcile reported omissions with the actual conversation. Correct genuinely missing
discovery, declarations or material decisions before dependent plan finalization;
report recording, publication or checker failures and continue when actual agreement
and existing readiness conditions are verified. Do not use a checker result as proof
of semantic quality or independently fabricate missing evidence. Keep the check
advisory during preparation and resumption.

### Requirements discussion history

Root owns the Issue record of delegated requirements discovery. Apply the
[history requirements](docs/project-workflow/requirements-discussion-history.md) and use
[summary](.github/templates/requirements-discussion-summary.md) and
[topic](.github/templates/requirements-discussion-topic.md) templates under the
[authoring guide](.agents/skills/github-task-lifecycle/references/issue-pr-authoring.md#requirements-discussion-records).

During discovery, retain the actual assignment, analyst submissions, root findings,
replies, user decisions or delegated authority, both independent lists, unified topic
dispositions, discovery assessments DC-01–07, specification versions and RC-01–10
assessments, and separate cumulative topic and specification review counts in the conversation. Keep actual
messages distinct from summaries and unavailable sources. Exclude internal reasoning
and sensitive material. Reusing accepted requirements does not require another
analyst call or a fictional reconstruction of previous exchanges.

Treat one independently decidable policy as one topic. Group dependent requirements
and criteria with it, and cross-link independently decidable derived topics. Include
major proposals accepted without disagreement, delegated policy decisions, alternatives,
rejections and deferrals. Wording and typo fixes need no independent topic. Record
who proposed, what root reviewed or accepted, the available reasons, the outcome and
its requirement/criterion impact. Never invent objections or acceptance rationales.

At completion or suspension, root prepares the existing local Markdown summary and
per-topic records together, then publishes one summary comment per discovery and
one comment per topic. Keep all
rounds of a topic in that comment. The summary holds scope, participants, delegation,
version and review history, both initial lists, the integrated topic index and links,
DC declaration and verification, RC results for the assessed version, current disposition and final specification link when available. Topic
comments hold the relevant message excerpts and link back to the summary and related
topics. Put chronological actual work messages in summary details blocks.

| Collaboration state | Publication |
| --- | --- |
| Discovery or review in progress | Collect in the conversation without publishing history comments. |
| `NEEDS_INPUT` | Defer publication until the user decision permits continuation or the user suspends work. |
| `COMPLETED` | Publish the summary and all topics together after agreement. |
| `SUSPENDED` | Publish the discussion so far, unresolved topics and resumption context. |
| Resumed discovery | Preserve earlier exchanges, decisions and rounds. Update the existing comments at final agreement and add only newly decided topics. A further suspension uses the same records. |

If no Issue exists at suspension, preserve the history in the conversation. Do not
create an Issue solely for the record. Carry it into the owning Issue when one is
created under existing authority. History publication always uses the root's existing
GitHub authority. It grants no additional write permission or Project transition.

At publication, assign a stable discovery key and topic numbers. Use
`<!-- requirements-discussion:KEY:summary -->` and
`<!-- requirements-discussion:KEY:topic:NUMBER -->` to identify records, and retain
successful comment IDs and URLs in the conversation. Publish the summary, publish
topic comments with its link, then fill the summary index with returned URLs. This
is one end-of-discovery batch of API writes. Resume an interrupted batch from the
verified records rather than starting a new discovery key.

If a comment exceeds the service limit, keep every major topic and conclusion,
summarize proposals, findings, reasons and affected IDs, then omit the middle of
actual messages while keeping their beginning and end. Mark the omission explicitly,
for example `[… middle omitted to fit the comment limit …]`. Do not create overflow
comments or files. Preserve balanced Markdown fences and details blocks.

On partial failure, retain successful writes. Query existing comments by discovery
key and topic number before retrying uncertain outcomes. Retry only missing writes
or link updates once, then report unresolved records, the cause, known IDs/URLs and
root's recovery action. Recover missing records on resumption. Local history generation, advisory verification, or publication
failure alone never blocks the planning gate or implementation. The accepted specification
baseline, specification publication and all existing readiness, review and integration
requirements still apply.

### Planning specification publication

When an accepted feature requirement changes or requires a new durable specification,
root completes the following work after the planning gate passes:

1. Create or verify the owning Issue's Development-linked branch from the accepted
   base and a matching worktree. Check repository, branch, ancestry and porcelain,
   then prepare the [delivery environment](#delivery-worktree-environment).
2. Create or update Story feature requirements under [docs/requirements/](docs/requirements/).
   Maintain new or changed Project workflow requirements and technical specifications under
   [docs/project-workflow/](docs/project-workflow/).
   Maintain one current Markdown specification per feature. Keep existing IDs and
   leave deleted IDs retired. Record the accepted content and compare it to the
   planning snapshot.
3. Verify the scoped diff, commit only the affected requirements specification, and
   push normally to that Issue branch. Keep new work Ready during publication.
4. In the owning Issue, link the pushed full-commit version and applicable requirement
   IDs. Keep the accepted baseline and mappings in the required format below.
   Confirm the branch, pushed commit, and Issue link before handing off.

This authority is limited to the feature requirements file and the Git and Issue
operations above. Cleanly separate existing work in the worktree and staged index
from the specification commit. Runtime, tests, other repository files, and PR work
belong to their authorized stages. If there is no specification change, use the
existing planning handoff without a specification commit. After a partial failure,
reconcile the remote branch, commit and Issue link; reuse verified state and finish
the missing operation before marking Planning complete.

### Design and specification baseline

Requirements and use cases define the delivery's purpose. Technical design defines
responsibilities, interfaces, constraints, and decisions. The detailed specification
defines observable behavior, including applicable failure, recovery, and compatibility
cases. UI design adds interaction and presentation references under the
[Figma workflow](docs/design/figma-workflow.md). Use the applicable parts of the
[document template](docs/specifications/template.md) and scale detail to the work.

1. Root identifies what can be reused and what needs to change. Reuse the owning
   document at a Git commit permalink. A new or changed design is drafted in the
   Issue before the plan is written. Record accepted planning text in a new comment
   on the owning Issue and link to it as a snapshot. Reference any relevant pinned Git
   documents and agreed Figma nodes and revisions inside that record. Keep material
   open questions, impacts, and owners visible until resolved in the existing Ready
   process. A placeholder or proposed path alone supplies no baseline.
2. Derive the Issue's acceptance criteria and the detailed implementation plan from
   that baseline. Record stable local specification IDs, link them to source sections,
   and map the required Issue criteria and verification. Compare every applicable approved
   specification AC with the delivery scope and give each independent judgment its own
   Issue checkbox, exact source AC ID/section and verification method. Preserve the
   conditions, input methods and observable outcomes. If delivery is split, account for
   the applicable ACs in their owning Issues. Resolve missing or overly broad criteria in
   an existing specification against its accepted behavior before readiness, preserving
   existing ID history. Multiple source references may support the same judgment; keep
   independently failing judgments separately checkable. Apply this before the planning
   gate passes, including direct implementation preparation. When a bounded change
   preserves an existing contract, a small specification or existing reference is
   enough. For a mechanical change with no material behavior, contract, or design
   decision, explain the omission in Issue boundaries and the PR limitations.
3. Publish changed feature requirements under the
   [Planning publication rule](#planning-specification-publication). In implementation,
   confirm the published revision and update applicable long-lived technical design
   before implementing its contract. Register durable specifications in the
   [specifications index](docs/specifications/INDEX.md) during implementation.
   Preserve the planning snapshot for review.
4. In PR review, compare the current diff and observed results with the accepted
   baseline. Link the relevant implementation, updated documents, and evidence. For a
   material design change, publish a new Issue snapshot with the old link, reason,
   affected IDs, and decision. Update both records, the affected plan and criteria, and
   reopen affected checkboxes until current verification supports them. Preserve earlier
   results with their original scope. Scope expansion repeats the planning gate.
   Refactors within an accepted contract and editorial fixes need only the applicable
   plan or document edits. Use the existing review rules to decide whether a new
   review round is warranted.
5. At completion, confirm that delivered behavior, reviewed criteria and the final
   baseline agree. Link current documentation at the merged commit for any changed
   lasting contract. Partial delivery records the remaining criteria and their owners.

Root uses the accepted requirements and their criterion mapping when planning,
assigning work, and checking delivery. Apply the common
[specification handoff](.agents/skills/subagent-routing/SKILL.md#accepted-specification-handoff)
to assigned implementation, test and design roles. Reconcile their cited
requirements and evidence with the accepted baseline before closing the affected
criteria.

For substantive new work and material replanning, use the Issue and PR design
subsections in the raw templates. Both records use the same visible
`Specification baseline: URL` and one `Specification mapping: SPEC-N AC-N`
line per applicable specification and criterion pair. The baseline is a GitHub
blob link pinned to a full commit SHA or a comment permalink on the owning Issue.
Use the Issue comment to collect references when several documents apply. Keep
accepted planning snapshots intact and supersede them with a new record. Existing
records can retain their original format unless they adopt the design subsections.

### Test impact review

Apply this procedure to runtime or test work that first reaches `Ready` after
this policy lands and is assigned a `test_engineer` under the existing routing
criteria.

Before moving the Issue to `Ready`, the root assigns read-only analysis at
the accepted base. In the owning Issue's implementation plan, record the
planned symbol or contract changes, their direct and indirect consumers, and
the exact existing test IDs to update or retain and run, with the reason and
the first normal selection. Resolve material coverage uncertainty within the
existing planning process.

The root assigns `test_engineer` to inspect the first runnable candidate's
actual diff and later changes to verification inputs, including review fixes,
through the [test impact handoff](.agents/skills/subagent-routing/SKILL.md#test-impact-handoff).
Confirm the applicable review, test changes, and exact selection before the next
related normal checks and before the first full CI. Root owns execution scope
and evidence acceptance under the [verification policy](#verification-policy).

### Test impact pilot for #969

The [#969 pilot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/969)
covered the first three eligible unstarted runtime or test work items under
#969. It recorded planning and candidate review time, coverage added during
implementation, first normal failures, and count and wall time of reruns by
cause. Its target was zero full CI reruns due to predictable missed test
updates. The [follow-up record](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1185)
tracks evaluation of the general procedure.

## Design-related work

Root records design impact and its reason in the owning Issue's implementation
summary. Follow the [Figma workflow](docs/design/figma-workflow.md) for design
work, including separate core/API and design/UI delivery units when both are
needed, and visual criteria in the design/UI Issue. For a design/UI implementation
PR, independent design QA and the completed Root-owned checklist are part of
verified closure and completing integration. Existing Issue/Project fields,
stage authority, CI, and review severity rules apply.

## Planning Metadata

Requirement is the organization-level native **Issue field**, with `Must|Recommended|Optional`
choices. Inspect organization Issue-field definitions and the owning Issue's field values,
or verify them in the Issue's Fields sidebar. Project Size, Iteration, and Status use Project
fields; a same-named Project field is not the authoritative Requirement field. An empty
Project-field option list does not prove the Issue field is unavailable. Set the existing
Issue field and verify it without changing either schema. The
[Issue field-values API](https://docs.github.com/en/rest/issues/issue-field-values) supports
adding the value without replacing unrelated Issue field values.

- Requirement is `Must|Recommended|Optional`; required delivery dependencies are `Must`.
- Size is `XS=1, S=2, M=3, L=5, XL=8`; planned load must fit release capacity.
- Iterations are sequential `Iteration NN`; `wave:NN` orders work within one release.
- Labels include exactly one `bug|enhancement|documentation|chore`, at least one `area:*`,
  optional `wave:NN`, and `blocked` only while blocked.
- A leaf has one active milestone. Close it after required leaves and record deferrals.

Status is `Backlog` before readiness, `Ready` when accepted and unblocked, `In progress` while
implemented, `In review` for a ready linked PR with evidence, and `Done` only after accepted
merge and closure. A blocker is an overlay with cause, owner, and unblock action.

## Branches, Commits, and Pull Requests

Use one owner, branch, and worktree per delivery unit. Name the branch
`issue-<number>-<slug>` and create it through the Issue Development link. Verify the native
branch and PR links; names, comments, and `Refs` text are not substitutes.

Follow [COMMIT_POLICY.md](COMMIT_POLICY.md). Draft PRs may hold incomplete work. A ready PR has
final scope, criteria, affected verification, docs, diff review, and the correct base. Put
`Refs #N` for the owning Issue and `Delivery: complete` or `Delivery: partial` in
the PR's Related Issue section. Reference parents independently and use the
[acceptance gate](#acceptance-gate) for completion. Disable automatic Issue closure by
merged PRs and Project status, and use non-closing references in PRs and commits.
Every PR uses GitHub **Squash and merge** and the squash commit identifies the owning Issue.

## Asynchronous Review and CI

Project milestones schedule sprint work. Review rounds are numbered checkpoints on one PR;
the number persists across pushes, base updates, reopening, and the migration from
historical Copilot reviews. A review records its exact base/head pair. Later diff inspection and current checks are separate
evidence, never a claim that the provider reviewed a later revision.

### Provider selection

Codex is the sole provider for all new AI code review requests, including
documentation, isolated fixes, runtime changes, and direct requests during Actions
non-execution. Before ready-for-review, Root inspects the diff, records a concrete
`Review rationale`, and applies `review:codex` alongside `workflow:managed`.
Do not request GitHub Copilot reviews, including Lite or Balanced, automatically
or manually. If Codex is unavailable, record the blocker and recover the same
provider under the existing request reconciliation rules.

Preserve historical Copilot reviews, selector labels on historical records,
actual effort, request/response provenance, findings, and numbered round history.
Legacy selectors are accepted only for reconciliation, adoption, or closure of
actual prior reviews. Reconcile outstanding/uncertain attempts before changing
selection to Codex for a justified new request. Proven non-delivery may retry the
same logical round; completed or unknown attempts cannot be treated as non-delivery.
Do not replay or request a review solely to replace historical evidence.

### Rounds and verified closure

1. **Round 1:** Request the selected provider once when the managed PR becomes ready; start
   affected CI concurrently. Batch confirmed High/Critical findings. Medium findings and
   small in-scope enhancements or minor improvements are optional.
2. **Round 2, when needed:** Review the batch and remaining defects. Medium feedback remains
   optional. Stop as soon as the verified-closure criteria below pass.
3. **Round 3 onward:** Accept only confirmed High/Critical bugs, missing or incorrect agreed
   requirements, and material defects. Ignore or defer Medium feedback, enhancements, style,
   speculative refactors, and minor improvements. Request further external review only for
   material uncertainty that cannot be closed with available evidence.

The root validates severity and impact against the actual diff and agreed requirements.
Codex P0/P1 map to Critical/High and P2 to Medium. A provider label or the word "bug" alone
is not proof of blocking impact. A new preference is not a missing agreed requirement.

**Verified closure** requires acceptance criteria, evidence-backed resolution or rejection
of every confirmed High/Critical finding, passing applicable CI evidence (hosted or the local
fallback below), all enforced required checks/approvals, and inspection
of the final diff. A further clean AI review is unnecessary. Close after round 1 if those
conditions already pass. Medium findings never block completion. Round 3 is not mandatory.

There is no fixed round cap. Repeated feedback without new evidence or changed defect status
stops requests and requires diagnosis; it does not justify another identical review. A base
update or new commit requires current verification and inspection of the changed behavior,
not an automatic new AI round. Material uncertainty may justify an explicitly recorded next
round. Closure does not waive any branch protection or required verification.

After closure, a fresh explicit `request` resumes at the next numbered round under the
same evidence and severity rules. A fresh `close` records updated verification of the
current base/head without another provider request; it preserves the reviewed revision.
Automatic events never reopen a closed review.

### Managed requester

`.github/workflows/ai-review-request.yml` owns request reservations and review state. It never
checks out or executes PR code with its write token. Automatic events may start only round 1 on a PR without review
history. Later operations use `workflow_dispatch` on the default branch, by a repository
writer, with `expected_round` as an optimistic concurrency check:

| Operation | Required decision/evidence |
| --- | --- |
| `request` | Initial rationale, or a reason and reconciliation evidence for another round. From round 3, High/Critical severity plus the finding URL; changed evidence is required for a repeated finding. |
| `reconcile` | Current round, reason, evidence, and outcome. `completed` requires a matching provider review ID (plus actual Copilot effort), Codex's clean thumbs-up, or an authentic clean Codex response comment identifying the reviewed commit. New Codex rounds also verify the personal request. `failed`/`not_sent` require evidence of terminal failure or confirmed non-delivery. |
| `recover` | Writer-authorized reconciliation of an unedited personal Codex request in round 1 or 2 with only the documented wording omissions. Requires an authentic clean response comment bound to the reserved commit; records original reservation and request/response hashes. |
| `close` | Current round, current-base/head closure evidence, and the root's verified-closure assessment. Requires a completed review, including later local fix/diff verification. |
| `adopt` | Existing open PR history, its prior round count, and evidence reconciling all findings and outstanding requests. Import at least two prior rounds so subsequent work is defect-only. Never replay an initial request. |

Codex triggers must be posted by a **personal GitHub account with repository write access**,
never by `github-actions[bot]` or another bot. No personal token is stored in Actions. A Codex
`request` reserves `awaiting_ui` with `request_mode: personal`; the bot does not post the trigger.
The root verifies the CLI account using `gh api user` (type `User`) or the signed-in browser
account, then checks the PR still matches the reserved base/head. If using a browser,
follow [Browser access](#browser-access). Post exactly one comment:

```text
@codex review

Review round ROUND; base BASE_SHA, head HEAD_SHA.
SEVERITY_CONSTRAINTS
Follow GITHUB_WORKFLOW.md for severity and verified closure.

<!-- ai-review-request:v1:PR_NUMBER:ROUND:ATTEMPT -->
```

Recovery is a separate, explicit operation; new requests and ordinary reconciliation still
require the exact canonical text. It accepts only the omission of `is` from `feedback is
optional`, or `for` and `and` from `for severity and verified closure`, with the remaining
words unchanged. The reserved round, attempt marker, personal writer permission, base/head,
request and response times, Codex identity, clean result and reviewed-commit binding all
remain required. The request must never have been edited. Recovery cannot use a native
review ID, a clean reaction, round 3 or later, or an outstanding native review. It appends
completion to the same round/attempt and records the original reservation comment and
SHA-256 of both original comment bodies. Preserve prior automation failures. It sends no
new provider request and does not close the round or waive current validation and merge gates.

[#1235](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1235) also allows the exact
omission of both `is` and `and` from the priority sentence on PR #1233,
round 1, attempt 1. This recovery is bound to its original request and
commit-bound Codex receipt. All other verification checks still apply.

Replace every uppercase placeholder with the reservation's exact value. For rounds 1–2,
SEVERITY_CONSTRAINTS is `Prioritize confirmed defects. Medium feedback is optional and never blocks completion.`
For round 3 onward, it is `Only confirmed High/Critical bugs, missing or incorrect agreed requirements, and material defects. Exclude enhancements, Medium feedback, and minor improvements.`
The writer verifies this full prompt and policy line. Do not post again while a request is outstanding. The writer
requires exactly one trigger with that marker, a personal writer, the recorded base/head,
and a creation time after reservation; it records the verified sender and request URL/ID
on completion. `awaiting_ui` remains outstanding while the personal request runs. Bot status
records remain bot-authored. Existing historical attempts retain their original request mode
and provenance; do not retroactively replace an uncertain bot request without reconciliation.

The workflow records reservation, UI wait, requested, uncertain, completed, failed, and
closed states in bot-authored PR comments. It distinguishes request submission from actual
review completion. One PR has at most one outstanding managed request. Rerunning a workflow
or receiving another automatic event does not send another request. Failed/non-delivered
attempts can be retried within the same logical round only through a fresh dispatch; their
attempt history remains visible. Imported legacy history always advances into round 3 or later, including
failed imports. Unknown outcomes remain outstanding, not failed or passed.

The `review_id` input is the numeric GitHub review ID, not an inline comment ID. For
historical Copilot reviews only, `observed_effort` is the root's attestation of the effort shown in that review's overview or
timeline; link that evidence. A mismatch requires diagnosis, not an automatic replacement
review. For Codex's clean thumbs-up, omit `review_id` and link the request as evidence. For a
clean response comment, omit `review_id` and link that response: the writer checks Codex bot
identity, the no-major-issues message, a matching reviewed-commit prefix of at least ten
characters, and response timing after the request's latest edit. Native reviews and clean
reactions also must follow the personal request's latest edit. A clean reaction requires the
reserved base/head to remain unchanged; otherwise use a commit-bound response and retain
later verification separately. An eyes reaction is not completion.
Clean response comments apply to reserved rounds with a known head. Historical `adopt`
continues to use native review IDs or clean reactions; a single manual round keeps an
explicit manual closure record rather than inventing import history.
All explicit operations capture the acting user and evidence. The closure record supports
the root's final audit; it is not an automated merge approval or a replacement CI gate.

Keep the `review:codex` selector and disable provider-native automatic reviews,
including review-on-push and draft reviews, so requests have one owner. Disable
Copilot automatic review rulesets and block reviews requested with external
Copilot licenses for this repository. Retain legacy selectors for history
reconciliation. Keep the Codex integration enabled for explicit requests.
OpenAI documents [Codex automatic review controls](https://learn.chatgpt.com/docs/third-party/github).

Mutating workflow automation requires `workflow:managed`. Continue independent work while
CI or a provider runs. Immediately before manual squash merge, the root audits current
base/head, changed behavior since the provider review, every blocking finding, required
checks/approvals, and mergeability. Do not enable auto-merge or merge queue.
After merge, the root manually verifies Issue closure, Project `Done`, Development links,
and remote branch cleanup; failures remain visible for repair.

### Explicit validation time allowance

A maintainer's recorded authorization to exceed validation time budgets may use
[the per-PR wall-time exception](TEST_POLICY.md#explicit-wall-time-exception).
Record the authorization and reason in the owning Issue and PR before applying
`test:wall-time-exception`. This changes time allowances only: complete successful
reports and every non-time verification, review, approval, and integration gate
remain mandatory. Keep actual durations and earlier failures visible.

### Actions non-execution fallback

When annotations, logs, or service status establish that Actions cannot execute because of
billing/quota, disabled execution, or an infrastructure outage, the root records the evidence
and runs the applicable CI commands locally without another confirmation. Use the canonical
[local CI procedure](.agents/skills/github-task-lifecycle/references/local-ci-fallback.md):

pin base/head and checkout tree, use the locked Python 3.11 environment, and
retain commands, exact selections, exit codes, artifacts and platform limits.
Run the applicable static, package or numeric lanes and their reconciliation.
Run the complete package campaign before integration when package validation applies.

The host-wide `tests.local_ci` coordinator admits up to four executing top-level
test processes across Native and Lima. Isolated campaigns reserve the host and run
one shard at a time by default. Shared campaigns permit up to four jobs.
The `--full-concurrency` option accepts 1, 2, 3 or 4, and campaign metadata records
the selected value.
Queue wait and uncertain-worker quarantine remain visible in durable job state.
An actual validation failure must be diagnosed and fixed; switching execution locations does
not erase it. Unknown failure causes are not an established outage.

An authorized implementation or PR/review stage includes narrowly scoped creation and cleanup
of one root-owned disposable, detached validation worktree when the prospective merge must be
tested separately. Record its path, base/head, temporary test-merge commit/tree, and ownership;
create no remote branch and leave the delivery history untouched. Remove only that clean,
recoverable temporary checkout after retaining evidence, without force. This exception grants
no delivery-worktree/branch cleanup, integration, or unrelated-resource authority; preserve and
report a temporary checkout that cannot be safely removed.

Complete passing local evidence satisfies the repository's validation gate during confirmed
non-execution. Keep the hosted failure/skips visible and label the evidence as local, never as
a successful GitHub check. Enforced GitHub checks and required approvals remain mandatory;
if they cannot be satisfied, integration stops with the exact owner/action. No admin bypass,
fabricated check result, auto-merge, or merge queue is authorized.

If the managed review workflow also cannot execute, the root may orchestrate the same authorized
review directly. First inventory native requests, reviews, comments, and existing bot records;
reconcile any outstanding or uncertain attempt before sending one request. If a bot reservation
or uncertain record already exists, manual takeover requires a terminal run plus evidence that
its native submission never occurred, and a fresh inventory confirming no delivered request.
Record the original bot comment/round/attempt/marker and its proven non-delivery in the manual
ledger; this root assessment permits one replacement request without editing bot state. An
unknown submission outcome still blocks takeover. The replacement belongs to that same logical
round, records its current snapshot separately, and links the original marker in its ledger.
Post `@codex review` once at the verified snapshot using a verified personal
repository writer. Codex is the sole provider for direct requests during outages;
record any provider blocker and continue independent work. Keep one root-authored
reconciliation record per round, marked
`<!-- ai-review-manual:v1:PR_NUMBER:ROUND -->`, with provider/attempt history, base/head, request
and response URLs, proven non-delivery, findings/dispositions, local validation, and closure
assessment. Preserve the original reviewed SHA separately from later fixes. A posted request,
eyes reaction, or absent reply is not a completed review. Never impersonate bot-authored
`ai-review-state` records or silently restart numbering.

Root-recorded manual closure is allowed once the same acceptance, finding, local/hosted
validation, enforced-check/approval, and final-diff gates pass. When Actions resumes and the
PR is still open, reconcile any original non-delivered bot attempt as `not_sent`/`failed`
with its proof. A numeric provider review may be reconciled as `completed` only if the writer's
original provider/head/time checks actually match. A clean reaction on a root-authored request
or a changed snapshot may not be representable by that bot attempt: retain explicit manual
completion/closure instead of fabricating a bot-authored request or response.

For only manual/native history on an open PR, use `adopt` only when at least two actual prior
rounds and the writer's other prerequisites are satisfied, then `close` when justified. A
single actual manual round keeps explicit manual closure; never invent a second round merely
to satisfy the writer's legacy-import minimum. Already merged PRs retain their manual closure
and audit history without reopening: the managed writer accepts only open PRs. Do not replay
the initial request or request a clean review merely to repair the ledger. Manual assessments,
original bot records, and failed automation evidence remain visible.

### Review Comments

Maintain one concise reconciliation record per round: finding URLs, verified severity,
Applied/Rejected/Deferred disposition, evidence, remaining blockers, and the next action.
Deduplicate repeated findings while retaining links to their original threads. Medium or
lower feedback may be ignored or deferred with a short disposition; it needs no repair
round. Respect any required conversation-resolution protection.

Check blocking findings against the current diff, including outdated or drifted locations.
For an applied or rejected blocker, reply in its thread, then resolve it. Use separate
`Decision: Applied` or `Decision: Rejected`, `Reason: ` (at least 40 characters), and
`Evidence: ` (a relevant GitHub URL) lines. The reply must come from a repository member or
collaborator and be newer than the finding's last edit. Never resolve unfinished work or
leave an already addressed thread open.

For a blocking review body without an inline thread, post a substantive PR comment with
`<!-- ai-review-body-disposition:REVIEW_ID -->` and the same Decision/Reason/Evidence lines.
A later clean review or changed SHA does not erase an unresolved blocker. Reassess an
edited finding and record a fresh disposition after the edit. Code fixes require affected
verification and final diff inspection, not an automatic fresh review cycle.

## Delivery worktree environment

Root prepares a private Python environment when creating a delivery worktree,
including one first created for specification publication or restored for PR
fixes. In the linked worktree run
`sh .agents/skills/github-task-lifecycle/scripts/prepare-worktree-env.sh "$PWD"`.
Reuse the verified environment on resume; rerun setup if dependency inputs or
the worktree path change. The helper syncs the lock, installs the candidate
editable, and verifies its import location and CLI. A failed setup is a local
environment failure. Preserve the worktree for repair. Keep the production
Story installation separate throughout development and verification.

For client checks use the worktree Python and background disposable DOM host
with a fresh synthetic workspace and isolated settings. Keep the host inactive,
non-key and hidden while exercising the actual WebKit page. Save window evidence outside the
worktree. At authorized cleanup, verify evidence is accessible, remove the
owned environment with its worktree, and confirm both paths are absent.
When a production update is requested, first verify integration, fast-forward
local main to the merged source and install from that revision. Verify the
operational launcher and installed source before reporting the update.

## Verification Policy

The canonical suite follows [TEST_POLICY.md](TEST_POLICY.md). Root records the
test engineer's reviewed current-head package scope and the results. Scoped runtime
diagnostics may use exact `--module` or `--id` selectors. Before integration of
runtime or test changes, require successful exhaustive package reconciliation with
the frozen inventory, source and suite timing budgets on the current pinned
validation tree. Existing numeric validation remains available for the authorized
wall-time exception. Other changes need static validation and diff review.

For an explicit client-test request or a criterion requiring the real Story
window, apply the [WebKit client handoff](.agents/skills/subagent-routing/SKILL.md#webkit-client-handoff)
and carry its observed result and screenshot into PR Verification.

An absent, cancelled, stale, incomplete, or over-budget check is not a pass.
Evidence names the source, command, observed result and any gaps. Confirmed Actions
non-execution uses the [local CI fallback](#actions-non-execution-fallback).
Enforced protection and approvals remain applicable.

## Templates and Records

Before creating or substantially updating an Issue, PR, evidence record, or status comment,
read the [authoring guide](.agents/skills/github-task-lifecycle/references/issue-pr-authoring.md)
and its raw template. Preserve every visible heading and the template's meaning. Templates do
not authorize mutations or replace native relations.

Apply the guide's reader-facing and publication checks to the finished record, not only to
the selected template. Narrative progress, evidence, decision/question, and completion
comments are reporting records; account name or template subtype does not exempt them from
conclusion-first summaries, visible material limits, and an owned next action when needed.
Retain detailed implementation and verification evidence in the designated sections or links.

Keep evidence applicability separate from outcomes and lifecycle completion. Preserve
historical observations and make changed applicability and replacement evidence traceable.
Keep canonical review triggers, request/round markers, and provenance-bound machine records
in the exact form required by this policy.

These authoring checks do not expand mutation authority, replace native metadata or
relationships, add an approval checkpoint, or change planning, verification, review, and
integration gates. Editing a report alone does not require a new check, Issue, PR, review
request, or review round.

## Completion and Cleanup

### Acceptance gate

Root owns the Issue and PR checkboxes and verifies each check against its evidence.
Give each required Issue criterion a stable bold ID in the existing Acceptance criteria
section, for example `- [ ] **AC-1** Description`. The PR Verification section uses the
same IDs and preserves each independently verifiable judgment, including separate input
paths and exceptional cases, with its observed result. For long lists, group checkboxes
inside the existing Acceptance criteria or Verification section using `<details>` and a
plain-text `<summary>` with blank lines around the Markdown list. Preserve every checkbox,
ID, and evidence link at normal Markdown indentation. Keep the section headings and
machine-readable fields outside groups; keep material gaps and blockers visible. Small
flat lists remain valid. The PR records `Candidate head: FULL_SHA`. Each checked PR item
needs a GitHub evidence link. Cite previously integrated evidence with a description beginning
`Prior evidence:`. Apply the [design QA requirements](docs/design/figma-workflow.md#independent-design-qa-and-pr-checklist)
when design impact is required, and record `Independent design QA: URL`.
For a required design change, include the checked `UI-BIND-01` in the Issue and
PR, even for partial delivery. The linked independent QA comment must belong
to that PR, come from a repository collaborator, and identify the current head
and a Figma scope node using the
[shared asset binding record](docs/design/figma-workflow.md#shared-asset-bindings).
Edits or deletion of that comment refresh the open PR's status. Completion audits
of older merged PRs apply this rule only when the Issue adopted the criterion.

When either record includes the design subsection or specification fields, the
gate checks that the baseline permalink and mapping pairs match, each required Issue
criterion is mapped, and mappings are valid and unique. Root checks link access,
actual content, and evidence applicability at the current head during review and
the final preflight. During rollout, the candidate tests and its local preflight
cover the new rule until it is deployed on the default branch.

- Complete delivery requires every Issue and PR criterion checked and each linked native
  sub-Issue completed.
- Partial delivery requires verification of the checked items in current scope. Each
  unchecked item identifies its remaining work with `Owner: @login Next: action`.
  Keep the owning Issue open and its Project status `In progress`.

The `Acceptance gate` status is required on `main`. The default-branch workflow
reads current GitHub records and posts a result on the PR head. PR validation events
and Issue edits, closures, or reopens refresh applicable statuses. When necessary,
Root can dispatch `acceptance-gate.yml` with `pr_number`. Before a manual squash merge,
Root rereads current records with:

```bash
node .github/scripts/acceptance-github.mjs pr OWNER/REPO PR_NUMBER
gh pr merge PR_NUMBER --squash --match-head-commit FULL_SHA
```

Before closing, Root adds `Completion evidence: URL` under the owning Issue's Related
work and verification plan. A leaf URL identifies the completing PR merged to `main`.
A parent can cite its own integration evidence comment after all native children complete.
Verify the current records with `node .github/scripts/acceptance-github.mjs issue OWNER/REPO ISSUE_NUMBER`,
then close as completed and set Project `Done`. If a completed Issue fails the audit,
the workflow reopens it with the remaining criteria. Project restores `In progress` on
Issue reopen. Native Project status sync and automatic Issue-to-`Done` transitions are disabled.

When introducing the check, first integrate the verified workflow in a partial delivery.
After observing its status on GitHub, require it on `main` and verify both completion paths.
Root records the setup and its evidence on the merged rollout PR before marking the
bootstrap delivery complete and closing its Issue.

### Integration and cleanup

Before closure, classify the PR as completing or partial against every remaining acceptance
criterion of its owning Issue and evidence integrated on the accepted base. Review closure,
mergeability, or an Issue keyword alone is not proof of completing delivery. Only a completing
delivery may close its owning Issue or move its Project item to `Done`. Partial integration
keeps the Issue open and its Project item `In progress`; record remaining criteria and their
owner/action, and preserve resources needed by that unfinished delivery. A child PR never
closes its parent.

Complete means scope, acceptance criteria, required verification, verified review closure, and
current applicable validation and enforced checks/protections pass; the PR is squash-merged; the completing Issue is closed; and Project status
is `Done`. Parent Issues close only after all required children and integration are complete.

Before cleanup, inventory the worktree, branch, HEAD, porcelain, PR/Issue state, integration,
and recoverability. Never force-remove, reset, clean, rebase, or force-push to manufacture a
clean state. Remove a worktree or delete a branch only under recorded authority, after
integration and a clean-status check; verify the result. Preserve parent/release worktrees
until their integration completes.
