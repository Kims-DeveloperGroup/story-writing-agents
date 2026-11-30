"""Terminal doubles for interactive lead adapter and recovery tests."""

from __future__ import annotations

from contextlib import contextmanager

from story_writing_agents.interactive_terminal import ControlOutcome, ControlOutcomeKind


class _Progress:
    def __init__(self) -> None:
        self.begins: list[tuple[object, ...]] = []
        self.observed: list[object] = []
        self.context_observed: list[object] = []
    def begin(self, requests: tuple[object, ...] = ()) -> None: self.begins.append(requests)
    def observe(self, event: object) -> None: self.observed.append(event)
    def observe_context(self, event: object) -> None: self.context_observed.append(event)
    def finish(self) -> str: return "00:00:00"
    async def run(self, operation: object) -> object:
        return await operation  # type: ignore[misc]


class _Picker:
    def __init__(self, *outcomes: ControlOutcome) -> None:
        self.outcomes, self.calls, self.options = list(outcomes), [], []

    def read_picker(self, *_args: object, **_kwargs: object) -> ControlOutcome:
        self.calls.append(_args)
        self.options.append(_kwargs)
        return self.outcomes.pop(0)


class _Prompt:
    def __init__(self, *outcomes: ControlOutcome) -> None:
        self.outcomes, self.calls = list(outcomes), []

    def read_prompt(self, *_args: object, **_kwargs: object) -> ControlOutcome:
        self.calls.append((_args, _kwargs))
        return self.outcomes.pop(0)


class _Output:
    def __init__(self) -> None:
        self.components: list[object] = []
        self.submissions: list[tuple[object, ...]] = []
        self.active_scope: object | None = None

    def write_component(self, component: object) -> None:
        self.components.append(component)

    @contextmanager
    def submission(self, session_id, conversation_id, user):
        self.submissions.append((session_id, conversation_id, user))
        previous, self.active_scope = self.active_scope, self.submissions[-1]
        self.write_component(user)
        try:
            yield
        finally:
            self.active_scope = previous


@staticmethod
def _commit(text: str) -> ControlOutcome: return ControlOutcome(ControlOutcomeKind.COMMIT, text=text)
