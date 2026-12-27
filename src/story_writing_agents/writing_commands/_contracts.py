"""Closed request, inspection, and decision records for user writing commands."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
import re

from ..agents import SPECIALIST_IDS
from ..document_modes import AuthoringTarget
from ..writing_artifacts import (
    MAX_REFERENCE_COUNT,
    ArtifactKind,
    ArtifactReference,
    canonical_artifact_kind,
)
from ..writing_artifacts.outline_review import OUTLINE_REVIEW_PATH, is_selected_commit_path


@dataclass(frozen=True, slots=True)
class OpenDocument:
    mode: AuthoringTarget
    path: str | None = None

    def __post_init__(self) -> None:
        if type(self.mode) is not AuthoringTarget:
            raise ValueError("select a writing mode")
        if self.mode is AuthoringTarget.MANUSCRIPT:
            _path(self.path, manuscript_only=True)
        elif self.path is not None and self.path != self.mode.value:
            raise ValueError("the core document path is fixed by its mode")

    @property
    def document_path(self) -> str:
        return self.path if self.path is not None else self.mode.value


@dataclass(frozen=True, slots=True)
class CreateManuscript:
    path: str

    def __post_init__(self) -> None:
        _path(self.path, manuscript_only=True)


@dataclass(frozen=True, slots=True)
class SaveDocument:
    path: str
    expected_sha256: str | None
    buffer: str = field(repr=False)

    def __post_init__(self) -> None:
        _path(self.path)
        if self.expected_sha256 is not None:
            _digest(self.expected_sha256)
        _text(self.buffer, nonblank=False)


@dataclass(frozen=True, slots=True)
class RenameManuscript:
    path: str
    new_path: str
    expected_sha256: str

    def __post_init__(self) -> None:
        _path(self.path, manuscript_only=True)
        _path(self.new_path, manuscript_only=True)
        if self.new_path == self.path:
            raise ValueError("choose a different manuscript path")
        _digest(self.expected_sha256)


@dataclass(frozen=True, slots=True)
class DeleteManuscript:
    path: str
    expected_sha256: str
    confirmed: bool

    def __post_init__(self) -> None:
        _path(self.path, manuscript_only=True)
        _digest(self.expected_sha256)
        if self.confirmed is not True:
            raise ValueError("confirm deletion before requesting it")


@dataclass(frozen=True, slots=True)
class AskSpecialist:
    agent_id: str
    question: str = field(repr=False)
    sources: tuple[ArtifactReference, ...] = ()
    mode: AuthoringTarget | None = None

    def __post_init__(self) -> None:
        _specialist(self.agent_id, self.sources)
        _text(self.question)
        if self.mode is not None and type(self.mode) is not AuthoringTarget:
            raise ValueError("select a writing mode")


@dataclass(frozen=True, slots=True)
class AskTextSpecialist:
    """An explicit standalone question with an explicit source selection."""

    agent_id: str
    question: str = field(repr=False)
    sources: tuple[ArtifactReference, ...]

    def __post_init__(self) -> None:
        _specialist(self.agent_id, self.sources)
        _text(self.question)


@dataclass(frozen=True, slots=True)
class ReviewDocument:
    agent_id: str
    target: ArtifactReference
    expected_sha256: str
    sources: tuple[ArtifactReference, ...] = ()

    def __post_init__(self) -> None:
        _specialist(self.agent_id, self.sources)
        if type(self.target) is not ArtifactReference:
            raise ValueError("select a saved review target")
        _path(self.target.path)
        _digest(self.expected_sha256)


@dataclass(frozen=True, slots=True)
class CommitDocuments:
    preview_id: str

    def __post_init__(self) -> None:
        _text(self.preview_id)


COMMAND_ARGUMENTS = {
    "open_document": OpenDocument,
    "create_manuscript": CreateManuscript,
    "save_document": SaveDocument,
    "rename_manuscript": RenameManuscript,
    "delete_manuscript": DeleteManuscript,
    "ask_specialist": AskSpecialist,
    "ask_text_specialist": AskTextSpecialist,
    "review_document": ReviewDocument,
    "commit_documents": CommitDocuments,
}
COMMAND_NAMES = {arguments: name for name, arguments in COMMAND_ARGUMENTS.items()}

WritingArguments = (
    OpenDocument | CreateManuscript | SaveDocument | RenameManuscript
    | DeleteManuscript | AskSpecialist | AskTextSpecialist | ReviewDocument | CommitDocuments
)


@dataclass(frozen=True, slots=True)
class WritingCommand:
    """One request bound by the host to its active session and worktree."""

    session_id: str
    worktree_id: str
    request_id: str
    arguments: WritingArguments

    def __post_init__(self) -> None:
        for value in (self.session_id, self.worktree_id, self.request_id):
            _text(value)
        if type(self.arguments) not in COMMAND_NAMES:
            raise ValueError("unsupported writing command")

    @property
    def name(self) -> str:
        return COMMAND_NAMES[type(self.arguments)]


@dataclass(frozen=True, slots=True, eq=False)
class AdvisoryJob:
    """A session-issued job for one Lead explanation or specialist response."""

    command: WritingCommand
    pending_id: str | None = None
    warnings: tuple[WritingWarning, ...] = ()


class AdvisoryClaim(StrEnum):
    CLAIMED = "claimed"
    ALREADY_CLAIMED = "already_claimed"
    STALE = "stale"


class CommandStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_INPUT = "needs_input"
    AWAITING_DECISION = "awaiting_decision"
    CANCELLED = "cancelled"
    STALE = "stale"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"


class DecisionChoice(StrEnum):
    IGNORE = "ignore"
    CANCEL = "cancel"


@dataclass(frozen=True, slots=True)
class CommandDecision:
    pending_id: str
    choice: DecisionChoice

    def __post_init__(self) -> None:
        _text(self.pending_id)
        if type(self.choice) is not DecisionChoice:
            raise ValueError("choose Ignore or Cancel")


class WarningCode(StrEnum):
    MISSING_DOCUMENT = "missing_document"
    MISSING_SECTION = "missing_section"
    EMPTY_SECTION = "empty_section"
    MISSING_EVIDENCE = "missing_evidence"
    BROKEN_REFERENCE = "broken_reference"


@dataclass(frozen=True, slots=True)
class WritingWarning:
    code: WarningCode
    path: str
    source_sha256: str | None
    heading: str | None = None
    line: int | None = None
    related_path: str | None = None

    def __post_init__(self) -> None:
        _path(self.path)
        if type(self.code) is not WarningCode:
            raise ValueError("unknown writing warning")
        if self.source_sha256 is not None:
            _digest(self.source_sha256)
        if self.heading is not None:
            _text(self.heading)
        if self.related_path is not None:
            _path(self.related_path)
        if self.line is not None and (type(self.line) is not int or self.line < 1):
            raise ValueError("warning lines must be one-based")


@dataclass(frozen=True, slots=True)
class CommandResult:
    status: CommandStatus
    request_id: str | None = None
    pending_id: str | None = None
    warnings: tuple[WritingWarning, ...] = ()
    advisory_text: str | None = None
    message: str | None = None

    def __post_init__(self) -> None:
        if type(self.status) is not CommandStatus:
            raise ValueError("expected a typed command status")
        for identifier in (self.request_id, self.pending_id):
            if identifier is not None:
                _text(identifier)
        if type(self.warnings) is not tuple or any(
            type(warning) is not WritingWarning for warning in self.warnings
        ):
            raise ValueError("expected exact writing warnings")
        awaiting = self.status is CommandStatus.AWAITING_DECISION
        if awaiting != (self.pending_id is not None):
            raise ValueError("only an awaiting command has a pending ID")
        if awaiting and (self.request_id is None or not self.warnings):
            raise ValueError("an awaiting command requires a request and warnings")
        if self.advisory_text is not None:
            if not awaiting or len(_text(self.advisory_text)) > 500:
                raise ValueError("Lead advisory text requires an awaiting command and 500 characters or fewer")
        if self.message is not None:
            _text(self.message)


@dataclass(frozen=True, slots=True)
class DocumentRevision:
    """Exact UTF-8 saved or projected Markdown with original line endings.

    None records observed absence. Unreadable or uninspected paths have no observation.
    """

    path: str
    text: str | None = field(repr=False)
    sha256: str | None = field(init=False)

    def __post_init__(self) -> None:
        _path(self.path)
        digest = None
        if self.text is not None:
            digest = sha256(_text(self.text, nonblank=False).encode("utf-8")).hexdigest()
        object.__setattr__(self, "sha256", digest)


@dataclass(frozen=True, slots=True)
class CommandInspection:
    """Host observations with an adapter token for additional exact preconditions.

    The token covers execution capability, session/worktree attachment, and state that
    cannot be represented by the saved and projected content here, including confirmed
    Commit preview identity, index, and any specialist-read manifest.
    """

    head: str
    state_token: str
    documents: tuple[DocumentRevision, ...] = ()
    projected_documents: tuple[DocumentRevision, ...] = ()
    commit_paths: tuple[str, ...] = ()
    warnings: tuple[WritingWarning, ...] = ()
    blocked: CommandResult | None = None
    projected_review_sha256: str | None = None

    def __post_init__(self) -> None:
        _text(self.head)
        _text(self.state_token)
        for revisions in (self.documents, self.projected_documents):
            if type(revisions) is not tuple or any(type(doc) is not DocumentRevision for doc in revisions):
                raise ValueError("document observations must be immutable revisions")
            if len({doc.path for doc in revisions}) != len(revisions):
                raise ValueError("an inspected path must have one observed revision")
        if type(self.commit_paths) is not tuple or len(set(self.commit_paths)) != len(self.commit_paths):
            raise ValueError("commit paths must be an immutable distinct selection")
        for path in self.commit_paths:
            if not is_selected_commit_path(path):
                raise ValueError("select a saved Commit path")
        if OUTLINE_REVIEW_PATH in self.commit_paths:
            _digest(self.projected_review_sha256)
        elif self.projected_review_sha256 is not None:
            raise ValueError("review proof requires an explicit review selection")
        if type(self.warnings) is not tuple or any(type(item) is not WritingWarning for item in self.warnings):
            raise ValueError("expected immutable host warnings")
        if self.blocked is not None and (
            type(self.blocked) is not CommandResult
            or self.blocked.status not in {
                CommandStatus.FAILED, CommandStatus.NEEDS_INPUT, CommandStatus.STALE,
                CommandStatus.RECOVERY_REQUIRED,
            }
        ):
            raise ValueError("an execution guard must block the request")


@dataclass(frozen=True, slots=True)
class PendingCommand:
    pending_id: str
    command: WritingCommand
    inspection: CommandInspection = field(repr=False)
    warnings: tuple[WritingWarning, ...]


def _text(value: str, *, nonblank: bool = True) -> str:
    if type(value) is not str or (nonblank and not value.strip()):
        raise ValueError("expected UTF-8 text" + (" with non-blank content" if nonblank else ""))
    value.encode("utf-8")
    return value


def _digest(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("expected a saved SHA-256 revision")


def _path(path: str | None, *, manuscript_only: bool = False) -> None:
    kind = None if path is None else canonical_artifact_kind(path)
    if kind is None or (manuscript_only and kind is not ArtifactKind.MANUSCRIPT):
        raise ValueError("select a canonical manuscript path" if manuscript_only else "select a canonical document path")


def _specialist(agent_id: str, sources: tuple[ArtifactReference, ...]) -> None:
    if type(agent_id) is not str or agent_id not in SPECIALIST_IDS:
        raise ValueError("select one specialist")
    if (
        type(sources) is not tuple
        or len(sources) > MAX_REFERENCE_COUNT
        or any(type(source) is not ArtifactReference for source in sources)
    ):
        raise ValueError(f"select up to {MAX_REFERENCE_COUNT} saved whole files or inclusive line ranges")
