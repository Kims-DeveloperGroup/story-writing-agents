"""Generic borrowed-host and owned-transport contracts for external views."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TextIO, TypeAlias, runtime_checkable


_DEFAULT_ROWS = 24
_MAX_LINE_INPUT_CHARACTERS = 8_192
_SGR = re.compile(r"\x1b\[[0-9;]*m")


@runtime_checkable
class ExternalViewerHost(Protocol):
    """Borrow terminal presentation and input without transferring ownership."""

    def terminal_size(self) -> tuple[int, int]:
        """Return the complete-frame ``(columns, rows)`` geometry."""

        ...

    def color_enabled(self) -> bool:
        """Return whether semantic ANSI SGR decoration is allowed."""

        ...

    def present(self, frame: str) -> None:
        """Present one complete frame through the owning terminal."""

        ...

    def read_event(self) -> str | None:
        """Return text/key/literal-line transport, optional ``idle``, or EOF ``None``."""

        ...

    def close_view(self) -> None:
        """Idempotently close this transient view."""

        ...


ExternalViewOperation: TypeAlias = Callable[[ExternalViewerHost], None]


@dataclass(frozen=True, slots=True)
class ExternalTerminalIO:
    """Lend streams and persistent input for one externally owned terminal view.

    The operation owns its view's terminal modes. Story retains stream lifetime,
    input exclusion, buffered decoding, and restoration of its lobby baseline.
    """

    input_stream: TextIO
    output_stream: TextIO
    read_character: Callable[[Callable[[], None] | None], str]
    no_color: bool

    def __post_init__(self) -> None:
        if not callable(self.read_character):
            raise TypeError("read_character must be callable")
        if type(self.no_color) is not bool:
            raise TypeError("no_color must be a bool")


ExternalOwnedViewOperation: TypeAlias = Callable[[ExternalTerminalIO], None]


class ExternalViewUnavailableError(RuntimeError):
    """A transient view cannot open without an alternate screen."""


def _require_external_view_frame(
    frame: object, *, color_enabled: bool, editor_keys: bool = False
) -> str:
    """Accept printable text, newlines, and optionally ANSI SGR only."""

    if type(frame) is not str:
        raise TypeError("external viewer frame must be text")
    if type(color_enabled) is not bool:
        raise TypeError("color_enabled must be a bool")
    if type(editor_keys) is not bool:
        raise TypeError("editor_keys must be bool")
    plain = _SGR.sub("", frame)
    if "\x1b" in plain or (not color_enabled and plain != frame):
        raise ValueError("external viewer frame contains unauthorized controls")
    for character in plain:
        if character == "\n" or (editor_keys and character == "\u200d"):
            continue
        if unicodedata.category(character) in {"Cc", "Cf", "Cs"} or character in {
            "\u2028",
            "\u2029",
        }:
            raise ValueError("external viewer frame contains unsafe text")
    return frame


def _line_view_event(value: object) -> str:
    """Wrap one bounded literal input line without interpreting its grammar."""

    if not isinstance(value, str):
        raise TypeError("external viewer input must be text")
    line = str.__str__(value)
    if len(line) > _MAX_LINE_INPUT_CHARACTERS:
        return "key\tunknown"
    if "\r" in line or "\n" in line:
        raise ValueError("external viewer input must be one line")
    return "line\t" + line


class _BorrowedLineViewerHost:
    """Adapt borrowed line callbacks without owning or closing their streams."""

    __slots__ = ("_closed", "_columns", "_read_line", "_rows", "_write_text")

    def __init__(
        self,
        read_line: Callable[[str], str],
        write_text: Callable[[str], None],
        columns: int,
        *,
        rows: int = _DEFAULT_ROWS,
    ) -> None:
        if not callable(read_line):
            raise TypeError("read_line must be callable")
        if not callable(write_text):
            raise TypeError("write_text must be callable")
        for name, value in (("columns", columns), ("rows", rows)):
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
            if value <= 0:
                raise ValueError(f"{name} must be positive")
        self._read_line = read_line
        self._write_text = write_text
        self._columns = columns
        self._rows = rows
        self._closed = False

    def terminal_size(self) -> tuple[int, int]:
        return self._columns, self._rows

    def color_enabled(self) -> bool:
        return False

    def present(self, frame: str) -> None:
        if self._closed:
            raise RuntimeError("external viewer host is closed")
        validated = _require_external_view_frame(frame, color_enabled=False)
        self._write_text(f"{validated}\n")

    def read_event(self) -> str | None:
        if self._closed:
            return None
        try:
            value = self._read_line("")
        except EOFError:
            return None
        except KeyboardInterrupt:
            return "key\tinterrupt"
        return _line_view_event(value)

    def close_view(self) -> None:
        self._closed = True


__all__ = ["ExternalViewOperation", "ExternalViewerHost"]
