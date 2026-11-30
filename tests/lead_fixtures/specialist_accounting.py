"""Review inputs and a failing durable event store for specialist tests."""

from __future__ import annotations

from tests.recommendation_fixture import task_assessment


_REVIEW_DIRECTION = "Check the story direction against supplied facts/material within each assigned domain."

_REVIEW_LATITUDE = "Make bounded review judgments only; preserve supplied facts and wait for separate execution confirmation."

_REVIEW_BRIEF = ("Story facts for this constructed review: a courier must recover her brother's letter before the last ferry; "
    "her brother hid it to protect a witness. Keep these facts and all supplied material fixed. " + _REVIEW_DIRECTION + "\n" + _REVIEW_LATITUDE)

def _review_assessment():
    return task_assessment(foundation_ids=("user_input",), actions=("bounded review judgments",))

class _FailingEventStore:
    """Delegating test port that fails one selected durable append family."""

    def __init__(self, delegate, *, state=None, event_kind=None) -> None:
        self.delegate = delegate
        self.state = state
        self.event_kind = event_kind
        self.enabled = False
        self.failures = 0

    def append_batch(self, batch):
        matches_state = self.state is not None and any((getattr(event.payload, 'state',
            None) is self.state for event in batch.events))
        matches_kind = self.event_kind is not None and any((event.kind is self.event_kind for event in batch.events))
        if self.enabled and (matches_state or matches_kind):
            self.failures += 1
            raise RuntimeError("injected durable append failure")
        return self.delegate.append_batch(batch)

    def read(self, session_id, conversation_id):
        return self.delegate.read(session_id, conversation_id)

    def read_context(self, session_id, conversation_id):
        return self.delegate.read_context(session_id, conversation_id)
