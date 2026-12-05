"""Session-owned preflight and one-use authority for user writing commands."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from hashlib import sha256
from threading import Lock
from typing import Protocol
from uuid import uuid4

from ..document_modes import AuthoringTarget
from ..writing_artifacts.authorization import (
    ReferenceAuthorizationError,
    select_reference_bytes,
)
from ._contracts import (
    AskSpecialist,
    CommandDecision,
    CommandInspection,
    CommandResult,
    CommandStatus,
    CommitDocuments,
    CreateManuscript,
    DecisionChoice,
    DeleteManuscript,
    OpenDocument,
    PendingCommand,
    RenameManuscript,
    ReviewDocument,
    SaveDocument,
    WritingArguments,
    WritingCommand,
    WritingWarning,
)
from ._parsing import decode_writing_arguments, parse_writing_arguments
from ._readiness import command_readiness_paths, inspect_readiness


class WritingCommandHost(Protocol):
    """Trusted app adapters own observation and atomic action prerequisites."""

    def inspect(self, command: WritingCommand) -> CommandInspection:
        """Capture exact execution guards, including unreconciled mutations across sessions.

        Include mutation/open/review targets and prerequisites returned by
        command_readiness_paths. For Commit, prerequisites come from the projected
        tree. Additional observed documents can retire prior warning acknowledgements.
        """
        ...

    def execute(self, command: WritingCommand, inspected: CommandInspection) -> CommandResult:
        """Compare-and-dispatch once against inspected state, with resource-level CAS.

        Execution must reject hard guard drift even between inspection and the operation.
        A Commit handler must independently validate the user's confirmed preview.
        """
        ...


_WarningGroup = tuple[tuple[str, ...], tuple[WritingWarning, ...]]
_STALE = "The pending command is no longer current. Reissue the command to continue."
_HOST_WARNING = "Some writing criteria need attention before this command."


class WritingCommandSession:
    """Serialize command admission, Ignore/Cancel, and dispatch for one editor session.

    The owner closes this service when its editing session ends. Decisions and
    acknowledgements are in-memory only. Host callbacks must not reenter this service.
    """

    def __init__(
        self,
        session_id: str,
        worktree_id: str,
        host: WritingCommandHost,
        *,
        explain: Callable[[tuple[WritingWarning, ...]], str | None] | None = None,
    ) -> None:
        self._session_id = session_id
        self._worktree_id = worktree_id
        self._host = host
        self._explain = explain
        self._lock = Lock()
        self._pending: PendingCommand | None = None
        self._unresolved: CommandResult | None = None
        self._acknowledged: dict[tuple[str, ...], set[WritingWarning]] = {}
        self._closed = False

    def submit_payload(self, name: str, values: Mapping[str, object]) -> CommandResult:
        """Adapt an explicit editor action or structured CLI/API request."""

        try:
            arguments = decode_writing_arguments(name, values)
        except (TypeError, ValueError) as exc:
            return CommandResult(CommandStatus.NEEDS_INPUT, message=str(exc))
        return self.submit(arguments)

    def submit_cli(self, argv: Sequence[str]) -> CommandResult:
        """Adapt v3 CLI tokens through the same typed preflight as editor commands."""

        try:
            arguments = parse_writing_arguments(argv)
        except (TypeError, ValueError) as exc:
            return CommandResult(CommandStatus.NEEDS_INPUT, message=str(exc))
        return self.submit(arguments)

    def submit(self, arguments: WritingArguments) -> CommandResult:
        """Bind a Python request to the app's session and run host preflight."""

        try:
            command = WritingCommand(self._session_id, self._worktree_id, uuid4().hex, arguments)
        except (TypeError, ValueError) as exc:
            return CommandResult(CommandStatus.NEEDS_INPUT, message=str(exc))

        with self._lock:
            if self._closed:
                return CommandResult(CommandStatus.STALE, command.request_id, message=_STALE)
            if self._unresolved is not None:
                return self._unresolved
            if self._pending is not None:
                return CommandResult(
                    CommandStatus.NEEDS_INPUT, command.request_id,
                    message="Resolve the pending command before submitting another.",
                )
            try:
                inspected = self._host.inspect(command)
                self._prune_observed_revisions(inspected)
                blocked = _blocked(command, inspected)
                if blocked is not None:
                    return blocked
                groups = self._warning_groups(command, inspected)
            except Exception:
                return CommandResult(CommandStatus.FAILED, command.request_id, message="Writing preflight failed.")

            warnings = _warnings(groups)
            novel = tuple(dict.fromkeys(
                warning
                for key, findings in groups
                for warning in findings
                if warning not in self._acknowledged.get(key, ())
            ))
            if novel:
                pending_id = uuid4().hex
                self._pending = PendingCommand(pending_id, command, inspected, warnings)
                return CommandResult(
                    CommandStatus.AWAITING_DECISION, command.request_id,
                    pending_id=pending_id, warnings=warnings, advisory_text=self._advice(novel),
                    message=_HOST_WARNING,
                )
            return self._execute(command, inspected, warnings)

    def decide(self, decision: CommandDecision) -> CommandResult:
        """Consume the exact active pending ID before rechecking or dispatching."""

        if type(decision) is not CommandDecision:
            return CommandResult(CommandStatus.NEEDS_INPUT, message="Submit an Ignore or Cancel decision.")
        with self._lock:
            pending = self._pending
            if self._closed or pending is None or pending.pending_id != decision.pending_id:
                return CommandResult(CommandStatus.STALE, message=_STALE)
            self._pending = None
            command = pending.command
            if decision.choice is DecisionChoice.CANCEL:
                return CommandResult(CommandStatus.CANCELLED, command.request_id)
            try:
                inspected = self._host.inspect(command)
                self._prune_observed_revisions(inspected)
                if (
                    _inspection_proof(command.arguments, inspected)
                    != _inspection_proof(command.arguments, pending.inspection)
                    or _blocked(command, inspected) is not None
                ):
                    return CommandResult(CommandStatus.STALE, command.request_id, message=_STALE)
                groups = self._warning_groups(command, inspected)
            except Exception:
                return CommandResult(CommandStatus.STALE, command.request_id, message=_STALE)

            warnings = _warnings(groups)
            if warnings != pending.warnings:
                return CommandResult(CommandStatus.STALE, command.request_id, message=_STALE)
            result = self._execute(command, inspected, warnings)
            if result.status is CommandStatus.COMPLETED:
                for key, findings in groups:
                    if findings:
                        self._acknowledged.setdefault(key, set()).update(findings)
            return result

    def close(self) -> None:
        """Discard all outstanding decision authority when the owner detaches."""

        with self._lock:
            self._pending = None
            self._acknowledged.clear()
            self._closed = True

    def _warning_groups(
        self, command: WritingCommand, inspected: CommandInspection
    ) -> tuple[_WarningGroup, ...]:
        paths = command_readiness_paths(command.arguments, commit_paths=inspected.commit_paths)
        is_commit = isinstance(command.arguments, CommitDocuments)
        if is_commit:
            key = ("commit_readiness", *sorted(inspected.commit_paths))
            revisions = inspected.projected_documents
        else:
            key = ("saved_readiness",)
            revisions = inspected.documents
        findings = inspect_readiness(paths, {revision.path: revision for revision in revisions})
        extra_key = ("host", command.name, *_command_paths(command.arguments, inspected))
        if is_commit:
            self._prune(key, findings)
        self._prune(extra_key, inspected.warnings)
        return (key, findings), (extra_key, inspected.warnings)

    def _prune_observed_revisions(self, inspected: CommandInspection) -> None:
        self._prune_saved_warnings({document.path: document.sha256 for document in inspected.documents})

    def _prune_saved_warnings(self, observed: Mapping[str, str | None]) -> None:
        key = ("saved_readiness",)
        self._prune(key, (
            warning
            for warning in self._acknowledged.get(key, ())
            if observed.get(warning.path, warning.source_sha256) == warning.source_sha256
        ))

    def _prune(self, key: tuple[str, ...], current: Iterable[WritingWarning]) -> None:
        acknowledged = self._acknowledged.get(key)
        if acknowledged is not None:
            acknowledged.intersection_update(current)
            if not acknowledged:
                del self._acknowledged[key]

    def _execute(
        self,
        command: WritingCommand,
        inspected: CommandInspection,
        warnings: tuple[WritingWarning, ...],
    ) -> CommandResult:
        try:
            result = self._host.execute(command, inspected)
            if type(result) is not CommandResult or result.status not in {
                CommandStatus.COMPLETED, CommandStatus.FAILED, CommandStatus.NEEDS_INPUT,
                CommandStatus.STALE, CommandStatus.RECOVERY_REQUIRED,
            }:
                raise ValueError("handler did not report an execution outcome")
        except Exception:
            result = CommandResult(
                CommandStatus.RECOVERY_REQUIRED,
                message="The command outcome could not be verified.",
            )
        if result.status is CommandStatus.COMPLETED and isinstance(command.arguments, SaveDocument):
            arguments = command.arguments
            saved = sha256(arguments.buffer.encode("utf-8")).hexdigest()
            self._prune_saved_warnings({arguments.path: saved})
        outcome = CommandResult(
            result.status, command.request_id,
            warnings=warnings if result.status is CommandStatus.COMPLETED else (),
            message=result.message,
        )
        if outcome.status is CommandStatus.RECOVERY_REQUIRED:
            self._unresolved = outcome
        return outcome

    def _advice(self, warnings: tuple[WritingWarning, ...]) -> str | None:
        if self._explain is not None:
            try:
                text = self._explain(warnings)
                if type(text) is str and text.strip() and len(text) <= 500:
                    text.encode("utf-8")
                    return text
            except Exception:
                pass
        return None


def _warnings(groups: tuple[_WarningGroup, ...]) -> tuple[WritingWarning, ...]:
    return tuple(dict.fromkeys(warning for _, warnings in groups for warning in warnings))


def _command_paths(arguments: WritingArguments, inspected: CommandInspection) -> tuple[str, ...]:
    if isinstance(arguments, CommitDocuments):
        return tuple(sorted(inspected.commit_paths))
    if isinstance(arguments, AskSpecialist):
        return tuple(sorted({source.path for source in arguments.sources}))
    if isinstance(arguments, ReviewDocument):
        return tuple(sorted({arguments.target.path, *(source.path for source in arguments.sources)}))
    if isinstance(arguments, OpenDocument):
        return (arguments.document_path,)
    if isinstance(arguments, RenameManuscript):
        return (arguments.path, arguments.new_path)
    return (arguments.path,)


def _inspection_proof(arguments: WritingArguments, inspected: CommandInspection) -> tuple[object, ...]:
    readiness = command_readiness_paths(arguments, commit_paths=inspected.commit_paths)
    related = set(_command_paths(arguments, inspected))
    projected = set()
    if isinstance(arguments, CommitDocuments):
        projected.update(related, readiness)
    else:
        related.update(readiness)
    return (
        inspected.head,
        inspected.state_token,
        inspected.commit_paths,
        frozenset((item.path, item.sha256) for item in inspected.documents if item.path in related),
        frozenset((item.path, item.sha256) for item in inspected.projected_documents if item.path in projected),
        inspected.warnings,
    )


def _blocked(command: WritingCommand, inspected: CommandInspection) -> CommandResult | None:
    if inspected.blocked is not None:
        return CommandResult(inspected.blocked.status, command.request_id, message=inspected.blocked.message)
    arguments = command.arguments
    documents = {document.path: document for document in inspected.documents}
    if isinstance(arguments, (SaveDocument, RenameManuscript, DeleteManuscript, ReviewDocument)):
        path = arguments.target.path if isinstance(arguments, ReviewDocument) else arguments.path
        target = documents[path]
        if target.sha256 != arguments.expected_sha256:
            return CommandResult(CommandStatus.STALE, command.request_id, message="The saved document changed.")
    if isinstance(arguments, (CreateManuscript, RenameManuscript)):
        destination = arguments.new_path if isinstance(arguments, RenameManuscript) else arguments.path
        if documents[destination].sha256 is not None:
            return CommandResult(CommandStatus.FAILED, command.request_id, message="The destination already exists.")
    if isinstance(arguments, OpenDocument):
        target = documents[arguments.document_path]
        if arguments.mode is AuthoringTarget.MANUSCRIPT and target.text is None:
            return CommandResult(CommandStatus.FAILED, command.request_id, message="The manuscript does not exist.")
    if isinstance(arguments, ReviewDocument) and arguments.target.line_range is not None:
        text = documents[arguments.target.path].text
        assert text is not None
        try:
            select_reference_bytes(text.encode("utf-8"), arguments.target.line_range)
        except ReferenceAuthorizationError:
            return CommandResult(
                CommandStatus.NEEDS_INPUT, command.request_id,
                message="Select a valid, bounded range of saved document lines.",
            )
    if isinstance(arguments, CommitDocuments):
        projected = {document.path for document in inspected.projected_documents}
        if not inspected.commit_paths or not set(inspected.commit_paths).issubset(projected):
            return CommandResult(CommandStatus.NEEDS_INPUT, command.request_id, message="Select a confirmed Commit preview.")
    return None
