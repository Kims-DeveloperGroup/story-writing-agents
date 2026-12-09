"""Own the private Codex sign-in lifecycle for one graphical lobby."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic

from .provider_auth import (
    AUTH_LOGIN_STATUS_POLL_SECONDS,
    AUTH_PROCESS_STOP_TIMEOUT_SECONDS,
    ProviderAuthService,
    ProviderAuthState,
)

_LOGIN_TIMEOUT_SECONDS = 300.0
_LOGIN_EXIT_POLL_SECONDS = 0.1


@dataclass(frozen=True)
class _PathIdentity:
    path: Path
    device: int
    inode: int

    @classmethod
    def capture(cls, path: Path, *, directory: bool) -> _PathIdentity:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
        check_type = stat.S_ISDIR if directory else stat.S_ISREG
        if not check_type(status.st_mode):
            raise ValueError("Invalid Codex sign-in path.")
        return cls(resolved, status.st_dev, status.st_ino)

    def current(self) -> bool:
        try:
            if self.path.resolve(strict=True) != self.path:
                return False
            status = self.path.lstat()
            return (status.st_dev, status.st_ino) == (self.device, self.inode)
        except (OSError, RuntimeError, ValueError):
            return False


@dataclass(frozen=True)
class _Job:
    stop: Event
    retired: Event
    result: Future[ProviderAuthState]
    token: str | None

    def retire(self) -> None:
        self.retired.set()
        self.stop.set()
        self.result.cancel()


class DesktopCodexAuth:
    """Serialize explicit sign-in actions without blocking the WebKit pipe."""

    def __init__(self) -> None:
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-codex-auth")
        self._scope: _PathIdentity | None = None
        self._excluded: set[Path] = set()
        self._job: _Job | None = None
        self._finished_token: str | None = None
        self._status = ProviderAuthState.INDETERMINATE

    def bind(self, root: Path | None, *, excluded: tuple[Path, ...] = ()) -> None:
        """Retire the current attempt when the lobby accepts a different location."""
        self.reset()
        self._scope = None
        self._excluded.update(excluded)
        if root is not None:
            try:
                self._scope = _PathIdentity.capture(root, directory=True)
                self._excluded.add(self._scope.path)
            except (OSError, RuntimeError, ValueError):
                pass

    def reset(self) -> None:
        """Clear the sign-in surface and retire its exact owned action."""
        job, self._job = self._job, None
        if job is not None:
            job.retire()
        self._finished_token = None
        self._status = ProviderAuthState.INDETERMINATE

    def close(self) -> None:
        """Stop any owned authentication child before disposing the lobby."""
        self.bind(None)
        self._worker.shutdown(wait=True, cancel_futures=True)

    def dispatch(self, action: str, token: object = None) -> dict[str, object]:
        """Return only fixed status text and the current opaque attempt token."""
        scope = self._scope
        if scope is None or not scope.current():
            self.reset()
            self._status = ProviderAuthState.UNAVAILABLE
            scope = None
        job = self._job
        if job is not None and job.result.done():
            self._status, self._job = job.result.result(), None
            if job.token is not None:
                self._finished_token = job.token
            job = None

        if action == "auth-cancel":
            if job is not None and job.token is not None and token == job.token:
                job.stop.set()
            elif self._finished_token is None or token != self._finished_token:
                raise ValueError("This Codex sign-in attempt is no longer current.")
        elif scope is not None:
            self._schedule(scope, action, job)
        return self._projection()

    def _schedule(self, scope: _PathIdentity, action: str, job: _Job | None) -> None:
        login = action == "auth-start"
        if action not in ("auth-refresh", "auth-start"):
            return
        if job is not None:
            if not login or job.token is not None:
                return
            job.retire()
        stop, retired = Event(), Event()
        token = uuid.uuid4().hex if login else None
        if login:
            self._finished_token = None
        future = self._worker.submit(_auth_worker, scope, tuple(self._excluded), stop, retired, login=login)
        self._job = _Job(stop, retired, future, token)

    def _projection(self) -> dict[str, object]:
        job = self._job
        if job is not None:
            token = None if job.stop.is_set() else job.token
            if token is not None:
                return {"status": "signing_in", "lines": ["Waiting for Codex sign-in…"], "pending": token}
            return {"status": "checking", "lines": ["Checking Codex authentication…"], "pending": None}
        state = self._status.value
        return {"status": state, "lines": [f"Codex authentication · {state}"], "pending": None}


def _directory_key(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_dev, status.st_ino


def _find_codex(excluded: tuple[Path, ...]) -> _PathIdentity | None:
    # A checkout may contain a launcher named codex. Compare its physical
    # ancestors too, since APFS may accept a different spelling of a path.
    excluded_ids = set()
    for path in excluded:
        try:
            excluded_ids.add(_directory_key(path))
        except OSError:
            continue

    def in_workspace(path: Path) -> bool:
        return any(path.is_relative_to(root) for root in excluded) or any(
            _directory_key(ancestor) in excluded_ids for ancestor in (path, *path.parents)
        )

    for entry in os.get_exec_path():
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        try:
            if in_workspace(directory.resolve(strict=True)):
                continue
            candidate = shutil.which("codex", path=entry)
            if candidate is not None:
                executable = _PathIdentity.capture(Path(candidate), directory=False)
                if not in_workspace(executable.path):
                    return executable
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _auth_worker(
    scope: _PathIdentity, excluded: tuple[Path, ...], stop: Event, retired: Event, *, login: bool,
) -> ProviderAuthState:
    try:
        if stop.is_set() or not scope.current():
            return ProviderAuthState.INDETERMINATE
        executable = _find_codex(excluded)
        if executable is None:
            return ProviderAuthState.UNAVAILABLE
        service = ProviderAuthService(scope.path, codex_executable=str(executable.path))
        state = _probe(service, scope, executable)
        if not login or stop.is_set() or state is not ProviderAuthState.UNAUTHENTICATED:
            return state
        if not scope.current() or not executable.current():
            return ProviderAuthState.INDETERMINATE

        process = subprocess.Popen(
            (str(executable.path), "login"), cwd=str(scope.path),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            shell=False, start_new_session=True,
        )
        try:
            _wait_login(process, service, scope, executable, stop)
        finally:
            _stop_login(process)
        if retired.is_set():
            return ProviderAuthState.INDETERMINATE
        return _probe(service, scope, executable)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return ProviderAuthState.INDETERMINATE


def _probe(
    service: ProviderAuthService, scope: _PathIdentity, executable: _PathIdentity,
) -> ProviderAuthState:
    if not scope.current() or not executable.current():
        return ProviderAuthState.INDETERMINATE
    return service.probe("codex").state


def _wait_login(
    process: subprocess.Popen[bytes], service: ProviderAuthService,
    scope: _PathIdentity, executable: _PathIdentity, stop: Event,
) -> None:
    deadline = monotonic() + _LOGIN_TIMEOUT_SECONDS
    next_probe = monotonic() + AUTH_LOGIN_STATUS_POLL_SECONDS
    while not stop.wait(_LOGIN_EXIT_POLL_SECONDS):
        now = monotonic()
        if process.poll() is not None or now >= deadline:
            return
        if now >= next_probe:
            state = _probe(service, scope, executable)
            if state is ProviderAuthState.AUTHENTICATED or not scope.current() or not executable.current():
                return
            next_probe = monotonic() + AUTH_LOGIN_STATUS_POLL_SECONDS


def _stop_login(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=AUTH_PROCESS_STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=AUTH_PROCESS_STOP_TIMEOUT_SECONDS)
