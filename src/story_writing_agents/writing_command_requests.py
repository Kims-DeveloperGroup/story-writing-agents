"""Keep one file command on its caller's loop while Google login runs off-thread."""

from __future__ import annotations

import asyncio
import re
from asyncio import Runner
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from contextvars import copy_context
from dataclasses import dataclass
from threading import Lock, Thread, get_ident
from typing import Literal
from uuid import uuid4

from .writing_advice_requests import AdviceAuthenticationSnapshot
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_request_auth import RequestAuthentication


@dataclass(frozen=True, slots=True)
class WritingCommandRequestSnapshot:
    """Public request state; the original command and credentials remain private."""

    operation_id: str
    state: Literal["running", "settled", "cancelled", "failed"]
    authentication: AdviceAuthenticationSnapshot | None = None
    outcome: AdvisoryCommandOutcome | None = None
    error: str | None = None


class _LoginWorker:
    """Own the native login loop until its process cleanup has completed."""

    def __init__(self, authentication: RequestAuthentication, start: Callable[[], Awaitable[None]]) -> None:
        self._authentication = authentication
        self._start = start
        self._guard = Lock()
        self._cancelled = False
        self._active: tuple[asyncio.AbstractEventLoop, asyncio.Task[None]] | None = None
        self._result: Future[None] = Future()
        self._thread = Thread(target=self._run, name="story-file-command-login")

    def _run(self) -> None:
        async def execute() -> None:
            task = asyncio.current_task()
            assert task is not None
            with self._guard:
                if self._cancelled:
                    raise asyncio.CancelledError
                self._active = asyncio.get_running_loop(), task
            try:
                with self._authentication.observe():
                    await self._start()
            finally:
                with self._guard:
                    self._active = None

        try:
            asyncio.run(execute())
        except BaseException as error:
            self._result.set_exception(error)
        else:
            self._result.set_result(None)

    def cancel(self) -> None:
        with self._guard:
            self._cancelled = True
            active = self._active
            if active is not None:
                try:
                    active[0].call_soon_threadsafe(active[1].cancel)
                except RuntimeError:
                    pass  # The login loop already closed; its result is still collected.

    async def wait(self) -> None:
        self._thread.start()
        wrapped = asyncio.wrap_future(self._result)
        try:
            await asyncio.shield(wrapped)
        except asyncio.CancelledError:
            self.cancel()
            while not wrapped.done():
                try:
                    await asyncio.shield(wrapped)
                except asyncio.CancelledError:
                    self.cancel()
                except Exception:
                    break
            if wrapped.done() and not wrapped.cancelled():
                try:
                    wrapped.result()
                except BaseException:
                    pass
            raise


@dataclass(slots=True)
class _CommandRequest:
    operation_id: str
    authentication: RequestAuthentication
    task: asyncio.Task[AdvisoryCommandOutcome]
    login: _LoginWorker | None = None
    started: bool = False
    interactive: bool = True


class WritingCommandRequests:
    """Drive one command task only on the Runner's original UI thread."""

    def __init__(self, runner: Runner) -> None:
        self._runner = runner
        self._owner = get_ident()
        self._active: _CommandRequest | None = None

    def _require_owner(self) -> None:
        if get_ident() != self._owner:
            raise RuntimeError("The file command belongs to its presenting thread.")

    def start(self, operation: Callable[[], Awaitable[AdvisoryCommandOutcome]]) -> WritingCommandRequestSnapshot:
        self._require_owner()
        if self._active is not None:
            raise ValueError("현재 파일 요청을 완료하거나 취소하세요.")
        authentication: RequestAuthentication
        request: _CommandRequest

        async def run_external(start: Callable[[], Awaitable[None]]) -> None:
            worker = _LoginWorker(authentication, start)
            request.login = worker
            try:
                if authentication.cancelled:
                    worker.cancel()
                await worker.wait()
            finally:
                request.login = None

        authentication = RequestAuthentication(run_external=run_external)

        async def execute() -> AdvisoryCommandOutcome:
            request.started = True
            if not request.interactive:
                return await operation()
            with authentication.observe():
                return await operation()

        task = self._runner.get_loop().create_task(execute(), context=copy_context())
        request = _CommandRequest(uuid4().hex, authentication, task)
        self._active = request
        return self._snapshot(request)

    def poll(self, operation_id: str) -> WritingCommandRequestSnapshot:
        request = self._get(operation_id)
        if not request.task.done():
            self._runner.run(asyncio.sleep(0), context=copy_context())
        return self._snapshot(request)

    def finish_without_authentication(self, operation_id: str) -> WritingCommandRequestSnapshot:
        """Run the existing command once when the terminal could not present it."""
        request = self._get(operation_id)
        if request.started or request.task.done():
            raise ValueError("이미 시작된 파일 요청에는 로그인 화면이 필요합니다.")
        request.interactive = False

        async def wait() -> None:
            await asyncio.wait((request.task,))

        self._runner.run(wait(), context=copy_context())
        return self._snapshot(request)

    def begin_authentication(self, operation_id: str) -> WritingCommandRequestSnapshot:
        request = self._get(operation_id)
        try:
            started = not request.task.done() and request.authentication.begin()
        except RuntimeError:
            started = False
        if not started:
            raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
        return self._snapshot(request)

    def provide_authentication_code(self, operation_id: str, code: str) -> WritingCommandRequestSnapshot:
        if type(code) is not str or re.fullmatch(r"[A-Za-z0-9_./=+~-]{1,2048}", code) is None:
            raise ValueError("Google에서 발급한 인증 코드를 확인하세요.")
        request = self._get(operation_id)
        try:
            accepted = not request.task.done() and request.authentication.provide_code(code)
        except RuntimeError:
            accepted = False
        if not accepted:
            raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
        return self._snapshot(request)

    def cancel(self, operation_id: str) -> WritingCommandRequestSnapshot:
        request = self._get(operation_id)
        self._cancel(request)
        return self._snapshot(request)

    def release(self, operation_id: str) -> None:
        request = self._get(operation_id)
        if not request.task.done():
            raise ValueError("현재 파일 요청이 아직 종료되지 않았습니다.")
        self._active = None

    def close(self) -> None:
        self._require_owner()
        if self._active is not None:
            self._cancel(self._active)

    @staticmethod
    def _cancel(request: _CommandRequest) -> None:
        if not request.task.done():
            request.authentication.cancel()
            if request.login is not None:
                request.login.cancel()
            request.task.cancel()

    def _get(self, operation_id: str) -> _CommandRequest:
        self._require_owner()
        if self._active is None or self._active.operation_id != operation_id:
            raise ValueError("이 파일 요청은 더 이상 유효하지 않습니다.")
        return self._active

    @staticmethod
    def _snapshot(request: _CommandRequest) -> WritingCommandRequestSnapshot:
        state = request.authentication.snapshot()
        authentication = (AdviceAuthenticationSnapshot(state["provider"], state["status"])
                          if state is not None else None)
        if not request.task.done():
            return WritingCommandRequestSnapshot(request.operation_id, "running", authentication)
        try:
            outcome = request.task.result()
        except asyncio.CancelledError:
            return WritingCommandRequestSnapshot(request.operation_id, "cancelled", authentication)
        except Exception:
            return WritingCommandRequestSnapshot(request.operation_id, "failed", authentication,
                                                 error="파일 요청을 완료하지 못했습니다. 다시 확인하세요.")
        return WritingCommandRequestSnapshot(request.operation_id, "settled", authentication, outcome)
