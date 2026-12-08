"""Connect the packaged macOS window to local Story operations over private pipes."""

from __future__ import annotations

import json
import re
import select
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from .errors import StoryWritingAgentsError
from .git.session_contracts import GitSessionResourceState
from .interactive_terminal import MenuTheme
from .workspace.schema import validate_workspace_identifier
from .workspace.writing_workspace import require_writing_workspace
from .writing_cli_appearance import appearance_path, load_appearance, save_appearance
from .writing_cli_settings import AdviceSettings, codex_auth_lines
from .writing_desktop_editor import EDITOR_ACTION_FIELDS, PREVIEW_ACTION, DesktopEditor
from .writing_session import WritingSession

_HOST = Path("/usr/bin/osascript")
_ASSETS = Path(__file__).resolve().with_name("desktop_assets")
_READY = b'{"event":"ready"}\n'
_SHUTDOWN = b'{"event":"shutdown"}\n'
_STARTUP_SECONDS = 8.0
# One supported 8 MiB document or diff may expand by 6x in ASCII JSON.
# Match the native bridge's frame bounds and leave room for its metadata.
_REQUEST_LIMIT = 56 * 1024 * 1024
_RESPONSE_LIMIT = 56 * 1024 * 1024
# Native requests put the ID first, even if WebKit reordered message fields.
_ID_PREFIX = re.compile(rb'\s*\{\s*"id"\s*:\s*("(?:[^"\\]|\\.)*"|[0-9]+)\s*[,}]')
_DRAIN_CHUNK = 64 * 1024
_ACTION_FIELDS = {
    "state": set(),
    "create-session": {"name"},
    "open-session": {"name"},
    "back": set(),
    "theme": {"value"},
    "model": {"value"},
    "language": {"value"},
    "progress": {"value"},
    "auth": set(),
    **EDITOR_ACTION_FIELDS,
}


class DesktopUnavailableError(RuntimeError):
    """Report that the graphical host failed before any UI action could run."""


class _DesktopLobby:
    def __init__(self, root: Path, codex_model: str | None) -> None:
        self.root = root
        self._workspace_error = None
        try:
            self.root = require_writing_workspace(root).main_root
        except (StoryWritingAgentsError, OSError, ValueError) as error:
            self._workspace_error = str(error)
        self._session: WritingSession | None = None
        self._editor: DesktopEditor | None = None
        self._advice = AdviceSettings(codex_model)
        self._progress = True
        self._appearance = appearance_path()
        stored = load_appearance(self._appearance)
        self._theme = stored if stored is not None else MenuTheme.LIGHT
        self._appearance_notice = (
            "The saved appearance could not be read. Using Light." if stored is None else None
        )

    def close(self) -> None:
        editor, self._editor = self._editor, None
        session, self._session = self._session, None
        _close_attachment(editor, session)

    def _open(self, name: str, *, create: bool) -> None:
        name = validate_workspace_identifier(name)
        if create and any(item.identity.session_id == name for item in WritingSession.list(self.root).sessions):
            raise ValueError(f"Writing session {name} already exists. Open it from the lobby.")
        owner = WritingSession.create if create else WritingSession
        replacement = owner(
            self.root, name,
            profiles=self._advice.profiles(),
            codex_model_override=self._advice.model_override,
            language_by_agent=self._advice.languages(),
        )
        previous_session, self._session = self._session, replacement
        previous_editor, self._editor = self._editor, DesktopEditor(replacement)
        _close_attachment(previous_editor, previous_session)

    def _set_advice(self, action: str, value: str) -> None:
        updated = self._advice.update([action, value])
        if self._session is not None:
            self._session.update_advice_settings(
                updated.profiles(), updated.languages(), codex_model_override=updated.model_override,
            )
        self._advice = updated

    def _dispatch(self, action: str, data: dict[str, object]) -> dict[str, object] | None:
        if action in EDITOR_ACTION_FIELDS:
            if self._editor is None:
                raise ValueError("Open a writing session before using the editor.")
            return self._editor.dispatch(action, data)
        if self._workspace_error is not None and action in ("create-session", "open-session", "auth"):
            raise ValueError(self._workspace_error)
        match action:
            case "create-session" | "open-session":
                self._open(_short_text(data["name"]), create=action == "create-session")
            case "back":
                self.close()
            case "theme":
                theme = MenuTheme(_short_text(data["value"]))
                save_appearance(self._appearance, theme)
                self._theme, self._appearance_notice = theme, None
            case "model" | "language":
                self._set_advice(action, _short_text(data["value"]))
            case "progress":
                value = data["value"]
                if type(value) is not bool:
                    raise ValueError("Progress requires a boolean value.")
                self._progress = value
            case "auth":
                return {"lines": list(codex_auth_lines(self.root))}
        return None

    def _state(self, error: str | None) -> dict[str, object]:
        sessions, manuscripts = [], []
        model = self._advice.model_override or self._advice.launch_model or "default"
        language = self._advice.language_override or "default"
        notice = error or self._workspace_error or self._appearance_notice
        if self._workspace_error is None:
            try:
                sessions = [
                    {"name": entry.identity.session_id, "state": entry.state.value,
                     "ready": entry.state is GitSessionResourceState.READY}
                    for entry in WritingSession.list(self.root).sessions
                ]
                if self._session is not None:
                    manuscripts = list(self._session.manuscripts())
                if self._advice.model_override is None or self._advice.language_override is None:
                    model_line, language_line, _ = self._advice.lines(self.root, [])
                    if self._advice.model_override is None:
                        model = model_line.partition(" · ")[2] or model
                    if self._advice.language_override is None:
                        language = language_line.partition(" · ")[2] or language
            except (StoryWritingAgentsError, OSError, ValueError) as problem:
                notice = notice or str(problem)
        return {
            "workspace": {"name": self.root.name or str(self.root), "path": str(self.root)},
            "sessions": sessions,
            "session": None if self._session is None else self._session.session_id,
            "manuscripts": manuscripts,
            "theme": self._theme.value,
            "model": model,
            "language": language,
            "progress": self._progress,
            "notice": notice,
        }

    def receive(self, raw: bytes) -> dict[str, object]:
        identifier = None
        action = None
        result = None
        error = None
        try:
            message = json.loads(raw)
            if not isinstance(message, dict):
                raise ValueError("Invalid desktop request.")
            identifier = _request_id(message.get("id"))
            action, data = message.get("action"), message.get("data")
            if (message.keys() != {"id", "action", "data"} or not isinstance(action, str)
                    or action not in _ACTION_FIELDS or not isinstance(data, dict)
                    or data.keys() != _ACTION_FIELDS[action]):
                raise ValueError("Unknown desktop action or invalid fields.")
            result = self._dispatch(action, data)
        except (StoryWritingAgentsError, OSError, ValueError, RecursionError) as problem:
            error = str(problem)
        response = {"id": identifier, "ok": error is None}
        if action != PREVIEW_ACTION:
            response["state"] = self._state(error)
        if result is not None:
            response["result"] = result
        if error is not None:
            response["error"] = error
        return response


def _close_attachment(editor: DesktopEditor | None, session: WritingSession | None) -> None:
    try:
        if editor is not None:
            editor.close()
    finally:
        if session is not None:
            session.close()


def _request_id(value: object) -> str | int:
    if isinstance(value, str) and 0 < len(value) <= 64:
        return value
    if type(value) is int and 0 <= value <= ((1 << 53) - 1):
        return value
    raise ValueError("Invalid desktop request ID.")


def _short_text(value: object) -> str:
    if isinstance(value, str) and 0 < len(value) <= 256:
        return value
    raise ValueError("This desktop action requires a short text value.")


def _oversized_id(prefix: bytes) -> str | int | None:
    match = _ID_PREFIX.match(prefix, 0, 1024)
    if match is not None:
        try:
            return _request_id(json.loads(match[1]))
        except ValueError:
            pass
    return None


def _encode_reply(reply: dict[str, object]) -> bytes:
    return json.dumps(reply, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


def _serve(lobby: _DesktopLobby, requests: BinaryIO, responses: BinaryIO) -> None:
    while line := requests.readline(_REQUEST_LIMIT + 1):
        if len(line) > _REQUEST_LIMIT or not line.endswith(b"\n"):
            identifier = _oversized_id(line)
            while line and not line.endswith(b"\n"):
                line = requests.readline(_DRAIN_CHUNK)
            reply = {"id": identifier, "ok": False, "error": "The desktop request exceeds the message limit."}
        else:
            reply = lobby.receive(line)
        response = _encode_reply(reply)
        if len(response) > _RESPONSE_LIMIT:
            response = _encode_reply({
                "id": reply["id"], "ok": False, "error": "The desktop response exceeds the message limit.",
            })
        responses.write(response)
        responses.flush()


def _stop(process: subprocess.Popen[bytes]) -> None:
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run_writing_desktop(root: Path, *, codex_model: str | None = None) -> int:
    """Run the locally packaged graphical lobby without a listening service."""
    if sys.platform != "darwin":
        raise DesktopUnavailableError("The graphical Story window is available on macOS.")
    entry = _ASSETS / "index.html"
    host = _ASSETS / "host.js"
    if not entry.is_file() or not host.is_file():
        raise DesktopUnavailableError("The packaged Story window is incomplete.")
    with TemporaryDirectory(prefix="story-window-") as rules:
        try:
            process = subprocess.Popen(
                [str(_HOST), "-l", "JavaScript", str(host), str(entry), rules],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            )
        except OSError as error:
            raise DesktopUnavailableError("The macOS Story window could not start.") from error
        assert process.stdin is not None and process.stdout is not None
        try:
            if not select.select([process.stdout], [], [], _STARTUP_SECONDS)[0]:
                raise DesktopUnavailableError("The macOS Story window did not become ready.")
            if process.stdout.readline(len(_READY) + 1) != _READY:
                raise DesktopUnavailableError("The macOS Story window could not load its local page.")
            lobby = _DesktopLobby(root, codex_model)
            try:
                _serve(lobby, process.stdout, process.stdin)
            except BrokenPipeError:
                # Closing the window can end the input pipe while a reply is in flight.
                pass
            finally:
                lobby.close()
        finally:
            try:
                if process.poll() is None:
                    process.stdin.write(_SHUTDOWN)
                    process.stdin.flush()
            except BrokenPipeError:
                pass
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            process.stdout.close()
            _stop(process)
        return 0 if process.returncode == 0 else 2
