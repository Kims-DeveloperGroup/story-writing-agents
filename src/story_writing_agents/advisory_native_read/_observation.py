"""Passive, isolated observation of Story-visible native communication."""

from __future__ import annotations

import json
from collections.abc import Callable

ExchangeObserver = Callable[[str, dict[str, object]], None]


def observe_exchange(
    observer: ExchangeObserver | None, kind: str, content: dict[str, object],
) -> None:
    """Offer independent observation data without touching provider state."""
    if observer is None:
        return
    try:
        try:
            # These data come from bounded JSON messages. Round-trip them so a
            # recorder cannot mutate provider validation inputs or event state.
            snapshot = json.loads(json.dumps(content, ensure_ascii=True, allow_nan=False))
        except (TypeError, ValueError, RecursionError):
            observer("recording_error", {"stage": "copy", "kind": kind})
        else:
            observer(kind, snapshot)
    except Exception:
        # The session's recorder owns the incomplete-record disposition.
        pass
