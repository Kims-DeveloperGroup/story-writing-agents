"""Strict schema-v2 metadata decoding for filesystem histories."""

from __future__ import annotations

import json
from typing import Any

from ..conversations import ConversationMetadata, ConversationStatus
from ..errors import SessionIdError, WorkspaceFormatError


_CONVERSATION_METADATA_FIELDS = frozenset(
    {
        "schema_version",
        "session_id",
        "conversation_id",
        "subject",
        "subject_revision",
        "status",
        "created_at",
        "updated_at",
    }
)



def decode_conversation_metadata(
    text: str, *, expected_session_id: str, expected_conversation_id: str
) -> ConversationMetadata:
    """Decode one catalog record against its physical session/conversation path."""

    logical_artifact = (
        f"{expected_session_id}/{expected_conversation_id}/metadata.json"
    )

    def reject_duplicate_fields(
        pairs: list[tuple[str, Any]],
    ) -> dict[str, Any]:
        """Build one metadata object or raise on a duplicate field."""

        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate field: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(text, object_pairs_hook=reject_duplicate_fields)
    except (json.JSONDecodeError, ValueError) as exc:
        raise WorkspaceFormatError(
            f"conversation metadata is not valid JSON: {logical_artifact}"
        ) from exc
    if not isinstance(value, dict) or set(value) != _CONVERSATION_METADATA_FIELDS:
        raise WorkspaceFormatError(
            f"conversation metadata has an invalid schema: {logical_artifact}"
        )
    try:
        raw_status = value["status"]
        if not isinstance(raw_status, str):
            raise TypeError("status must be a string")
        metadata = ConversationMetadata(
            schema_version=value["schema_version"],
            session_id=value["session_id"],
            conversation_id=value["conversation_id"],
            subject=value["subject"],
            subject_revision=value["subject_revision"],
            status=ConversationStatus(raw_status),
            created_at=value["created_at"],
            updated_at=value["updated_at"],
        )
    except (SessionIdError, TypeError, ValueError) as exc:
        raise WorkspaceFormatError(
            f"conversation metadata has an invalid value: {logical_artifact}"
        ) from exc
    if (
        metadata.session_id != expected_session_id
        or metadata.conversation_id != expected_conversation_id
    ):
        raise WorkspaceFormatError(
            "conversation metadata does not match its owning path: "
            f"{logical_artifact}"
        )
    return metadata
