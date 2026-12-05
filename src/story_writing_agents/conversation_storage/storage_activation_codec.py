"""Decode existing backend selection without activating storage."""

from __future__ import annotations

import json
from typing import Any

from .contracts import (
    CONVERSATION_STORAGE_ACTIVATION_SCHEMA_VERSION,
    ConversationStorageActivationState,
    ConversationStorageActivationStateError,
    ConversationStorageActivationVersionError,
    ConversationStorageBackend,
)


CONVERSATION_STORAGE_ACTIVATION_STATE_PATH = "config/conversation_storage_state.json"

_ACTIVATION_STATE_FIELDS = frozenset(
    {
        "schema_version",
        "backend",
        "generation",
    }
)

def decode_storage_activation(text: str) -> ConversationStorageActivationState:
    """Decode exact persisted backend selection for either legacy reader."""
    try:
        value = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_fields,
        )
        if type(value) is not dict:
            raise ConversationStorageActivationStateError()
        raw_version = value.get("schema_version")
        if type(raw_version) is int and (
            raw_version != CONVERSATION_STORAGE_ACTIVATION_SCHEMA_VERSION
        ):
            raise ConversationStorageActivationVersionError()
        if set(value) != _ACTIVATION_STATE_FIELDS or type(raw_version) is not int:
            raise ConversationStorageActivationStateError()
        raw_backend = value["backend"]
        if type(raw_backend) is not str:
            raise ConversationStorageActivationStateError()
        try:
            return ConversationStorageActivationState(
                schema_version=raw_version,
                backend=ConversationStorageBackend(raw_backend),
                generation=value["generation"],
            )
        except (TypeError, ValueError):
            raise ConversationStorageActivationStateError() from None
    except (TypeError, ValueError):
        raise ConversationStorageActivationStateError() from None


def _reject_duplicate_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build an activation object while rejecting duplicate JSON fields."""

    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate activation-state field")
        value[key] = item
    return value
