# story-writing-agents

Story is a local, Git-backed writing workspace. You edit and save Markdown in the terminal editor, then choose which saved files to commit. Codex can explain a workflow warning, answer a question, or review the saved passage you select.

## Get started

Use Python 3.11 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --editable .
story init ./my-story
```

Initialization opens the terminal lobby. Enter `/session create draft` to create and open a session named `draft`. Use Tab to complete commands, `/help` to see the available controls, and `/session pause` to return to the lobby. Open the session again with `/session resume draft` or `story chat draft --workspace ./my-story`. Local editing, Save, and Commit work without signing into a provider. Use `/auth` to check the Codex CLI before requesting advice.

| In the writing session | Action |
| --- | --- |
| `/edit global_outline` | Open the overall outline |
| `/edit part_outlines` | Open the part outlines |
| `/edit character_sheets` | Open the character sheets |
| `/edit narrative_rules` | Open the narrative rules |
| `/new manuscript/part-01/opening.md` | Open a new manuscript draft |
| `/edit manuscript manuscript/part-01/opening.md` | Open an existing manuscript |
| `/rename PATH NEW_PATH` or `/delete PATH` | Manage a saved manuscript with the workspace checks |
| `/commit` | Select saved files, inspect the diff, and confirm a local commit |

In the editor, F3 selects a specialist, F4 asks a question, and F5 reviews a saved file or line range. F6 selects supporting files, F7 shows advice and evidence, and F9 saves your buffer. The execution specialist reviews style and pacing. Advice is displayed as text. Any change to the document comes from your own edits.

The app checks a command before execution. When it finds missing criteria or another workflow warning, Lead may provide an explanation. Review the warning before choosing Cancel or a one-time Ignore. Git commits retain their own preview and confirmation. The app displays the files, ranges, and saved revisions verified for each advice response.

## Existing v2 workspaces

Opening a v2 workspace shows its read-only archive. Use `/conversation` to find a conversation, `/transcript` to read it, and `/search` to find historical records. The CLI can also export the canonical archive bytes to a new file. Historical recommendations, questions, critiques, approvals, and uncertain operations are readable without granting current write authority. Create a separate v3 workspace to continue writing. Transfer individual Markdown documents using an explicit archive copy.

```sh
story archive list --workspace ./old-story
story archive export ./old-story-v2.json --workspace ./old-story
story archive copy manuscript/part-01/opening.md --workspace ./old-story \
  --into ./my-story --session draft
```

## Python

```python
from pathlib import Path

from story_writing_agents import WritingSession, initialize_writing_workspace

workspace = initialize_writing_workspace(Path("my-story"))
with WritingSession.create(workspace.root, "draft") as session:
    print(session.session_id)
```

Import the explicit document command types from `story_writing_agents.writing_commands`. Use `read_v2_archive`, `read_v2_history`, and `export_v2_archive_bytes` for historical data. See the [CLI reference](docs/reference/cli.md) for command and archive details.

## Development

The Python package is in `src/story_writing_agents/`. The [module index](PYTHON_MODULE_INDEX.md), [test policy](TEST_POLICY.md), [GitHub workflow](GITHUB_WORKFLOW.md), and [Figma workflow](docs/design/figma-workflow.md) describe development and verification. Older v2 design and format references are indexed in [docs](docs/INDEX.md).
