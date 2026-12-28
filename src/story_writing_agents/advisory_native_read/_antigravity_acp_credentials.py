"""Admit AGY's private, file-backed OAuth storage without reading its token."""

from __future__ import annotations

import os
import stat
import sys
from hashlib import sha256
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

_TOKEN_FILE = "antigravity-oauth-token"
_FILE_LIMIT = 128 * 1024
_STALE_REQUEST_PREFIX = "request-"
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


class AntigravityCredentialError(OSError):
    """Story cannot safely use the private AGY login."""


def _directory(name: str, parent: int, *, private: bool) -> int:
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent)
    except FileExistsError:
        pass
    descriptor = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    metadata = os.fstat(descriptor)
    forbidden = 0o077 if private else 0o022
    if metadata.st_uid != os.getuid() or metadata.st_mode & forbidden:
        os.close(descriptor)
        raise AntigravityCredentialError("AGY login storage permissions are unsafe.")
    return descriptor


def _credential_metadata(parent: int, *, links: int) -> os.stat_result | None:
    try:
        metadata = os.stat(_TOKEN_FILE, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077 or not 0 < metadata.st_size <= _FILE_LIMIT
            or not 1 <= metadata.st_nlink <= links):
        raise AntigravityCredentialError("AGY login file permissions or metadata are unsafe.")
    return metadata


def _identity(metadata: os.stat_result) -> tuple[int, int]:
    return metadata.st_dev, metadata.st_ino


def _remove_stale_link(vault: int, entry: str, expected: tuple[int, int]) -> None:
    """Remove only an interrupted request's alias of the current token under the held lock."""
    descriptors: list[int] = []
    parent = vault
    try:
        for name in (entry, "state", "antigravity-cli"):
            try:
                parent = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
            except (FileNotFoundError, NotADirectoryError):
                return
            descriptors.append(parent)
            directory = os.fstat(parent)
            if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
                return
        try:
            stored = os.stat(_TOKEN_FILE, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISREG(stored.st_mode) and _identity(stored) == expected:
            os.unlink(_TOKEN_FILE, dir_fd=parent)
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _recover_stale_links(vault: int) -> None:
    native = _credential_metadata(vault, links=2)
    if native is None or native.st_nlink == 1:
        return
    for entry in os.listdir(vault):
        if entry.startswith(_STALE_REQUEST_PREFIX):
            _remove_stale_link(vault, entry, _identity(native))


@dataclass(frozen=True, slots=True)
class CredentialLease:
    """Hold the native OAuth refresh lock until the owned child terminates."""

    directory: Path
    descriptor: int

    def check_directory(self) -> None:
        if _identity(self.directory.lstat()) != _identity(os.fstat(self.descriptor)):
            raise AntigravityCredentialError("AGY login storage changed during use.")

    def authorization_generation(self) -> str | None:
        """Return a content-free local change marker while holding the login lock.

        This identifies observable changes to the private file, not the provider
        account or its remote entitlements. No credential bytes are read.
        """
        self.check_directory()
        metadata = _credential_metadata(self.descriptor, links=2)
        if metadata is None:
            return None
        parts = (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)
        raw = ("story-agy-auth-metadata-v1:" + ":".join(map(str, parts))).encode("ascii")
        return sha256(raw).hexdigest()

    def stage(self, private_directory: int) -> os.stat_result | None:
        self.check_directory()
        _recover_stale_links(self.descriptor)
        initial = _credential_metadata(self.descriptor, links=1)
        if initial is not None:
            os.link(_TOKEN_FILE, _TOKEN_FILE, src_dir_fd=self.descriptor, dst_dir_fd=private_directory,
                    follow_symlinks=False)
            linked = _credential_metadata(private_directory, links=2)
            if linked is None or _identity(linked) != _identity(initial):
                raise AntigravityCredentialError("AGY login changed before launch.")
        return initial

    def publish(self, private_directory: int, *, initial: os.stat_result | None = None) -> bool:
        self.check_directory()
        current = _credential_metadata(self.descriptor, links=2)
        if initial is not None and (current is None or _identity(current) != _identity(initial)):
            raise AntigravityCredentialError("AGY login changed before refresh publication.")
        replacement = _credential_metadata(private_directory, links=2 if initial is not None else 1)
        if replacement is None:
            return False
        if initial is not None and _identity(initial) == _identity(replacement):
            return True
        if replacement.st_nlink != 1:
            raise AntigravityCredentialError("AGY login file has an unexpected alias.")
        os.replace(_TOKEN_FILE, _TOKEN_FILE, src_dir_fd=private_directory, dst_dir_fd=self.descriptor)
        return True


@contextmanager
def credential_lease() -> Iterator[CredentialLease]:
    """Open physically scoped, owner-only storage under Story's local state directory."""
    if sys.platform != "darwin":
        raise AntigravityCredentialError("Keychain-free AGY login is unavailable on this platform.")
    import fcntl

    home = Path.home().resolve(strict=True)
    names = (".local", "state", "story-writing-agents", "agy-oauth")
    descriptors = [os.open(home, _DIRECTORY_FLAGS)]
    try:
        for position, name in enumerate(names):
            descriptors.append(_directory(name, descriptors[-1], private=position >= 2))
        lock = os.open(".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                       0o600, dir_fd=descriptors[-1])
        descriptors.append(lock)
        metadata = os.fstat(lock)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077 or metadata.st_nlink != 1):
            raise AntigravityCredentialError("AGY login lock permissions are unsafe.")
        try:
            # Never block an event loop that might own the AGY child using this lease.
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AntigravityCredentialError("AGY login storage is in use. Retry after the current request.") from None
        lease = CredentialLease(home.joinpath(*names), descriptors[-2])
        lease.check_directory()
        yield lease
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def antigravity_authorization_generation() -> str | None:
    """Observe the current local generation without opening credential content."""
    try:
        with credential_lease() as lease:
            return lease.authorization_generation()
    except (OSError, RuntimeError, ValueError):
        return None
