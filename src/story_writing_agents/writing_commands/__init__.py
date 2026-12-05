"""Shared input and preflight boundary for the user-led writing workflow."""

from ..document_modes import AuthoringTarget
from ._contracts import (
    AdvisoryClaim,
    AdvisoryJob,
    AskSpecialist,
    CommandDecision,
    CommandInspection,
    CommandResult,
    CommandStatus,
    CommitDocuments,
    CreateManuscript,
    DecisionChoice,
    DeleteManuscript,
    DocumentRevision,
    OpenDocument,
    PendingCommand,
    RenameManuscript,
    ReviewDocument,
    SaveDocument,
    WarningCode,
    WritingArguments,
    WritingCommand,
    WritingWarning,
)
from ._parsing import decode_writing_arguments, parse_writing_arguments
from ._readiness import command_readiness_paths
from ._session import WritingCommandHost, WritingCommandSession

__all__ = [
    "AdvisoryClaim",
    "AdvisoryJob",
    "AskSpecialist",
    "AuthoringTarget",
    "CommandDecision",
    "CommandInspection",
    "CommandResult",
    "CommandStatus",
    "CommitDocuments",
    "CreateManuscript",
    "DecisionChoice",
    "DeleteManuscript",
    "DocumentRevision",
    "OpenDocument",
    "PendingCommand",
    "RenameManuscript",
    "ReviewDocument",
    "SaveDocument",
    "WarningCode",
    "WritingArguments",
    "WritingCommand",
    "WritingCommandHost",
    "WritingCommandSession",
    "WritingWarning",
    "command_readiness_paths",
    "decode_writing_arguments",
    "parse_writing_arguments",
]
