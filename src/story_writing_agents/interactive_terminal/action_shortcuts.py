"""Assign visible terminal button shortcuts within one presented frame."""

from __future__ import annotations

from typing import Generic, TypeVar


_Target = TypeVar("_Target")
_SINGLE_KEYS = "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DIRECT_EVENTS = {
    **{f"F{number}": f"key\tf{number}" for number in range(1, 11)},
    **{f"Ctrl+{letter}": f"key\tctrl_{letter.lower()}" for letter in "GOQRSX"},
    "Esc": "key\tescape",
    "PgUp": "key\tpage_up",
    "PgDn": "key\tpage_down",
    "Space": "text\t ",
}


class ActionShortcuts(Generic[_Target]):
    """Bind displayed shortcuts to visible click targets."""

    capacity = len(_SINGLE_KEYS)

    def __init__(self) -> None:
        self._direct: dict[str, _Target] = {}
        self._letters_and_digits: dict[str, _Target] = {}

    @property
    def remaining(self) -> int:
        return self.capacity - len(self._letters_and_digits)

    @staticmethod
    def caption(label: str, key: str | None = None) -> str:
        """Keep the key visually distinct from the button label in plain text."""
        return f"[{label}] <{key}>" if key is not None else f"[{label}]"

    def label(self, key: str | None = None) -> str:
        """Return the badge for the next button without registering an invisible hit."""
        event = _DIRECT_EVENTS.get(key) if key is not None else None
        if key is not None and event is not None and event not in self._direct:
            return key
        if not self.remaining:
            raise ValueError("Paginate the view before assigning another button shortcut.")
        return _SINGLE_KEYS[len(self._letters_and_digits)]

    def bind(self, target: _Target, key: str | None = None) -> str:
        """Register a visible click destination under the badge beside it."""
        badge = self.label(key)
        if badge in _DIRECT_EVENTS:
            self._direct[_DIRECT_EVENTS[badge]] = target
        else:
            self._letters_and_digits[badge] = target
        return badge

    def resolve(self, event: str | None, *, allow_text: bool = True) -> _Target | None:
        """Return a visible target, leaving text events to an active input field."""
        if event is None:
            return None
        if not event.startswith("text\t"):
            return self._direct.get(event)
        if not allow_text:
            return None
        key = event.removeprefix("text\t")
        if len(key) == 1 and key.isascii() and key != " ":
            return self._letters_and_digits.get(key.upper())
        return self._direct.get(event)
