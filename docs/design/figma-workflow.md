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

## Target and source map

The official file is [story-writing-project · Interactive UI](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE).
The active design is [Story v3 · Interactive CLI](interactive-cli-v3.md).
Verify target IDs and affected source before updating the file.

| Contract or design | Active Figma reference |
| --- | --- |
| [v3 CLI](../reference/cli.md), writing shell and terminal driver | [Interactive CLI](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=134-135) |
| Action, selector, toggle, focus, disabled and status semantics | [Story v3 design system](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=89-129) |
| Appearance, Light and Dark | [Editor theme examples](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=129-2665), [Light Settings](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=96-2400), and [Dark Settings](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=142-2665) |
| Command replacements and design review | [Command map](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=107-2723) |
| Canonical visual design and interaction | [Workflow demonstration](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=136-2666) |

Interactive CLI and Workflow demonstration use the same editable screen components
in the [final design system](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=205-284).
The editor theme examples use the same editor component in both modes.
Check the terminal projection at 100×30 and compact navigation at 38×12.
Terminal implementations use the host font and project Light/Dark through supported ANSI colors.
Preserve the same control and decision meaning with host colors, small terminals, and
keyboard navigation. Cite implemented workflows from the CLI reference. The Figma
coverage shows accepted design states and can include upcoming runtime work.

The file contains the final v3 boards, design system, theme examples and approval
references. The [historical CLI design record](interactive-cli-design-system.md)
describes earlier terminal fixtures and behavior.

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

## Synchronize and verify

1. Confirm scope, identity, target access, and the existing source/design map.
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
| Implement | Assigned Figma and UI changes, criterion-to-implementation mapping, runtime evidence, and affected states or gaps. |
| PR/review | Independent read-only design QA on the candidate, any targeted fixes and rechecks, and the Root-owned checklist with applicable evidence. |
| Complete | Recheck the completed checklist against the final affected inputs and record the reviewed head and merged SHA correspondence. Return open criteria to PR/review. |

Each standalone Project stage retains its existing authority and stop point.
Design review supplements current PR validation; it does not replace required
CI, managed code review, or root's completion assessment. Runtime confirmations
shown in prototypes never authorize real Confirm, Apply, or Commit operations.

## Failures and resumption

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
