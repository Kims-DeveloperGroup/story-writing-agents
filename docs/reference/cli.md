# Story v3 CLI

`story`, `story-writing-agents`, and `python -m story_writing_agents` use the same entry point. Codex is the advice provider in this release. Local workspace and Git commands require no provider sign-in. Antigravity advice is unavailable pending its read-delivery verification.

## Commands

| Command | Purpose |
| --- | --- |
| `story` | Find the current workspace and open the graphical workspace on macOS or the terminal workspace on other platforms |
| `story --terminal` | Open the terminal interface explicitly |
| `story chat [SESSION] [--workspace PATH] [--codex-model MODEL]` | Choose or open a v3 session or v2 archive in the terminal |
| `story gui [--workspace PATH] [--codex-model MODEL]` | Open the graphical Writing workspace on macOS |
| `story init [WORKSPACE]` | Initialize a v3 workspace and open its menu in an interactive terminal |
| `story inspect [--workspace PATH]` | Report the workspace version and read-only status as JSON |
| `story session list [--workspace PATH]` | List local writing sessions and readiness |
| `story session create SESSION [--workspace PATH]` | Provision one local writing session |
| `story session commit-status SESSION [--workspace PATH]` | Inspect the outcome of an interrupted local Commit |
| `story archive list [--workspace PATH]` | List historical v2 sessions and conversations |
| `story archive read SESSION CONVERSATION [--workspace PATH]` | Print v2 events with their original kinds, IDs, states, and readable fields |
| `story archive search QUERY [--limit N] [--workspace PATH]` | Search v2 historical text and metadata, with a default limit of 50 and maximum of 200 |
| `story archive export FILE [--workspace PATH]` | Export the exact archive bytes to a new external file and report its SHA-256 |
| `story archive copy PATH --into V3_WORKSPACE --session SESSION [--destination PATH] [--workspace PATH]` | Copy the selected saved v2 Markdown into an absent manuscript or empty core document in a v3 session |

The working directory and its ancestors are searched when an explicit workspace path is omitted. A v2 workspace opens in archive mode. A v2 source remains readable at its original location and is never promoted by `init`. Export needs an existing destination directory outside the source workspace and refuses to replace a file. A copy writes only through the v3 Save contract. Use a terminal when the resulting command requires a warning decision.

## Session creation and committed workspace state

A new v3 session starts at the verified current main commit. A user may
merge committed writing changes from a session into main using Git, then
create another session from that committed state. Existing sessions continue
from their own branch and earlier starting commit. Uncommitted writing and
uncommitted review files remain in their respective session worktrees. History
also belongs to the session that recorded it. The workspace preserves the
exact initialization root and verifies the current committed writing tree,
worktree and resource identities before admission.

## Graphical workspace

From a terminal in a v3 workspace on macOS, run `story` to open the graphical
lobby. `story gui` opens the same window and accepts a workspace path. If the
window cannot start during a default launch, Story opens the terminal interface.
Open or create a writing session to edit its Global outline immediately. Use **Documents** to switch to a manuscript or another core document.
Story shows which session or document it is opening while the next view loads.
Open **Tools** for **Source**, **Preview**, **Focus**, and **Edit**. **Save** writes the
current buffer against the opened revision. A draft stays in memory when you return to the attached session. Closing the
window lets you keep working, save the draft, or discard it. Open **Help** in
the editor to see the corresponding keyboard shortcuts.

The **Advice** pane contains the specialist selector, **Choose references**,
**Ask**, and **Review saved**, with the shortcut beside each control. Use
**Show advice** or F7 to reopen it. **Ask** uses your question and selected
references. **Review saved** uses a saved revision and
can restrict the review to an inclusive line range. **Review saved changes**
lets you select paths, inspect the exact diff, and confirm a local Git commit.
A warning asks for a separate decision.
The Advice pane keeps submitted messages and specialist responses in chronological order.
During a request the input area shows the agent, request status, indeterminate progress and
elapsed time. The submitted content remains readable, and its status distinguishes sending
from confirmed provider acceptance. You can continue editing manuscripts, select a different
document or specialist, or open another conversation. The active conversation accepts its
next message when the current request finishes. A workflow warning requires an exact
**Ignore once** or **Cancel** decision in the affected conversation.

Open **More** (Ctrl+O) in Advice and choose **Conversations** to start or reopen a
specialist conversation in the current writing session. You can read saved
history with Codex offline. A follow-up uses the conversation's specialist
and your current references. Re-review shows the earlier revision and the
current saved revision before sending the request. **Retry** lets you review
an interrupted request and submit it again. While Advice or Plot is waiting,
Story shows elapsed request time and the latest observed work status. Codex
reasoning summaries appear during a request when the provider supplies them.
When a summary or work observation is unavailable, the ordinary waiting status
remains active. The temporary summary is discarded when the request settles.

In either writing editor, open **More → History** to find earlier activities
in the current writing session, including questions, reviews, conversation turns,
Lead warnings and Outline help. Filter by conversation, agent or activity, and
select a record by its request title to open its **Transcript**. **Exchanges** lists
only observed model input and output: newly transmitted role instructions,
submitted prompts, observed messages and provider tool calls or results. Each
entry has a concise title, direction, and original event ordinal. Open
**Execution details** from Transcript to inspect settings, transport and outcomes,
recording issues, host operations, and individually recorded uncertain fragments.
**References and evidence** shows the recorded scope of selected or delivered materials. The status labels distinguish
transmission, provider acceptance, result and recording completeness. Older
conversation records may have unknown dates or unavailable exchange details.
JSON request, schema and response details use an indented reading view, including
nested objects and arrays encoded in structured request fields. WebKit uses themed
syntax colors for JSON keys and values while preserving the text and original. An observed complete message
appears as one response entry. If only message fragments were received, History
shows their combined text as one partial response, formatting a JSON prefix without
adding missing content. Open the original action for the exact request or whole
response as one document. Each captured event remains available in the history store.
History details include the requested and observed execution settings, response
limit in seconds and elapsed time when available. Provider observations and
unknown or unavailable fields are identified separately.
The browser works offline. Use **Back** or Esc to return to the previous list,
filter or editing state. In Terminal, use PgUp/PgDn to read long details.

A response timeout identifies the request limit in seconds. Advice and Plot
retain the current work and allow the existing retry actions. Cancellation and
other failures have their own outcomes.

When an operation's History record cannot be saved completely, a separate
recording warning appears with the result. **Current advice** still lets you
read the retained response in that editor when it is available.


**Settings** changes the theme and advice preferences and checks Codex sign-in.
Light and Dark share the terminal preference file. Use `story --terminal` to
open the terminal interface, including the v2 archive.

## Interactive terminal

Open the terminal interface with `story --terminal`. The lobby shows the current
workspace, local sessions, readiness, and controls for writing, Settings, Workspace,
and the v2 archive. The [terminal design](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=253-14183)
shows the 100×30 and 38×12 layouts used for iTerm2 and macOS Terminal.
**New session** opens the name field over the lobby. Enter the name, then
click **Create** or use its shortcut. **Cancel** returns to the lobby.

Use Tab or the arrow keys to move focus. Enter activates the focused control, and
the single key shown beside a button activates it directly. In the manuscript
editor, use Shift+Tab to reach the controls before using number or letter keys. Click a visible control when the terminal reports mouse events. Escape returns from a selection or cancels its
pending action. Values such as a session name, manuscript path, or search term have
their own input fields.

Ctrl+G or F2 opens the Documents dropdown in the top menu bar. To browse the
grouped document list, click the current document path or press Shift+Tab from
the draft. In a wide editor you can also click anywhere on a row in the left
panel. Scroll the list or use its page controls to reach later chapters. The
current document has a `*` and the focused row has a `>`. Switching documents
keeps each unsaved draft in the session.

The Advice panel keeps its specialist, Ask, Review saved, references and More
controls beside the manuscript. A button's padding is clickable. Release over the
same button to activate it or move outside to cancel. At 38×12, Documents and
Advice open in the editor with a manuscript line above them. F7 hides or restores
Advice, including a question in progress.

macOS Terminal uses **View → Allow Mouse Reporting**. The iTerm2 profile's
**Terminal** settings control mouse reporting. The same actions are available through
the keyboard when mouse reporting is off. [Terminal on Mac](https://support.apple.com/guide/terminal/trmlc69728a5/mac)
· [iTerm2 Terminal preferences](https://iterm2.com/documentation-preferences-profiles-terminal.html)

Open **Settings** to select **Light** or **Dark**, choose the reply language,
toggle shell advice progress, or check Codex sign-in. In the graphical Settings,
choose an agent to see its provider, model, and reasoning level. In Terminal, open
**Agent settings** and navigate the selection lists with the arrow keys, Enter,
and Esc. Codex model and reasoning choices use the catalog loaded at startup.
Choose a model to see its supported reasoning levels. Use the default entry to
clear an override. Antigravity appears as unsupported. Enter a positive whole
number in **Response timeout (seconds)** to set the request limit for all agents.
The default is 60 seconds. In Terminal, select the response timeout row and enter
the number directly. Invalid input and cancelling preserve the existing value.
The limit applies to subsequent Advice and overall-outline assistance requests,
including continuations and sessions reopened after Story restarts. Story remembers
per-agent provider, model and reasoning level, plus the response timeout, in the
current workspace. A separate workspace has independent choices. The default
entry clears an override, and a save failure preserves the previous settings.
**Done** returns to the current view.

Story remembers the appearance in its local preferences and uses
Light when the saved value is missing or invalid. With `NO_COLOR`, focus and
selection are shown through markers and labels. The terminal Markdown editor
requests a blinking vertical caret, or a steady vertical caret when
`STORY_REDUCED_MOTION` is set. It uses a deep blue caret in Light and a bright
cyan caret in Dark when cursor colors are supported. `NO_COLOR` uses the
terminal's cursor color. On exit, the editor requests the default cursor style
and resets any color it applied. The terminal controls how these requests are
rendered. During a session or document transition or an Advice request, Story
keeps the current screen visible and shows the operation in a progress dialog.

**Recent workspaces** is available in the graphical and terminal lobbies,
including when Story starts outside a writing workspace. It lists up to ten
previously opened v3 writing workspaces, newest first. Select any other workspace
to open its session list directly. The current workspace is marked, and another
successful visit moves that workspace to the top. The list is shared locally
by both interfaces and survives restarting Story. Use the Recent workspaces
control on a compact terminal to reach the list.

If a recorded directory has moved or become unavailable, Story stays in the
current lobby. Restore the directory to retry, or use **Open workspace** to
choose its new location.

The lobby has direct buttons to open, initialize, or inspect a workspace,
browse a read-only v2 archive, and check a session's Commit status. Initialization
asks you to confirm the exact location. New and reopened writing sessions start in
**Global outline** (`core_documents/global_outline.md`). Open **Documents** to edit a
different file.

In Global outline, open **Tools → Get outline help** to bring the current editor
buffer into a temporary working copy. Give Plot a line about your idea, or ask
about an outline you already have. Plot can propose a small draft or a revision
to one section, explain the reason, and identify the next required or optional
work. The current evaluation, writing status and remaining TODO counts appear
in the guide. Open the TODO panel to choose work, read its reason and record a
completion, deferral, exclusion or reopening decision. The working context shows
confirmed, pending and rejected ideas and open questions. Ask Plot to correct it.

While help is open, F2 opens Plot, F3 the working outline, F4 the original and F6
the TODO panel. Use F8 for additional actions. On narrower screens, switch the
visible pane to reach the same work. Use the proposed change's preview to compare
before and after, or apply the chosen proposal to the temporary outline. A blank
outline can start with a recommended preset. Selecting the matching preset and
accepting the proposal is enough to add the suggested text. You can also choose
your own replies for verbatim placement or use the existing outline conversion.
When the current outline needs evaluation, opening Outline Help starts the evaluation automatically.
The working outline is covered by a pane-local progress overlay while Plot evaluates it.
The evaluated content and its selection and scrolling are protected until the evaluation
finishes or fails. The Plot composer explains why additional requests are disabled.
A Plot request that evaluates the outline uses the same protection. Other independent
documents and conversations remain available, and the existing exclusive write rules apply
during automatic draft changes. After editing, request an evaluation directly or continue
with the next guide turn to refresh the review.

**Apply to editor** replaces the current editor buffer in one undoable edit (F9
while help is open). In the graphical window it returns to editable Markdown
Source so the entire replacement, including the title, shares one Undo entry.
Use **Save** to persist the Markdown and **Commit** to select saved work for Git.
Normal Close or Esc preserves recoverable guide work for the same session. Use
its explicit discard action to retire the temporary work. When the original has
changed, compare the previous working draft and current original and choose how
to proceed. The guide shows storage or evaluation warnings and available retry
actions.

Choose **Quit Story** from the lobby or the editor's **File** menu to confirm
quitting. In the terminal lobby, Esc opens the same confirmation. **Close editor**
returns to the lobby.

The same editor shortcuts work in the graphical window and the terminal while the
cursor is in the draft. Each button shows its primary key beside its name.

| Action | Primary shortcut | Function-key equivalent |
| --- | --- | --- |
| Open Documents | Ctrl+G | F2 |
| Open Tools | Ctrl+R | F8 |
| Open File menu | Ctrl+X | F10 |
| Save the active document | Ctrl+S | F9 |
| Open More in Advice | Ctrl+O | |
| Close editor | Ctrl+Q | |

F1 opens Help. F3 selects a specialist, F4 asks for advice, F5 reviews a saved
revision, F6 chooses saved references, and F7 shows or hides Advice.
The Advice area holds these selectors, questions, reviews, conversations, History, and Codex sign-in.
Use F6 from a question to select references, F9 to apply them, or Esc to return with
the previous selection. In Advice forms, F9 activates the labeled action. Follow-ups and
retries show the question before you confirm sending. Collapsing and reopening Advice
restores the form; Esc goes back one step. **File**, **Documents**, and **Tools**
share a compact menu group above the draft. In Terminal, a border separates the
open dropdown from the workspace. Click a menu name or press its shortcut to open
it. Use Left and Right to switch menus, Up and Down to highlight a command, and
Enter to select it. Press Esc or click outside the menu to return to the draft.
In a narrow terminal, Page Down and Page Up move through a long menu.

In a wide terminal, click the **Advice position** symbol in the panel header or press
Ctrl+P while Advice is visible. Choose Right, Left, or Bottom. Drag the divider or
choose **Resize Advice** in **Tools** and use the arrow keys.
Press Enter to keep the keyboard adjustment or Esc to cancel it. A narrow terminal
opens Advice in its compact panel and restores the chosen layout when it widens.

Review can target an inclusive range of saved lines. Advice separates cited evidence
from all sources read. **Source** opens the raw Markdown. **Edit source** opens the
same draft with line numbers and Markdown syntax visible. **Source** returns to
the writing view. **Preview** shows the rendered draft.
Focus opens a writing view with fewer controls. A new manuscript remains a draft
until you save it. Commit shows the exact saved paths, diff, and message. Page to the
end of the preview before confirming. A workflow warning requires a separate **Ignore
once** decision for that exact operation.

In editable fields, Left and Right move by display character, and Backspace or Delete
removes one. While composing Hangul before existing text, the cursor reserves two
display cells for the syllable. Save preserves the original Unicode and line endings.

## Read-only archive navigation

Select a saved session and conversation to open its transcript. **Include archived**
includes archived conversations in the current session. Search finds original records,
and **Read transcript** takes Count and From separately. Count alone reads the most
recent events. From starts at the specified sequence and applies Count forward.

**Export** asks you to confirm the exact new destination file. **Copy Markdown**
selects a saved v2 file, a ready v3 session, and an absent manuscript or empty core
document. Review the full physical destination and session before selecting
**Confirm copy to v3** or pressing F9. A Save warning has its own **Ignore once**
decision. The command table above lists the noninteractive archive operations.

## History and errors

V2 records retain their historical identifiers, state, sequence, batch digest, and readable fields. A historical operation with unknown outcome requires inspection before any new action. A historical approval cannot execute a v3 command. The active CLI reports command or workspace failures with exit code 2 and normal completion with exit code 0. A terminal interrupt can end the program with exit code 130.
