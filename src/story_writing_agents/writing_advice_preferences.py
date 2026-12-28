"""Own private, revision-qualified writing preferences in the main Git directory."""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from logging import getLogger
from pathlib import Path
from threading import RLock
from uuid import uuid4

try:
    import fcntl
except ImportError:  # pragma: no cover - unsupported workspace platform
    fcntl = None  # type: ignore[assignment]

from .errors import WorkspaceFormatError
from .workspace.initialization import WRITING_WORKSPACE_LAYOUT, inspect_workspace_root
from .workspace.root_contracts import WorkspaceRootRole, WorkspaceRootState
from .workspace.root_filesystem import lexical_absolute, open_directory, open_existing_root


_LEGACY_NAME = "story-advice-settings.json"
_NAME = "story-advice-settings-v2.json"
_LOCK_NAME = ".story-advice-settings-v2.lock"
_MAX_BYTES = 64 * 1024
_MAX_INTEGER_DIGITS = 128


@dataclass(frozen=True, slots=True)
class PreferenceSnapshot:
    """A decoded preference and the exact private-file revision it came from."""

    value: dict[str, object]
    revision: str
    writable: bool
    legacy: bool
    readable: bool = True


class PreferenceCommitState(StrEnum):
    """Observations for one pending settings publication."""

    PREVIOUS = "previous"
    COMMITTED = "committed"
    UNKNOWN = "unknown"
    NOT_PUBLISHED = "not_published"


class _WriteStage(StrEnum):
    NEW = "new"
    PREPARING = "preparing"
    REPLACING = "replacing"
    FINISHED = "finished"
    FAILED_BEFORE_REPLACE = "failed_before_replace"


class PreferenceWriteUncertain(OSError):
    """A replacement failed without an observable old or new revision."""


class PreferenceUpdateTicket:
    """One pending write and publication, independent of immutable snapshots."""

    __slots__ = ("_observation", "_settled", "_attempt", "_guard")

    def __init__(self, previous_revision: str | None = None) -> None:
        if previous_revision is not None and type(previous_revision) is not str:
            raise TypeError("preference revision must be text or None")
        self._guard = RLock()
        self._observation = (PreferenceCommitState.UNKNOWN, previous_revision, None)
        self._settled = False
        self._attempt = (_WriteStage.NEW, None)

    @property
    def pending(self) -> bool:
        with self._guard:
            return not self._settled

    @property
    def observation(self) -> tuple[PreferenceCommitState, str | None, str | None]:
        with self._guard:
            return self._observation

    def begin_write(self, owner: object) -> None:
        """Reserve the one store attempt for this caller-owned token."""
        with self._guard:
            if self._settled or self._attempt[0] is not _WriteStage.NEW:
                raise ValueError("This preference update cannot be written again.")
            self._attempt = (_WriteStage.PREPARING, owner)

    def before_replace(self, previous: str, candidate: str) -> None:
        """Record both revisions before entering the potentially ambiguous syscall."""
        with self._guard:
            stage, owner = self._attempt
            if self._settled or stage is not _WriteStage.PREPARING:
                raise ValueError("This preference update cannot enter replacement again.")
            self._observation = (PreferenceCommitState.UNKNOWN, previous, candidate)
            self._attempt = (_WriteStage.REPLACING, owner)

    def observe(self, state: PreferenceCommitState) -> None:
        with self._guard:
            _, previous, candidate = self._observation
            self._observation = (state, previous, candidate)

    def finish_write(self, owner: object, *, failed: bool = False) -> None:
        """Make rechecking possible after the owning store attempt has unwound."""
        with self._guard:
            stage, writer = self._attempt
            if writer is not owner or stage not in (_WriteStage.PREPARING, _WriteStage.REPLACING):
                return
            if failed and stage is _WriteStage.PREPARING:
                _, previous, _ = self._observation
                self._observation = (PreferenceCommitState.NOT_PUBLISHED, previous, None)
                self._attempt = (_WriteStage.FAILED_BEFORE_REPLACE, owner)
            else:
                self._attempt = (_WriteStage.FINISHED, owner)

    def abort_before_write(self) -> None:
        """Record a caller-owned failure before the store was entered."""
        with self._guard:
            if self._attempt[0] is _WriteStage.NEW and not self._settled:
                _, previous, _ = self._observation
                self._observation = (PreferenceCommitState.NOT_PUBLISHED, previous, None)
                self._attempt = (_WriteStage.FAILED_BEFORE_REPLACE, None)

    def reconciliation_ready(self) -> bool:
        """Exclude writes that have not yet unwound from rechecking."""
        with self._guard:
            return self._attempt[0] in (_WriteStage.FINISHED, _WriteStage.FAILED_BEFORE_REPLACE)

    def settle(self) -> None:
        with self._guard:
            self._settled = True


@contextmanager
def _git_directory(root: Path) -> Iterator[int]:
    lexical = lexical_absolute(root)
    physical = lexical.parent.resolve() / lexical.name
    inspection = inspect_workspace_root(physical, layout=WRITING_WORKSPACE_LAYOUT)
    if inspection.state is not WorkspaceRootState.READY or inspection.main_root is None:
        raise WorkspaceFormatError("The v3 writing workspace is not ready.")
    main = inspection.main_root
    if main != physical:
        inspection = inspect_workspace_root(main, layout=WRITING_WORKSPACE_LAYOUT)
    if (inspection.state is not WorkspaceRootState.READY or inspection.role is not WorkspaceRootRole.MAIN
            or inspection.main_root != main or inspection.identity is None):
        raise WorkspaceFormatError("The main writing workspace is not ready.")
    descriptor = open_existing_root(main, inspection.identity)
    try:
        git = open_directory(descriptor, ".git", create=False)
        try:
            yield git
        finally:
            os.close(git)
    finally:
        os.close(descriptor)


def _read(directory: int, name: str) -> tuple[bytes | None, bool]:
    """Return missing as None; do not interpret an unsafe file as missing."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None, True
    except OSError:
        return None, False
    try:
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None, False
            payload = stream.read(_MAX_BYTES + 1)
    except OSError:
        return None, False
    return (payload, True) if len(payload) <= _MAX_BYTES else (None, False)


def _decode(payload: bytes | None, version: int) -> tuple[dict[str, object], bool] | None:
    if payload is None:
        return None
    damaged = False

    def invalid_value() -> list[object]:
        # Every known preference field expects an object or a scalar, never an array.
        return []

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        nonlocal damaged
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                damaged = True
                result[key] = invalid_value()
            else:
                result[key] = value
        return result

    def bounded_integer(text: str) -> object:
        if len(text.removeprefix("-")) > _MAX_INTEGER_DIGITS:
            return invalid_value()
        try:
            return int(text)
        except ValueError:
            return invalid_value()

    def finite(text: str) -> object:
        try:
            value = float(text)
        except (ValueError, OverflowError):
            return invalid_value()
        return value if math.isfinite(value) else invalid_value()

    def constant(_text: str) -> object:
        nonlocal damaged
        damaged = True
        return invalid_value()

    try:
        value = json.loads(payload, object_pairs_hook=unique, parse_int=bounded_integer,
                           parse_float=finite, parse_constant=constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if type(value) is not dict or type(value.get("version")) is not int or value["version"] != version:
        return None
    return value, not damaged


def _revision(directory: int, current: bytes | None, legacy: bytes | None) -> str:
    digest = hashlib.sha256()
    identity = os.fstat(directory)
    digest.update(f"{identity.st_dev}:{identity.st_ino}".encode("ascii") + b"\x00")
    for label, payload in ((b"v2", current), (b"v1", legacy if current is None else None)):
        digest.update(label + b"\x00")
        digest.update(b"missing" if payload is None else b"present\x00" + payload)
        digest.update(b"\x00")
    return digest.hexdigest()


def _snapshot(directory: int) -> PreferenceSnapshot:
    current, current_safe = _read(directory, _NAME)
    if not current_safe:
        return PreferenceSnapshot({}, _revision(directory, None, None), False, False, False)
    if current is not None:
        decoded = _decode(current, 2)
        # Recover independent fields without replacing an ambiguous document.
        value, writable = decoded if decoded is not None else ({}, False)
        return PreferenceSnapshot(value, _revision(directory, current, None), writable, False, decoded is not None)
    legacy, legacy_safe = _read(directory, _LEGACY_NAME)
    if not legacy_safe:
        return PreferenceSnapshot({}, _revision(directory, None, None), False, True, False)
    if legacy is None:
        return PreferenceSnapshot({}, _revision(directory, None, None), True, True)
    decoded = _decode(legacy, 1)
    value, writable = decoded if decoded is not None else ({}, False)
    return PreferenceSnapshot(value, _revision(directory, None, legacy), writable, True, decoded is not None)


def load_preferences_snapshot(root: Path) -> PreferenceSnapshot:
    """Read one immutable revision; missing or damaged content has no overrides."""
    try:
        with _git_directory(root) as directory:
            return _snapshot(directory)
    except OSError:
        # A later save cannot mistake an unreadable directory for an empty one.
        return PreferenceSnapshot({}, "", False, False, False)


def load_preferences_for_refresh(root: Path) -> PreferenceSnapshot | None:
    """Read a trustworthy current snapshot under the same lock as writers."""
    try:
        with _git_directory(root) as directory:
            lock = os.open(_LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                           0o600, dir_fd=directory)
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode) or fcntl is None:
                    return None
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                snapshot = _snapshot(directory)
                return snapshot if snapshot.readable and snapshot.writable else None
            finally:
                os.close(lock)
    except (OSError, WorkspaceFormatError):
        return None


def load_preferences(root: Path) -> dict[str, object]:
    """Retain the prior read interface for callers that only need values."""
    return load_preferences_snapshot(root).value


def reconcile_preferences(
    root: Path, ticket: PreferenceUpdateTicket,
) -> tuple[PreferenceCommitState, PreferenceSnapshot | None]:
    """Report a pre-replacement failure or recheck revisions under the writer lock."""
    if not ticket.reconciliation_ready():
        return PreferenceCommitState.UNKNOWN, None
    _state, previous, candidate = ticket.observation
    if _state is PreferenceCommitState.NOT_PUBLISHED:
        return _state, None
    ticket.observe(PreferenceCommitState.UNKNOWN)
    try:
        with _git_directory(root) as directory:
            lock = os.open(_LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                           0o600, dir_fd=directory)
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode) or fcntl is None:
                    return PreferenceCommitState.UNKNOWN, None
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                current = _snapshot(directory)
                if candidate is not None and current.writable and current.revision == candidate and candidate != previous:
                    state = PreferenceCommitState.COMMITTED
                elif previous and current.readable and current.revision == previous:
                    state = PreferenceCommitState.PREVIOUS
                else:
                    state = PreferenceCommitState.UNKNOWN
                ticket.observe(state)
                return state, current
            finally:
                os.close(lock)
    except (OSError, WorkspaceFormatError):
        ticket.observe(PreferenceCommitState.UNKNOWN)
        return PreferenceCommitState.UNKNOWN, None


def save_preferences(
    root: Path, value: dict[str, object], *, revision: str | None = None,
    ticket: PreferenceUpdateTicket | None = None,
) -> str:
    """Atomically publish v2 only if the originally observed revision still matches."""
    if ticket is None:
        return _save_preferences(root, value, revision=revision, ticket=None)
    owner = object()
    try:
        ticket.begin_write(owner)
        result = _save_preferences(root, value, revision=revision, ticket=ticket)
        ticket.finish_write(owner)
        return result
    except BaseException:
        ticket.finish_write(owner, failed=True)
        raise


def _save_preferences(
    root: Path, value: dict[str, object], *, revision: str | None,
    ticket: PreferenceUpdateTicket | None,
) -> str:
    payload = json.dumps({**value, "version": 2}, ensure_ascii=True, allow_nan=False).encode("ascii")
    if len(payload) > _MAX_BYTES:
        raise ValueError("The advice settings exceed the local preference capacity.")
    committed: str | None = None
    uncertain = False
    try:
        with _git_directory(root) as directory:
            flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            lock = os.open(_LOCK_NAME, flags, 0o600, dir_fd=directory)
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode):
                    raise OSError("invalid preference lock")
                if fcntl is None:
                    raise OSError("preference locking is unavailable")
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                current = _snapshot(directory)
                initial = _revision(directory, None, None)
                expected = initial if revision is None else revision
                if not current.writable or current.revision != expected:
                    raise OSError("preference revision changed or is not writable")
                next_revision = _revision(directory, payload, None)
                pending = f".{_NAME}-{uuid4().hex}"
                fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
                    if ticket is not None:
                        ticket.before_replace(current.revision, next_revision)
                    try:
                        os.replace(pending, _NAME, src_dir_fd=directory, dst_dir_fd=directory)
                    except BaseException as replacement_error:
                        # Some filesystems can return an ambiguous replacement error.
                        # Reconcile while the same lock and directory are still held.
                        try:
                            observed = _snapshot(directory)
                        except OSError:
                            uncertain = True
                            raise replacement_error
                        if observed.writable and observed.revision == next_revision:
                            committed = next_revision
                            if ticket is not None:
                                ticket.observe(PreferenceCommitState.COMMITTED)
                        elif not observed.writable or observed.revision != current.revision:
                            uncertain = True
                            raise
                        else:
                            if ticket is not None:
                                ticket.observe(PreferenceCommitState.PREVIOUS)
                            raise
                        if (not isinstance(replacement_error, OSError) or
                                isinstance(replacement_error, InterruptedError) or
                                replacement_error.errno == errno.ECANCELED):
                            raise
                    else:
                        committed = next_revision
                        if ticket is not None:
                            ticket.observe(PreferenceCommitState.COMMITTED)
                except BaseException:
                    try:
                        os.unlink(pending, dir_fd=directory)
                    except OSError:
                        pass
                    raise
            finally:
                os.close(lock)
    except OSError as error:
        if isinstance(error, InterruptedError) or error.errno == errno.ECANCELED:
            raise
        if committed is not None:
            getLogger(__name__).warning("Preference storage cleanup failed after the new settings were committed.")
            return committed
        if uncertain:
            raise PreferenceWriteUncertain(
                "에이전트 설정 저장 여부를 확인할 수 없습니다. 설정을 다시 열어 확인하세요."
            ) from error
        raise OSError("에이전트 설정을 저장할 수 없습니다. 이전 설정을 유지했습니다. 설정을 다시 열어 확인하세요.") from error
    assert committed is not None
    return committed
