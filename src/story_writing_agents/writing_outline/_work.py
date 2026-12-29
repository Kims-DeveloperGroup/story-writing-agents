"""Private proposal and author-action state for one outline workspace."""

from __future__ import annotations

from dataclasses import dataclass, field

from ._document import OutlinePreset


MAX_BASIS_SCOPES = 8
MAX_BASIS_IDEAS = 4
MAX_BASIS_REFERENCES = 4
MAX_BASIS_UNAVAILABLE = 4
MAX_CONTINUITY_BASIS = MAX_BASIS_SCOPES + MAX_BASIS_IDEAS + MAX_BASIS_REFERENCES + MAX_BASIS_UNAVAILABLE
QUESTION_KINDS = ("decision", "follow_up", "proposal_guide")


@dataclass(frozen=True, slots=True)
class OutlineEdit:
    id: str
    message: str = field(repr=False)
    original: str = field(repr=False)
    replacement: str = field(repr=False)
    section: str | None = None
    kind: str = "replace"
    basis_sha256: str | None = None
    basis_revision: int | None = None
    preset: OutlinePreset | None = None


@dataclass(frozen=True, slots=True)
class OutlineProposalRecord:
    edit: OutlineEdit
    work_key: str
    status: str
    candidate: str | None = field(default=None, repr=False)
    decision_sha256: str = ""
    rule_version: str = ""
    reason: str | None = None
    history_record_id: str | None = None
    historical: bool = False
    continuity_basis: tuple[tuple[str, str | None], ...] = ()

    @property
    def id(self) -> str:
        return self.edit.id


@dataclass(frozen=True, slots=True)
class OutlineFeedback:
    proposal_id: str
    action: str
    scope: str | None
    todo_id: str | None
    reason: str | None
    required_before: int
    work_key: str
    state: str = "pending"
    scopes: tuple[str, ...] = ()
    item_review: bool = False


@dataclass(frozen=True, slots=True)
class OutlineContinuation:
    work_key: str
    history_record_id: str | None
    question_kind: str | None
    rule_version: str
    basis: tuple[tuple[str, str | None], ...]
    todo_basis_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineTransition:
    work_key: str
    answer_id: str
    continuation_range: tuple[int, int] | None
    evaluation_kind: str = "none"
    resolved_last_required: bool = False
    admission_notice: str | None = None
