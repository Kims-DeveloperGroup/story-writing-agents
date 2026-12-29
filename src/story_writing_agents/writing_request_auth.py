"""Keep a pre-submission provider sign-in bound to the current client request."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from subprocess import DEVNULL, TimeoutExpired, run
from threading import Lock
from urllib.parse import urlsplit

_current: ContextVar[RequestAuthentication | None] = ContextVar("request_authentication", default=None)


class RequestAuthentication:
    """Wait for one explicit login decision on the owning request's event loop."""

    def __init__(
        self, *, run_external: Callable[[Callable[[], Awaitable[None]]], Awaitable[None]] | None = None,
    ) -> None:
        self._guard = Lock()
        self._provider: str | None = None
        self._status: str | None = None
        self._decision: asyncio.Future[None] | None = None
        self._code: asyncio.Future[str] | None = None
        self._cancelled = False
        self._run_external = run_external

    @contextmanager
    def observe(self) -> Iterator[None]:
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)

    def snapshot(self) -> dict[str, str] | None:
        with self._guard:
            if self._provider is None or self._status is None:
                return None
            return {"provider": self._provider, "status": self._status}

    @property
    def status(self) -> str | None:
        with self._guard:
            return self._status

    @property
    def provider(self) -> str | None:
        with self._guard:
            return self._provider

    @property
    def cancelled(self) -> bool:
        with self._guard:
            return self._cancelled

    def cancel(self) -> None:
        """Revoke this request before its worker observes asynchronous cancellation."""
        with self._guard:
            self._cancelled = True

    def begin(self) -> bool:
        with self._guard:
            decision = self._decision
            if self._cancelled or decision is None or self._status != "required":
                return False
            self._status = "signing_in"
            decision.get_loop().call_soon_threadsafe(_confirm, decision)
            return True

    async def wait_for_code(self) -> str:
        with self._guard:
            if self._cancelled:
                raise asyncio.CancelledError
            if self._status != "signing_in" or self._code is not None:
                raise RuntimeError("The authorization request cannot accept a login code.")
            decision = asyncio.get_running_loop().create_future()
            self._code = decision
            self._status = "code_required"
        try:
            return await decision
        finally:
            with self._guard:
                self._code = None

    def provide_code(self, code: str) -> bool:
        with self._guard:
            decision = self._code
            if self._cancelled or self._status != "code_required" or decision is None:
                return False
            self._status = "signing_in"
            decision.get_loop().call_soon_threadsafe(_complete_code, decision, code)
            return True

    async def request(self, provider: str, start: Callable[[], Awaitable[None]]) -> bool:
        with self._guard:
            if self._cancelled:
                raise asyncio.CancelledError
            if self._status is not None:
                return False
            decision = asyncio.get_running_loop().create_future()
            self._decision = decision
            self._provider = provider
            self._status = "required"
        try:
            await decision
            if self.cancelled:
                raise asyncio.CancelledError
            await start()
            with self._guard:
                if self._cancelled:
                    raise asyncio.CancelledError
                self._status = "authenticated"
        except BaseException:
            with self._guard:
                self._status = "stopped"
            raise
        finally:
            with self._guard:
                self._decision = None
        return True


def _confirm(decision: asyncio.Future[None]) -> None:
    if not decision.done():
        decision.set_result(None)


async def request_browser_authentication(
    provider: str, start: Callable[[], Awaitable[None]],
) -> bool:
    """Run sign-in only under a client that can collect an explicit author action."""
    request = _current.get()
    return False if request is None else await request.request(provider, start)


def request_authentication_cancelled() -> bool:
    """Report the owning request's synchronous cancellation marker."""
    request = _current.get()
    return request is not None and request.cancelled


async def run_request_authentication_work(start: Callable[[], Awaitable[None]]) -> None:
    """Use the owning request's nonblocking login worker when one is supplied."""
    request = _current.get()
    if request is not None and request._run_external is not None:
        await request._run_external(start)
    else:
        await start()


def _complete_code(decision: asyncio.Future[str], code: str) -> None:
    if not decision.done():
        decision.set_result(code)


async def request_browser_code() -> str:
    request = _current.get()
    if request is None:
        raise RuntimeError("The current client cannot accept a Google login code.")
    return await request.wait_for_code()


def open_login_browser(url: str) -> None:
    """Open the provider-validated OAuth page outside the model process."""
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username or target.password:
        raise ValueError("Invalid provider login URL.")
    try:
        result = run(
            ("/usr/bin/open", url), stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=10, check=False,
        )
    except TimeoutExpired:
        raise OSError("Could not open the provider sign-in page.") from None
    if result.returncode:
        raise OSError("Could not open the provider sign-in page.")
