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
from .writing_ui_text import command_message, warning_heading, warning_label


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
            item.path: ("추가됨" if item.before_sha256 is None else "삭제됨" if item.after_sha256 is None else "수정됨")
            for item in candidates
        }
        paths = view.select(groups, states=states, show_shortcuts=True)
        if not paths:
            return None
        message = InteractivePromptInput(terminal).read_prompt(Prompt("커밋 메시지"))
        if message.kind is not ControlOutcomeKind.COMMIT or message.text is None:
            return None
        preview = host.prepare(paths, message.text)
    except SelectedCommitError as exc:
        output.write_component(Notice(command_message(str(exc))))
        return None
    except (SessionArtifactBindingError, ManualDocumentConflict):
        output.write_component(Notice("커밋하려면 준비된 작업 트리와 스테이징되지 않은 인덱스가 필요합니다."))
        return None
    if not view.confirm(
        "커밋 미리보기", _preview_text(preview), "커밋", "c", diff=preview.diff, show_shortcuts=True,
    ):
        return None
    result = host.confirm(preview.preview_id)
    if result.status is CommandStatus.AWAITING_DECISION:
        assert result.pending_id is not None
        proceed = view.confirm(
            "커밋 경고", _warning_text(result.warnings), "한 번 무시", "i", show_shortcuts=True,
        )
        result = host.decide(CommandDecision(
            result.pending_id, DecisionChoice.IGNORE if proceed else DecisionChoice.CANCEL,
        ))
    if result.status is CommandStatus.AWAITING_COMMIT_CONFIRMATION:
        assert result.pending_id is not None
        confirmed = view.confirm(
            "최종 커밋 확인", _preview_text(preview), "커밋", "c", diff=preview.diff, show_shortcuts=True,
        )
        result = host.finish_confirmation(result.pending_id, approved=confirmed)
    if result.status is CommandStatus.COMPLETED:
        output.write_component(Notice(f"커밋 완료 {result.message}"))
    elif result.message:
        output.write_component(Notice(command_message(result.message, result.status)))
    return result


def _preview_text(preview: SelectedCommitPreview) -> str:
    author = preview.identity.author
    selected = tuple(f"  {item.path}" for item in preview.paths)
    return "\n".join((
        f"브랜치 {preview.branch}",
        f"HEAD {preview.base_head}",
        "미리보기 시 인덱스 변경 없음",
        f"작성자 {author.name} <{author.email}>",
        "선택한 파일",
        *selected,
        "메시지",
        preview.message,
        "변경 내용",
    ))


def _warning_text(warnings: tuple[WritingWarning, ...]) -> str:
    lines = []
    for warning in warnings:
        location = warning.path if warning.line is None else f"{warning.path}:{warning.line}"
        reason = warning_label(warning.code.value)
        detail = warning.related_path or warning_heading(warning.heading)
        lines.extend((location, reason if detail is None else f"{reason} · {detail}"))
    return "\n".join(lines)
