"""Transient observations for one writing request."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic
from typing import TypedDict
from unicodedata import category

from .writing_ui_text import progress_label

_MAX_SUMMARY = 2048


class ProgressSnapshot(TypedDict):
    elapsed_seconds: int
    reasoning_observed: bool
    activity: str | None
    reasoning_summary: str


def _summary_text(value: str) -> str:
    return "".join(
        " " if char == "\t" else char
        for char in value if char in "\n\t" or category(char) not in ("Cc", "Cf", "Cs")
    )


def _bounded_summary(value: str) -> str:
    visible = value.rstrip()
    value = value[:len(visible) + 64]
    return "…" + value[-(_MAX_SUMMARY - 1):] if len(value) > _MAX_SUMMARY else value


class RequestProgress:
    """Own elapsed time, recent verified activity and bounded public summary."""

    def __init__(
        self, on_reasoning: Callable[[], None] | None = None,
        *, on_update: Callable[[ProgressSnapshot], None] | None = None,
    ) -> None:
        self._started = monotonic()
        self._guard = Lock()
        self._active = True
        self._observed = False
        self._accepted = False
        self._stopped: float | None = None
        self._on_reasoning = on_reasoning
        self._on_update = on_update
        self._activity: str | None = None
        self._summary = ""
        self._previous_summary = ""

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
            self._on_update = None
            self._activity = None
            self._summary = ""
            self._previous_summary = ""

    def mark_accepted(self) -> None:
        with self._guard:
            if self._active:
                self._accepted = True

    @property
    def accepted(self) -> bool:
        with self._guard:
            return self._accepted

    def _publish(self) -> None:
        with self._guard:
            callback = self._on_update
            snapshot = self._snapshot()
        if callback is not None:
            try:
                callback(snapshot)
            except Exception:
                # Observation cannot affect provider execution or its result.
                pass

    def mark_reasoning_activity(self) -> None:
        with self._guard:
            if not self._active:
                return
            callback = self._on_reasoning if not self._observed else None
            self._observed = True
            changed = self._activity != "Reasoning observed"
            self._activity = "Reasoning observed"
        if callback is not None:
            try:
                callback()
            except Exception:
                pass
        if changed:
            self._publish()

    def mark_activity(self, activity: str) -> None:
        with self._guard:
            if not self._active or activity == self._activity:
                return
            self._activity = activity
        self._publish()

    def _visible_summary(self) -> str:
        return _bounded_summary("\n\n".join(part for part in (self._previous_summary, self._summary) if part))

    def begin_reasoning_summary(self) -> None:
        """Retain recent preceding items while starting a new reasoning item."""
        with self._guard:
            if not self._active:
                return
            self._previous_summary = self._visible_summary()
            self._summary = ""
        self.mark_reasoning_activity()

    def append_reasoning_summary(self, delta: str, *, new_section: bool = False) -> bool:
        """Append one public fragment; return whether it contributed text."""
        delta = _summary_text(delta)
        if not delta:
            return False
        with self._guard:
            if not self._active:
                return False
            if not delta.strip():
                if new_section or not self._summary or not self._summary[-64:].strip():
                    return False
                delta = delta[:64]
            separator = "\n\n" if new_section and self._summary else ""
            self._summary = _bounded_summary(self._summary + separator + delta)
            self._observed = True
            self._activity = "Reasoning observed"
        self._publish()
        return True

    def complete_reasoning_summary(self, parts: list[str]) -> None:
        """Reconcile an authoritative completed item without repeating its delta text."""
        summary = ""
        for part in parts:
            text = _summary_text(part)
            if text.strip():
                summary = _bounded_summary(summary + ("\n\n" if summary else "") + text)
        if not summary:
            return
        with self._guard:
            if not self._active:
                return
            self._summary = summary
            self._observed = True
            self._activity = "Reasoning observed"
        self._publish()

    def _snapshot(self) -> ProgressSnapshot:
        return {
            "elapsed_seconds": int((self._stopped if self._stopped is not None else monotonic()) - self._started),
            "reasoning_observed": self._observed,
            "activity": self._activity,
            "reasoning_summary": self._visible_summary(),
        }

    def snapshot(self) -> ProgressSnapshot:
        with self._guard:
            return self._snapshot()

    def label(self, waiting: str, *, observed: str = "추론 확인됨") -> str:
        progress = self.snapshot()
        minutes, seconds = divmod(progress["elapsed_seconds"], 60)
        status = progress_label(progress["activity"]) or (observed if progress["reasoning_observed"] else waiting)
        return f"{status} (경과 {minutes}:{seconds:02d})"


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
    progress = request_progress_observer()
    if progress is not None:
        progress.mark_accepted()


def request_progress_observer() -> RequestProgress | None:
    """Bind the witness to the current request, excluding Lead preflight."""
    return _current.get() if _acceptance_enabled.get() else None


def reasoning_activity_observer() -> Callable[[], None] | None:
    """Bind a legacy observer to the current request."""
    progress = request_progress_observer()
    return progress.mark_reasoning_activity if progress is not None else None
