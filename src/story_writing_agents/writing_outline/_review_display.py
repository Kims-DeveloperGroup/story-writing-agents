"""Inert, revision-bound values for displaying an accepted outline review."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from ._document import OutlineStructure, missing_local_record_field, scope_label, within_scope

if TYPE_CHECKING:
    from ._review import OutlineAssessment


@dataclass(frozen=True, slots=True)
class OutlineReviewJudgment:
    scope: str
    label: str
    satisfied: bool
    reason: str = field(repr=False)

    @classmethod
    def accepted_batch(
        cls, assessments: tuple[OutlineAssessment, ...], structure: OutlineStructure, *,
        corrected_sections: frozenset[str] = frozenset(),
    ) -> tuple[OutlineReviewJudgment, ...]:
        """Project accepted judgments with same-result required child failures."""
        labels = {row.section: scope_label(row.section, structured=structure.structured) for row in assessments}
        unmet = tuple(
            target for row in assessments if not row.satisfied
            and (target := structure.target(row.section)) is not None
        )
        judgments = []
        for row in assessments:
            children = tuple(
                labels[target.key] for target in unmet if target.key != row.section and (
                    target.required and within_scope(target.key, row.section)
                    or target.parent == row.section and missing_local_record_field(structure, target)
                )
            )
            if children and (row.satisfied or row.section in corrected_sections):
                reason = "필수 하위 항목에 보완이 필요합니다. " + ", ".join(children)
                judgments.append(cls(row.section, labels[row.section], False, reason))
            else:
                judgments.append(cls(row.section, labels[row.section], row.satisfied, row.reason))
        return tuple(judgments)


@dataclass(frozen=True, slots=True)
class OutlineFullReviewDisplay:
    outline_sha256: str
    judgments: tuple[OutlineReviewJudgment, ...]
    current: tuple[str, ...]
    current_todo_id: str | None
    relationship: str | None = field(repr=False)
    completed_task: str | None = None
    notice: str | None = field(default=None, repr=False)

    def payload(self) -> dict[str, object]:
        return {
            "outline_sha256": self.outline_sha256,
            "items": [
                {"scope": row.scope, "label": row.label, "coverage": "complete", "summary": row.reason,
                 "assessments": [asdict(row)]}
                for row in self.judgments
            ],
            "current": list(self.current),
            "current_todo_id": self.current_todo_id,
            "completed_task": self.completed_task,
            "notice": self.notice,
            "relationship": None if self.relationship is None else {
                "coverage": "complete", "summary": self.relationship,
            },
        }
