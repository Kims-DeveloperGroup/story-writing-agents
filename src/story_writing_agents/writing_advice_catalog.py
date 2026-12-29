"""Own bounded provider catalog observations for a Story application launch."""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Event, RLock
from time import monotonic

from .provider_catalog import ProviderCatalogDiscovery, ProviderCatalogService, ProviderCatalogState
from .writing_advice_availability import ProviderObservationScope
from .writing_codex_path import LocalPathIdentity, find_story_antigravity, find_story_codex


_MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
_DIGEST_BUDGET_SECONDS = 5.0
_AGY_DISCOVERY_TIMEOUT_SECONDS = 8.0
_MAX_AGY_OBSERVATIONS = 16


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


def catalog_executable_stamp(executable: LocalPathIdentity) -> tuple[int, int, int, int] | None:
    """Compare a previously hashed executable without reading it on the UI thread."""
    try:
        if not executable.current():
            return None
        status = executable.path.lstat()
        if not stat.S_ISREG(status.st_mode) or (status.st_dev, status.st_ino) != (
            executable.device, executable.inode,
        ):
            return None
        return status.st_mode, status.st_size, status.st_mtime_ns, status.st_ctime_ns
    except (OSError, RuntimeError, ValueError):
        return None


def _antigravity_authorization_is_current(expected: str) -> bool:
    from .advisory_native_read.antigravity_capabilities import current_antigravity_authorization_generation

    return current_antigravity_authorization_generation() == expected


def antigravity_observation_scope(discovery: ProviderCatalogDiscovery | None) -> ProviderObservationScope | None:
    """Attach executable proof and a live authorization check to an AGY observation."""
    if (discovery is None or not discovery.ready or discovery.provider != "antigravity"
            or discovery.executable_identity is None or discovery.executable_stamp is None
            or discovery.executable_digest is None or discovery.authorization_generation is None):
        return None
    path, device, inode = discovery.executable_identity
    return ProviderObservationScope(
        "antigravity", path, device, inode, discovery.authorization_generation,
        discovery.executable_stamp, _antigravity_authorization_is_current,
    )


def current_antigravity_scope(
    discovery: ProviderCatalogDiscovery | None, executable: LocalPathIdentity | None,
) -> ProviderObservationScope | None:
    """Requalify an AGY observation against the current executable and local login marker."""
    scope = antigravity_observation_scope(discovery)
    if (scope is None or executable is None or not executable.current()
            or (executable.path, executable.device, executable.inode) != (
                scope.executable, scope.device, scope.inode,
            )):
        return None
    return scope if scope.is_current(executable.path) else None


@contextmanager
def confirmed_antigravity_catalogs(
    root: Path, discoveries: tuple[ProviderCatalogDiscovery, ...],
) -> Iterator[None]:
    """Guard an explicit AGY selection through its preference-store commit."""
    if not discoveries:
        yield
        return
    executable = find_story_antigravity(root)
    generation = discoveries[0].authorization_generation

    def matches() -> bool:
        if executable is None or generation is None or find_story_antigravity(root) != executable:
            return False
        stamp = catalog_executable_stamp(executable)
        return stamp is not None and all(
            item.ready and item.provider == "antigravity" and item.authorization_generation == generation
            and item.executable_identity == (executable.path, executable.device, executable.inode)
            and item.executable_digest is not None and item.executable_stamp == stamp
            for item in discoveries
        )

    if not matches():
        raise ValueError("AGY 목록이 변경되어 설정을 저장하지 못했습니다. 다시 확인하세요.")
    from .advisory_native_read.antigravity_capabilities import hold_antigravity_authorization_generation

    stack = ExitStack()
    try:
        stack.enter_context(hold_antigravity_authorization_generation(generation))
    except (OSError, RuntimeError, ValueError):
        stack.close()
        raise ValueError("AGY 로그인 범위를 확인하지 못했습니다. 다시 확인하세요.") from None
    with stack:
        if not matches():
            raise ValueError("AGY 실행기가 변경되어 설정을 저장하지 못했습니다. 다시 확인하세요.")
        yield


class WritingAdviceCatalog:
    """Own the startup job and expose only its immutable result to Settings."""

    def __init__(self, root: Path) -> None:
        self._cancel = Event()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-advice-catalog")
        self._agy_worker: ThreadPoolExecutor | None = None
        self._agy_results: dict[tuple[Path, str | None], Future[ProviderCatalogDiscovery]] = {}
        self._agy_guard = RLock()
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
        with self._agy_guard:
            if self._agy_worker is not None:
                self._agy_worker.shutdown(wait=False, cancel_futures=True)

    def snapshot(self) -> ProviderCatalogDiscovery | None:
        """Return None during startup and retain success or failure thereafter."""
        if not self._result.done():
            return None
        try:
            return self._result.result()
        except CancelledError:
            return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)

    def antigravity_snapshot(
        self, root: Path, model: str | None = None, *, retry_failed: bool = False, refresh: bool = False,
        wait: bool = False,
    ) -> ProviderCatalogDiscovery | None:
        """Observe one AGY model on the catalog worker, optionally waiting for a settings edit."""
        try:
            key = (root.resolve(strict=True), model)
            if model is not None and (type(model) is not str or len(model.encode("utf-8")) > 256):
                raise ValueError("invalid model identity")
        except (OSError, RuntimeError, ValueError):
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.FAILED)
        with self._agy_guard:
            future = self._agy_results.get(key)
            if future is not None and future.done():
                try:
                    result = future.result()
                except CancelledError:
                    result = ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
                if result.ready:
                    executable = find_story_antigravity(key[0])
                    if current_antigravity_scope(result, executable) is not None and not refresh:
                        return result
                    # A busy/missing login or changed executable is unknown.
                    # Explicit retry, rather than an automatic model call, refreshes it.
                    if not retry_failed and not refresh:
                        return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
                elif not retry_failed and not refresh:
                    return result
                self._agy_results.pop(key, None)
                future = None
            if future is None:
                if self._cancel.is_set():
                    return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
                while len(self._agy_results) >= _MAX_AGY_OBSERVATIONS:
                    finished = next((item for item, job in self._agy_results.items() if job.done()), None)
                    if finished is None:
                        return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.FAILED)
                    self._agy_results.pop(finished)
                if self._agy_worker is None:
                    self._agy_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-agy-catalog")
                try:
                    future = self._agy_worker.submit(self._discover_antigravity, *key)
                except RuntimeError:
                    return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.FAILED)
                self._agy_results[key] = future
        if not wait:
            return None
        try:
            result = future.result(timeout=_AGY_DISCOVERY_TIMEOUT_SECONDS + 2 * _DIGEST_BUDGET_SECONDS)
        except TimeoutError:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.TIMED_OUT)
        except CancelledError:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
        if result.ready and current_antigravity_scope(result, find_story_antigravity(key[0])) is None:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
        return result

    def _discover_antigravity(self, root: Path, model: str | None) -> ProviderCatalogDiscovery:
        import asyncio

        from .advisory_native_read.antigravity_capabilities import (
            AntigravityAcpConfiguration, observe_antigravity_capabilities,
        )
        from .advisory_provider import AdvisoryProviderAuthenticationRequired, AdvisoryProviderUnavailable

        try:
            executable = find_story_antigravity(root)
            if executable is None or self._cancel.is_set():
                return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
            stamp = catalog_executable_stamp(executable)
            digest = catalog_executable_digest(executable, cancel=self._cancel)
            if stamp is None or digest is None or catalog_executable_stamp(executable) != stamp:
                return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)

            async def observe() -> AntigravityAcpConfiguration:
                task = asyncio.create_task(observe_antigravity_capabilities(
                    executable.path, selected_model=model, timeout_seconds=_AGY_DISCOVERY_TIMEOUT_SECONDS,
                ))

                async def cancel_on_close() -> None:
                    while not self._cancel.is_set():
                        await asyncio.sleep(0.1)
                    task.cancel()

                watcher = asyncio.create_task(cancel_on_close())
                try:
                    return await task
                finally:
                    watcher.cancel()

            observation = asyncio.run(observe())
            if (self._cancel.is_set() or catalog_executable_stamp(executable) != stamp
                    or catalog_executable_digest(executable, cancel=self._cancel) != digest
                    or catalog_executable_stamp(executable) != stamp):
                return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
            return ProviderCatalogDiscovery(
                "antigravity", ProviderCatalogState.READY, observation.catalog,
                (executable.path, executable.device, executable.inode), digest,
                observation.authorization_generation, stamp, observation.effort_model,
                effort_options_complete=observation.effort_options_complete,
                unavailable_model=observation.unavailable_model,
            )
        except asyncio.CancelledError:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.UNAVAILABLE)
        except TimeoutError:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.TIMED_OUT)
        except AdvisoryProviderAuthenticationRequired:
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.AUTHENTICATION_REQUIRED)
        except (OSError, RuntimeError, ValueError, AdvisoryProviderUnavailable):
            return ProviderCatalogDiscovery("antigravity", ProviderCatalogState.FAILED)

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
