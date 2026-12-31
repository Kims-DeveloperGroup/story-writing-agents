"""Durable v3 advisory history and one local submission owner per conversation."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

try:
    import fcntl
except ImportError:  # pragma: no cover - guarded on unsupported platforms
    fcntl = None  # type: ignore[assignment]

from .agents import SPECIALIST_IDS
from .git.repository_lock import (
    current_thread_token,
)
from .git.session_contracts import GitSessionIdentity
from .history_storage import (
    AdvisoryHistoryError,
    encode_json as _encoded,
    file_identity as _identity,
    open_history_scope,
    private_file as _private_file,
    publish_json as _publish,
    read_json as _read,
)

from .writing_response_metadata import ResponseMetadata

_DIRECTORY = "story-advisory-v1"
_NAME = re.compile(r"[0-9a-f]{32}")
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_MAX_CONVERSATIONS = 256
_MAX_TURNS = 512
_MAX_HEADER_BYTES = 2048
_MAX_REQUEST_BYTES = 256 * 1024
_MAX_TURN_BYTES = 512 * 1024
_MAX_HISTORY_BYTES = 8 * 1024 * 1024
_SCHEMA_VERSION = 1


class AdvisoryTurnBusy(AdvisoryHistoryError):
    """A process already owns the conversation's submission slot."""


class AdvisoryTurnConflict(AdvisoryHistoryError):
    """A request ID was reused with other input or has an uncertain outcome."""


@dataclass(frozen=True, slots=True)
class AdvisoryConversation:
    conversation_id: str
    agent_id: str
    title: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AdvisoryHistoryTurn:
    request_id: str
    request: dict[str, object] = field(repr=False)
    advice: dict[str, object] = field(repr=False)
    response_metadata: ResponseMetadata | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class AdvisoryPendingTurn:
    request_id: str
    state: str
    request: dict[str, object] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Turn:
    request_id: str
    fingerprint: str
    state: str
    request: dict[str, object] = field(repr=False)
    advice: dict[str, object] | None = field(default=None, repr=False)

    def completed(self) -> AdvisoryHistoryTurn:
        if self.state != "complete" or self.advice is None:
            raise AdvisoryHistoryError("The advice turn has no recorded answer.")
        return AdvisoryHistoryTurn(self.request_id, self.request, self.advice)


@dataclass(frozen=True, slots=True)
class _ClaimBinding:
    conversation: AdvisoryConversation
    scope: tuple[tuple[int, int], ...]
    lock_identity: tuple[int, int]


class AdvisoryConversationStore:
    """Use private Git metadata and short descriptor-bound storage operations."""

    def __init__(self, main_root: Path, session_id: str, *, generation: str) -> None:
        self._identity = GitSessionIdentity(main_root, session_id)
        if type(generation) is not str or not generation.startswith("sha256:"):
            raise AdvisoryHistoryError("The advisory workspace generation is invalid.")
        self._generation = _identifier(generation.removeprefix("sha256:"), _FINGERPRINT)

    def create(self, agent_id: str, title: str) -> AdvisoryConversation:
        conversation = AdvisoryConversation(uuid4().hex, _agent(agent_id), _title(title))
        with self._scope(create=True) as (directory, _):
            assert directory is not None
            if len(_conversation_ids(directory)) >= _MAX_CONVERSATIONS:
                raise AdvisoryHistoryError("This session has too many advisory conversations.")
            _publish(directory, _header_name(conversation.conversation_id), {
                "version": _SCHEMA_VERSION,
                "session_id": self._identity.session_id,
                "generation": self._generation,
                "conversation_id": conversation.conversation_id,
                "agent_id": conversation.agent_id,
                "title": conversation.title,
            }, limit=_MAX_HEADER_BYTES, create=True)
        return conversation

    def list(self) -> tuple[AdvisoryConversation, ...]:
        with self._scope() as (directory, _):
            if directory is None:
                return ()
            return tuple(self._header(directory, key) for key in _conversation_ids(directory))

    def get(self, conversation_id: str) -> AdvisoryConversation:
        key = _identifier(conversation_id)
        with self._scope() as (directory, _):
            return self._header(directory, key)

    def history(self, conversation_id: str) -> tuple[AdvisoryHistoryTurn, ...]:
        key = _identifier(conversation_id)
        with self._scope() as (directory, _):
            self._header(directory, key)
            assert directory is not None
            return tuple(turn.completed() for turn in _turns(directory, key) if turn.state == "complete")

    def scope_identity(self) -> tuple[tuple[int, int], ...]:
        """Verify the authoritative History namespace without enumerating it."""
        with self._scope() as (_, identity):
            return identity

    def recorded_keys(self) -> tuple[str, ...]:
        """List candidate IDs under the verified shared history boundary."""
        with self._scope() as (directory, _):
            return () if directory is None else tuple(_conversation_ids(directory))

    def inspect_recorded_conversation(
        self, conversation_id: str,
    ) -> tuple[AdvisoryConversation, tuple[AdvisoryHistoryTurn | AdvisoryPendingTurn, ...]] | None:
        """Isolate a damaged conversation without weakening the shared scope checks."""
        key = _identifier(conversation_id)
        with self._scope() as (directory, _):
            try:
                conversation = self._header(directory, key)
                assert directory is not None
                return conversation, self._recorded_turns(directory, key)
            except (AdvisoryHistoryError, OSError, ValueError):
                return None

    def recorded_turns(self, conversation_id: str) -> tuple[AdvisoryHistoryTurn | AdvisoryPendingTurn, ...]:
        """Read all retained records for offline history, including earlier failures."""
        key = _identifier(conversation_id)
        with self._scope() as (directory, _):
            self._header(directory, key)
            assert directory is not None
            return self._recorded_turns(directory, key)

    def _recorded_turns(self, directory: int, key: str) -> tuple[AdvisoryHistoryTurn | AdvisoryPendingTurn, ...]:
        result = []
        for turn in _turns(directory, key):
            if turn.state == "complete":
                result.append(turn.completed())
                continue
            state = turn.state
            if state in {"reserved", "submitted"} and not _has_owner(directory, key):
                state = "unsent" if state == "reserved" else "interrupted"
            result.append(AdvisoryPendingTurn(turn.request_id, state, turn.request))
        return tuple(result)

    def pending(self, conversation_id: str) -> AdvisoryPendingTurn | None:
        key = _identifier(conversation_id)
        with self._scope() as (directory, _):
            self._header(directory, key)
            assert directory is not None
            turns = _turns(directory, key)
            if not turns or turns[-1].state == "complete":
                return None
            latest = turns[-1]
            if latest.state in {"reserved", "submitted"} and not _has_owner(directory, key):
                state = "unsent" if latest.state == "reserved" else "interrupted"
                return AdvisoryPendingTurn(latest.request_id, state, latest.request)
            return AdvisoryPendingTurn(latest.request_id, latest.state, latest.request)

    @contextmanager
    def claim(
        self, conversation_id: str, agent_id: str, request_id: str, fingerprint: str,
        *, request: dict[str, object],
    ) -> Iterator[AdvisoryTurnClaim]:
        """Claim a request across one await without retaining the Git lease."""
        key = _identifier(conversation_id)
        request_id = _identifier(request_id)
        fingerprint = _identifier(fingerprint, _FINGERPRINT)
        if _request_fingerprint(request) != fingerprint:
            raise AdvisoryTurnConflict("The advisory request fingerprint does not match its input.")
        if fcntl is None:
            raise AdvisoryHistoryError("Advisory submissions require local file locking.")
        lock = None
        try:
            with self._scope() as (directory, scope):
                conversation = self._header(directory, key)
                if conversation.agent_id != _agent(agent_id):
                    raise AdvisoryTurnConflict("The selected specialist belongs to another conversation.")
                assert directory is not None
                lock = _open_lock(directory, key, create=True)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise AdvisoryTurnBusy("This conversation already has a request in progress.") from None
                binding = _ClaimBinding(conversation, scope, _identity(os.fstat(lock)))
                previous = self._reserve(directory, key, request_id, fingerprint, request)
            claim = AdvisoryTurnClaim(self, binding, request_id, fingerprint, previous)
            try:
                yield claim
            except BaseException as error:
                try:
                    claim._settle()
                except (AdvisoryHistoryError, OSError):
                    error.add_note("Advisory history could not record the request outcome.")
                raise
            else:
                claim._settle()
            finally:
                claim._active = False
        finally:
            if lock is not None:
                os.close(lock)

    def _reserve(
        self, directory: int, key: str, request_id: str, fingerprint: str,
        request: dict[str, object],
    ) -> AdvisoryHistoryTurn | None:
        turns = _turns(directory, key)
        if turns and turns[-1].state == "reserved":
            # The previous file-lock owner exited before crossing the send boundary.
            turns.pop()
            _save_turns(directory, key, turns)
        if turns and turns[-1].state == "submitted":
            orphan = turns[-1]
            turns[-1] = _Turn(orphan.request_id, orphan.fingerprint, "interrupted", orphan.request)
            _save_turns(directory, key, turns)
        for turn in turns:
            if turn.request_id != request_id:
                continue
            if (
                turn.fingerprint == fingerprint and turn.request == request
                and turn.state == "complete"
            ):
                return turn.completed()
            raise AdvisoryTurnConflict("This request ID cannot be submitted again.")
        if len(turns) >= _MAX_TURNS:
            raise AdvisoryHistoryError("Start a new advisory conversation to continue.")
        turns.append(_Turn(request_id, fingerprint, "reserved", request))
        _save_turns(directory, key, turns, reserve_response=True)
        return None

    def _change(
        self, binding: _ClaimBinding, request_id: str, fingerprint: str,
        action: str, *, request: dict[str, object] | None = None,
        advice: dict[str, object] | None = None,
    ) -> AdvisoryHistoryTurn | None:
        key = binding.conversation.conversation_id
        with self._scope() as (directory, scope):
            if scope != binding.scope or self._header(directory, key) != binding.conversation:
                raise AdvisoryHistoryError("The advisory conversation changed while it was open.")
            assert directory is not None
            lock = os.stat(_lock_name(key), dir_fd=directory, follow_symlinks=False)
            if _identity(lock) != binding.lock_identity or not _private_file(lock):
                raise AdvisoryHistoryError("The advisory submission lock changed while it was open.")
            turns = _turns(directory, key)
            current = turns[-1] if turns else None
            if current is None or (current.request_id, current.fingerprint) != (request_id, fingerprint):
                raise AdvisoryTurnConflict("The advisory request is no longer current.")
            following = _advance(current, action, request, advice)
            if following == current:
                return None
            if following is None:
                turns.pop()
            else:
                turns[-1] = following
            _save_turns(directory, key, turns)
            return following.completed() if following is not None and following.state == "complete" else None

    def _header(self, directory: int | None, key: str) -> AdvisoryConversation:
        value = None if directory is None else _read(directory, _header_name(key), _MAX_HEADER_BYTES)
        if value is None:
            raise AdvisoryHistoryError("The advisory conversation does not exist in this session.")
        if (
            type(value) is not dict
            or set(value) != {"version", "session_id", "generation", "conversation_id", "agent_id", "title"}
            or type(value["version"]) is not int or value["version"] != _SCHEMA_VERSION
            or value["session_id"] != self._identity.session_id
            or value["generation"] != self._generation or value["conversation_id"] != key
        ):
            raise AdvisoryHistoryError("The advisory conversation header is invalid.")
        return AdvisoryConversation(key, _agent(value["agent_id"]), _title(value["title"]))

    def _scope(self, *, create: bool = False):
        return open_history_scope(self._identity, _DIRECTORY, self._generation, create=create)

@dataclass(slots=True, repr=False)
class AdvisoryTurnClaim:
    _store: AdvisoryConversationStore
    _binding: _ClaimBinding
    request_id: str
    _fingerprint: str
    previous: AdvisoryHistoryTurn | None
    _pid: int = field(default_factory=os.getpid, init=False)
    _thread: object = field(default_factory=current_thread_token, init=False)
    _active: bool = field(default=True, init=False)
    _closed: bool = field(default=False, init=False)

    def mark_submitted(self) -> None:
        """Persist the submission boundary immediately before the native send."""
        self._change("submit")

    def finish(self, request: dict[str, object], advice: dict[str, object]) -> AdvisoryHistoryTurn:
        """Publish the verified response and its request as one record."""
        if type(request) is not dict or type(advice) is not dict:
            raise AdvisoryHistoryError("The advisory response record is invalid.")
        result = self._change("finish", request=request, advice=advice)
        assert result is not None
        self._closed = True
        return result

    def mark_failed(self) -> None:
        """Record a known terminal failure of an already submitted turn."""
        self._change("fail")
        self._closed = True

    def _settle(self) -> None:
        if self.previous is None and not self._closed:
            self._change("settle")

    def _change(
        self, action: str, *, request: dict[str, object] | None = None,
        advice: dict[str, object] | None = None,
    ) -> AdvisoryHistoryTurn | None:
        if (
            not self._active or self._closed or self.previous is not None
            or os.getpid() != self._pid or current_thread_token() is not self._thread
        ):
            raise AdvisoryTurnConflict("This advisory submission is no longer writable.")
        return self._store._change(
            self._binding, self.request_id, self._fingerprint, action,
            request=request, advice=advice,
        )


def _advance(
    turn: _Turn, action: str, request: dict[str, object] | None, advice: dict[str, object] | None,
) -> _Turn | None:
    if action == "settle":
        if turn.state == "reserved":
            return None
        if turn.state == "submitted":
            return _Turn(turn.request_id, turn.fingerprint, "interrupted", turn.request)
        return turn  # A terminal write may have been visible before an I/O failure.
    if action == "submit" and turn.state == "reserved":
        return _Turn(turn.request_id, turn.fingerprint, "submitted", turn.request)
    if action == "fail" and turn.state == "submitted":
        return _Turn(turn.request_id, turn.fingerprint, "failed", turn.request)
    if (
        action == "finish" and turn.state == "submitted"
        and _request_fingerprint(request) == turn.fingerprint
    ):
        return _Turn(turn.request_id, turn.fingerprint, "complete", turn.request, advice)
    raise AdvisoryTurnConflict("The advisory request has an invalid submission state.")


def _identifier(value: str, pattern: re.Pattern[str] = _NAME) -> str:
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise AdvisoryHistoryError("The advisory record identifier is invalid.")
    return value


def _agent(value: str) -> str:
    if type(value) is not str or value not in SPECIALIST_IDS:
        raise AdvisoryHistoryError("Select one writing specialist for this conversation.")
    return value


def _title(value: str) -> str:
    if (
        type(value) is not str or not value.strip() or len(value) > 120
        or not value.isprintable()
    ):
        raise AdvisoryHistoryError("Enter a printable advisory title of up to 120 characters.")
    return value


def _header_name(key: str) -> str:
    return f"{key}.json"


def _turns_name(key: str) -> str:
    return f"{key}.turns.json"


def _lock_name(key: str) -> str:
    return f"{key}.lock"


def _conversation_ids(directory: int) -> list[str]:
    keys: list[str] = []
    with os.scandir(directory) as entries:
        for ordinal, entry in enumerate(entries, 1):
            if ordinal > 4 * _MAX_CONVERSATIONS:
                raise AdvisoryHistoryError("The advisory directory contains too many entries.")
            if entry.name.endswith(".json") and _NAME.fullmatch(entry.name[:-5]) is not None:
                keys.append(entry.name[:-5])
    if len(keys) > _MAX_CONVERSATIONS:
        raise AdvisoryHistoryError("The advisory directory contains too many conversations.")
    return sorted(keys)


def _open_lock(directory: int, key: str, *, create: bool) -> int:
    name = _lock_name(key)
    flags = os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(name, flags | (os.O_CREAT if create else 0), 0o600, dir_fd=directory)
    try:
        opened = os.fstat(descriptor)
        if not _private_file(opened) or _identity(opened) != _identity(
            os.stat(name, dir_fd=directory, follow_symlinks=False)
        ):
            raise AdvisoryHistoryError("The advisory submission lock is not private.")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _has_owner(directory: int, key: str) -> bool:
    if fcntl is None:
        raise AdvisoryHistoryError("Advisory submissions require local file locking.")
    try:
        lock = _open_lock(directory, key, create=False)
    except FileNotFoundError:
        return False
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(lock)


def _turns(directory: int, key: str) -> list[_Turn]:
    value = _read(directory, _turns_name(key), _MAX_HISTORY_BYTES)
    if value is None:
        return []
    if (
        type(value) is not dict or set(value) != {"conversation_id", "turns"}
        or value["conversation_id"] != key or type(value["turns"]) is not list
        or len(value["turns"]) > _MAX_TURNS
    ):
        raise AdvisoryHistoryError("The advisory turn history is invalid.")
    records = value["turns"]
    result: list[_Turn] = []
    seen: set[str] = set()
    for index, item in enumerate(records):
        if type(item) is not dict or set(item) != {"request_id", "fingerprint", "state", "request", "advice"}:
            raise AdvisoryHistoryError("An advisory turn record is invalid.")
        identifier = _identifier(item["request_id"])
        fingerprint = _identifier(item["fingerprint"], _FINGERPRINT)
        state = item["state"]
        if (
            identifier in seen or type(state) is not str
            or state not in {"reserved", "submitted", "interrupted", "failed", "complete"}
            or (state in {"reserved", "submitted"} and index != len(records) - 1)
            or _request_fingerprint(item["request"]) != fingerprint
            or (state == "complete" and type(item["advice"]) is not dict)
            or (state != "complete" and item["advice"] is not None)
        ):
            raise AdvisoryHistoryError("An advisory turn has invalid state or content.")
        seen.add(identifier)
        result.append(_Turn(identifier, fingerprint, state, item["request"], item["advice"]))
    return result


def _save_turns(directory: int, key: str, turns: list[_Turn], *, reserve_response: bool = False) -> None:
    records = []
    for turn in turns:
        records.append({
            "request_id": turn.request_id,
            "fingerprint": turn.fingerprint,
            "state": turn.state,
            "request": turn.request,
            "advice": turn.advice,
        })
    last_size = len(_encoded(records[-1])) if records else 0
    if last_size > _MAX_TURN_BYTES:
        raise AdvisoryHistoryError("The advisory turn exceeds its history limit.")
    limit = _MAX_HISTORY_BYTES - (_MAX_TURN_BYTES - last_size) if reserve_response else _MAX_HISTORY_BYTES
    _publish(directory, _turns_name(key), {"conversation_id": key, "turns": records}, limit=limit)


def _request_fingerprint(request: object) -> str:
    if type(request) is not dict or len(_encoded(request)) > _MAX_REQUEST_BYTES:
        raise AdvisoryHistoryError("The advisory request is invalid or exceeds its history limit.")
    try:
        return sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        raise AdvisoryHistoryError("The advisory request cannot be fingerprinted.") from None
