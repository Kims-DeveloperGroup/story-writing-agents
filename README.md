# story-writing-agents

Story is a local, Git-backed writing workspace. Edit and save Markdown in a graphical window or in your terminal, then choose which saved files to commit. Codex can explain a workflow warning, answer a question, or review the saved passage you select.

## Get started

Use Python 3.11 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --editable .
story init ./my-story
```

Initialization opens the terminal lobby. Choose **+ 새 세션**, and enter a session name. New and reopened sessions put the cursor in **전체 개요**. To return later, run `story` from the workspace. On macOS it opens the WebKit window. Use `story --terminal` or `story chat` to work in the terminal.

The editor's top menu bar contains **파일**, **문서**, and **도구**. Open **문서** to switch drafts, or choose **파일** to create or manage a manuscript. **파일 → 변경 사항 검토** lets you select files, inspect the diff, and confirm a local commit. Click a menu or use its shortcut. Use the arrow keys to navigate, Enter to choose an item, and Esc to return to writing.

Local editing, Save, and Commit work without signing into a provider. In **설정**, open the Codex sign-in status before requesting advice.

In the editor, **에이전트** is the panel for questions, reviews, and specialist responses. F3 selects a specialist, F4 asks a question, and F5 reviews a saved file or line range. F6 selects supporting files and F7 shows or hides the Advice area. **더 보기** (Ctrl+O) opens conversations, history, and Codex sign-in. You can choose references while drafting a question. Esc returns to the question with its text intact. F9 runs the labeled action in an Advice form and saves your buffer when the document has focus. The execution specialist reviews style and pacing. Advice is displayed as text. Any change to the document comes from your own edits.

In the graphical editor or a wide terminal, open **에이전트 위치** from the panel header to move Advice to the left, right, or bottom of the manuscript. In Terminal, Ctrl+P opens that menu while the panel is visible. Drag the divider to resize Advice. In the graphical editor, focus the divider with Tab and use the arrow keys. In Terminal, choose **에이전트 크기 조절** in **도구** and use the arrow keys, then press Enter to apply the size or Esc to cancel.

Story checks an action before running it. When it finds missing criteria or another workflow warning, Lead may provide an explanation. Review the warning before choosing Cancel or a one-time Ignore. Git commits retain their own preview and confirmation. The app displays the files, ranges, and saved revisions verified for each advice response.

## Existing v2 workspaces

Opening a v2 workspace shows its read-only archive. Choose a conversation to open its transcript, or use **기록 검색** to find historical text. You can export exact archive bytes to a new file. Historical recommendations, questions, critiques, approvals, and uncertain operations remain readable without granting current write access. Create a separate v3 workspace to continue writing and use the archive copy action to transfer individual Markdown documents.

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

Run automated tests with [GitHub Actions](https://github.com/Kims-DeveloperGroup/story-writing-agents/actions/workflows/pr-validation.yml).
PR validation starts on source changes. For a focused run, choose **Run workflow**,
select the branch and the `affected` scope, and provide the canonical test IDs.
[Actual agent calls and client checks](TEST_POLICY.md#local-live-and-client-verification)
can run directly on the local host without coordinating test slots.

The Python package is in `src/story_writing_agents/`. The [module index](PYTHON_MODULE_INDEX.md), [test policy](TEST_POLICY.md), [GitHub workflow](GITHUB_WORKFLOW.md), and [Figma workflow](docs/design/figma-workflow.md) describe development and verification. Older v2 design and format references are indexed in [docs](docs/INDEX.md).
