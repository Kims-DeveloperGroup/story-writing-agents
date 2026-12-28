"""Preload one bounded Codex model catalog for a Story application launch."""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from .provider_catalog import ProviderCatalogDiscovery, ProviderCatalogService, ProviderCatalogState
from .writing_codex_path import LocalPathIdentity, find_story_codex


_MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
_DIGEST_BUDGET_SECONDS = 5.0


def catalog_executable_digest(executable: LocalPathIdentity, *, cancel: Event | None = None) -> str | None:
    """Observe bounded executable content without following a changed path."""
    deadline = monotonic() + _DIGEST_BUDGET_SECONDS
    try:
        if not executable.current():
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(executable.path, flags)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) !=
                    (executable.device, executable.inode) or before.st_size > _MAX_EXECUTABLE_BYTES):
                return None
            digest = sha256()
            total = 0
            while True:
                if (cancel is not None and cancel.is_set()) or monotonic() > deadline:
                    return None
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_EXECUTABLE_BYTES:
                    return None
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            named = executable.path.lstat()
            metadata = lambda value: (value.st_dev, value.st_ino, value.st_mode, value.st_size,
                                      value.st_mtime_ns, value.st_ctime_ns)
            if (total != before.st_size or metadata(before) != metadata(after) or metadata(after) != metadata(named)
                    or not executable.current() or monotonic() > deadline):
                return None
            return digest.hexdigest()
    except (OSError, RuntimeError, ValueError):
        return None


class WritingAdviceCatalog:
    """Own the startup job and expose only its immutable result to Settings."""

    def __init__(self, root: Path) -> None:
        self._cancel = Event()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-advice-catalog")
        self._result: Future[ProviderCatalogDiscovery]
        try:
            self._result = self._worker.submit(self._discover, root)
        except RuntimeError:
            self.close()
            self._result = Future()
            self._result.set_result(ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED))

    def __enter__(self) -> WritingAdviceCatalog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._cancel.set()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def snapshot(self) -> ProviderCatalogDiscovery | None:
        """Return None during startup and retain success or failure thereafter."""
        if not self._result.done():
            return None
        try:
            return self._result.result()
        except CancelledError:
            return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)

    def _discover(self, root: Path) -> ProviderCatalogDiscovery:
        try:
            executable = find_story_codex(root)
            if executable is None or not executable.current():
                return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)
            digest = catalog_executable_digest(executable, cancel=self._cancel)
            if digest is None:
                return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)
            with TemporaryDirectory(prefix="story-advice-catalog-") as directory:
                result = ProviderCatalogService(
                    Path(directory), codex_executable=str(executable.path),
                    cancel=self._cancel,
                ).discover("codex")
            if not result.ready:
                return result
            if not executable.current() or catalog_executable_digest(executable, cancel=self._cancel) != digest:
                return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)
            return replace(result, executable_identity=(executable.path, executable.device, executable.inode),
                           executable_digest=digest)
        except (OSError, RuntimeError, ValueError):
            return ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED)
