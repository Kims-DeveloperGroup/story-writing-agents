"""Assign visible terminal button shortcuts and resolve them within one borrowed view."""

from __future__ import annotations

from time import monotonic
from typing import Generic, TypeVar


_Target = TypeVar("_Target")
_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_CHORD_SECONDS = 3.0
_DIRECT_EVENTS = {
    **{f"F{number}": f"key\tf{number}" for number in range(1, 11)},
    "Esc": "key\tescape",
    "PgUp": "key\tpage_up",
    "PgDn": "key\tpage_down",
    "Ctrl+Q": "key\tctrl_q",
    "Space": "text\t ",
}


class ActionShortcuts(Generic[_Target]):
    """Assign badges to the enabled button occurrences in one presented frame."""

    capacity = len(_BASE36) ** 2 - 1

    def __init__(self) -> None:
        self._direct: dict[str, _Target] = {}
        self._chords: dict[str, _Target] = {}

    @property
    def remaining(self) -> int:
        return self.capacity - len(self._chords)

    def label(self, key: str | None = None) -> str:
        """Return the badge for the next button without registering an invisible hit."""
        event = _DIRECT_EVENTS.get(key) if key is not None else None
        if key is not None and event is not None and event not in self._direct:
            return key
        if not self.remaining:
            raise ValueError("Paginate the view before assigning another button shortcut.")
        high, low = divmod(len(self._chords) + 1, len(_BASE36))
        return f"F12·{_BASE36[high]}{_BASE36[low]}"

    def bind(self, target: _Target, key: str | None = None) -> str:
        """Register a visible click destination under the badge beside it."""
        badge = self.label(key)
        if badge.startswith("F12·"):
            self._chords[badge[-2:]] = target
        else:
            self._direct[_DIRECT_EVENTS[badge]] = target
        return badge


class ActionShortcutInput(Generic[_Target]):
    """Resolve one view's key presses against the controls it just presented."""

    def __init__(self) -> None:
        self._scope: object = None
        self._chords: dict[str, _Target] = {}
        self._prefix: str | None = None
        self._deadline = 0.0

    def cancel(self) -> None:
        """Discard incomplete shortcut input on a surface or geometry change."""
        self._prefix = None

    def resolve(
        self, event: str | None, bindings: ActionShortcuts[_Target], *, scope: object,
    ) -> tuple[bool, _Target | None]:
        """Return whether the event was claimed by a shortcut, and its optional target."""
        if scope != self._scope or bindings._chords != self._chords:
            self.cancel()
            self._scope, self._chords = scope, bindings._chords
        if self._prefix is not None and monotonic() >= self._deadline:
            self.cancel()
        if event == "key\tf12" and self._chords:
            self._prefix = ""
            self._deadline = monotonic() + _CHORD_SECONDS
            return True, None
        if self._prefix is not None and event not in (None, "idle"):
            if event == "key\tescape":
                self.cancel()
                return True, None
            character = event.removeprefix("text\t")
            if (event.startswith("text\t") and len(character) == 1
                    and character.isascii() and character.upper() in _BASE36):
                code = self._prefix + character.upper()
                if len(code) == 1:
                    self._prefix = code
                    return True, None
                self.cancel()
                return True, bindings._chords.get(code)
            self.cancel()
        target = bindings._direct.get(event) if event is not None else None
        return target is not None, target
