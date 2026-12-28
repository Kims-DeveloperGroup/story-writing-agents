"""Keep a pre-submission provider sign-in bound to the current client request."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from subprocess import DEVNULL, run
from threading import Lock
from urllib.parse import urlsplit

_current: ContextVar[RequestAuthentication | None] = ContextVar("request_authentication", default=None)


class RequestAuthentication:
    """Wait for one explicit login decision on the owning request's event loop."""

    def __init__(self) -> None:
        self._guard = Lock()
        self._provider: str | None = None
        self._status: str | None = None
        self._decision: asyncio.Future[None] | None = None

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

    def begin(self) -> bool:
        with self._guard:
            decision = self._decision
            if decision is None or self._status != "required":
                return False
            self._status = "signing_in"
            decision.get_loop().call_soon_threadsafe(_confirm, decision)
            return True

    async def request(self, provider: str, start: Callable[[], Awaitable[None]]) -> bool:
        with self._guard:
            if self._status is not None:
                return False
            decision = asyncio.get_running_loop().create_future()
            self._decision = decision
            self._provider = provider
            self._status = "required"
        try:
            await decision
            await start()
        except BaseException:
            with self._guard:
                self._status = "stopped"
            raise
        finally:
            with self._guard:
                self._decision = None
        with self._guard:
            self._status = "authenticated"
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


def open_login_browser(url: str) -> None:
    """Open a provider-validated HTTPS login URL outside the model process."""
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username or target.password:
        raise ValueError("Invalid provider login URL.")
    result = run(
        ("/usr/bin/open", url), stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=10, check=False,
    )
    if result.returncode:
        raise OSError("Could not open the provider sign-in page.")
