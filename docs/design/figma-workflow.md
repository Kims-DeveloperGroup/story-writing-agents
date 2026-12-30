# Figma design workflow

Use this procedure when accepted work changes UI composition, visible interaction,
visual presentation, or the design system. Root decides from the intended result,
not a filename or a mention of Figma. Ordinary backend work, output-preserving
refactors, and general documentation maintenance skip Figma discovery and designer
delegation. A small link correction may remain root-owned.

This is task-scoped synchronization through the connected Figma plugin. Code and
current reference documents establish implemented behavior; Figma represents visual
references, prototypes, and explicitly labeled proposals. Changes to behavior still
need accepted requirements and implementation evidence. There is no background sync.

## Desktop access

Root and assigned designers must use the installed Figma desktop application for
Figma work in every Project stage. Before starting or resuming Figma operations,
verify that the desktop app is accessible and that the intended file and account
are selected. Open Figma links in the desktop app. Perform all Figma GUI operations
there, including design inspection, editing, version history, duplication, sharing,
and file cleanup. Connected Figma plugin APIs continue to support the verified
desktop task under the existing skill and ownership rules.

## Target and source map

The [official Story design file](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE)
uses a stable file key. Its [version index](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=364-30848)
links the current design and any verified previous revisions. Verify the target node,
approved revision, and affected source before editing. See the [Story v3 design reference](interactive-cli-v3.md)
for the relationship between the two interfaces.

| Contract or design | Active Figma reference |
| --- | --- |
| Graphical screens and interaction | [WebKit screens](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=89-128) and [WebKit Editor Tools](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=389-18527) |
| [Native terminal CLI](../reference/cli.md), cell layouts and keyboard interaction | [Terminal](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=253-14183) and [Terminal Editor Tools](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=262-15137) |
| Shared screen masters, controls, and appearance | [Design System](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=89-129), [theme examples](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=364-30847), and [WebKit shortcut examples](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=260-16331) |
| Appearance settings | [Light Settings](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=96-2400) and [Dark Settings](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=142-2665) |
| Command replacements | [Command map](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=107-2723) |

WebKit uses the [editable screen masters](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=205-284)
from Design System. Terminal maps the same controls and decisions to host fonts,
supported ANSI colors, and cell layouts.
Check the terminal projection at 100×30 and compact navigation at 38×12, including
host colors and keyboard navigation. The [CLI reference](../reference/cli.md) lists
implemented behavior. Figma can also carry approved states for upcoming runtime work.

## File names and approved revisions

- Name each approved file `Story · Interactive UI · v3-rNN`. Start at `r01` for a
  new product version and increment the revision number for each approved change to
  screens, interactions, or the design system integrated into the official Figma file.
  File housekeeping, link updates, and draft edits use the existing revision.
- Use `Story v3 · WebKit`, `Story v3 · Terminal`, and `Story v3 · Design System`
  for the permanent pages. Use one approved reference per screen, state, theme, and
  viewport within a surface. Name reference frames with the applicable parts of
  `Lobby · Ready · Light · 100×30`. Reuse master instances in comparison samples.
- Keep the latest approved revision on the official file key and up to two previous
  revisions in separate team files. Verify previous files are view-only for reviewers.
  The version index records the file, approval date, and Issue or PR evidence for
  each registered revision. During initial registration use existing approval evidence
  and matching Figma checkpoints. Fill any missing slots as later revisions are approved.

Root serializes promotion against the current approved revision. Before changing the
canonical pages, verify that the current approved checkpoint can be recovered. Duplicate
that checkpoint into a previous-version file, remove working pages from the copy, and
verify its links, prototype, and sharing. Keep the current key for the new revision.
Save its named checkpoint, update the file name and version index, and verify the new
retained set before moving the oldest file outside that set to recoverable Trash.
Use the saved checkpoint and existing file IDs to resume an interrupted promotion.
Preserve the recoverable files if validation or access fails. See [Figma version history](https://help.figma.com/hc/en-us/articles/360038006754-View-a-file-s-version-history)
and [file recovery](https://help.figma.com/hc/en-us/articles/360047512294-Delete-and-restore-files).

When retiring a reference, map its active links to the approved counterparts before
removal. Preserve the checkpoint and link its approval evidence from the owning Issue.
The [historical CLI design record](interactive-cli-design-system.md) describes earlier
terminal fixtures and behavior.

## Issue work pages

- Use one page named `WIP · #<issue> · <work name>` in the latest file for each
  issue with design awaiting approval. Record its ID, base revision, and affected
  nodes on the Issue. Reuse that page on resume and keep alternatives scoped to it.
- Root promotes the approved changes after independent design QA. Compare overlapping
  work with the current revision before promotion and obtain a focused recheck if an
  intervening change affects the reviewed criteria. Use approved node links as durable
  Issue and PR evidence and check for dependencies on the work page.
- After approval and Figma integration, remove the work page once the final implementation
  PR has merged if one is required. Root verifies removal and records it before Issue
  completion. Keep the page while delivery is partial or on hold. For cancellation,
  record the decision and retain needed evidence before removing the cancelled page.
  Work pages for other issues keep their original IDs and contents.

## Ownership and task context

Root owns requirements, workflow policy, general documentation, GitHub records,
integration, and the design-impact decision. The development `designer` owns
assigned design documents, Figma work, and scoped design QA. The
`runtime_implementer` owns assigned production UI code. The `test_engineer`
owns assigned runtime test coverage and reproducible renderer checks. These
roles are separate from the novel-writing agents under `config/agents/`.

In an Issue's existing implementation summary, record `Design impact: required`
or `not_required` and the reason. Root may handle small design edits and link
maintenance directly. Required design work that delivers a UI implementation
uses an independent designer for QA within the existing PR review stage. Use
[subagent routing](../../.agents/skills/subagent-routing/SKILL.md) for assignments.
Use the existing Issue and PR records, Project fields, and stage boundaries.

For a designer assignment, add `design_context` to the normal task packet:

| Item | Required information |
| --- | --- |
| Target | File URL/key, page/node IDs, and exclusively owned nodes/document sections. |
| Contract and source | Relevant canonical document anchors, source owners, accepted design intent, and source base/head. |
| Baseline | Figma file and node IDs, identifiable design revision, and inspected source/design state, including any fixtures or proposals. |
| Allowed operations | Read-only analysis/review, or exact implementation changes; no inferred GitHub/publishing authority. |
| Session | Root creates/reuses one Figma task session and supplies its UUID when supported; pass it unchanged to eligible tools. |
| Evidence | Applicable acceptance IDs, comparison environment, required structural checks, affected states, and expected and observed results. |

`analysis` and `review` inspect and report without file, canvas, comment, or
prototype edits. `implementation` changes only the assigned design targets.
Report proposed product-code or workflow-policy changes to their owners.
The profile inherits the parent's model, permissions, provider, and MCP servers;
instructions constrain ownership, not a separate technical sandbox.

## Delivery units

When one feature needs both core/API changes and design/UI implementation, plan
the two independently verifiable, necessary sibling sub-Issues under the owning
feature Issue. The core/API sub-Issue owns the public contract, state transitions,
and their verification. The design/UI sub-Issue owns the approved design, UI
implementation, and visual acceptance criteria. Use the existing Issue for a
UI-only change. Follow the [native relationship rules](../../GITHUB_WORKFLOW.md#planning-gate).

Record a native `blocked by` relationship when the UI delivery requires new
core/API behavior. Design preparation can proceed against an agreed API contract
under the applicable stage authority. Verify the final UI against the real API
once the dependency is satisfied. Close the parent only after the required
children and the parent's integration criteria are complete.

## Visual acceptance criteria

Root records the affected criteria in the design/UI Issue before implementing
the corresponding UI. For each criterion, use a stable ID, such as `UI-01`, and
record the affected component and state, approved Figma node and identifiable
revision, expected value, and comparison environment. Reference the shared
component's criteria and identify the changed attributes and representative
consumers when updating a shared component.

Express terminal margins, padding, and gaps in display columns and rows. Specify
styles through the supported color roles, borders, and state markers. Treat
terminal-owned typography and palettes as comparison environment settings.
Record the host, dimensions, font, size, and theme where relevant. Include
affected narrow widths or `NO_COLOR` when they change the expected output.
When a runtime constraint requires a different value, Root records the agreed
change and reason on the Issue and carries the updated criterion into the PR.

The `runtime_implementer` maps each ID to the UI implementation and reports
affected shared components and outputs. The `test_engineer` maps reproducible
criteria to existing renderer tests, reports expected and measured output and
test evidence for the candidate, and identifies cases that require visual QA.
Use existing test inventory and ownership rules.

### Shared asset bindings

Include `UI-BIND-01` for required design work under the
[binding requirements](../project-workflow/design-asset-bindings.md). For every
new or changed Story UI element in scope, link text formatting ranges to shared
text styles and visible solid fills and strokes to shared color variables. Reuse
an exact, semantically appropriate asset or add a shared definition for a
missing role. When reconnecting an existing element, compare its resolved values,
bounds, content, and interactions with the approved baseline.

Before approval, the independent designer inspects the affected editable Figma
nodes and state/theme examples, including instances that inherit from a changed
master. Record the scope, observed style and variable IDs, appearance comparison
and exact exceptions with their approval. Terminal host samples and transparent
prototype click targets are examples of exceptions. Direct values and
unexplained omissions within the inspected scope leave `UI-BIND-01` open.

Root links the reviewer evidence from `Independent design QA:` in the PR
Verification section. Use a collaborator comment on that PR with these two
standalone lines, replacing the bracketed values:

```text
Design asset bindings verified: <full candidate HEAD SHA>
Figma binding scope: <https://www.figma.com/design/FILE_KEY?node-id=1-2>
```

Put other scope links and details in the same report. Refresh the record if the
candidate or relevant Figma inputs change. The Acceptance gate validates the
comment, candidate and scope link. The independent designer verifies the canvas
itself.

## Synchronize and verify

1. Confirm scope, identity, [desktop access](#desktop-access), target access, and
   the existing source/design map.
   Load the applicable Figma plugin skills: `figma-use` for API operations,
   `figma-generate-design` for visible composed views, and
   `figma-generate-library` for component/token work. Follow their discovery,
   font-loading, reuse, page-context, mutation, and recovery requirements.
2. Compare affected contracts, actual renderer output, and Figma. Keep historical
   states and proposals explicitly labeled. Reuse compatible assets; update only
   accepted differences. Maintain editable text, instances, and hierarchy.
   Complete-UI rasters are visual evidence rather than design layers.
3. Return every changed/created node ID and relevant variable/style/component
   references. Read back hierarchy, text/font use, image-filled nodes, and bounds.
   Compare one complete composition screenshot with the relevant source; take
   a post-fix screenshot only after a targeted visual correction.
4. Record source base/head, file/node links, actual comparison coverage, structural
   results, visual evidence, findings, and gaps in the existing Issue/PR Evidence.
   Include prototype connections when affected. A screenshot alone does not prove
   editability, behavior, or runtime confirmation authority.

Use actual source references for new work; do not invent a new token or publish
a library solely to fill this document. The existing baseline remains reusable
when its affected source and design inputs are unchanged.

## Independent design QA and PR checklist

Root assigns read-only QA to a `designer` who did not author the approved design
or implement the UI change. The reviewer compares the agreed Figma revision and
criteria with actual rendered output on the candidate PR head. Use renderer
measurements for cell geometry and capture the relevant states in the agreed host
when judging visual presentation. Runtime test evidence supports this comparison.
For a mismatch, report the criterion ID, expected and observed values, reproduction
conditions, and requested correction to Root. Root routes the correction to the
appropriate design or implementation owner and requests targeted re-verification
from the independent designer.

Root alone creates and updates the checklist in the design/UI PR's existing
Verification section. Carry over the Issue criterion IDs and expected values,
and link the implementation, observed results, and applicable QA evidence.
Check visual criteria only after the independent designer verifies that they pass. Leave failed
or unverified criteria open. Reopen affected items when the design, relevant
implementation, or comparison conditions change. Record the final applicable
PR head and Figma revision. Open criteria prevent verified closure and completing
integration for that design/UI delivery. Accepted changes to a criterion are
recorded on the owning Issue before Root updates the checklist.
Use these criterion IDs and the designer's evidence link in the
[shared acceptance gate](../../GITHUB_WORKFLOW.md#acceptance-gate).

## Project handoffs

| Stage | Additional handoff only when design is required |
| --- | --- |
| Plan | Design impact and reason, delivery unit and dependencies, target and baseline, and visual criteria in the owning Issue. Design discovery is read-only. |
| Implement | Assigned Figma and UI changes, the issue's work page and baseline, criterion-to-implementation mapping, and affected evidence or gaps. |
| PR/review | Independent read-only design QA, targeted rechecks, approved node links, and the Root-owned checklist. |
| Complete | Recheck the checklist against the final affected inputs and record the reviewed head and merged SHA. Verify any approved revision publication and required work page removal before closing the Issue. Return open review criteria to PR/review. |

Each standalone Project stage retains its existing authority and stop point.
Design review supplements current PR validation; it does not replace required
CI, managed code review, or root's completion assessment. Runtime confirmations
shown in prototypes never authorize real Confirm, Apply, or Commit operations.

## Failures and resumption

If Figma desktop access fails, stop the dependent Figma operations. Never use a
web browser as a substitute for Figma desktop access. Preserve verified state,
report the recovery owner and action, and resume only after verifying desktop
access and target identity again.

Missing Figma capability/access, target identity drift, ownership conflict, or
material scope expansion stops the dependent design step. Report the exact cause,
affected criterion, owner, and recovery action. Continue independent authorized
work; never substitute a new file or claim synchronization passed.

Preserve successful file/node IDs and partial results. After interruption or an
uncertain write, inspect the owned targets and follow the tool's retry-safety
instructions before retrying. Reuse verified nodes instead of duplicating them;
never remove unrelated nodes through name-prefix cleanup. Revalidate evidence
when affected source or design inputs change, and retain prior observations with
their original scope.

## Verification scenarios

### Terminal editor menu

The canonical Terminal PTY case
`InteractiveCliPtyTests.test_conversation_management_routes_controls_and_main_interrupt`
checks the Tools popup from actual terminal output at 100×30 in Light and Dark
and at 38×12 with `NO_COLOR`. It checks the joined menu border, active marker, and
popup position, width, and four sides. The compact check repeats after paging
forward and back. The [r09 wide frame](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=764-33456),
[r09 compact frame](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=764-33548),
and [approved cell comparison](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1304#issuecomment-7673710355)
establish the menu and border rules. The test coordinates refer to the current
Korean fixture following [#1401](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1401).

| PTY fixture | Popup top row | Left column | Width |
| --- | ---: | ---: | ---: |
| 100×30, Light and Dark | 4 | 32 | 28 cells |
| 38×12, `NO_COLOR`, both pages | 4 | 13 | 24 cells |

Coordinates are zero-based. Text, shortcuts, and available columns affect
popup width. When any of these inputs change, trace the affected criterion to
its approved node and revision before changing the fixture expectation.

In the Issue and PR Verification, link the exact Figma node and revision used
for comparison, the applicable criterion, and the planned and observed cells.
Record the measured candidate SHA, host, dimensions, and theme or `NO_COLOR`.
For a design/UI delivery, link the candidate comparison from the independent
design QA record. When official publication applies, include the published
revision and affected official nodes in the completion evidence. A pending
publication stays visible on the owning Issue until verified.

### WebKit document rail and menus

For the WebKit editor document rail and menus, run the native rendering check from the repository root on
macOS with the Command Line Tools installed:

```sh
swift tools/check_webkit_document_rail.swift src/story_writing_agents/desktop_assets/index.html
```

The check loads the app page through a read-only fixture bridge and reads
[`visual-contracts.json`](visual-contracts.json) for expected measurements, not production CSS.
The pilot covers the default rail and toolbar at 1360×904 in both themes, the saved-document
File menu in light, and narrower fixtures for scrolling and the compact Documents menu.
Each case names its archived Figma revision and node and links its approval evidence.
For the dark rail, compare rail-relative geometry when the reference has a shorter header.
Do not use fixture-dependent popup height, glyph rasterization, or shadow pixels as parity
requirements. This check supplements independent visual QA.

When planning a change that can affect the registered UI, carry the case IDs in the owning
Issue's acceptance criteria and the existing agent packets. The designer confirms reference
values and their comparison conditions. The implementer identifies changed render inputs and
shared consumers; the test engineer confirms the affected case selection and measurement evidence.
For a changed expectation, record the approved design decision independently of the produced
measurement. Retain the other renderer and unregistered states as explicit coverage gaps.

The **WebKit visual validation** workflow first plans against the pinned PR merge tree.
Shared desktop inputs select the full registered pilot; unclassified desktop assets select
the pilot and appear as unmapped. Unrelated changes do not schedule macOS. Impacted runs
publish the exact plan and native measurements; deliberate scratch-page drift verifies the
probe on tooling changes. The protected **Acceptance gate** verifies the current base, HEAD, merge tree and
exact expected cases. The standard route uses the successful plan and measurement
of the same Actions attempt. Evidence must be accessible and apply to the current
candidate. Independent design QA, package checks and the final pre-merge preflight
are separate acceptance requirements.

When the visual workflow or its producers change, or when a newer `main` requires a fresh
merge snapshot, dispatch the workflow from `main` for the same-repository PR:

```sh
gh workflow run visual-validation.yml --ref main -f pr_number=123
```

The dispatched run uses tools from the trusted base and only renders the candidate assets.
If the trusted producer cannot measure the new contract, do not add an exception: split the
producer change from adoption of the new expectations so the old producer remains compatible
until the new one is integrated. Rerun all jobs rather than only the failed job so both
artifacts share one attempt.

When the current manually dispatched run from `main` has a successful planning
job and GitHub cancels its measurement job before assigning any macOS runner, a
repository administrator may submit local measurements. An active run or a job
that ran and failed requires normal hosted recovery. Fetch the PR merge checkout
and use the `main` revision's Swift probe and verifier, the merge checkout's
desktop assets, and the same run attempt's `plan.json`:

```sh
swift "$trusted/tools/check_webkit_document_rail.swift" \
  "$candidate/src/story_writing_agents/desktop_assets/index.html" plan.json measurements.json
node "$trusted/.github/scripts/visual-contracts.mjs" check plan.json measurements.json
```

The administrator records the local host and actual result in a comment on the
same PR and includes exactly one fenced evidence block. Use the actual run and
attempt numbers and insert the complete JSON objects:

````markdown
```webkit-visual-evidence
{"runId":123456,"attempt":1,"plan":{},"measurements":{}}
```
````

Under the PR's **Verification** heading, add `Local WebKit visual evidence:
<comment URL>` as a single Markdown line. Post a new comment for corrections.
The gate checks the comment's current administrator identity, the current run
attempt, the GitHub plan, the candidate base, head and merge tree, and all
measurements. It rejects a comment after editing or deletion. A newer run or a
different checkout requires current evidence. The local route continues to
require baseline approval when applicable and the other acceptance checks.

For a changed baseline, link the maintainer's PR comment under
`Visual contract approval: <comment URL>`. The comment records the independently verified
design decision and an exact line `Visual contract approved: <HEAD> <contract SHA-256>`.
Keep previously registered observations with the same case ID. The preflight on the current
PR rechecks the result immediately before merge; a status published before a base advance
is not evidence for the new merge tree.

| Scenario | Expected decision / evidence |
| --- | --- |
| Backend fix or identical-output renderer refactor | `not_required`; no Figma discovery or designer call. |
| Screen layout, interaction, or design-system change | `required`; scoped target/context, visual criteria, and independent design QA for UI delivery. |
| Link-only maintenance | Root may handle directly; no automatic delegation. |
| Criterion passes | Root checks the matching PR item after the independent reviewer confirms the actual output and records applicable evidence. |
| Criterion fails, lacks evidence, or is affected by a later change | Root keeps or returns the item to unchecked and obtains the missing comparison or a correction and recheck before completing delivery. |
| Access failure or ownership conflict | Dependent step stops with explicit gaps and recovery owner. |
| Interrupted update | Inspect prior IDs; reuse completed assets, reconcile partial writes, and refresh affected evidence. |

Validate native profile TOML and discovery in a fresh Codex session, skill
frontmatter, document paths/anchors, template headings, and the final diff.
The CI allowlist must match the roles in the
[subagent routing policy](../../.agents/skills/subagent-routing/SKILL.md).
Changes to the validation workflow select its existing full CI gate;
this procedure does not alter test inventory, selection, or time budgets.
