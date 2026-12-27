"""Session-owned preflight and one-use authority for user writing commands."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from typing import Protocol, cast
from uuid import uuid4

from ..document_modes import AuthoringTarget
from ..writing_artifacts.authorization import (
    ReferenceAuthorizationError,
    select_reference_bytes,
)
from ._contracts import (
    AdvisoryClaim,
    AdvisoryJob,
    AskSpecialist,
    AskTextSpecialist,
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
from ..writing_artifacts.outline_review import OUTLINE_REVIEW_PATH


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
_ADVISORY_STALE = "The advisory request is no longer current. Reissue the command to continue."
_HOST_WARNING = "Some writing criteria need attention before this command."


@dataclass(slots=True)
class _AdvisoryDispatch:
    job: AdvisoryJob
    proof: tuple[object, ...]
    warnings: tuple[WritingWarning, ...]
    acknowledge: tuple[_WarningGroup, ...] = ()
    claimed: bool = False


class WritingWarningAcknowledgements:
    """Own exact saved-revision warning acknowledgements shared by one attachment."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._warnings: dict[tuple[str, ...], set[WritingWarning]] = {}

    def clear(self) -> None:
        with self._lock:
            self._warnings.clear()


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
        acknowledgements: WritingWarningAcknowledgements | None = None,
        text_only_guard: Callable[[WritingCommand], CommandResult | None] | None = None,
    ) -> None:
        self._session_id = session_id
        self._worktree_id = worktree_id
        self._host = host
        self._explain = explain
        self._text_only_guard = text_only_guard
        self._owns_acknowledgements = acknowledgements is None
        self._warning_acknowledgements = acknowledgements or WritingWarningAcknowledgements()
        # Admission and acknowledgement mutations are short synchronous sections.
        # Each owner's pending command and provider claim remain independent.
        self._lock = self._warning_acknowledgements._lock
        self._pending: PendingCommand | None = None
        self._advisory: _AdvisoryDispatch | None = None
        self._unresolved: CommandResult | None = None
        self._acknowledged = self._warning_acknowledgements._warnings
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

        return cast(CommandResult, self._submit(arguments, advisory=False))

    def begin(self, arguments: WritingArguments) -> CommandResult | AdvisoryJob:
        """Admit a command and return any advisory work separately from execution."""

        return self._submit(arguments, advisory=True)

    def _submit(
        self, arguments: WritingArguments, *, advisory: bool
    ) -> CommandResult | AdvisoryJob:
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
            if self._advisory is not None:
                return CommandResult(
                    CommandStatus.NEEDS_INPUT, command.request_id,
                    message="Finish or cancel the active advisory request first.",
                )
            if type(arguments) is AskTextSpecialist:
                if arguments.sources:
                    return CommandResult(
                        CommandStatus.NEEDS_INPUT, command.request_id,
                        message="Remove the selected references before asking a text-only question.",
                    )
                if not advisory:
                    return CommandResult(
                        CommandStatus.NEEDS_INPUT, command.request_id,
                        message="Submit a text-only question through the advisory service.",
                    )
                try:
                    blocked = self._text_only_guard(command) if self._text_only_guard is not None else CommandResult(
                        CommandStatus.NEEDS_INPUT, message="Text-only advice is unavailable in this session."
                    )
                    if blocked is not None:
                        if type(blocked) is not CommandResult or blocked.status not in {
                            CommandStatus.NEEDS_INPUT, CommandStatus.FAILED,
                            CommandStatus.STALE, CommandStatus.RECOVERY_REQUIRED,
                        }:
                            raise ValueError("invalid text-only admission")
                        return CommandResult(blocked.status, command.request_id, message=blocked.message)
                except Exception:
                    return CommandResult(CommandStatus.STALE, command.request_id, message=_ADVISORY_STALE)
                job = AdvisoryJob(command)
                self._advisory = _AdvisoryDispatch(job, (), ())
                return job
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
                provider_free = isinstance(arguments, CommitDocuments)
                if advisory and not provider_free:
                    return self._queue_advisory(
                        AdvisoryJob(command, pending_id, novel), inspected, warnings
                    )
                return CommandResult(
                    CommandStatus.AWAITING_DECISION, command.request_id,
                    pending_id=pending_id, warnings=warnings,
                    advisory_text=None if provider_free else self._advice(novel),
                    message=_HOST_WARNING,
                )
            if advisory and isinstance(arguments, (AskSpecialist, ReviewDocument)):
                return self._queue_advisory(AdvisoryJob(command), inspected, warnings)
            return self._execute(command, inspected, warnings)

    def decide(self, decision: CommandDecision) -> CommandResult:
        """Consume the exact active pending ID before rechecking or dispatching."""

        return cast(CommandResult, self._decide(decision, advisory=False))

    def begin_decision(self, decision: CommandDecision) -> CommandResult | AdvisoryJob:
        """Apply a decision and return advisory work only for an admitted request."""

        return self._decide(decision, advisory=True)

    def _decide(
        self, decision: CommandDecision, *, advisory: bool
    ) -> CommandResult | AdvisoryJob:
        if type(decision) is not CommandDecision:
            return CommandResult(CommandStatus.NEEDS_INPUT, message="Submit an Ignore or Cancel decision.")
        with self._lock:
            pending = self._pending
            if self._closed or pending is None or pending.pending_id != decision.pending_id:
                return CommandResult(CommandStatus.STALE, message=_STALE)
            command = pending.command
            if self._advisory is not None:
                if decision.choice is DecisionChoice.IGNORE:
                    return CommandResult(
                        CommandStatus.NEEDS_INPUT, command.request_id,
                        message="Wait for the Lead explanation or cancel the pending command.",
                    )
                self._advisory = None
            self._pending = None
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
            if advisory and isinstance(command.arguments, (AskSpecialist, ReviewDocument)):
                return self._queue_advisory(AdvisoryJob(command), inspected, warnings, groups)
            result = self._execute(command, inspected, warnings)
            if result.status is CommandStatus.COMPLETED:
                self._acknowledge(groups)
            return result

    def claim_advisory(self, job: AdvisoryJob) -> AdvisoryClaim:
        """Claim the exact job once before the owner starts native work outside this lock."""

        with self._lock:
            dispatch = self._advisory
            if dispatch is None or dispatch.job is not job:
                return AdvisoryClaim.STALE
            if dispatch.claimed:
                return AdvisoryClaim.ALREADY_CLAIMED
            if not self._advisory_current(dispatch):
                self._discard_advisory(dispatch)
                return AdvisoryClaim.STALE
            dispatch.claimed = True
            return AdvisoryClaim.CLAIMED

    def has_claimed_advisory(self, job: AdvisoryJob) -> bool:
        """Check that the exact executing job still belongs to this attachment."""
        with self._lock:
            dispatch = self._advisory
            return dispatch is not None and dispatch.job is job and dispatch.claimed

    def finish_advisory(
        self, job: AdvisoryJob, *, text: str | None = None, stale: bool = False
    ) -> CommandResult:
        """Accept one response for the claimed job while the owning session remains active."""

        with self._lock:
            dispatch = self._advisory
            if dispatch is None or dispatch.job is not job or not dispatch.claimed:
                return CommandResult(CommandStatus.STALE, message=_ADVISORY_STALE)
            request_id = job.command.request_id
            # Lead could expose a pending decision, while specialist advice describes
            # a captured saved revision and remains valid as advice about that revision.
            if (job.pending_id is not None and not self._advisory_current(dispatch)) or (
                job.pending_id is None and stale
            ):
                self._discard_advisory(dispatch)
                return CommandResult(CommandStatus.STALE, request_id, message=_ADVISORY_STALE)
            self._advisory = None
            if job.pending_id is not None:
                return CommandResult(
                    CommandStatus.AWAITING_DECISION, request_id,
                    pending_id=job.pending_id, warnings=dispatch.warnings,
                    advisory_text=_advisory_text(text, limit=500), message=_HOST_WARNING,
                )
            message = _advisory_text(text)
            if message is None:
                return CommandResult(
                    CommandStatus.FAILED, request_id, message="Specialist advice was unavailable."
                )
            self._acknowledge(dispatch.acknowledge)
            return CommandResult(
                CommandStatus.COMPLETED, request_id, warnings=dispatch.warnings, message=message
            )

    def cancel_advisory(self, job: AdvisoryJob) -> CommandResult:
        """Withdraw a job and revoke its associated warning decision, if any."""

        with self._lock:
            dispatch = self._advisory
            if dispatch is None or dispatch.job is not job:
                return CommandResult(CommandStatus.STALE, message=_ADVISORY_STALE)
            self._discard_advisory(dispatch)
            return CommandResult(CommandStatus.CANCELLED, job.command.request_id)

    def close(self) -> None:
        """Discard all outstanding decision authority when the owner detaches."""

        with self._lock:
            self._pending = None
            self._advisory = None
            if self._owns_acknowledgements:
                self._acknowledged.clear()
            self._closed = True

    def _queue_advisory(
        self,
        job: AdvisoryJob,
        inspected: CommandInspection,
        warnings: tuple[WritingWarning, ...],
        acknowledge: tuple[_WarningGroup, ...] = (),
    ) -> AdvisoryJob:
        self._advisory = _AdvisoryDispatch(
            job, _inspection_proof(job.command.arguments, inspected), warnings, acknowledge
        )
        return job

    def _advisory_current(self, dispatch: _AdvisoryDispatch) -> bool:
        command = dispatch.job.command
        if type(command.arguments) is AskTextSpecialist:
            if self._closed or command.arguments.sources or self._text_only_guard is None:
                return False
            try:
                return self._text_only_guard(command) is None
            except Exception:
                return False
        try:
            inspected = self._host.inspect(command)
            return (
                _inspection_proof(command.arguments, inspected) == dispatch.proof
                and _blocked(command, inspected) is None
            )
        except Exception:
            return False

    def _discard_advisory(self, dispatch: _AdvisoryDispatch) -> None:
        self._advisory = None
        if dispatch.job.pending_id is not None:
            self._pending = None

    def _acknowledge(self, groups: tuple[_WarningGroup, ...]) -> None:
        for key, findings in groups:
            if findings:
                self._acknowledged.setdefault(key, set()).update(findings)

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
                return _advisory_text(self._explain(warnings), limit=500)
            except Exception:
                pass
        return None


def _advisory_text(text: object, *, limit: int | None = None) -> str | None:
    if type(text) is not str or not text.strip() or (limit is not None and len(text) > limit):
        return None
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return text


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
        inspected.projected_review_sha256,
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
        if inspected.projected_review_sha256 is not None:
            projected.add(OUTLINE_REVIEW_PATH)
        if not inspected.commit_paths or not set(inspected.commit_paths).issubset(projected):
            return CommandResult(CommandStatus.NEEDS_INPUT, command.request_id, message="Select a confirmed Commit preview.")
    return None
