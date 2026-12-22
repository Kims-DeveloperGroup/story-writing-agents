# Story v3 Interactive CLI design system

The [WebKit page](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=89-128)
contains the graphical screen states, including the [Tools menu with a manuscript open](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=558-33507) and the [Tools menu with the overall outline open](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1266-34837). The **전체 개요 작성** action appears in the overall outline state.
It uses the editable screen masters from [Design System](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=89-129).
The [Terminal page](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=253-14183)
maps the same actions to iTerm2 and macOS Terminal cells. It includes
[100×30 Light/Dark](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=254-14196)
and [38×12 with NO_COLOR](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=254-14597),
with [editor selectors and lobby dialogs](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=421-16043)
and [compact Editor Tools](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=262-15137).
The editor opens **문서** and **에이전트** beside the manuscript. The native references show
the [100×30 Light editor](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=615-33126),
[100×30 Dark editor](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=615-33225),
[compact Documents](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=620-33249)
and [compact Advice](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=620-33322).
The [WebKit Advice flow](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=488-37822)
supplies the interaction reference. The native [document row](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=522-32932)
and [padded button](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=548-40601)
define selection markers, keycaps and click areas.
The [CLI reference](../reference/cli.md) lists shipped actions. The [Figma workflow](figma-workflow.md#file-names-and-approved-revisions)
defines revision and work page management.
[Issue #1250](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1250)
tracks the move from typed commands to visible controls across the application.

## Korean user interface

The [Korean interface requirements](../requirements/korean-ui-localization.md)
apply to both current renderers and the human-readable CLI. The rendered
labels, state and error explanations, tooltips and accessibility text use the
same Korean terminology. Keep machine identities, shortcut tokens, document
paths, provider responses, user text, and stored history separate from rendered
labels. Menu selection and action dispatch continue using their existing
identities. Terminal layout, alignment, frame and pointer targets use display
cells for the translated text. The WebKit document declares Korean as its
interface language. The existing desktop/terminal controls, themes, and narrow
viewport behavior provide the comparison contract.

## Recent workspaces

[Recent-workspace requirements](../requirements/recent-workspaces.md) define the
shared history and interaction criteria for [#1391](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1391).

The two lobbies share a private user-local history of up to ten v3 main
workspace paths in most-recent-first order. Record a successful interactive
admission, including a direct session admission using its main root.
The history file is separate from the per-workspace Git repositories and from
the desktop's transient folder-inspection candidates. Its storage owner bounds,
validates and atomically replaces the path list. Normal admission remains usable
when the local history cannot be read or saved.

A recent row is identified by its main path. The current workspace is marked.
Choosing another row rechecks that it still admits an exact v3 main workspace
before entering that workspace's session list. Failed revalidation stays at
the existing lobby and leaves the record order available for retry. Loading the
record does not inspect its historical paths.

The WebKit lobby shows an accessible recent list with name and distinguishing
path beside the workspace controls. It accommodates all ten through scrolling
and keyboard focus. In a wide terminal, recent workspace rows are in the lobby.
At 38×12 a visible Recent workspaces action enters a compact list within the
lobby, with navigation and return to the session controls. The selected path
remains identifiable and its rendered control and pointer target agree. Both
interfaces retain ordinary folder selection and initialization.

## Themes

**Light** uses Cool Blue surfaces, navy text and a blue action color.
**Dark** uses charcoal surfaces and cyan actions. Both themes distinguish saved
state, warning and destructive decisions through a label and a color role. The
[theme examples](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=364-30847)
show the reference palettes. The CLI uses supported terminal colors for those roles.

Appearance belongs to Story's local preferences. The application uses host colors
when `NO_COLOR` is set. A focus marker, selected or checked state, and action labels
carry meaning when decoration or mouse reporting is unavailable.

## Button shortcuts

Buttons show the active shortcut beside the label. WebKit uses a bordered keycap.
Terminal controls use separate delimiters, such as `[Save] <Ctrl+S>`. The label and
keycap share one click target. Enter also activates a focused button.

In the manuscript editor, Ctrl+G opens Documents, Ctrl+R opens Tools, Ctrl+X opens
the File menu, and Ctrl+S saves. Ctrl+Q runs the editor's close action, including
its unsaved-draft decision. These shortcuts work with the cursor in the draft.
Existing function-key equivalents remain available. In the terminal, clicking the
document path or pressing Shift+Tab from the manuscript opens the grouped document
list. Numbers, letters, and Hangul go to the active input while writing. Open a
menu or focus the document list to use its displayed choice keys.
Both renderers put the specialist selector, Ask, Review saved, and Choose
references in the Advice area. F7 is shown next to both Hide advice and
Show advice in their respective states.

Opening a writing session focuses Global outline in [WebKit](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=92-307)
and in the [native terminal](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=527-33865).
The [WebKit Advice flow](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=452-15681)
and the [native Advice flow](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=527-34905)
keep the manuscript visible as writers select references, send questions and review saved passages.
Ctrl+O opens More. F9 activates the primary form action and Esc returns one level.
In [38×12 host colors](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=620-33322),
Advice shares the terminal with the document title and a line of manuscript text.

The [WebKit Overall Outline Guide](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1040-33554)
and [Terminal Overall Outline Guide](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1044-47353)
present the shared evaluation, outstanding TODOs, working outline, and Plot guidance.
Both surfaces support reviewing a proposed section edit, restoring temporary work,
and opening the working context. Compact layouts provide one pane at a time.

## Waiting states

The current lobby, manuscript, or Advice form stays visible while Story opens a
session or document or waits for an Advice response. A centered dialog shows the
operation, its context, and an indeterminate progress bar. The dialog closes when the
request returns and Story displays the result, warning, or error. Ignore once returns
to the same waiting dialog while the request continues.

WebKit uses the Story backdrop and a 6px track. The segment rests at the center when
reduced motion is enabled. Native Terminal draws the dialog and track with character
cells, including on a 38×12 terminal with host colors. [Story design revisions](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=364-30848)

## Terminal controls

| Control | Interaction |
| --- | --- |
| Action | Show the key beside its label. Clicking the control, using its displayed shortcut, or focusing it and pressing Enter runs the same action. |
| Editor menu bar | Group File, Documents, and Tools on one row with shared boundaries. Open one outlined dropdown beneath the active segment. Left and Right switch menus, Up and Down move focus, and Enter selects a command. At 38×12, keep the current item visible and page long lists within the terminal. |
| Name dialog | New session opens a text field over the lobby. Show Cancel and Create alongside their shortcuts and return focus to the lobby on cancellation. |
| Toggle or checkbox | Show `[x]` or `[ ]` beside the label. Use the focused control or click its visible target. |
| Decision | Identify the exact affected command, path or saved revision. Show a cancel path and keep a one-time warning decision separate from the original action. |
| Disabled action | Explain what is unavailable, such as Review before the first Save. Keep keyboard and pointer activation inactive. |

Use terminal cell geometry for all click targets. Recompute the mapping after a
resize, preserve a clear Escape path, and keep controls readable in narrow windows.
In host-color mode, `>` marks keyboard focus and `[x]` marks the current selection
or a checked toggle.

## Cutover

The [command map](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=107-2723)
identifies each v3 action's screen. The editor and Commit boards preserve manual Save,
saved-revision review, selected-file diff, confirmation and one-time Ignore as distinct
steps. The [#1282 browser demo](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=348-29831)
records the earlier one-key workflow with sample data. The
[#1286 verification](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1286#issuecomment-7579210515)
links the approved Ctrl shortcuts and Tools layouts. The
[historical design record](interactive-cli-design-system.md) covers earlier terminal behavior.
