"""Keep the AGY OAuth client and its approved read-only ACP workspace isolated."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


_SANDBOX = Path("/usr/bin/sandbox-exec")
_KEYCHAIN_CLIENT = Path("/usr/bin/security")
_SYSTEM_CERTS = Path("/private/etc/ssl/cert.pem")
_AGENT = "story-approved-line-review"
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
Use the file read tool only on the exact approved snapshot paths in the request.
Each snapshot contains a single STORY-READ-V1 record. Answer in the requested JSON shape.
"""


@dataclass(frozen=True, slots=True)
class _AcpLaunch:
    cwd: Path
    command: tuple[str, ...]
    environment: dict[str, str]


def _filter(kind: str, path: str | Path) -> str:
    return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"


def _profile(root: Path, cwd: Path, home: Path, executable: Path) -> str:
    keychains = home / "Library" / "Keychains"
    # AGY uses the system Keychain client for cached login and the system CA
    # bundle for TLS. The agent has no command tool or access to another home.
    system_reads = (
        "/System/Library", "/usr/lib", "/private/var/db/dyld",
        "/private/var/db/timezone",
    )
    system_files = (
        "/", "/Users", "/private", "/private/tmp", "/var", "/usr", "/bin",
        "/dev/null", "/dev/random", "/dev/urandom", "/etc/localtime",
        "/private/etc/passwd", "/private/etc/group", "/private/etc/shells", "/private/etc/hosts",
        _SYSTEM_CERTS, _SYSTEM_CERTS.resolve(strict=True), "/Library/Keychains/System.keychain",
        home, home / "Library", keychains, keychains / "login.keychain-db",
        executable, _KEYCHAIN_CLIENT,
    )
    reads = " ".join([
        *(_filter("subpath", path) for path in (root, *system_reads)),
        *(_filter("literal", path) for path in system_files),
    ])
    executable_filters = " ".join(_filter("literal", path) for path in (executable, _KEYCHAIN_CLIENT))
    return (
        f"(version 1)(allow default)(deny file-read* (require-not (require-any {reads})))"
        f"(deny file-write* (require-not {_filter('subpath', root)}))"
        f"(deny file-write* {_filter('subpath', cwd)})"
        f"(deny process-exec (require-not (require-any {executable_filters})))"
    )


@contextmanager
def prepare_acp_launch(executable: Path) -> Iterator[_AcpLaunch]:
    """Prepare a private workspace without granting the agent a command tool."""
    if sys.platform != "darwin" or not os.access(_SANDBOX, os.X_OK) or not _SYSTEM_CERTS.is_file():
        raise OSError("macOS provider isolation is unavailable")
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise OSError("the installed Antigravity executable is unavailable")
    import pwd

    executable = executable.resolve(strict=True)
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    with TemporaryDirectory(prefix="story-agy-acp-", dir="/private/tmp") as folder:
        root = Path(folder)
        for name in ("work", "state", "config", "cache", "data", "temp"):
            (root / name).mkdir(mode=0o700)
        cwd, state = root / "work", root / "state"
        agents = cwd / ".agents" / "agents"
        agents.mkdir(mode=0o700, parents=True)
        (agents / f"{_AGENT}.md").write_text(_AGENT_DEFINITION, encoding="utf-8")
        settings = state / "antigravity-cli"
        settings.mkdir(mode=0o700)
        (settings / "settings.json").write_text(json.dumps({
            "toolPermission": "strict",
            "allowNonWorkspaceAccess": False,
            "permissions": {"deny": [
                "command(*)", "write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)",
            ]},
        }), encoding="utf-8")
        environment = {
            "HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(root / "temp"), "SSL_CERT_FILE": str(_SYSTEM_CERTS),
            **{f"XDG_{name.upper()}_HOME": str(root / name) for name in ("config", "cache", "data")},
        }
        command = (
            str(_SANDBOX), "-p", _profile(root, cwd, home, executable), str(executable),
            "acp", "--sandbox", "--disable-telemetry", "--include-default-customizations=false",
            "--agent", _AGENT, "--add-dir", str(cwd), "--gemini-dir", str(state),
            "--log-file", str(root / "acp.log"),
        )
        yield _AcpLaunch(cwd=cwd, command=command, environment=environment)
