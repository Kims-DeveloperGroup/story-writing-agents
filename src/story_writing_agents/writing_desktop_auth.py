"""Own provider-specific sign-in lifecycles for one Story settings surface."""

from __future__ import annotations

import asyncio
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

from .advisory_provider import AdvisoryProviderAuthenticationRequired, BrowserAuthenticationProvider
from .advisory_provider_selection import resolve_advisory_provider
from .writing_codex_path import (
    LocalPathIdentity, find_antigravity_executable as _find_antigravity, find_codex_executable as _find_codex,
)
from .writing_request_auth import (
    RequestAuthentication, open_login_browser, request_browser_authentication, request_browser_code,
)

_LOGIN_TIMEOUT_SECONDS = 300.0
_LOGIN_EXIT_POLL_SECONDS = 0.1
_AGY_STATUS_TIMEOUT_SECONDS = 8.0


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
        self._scope: LocalPathIdentity | None = None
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
                self._scope = LocalPathIdentity.capture(root, directory=True)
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

    @property
    def attempt(self) -> str | None:
        """Identify the most recent login across both client entry points."""
        if self._job is not None and self._job.token is not None:
            return self._job.token
        return self._finished_token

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
                raise ValueError("이 Codex 로그인 시도는 더 이상 유효하지 않습니다.")
        elif scope is not None:
            self._schedule(scope, action, job)
        return self._projection()

    def _schedule(self, scope: LocalPathIdentity, action: str, job: _Job | None) -> None:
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
                return {"status": "signing_in", "lines": ["Codex 로그인 대기 중…"], "pending": token}
            return {"status": "checking", "lines": ["Codex 인증 확인 중…"], "pending": None}
        state = self._status.value
        labels = {
            ProviderAuthState.AUTHENTICATED: "인증됨",
            ProviderAuthState.UNAUTHENTICATED: "로그인 필요",
            ProviderAuthState.UNAVAILABLE: "사용 불가",
            ProviderAuthState.INDETERMINATE: "상태 알 수 없음",
        }
        return {"status": state, "lines": [f"Codex 인증 · {labels[self._status]}"], "pending": None}


def _auth_worker(
    scope: LocalPathIdentity, excluded: tuple[Path, ...], stop: Event, retired: Event, *, login: bool,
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
    service: ProviderAuthService, scope: LocalPathIdentity, executable: LocalPathIdentity,
) -> ProviderAuthState:
    if not scope.current() or not executable.current():
        return ProviderAuthState.INDETERMINATE
    return service.probe("codex").state


def _wait_login(
    process: subprocess.Popen[bytes], service: ProviderAuthService,
    scope: LocalPathIdentity, executable: LocalPathIdentity, stop: Event,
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


@dataclass(frozen=True)
class _AntigravityJob:
    stop: Event
    retired: Event
    submitted_code: Event
    result: Future[tuple[str, LocalPathIdentity | None, str | None]]
    token: str | None
    authentication: RequestAuthentication | None

    def retire(self) -> None:
        self.retired.set()
        self.stop.set()
        self.result.cancel()


class DesktopAntigravityAuth:
    """Own one workspace-bound, explicitly started AGY login or status check."""

    def __init__(self) -> None:
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-agy-auth")
        self._scope: LocalPathIdentity | None = None
        self._excluded: set[Path] = set()
        self._job: _AntigravityJob | None = None
        self._finished_token: str | None = None
        self._status = "indeterminate"
        self._executable: LocalPathIdentity | None = None
        self._authorization_generation: str | None = None

    def bind(self, root: Path | None, *, excluded: tuple[Path, ...] = ()) -> None:
        self.reset()
        self._scope = None
        self._excluded.update(excluded)
        if root is not None:
            try:
                self._scope = LocalPathIdentity.capture(root, directory=True)
                self._excluded.add(self._scope.path)
            except (OSError, RuntimeError, ValueError):
                pass

    def reset(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            job.retire()
        self._finished_token = None
        self._status = "indeterminate"
        self._executable = None
        self._authorization_generation = None

    def close(self) -> None:
        self.bind(None)
        self._worker.shutdown(wait=True, cancel_futures=True)

    def dispatch(self, action: str, token: object = None, code: object = None) -> dict[str, object]:
        scope = self._scope
        if scope is None or not scope.current():
            self.reset()
            self._status = "unavailable"
            scope = None
        job = self._job
        if job is not None and job.result.done():
            try:
                self._status, self._executable, self._authorization_generation = job.result.result()
            except Exception:
                self._status = "indeterminate"
                self._executable = None
                self._authorization_generation = None
            if job.token is not None and job.stop.is_set():
                self._status = "indeterminate" if job.submitted_code.is_set() else "cancelled"
                self._executable = None
                self._authorization_generation = None
            self._job = None
            self._finished_token = job.token
            job = None
        if job is None and self._status == "authenticated" and (
            scope is None or self._executable is None or self._authorization_generation is None
            or not self._executable.current() or _find_antigravity(tuple(self._excluded)) != self._executable
            or _antigravity_generation() != self._authorization_generation
        ):
            self._status = "indeterminate"
            self._executable = None
            self._authorization_generation = None

        if action == "auth-cancel":
            if job is not None and job.token is not None and token == job.token:
                job.stop.set()
            elif self._finished_token is None or token != self._finished_token:
                raise ValueError("이 AGY 로그인 시도는 더 이상 유효하지 않습니다.")
        elif action == "auth-code":
            if (job is None or job.token is None or token != job.token or job.stop.is_set()
                    or job.authentication is None or job.authentication.status != "code_required"):
                raise ValueError("이 AGY 로그인 시도는 인증 코드를 받을 수 없습니다.")
            if type(code) is not str:
                raise ValueError("Google 인증 코드를 확인하세요.")
            code = code.strip()
            if not 1 <= len(code) <= 4096 or any(not "!" <= character <= "~" for character in code):
                raise ValueError("Google 인증 코드를 확인하세요.")
            job.submitted_code.set()
            try:
                accepted = job.authentication.provide_code(code)
            except RuntimeError:
                raise ValueError("이 AGY 로그인 시도는 인증 코드를 받을 수 없습니다.") from None
            if not accepted:
                job.submitted_code.clear()
                raise ValueError("이 AGY 로그인 시도는 인증 코드를 받을 수 없습니다.")
        elif action in ("auth-start", "auth-refresh") and scope is not None:
            login = action == "auth-start"
            if job is None or login and job.token is None:
                if job is not None:
                    job.retire()
                stop, retired, submitted = Event(), Event(), Event()
                authentication = RequestAuthentication() if login else None
                attempt = uuid.uuid4().hex if login else None
                self._finished_token = None
                future = self._worker.submit(
                    _antigravity_worker, scope, tuple(self._excluded), stop, retired, submitted, authentication,
                )
                self._job = _AntigravityJob(stop, retired, submitted, future, attempt, authentication)
        elif action not in ("auth", "auth-start", "auth-refresh"):
            raise ValueError("알 수 없는 AGY 인증 작업입니다.")
        return self._projection()

    def _projection(self) -> dict[str, object]:
        job = self._job
        if job is not None:
            if job.token is None:
                status, line = "checking", "AGY 인증 확인 중…"
            elif job.stop.is_set():
                status, line = "cancelling", "AGY 로그인을 중단하고 있습니다."
            elif job.authentication is not None and job.authentication.status == "code_required":
                status, line = "code_required", "Google 인증 코드를 입력하세요."
            else:
                status, line = "signing_in", "Google 로그인 대기 중…"
            return {"status": status, "lines": [line], "pending": job.token, "attempt": job.token}
        labels = {
            "authenticated": "인증됨", "unauthenticated": "로그인 필요", "unavailable": "사용 불가",
            "indeterminate": "상태 알 수 없음", "failed": "로그인 실패", "cancelled": "로그인 취소됨",
        }
        return {"status": self._status, "lines": [f"AGY 인증 · {labels[self._status]}"],
                "pending": None, "attempt": self._finished_token}


def _antigravity_worker(
    scope: LocalPathIdentity, excluded: tuple[Path, ...], stop: Event, retired: Event, submitted_code: Event,
    authentication: RequestAuthentication | None,
) -> tuple[str, LocalPathIdentity | None, str | None]:
    async def work() -> tuple[str, LocalPathIdentity | None, str | None]:
        executable = _find_antigravity(excluded) if scope.current() else None
        if executable is None:
            return ("unavailable" if scope.current() else "indeterminate"), None, None

        def current_identity() -> bool:
            return not stop.is_set() and not retired.is_set() and scope.current() and executable.current()

        def current() -> bool:
            return current_identity() and _find_antigravity(excluded) == executable

        async def run() -> tuple[str, LocalPathIdentity | None, str | None]:
            if not current():
                return ("cancelled" if authentication is not None else "indeterminate"), None, None
            if authentication is not None:
                provider = resolve_advisory_provider("antigravity")
                if not isinstance(provider, BrowserAuthenticationProvider):
                    return "unavailable", None, None

                def open_current_browser(url: str) -> None:
                    if not current():
                        raise OSError("AGY login scope changed.")
                    open_login_browser(url)

                with authentication.observe():
                    asyncio.get_running_loop().call_soon(authentication.begin)
                    signed_in = await request_browser_authentication(
                        "antigravity", lambda: provider.browser_login(
                            executable.path, open_browser=open_current_browser, request_code=request_browser_code,
                        ),
                    )
                if not signed_in or not current():
                    return "indeterminate", None, None
            result, generation = await _antigravity_status(scope, executable)
            return (result, executable, generation) if current() else ("indeterminate", None, None)

        task = asyncio.create_task(run())

        async def cancel_when_retired() -> None:
            while not task.done():
                if not current_identity():
                    task.cancel()
                    return
                await asyncio.sleep(0.05)

        monitor = asyncio.create_task(cancel_when_retired())
        try:
            return await task
        except asyncio.CancelledError:
            status = ("cancelled" if authentication is not None and stop.is_set()
                      and not submitted_code.is_set() else "indeterminate")
            return status, None, None
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)

    try:
        return asyncio.run(work())
    except (OSError, RuntimeError, ValueError):
        return ("failed" if authentication is not None else "indeterminate"), None, None


async def _antigravity_status(
    scope: LocalPathIdentity, executable: LocalPathIdentity,
) -> tuple[str, str | None]:
    """Observe an authenticated ACP session without a model prompt or source reads."""
    from .advisory_native_read.antigravity_capabilities import observe_antigravity_capabilities

    try:
        observation = await observe_antigravity_capabilities(
            executable.path, selected_model=None, timeout_seconds=_AGY_STATUS_TIMEOUT_SECONDS,
        )
    except AdvisoryProviderAuthenticationRequired:
        return ("unauthenticated" if scope.current() and executable.current() else "indeterminate"), None
    except (OSError, RuntimeError, ValueError, TimeoutError):
        return "indeterminate", None
    if not scope.current() or not executable.current():
        return "indeterminate", None
    return "authenticated", observation.authorization_generation


def _antigravity_generation() -> str | None:
    from .advisory_native_read.antigravity_capabilities import current_antigravity_authorization_generation

    return current_antigravity_authorization_generation()
