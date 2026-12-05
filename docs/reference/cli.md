# Story v3 CLI

`story`, `story-writing-agents`, and `python -m story_writing_agents` use the same entry point. Codex is the advice provider in this release. Local workspace and Git commands require no provider sign-in. Antigravity advice is unavailable pending its read-delivery verification.

## Commands

| Command | Purpose |
| --- | --- |
| `story` | Find the current workspace and open the interactive menu |
| `story chat [SESSION] [--workspace PATH] [--codex-model MODEL]` | Choose or open a v3 session, or open a v2 archive |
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

## Writing menu

Enter an existing session ID or `new SESSION`. The session accepts `edit MODE [PATH]`, `new PATH`, `rename PATH NEW_PATH`, `delete PATH`, `commit`, `help`, and `exit`. Core modes are `global_outline`, `part_outlines`, `character_sheets`, and `narrative_rules`. Supply an existing canonical Markdown path for `manuscript`. A newly created manuscript is a draft until you save it.

After the app presents a workflow warning, a separate Ignore decision continues that exact command once. Deletion requires confirmation of the named manuscript. Commit presents a separate selection, diff, and message for confirmation before writing the local session ref.

Press F3 to select a specialist, F4 for Ask, F5 for Review, F6 to pick supporting files, F7 to inspect advice and its evidence, and F9 to Save. A Review applies to the selected saved revision and may target a range of saved lines. The evidence panel distinguishes all read sources from the citations behind the advice.

## History and errors

V2 records retain their historical identifiers, state, sequence, batch digest, and readable fields. A historical operation with unknown outcome requires inspection before any new action. A historical approval cannot execute a v3 command. The active CLI reports command or workspace failures with exit code 2 and normal completion with exit code 0. A terminal interrupt can end the program with exit code 130.
