"""Session-local passive agent history and bounded offline read projections."""

from __future__ import annotations

import math
import os
import re
from asyncio import CancelledError
from collections.abc import Callable, Iterator
from itertools import chain
from typing import TypeVar
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

try:
    import fcntl
except ImportError:  # pragma: no cover - unsupported platform
    fcntl = None  # type: ignore[assignment]

from .agents import PLOT_ARCHITECT, ROSTER
from .errors import AdvisoryResponseTimeout
from .git.session_contracts import GitSessionIdentity
from .history_storage import (
    AdvisoryHistoryError,
    encode_json,
    file_identity,
    open_directory,
    open_history_scope,
    private_file,
    publish_json,
    read_json,
)
from .writing_advisory_history import AdvisoryConversationStore, AdvisoryHistoryTurn
from .writing_response_metadata import ResponseMetadata, ResponseObservations, decode_response_metadata

_NAMESPACE = "story-agent-history-v1"
_ID = re.compile(r"[a-f0-9]{32}")
_GENERATION = re.compile(r"sha256:([a-f0-9]{64})")
_ACTIVITIES = frozenset({
    "ask", "review", "workflow_advice", "outline_guide", "outline_review",
    "outline_placement", "outline_edit", "outline_transform", "outline_applied-review",
})
_TERMINAL = frozenset({"completed", "failed", "cancelled", "interrupted"})
_EVENTS = frozenset({
    "instructions", "prompt", "tool_call", "tool_result", "source_read", "raw_response", "outcome",
    "turn_started", "agent_message", "agent_message_delta", "recording_error", "turn_submit_attempt",
    "host_snapshot", "tool_return", "source_delivery", "source_reused", "thread_configuration", "model_rerouted",
})
_MAX_HEADER = 16 * 1024
# Native RPCs are <= 1 MiB, the turn stream <= 8 MiB. The observer may also
# record matched source frames and JSON escaping. These bounds leave room for
# that overhead without permitting an unbounded read of a single invocation.
_MAX_CONTENT = 8 * 1024 * 1024
_MAX_EVENT_BYTES = 64 * 1024 * 1024
_MAX_EVENTS = 8192
_MAX_PAGE = 200
_OUTLINE_PREVIEW_RECORDS = 24


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    record_id: str
    sequence: int | None
    started_at: str | None
    agent_id: str
    activity: str
    title: str = field(repr=False)
    conversation_id: str | None
    group_id: str | None
    group_title: str | None = field(repr=False)
    command_id: str | None
    request_id: str | None
    status: str
    has_exchange: bool
    recording_complete: bool
    # Requested profile; native configuration and reroutes are ordered exchanges.
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    language: str | None = None
    transmission: str = "unknown"
    acceptance: str = "unknown"
    previous_request_id: str | None = None
    retry_of_request_id: str | None = None
    prior_review_id: str | None = None
    timeout_seconds: float | None = None
    elapsed_seconds: float | None = None
    # Header omissions are distinct from explicitly recorded null settings.
    missing_requested_fields: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class HistoryReadIssue:
    record_id: str | None
    section: str
    code: str


@dataclass(frozen=True, slots=True)
class HistoryWarning:
    code: str
    activity: str
    record_id: str | None
    command_id: str | None
    request_id: str | None
    group_id: str | None


@dataclass(frozen=True, slots=True)
class HistoryDisposition:
    choice: str
    outcome: str
    command_status: str
    related_record_id: str | None = None


@dataclass(frozen=True, slots=True)
class HistoryPage:
    entries: tuple[HistoryEntry, ...]
    next_cursor: str | None
    recording_unavailable: bool = False
    read_issues: tuple[HistoryReadIssue, ...] = ()
    has_records: bool = False


@dataclass(frozen=True, slots=True)
class HistoryEvent:
    kind: str
    content: dict[str, object] = field(repr=False)
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class HistoryDetail:
    entry: HistoryEntry
    request: dict[str, object] | None = field(repr=False)
    response: dict[str, object] | None = field(repr=False)
    events: tuple[HistoryEvent, ...]
    read_issues: tuple[HistoryReadIssue, ...] = ()
    related_entries: tuple[HistoryEntry, ...] = ()
    disposition: HistoryDisposition | None = None
    authoritative_state: str | None = None
    response_metadata: ResponseMetadata | None = None


@dataclass(frozen=True, slots=True)
class OutlineHistoryRecords:
    records: tuple[HistoryDetail, ...]
    issues: tuple[HistoryReadIssue, ...]


_HistoryValue = TypeVar("_HistoryValue")
_SectionVersion = tuple[int, ...] | None
_OutlineSectionKey = tuple[str, str]
_OUTLINE_SECTION_CEILING = 32_768


class OutlineHistoryCache:
    """Retain bounded, version-checked History sections for one outline opening."""

    def __init__(self) -> None:
        self._scope: tuple[tuple[int, int], ...] | None = None
        self._guard = Lock()
        self._values: dict[_OutlineSectionKey, tuple[_SectionVersion, object, int]] = {}
        self._size = 0

    @contextmanager
    def reading(self, scope: tuple[tuple[int, int], ...]) -> Iterator[None]:
        with self._guard:
            if self._scope != scope:
                self._scope = scope
                self._values.clear()
                self._size = 0
            yield

    def section(
        self, call: int, record_id: str, name: str, decode: Callable[[], _HistoryValue],
        *, compact: bool = False,
    ) -> _HistoryValue:
        key = record_id, name
        version = _outline_section_version(call, name)
        previous = self._values.get(key)
        if previous is not None and version == previous[0]:
            return previous[1]  # type: ignore[return-value]
        value = decode()
        if _outline_section_version(call, name) != version:
            raise AdvisoryHistoryError("The outline history changed during access.")
        size = 0 if version is None else len(encode_json(value)) if compact else version[-1]
        if previous is not None:
            self._size -= self._values.pop(key)[2]
        # Old best-effort evidence can be read again after reaching the memory
        # bound. Ordinary dialogue retains the complete request/response set.
        if len(self._values) < _OUTLINE_SECTION_CEILING and self._size + size <= _MAX_EVENT_BYTES:
            self._values[key] = version, value, size
            self._size += size
        return value


def _outline_section_version(call: int, name: str) -> _SectionVersion:
    try:
        observed = os.stat(name, dir_fd=call, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not private_file(observed):
        raise AdvisoryHistoryError("The outline history section is unsafe.")
    return (*file_identity(observed), observed.st_mtime_ns, observed.st_ctime_ns, observed.st_size)


@dataclass(frozen=True, slots=True)
class _Binding:
    record_id: str
    scope: tuple[tuple[int, int], ...]
    directory: tuple[int, int]
    lock: tuple[int, int]


class WritingHistoryStore:
    """Own passive records in private Git metadata, separate from writing authority."""

    def __init__(self, main_root: Path, session_id: str, *, generation: str,
                 advisory: AdvisoryConversationStore) -> None:
        self._identity = GitSessionIdentity(main_root, session_id)
        match = _GENERATION.fullmatch(generation)
        if match is None:
            raise AdvisoryHistoryError("The session history generation is invalid.")
        self._generation = match[1]
        self._advisory = advisory
        self._recording_unavailable = False
        self._warning_lock = Lock()
        self._warnings: list[HistoryWarning] = []

    def take_warnings(self, *, command_id: str | None = None, group_id: str | None = None) -> tuple[HistoryWarning, ...]:
        """Consume only the selected operation's recording warnings; performs no I/O."""
        with self._warning_lock:
            matched = tuple(item for item in self._warnings if
                            (command_id is None or item.command_id == command_id)
                            and (group_id is None or item.group_id == group_id))
            self._warnings[:] = [item for item in self._warnings if item not in matched]
            return matched

    def _warn(self, warning: HistoryWarning) -> None:
        with self._warning_lock:
            self._warnings.append(warning)

    @contextmanager
    def record(
        self, *, agent_id: str, activity: str, title: str, request: dict[str, object],
        conversation_id: str | None = None, group_id: str | None = None,
        group_title: str | None = None, command_id: str | None = None, request_id: str | None = None,
        provider: str | None = None, model: str | None = None, effort: str | None = None, language: str | None = None,
        previous_request_id: str | None = None, retry_of_request_id: str | None = None, prior_review_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> Iterator[HistoryRecording]:
        """Best-effort capture; persistence failures cannot change the admitted operation."""
        key = uuid4().hex
        started_at = datetime.now(timezone.utc).isoformat()
        recording = HistoryRecording(self, HistoryWarning(
            "unavailable", activity, None, command_id, request_id or command_id, group_id or conversation_id,
        ), model=model, effort=effort, provider=provider)
        lock = None
        try:
            try:
                with self._scope(create=True) as (directory, scope):
                    assert directory is not None
                    sequence = _next_sequence(directory)
                    with open_directory(directory, key, create=True) as call:
                        assert call is not None
                        lock = _open_owner(call, create=True)
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        entry = HistoryEntry(
                            key, sequence, started_at, agent_id, activity,
                            title[:160], conversation_id, group_id or conversation_id,
                            group_title[:160] if group_title is not None else None,
                            command_id, request_id or command_id, "in_progress", False, False,
                            provider=provider, model=model, effort=effort, language=language,
                            transmission="not_sent", acceptance="not_applicable",
                            previous_request_id=previous_request_id, retry_of_request_id=retry_of_request_id, prior_review_id=prior_review_id,
                            timeout_seconds=timeout_seconds if _valid_seconds(timeout_seconds, positive=True) else None,
                        )
                        self._write_section(call, key, "request", request, create=True)
                        self._write_header(call, entry, 0, create=True)
                        recording.binding = _Binding(key, scope, file_identity(os.fstat(call)), file_identity(os.fstat(lock)))
            except (AdvisoryHistoryError, OSError, ValueError):
                recording._warn("unavailable")
                self._recording_unavailable = True
            try:
                yield recording
            except CancelledError:
                recording.finish("cancelled", error="CancelledError")
                raise
            except AdvisoryResponseTimeout as error:
                recording.finish_timeout(error)
                raise
            except Exception as error:
                recording.finish("failed", error=type(error).__name__)
                raise
            finally:
                if not recording.finished:
                    recording.finish("interrupted")
        finally:
            if lock is not None:
                try:
                    os.close(lock)
                except OSError:
                    recording._warn("incomplete")

    def list(
        self, *, conversation_id: str | None = None, agent_id: str | None = None,
        activity: str | None = None, limit: int = 50, before: str | None = None,
    ) -> HistoryPage:
        if type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
            raise ValueError(f"Choose a history page of 1–{_MAX_PAGE} entries.")
        if agent_id is not None and (type(agent_id) is not str or agent_id not in ROSTER):
            raise ValueError("Choose a known history agent.")
        if activity is not None and (type(activity) is not str or activity not in _ACTIVITIES):
            raise ValueError("Choose a known history activity.")
        if before is not None and type(before) is not str:
            raise ValueError("Choose a history cursor.")
        if conversation_id is not None and (type(conversation_id) is not str or not _ID.fullmatch(conversation_id)):
            raise ValueError("Choose a known history conversation.")
        current, issues = self._entries()
        linked = {(entry.conversation_id, entry.request_id) for entry in current
                  if entry.conversation_id is not None and entry.activity in ("ask", "review")}
        legacy = []
        for entry, _, _ in self._legacy_records(issues):
            if (entry.conversation_id, entry.request_id) not in linked:
                legacy.append(entry)
        entries = (
            entry for entry in chain(current, legacy)
            if (conversation_id is None or entry.group_id == conversation_id)
            and (agent_id is None or entry.agent_id == agent_id)
            and (activity is None or entry.activity == activity)
        )
        if before is not None:
            for entry in entries:
                if entry.record_id == before:
                    break
            else:
                raise ValueError("The history cursor is unavailable. Refresh the list.")
        page = []
        cursor = None
        for entry in entries:
            if len(page) == limit:
                cursor = page[-1].record_id
                break
            page.append(entry)
        return HistoryPage(tuple(page), cursor, self._recording_unavailable, tuple(issues), bool(current or legacy or issues))

    def read(self, record_id: str) -> HistoryDetail:
        if type(record_id) is not str:
            raise ValueError("Choose a history record.")
        # Both physical namespaces must have a verified common boundary even if
        # only one is needed for the selected record.
        current, _ = self._entries()
        self._advisory.recorded_keys()
        if record_id.startswith("legacy:"):
            parts = record_id.split(":")
            if len(parts) == 3 and all(_ID.fullmatch(part) for part in parts[1:]):
                issues: list[HistoryReadIssue] = []
                for entry, request, response in self._legacy_records(issues, parts[1]):
                    if entry.record_id == record_id:
                        return HistoryDetail(entry, request, response, (), tuple(issues), self._related(entry, current))
            raise AdvisoryHistoryError("The history record is unavailable.")
        if not _ID.fullmatch(record_id):
            raise ValueError("Choose a history record.")
        with self._scope() as (directory, _):
            if directory is None:
                raise AdvisoryHistoryError("The history record is unavailable.")
            with open_directory(directory, record_id, create=False) as call:
                if call is None:
                    raise AdvisoryHistoryError("The history record is unavailable.")
                entry, count = self._read_header(call, record_id)
                issues = []
                request = self._read_section_if_safe(call, record_id, "request", issues, required=True)
                response = self._read_section_if_safe(call, record_id, "response", issues, required=entry.status == "completed")
                events = self._read_events(call, record_id, count, issues)
                disposition_raw = self._read_section_if_safe(call, record_id, "disposition", issues)
                disposition = None
                if disposition_raw is not None:
                    try:
                        disposition = HistoryDisposition(**disposition_raw)
                        _validate_disposition(disposition)
                    except (TypeError, ValueError):
                        issues.append(HistoryReadIssue(record_id, "disposition", "unreadable_section"))
                        disposition = None
                entry = _visible_entry(call, entry)
                if issues:
                    entry = replace(entry, recording_complete=False)
                execution = _history_response_metadata(
                    entry, (event for event in events if event.ordinal is not None and event.ordinal < count),
                ) if entry.status == "completed" else None
                for event in events:
                    entry = _observed_entry(entry, event.kind, event.content)
                entry = _uncertain_entry(entry)
                detail = HistoryDetail(
                    entry, request, response, events, tuple(issues), self._related(entry, current), disposition,
                    response_metadata=execution,
                )
        if detail.entry.conversation_id is not None and detail.entry.activity in ("ask", "review"):
            # A surviving older authoritative answer belongs to the same actual
            # request, and supplies transcript facts if passive capture failed.
            known_related = {item.request_id for item in detail.related_entries}
            related = list(detail.related_entries)
            legacy_issues = []
            for legacy, _, response in self._legacy_records(legacy_issues, detail.entry.conversation_id):
                if legacy.request_id == detail.entry.request_id:
                    detail = replace(detail, authoritative_state=legacy.status)
                    if detail.response is None and response is not None:
                        detail = replace(detail, response=response)
                elif (legacy.request_id not in known_related and
                      legacy.request_id in (detail.entry.previous_request_id, detail.entry.retry_of_request_id, detail.entry.prior_review_id)):
                    related.append(legacy)
            detail = replace(detail, related_entries=tuple(related), read_issues=detail.read_issues + tuple(legacy_issues))
        return detail

    @contextmanager
    def _outline_scope(self) -> Iterator[tuple[int | None, tuple[tuple[int, int], ...], Callable[[], None]]]:
        """Pin the read descriptor without holding the Git write lock across I/O."""
        descriptor = None
        try:
            advisory_scope = self._advisory.scope_identity()
            with self._scope() as (directory, scope):
                if directory is not None:
                    descriptor = os.dup(directory)

            def require_scope() -> None:
                with self._scope() as (_, after):
                    if after != scope:
                        raise AdvisoryHistoryError("The outline history scope changed.")
                if self._advisory.scope_identity() != advisory_scope:
                    raise AdvisoryHistoryError("The common history scope changed.")

            yield descriptor, scope, require_scope
            require_scope()
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def read_outline_records(
        self, group_id: str, record_ids: tuple[str, ...], cache: OutlineHistoryCache,
        on_prefix: Callable[[OutlineHistoryRecords], None] | None = None,
    ) -> OutlineHistoryRecords:
        """Read only exact Plot records selected by the attached outline work."""
        if not _ID.fullmatch(group_id) or any(not _ID.fullmatch(key) for key in record_ids):
            raise ValueError("Choose exact outline history identities.")
        records = []
        issues = []
        identities = tuple(dict.fromkeys(record_ids))
        preview_after = min(_OUTLINE_PREVIEW_RECORDS, len(identities) // 2)
        with self._outline_scope() as (directory, scope, require_scope), cache.reading(scope):
            for index, record_id in enumerate(identities, 1):
                try:
                    if directory is None:
                        raise AdvisoryHistoryError("The outline history record is missing.")
                    with open_directory(directory, record_id, create=False) as call:
                        if call is None:
                            raise AdvisoryHistoryError("The outline history record is missing.")
                        detail = self._read_outline_record(call, group_id, record_id, cache)
                except (AdvisoryHistoryError, OSError, ValueError):
                    issues.append(HistoryReadIssue(record_id, "record", "unreadable_record"))
                else:
                    records.append(detail)
                    issues.extend(detail.read_issues)
                if on_prefix is not None and index == preview_after and records:
                    require_scope()
                    on_prefix(OutlineHistoryRecords(tuple(records), tuple(issues)))
        return OutlineHistoryRecords(tuple(records), tuple(issues))

    def _read_outline_record(
        self, call: int, group_id: str, record_id: str, cache: OutlineHistoryCache,
    ) -> HistoryDetail:
        entry, count = cache.section(call, record_id, "header.json", lambda: self._read_header(call, record_id))
        if entry.group_id != group_id or entry.agent_id != PLOT_ARCHITECT or entry.activity not in (
            "outline_guide", "outline_review", "outline_edit", "outline_placement", "outline_transform",
            "outline_applied-review",
        ):
            raise AdvisoryHistoryError("The record belongs to another outline history group.")
        issues = []

        def read(section: str, *, required: bool) -> dict[str, object] | None:
            try:
                value = cache.section(
                    call, record_id, _section_name(section, None),
                    lambda: _outline_section_projection(section, self._read_section(call, record_id, section)),
                    compact=True,
                )
                if value is None and required:
                    raise AdvisoryHistoryError("The outline history section is missing.")
                return value
            except (AdvisoryHistoryError, OSError, ValueError):
                issues.append(HistoryReadIssue(record_id, section, "unreadable_section"))
                return None

        request = read("request", required=True)
        response = read("response", required=entry.status == "completed")
        final = None
        execution = None
        if entry.status in _TERMINAL and count:
            final = self._read_outline_event(call, record_id, count - 1, cache)
            if entry.status == "completed":
                execution = None if final is None else _completed_response_metadata(final)
                message = response.get("displayed") if response is not None else None
                if execution is None and response is not None and (
                    isinstance(message, dict) and any(message.get(key) for key in ("message", "question"))
                    or isinstance(response.get("text"), str)
                ):
                    execution = _history_response_metadata(entry, (
                        event for index in range(count - 1)
                        if (event := self._read_outline_event(call, record_id, index, cache)) is not None
                    ))
        if cache.section(call, record_id, "header.json", lambda: self._read_header(call, record_id)) != (entry, count):
            raise AdvisoryHistoryError("The outline history record changed during access.")
        entry = _uncertain_entry(_visible_entry(call, entry))
        events = (final,) if final is not None and final.kind == "outcome" else ()
        return HistoryDetail(entry, request, response, events, tuple(issues), response_metadata=execution)

    def _read_outline_event(
        self, call: int, record_id: str, ordinal: int, cache: OutlineHistoryCache,
    ) -> HistoryEvent | None:
        try:
            value = cache.section(
                call, record_id, _section_name("event", ordinal),
                lambda: self._read_section(call, record_id, "event", ordinal, _MAX_HEADER),
            )
            if value is not None and value.get("kind") in _EVENTS and type(value.get("content")) is dict:
                return HistoryEvent(value["kind"], value["content"], ordinal)
        except (AdvisoryHistoryError, OSError, TypeError, ValueError):
            pass
        return None

    def advisory_response_metadata(
        self, conversation_id: str, agent_id: str, turns: tuple[AdvisoryHistoryTurn, ...],
    ) -> dict[str, ResponseMetadata]:
        """Read only uniquely correlated completed specialist calls for known turns."""
        activities = {"specialist_answer": "ask", "specialist_review": "review"}
        requested = {}
        for turn in turns:
            purpose = turn.request.get("purpose")
            if isinstance(purpose, str) and purpose in activities:
                requested[turn.request_id] = activities[purpose]
        if not requested:
            return {}
        try:
            entries, _ = self._entries()
            selected: dict[str, HistoryEntry] = {}
            ambiguous: set[str] = set()
            for entry in entries:
                request_id = entry.request_id
                if (request_id is None or entry.activity != requested.get(request_id)
                        or entry.conversation_id != conversation_id or entry.agent_id != agent_id
                        or entry.status != "completed"):
                    continue
                if request_id in selected:
                    ambiguous.add(request_id)
                selected[request_id] = entry
            metadata = {}
            with self._scope() as (directory, _):
                if directory is None:
                    return {}
                for request_id, selected_entry in selected.items():
                    if request_id in ambiguous:
                        continue
                    try:
                        record_id = selected_entry.record_id
                        with open_directory(directory, record_id, create=False) as call:
                            if call is None:
                                continue
                            entry, count = self._read_header(call, record_id)
                            if _uncertain_entry(entry) != selected_entry:
                                continue
                            metadata[request_id] = self._read_response_metadata(call, entry, count)
                    except (AdvisoryHistoryError, OSError, ValueError):
                        continue
            return metadata
        except (AdvisoryHistoryError, OSError, ValueError):
            return {}

    def _read_response_metadata(self, call: int, entry: HistoryEntry, count: int) -> ResponseMetadata:
        """Prefer one confirmed outcome; stream only small confirmed legacy events."""
        def read_event(ordinal: int) -> HistoryEvent | None:
            try:
                value = self._read_section(call, entry.record_id, "event", ordinal, _MAX_HEADER)
                if value is not None and value.get("kind") in _EVENTS and type(value.get("content")) is dict:
                    return HistoryEvent(value["kind"], value["content"], ordinal)
            except (AdvisoryHistoryError, OSError, TypeError, ValueError):
                pass
            return None

        last = read_event(count - 1) if count else None
        if last is not None:
            execution = _completed_response_metadata(last)
            if execution is not None:
                return execution
        events = (event for ordinal in range(count) if (event := read_event(ordinal)) is not None)
        return _history_response_metadata(entry, events)

    def _entries(self) -> tuple[list[HistoryEntry], list[HistoryReadIssue]]:
        entries = []
        issues = []
        with self._scope() as (directory, _):
            if directory is None:
                return entries, issues
            with os.scandir(directory) as names:
                for name in names:
                    if not _ID.fullmatch(name.name):
                        continue
                    try:
                        with open_directory(directory, name.name, create=False) as call:
                            if call is None:
                                raise AdvisoryHistoryError("The history record disappeared.")
                            entry, _ = self._read_header(call, name.name)
                            entry = _visible_entry(call, entry)
                        entries.append(_uncertain_entry(entry))
                    except (AdvisoryHistoryError, OSError, ValueError):
                        issues.append(HistoryReadIssue(name.name, "record", "unreadable_record"))
        return sorted(entries, key=lambda entry: (entry.sequence, entry.record_id), reverse=True), issues

    def _legacy_records(self, issues: list[HistoryReadIssue], conversation_id: str | None = None):
        identifiers = self._advisory.recorded_keys() if conversation_id is None else (conversation_id,)
        for identifier in identifiers:
            inspected = self._advisory.inspect_recorded_conversation(identifier)
            if inspected is None:
                issues.append(HistoryReadIssue(identifier, "legacy_conversation", "unreadable_record"))
                continue
            conversation, turns = inspected
            for turn in reversed(turns):
                request = turn.request
                activity = "review" if request.get("purpose") == "specialist_review" else "ask"
                completed = isinstance(turn, AdvisoryHistoryTurn)
                entry = HistoryEntry(
                    f"legacy:{conversation.conversation_id}:{turn.request_id}", None, None,
                    conversation.agent_id, activity, str(request.get("question") or request.get("target_path") or "Advice")[:160],
                    conversation.conversation_id, conversation.conversation_id, conversation.title, None, turn.request_id,
                    "completed" if completed else turn.state, False, False,
                    missing_requested_fields=("model", "effort"),
                )
                yield entry, request, turn.advice if completed else None

    @staticmethod
    def _related(entry: HistoryEntry, current: list[HistoryEntry]) -> tuple[HistoryEntry, ...]:
        return tuple(item for item in current if item.record_id != entry.record_id and (
            (entry.command_id is not None and item.command_id == entry.command_id)
            or (entry.conversation_id is not None and item.conversation_id == entry.conversation_id and (
                item.request_id in (entry.previous_request_id, entry.retry_of_request_id, entry.prior_review_id)
                or entry.request_id in (item.previous_request_id, item.retry_of_request_id, item.prior_review_id)
            ))
        ))[:_MAX_PAGE]

    def _write_section(self, call: int, key: str, section: str, content: dict[str, object], *,
                       ordinal: int | None = None, create: bool = False) -> None:
        value = {
            "version": 1, "session_id": self._identity.session_id, "generation": self._generation,
            "record_id": key, "section": section, "ordinal": ordinal, "content": content,
        }
        _write(call, _section_name(section, ordinal), value, create=create)

    def _read_section(self, call: int, key: str, section: str, ordinal: int | None = None,
                      limit: int = _MAX_CONTENT) -> dict[str, object] | None:
        value = _read(call, _section_name(section, ordinal), limit)
        if value is None:
            return None
        if (type(value) is not dict or value.get("version") != 1 or value.get("session_id") != self._identity.session_id
                or value.get("generation") != self._generation or value.get("record_id") != key
                or value.get("section") != section or value.get("ordinal") != ordinal
                or type(value.get("ordinal")) is not type(ordinal) or type(value.get("content")) is not dict):
            raise AdvisoryHistoryError("The history section belongs to another record.")
        return value["content"]

    def _read_section_if_safe(self, call: int, key: str, section: str, issues: list[HistoryReadIssue], *,
                              required: bool = False) -> dict[str, object] | None:
        try:
            value = self._read_section(call, key, section)
            if value is None and required:
                raise AdvisoryHistoryError("The history section is missing.")
            return value
        except (AdvisoryHistoryError, OSError, ValueError):
            issues.append(HistoryReadIssue(key, section, "unreadable_section"))
            return None

    def _read_events(self, call: int, key: str, count: int, issues: list[HistoryReadIssue]) -> tuple[HistoryEvent, ...]:
        events = []
        total = 0
        for index in range(_MAX_EVENTS):
            try:
                value = self._read_section(call, key, "event", index, min(_MAX_CONTENT, _MAX_EVENT_BYTES - total))
                if value is None and index >= count:
                    break
                if (type(value) is not dict or type(value.get("kind")) is not str or value["kind"] not in _EVENTS
                        or type(value.get("content")) is not dict):
                    raise AdvisoryHistoryError("The history event is invalid.")
                total += len(encode_json(value, ascii_only=True))
                events.append(HistoryEvent(value["kind"], value["content"], index))
                if index >= count:
                    issues.append(HistoryReadIssue(key, f"event:{index}", "unconfirmed_publication"))
            except (AdvisoryHistoryError, OSError, ValueError):
                issues.append(HistoryReadIssue(key, f"event:{index}", "unreadable_section"))
                if index >= count:
                    break
        return tuple(events)

    def record_disposition(self, recording: HistoryRecording, disposition: HistoryDisposition) -> None:
        """Publish one decision observed by the command owner, independently of authority."""
        binding = recording.binding
        if binding is None:
            return
        try:
            _validate_disposition(disposition)
            with self._owned(binding) as call:
                entry, _ = self._read_header(call, binding.record_id)
                if entry.activity != "workflow_advice":
                    raise AdvisoryHistoryError("The record is not a Lead explanation.")
                self._write_section(call, binding.record_id, "disposition", asdict(disposition), create=True)
        except (AdvisoryHistoryError, OSError, ValueError):
            try:
                with self._owned(binding) as call:
                    entry, count = self._read_header(call, binding.record_id)
                    self._write_header(call, replace(entry, recording_complete=False), count)
            except (AdvisoryHistoryError, OSError, ValueError):
                pass
            # A decision may arrive in a later operation; retain its warning separately.
            self._warn(replace(recording.warning_identity, code="incomplete", record_id=binding.record_id))
            recording.incomplete = True

    def _write_header(self, call: int, entry: HistoryEntry, count: int, *, create: bool = False) -> None:
        raw = asdict(entry)
        for name in raw.pop("missing_requested_fields"):
            raw.pop(name)
        _write(call, "header.json", {
            "version": 1, "session_id": self._identity.session_id, "generation": self._generation,
            "entry": raw, "events": count,
        }, _MAX_HEADER, create=create)

    def _read_header(self, call: int, key: str) -> tuple[HistoryEntry, int]:
        value = _read_object(call, "header.json", _MAX_HEADER)
        if value.get("session_id") != self._identity.session_id or value.get("generation") != self._generation:
            raise AdvisoryHistoryError("The history record belongs to another session generation.")
        return _decode_header(value, key)

    def _scope(self, *, create: bool = False):
        return open_history_scope(self._identity, _NAMESPACE, self._generation, create=create)

    @contextmanager
    def _owned(self, binding: _Binding) -> Iterator[int]:
        with self._scope() as (directory, scope):
            if directory is None or scope != binding.scope:
                raise AdvisoryHistoryError("The history storage scope changed.")
            with open_directory(directory, binding.record_id, create=False) as call:
                if call is None or file_identity(os.fstat(call)) != binding.directory:
                    raise AdvisoryHistoryError("The history record changed.")
                lock = os.stat("owner.lock", dir_fd=call, follow_symlinks=False)
                if not private_file(lock) or file_identity(lock) != binding.lock:
                    raise AdvisoryHistoryError("The history recording owner changed.")
                yield call


def _outline_section_projection(section: str, value: dict[str, object] | None) -> dict[str, object] | None:
    if value is None:
        return None
    if section == "request":
        projected = {name: value[name] for name in ("purpose", "answer_id", "answer", "directive", "action")
                     if name in value}
        if (digest := outline_review_request_sha256(value)) is not None:
            projected["outline_draft_sha256"] = digest
        return projected
    return {name: value[name] for name in (
        "text", "message", "displayed", "displayed_local_notice", "outline_review_display",
        "outline_applied_review",
    ) if name in value}


def outline_review_request_sha256(request: dict[str, object]) -> str | None:
    """Return the exact runtime draft digest offered to a recorded full review."""
    sources = request.get("sources")
    if request.get("purpose") != "review" or not isinstance(sources, list):
        return None
    drafts = [item for item in sources if isinstance(item, dict) and item.get("path") == "outline/draft"
              and item.get("writer_selected") is False]
    if len(drafts) != 1:
        return None
    digest = drafts[0].get("sha256")
    return digest if isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest) else None


def is_local_outline_display(
    activity: str, response: dict[str, object], message: str | None, question: str | None,
) -> bool:
    """Identify explicit or legacy host notices without inferring provider metadata."""
    local_notice = response.get("displayed_local_notice")
    if type(local_notice) is bool:
        return local_notice
    provider_message = response.get("message")
    if not isinstance(provider_message, str) or message == provider_message:
        return False
    if activity == "outline_review":
        return True
    if activity != "outline_guide" or not isinstance(message, str) or question is not None:
        return False
    notices = (
        "That section is deferred. Continue with another part of the outline.",
        "This optional target is intentionally omitted. Reopen its writing decision before developing it.",
    )
    if message.startswith(provider_message + "\n\n"):
        return False
    first, _, remainder = message.partition("\n\n")
    return first in notices and (not remainder or remainder.startswith((
        "Scope-excess confirmation required. ",
        "이전 근거 중 확인할 수 없는 항목이 많아 ",
        "원문 또는 현재 작업에 적용할 수 없는 결과: ",
    )))


def _completed_response_metadata(event: HistoryEvent) -> ResponseMetadata | None:
    if event.kind == "outcome" and event.content.get("status") == "completed":
        return decode_response_metadata(event.content.get("response_metadata"))
    return None


def _history_response_metadata(entry: HistoryEntry, events: Iterator[HistoryEvent]) -> ResponseMetadata:
    """Project only previously confirmed History observations for an accepted call."""
    observed = ResponseObservations(entry.model, entry.effort, provider=entry.provider)
    elapsed = entry.elapsed_seconds
    completed = None
    for event in events:
        if event.kind == "outcome" and event.content.get("status") == "completed":
            completed = _completed_response_metadata(event)
            duration = event.content.get("elapsed_seconds")
            if elapsed is None and _valid_seconds(duration):
                elapsed = duration
        else:
            observed.observe(event.kind, event.content)
    return completed if completed is not None else observed.finish(elapsed)


class HistoryRecording:
    """A passive observer valid only during its owning logical invocation."""

    def __init__(
        self, store: WritingHistoryStore, warning_identity: HistoryWarning, *,
        model: str | None = None, effort: str | None = None, provider: str | None = None,
    ) -> None:
        self._store = store
        self.warning_identity = warning_identity
        self._warned = False
        self.binding: _Binding | None = None
        self.incomplete = False
        self.finished = False
        self._count = 0
        self._bytes = 0
        self._started = monotonic()
        self._observations = ResponseObservations(model, effort, provider=provider)
        self.response_metadata: ResponseMetadata | None = None

    @property
    def record_id(self) -> str | None:
        return self.binding.record_id if self.binding is not None else None

    def _warn(self, code: str) -> None:
        self.incomplete = True
        if not self._warned:
            self._warned = True
            self._store._warn(replace(self.warning_identity, code=code, record_id=self.record_id))

    def observe(self, kind: str, content: dict[str, object]) -> None:
        if self.finished:
            return
        if type(content) is dict:
            self._observations.observe(kind, content)
        if kind == "response_usage" or self.binding is None:
            return
        if kind == "recording_error":
            self._warn("incomplete")
        try:
            if type(kind) is not str or kind not in _EVENTS or type(content) is not dict or self._count >= _MAX_EVENTS:
                raise AdvisoryHistoryError("The history event exceeds its recording boundary.")
            value = {"kind": kind, "content": content}
            size = len(encode_json(value, ascii_only=True))
            if self._bytes + size > _MAX_EVENT_BYTES:
                raise AdvisoryHistoryError("The invocation history exceeds its recording boundary.")
            with self._store._owned(self.binding) as call:
                entry, count = self._store._read_header(call, self.binding.record_id)
                if count != self._count or entry.status != "in_progress":
                    raise AdvisoryHistoryError("The history recording is no longer current.")
                self._store._write_section(call, self.binding.record_id, "event", value, ordinal=count, create=True)
                self._count += 1
                self._bytes += size
                self._store._write_header(call, _observed_entry(entry, kind, content), self._count)
        except (AdvisoryHistoryError, OSError, ValueError):
            self._warn("incomplete")

    def finish_timeout(self, error: AdvisoryResponseTimeout) -> None:
        """Record the confirmed deadline without changing the persisted failure status."""
        self._finish("failed", {
            "status": "failed", "error": type(error).__name__, "outcome": "timeout",
            "timeout_seconds": error.timeout_seconds, "message": str(error),
        })

    def finish(self, status: str, *, response: dict[str, object] | None = None,
               error: str | None = None) -> None:
        self._finish(status, {"status": status, "error": error}, response=response)

    def _finish(self, status: str, outcome: dict[str, object], *,
                response: dict[str, object] | None = None) -> None:
        if self.finished:
            return
        duration = monotonic() - self._started
        elapsed = duration if _valid_seconds(duration) else None
        if status == "completed":
            self.response_metadata = self._observations.finish(elapsed)
            outcome = {**outcome, "response_metadata": asdict(self.response_metadata)}
        self.observe("outcome", {**outcome, "elapsed_seconds": elapsed})
        self.finished = True
        if self.binding is None:
            return
        try:
            with self._store._owned(self.binding) as call:
                entry, count = self._store._read_header(call, self.binding.record_id)
                if response is not None:
                    try:
                        self._store._write_section(call, self.binding.record_id, "response", response, create=True)
                    except (AdvisoryHistoryError, OSError, ValueError):
                        self._warn("incomplete")
                self._store._write_header(call, replace(
                    entry, status=status, recording_complete=not self.incomplete and count == self._count,
                    elapsed_seconds=elapsed,
                ), count)
        except (AdvisoryHistoryError, OSError, ValueError):
            self._warn("incomplete")


def _next_sequence(directory: int) -> int:
    previous = _read(directory, "sequence.json", _MAX_HEADER)
    if previous is None:
        previous = 0
    if type(previous) is not int or not 0 <= previous < 2**63 - 1:
        raise AdvisoryHistoryError("The history sequence is invalid.")
    value = previous + 1
    _write(directory, "sequence.json", value)
    return value


def _open_owner(call: int, *, create: bool) -> int:
    if fcntl is None:
        raise AdvisoryHistoryError("History recording requires local file locking.")
    fd = os.open("owner.lock", os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
                 | (os.O_CREAT if create else 0), 0o600, dir_fd=call)
    try:
        if not private_file(os.fstat(fd)) or file_identity(os.fstat(fd)) != file_identity(
            os.stat("owner.lock", dir_fd=call, follow_symlinks=False)
        ):
            raise AdvisoryHistoryError("The history owner is invalid.")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _visible_entry(call: int, entry: HistoryEntry) -> HistoryEntry:
    if entry.status != "in_progress":
        return entry
    try:
        owner = _open_owner(call, create=False)
    except FileNotFoundError:
        return replace(entry, status="interrupted", recording_complete=False)
    try:
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return entry
        return replace(entry, status="interrupted", recording_complete=False)
    finally:
        os.close(owner)


def _decode_header(value: dict[str, object], key: str) -> tuple[HistoryEntry, int]:
    raw, count = value.get("entry"), value.get("events")
    if value.get("version") != 1 or type(raw) is not dict or type(count) is not int or not 0 <= count <= _MAX_EVENTS:
        raise AdvisoryHistoryError("The history record header is invalid.")
    try:
        missing = tuple(name for name in ("model", "effort") if name not in raw)
        entry = HistoryEntry(**raw, missing_requested_fields=missing)
    except TypeError as error:
        raise AdvisoryHistoryError("The history record header is invalid.") from error
    if (
        entry.record_id != key or type(entry.sequence) is not int or entry.sequence <= 0
        or type(entry.started_at) is not str or type(entry.agent_id) is not str or entry.agent_id not in ROSTER
        or type(entry.activity) is not str or entry.activity not in _ACTIVITIES
        or type(entry.title) is not str or len(entry.title) > 160
        or any(value is not None and (type(value) is not str or len(value) > 160)
               for value in (entry.conversation_id, entry.group_id, entry.group_title, entry.command_id, entry.request_id, entry.previous_request_id, entry.retry_of_request_id, entry.prior_review_id))
        or any(value is not None and type(value) is not str
               for value in (entry.provider, entry.model, entry.effort, entry.language))
        or (entry.timeout_seconds is not None and not _valid_seconds(entry.timeout_seconds, positive=True))
        or (entry.elapsed_seconds is not None and not _valid_seconds(entry.elapsed_seconds))
        or type(entry.status) is not str or entry.status not in _TERMINAL | {"in_progress"}
        or type(entry.has_exchange) is not bool or type(entry.recording_complete) is not bool
        or entry.transmission not in ("not_sent", "unknown", "handed_off")
        or entry.acceptance not in ("not_applicable", "unknown", "accepted")
        or (entry.recording_complete and entry.status == "in_progress")
    ):
        raise AdvisoryHistoryError("The history record header is invalid.")
    return entry, count


def _valid_seconds(value: object, *, positive: bool = False) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and (value > 0 if positive else value >= 0)
    except OverflowError:
        return False


def _section_name(section: str, ordinal: int | None) -> str:
    if section == "event" and ordinal is not None:
        return f"{ordinal:05d}.json"
    return f"{section}.json"


def _observed_entry(entry: HistoryEntry, kind: str, content: dict[str, object]) -> HistoryEntry:
    exchange = kind not in ("outcome", "recording_error", "host_snapshot", "turn_submit_attempt")
    if kind in ("instructions", "thread_configuration") and content.get("inherited") is True:
        exchange = False
    entry = replace(entry, has_exchange=entry.has_exchange or exchange)
    if kind == "turn_submit_attempt":
        return replace(entry, transmission="unknown", acceptance="unknown")
    if kind == "prompt":
        return replace(entry, transmission="handed_off", acceptance="unknown")
    if kind == "turn_started":
        return replace(entry, transmission="handed_off", acceptance="accepted")
    if kind == "outcome" and _valid_seconds(content.get("elapsed_seconds")):
        return replace(entry, elapsed_seconds=content["elapsed_seconds"])
    return entry


def _uncertain_entry(entry: HistoryEntry) -> HistoryEntry:
    if entry.status != "in_progress" and not entry.recording_complete and entry.transmission == "not_sent":
        return replace(entry, transmission="unknown", acceptance="unknown")
    return entry


def _validate_disposition(disposition: HistoryDisposition) -> None:
    if (disposition.choice not in ("cancel", "ignore", "detach")
            or disposition.outcome not in ("cancelled", "blocked", "followup_started", "reused", "local_completed", "failed", "detached")
            or type(disposition.command_status) is not str
            or (disposition.related_record_id is not None and (type(disposition.related_record_id) is not str
                or not _ID.fullmatch(disposition.related_record_id)))):
        raise AdvisoryHistoryError("The Lead disposition is invalid.")


def _read(directory: int, name: str, limit: int = _MAX_CONTENT) -> object | None:
    return read_json(directory, name, limit, ascii_only=True)


def _read_object(directory: int, name: str, limit: int = _MAX_CONTENT) -> dict[str, object]:
    value = _read(directory, name, limit)
    if type(value) is not dict:
        raise AdvisoryHistoryError("The history record is unavailable or invalid.")
    return value


def _write(directory: int, name: str, value: object, limit: int = _MAX_CONTENT, *, create: bool = False) -> None:
    publish_json(directory, name, value, limit=limit, create=create, ascii_only=True)
