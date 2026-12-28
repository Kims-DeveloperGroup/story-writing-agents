"""App-owned admission for selected, explicitly confirmed Git commits."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from threading import RLock
from uuid import uuid4

from .git.repository_lock import lock_git_repository
from .git.selected_story_commits import (
    SelectedCommitError,
    SelectedCommitPath,
    SelectedCommitPathSummary,
    SelectedCommitPreview,
    SelectedCommitResult,
    SelectedCommitState,
    SelectedStoryCommit,
    inspect_selected_commit_recovery,
    reconcile_selected_commit,
)
from .workspace.session_artifact_binding import (
    SessionArtifactAccess,
    SessionArtifactBinding,
    SessionArtifactBindingError,
    compose_session_artifact_binding,
)
from .writing_artifacts.relationship_policy import project_selected_link_breaks
from .writing_artifacts.outline_review import OUTLINE_REVIEW_PATH
from .writing_artifacts.repository import ManualDocumentConflict
from .writing_commands import (
    CommandDecision,
    CommandInspection,
    CommandResult,
    CommandStatus,
    CommitDocuments,
    DecisionChoice,
    DocumentRevision,
    WarningCode,
    WritingCommand,
    WritingCommandSession,
    WritingWarning,
    command_readiness_paths,
)


_NEWLINE = re.compile(rb"\r\n|\r|\n")
_STALE = "This Commit preview changed. Review a new preview before committing."


@dataclass(frozen=True, slots=True)
class _FinalCommitConfirmation:
    approval_id: str
    warning_id: str


class WritingCommitHost:
    """Keep user confirmation and the command warning decision independent."""

    def __init__(self, binding: SessionArtifactBinding) -> None:
        self._lock = RLock()
        self._preview: SelectedCommitPreview | None = None
        self._warnings: tuple[WritingWarning, ...] = ()
        self._confirmed: str | None = None
        self._pending: str | None = None
        self._final_confirmation: _FinalCommitConfirmation | None = None
        self._recovery_required = False
        self._closed = False
        self._bind(binding)

    def candidates(self) -> tuple[SelectedCommitPathSummary, ...]:
        """List only exact saved changes eligible for the current session."""
        with self._lock, self._binding.open_ready_resources() as access:
            return self._git.candidates(
                access.prepare_selected_commit_lease(),
                read_selection=self._reader(access),
            )

    def prepare(self, selected_paths: tuple[str, ...], message: str) -> SelectedCommitPreview:
        """Preview this tree and message without granting permission to commit."""
        with self._lock:
            if self._closed or self._pending is not None or self._final_confirmation is not None or self._recovery_required:
                raise ValueError("Resolve the current Commit before creating a preview.")
            self._clear_preview()
            with self._binding.open_ready_resources() as access:
                base_documents: dict[str, bytes] = {}
                preview = self._git.prepare(
                    access.prepare_selected_commit_lease(),
                    selected_paths=selected_paths,
                    message=message,
                    read_selection=self._reader(access, base_documents),
                )
                if any(item.path != OUTLINE_REVIEW_PATH for item in preview.paths):
                    self._warnings = _link_warnings(base_documents, preview.projected_documents)
            self._preview = preview
            return preview

    def confirm(self, preview_id: str) -> CommandResult:
        """Consume the UI's explicit Commit approval for the exact current preview."""
        with self._lock:
            active = self._preview
            if active is None or active.preview_id != preview_id or self._confirmed is not None:
                return CommandResult(CommandStatus.STALE, message=_STALE)
            self._confirmed = preview_id
            return self._settle(self._commands.submit(CommitDocuments(preview_id)))

    def decide(self, decision: CommandDecision) -> CommandResult:
        """Consume the warning decision before offering a new final approval."""
        with self._lock:
            if self._pending != decision.pending_id:
                return CommandResult(CommandStatus.STALE, message=_STALE)
            if decision.choice is DecisionChoice.CANCEL:
                return self._settle(self._commands.decide(decision))
            request_id = self._commands.pending_request_id(decision.pending_id)
            if request_id is None:
                self._commands.decide(CommandDecision(decision.pending_id, DecisionChoice.CANCEL))
                return self._settle(CommandResult(CommandStatus.STALE, message=_STALE))
            final_id = uuid4().hex
            self._final_confirmation = _FinalCommitConfirmation(final_id, decision.pending_id)
            self._pending = None
            return CommandResult(
                CommandStatus.AWAITING_COMMIT_CONFIRMATION, request_id, pending_id=final_id,
            )

    def finish_confirmation(self, final_id: str, *, approved: bool) -> CommandResult:
        """Consume only the post-warning confirmation for this exact preview."""
        if type(approved) is not bool:
            raise ValueError("Final Commit confirmation requires an explicit decision.")
        with self._lock:
            current = self._final_confirmation
            if current is None or current.approval_id != final_id:
                return CommandResult(CommandStatus.STALE, message=_STALE)
            self._final_confirmation = None
            choice = DecisionChoice.IGNORE if approved else DecisionChoice.CANCEL
            return self._settle(self._commands.decide(CommandDecision(current.warning_id, choice)))

    def inspect_recovery(self) -> SelectedCommitResult | None:
        """Read recorded facts and leave an uncertain outcome untouched."""
        identity = self._binding.resources.identity
        return inspect_writing_commit(identity.main_root, identity.session_id)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._commands.close()
            self._clear_preview()

    def inspect(self, command: WritingCommand) -> CommandInspection:
        preview = self._approved(command)
        if preview is None:
            return self._stale_inspection()
        paths = tuple(item.path for item in preview.paths)
        try:
            with self._binding.open_ready_resources() as access:
                verified = self._git.validate(
                    access.prepare_selected_commit_lease(), preview,
                    read_selection=self._reader(access),
                )
        except (SelectedCommitError, SessionArtifactBindingError, ManualDocumentConflict, ValueError):
            return self._stale_inspection()
        if not verified:
            return self._stale_inspection()
        required = command_readiness_paths(command.arguments, commit_paths=paths)
        projected = tuple(
            DocumentRevision(
                path,
                preview.projected_documents[path].decode("utf-8")
                if path in preview.projected_documents else None,
            )
            for path in dict.fromkeys((*paths, *required))
            if path != OUTLINE_REVIEW_PATH
        )
        return CommandInspection(
            preview.base_head, preview.preview_id,
            projected_documents=projected, commit_paths=paths, warnings=self._warnings,
            projected_review_sha256=preview.projected_review_sha256,
        )

    def execute(self, command: WritingCommand, inspected: CommandInspection) -> CommandResult:
        preview = self._approved(command)
        if preview is None or inspected.state_token != preview.preview_id:
            return CommandResult(CommandStatus.STALE, message=_STALE)
        try:
            with self._binding.open_ready_resources() as access:
                outcome = self._git.commit(
                    access.prepare_selected_commit_lease(), preview,
                    confirmed_preview_id=preview.preview_id,
                    read_selection=self._reader(access),
                    on_commit_expected=access.expect_selected_commit_head,
                )
        except (SelectedCommitError, ManualDocumentConflict):
            return CommandResult(CommandStatus.STALE, message=_STALE)
        except SessionArtifactBindingError:
            return CommandResult(CommandStatus.RECOVERY_REQUIRED, message="Inspect the recorded Commit outcome.")
        if outcome.settlement_required:
            return CommandResult(CommandStatus.RECOVERY_REQUIRED, message="Inspect the recorded Commit outcome.")
        if outcome.state is SelectedCommitState.COMMITTED:
            return CommandResult(CommandStatus.COMPLETED, message=outcome.commit_id)
        if outcome.state is SelectedCommitState.NOT_COMMITTED:
            return CommandResult(CommandStatus.FAILED, message="The confirmed Commit did not update the session branch.")
        return CommandResult(CommandStatus.RECOVERY_REQUIRED, message="Inspect the recorded Commit outcome.")

    def _bind(self, binding: SessionArtifactBinding) -> None:
        self._binding = binding
        resources = binding.resources
        self._git = SelectedStoryCommit(
            resources, binding.worktree_identity,
            allow_outline_review=binding.manifest.allow_writing_history,
        )
        self._commands = WritingCommandSession(resources.identity.session_id, str(resources.identity.worktree_root), self)

    def _settle(self, result: CommandResult) -> CommandResult:
        if result.status is CommandStatus.AWAITING_DECISION:
            self._pending = result.pending_id
            return result
        self._clear_preview()
        if result.status is CommandStatus.RECOVERY_REQUIRED:
            self._recovery_required = True
        if result.status is CommandStatus.COMPLETED:
            self._commands.close()
            identity = self._binding.resources.identity
            try:
                self._bind(compose_session_artifact_binding(identity.main_root, identity.session_id))
            except SessionArtifactBindingError:
                self._recovery_required = True
        return result

    def _clear_preview(self) -> None:
        self._preview = None
        self._warnings = ()
        self._confirmed = None
        self._pending = None
        self._final_confirmation = None

    def _approved(self, command: WritingCommand) -> SelectedCommitPreview | None:
        active = self._preview
        identity = self._binding.resources.identity
        if (
            active is None or not isinstance(command.arguments, CommitDocuments)
            or command.session_id != identity.session_id
            or command.worktree_id != str(identity.worktree_root)
            or command.arguments.preview_id != active.preview_id
            or self._confirmed != active.preview_id
        ):
            return None
        return active

    def _stale_inspection(self) -> CommandInspection:
        return CommandInspection(
            self._binding.resources.current_branch_tip or "unavailable", "stale",
            blocked=CommandResult(CommandStatus.STALE, message=_STALE),
        )

    def _reader(
        self, access: SessionArtifactAccess,
        observed_base: dict[str, bytes] | None = None,
    ) -> Callable[[Mapping[str, bytes], tuple[str, ...] | None], tuple[SelectedCommitPath, ...]]:
        def read(
            base: Mapping[str, bytes], paths: tuple[str, ...] | None,
        ) -> tuple[SelectedCommitPath, ...]:
            if observed_base is not None:
                observed_base.update(
                    (path, content) for path, content in base.items() if path != OUTLINE_REVIEW_PATH
                )
            repository = access.repository
            capture = (
                repository.capture_saved_commit_changes
                if self._binding.manifest.allow_writing_history
                else repository.capture_saved_document_changes
            )
            return tuple(
                SelectedCommitPath(
                    item.path, item.before_sha256, item.after_sha256,
                    item.content, item.receipt_id, item.rename_group,
                )
                for item in capture(base, selected_paths=paths)
            )

        return read


def inspect_writing_commit(root: Path, session_id: str) -> SelectedCommitResult | None:
    """Inspect the last Commit independently of the worktree's index readiness."""
    with lock_git_repository(root) as lease:
        return inspect_selected_commit_recovery(lease, session_id)


def reconcile_writing_commit(root: Path, session_id: str) -> SelectedCommitResult | None:
    """Settle only a recorded exact Commit under an explicit recovery operation."""
    with lock_git_repository(root) as lease:
        return reconcile_selected_commit(lease, session_id)


def _link_warnings(
    base: Mapping[str, bytes], projected: Mapping[str, bytes],
) -> tuple[WritingWarning, ...]:
    edges = project_selected_link_breaks(base, projected)
    positions: dict[str, tuple[int, int, str]] = {}
    warnings = []
    for edge in edges:
        path = edge.source_path
        data = projected[path]
        prior = positions.get(path)
        cursor, line, digest = prior if prior is not None else (0, 1, sha256(data).hexdigest())
        end = edge.destination_start_utf8_byte
        line += sum(1 for _ in _NEWLINE.finditer(data, cursor, end))
        positions[path] = (end, line, digest)
        warnings.append(WritingWarning(WarningCode.BROKEN_REFERENCE, path, digest, line=line, related_path=edge.target_path))
    return tuple(dict.fromkeys(warnings))
