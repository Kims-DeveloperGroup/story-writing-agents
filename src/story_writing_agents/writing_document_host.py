"""Provider-free composition of user document commands with one ready worktree."""

from __future__ import annotations

from collections.abc import Callable

from .workspace.session_artifact_binding import SessionArtifactBinding, SessionArtifactBindingError
from .writing_artifacts.repository import ManualDocumentAction, ManualDocumentConflict, ManualDocumentEdit
from .writing_commands import (
    AskSpecialist,
    CommandInspection,
    CommandResult,
    CommandStatus,
    CreateManuscript,
    DeleteManuscript,
    DocumentRevision,
    OpenDocument,
    RenameManuscript,
    ReviewDocument,
    SaveDocument,
    WarningCode,
    WritingArguments,
    WritingCommand,
    WritingCommandSession,
    WritingWarning,
    WritingWarningAcknowledgements,
    command_readiness_paths,
)


_BindingArguments = (
    OpenDocument | CreateManuscript | SaveDocument | RenameManuscript | DeleteManuscript
    | AskSpecialist | ReviewDocument
)
_FILE_COMMANDS = (OpenDocument, CreateManuscript, SaveDocument, RenameManuscript, DeleteManuscript)
_ADVISORY_COMMANDS = (AskSpecialist, ReviewDocument)


def open_session_writing_documents(
    binding: SessionArtifactBinding,
    *,
    allow_advice: bool = False,
    on_opened: Callable[[str, DocumentRevision], None] | None = None,
    on_saved: Callable[[str, DocumentRevision], str | None] | None = None,
    acknowledgements: WritingWarningAcknowledgements | None = None,
) -> WritingCommandSession:
    """Bind file commands and optional advice preflight to the ready worktree."""
    host = _SessionWritingDocumentHost(
        binding, allow_advice=allow_advice, on_opened=on_opened, on_saved=on_saved,
    )
    return WritingCommandSession(
        host.session_id, host.worktree_id, host, acknowledgements=acknowledgements,
        text_only_guard=host.admit_text_only if allow_advice else None,
    )


def load_session_writing_document(binding: SessionArtifactBinding, path: str) -> DocumentRevision:
    """Read a saved Markdown revision for the editor under ready-worktree authority."""
    with binding.open_ready_resources() as access:
        snapshot = access.repository.inspect_manual_documents((path,))
    return _revision(*snapshot.documents[0])


class _SessionWritingDocumentHost:
    """Resolve authority and map canonical saved-file outcomes to writing commands."""

    def __init__(
        self,
        binding: SessionArtifactBinding,
        *,
        allow_advice: bool,
        on_opened: Callable[[str, DocumentRevision], None] | None,
        on_saved: Callable[[str, DocumentRevision], str | None] | None,
    ) -> None:
        self._binding = binding
        self._allow_advice = allow_advice
        self._on_opened = on_opened
        self._on_saved = on_saved
        self.session_id = binding.resources.identity.session_id
        self.worktree_id = str(binding.resources.identity.worktree_root)
        head = binding.resources.current_branch_tip
        if not head:
            raise ValueError("writing documents require a ready branch tip")
        self._head = head

    def admit_text_only(self, command: WritingCommand) -> CommandResult | None:
        """Validate attachment authority without observing writing sources or readiness."""
        if not self._allow_advice or not self._matches(command):
            return CommandResult(CommandStatus.STALE, message="The writing worktree changed.")
        try:
            with self._binding.open_ready_resources():
                pass
        except SessionArtifactBindingError:
            return CommandResult(CommandStatus.STALE, message="The saved document or writing worktree changed.")
        return None

    def inspect(self, command: WritingCommand) -> CommandInspection:
        if not self._matches(command):
            return self._blocked(CommandStatus.STALE, "The writing worktree changed.")
        arguments = command.arguments
        if not isinstance(arguments, _FILE_COMMANDS) and not (
            self._allow_advice and isinstance(arguments, _ADVISORY_COMMANDS)
        ):
            return self._blocked(CommandStatus.NEEDS_INPUT, "Choose a document file command.")
        try:
            edit = _document_edit(arguments)
            with self._binding.open_ready_resources() as access:
                snapshot = access.repository.inspect_manual_documents(_document_paths(arguments), edit)
        except (ManualDocumentConflict, SessionArtifactBindingError):
            return self._blocked(CommandStatus.STALE, "The saved document or writing worktree changed.")
        except ValueError:
            return self._blocked(CommandStatus.NEEDS_INPUT, "Choose a valid bounded UTF-8 document.")
        return CommandInspection(
            self._head,
            snapshot.fingerprint,
            tuple(_revision(path, data) for path, data in snapshot.documents),
            warnings=tuple(
                WritingWarning(WarningCode.BROKEN_REFERENCE, link.source_path, link.source_sha256,
                               line=link.line, related_path=link.target_path)
                for link in snapshot.broken_links
            ),
        )

    def execute(self, command: WritingCommand, inspected: CommandInspection) -> CommandResult:
        arguments = command.arguments
        if not self._matches(command) or inspected.head != self._head:
            return CommandResult(CommandStatus.STALE, message="The writing worktree changed.")
        if not isinstance(arguments, _FILE_COMMANDS):
            return CommandResult(CommandStatus.NEEDS_INPUT, message="Choose a document file command.")
        try:
            with self._binding.open_ready_resources() as access:
                access.repository.apply_manual_document(
                    _document_paths(arguments), _document_edit(arguments),
                    expected_fingerprint=inspected.state_token,
                )
        except ManualDocumentConflict:
            return CommandResult(CommandStatus.STALE, message="The saved document or destination changed.")
        if isinstance(arguments, OpenDocument) and self._on_opened is not None:
            document = next(
                (item for item in inspected.documents if item.path == arguments.document_path), None
            )
            if document is None:
                return CommandResult(CommandStatus.FAILED, message="The opened document could not be verified.")
            try:
                # The repository just revalidated these exact bytes by fingerprint.
                self._on_opened(command.request_id, document)
            except Exception:
                return CommandResult(CommandStatus.FAILED, message="The opened document could not be presented.")
        if isinstance(arguments, SaveDocument) and self._on_saved is not None:
            try:
                # The actual Markdown publication and ready-access exit succeeded.
                # Secondary state must never change that acknowledged outcome.
                message = self._on_saved(command.request_id, DocumentRevision(arguments.path, arguments.buffer))
                return CommandResult(CommandStatus.COMPLETED, message=message)
            except Exception:
                return CommandResult(
                    CommandStatus.COMPLETED,
                    message="The document was saved. Its outline review could not be saved.",
                )
        if isinstance(arguments, CreateManuscript):
            return CommandResult(CommandStatus.COMPLETED, message="The new manuscript buffer is ready for Save.")
        return CommandResult(CommandStatus.COMPLETED)

    def _matches(self, command: WritingCommand) -> bool:
        return command.session_id == self.session_id and command.worktree_id == self.worktree_id

    def _blocked(self, status: CommandStatus, message: str) -> CommandInspection:
        return CommandInspection(self._head, "unavailable", blocked=CommandResult(status, message=message))


def _document_paths(arguments: _BindingArguments) -> tuple[str, ...]:
    if isinstance(arguments, OpenDocument):
        targets = (arguments.document_path,)
    elif isinstance(arguments, RenameManuscript):
        targets = (arguments.path, arguments.new_path)
    elif isinstance(arguments, ReviewDocument):
        targets = (arguments.target.path,)
    elif isinstance(arguments, AskSpecialist):
        targets = ()
    else:
        targets = (arguments.path,)
    return tuple(dict.fromkeys((*targets, *command_readiness_paths(arguments))))


def _document_edit(arguments: WritingArguments) -> ManualDocumentEdit | None:
    if isinstance(arguments, SaveDocument):
        return ManualDocumentEdit(
            ManualDocumentAction.SAVE, arguments.path, arguments.expected_sha256,
            content=arguments.buffer.encode("utf-8"),
        )
    if isinstance(arguments, RenameManuscript):
        return ManualDocumentEdit(
            ManualDocumentAction.RENAME, arguments.path, arguments.expected_sha256,
            destination=arguments.new_path,
        )
    if isinstance(arguments, DeleteManuscript):
        return ManualDocumentEdit(ManualDocumentAction.DELETE, arguments.path, arguments.expected_sha256)
    return None


def _revision(path: str, data: bytes | None) -> DocumentRevision:
    return DocumentRevision(path, None if data is None else data.decode("utf-8"))
