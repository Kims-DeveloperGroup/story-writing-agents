"""Run the native Google browser OAuth callback outside model requests."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..provider_process import stop_process
from ._antigravity_acp_launch import AntigravityLoginFileMissing, prepare_browser_login


_LOGIN_TIMEOUT_SECONDS = 300.0
_LINE_LIMIT = 8 * 1024
_STREAM_LIMIT = 32 * 1024
_URL = re.compile(r"https://[^\s\x00-\x1f<>]+")


class AntigravityBrowserLoginError(RuntimeError):
    """A safe, user-facing failure of the AGY browser login."""

    def __init__(self, message: str, *, code: str = "native_exit") -> None:
        super().__init__(message)
        self.code = code


def _native_failure(line: bytes) -> tuple[str, str] | None:
    message = line.lower()
    if b"access_denied" in message or b"user denied" in message:
        return "google_denied", "Google declined or canceled the AGY authorization."
    if b"invalid_grant" in message or b"failed to exchange" in message:
        return "token_exchange", "AGY could not exchange the Google authorization for a credential."
    if (b"failed to save" in message or b"savetoken" in message
            or b"failed to persist" in message):
        return "credential_write", "AGY could not write the private Google credential."
    if (b"failed to fetchlicenses" in message or b"no eligible" in message
            or b"license selection" in message or b"is not eligible" in message
            or b"access is not available" in message):
        return "account_access", "AGY could not confirm Google account or plan access."
    if b"state mismatch" in message or b"invalid state" in message or b"missing authorization code" in message:
        return "invalid_callback", "AGY did not receive a valid Google browser callback."
    if b"x509:" in message or b"dial tcp" in message or b"tls handshake" in message:
        return "network", "AGY could not reach Google during authorization."
    if b"operation not permitted" in message or b"permission denied" in message:
        return "restricted_operation", "AGY could not complete an operation within the login boundary."
    if b"interactive" in message or b"eof" in message or b"enter your" in message:
        return "additional_interaction", "AGY could not complete the browser flow without additional input."
    return None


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
    failure = None
    while line := await process.stdout.readline():
        received += len(line)
        if len(line) > _LINE_LIMIT or received > _STREAM_LIMIT:
            raise AntigravityBrowserLoginError("AGY login returned unexpected output.", code="unexpected_output")
        if not opened and (url := _google_browser_url(line)) is not None:
            try:
                open_browser(url)
            except (OSError, ValueError):
                raise AntigravityBrowserLoginError("Story could not open Google login.", code="browser_open") from None
            opened = True
        elif diagnostic := _native_failure(line):
            failure = diagnostic
    status = await process.wait()
    if status == 0 and opened:
        return
    if failure is not None:
        code, message = failure
        raise AntigravityBrowserLoginError(message, code=code)
    if not opened:
        raise AntigravityBrowserLoginError("AGY did not open its Google authorization page.", code="no_browser_url")
    raise AntigravityBrowserLoginError(f"AGY exited after opening Google login (status {status}).")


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
        raise AntigravityBrowserLoginError("AGY Google login timed out.", code="timeout") from None
    except AntigravityLoginFileMissing:
        raise AntigravityBrowserLoginError("AGY finished without issuing a private Google credential.", code="missing_credential") from None
    except (OSError, ValueError):
        raise AntigravityBrowserLoginError("AGY Google login could not start or save its credentials.", code="local_storage") from None
