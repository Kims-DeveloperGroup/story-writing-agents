"""Persist the active desktop outline's display state outside workspace contents."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from threading import Lock
from time import monotonic, sleep
from typing import Iterator
from uuid import uuid4

try:
    import fcntl
except ImportError:  # pragma: no cover - desktop persistence is only used on macOS
    fcntl = None  # type: ignore[assignment]


_MAX_BYTES = 1024 * 1024
_MAX_UNREAD = 4096
_MAX_GROUPS = 16
_GROUP_ID = re.compile(r"[0-9a-f]{32}")
_MESSAGE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._/-]{0,159}")
_OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def _number(value: object, low: float, high: float) -> int | float | None:
    if type(value) in (int, float) and low <= value <= high:
        return value
    return None


def _key(value: object) -> bool:
    return isinstance(value, str) and _MESSAGE_KEY.fullmatch(value) is not None


def _anchor(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict) or not _key(value.get("key")):
        return None
    offset = _number(value.get("offset"), -100_000_000, 100_000_000)
    if offset is None:
        return None
    result: dict[str, object] = {"key": value["key"], "offset": offset}
    section = value.get("section")
    if type(section) is int and 0 <= section <= 32768:
        result["section"] = section
    if (ratio := _number(value.get("ratio"), 0, 1)) is not None:
        result["ratio"] = ratio
    return result


def _position(value: dict[str, object]) -> dict[str, object]:
    unread = value.get("unread")
    if isinstance(unread, list):
        keys = list(dict.fromkeys(item for item in unread if _key(item)))[:_MAX_UNREAD]
    else:
        keys = []
    return {"unread": keys, "anchor": _anchor(value.get("anchor"))}


def _state(value: dict[str, object]) -> dict[str, object]:
    result = {**_position(value), "width": _number(value.get("width"), 1, 16384)}
    if isinstance(review := value.get("review"), dict):
        result["review"] = _position(review)
    return result


def _valid_position(value: dict[str, object]) -> bool:
    unread = value.get("unread")
    anchor = value.get("anchor")
    return (
        isinstance(unread, list) and len(unread) <= _MAX_UNREAD and all(_key(item) for item in unread)
        and (anchor is None or _anchor(anchor) == anchor)
    )


def _valid_write(value: object) -> dict[str, object] | None:
    required = {"unread", "anchor", "width"}
    if not isinstance(value, dict) or not required <= value.keys() <= required | {"review"}:
        return None
    if not _valid_position(value):
        return None
    # A corrupt or unknown value from the bridge must not replace a good file.
    if value["width"] is not None and _number(value["width"], 1, 16384) is None:
        return None
    if "review" in value:
        review = value["review"]
        if not isinstance(review, dict) or review.keys() != {"unread", "anchor"} or not _valid_position(review):
            return None
    return _state(value)


@contextmanager
def _private_directory(path: Path) -> Iterator[int]:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | _OPEN_FLAGS)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise OSError("The outline reading state directory must be private.")
        yield descriptor
    finally:
        os.close(descriptor)


def _read(directory: Path, name: str) -> dict[str, object] | None:
    try:
        with _private_directory(directory) as root:
            with os.fdopen(os.open(name, os.O_RDONLY | _OPEN_FLAGS, dir_fd=root), "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) & 0o077):
                    return None
                payload = stream.read(_MAX_BYTES + 1)
        if len(payload) > _MAX_BYTES:
            return None
        document = json.loads(payload)
        if isinstance(document, dict) and type(document.get("version")) is int and document["version"] == 1:
            return _state(document)
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _lock_directory(root: int) -> None:
    if fcntl is None:
        raise OSError("The outline reading state cannot be locked on this platform.")
    deadline = monotonic() + 0.25
    while True:
        try:
            fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if monotonic() >= deadline:
                raise
            sleep(0.01)


def _publish(directory: Path, name: str, state: dict[str, object]) -> None:
    payload = json.dumps({"version": 1, **state}, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(payload) > _MAX_BYTES:
        raise ValueError("The outline reading state exceeds its local size limit.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _private_directory(directory) as root:
        _lock_directory(root)
        pending = f".reading-{uuid4().hex}"
        descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=root)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, name, src_dir_fd=root, dst_dir_fd=root)
        finally:
            try:
                os.unlink(pending, dir_fd=root)
            except FileNotFoundError:
                pass


class DesktopOutlineReadingState:
    """Own the attached editor's accepted display state and background publications."""

    def __init__(self, directory: Path, workspace: Path, session: str) -> None:
        self._directory = directory
        self._identity = os.fsencode(workspace) + b"\0" + session.encode("utf-8") + b"\0"
        self._guard = Lock()
        self._recent: OrderedDict[str, dict[str, object]] = OrderedDict()
        self._pending: dict[str, dict[str, object]] = {}
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-outline-reading")
        self._publishing = False
        self._closed = False

    def _name(self, group_id: str) -> str | None:
        if _GROUP_ID.fullmatch(group_id) is None:
            return None
        return sha256(self._identity + group_id.encode("ascii")).hexdigest() + ".json"

    def load(self, group_id: str) -> dict[str, object] | None:
        """Read the current group's latest accepted state or its private file."""
        name = self._name(group_id)
        if name is None:
            return None
        with self._guard:
            recent = self._recent.get(name)
            if recent is not None:
                return recent
        return _read(self._directory, name)

    def save(self, group_id: str, value: object) -> bool:
        """Accept a valid snapshot without waiting for filesystem I/O."""
        name = self._name(group_id)
        state = _valid_write(value)
        if name is None or state is None:
            return False
        with self._guard:
            if self._closed or name not in self._pending and len(self._pending) >= _MAX_GROUPS:
                return False
            self._recent[name] = state
            self._recent.move_to_end(name)
            if len(self._recent) > _MAX_GROUPS:
                self._recent.popitem(last=False)
            self._pending[name] = state
            if not self._publishing:
                self._publishing = True
                self._worker.submit(self._publish_pending)
        return True

    def _publish_pending(self) -> None:
        while True:
            with self._guard:
                name = next(iter(self._pending), None)
                if name is None:
                    self._publishing = False
                    return
                state = self._pending.pop(name)
            try:
                _publish(self._directory, name, state)
            except (OSError, ValueError):
                # Preserve the current view's accepted state on a local write failure.
                pass

    def close(self) -> None:
        """Finish accepted writes before retiring the attached editor."""
        with self._guard:
            self._closed = True
        self._worker.shutdown(wait=True)
