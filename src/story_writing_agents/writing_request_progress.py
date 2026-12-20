"""Transient, request-scoped observation of native reasoning activity."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic
from typing import TypedDict


class ProgressSnapshot(TypedDict):
    elapsed_seconds: int
    reasoning_observed: bool


class RequestProgress:
    """Own elapsed time and a content-free activity flag for one pending operation."""

    def __init__(self, on_reasoning: Callable[[], None] | None = None) -> None:
        self._started = monotonic()
        self._guard = Lock()
        self._active = True
        self._observed = False
        self._accepted = False
        self._stopped: float | None = None
        self._on_reasoning = on_reasoning

    @contextmanager
    def observe(self) -> Iterator[None]:
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)
            self.close()

    def close(self) -> None:
        with self._guard:
            self._active = False
            if self._stopped is None:
                self._stopped = monotonic()
            self._on_reasoning = None

    def mark_accepted(self) -> None:
        with self._guard:
            if self._active:
                self._accepted = True

    @property
    def accepted(self) -> bool:
        with self._guard:
            return self._accepted

    def mark_reasoning_activity(self) -> None:
        with self._guard:
            if not self._active or self._observed:
                return
            self._observed = True
            callback = self._on_reasoning
        if callback is not None:
            try:
                callback()
            except Exception:
                # Observation cannot affect provider execution or its result.
                pass

    def snapshot(self) -> ProgressSnapshot:
        with self._guard:
            return {
                "elapsed_seconds": int((self._stopped if self._stopped is not None else monotonic()) - self._started),
                "reasoning_observed": self._observed,
            }

    def label(self, waiting: str, *, observed: str = "Reasoning observed") -> str:
        progress = self.snapshot()
        minutes, seconds = divmod(progress["elapsed_seconds"], 60)
        status = observed if progress["reasoning_observed"] else waiting
        return f"{minutes}:{seconds:02d} · {status}"


_current: ContextVar[RequestProgress | None] = ContextVar("writing_request_progress", default=None)
_acceptance_enabled: ContextVar[bool] = ContextVar("writing_request_acceptance_enabled", default=True)


@contextmanager
def without_request_acceptance() -> Iterator[None]:
    """A Lead explanation is a separate call from the writer's specialist request."""
    token = _acceptance_enabled.set(False)
    try:
        yield
    finally:
        _acceptance_enabled.reset(token)


def mark_request_accepted() -> None:
    """Record provider acceptance only for this correlated request."""
    progress = _current.get()
    if progress is not None and _acceptance_enabled.get():
        progress.mark_accepted()


def reasoning_activity_observer() -> Callable[[], None] | None:
    """Bind a witness to the current request, even if another request starts later."""
    progress = _current.get()
    return progress.mark_reasoning_activity if progress is not None else None
