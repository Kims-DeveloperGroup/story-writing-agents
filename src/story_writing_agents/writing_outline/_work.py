"""Private proposal and author-action state for one outline workspace."""

from __future__ import annotations

from dataclasses import dataclass, field

from ._document import OutlinePreset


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
