# Story v3 CLI

`story`, `story-writing-agents`, and `python -m story_writing_agents` use the same entry point. Codex is the advice provider in this release. Local workspace and Git commands require no provider sign-in. Antigravity advice is unavailable pending its read-delivery verification.

## Commands

| Command | Purpose |
| --- | --- |
| `story` | Find the current workspace and open the interactive menu |
| `story --terminal` | Open the terminal interface explicitly |
| `story chat [SESSION] [--workspace PATH] [--codex-model MODEL]` | Choose or open a v3 session, or open a v2 archive |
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

## Graphical preview

From a v3 workspace on macOS, run `story gui` to open the graphical lobby.
Open or create a writing session and choose a manuscript or core document.
The editor offers **Source**, **Preview**, and **Focus**. **Save** writes the
current buffer against the opened revision. A draft stays in memory when you return to the attached session. Closing the
window lets you keep working, save the draft, or discard it. Open **Help** in
the editor to see the corresponding keyboard shortcuts.

Choose a specialist and saved references in **Advice**. **Ask** uses your
question and selected references. **Review saved** uses a saved revision and
can restrict the review to an inclusive line range. **Review saved changes**
lets you select paths, inspect the exact diff, and confirm a local Git commit.
A warning asks for a separate decision.

**Settings** changes the theme and advice preferences and checks Codex sign-in.
Light and Dark share the terminal preference file. Use `story --terminal` to
open the terminal interface, including the v2 archive.

## Interactive terminal

On a screen-capable terminal, Story opens the writing lobby immediately. The lobby
shows the local workspace, session cards and readiness, and visible controls for opening
or creating a session, opening Settings or Workspace tools, and browsing the v2 archive.
Use Tab or the arrow keys to focus controls and Enter to activate them. You can also
click a visible control when the terminal reports mouse clicks. Press Escape to use the
command prompt. Line-only terminals start at that prompt.

The prompt shows the current scope as `story[lobby]>`, `story[SESSION]>`, or `story[archive]>`. Type `/` to see available commands in a capable terminal and press Tab to complete the highlighted suggestion. On a line-only terminal, enter the complete command. `/help [COMMAND]` and `/?` show context-specific help. `/quit` and `/exit` close Story. On supported local macOS and Linux desktop terminals, a leading `/` temporarily selects an available English keyboard input source. Story restores the OS default or the source it captured at startup after submission, cancellation, or removal of the leading slash. See the [command input language reference](interactive-terminal.md#command-input-language) for platform and fallback details.

At the v3 lobby or writing prompt, press Enter on an empty line to open **Actions**.
Use the arrow keys or Tab to move, Enter to select, and Escape to return to the prompt.
When the terminal reports mouse clicks, the menu also accepts a left click on a visible
option. Line-only terminals keep the command interface.

Open **Settings** in the workspace lobby to choose **Light** or **Dark**, set the
advice model and reply language, toggle shell advice progress, or check Codex sign-in.
**Done** or Escape returns you to the same lobby page. From the command prompt,
**Actions → Settings → Appearance** also sets the theme. Story remembers the selection
in its local preferences under the user's
configuration directory. A missing preference uses Light. Story also uses Light and
shows a notice if a saved preference is invalid or unreadable. When `NO_COLOR`
is enabled, the menu uses host colors and retains its focus and selection labels.
See the [v3 Interactive CLI design system](../design/interactive-cli-v3.md).

On macOS, Terminal uses **View → Allow Mouse Reporting**. In iTerm2, the
active profile's **Terminal** settings must enable mouse reporting and mouse
clicks. Arrow keys, Tab, Enter, and Escape operate the same actions when the
host keeps mouse reports off. [Terminal on Mac](https://support.apple.com/guide/terminal/trmlc69728a5/mac) · [iTerm2 Terminal preferences](https://iterm2.com/documentation-preferences-profiles-terminal.html)

Choose **Actions → Workspace tools** to open a different workspace, inspect
its local status, initialize a v3 folder, open a read-only v2 archive, or check
Codex sign-in. **Inspect Commit status** also works for sessions that cannot
be attached. Initialization
asks for the exact location before writing. **Actions → Settings → Advice settings**
opens model and reply-language controls, including the workspace defaults.

| Writing workspace command | Purpose |
| --- | --- |
| `/session` or `/session list` | List local sessions and readiness |
| `/session create NAME` | Create and open a session |
| `/session resume [NAME]` | Open the named session, the last ready session visited in this terminal, or the sole ready session |
| `/session pause` | Close the current session and return to the lobby |
| `/auth` | Check the local Codex CLI sign-in and show login guidance |
| `/settings` | Show the current Codex model and reply language |
| `/settings model MODEL` or `/settings language LANG` | Set an override for this terminal, or pass `default` to clear it |
| `/progress [on\|off\|toggle]` or `/toggle` | Control whether shell advice keeps a progress frame |

In an attached session, choose **Actions → Writing tools** to open a document,
create or manage manuscripts, preview and Commit selected files, or inspect the
outcome of an interrupted Commit. The editor toolbar opens the document and
specialist selectors, references, Ask, Review, and advice history. **Preview**
reads the draft as Markdown and **Focus** folds away the advice panel. **Save**
writes the active document explicitly. Press F10 to open the same toolbar actions
with the keyboard.

From the lobby, you can also enter an existing session ID or `/new SESSION`. Within a session, use `/edit MODE [PATH]`, `/new PATH`, `/rename PATH NEW_PATH`, `/delete PATH`, or `/commit`. The corresponding bare forms remain available. Core modes are `global_outline`, `part_outlines`, `character_sheets`, and `narrative_rules`. Supply an existing canonical Markdown path for `manuscript`. A newly created manuscript is a draft until you save it. A model override applies to roles configured to use Codex.

After the app presents a workflow warning, a separate Ignore decision continues that exact command once. Deletion requires confirmation of the named manuscript. Commit presents the exact saved paths, diff, and message. Mark complete rename groups and page to the end of the preview to enable Commit. Confirm any warning separately before writing the local session ref.

Press F3 to select a specialist, F4 for Ask, F5 for Review, F6 to pick supporting files, F7 to inspect advice and its evidence, and F9 to Save. A Review applies to the selected saved revision and may target a range of saved lines. The evidence panel distinguishes all read sources from the citations behind the advice. The editor displays its own working indicator during Ask and Review.

In the document, Ask and the Review range field, use Left and Right to move
by visible character and Backspace or Delete to remove it. Before existing text,
the cursor leaves two display cells for one composing Hangul syllable. Save
keeps the document's original Unicode and line endings, and Review validates
the entered range against the saved revision.

## Read-only archive navigation

At `story[archive]>`, press Enter on an empty line for **Archive actions**.
Browse or filter conversations, toggle archived results, and select the
displayed session and conversation. **Read transcript** accepts Count and From
separately. With Count alone it reads the last events. From starts at the
specified sequence and applies Count forward. Search and Export use the same
read-only archive service. Export asks you to confirm the exact new file path.

**Copy saved manuscript** selects an existing archive document and a ready v3
session. Choose a new manuscript path or an empty core document, then review
the exact destination before saving. A Save warning requires a separate
**Ignore once** decision. The archive and original file bytes remain read-only.

| Archive command | Purpose |
| --- | --- |
| `/conversation` or `/conversation list [--all] [QUERY]` | Find a saved conversation |
| `/conversation resume [ID]` | Select a conversation to read. Use `SESSION/ID` if an ID appears in several sessions |
| `/search QUERY` | Search historical text |
| `/transcript [ID [COUNT] [--from SEQUENCE]]` | Read the selected or named conversation. With COUNT alone, read the last COUNT events. With `--from`, start at that sequence and apply COUNT forward |

Use `/list` to list archived sessions and conversations, `/read SESSION CONVERSATION` to read a complete conversation, and `/export FILE` to export the archive to a new path. The plain archive commands `list`, `read SESSION CONVERSATION`, `search QUERY`, `export FILE`, and `exit` remain available.

## History and errors

V2 records retain their historical identifiers, state, sequence, batch digest, and readable fields. A historical operation with unknown outcome requires inspection before any new action. A historical approval cannot execute a v3 command. The active CLI reports command or workspace failures with exit code 2 and normal completion with exit code 0. A terminal interrupt can end the program with exit code 130.
