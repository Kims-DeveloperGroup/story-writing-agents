"""Run the native Google browser OAuth callback outside model requests."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..provider_process import stop_process
from ._antigravity_acp_launch import prepare_browser_login


_LOGIN_TIMEOUT_SECONDS = 300.0
_LINE_LIMIT = 8 * 1024
_STREAM_LIMIT = 32 * 1024
_URL = re.compile(r"https://[^\s\x00-\x1f<>]+")


class AntigravityBrowserLoginError(RuntimeError):
    """A safe, user-facing failure of the AGY browser login."""


def _google_browser_url(line: bytes) -> str | None:
    for match in _URL.finditer(line.decode("utf-8", errors="replace")):
        url = match[0]
        parsed = urlsplit(url)
        if (parsed.netloc != "accounts.google.com" or parsed.fragment
                or parsed.path not in ("/o/oauth2/auth", "/o/oauth2/v2/auth")):
            continue
        values = parse_qs(parsed.query, strict_parsing=True, max_num_fields=32)
        if any(len(values.get(key, ())) != 1 for key in ("redirect_uri", "state", "code_challenge")):
            continue
        callback = urlsplit(values["redirect_uri"][0])
        if (callback.scheme == "http" and callback.hostname in ("localhost", "127.0.0.1")
                and callback.username is None and callback.password is None
                and callback.port is not None and callback.port >= 1024
                and callback.path == "/auth/callback" and not callback.query and not callback.fragment):
            return url
    return None


async def _read_login(process: asyncio.subprocess.Process, open_browser: Callable[[str], None]) -> None:
    assert process.stdout is not None
    opened = False
    received = 0
    while line := await process.stdout.readline():
        received += len(line)
        if len(line) > _LINE_LIMIT or received > _STREAM_LIMIT:
            raise AntigravityBrowserLoginError("AGY login returned unexpected output.")
        if not opened and (url := _google_browser_url(line)) is not None:
            open_browser(url)
            opened = True
    if await process.wait() != 0 or not opened:
        raise AntigravityBrowserLoginError("AGY Google login did not complete.")


async def run_antigravity_browser_login(
    executable: Path, *, open_browser: Callable[[str], None],
) -> None:
    """Open the native Google URL and accept only a successful native callback."""
    try:
        with prepare_browser_login(executable) as login:
            launch = login.process
            async with asyncio.timeout(_LOGIN_TIMEOUT_SECONDS):
                process = await asyncio.create_subprocess_exec(
                    *launch.command, cwd=launch.cwd, env=launch.environment,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, limit=_LINE_LIMIT, umask=0o077,
                )
                try:
                    await _read_login(process, open_browser)
                    login.publish()
                finally:
                    if process.returncode is None:
                        await stop_process(process)
    except TimeoutError:
        raise AntigravityBrowserLoginError("AGY Google login timed out.") from None
    except (OSError, ValueError):
        raise AntigravityBrowserLoginError("AGY Google login could not start or save its credentials.") from None
