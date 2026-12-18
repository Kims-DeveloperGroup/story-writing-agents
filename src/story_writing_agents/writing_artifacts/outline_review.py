"""Versioned saved-outline review bytes shared by the guide and Save/Commit owners."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from ..errors import WorkspaceFormatError
from .catalog import canonical_artifact_kind


OUTLINE_REVIEW_PATH = "core_documents/global_outline.review.json"
OUTLINE_DOCUMENT_PATH = "core_documents/global_outline.md"
MAX_OUTLINE_REVIEW_BYTES = 8 * 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")


__all__ = [
    "MAX_OUTLINE_REVIEW_BYTES",
    "OUTLINE_DOCUMENT_PATH",
    "OUTLINE_REVIEW_PATH",
    "OutlineReviewError",
    "SavedOutlineReviewSnapshot",
    "is_selected_commit_path",
    "validate_outline_review",
]


class OutlineReviewError(WorkspaceFormatError):
    """Saved review data is unavailable or invalid."""


def is_selected_commit_path(path: object) -> bool:
    """Admit the dedicated review path only at selected Commit boundaries."""
    kind = canonical_artifact_kind(path)
    return kind is not None or path == OUTLINE_REVIEW_PATH


def validate_outline_review(payload: bytes) -> str:
    """Validate the transport envelope and return its saved-outline digest."""
    if type(payload) is not bytes or not 0 < len(payload) <= MAX_OUTLINE_REVIEW_BYTES:
        raise OutlineReviewError("Saved outline review exceeds its size limit.")

    def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result

    def reject_constant(value: str) -> object:
        raise ValueError("invalid JSON constant")

    try:
        value = json.loads(
            payload.decode("utf-8", errors="strict"),
            object_pairs_hook=unique_fields,
            parse_constant=reject_constant,
        )
        if (
            type(value) is not dict
            or set(value) != {"schema_version", "outline_sha256", "review"}
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or type(value["outline_sha256"]) is not str
            or _DIGEST.fullmatch(value["outline_sha256"]) is None
            or type(value["review"]) is not dict
        ):
            raise ValueError("invalid review envelope")
        # Reject escaped unpaired surrogates anywhere in the opaque JSON object.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8", errors="strict")
        return value["outline_sha256"]
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise OutlineReviewError("Saved outline review is invalid.") from None


@dataclass(frozen=True, slots=True)
class SavedOutlineReviewSnapshot:
    """An absent or exact review with its envelope and current saved-outline revisions."""

    content: bytes | None = field(repr=False)
    saved_outline_sha256: str
    sha256: str | None = field(init=False)
    outline_sha256: str | None = field(init=False)

    def __post_init__(self) -> None:
        if type(self.saved_outline_sha256) is not str or _DIGEST.fullmatch(self.saved_outline_sha256) is None:
            raise ValueError("invalid saved outline digest")
        object.__setattr__(
            self, "outline_sha256",
            None if self.content is None else validate_outline_review(self.content),
        )
        object.__setattr__(
            self, "sha256",
            None if self.content is None else hashlib.sha256(self.content).hexdigest(),
        )
