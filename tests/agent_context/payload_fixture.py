"""Shared provider-neutral context payloads for contract tests."""

from __future__ import annotations


def _property_count(value):
    if isinstance(value, dict):
        return len(value) + sum(_property_count(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return sum(_property_count(item) for item in value)
    return 0

def _shared_context_payload(event=None):
    if event is None:
        event = {"instruction": "Retain this exact request 한🙂\n" * 40,
                 "values": [True, 1, 1.0, None], "nested": {"context_ref": "literal-user-data"}}
    return {"task_input": {"input": "CURRENT_한🙂", "document_change_requests": dict(reversed(event.items())),
                  "confirmed_proposal_drafting_context": {
                      "request": event, "decision": event, "start": event,
                      "selected_inputs": [{"conversation_event": event}]}},
            "session_history": {"conversations": [{"records": [{"details": event}], "document_change_requests": event}]}}
