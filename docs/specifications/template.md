# Design and specification template

Use the applicable sections together or split them by long-term ownership. A short
record in the Issue is enough for a bounded change with no lasting contract.
Replace the prompts and link any existing canonical sections you depend on.

## Scope and revision

Give the document a stable name or ID. Name the owner and link the related Issue,
existing contracts and source revision, and the prior baseline if one exists. State
whether this describes proposed, accepted, implemented, or superseded behavior and
link the decision or delivery that establishes that status. Use Git commits for
repository document revisions and dated Issue decisions for planning snapshots.

## Technical design

Describe component responsibilities, interfaces, data and state flow, and the
boundaries that must be preserved. Cover relevant constraints, failure and
recovery, and compatibility or migrations. Record significant alternatives and the
reason for the chosen design. Use a diagram when the interaction benefits from one.

## Detailed specification

Give each material behavior a stable ID or anchor. State the starting conditions,
input or action, and observable result. Include relevant limits, defaults, edge
cases, cancellation, recovery, and nonfunctional requirements. Use the Issue to map
the applicable specification IDs to acceptance criteria and verification.

## UI and interaction design

For affected UI, link the agreed Figma node and revision and describe the relevant
flow, states, keyboard and pointer interaction, focus, accessibility, and screen or
terminal conditions. Use the visual criteria and evidence rules in the
[Figma workflow](../design/figma-workflow.md#visual-acceptance-criteria).

## Decisions and history

Record material open questions with their impact and next owner or action. Link
the previous or replacement baseline and explain changes to accepted decisions.
Update the implemented reference with the delivery and preserve earlier decisions
in Git history or linked snapshots.
