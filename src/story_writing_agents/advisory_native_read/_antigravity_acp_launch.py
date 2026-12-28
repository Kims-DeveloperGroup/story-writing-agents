"""Prepare isolated, Keychain-free native AGY OAuth and ACP processes."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar

from ._antigravity_acp_credentials import (
    AntigravityCredentialError, AntigravityIntentBusy, CredentialLease,
    catalog_probe_running, credential_lease, request_intent, request_owner,
)


_SANDBOX = Path("/usr/bin/sandbox-exec")
_KEYCHAIN_CLIENT = Path("/usr/bin/security")
_SYSTEM_CERTS = Path("/private/etc/ssl/cert.pem")
_AGENT = "story-approved-line-review"
_CATALOG_PREEMPT_WAIT_SECONDS = 12.0
_CATALOG_POLL_SECONDS = 0.05
_Launch = TypeVar("_Launch")
_AGENT_DEFINITION = """---
name: story-approved-line-review
description: Read approved Story snapshots and review a saved line range.
mainAgent: true
subagent: false
excludeDefaultComponents: true
inheritMcp: false
inheritCustomizations: false
commandExecutionPolicy: off
tools: [view_file]
---
Use the file read tool only on the exact approved snapshot paths and line ranges in the request.
Answer in the requested JSON shape.
"""
_PUBLIC_AGENT_DEFINITION = """---
name: story-approved-line-review
description: Explain the supplied Story workflow warning without tools.
mainAgent: true
subagent: false
excludeDefaultComponents: true
inheritMcp: false
inheritCustomizations: false
commandExecutionPolicy: off
tools: []
---
Explain only the supplied warning. Do not request or use any tools.
Answer in the requested JSON shape.
"""


@dataclass(frozen=True, slots=True)
class _AcpLaunch:
    cwd: Path
    command: tuple[str, ...]
    environment: dict[str, str]


class AntigravityLoginFileMissing(OSError):
    """Native login finished without writing its file-backed credential."""


@dataclass(frozen=True, slots=True)
class BrowserLoginLaunch:
    """Own one empty HOME for the native terminal OAuth process."""

    process: _AcpLaunch
    credentials: CredentialLease
    token_directory: int

    def publish(self) -> None:
        if not self.credentials.publish(self.token_directory):
            raise AntigravityLoginFileMissing("AGY exited without writing a private OAuth token.")


def _filter(kind: str, path: str | Path) -> str:
    return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"


def _profile(root: Path, cwd: Path, home: Path, executable: Path) -> str:
    system_reads = (
        "/System/Library", "/usr/lib", "/private/var/db/dyld",
        "/private/var/db/timezone",
    )
    system_files = (
        *root.parents, "/var", "/usr", "/bin", "/dev/null", "/dev/random", "/dev/urandom",
        "/etc/localtime", "/private/etc/passwd", "/private/etc/group", "/private/etc/shells",
        "/private/etc/hosts", _SYSTEM_CERTS, _SYSTEM_CERTS.resolve(strict=True), executable,
    )
    reads = " ".join([
        *(_filter("subpath", path) for path in (root, *system_reads)),
        *(_filter("literal", path) for path in dict.fromkeys(system_files)),
    ])
    keychains = " ".join(_filter("subpath", path) for path in (
        home / "Library" / "Keychains", "/Library/Keychains", "/System/Library/Keychains",
    ))
    return (
        f"(version 1)(allow default)(deny file-read* (require-not (require-any {reads})))"
        f"(deny file-read* (require-any {keychains}))"
        f"(deny file-write* (require-not {_filter('subpath', root)}))"
        f"(deny file-write* {_filter('subpath', cwd)})"
        f"(deny process-exec (require-not {_filter('literal', executable)}))"
        f"(deny process-exec {_filter('literal', _KEYCHAIN_CLIENT)})"
    )


def _native_executable(executable: Path) -> Path:
    if sys.platform != "darwin" or not os.access(_SANDBOX, os.X_OK) or not _SYSTEM_CERTS.is_file():
        raise OSError("macOS provider isolation is unavailable.")
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise OSError("The installed Antigravity executable is unavailable.")
    return executable.resolve(strict=True)


def _mkdir_private(path: Path) -> None:
    path.mkdir(mode=0o700)


def _launch(root: Path, executable: Path, arguments: tuple[str, ...]) -> _AcpLaunch:
    import pwd

    host_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    cwd, private_home = root / "work", root / "home"
    for name in ("work", "home", "config", "cache", "data", "temp"):
        _mkdir_private(root / name)
    environment = {
        "HOME": str(private_home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "TMPDIR": str(root / "temp"), "SSL_CERT_FILE": str(_SYSTEM_CERTS),
        "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
        **{f"XDG_{name.upper()}_HOME": str(root / name) for name in ("config", "cache", "data")},
    }
    profile = _profile(root, cwd, host_home, executable)
    command = (str(_SANDBOX), "-p", profile, str(executable), *arguments)
    return _AcpLaunch(cwd=cwd, command=command, environment=environment)


def _open_directory(directory: Path) -> int:
    return os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


@contextmanager
def prepare_browser_login(executable: Path) -> Iterator[BrowserLoginLaunch]:
    """Stage browser login in a fresh HOME to preserve any existing file credential."""
    executable = _native_executable(executable)
    with credential_lease() as credentials:
        with TemporaryDirectory(prefix="login-", dir=credentials.directory) as folder:
            root = Path(folder)
            credentials.check_directory()
            gemini = root / "home" / ".gemini"
            launch = _launch(root, executable, (
                "acp", "--sandbox", "--disable-telemetry", "--include-default-customizations=false",
                "--gemini-dir", str(gemini), "--app-data-dir", "antigravity-cli",
                "--log-file", str(root / "auth.log"), "--login",
            ))
            _mkdir_private(gemini)
            token_directory = gemini / "antigravity-cli"
            _mkdir_private(token_directory)
            descriptor = _open_directory(token_directory)
            try:
                yield BrowserLoginLaunch(launch, credentials, descriptor)
            finally:
                os.close(descriptor)


@contextmanager
def prepare_acp_launch(
    executable: Path, *, public_no_tools: bool = False,
    on_authorization_generation: Callable[[str | None], None] | None = None,
) -> Iterator[_AcpLaunch]:
    """Stage the native file token, approved workspace and logs in a disposable home."""
    if type(public_no_tools) is not bool:
        raise TypeError("AGY public no-tool mode must be Boolean")
    executable = _native_executable(executable)
    with credential_lease() as credentials:
        with TemporaryDirectory(prefix="request-", dir=credentials.directory) as folder:
            root = Path(folder)
            credentials.check_directory()
            state = root / "state"
            launch = _launch(root, executable, (
                "acp", "--sandbox", "--disable-telemetry", "--include-default-customizations=false",
                "--agent", _AGENT, "--add-dir", str(root / "work"), "--gemini-dir", str(state),
                "--app-data-dir", "antigravity-cli", "--log-file", str(root / "acp.log"),
            ))
            agents = launch.cwd / ".agents" / "agents"
            _mkdir_private(agents.parent)
            _mkdir_private(agents)
            definition = _PUBLIC_AGENT_DEFINITION if public_no_tools else _AGENT_DEFINITION
            (agents / f"{_AGENT}.md").write_text(definition, encoding="utf-8")
            _mkdir_private(state)
            settings = state / "antigravity-cli"
            _mkdir_private(settings)
            (settings / "settings.json").write_text(json.dumps({
                "toolPermission": "strict",
                "allowNonWorkspaceAccess": False,
                "permissions": {"deny": [
                    "command(*)", "write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)",
                ]},
            }), encoding="utf-8")
            descriptor = _open_directory(settings)
            try:
                initial = credentials.stage(descriptor)
                try:
                    yield launch
                finally:
                    if initial is not None:
                        if credentials.publish(descriptor, initial=initial) and on_authorization_generation is not None:
                            on_authorization_generation(credentials.authorization_generation())
            finally:
                os.close(descriptor)


@asynccontextmanager
async def _requested_launch(factory: Callable[[], AbstractContextManager[_Launch]]) -> AsyncIterator[_Launch]:
    """Give an owned metadata probe time to relinquish the exclusive OAuth lease."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _CATALOG_PREEMPT_WAIT_SECONDS
    with ExitStack() as stack:
        stack.enter_context(request_owner())
        while True:
            try:
                stack.enter_context(request_intent())
                break
            except AntigravityIntentBusy:
                if loop.time() >= deadline:
                    raise
                await asyncio.sleep(_CATALOG_POLL_SECONDS)
        while catalog_probe_running():
            if loop.time() >= deadline:
                raise AntigravityCredentialError("AGY catalog did not release its login lease.") from None
            await asyncio.sleep(_CATALOG_POLL_SECONDS)
        # All wait/retry above is tied to the catalog marker. The exclusive
        # credential lease itself is attempted once, preserving real conflicts.
        launch = stack.enter_context(factory())
        yield launch


@asynccontextmanager
async def prepare_requested_acp_launch(
    executable: Path, *, public_no_tools: bool = False,
) -> AsyncIterator[_AcpLaunch]:
    """Prepare one real ACP request without allowing a metadata probe to block it."""
    if type(public_no_tools) is not bool:
        raise TypeError("AGY public no-tool mode must be Boolean")
    async with _requested_launch(lambda: prepare_acp_launch(
        executable, **({"public_no_tools": True} if public_no_tools else {}),
    )) as launch:
        yield launch


@asynccontextmanager
async def prepare_requested_browser_login(executable: Path) -> AsyncIterator[BrowserLoginLaunch]:
    """Give an explicitly requested native login the same local priority."""
    async with _requested_launch(lambda: prepare_browser_login(executable)) as launch:
        yield launch
