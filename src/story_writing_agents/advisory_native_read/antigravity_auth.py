"""Complete native AGY Google OAuth without giving the provider a browser executable."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..provider_process import stop_process
from ._antigravity_acp_launch import AntigravityLoginFileMissing, prepare_requested_browser_login


_LOGIN_TIMEOUT_SECONDS = 300.0
_LINE_LIMIT = 32 * 1024
_STREAM_LIMIT = 64 * 1024
_URL = re.compile(r"https://[^\s\x00-\x1f<>]+")
_CODE = re.compile(r"[\x21-\x7e]{1,4096}")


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
        if (callback.scheme == "https" and callback.netloc == "antigravity.google"
                and callback.path == "/oauth-callback" and not callback.query and not callback.fragment):
            return url
    return None


async def _authenticate(
    process: asyncio.subprocess.Process,
    open_browser: Callable[[str], None],
    request_code: Callable[[], Awaitable[str]],
) -> None:
    assert process.stdin is not None and process.stdout is not None
    submitted = False
    received = 0
    failure = None
    while line := await process.stdout.readline():
        received += len(line)
        if len(line) > _LINE_LIMIT or received > _STREAM_LIMIT:
            raise AntigravityBrowserLoginError("AGY login returned unexpected output.", code="unexpected_output")
        if not submitted and (url := _google_browser_url(line)) is not None:
            try:
                open_browser(url)
            except (OSError, ValueError):
                raise AntigravityBrowserLoginError("Story could not open Google login.", code="browser_open") from None
            code = await request_code()
            if type(code) is not str or _CODE.fullmatch(code.strip()) is None:
                raise AntigravityBrowserLoginError("Enter the one-time Google authorization code.", code="invalid_code")
            process.stdin.write(code.strip().encode("ascii") + b"\n")
            del code
            await process.stdin.drain()
            process.stdin.close()
            submitted = True
        elif diagnostic := _native_failure(line):
            failure = diagnostic
    status = await process.wait()
    if status == 0 and submitted:
        return
    if failure is not None:
        code, message = failure
        raise AntigravityBrowserLoginError(message, code=code)
    if not submitted:
        raise AntigravityBrowserLoginError("AGY did not present its Google authorization page.", code="no_browser_url")
    raise AntigravityBrowserLoginError(f"AGY exited after Google authorization (status {status}).")


async def run_antigravity_browser_login(
    executable: Path, *, open_browser: Callable[[str], None], request_code: Callable[[], Awaitable[str]],
) -> None:
    """Resume after the native login command accepts the one-time Google code."""
    try:
        async with prepare_requested_browser_login(executable) as login:
            launch = login.process
            async with asyncio.timeout(_LOGIN_TIMEOUT_SECONDS):
                process = await asyncio.create_subprocess_exec(
                    *launch.command, cwd=launch.cwd, env=launch.environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, limit=_LINE_LIMIT, umask=0o077,
                )
                try:
                    await _authenticate(process, open_browser, request_code)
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
