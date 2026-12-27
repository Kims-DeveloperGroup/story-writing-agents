"""Prepare an isolated macOS launch for one AGY advice session."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..advisory_provider import AdvisoryProviderUnavailable
from ..agent_context.accounting import canonical_provider_json


_SANDBOX = "/usr/bin/sandbox-exec"
_MANAGED_HOME = Path(".local/share/story-writing-agents/agy-home")
_AGENT = "story-advice-finish-only"
_TOOL_PERMISSIONS = {
    "toolPermission": "strict",
    "permissions": {"deny": [
        "read_file(*)", "write_file(*)", "command(*)", "mcp(*)",
        "read_url(*)", "execute_url(*)", "download_url(*)",
    ]},
}
_AGENT_DEFINITION = """---
name: story-advice-finish-only
description: Respond to a source-free Story advice request.
mainAgent: true
subagent: false
excludeDefaultComponents: true
inheritMcp: false
inheritCustomizations: false
commandExecutionPolicy: off
tools: [finish]
---
Answer only from the submitted request. Finish with the specified output schema.
"""


@dataclass(frozen=True, slots=True)
class _Session:
    state_root: Path
    native_state: Path
    cwd: Path
    agent: str
    command: tuple[str, ...]
    environment: dict[str, str]


def _filter(kind: str, path: str | Path) -> str:
    return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"


def _profile(root: Path, home: Path, executable: Path) -> str:
    system = ("/System/Library", "/usr/lib", "/private/var/db/dyld", "/private/var/db/timezone")
    device = ("/", "/dev/null", "/dev/random", "/dev/urandom", "/etc/localtime")
    readable = " ".join([
        *(_filter("subpath", path) for path in (*system, root, home)),
        *(_filter("literal", path) for path in (*device, executable)),
    ])
    return (
        f"(version 1)(allow default)(deny file-read* (require-not (require-any {readable})))"
        f"(deny file-write* (require-not {_filter('subpath', root)}))"
        f"(deny process-exec (require-not {_filter('literal', executable)}))"
    )


def _private_home() -> Path:
    home = Path.home() / _MANAGED_HOME
    try:
        info = home.lstat()
        if (home.resolve(strict=True) != home or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise AdvisoryProviderUnavailable(
            "AGY advice needs a private Story home. Create ~/.local/share/story-writing-agents/agy-home "
            "with owner-only access and run agy login with HOME set to that directory, or select Codex.",
            reason="auth",
        ) from None
    return home


def _verify_boundary(root: Path, home: Path) -> None:
    with TemporaryDirectory(prefix="story-agy-boundary-", dir="/private/tmp") as external:
        outside = Path(external)
        marker = outside / "outside"
        marker.write_bytes(b"outside")
        allowed = root / "inside"
        allowed.write_bytes(b"inside")
        try:
            for command, inside in (("/bin/cat", allowed), ("/usr/bin/touch", root / "write-test")):
                executable = Path(command).resolve(strict=True)
                base = [_SANDBOX, "-p", _profile(root, home, executable)]
                for arguments, expected in (([str(executable), str(inside)], True),
                                            ([str(executable), str(marker)], False),
                                            (["/usr/bin/true"], False)):
                    result = subprocess.run([*base, *arguments], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
                    if (result.returncode == 0) != expected:
                        raise ValueError
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise AdvisoryProviderUnavailable("This Mac could not confirm the AGY file and command isolation.") from None
        finally:
            allowed.unlink(missing_ok=True)
            (root / "write-test").unlink(missing_ok=True)


@contextmanager
def isolated_session(
    executable: Path, model: str, effort: str, schema: dict[str, object], timeout: float,
) -> Iterator[_Session]:
    if sys.platform != "darwin" or not os.access(_SANDBOX, os.X_OK):
        raise AdvisoryProviderUnavailable("The AGY advice boundary requires macOS sandbox support.")
    if not executable.is_absolute() or not os.access(executable, os.X_OK):
        raise AdvisoryProviderUnavailable("The installed AGY executable could not be verified.")
    home = _private_home()
    with TemporaryDirectory(prefix="story-agy-advice-", dir="/private/tmp") as folder:
        root = Path(folder)
        _verify_boundary(root, home)
        for name in ("work", "state", "config", "cache", "data", "temp"):
            (root / name).mkdir(mode=0o700)
        cwd, state = root / "work", root / "state"
        agents = cwd / ".agents" / "agents"
        agents.mkdir(mode=0o700, parents=True)
        (agents / f"{_AGENT}.md").write_text(_AGENT_DEFINITION, encoding="utf-8")
        environment = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(root / "temp")}
        environment.update({f"XDG_{name.upper()}_HOME": str(root / name) for name in ("config", "cache", "data")})
        command = (
            _SANDBOX, "-p", _profile(root, home, executable), str(executable),
            "--no-server", "--sandbox", "--mode", "plan", "--disable-slash-commands",
            "--gemini_dir", str(state), "--log-file", str(root / "diagnostic.log"),
            "--settings", canonical_provider_json(_TOOL_PERMISSIONS).decode("utf-8"),
            "--agent", _AGENT, "--model", model, "--effort", effort, "--print-timeout", f"{timeout:g}s",
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--json-schema", canonical_provider_json(schema).decode("utf-8"),
        )
        yield _Session(root, state, cwd, _AGENT, command, environment)
