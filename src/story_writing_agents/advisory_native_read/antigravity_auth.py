"""Run the native Google browser OAuth callback outside model requests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from ..provider_process import stop_process
from ._antigravity_acp_launch import AntigravityLoginFileMissing, prepare_browser_login


_LOGIN_TIMEOUT_SECONDS = 300.0
_LINE_LIMIT = 32 * 1024
_EVENT_LIMIT = 16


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


async def _request(
    process: asyncio.subprocess.Process, request_id: int, method: str, params: dict[str, object],
) -> dict[str, object]:
    assert process.stdin is not None and process.stdout is not None
    encoded = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    process.stdin.write(encoded.encode("utf-8") + b"\n")
    await process.stdin.drain()
    for _ in range(_EVENT_LIMIT):
        line = await process.stdout.readline()
        if not line or len(line) > _LINE_LIMIT:
            break
        reply = json.loads(line)
        if type(reply) is not dict or reply.get("jsonrpc") != "2.0":
            break
        if reply.get("method") == "auth/status_update" and "id" not in reply:
            continue
        if type(reply.get("id")) is not int or reply["id"] != request_id:
            break
        if type(reply.get("error")) is dict and "result" not in reply:
            message = reply["error"].get("message")
            diagnostic = _native_failure(message.encode("utf-8")) if type(message) is str else None
            code, reason = diagnostic or ("native_rejection", "AGY rejected the Google authorization request.")
            raise AntigravityBrowserLoginError(reason, code=code)
        if type(reply.get("result")) is dict and "error" not in reply:
            return reply["result"]
        break
    raise AntigravityBrowserLoginError("AGY returned an invalid browser authorization response.", code="unexpected_output")


async def _authenticate(process: asyncio.subprocess.Process) -> None:
    ready = await _request(process, 1, "initialize", {
        "protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "Story", "version": "1"},
    })
    methods = ready.get("authMethods")
    if ready.get("protocolVersion") != 1 or type(methods) is not list or not any(
        type(method) is dict and method.get("id") == "oauth-personal" and method.get("type", "agent") == "agent"
        for method in methods
    ):
        raise AntigravityBrowserLoginError("AGY does not offer Google browser authorization.", code="no_browser_url")
    await _request(process, 2, "authenticate", {"methodId": "oauth-personal"})
    assert process.stdin is not None
    process.stdin.close()
    status = await process.wait()
    if status != 0:
        raise AntigravityBrowserLoginError(f"AGY exited after Google authorization (status {status}).")


async def run_antigravity_browser_login(executable: Path) -> None:
    """Let the native ACP login-only child open Google and publish its successful credential."""
    try:
        with prepare_browser_login(executable) as login:
            launch = login.process
            async with asyncio.timeout(_LOGIN_TIMEOUT_SECONDS):
                process = await asyncio.create_subprocess_exec(
                    *launch.command, cwd=launch.cwd, env=launch.environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=_LINE_LIMIT, umask=0o077,
                )
                try:
                    await _authenticate(process)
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
