"""Build deterministic artifact proposal candidates for contract tests."""

from __future__ import annotations

import hashlib

from story_writing_agents.artifact_proposals import (
    ArtifactCreateIntent,
    ArtifactDeleteIntent,
    ArtifactIntentEvidence,
    ArtifactPatchIntent,
    ArtifactProposalIntent,
    ArtifactRenameIntent,
    ArtifactReplaceIntent,
    ArtifactReviewCandidate,
    build_artifact_review_candidate,
)
from story_writing_agents.writing_artifacts import project_artifact_change_set


_OUTLINE = "core_documents/global_outline.md"
_CHARACTERS = "core_documents/character_sheets.md"
_OPENING = "manuscript/part-01/opening.md"
_MOVE = "manuscript/part-01/move.md"
_RETIRED = "manuscript/part-01/retired.md"


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _line_bytes(content: bytes, start_line: int, end_line: int) -> bytes:
    return b"".join(content.splitlines(keepends=True)[start_line - 1 : end_line])


def _evidence(evidence_id: str,
    path: str,
    content: bytes,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
) -> ArtifactIntentEvidence:
    selected = (content
        if start_line is None
        else _line_bytes(content, start_line, end_line or start_line)
    )
    return ArtifactIntentEvidence(evidence_id=evidence_id,
        path=path,
        source_digest=_digest(content),
        boundary_digest=_digest(selected),
        start_line=start_line,
        end_line=end_line,
    )


def _combined_candidate() -> tuple[dict[str, bytes], ArtifactReviewCandidate, dict[str, bytes]
]:
    outline = "Act one.\n달빛 충돌.\nAct three.\n".encode()
    opening = b"Old opening.\n"
    moving = b"Move this scene.\n"
    retired = b"Retire this scene.\n"
    base = {_OUTLINE: outline,
        _OPENING: opening,
        _MOVE: moving,
        _RETIRED: retired,
    }
    evidence = (_evidence("outline_line", _OUTLINE, outline, start_line=2, end_line=2),
        _evidence("opening_whole", _OPENING, opening),
        _evidence("move_whole", _MOVE, moving),
        _evidence("retired_whole", _RETIRED, retired),
    )
    intent = ArtifactProposalIntent(operations=(
            ArtifactRenameIntent("move_whole", "manuscript/part-01/moved.md"),
            ArtifactPatchIntent("outline_line", "달빛 합의.\n"),
            ArtifactDeleteIntent("retired_whole"),
            ArtifactCreateIntent(_CHARACTERS, "Mara wants safety.\n"),
            ArtifactReplaceIntent("opening_whole", "New opening.\n"),
        )
    )
    candidate = build_artifact_review_candidate(candidate_id="candidate_all_operations",
        candidate_revision=1,
        intent=intent,
        evidence=evidence,
        grounding_evidence_ids=tuple(item.evidence_id for item in evidence),
        base_state=base,
        attached_core_paths=(_OUTLINE,),
    )
    projected = project_artifact_change_set(base, candidate.change_set)
    return base, candidate, projected
