"""Present exact saved-file selection and user confirmation before local Commit."""

from __future__ import annotations

from .git.selected_story_commits import SelectedCommitError, SelectedCommitPreview
from .interactive_terminal import (
    ControlOutcomeKind,
    InteractivePromptInput,
    InteractiveSemanticOutput,
    InteractiveTerminal,
    MenuTheme,
    Notice,
    Prompt,
)
from .interactive_terminal.selected_commit_view import SelectedCommitView
from .workspace.session_artifact_binding import SessionArtifactBindingError
from .writing_artifacts.repository import ManualDocumentConflict
from .writing_commands import CommandDecision, CommandResult, CommandStatus, DecisionChoice, WritingWarning
from .writing_commit_host import WritingCommitHost


def open_selected_commit(
    host: WritingCommitHost, terminal: InteractiveTerminal, *, theme: MenuTheme | None = None,
) -> CommandResult | None:
    """Let the user choose and inspect saved revisions in the existing terminal."""
    view = SelectedCommitView(terminal, theme=theme)
    output = InteractiveSemanticOutput(terminal)
    try:
        candidates = host.candidates()
        groups = tuple(dict.fromkeys(item.rename_group for item in candidates))
        states = {
            item.path: ("Added" if item.before_sha256 is None else "Deleted" if item.after_sha256 is None else "Modified")
            for item in candidates
        }
        paths = view.select(groups, states=states, show_shortcuts=True)
        if not paths:
            return None
        message = InteractivePromptInput(terminal).read_prompt(Prompt("Commit message"))
        if message.kind is not ControlOutcomeKind.COMMIT or message.text is None:
            return None
        preview = host.prepare(paths, message.text)
    except SelectedCommitError as exc:
        output.write_component(Notice(str(exc)))
        return None
    except (SessionArtifactBindingError, ManualDocumentConflict):
        output.write_component(Notice("Commit requires a ready worktree and an unstaged index."))
        return None
    if not view.confirm(
        "Commit preview", _preview_text(preview), "Commit", "c", diff=preview.diff, show_shortcuts=True,
    ):
        return None
    result = host.confirm(preview.preview_id)
    if result.status is CommandStatus.AWAITING_DECISION:
        assert result.pending_id is not None
        proceed = view.confirm(
            "Commit warnings", _warning_text(result.warnings), "Ignore once", "i", show_shortcuts=True,
        )
        result = host.decide(CommandDecision(
            result.pending_id, DecisionChoice.IGNORE if proceed else DecisionChoice.CANCEL,
        ))
    if result.status is CommandStatus.COMPLETED:
        output.write_component(Notice(f"Committed {result.message}"))
    elif result.message:
        output.write_component(Notice(result.message))
    return result


def _preview_text(preview: SelectedCommitPreview) -> str:
    author = preview.identity.author
    selected = tuple(f"  {item.path}" for item in preview.paths)
    return "\n".join((
        f"Branch {preview.branch}",
        f"HEAD {preview.base_head}",
        "Index clean at preview",
        f"Author {author.name} <{author.email}>",
        "Selected files",
        *selected,
        "Message",
        preview.message,
        "Diff",
    ))


def _warning_text(warnings: tuple[WritingWarning, ...]) -> str:
    lines = []
    for warning in warnings:
        location = warning.path if warning.line is None else f"{warning.path}:{warning.line}"
        reason = warning.code.value.replace("_", " ").capitalize()
        detail = warning.related_path or warning.heading
        lines.extend((location, reason if detail is None else f"{reason} · {detail}"))
    return "\n".join(lines)
