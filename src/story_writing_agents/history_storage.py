"""Descriptor-bound private JSON storage shared by v3 history owners."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from .git.repository_lock import GitRepositoryLease, GitRepositoryLockFailure, lock_git_repository
from .git.session_contracts import GitSessionIdentity

_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
_UNCHECKED = object()


class AdvisoryHistoryError(ValueError):
    """Advisory history is unavailable or failed its storage contract."""


@contextmanager
def open_history_scope(
    identity: GitSessionIdentity, namespace: str, generation: str, *, create: bool = False,
) -> Iterator[tuple[int | None, tuple[tuple[int, int], ...]]]:
    try:
        with lock_git_repository(identity.main_root) as repository:
            with open_locked_history_scope(repository, identity, namespace, generation, create=create) as scope:
                yield scope
    except (OSError, GitRepositoryLockFailure, RecursionError, UnicodeError) as error:
        raise AdvisoryHistoryError("The local advisory history could not be accessed.") from error


@contextmanager
def open_locked_history_scope(
    repository: GitRepositoryLease, identity: GitSessionIdentity, namespace: str, generation: str,
    *, create: bool = False,
) -> Iterator[tuple[int | None, tuple[tuple[int, int], ...]]]:
    """Borrow a verified Git lease and open one private generation directory."""
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise AdvisoryHistoryError("Advisory history requires descriptor-bound storage.")
    if (
        type(repository) is not GitRepositoryLease or type(identity) is not GitSessionIdentity
        or type(namespace) is not str or re.fullmatch(r"[a-z][a-z0-9-]{0,127}", namespace) is None
        or type(generation) is not str or re.fullmatch(r"[a-f0-9]{64}", generation) is None
    ):
        raise AdvisoryHistoryError("The private history scope is invalid.")
    try:
        repository.require_active()
        if repository.main_root != identity.main_root:
            raise AdvisoryHistoryError("The private history scope belongs to another repository.")
        common = repository.common_descriptor
        with open_directory(common, namespace, create=create) as root:
            if root is None:
                yield None, ()
                return
            with open_directory(root, identity.session_id, create=create) as session:
                if session is None:
                    yield None, ()
                    return
                with open_directory(session, generation, create=create) as directory:
                    if directory is None:
                        yield None, ()
                        return
                    parents = (repository.root_identity, repository.common_identity)
                    scopes = tuple(file_identity(os.fstat(fd)) for fd in (root, session, directory))
                    yield directory, (*parents, *scopes)
        repository.require_active()
    except (OSError, GitRepositoryLockFailure, RecursionError, UnicodeError) as error:
        raise AdvisoryHistoryError("The local advisory history could not be accessed.") from error


def file_identity(value: os.stat_result) -> tuple[int, int]:
    return value.st_dev, value.st_ino


def _private(value: os.stat_result) -> bool:
    return value.st_uid == os.geteuid() and not value.st_mode & 0o077


def private_file(value: os.stat_result) -> bool:
    return stat.S_ISREG(value.st_mode) and value.st_nlink == 1 and _private(value)


@contextmanager
def open_directory(parent: int, name: str, *, create: bool) -> Iterator[int | None]:
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        else:
            os.fsync(parent)
    try:
        descriptor = os.open(name, _DIRECTORY_FLAGS | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        yield None
        return
    try:
        facts = os.fstat(descriptor)
        if not stat.S_ISDIR(facts.st_mode) or not _private(facts):
            raise AdvisoryHistoryError("The advisory history directory is not private.")
        yield descriptor
        if file_identity(os.stat(name, dir_fd=parent, follow_symlinks=False)) != file_identity(facts):
            raise AdvisoryHistoryError("The advisory history directory changed during access.")
    finally:
        os.close(descriptor)


def encode_json(value: object, *, ascii_only: bool = False) -> bytes:
    try:
        return (json.dumps(value, ensure_ascii=ascii_only, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise AdvisoryHistoryError("The advisory record is not valid UTF-8 JSON.") from None


def read_json(directory: int, name: str, limit: int, *, ascii_only: bool = False) -> object | None:
    try:
        descriptor = os.open(name, _READ_FLAGS | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as stream:
        observed = os.fstat(descriptor)
        if not private_file(observed) or observed.st_size > limit:
            raise AdvisoryHistoryError("The advisory record is unsafe or exceeds its limit.")
        data = stream.read(limit + 1)
        after = os.fstat(descriptor)
        named = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (
            len(data) != observed.st_size
            or file_identity(observed) != file_identity(named) or not private_file(named)
            or (observed.st_mtime_ns, observed.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns)
        ):
            raise AdvisoryHistoryError("The advisory record changed during access.")
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        raise AdvisoryHistoryError("The advisory record contains invalid JSON.") from None
    if value is None or encode_json(value, ascii_only=ascii_only) != data:
        raise AdvisoryHistoryError("The advisory record is not canonical JSON.")
    return value


def publish_json(
    directory: int, name: str, value: object, *, limit: int, create: bool = False, ascii_only: bool = False,
    expected_digest: str | None | object = _UNCHECKED,
) -> None:
    if expected_digest is not _UNCHECKED and expected_digest is not None and (
        type(expected_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", expected_digest) is None
    ):
        raise AdvisoryHistoryError("Invalid expected private-record digest.")
    data = encode_json(value, ascii_only=ascii_only)
    if len(data) > limit:
        raise AdvisoryHistoryError("The advisory history exceeds its storage limit.")
    if create:
        try:
            os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise AdvisoryHistoryError("The advisory conversation identifier already exists.")
    temporary = f".{uuid4().hex}.pending"
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory,
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if expected_digest is not _UNCHECKED:
            current = read_json(directory, name, limit, ascii_only=ascii_only)
            digest = None if current is None else hashlib.sha256(
                encode_json(current, ascii_only=ascii_only),
            ).hexdigest()
            if digest != expected_digest:
                raise AdvisoryHistoryError("The private record changed before publication.")
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
