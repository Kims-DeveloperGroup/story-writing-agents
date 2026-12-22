"""Remember successful writing workspace admissions in a private local preference."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from time import monotonic, sleep

from .writing_cli_appearance import appearance_path

try:
    import fcntl
except ImportError:  # pragma: no cover - unsupported workspace platform
    fcntl = None  # type: ignore[assignment]


_LIMIT = 10
_PATH_LIMIT = 4096
_MAX_BYTES = 512 * 1024
_LOCK_WAIT = 0.25


def recent_workspaces_path() -> Path:
    """Use the same local user preference directory as the lobby appearance."""
    return appearance_path().with_name("recent-workspaces.json")


def _entry(value: object) -> Path | None:
    if not isinstance(value, str) or not 0 < len(value) <= _PATH_LIMIT or "\x00" in value:
        return None
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(path) != value:
        return None
    return path


def _read(path: Path) -> tuple[Path, ...] | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            payload = stream.read(_MAX_BYTES + 1)
        if len(payload) > _MAX_BYTES:
            return None
        value = json.loads(payload)
        if (not isinstance(value, dict) or type(value.get("version")) is not int
                or value["version"] != 1 or not isinstance(value.get("paths"), list)):
            return None
        entries: list[Path] = []
        for raw in value["paths"]:
            entry = _entry(raw)
            if entry is not None and entry not in entries:
                entries.append(entry)
                if len(entries) == _LIMIT:
                    break
        return tuple(entries)
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, RecursionError):
        return None


def _prepend(path: Path, entries: tuple[Path, ...]) -> tuple[Path, ...]:
    return (path, *(entry for entry in entries if entry != path))[:_LIMIT]


def _publish(path: Path, entries: tuple[Path, ...]) -> None:
    payload = json.dumps({"version": 1, "paths": [str(entry) for entry in entries]}, ensure_ascii=True)
    pending: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".recent-workspaces-", delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload.encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def _lock(descriptor: int) -> None:
    if fcntl is None:
        raise OSError("The local history cannot be locked on this platform.")
    deadline = monotonic() + _LOCK_WAIT
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if monotonic() >= deadline:
                raise
            sleep(0.01)


class RecentWorkspaces:
    """One lobby runtime's MRU snapshot; callers own workspace admission."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._entries = _read(path) or ()

    @property
    def entries(self) -> tuple[Path, ...]:
        return self._entries

    def record(self, main_root: Path) -> None:
        """Record an admitted main path, keeping successful entry independent of I/O failure."""
        entry = _entry(str(main_root))
        if entry is None:
            return
        previous = self._entries
        self._entries = _prepend(entry, previous)
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            guard = self._path.with_name(f".{self._path.name}.lock")
            descriptor = os.open(guard, flags, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    return
                _lock(descriptor)
                latest = _read(self._path)
                merged = _prepend(entry, previous if latest is None else latest)
                _publish(self._path, merged)
                self._entries = merged
            finally:
                os.close(descriptor)
        except (OSError, ValueError):
            # The current process can still expose the successful admission.
            pass
