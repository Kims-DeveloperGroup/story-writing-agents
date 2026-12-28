"""Keep one bounded provider connection for an attached advice conversation."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from .advisory_native_read import NativeReadInvocation
from .advisory_provider import AdvisoryProvider, AdvisoryProviderResult, AdvisoryProviderThread
from .advisory_provider_selection import resolve_advisory_provider
from .writing_artifacts.references import MAX_REFERENCE_COUNT, ArtifactLineRange, ArtifactReference
from .writing_advisory_history import AdvisoryHistoryError, AdvisoryHistoryTurn


_IDLE_SECONDS = 300.0
_MAX_HISTORY_UTF8_BYTES = 16_384


@dataclass(frozen=True, slots=True)
class WritingAdvisoryTurn:
    connection: WritingAdvisoryContinuation
    history: tuple[AdvisoryHistoryTurn, ...]
    previous_review: AdvisoryHistoryTurn | None
    on_submit: Callable[[], None]


class WritingAdvisoryContinuation:
    """Hold the provider conversation while its exact read scope stays compatible."""

    def __init__(self) -> None:
        self._thread: AdvisoryProviderThread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._idle: asyncio.TimerHandle | None = None
        self._finished_at = 0.0
        self._scope: tuple[object, ...] | None = None
        self._published_request_id: str | None = None

    def close(self) -> None:
        thread = self._thread
        if thread is not None:
            thread.abort()
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None
        self._thread = None
        self._scope = None
        self._loop = None
        self._published_request_id = None

    def published(self, request_id: str) -> None:
        """Record the Story history cursor corresponding to this connection."""
        if self._thread is not None:
            self._published_request_id = request_id

    async def run(
        self,
        invocation: NativeReadInvocation,
        *,
        executable: Path,
        model: str | None,
        timeout_seconds: float,
        instructions: str,
        output_schema: Mapping[str, object],
        request: dict[str, object],
        history: tuple[AdvisoryHistoryTurn, ...],
        previous_review: AdvisoryHistoryTurn | None,
        on_submit: Callable[[], None],
        effort: str | None = None,
        observer: Callable[[str, dict[str, object]], None] | None = None,
        provider: AdvisoryProvider | None = None,
    ) -> tuple[AdvisoryProviderResult, str]:
        if provider is None:
            provider = resolve_advisory_provider("codex")
            if provider is None:
                raise RuntimeError("The configured Codex provider is unavailable.")
        loop = asyncio.get_running_loop()
        sources = [
            [proof.source.reference.path, _span(proof.source.reference.line_range), proof.source_sha256]
            for proof in invocation.source_proofs
        ]
        source_digest = _source_digest(sources)
        scope = (
            provider.provider_id,
            tuple(proof.source.reference for proof in invocation.source_proofs),
            source_digest, executable, model, effort, instructions,
        )
        if (
            self._scope != scope
            or self._loop is not loop
            or monotonic() - self._finished_at >= _IDLE_SECONDS
            or self._published_request_id != (history[-1].request_id if history else None)
            or previous_review is not None
        ):
            self.close()
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None
        if self._thread is None or not self._thread.is_open:
            request = _fresh_input(request, history, previous_review, sources, source_digest)
            self._thread = provider.open_thread()
            self._scope = scope
            self._loop = loop
        try:
            result = await self._thread.run(
                invocation,
                executable=executable,
                model=model,
                timeout_seconds=timeout_seconds,
                instructions=instructions,
                output_schema=output_schema,
                user_request=_encode(request),
                on_submit=on_submit,
                effort=effort,
                **({"observer": observer} if observer is not None else {}),
            )
        except BaseException as error:
            try:
                self.close()
            except Exception as cleanup:
                error.add_note(f"Advisory continuation cleanup failed: {type(cleanup).__name__}")
            raise
        self._finished_at = monotonic()
        self._idle = loop.call_later(_IDLE_SECONDS, self.close)
        return result, source_digest


def project_fresh_advisory_input(
    invocation: NativeReadInvocation,
    request: dict[str, object],
    history: tuple[AdvisoryHistoryTurn, ...],
    previous_review: AdvisoryHistoryTurn | None,
) -> tuple[dict[str, object], str]:
    """Prepare allowed durable context for a new, non-retained provider turn."""
    sources = [
        [proof.source.reference.path, _span(proof.source.reference.line_range), proof.source_sha256]
        for proof in invocation.source_proofs
    ]
    source_digest = _source_digest(sources)
    return _fresh_input(request, history, previous_review, sources, source_digest), source_digest


def _fresh_input(
    request: dict[str, object], history: tuple[AdvisoryHistoryTurn, ...],
    previous_review: AdvisoryHistoryTurn | None, sources: list[list[object]], source_digest: str,
) -> dict[str, object]:
    prior = _comparison_input(previous_review, sources, request)
    if previous_review is not None and prior is None:
        # The new approved scope cannot carry the earlier review or its context.
        return request
    remaining = _MAX_HISTORY_UTF8_BYTES
    if prior is not None:
        remaining -= len(_encode(prior).encode("utf-8"))
        if remaining < 0:
            raise AdvisoryHistoryError("The selected earlier review exceeds the comparison limit.")
        request = {**request, "reassess_prior_review": prior}
    context = _recovery_input(history, sources, source_digest, previous_review, remaining)
    if context:
        request = {**request, "historical_context": context}
    return request


def _span(span: ArtifactLineRange | None) -> list[int] | None:
    return [span.start, span.end] if span is not None else None


def _recovery_input(
    history: tuple[AdvisoryHistoryTurn, ...],
    sources: list[list[object]],
    source_digest: str,
    previous_review: AdvisoryHistoryTurn | None,
    remaining: int,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for turn in reversed(history):
        if turn is previous_review or not _matches_source_scope(turn, sources, source_digest):
            continue
        text = turn.advice.get("text")
        if not isinstance(text, str) or not text.strip():
            raise AdvisoryHistoryError("The saved advice is invalid.")
        item = {
            "purpose": turn.request.get("purpose"),
            "question": turn.request.get("question"),
            "prior_advice": text,
        }
        size = len(_encode(item).encode("utf-8")) + 1
        if size > remaining:
            break
        items.append(item)
        remaining -= size
    return list(reversed(items))


def _matches_source_scope(
    turn: AdvisoryHistoryTurn, sources: list[list[object]], source_digest: str,
) -> bool:
    prior_digest = turn.advice.get("source_scope")
    if prior_digest == source_digest:
        return True
    permissions = turn.advice.get("source_permissions")
    if type(permissions) is not list or len(permissions) != len(sources):
        return False
    # Review places its target first. Ask places its required role documents first.
    # Recreate the old digest in its own order using only currently approved proofs.
    current = {(source[0], _encode(source[1])): source for source in sources}
    ordered = []
    for permission in permissions:
        if (type(permission) is not dict or permission.keys() != {"path", "line_range"}
                or type(permission["path"]) is not str):
            return False
        source = current.pop((permission["path"], _encode(permission["line_range"])), None)
        if source is None:
            return False
        ordered.append(source)
    return prior_digest == _source_digest(ordered)


def _comparison_input(
    prior: AdvisoryHistoryTurn | None, sources: list[list[object]],
    request: dict[str, object] | None = None,
) -> dict[str, object] | None:
    if prior is None:
        return None
    allowed = {(source[0], _encode(source[1])) for source in sources}
    prior_sources = prior.advice.get("source_permissions")
    if not isinstance(prior_sources, list) or not prior_sources or not all(
        isinstance(source, dict)
        and isinstance(source.get("path"), str)
        and (
            (source["path"], _encode(source.get("line_range"))) in allowed
            or (source["path"], "null") in allowed
        )
        for source in prior_sources
    ):
        if _fresh_reselected_review(prior, request, sources, allowed):
            return None
        raise AdvisoryHistoryError("Select the source scope of the earlier review to compare it.")
    text = prior.advice.get("text")
    if not isinstance(text, str) or not text.strip():
        raise AdvisoryHistoryError("The selected earlier review is invalid.")
    return {
        "request_id": prior.request_id,
        "target_path": prior.request.get("target_path"),
        "target_range": prior.request.get("target_range"),
        "saved_sha256": prior.request.get("expected_sha256"),
        "prior_advice": text,
    }


def _fresh_reselected_review(
    prior: AdvisoryHistoryTurn, request: dict[str, object] | None,
    sources: list[list[object]], allowed: set[tuple[object, str]],
) -> bool:
    """Recognize a new bounded review without granting its earlier scope."""
    if (type(request) is not dict or request.get("purpose") != "specialist_review"
            or not request.keys() <= {"purpose", "review_target", "review_target_saved_sha256",
                                      "required_sources", "response_language"}
            or type(prior.request) is not dict or prior.request.get("purpose") != "specialist_review"
            or "target_range" not in prior.request):
        return False
    target = request.get("review_target")
    required = request.get("required_sources")
    if (type(target) is not dict or target.keys() != {"path", "range"}
            or type(required) is not list or target not in required):
        return False
    bounds = target["range"]
    if type(bounds) is not dict or bounds.keys() != {"start", "end"}:
        return False
    current = _recorded_reference(target["path"], [bounds["start"], bounds["end"]])
    previous = _recorded_reference(prior.request.get("target_path"), prior.request["target_range"])
    current_sha = request.get("review_target_saved_sha256")
    previous_sha = prior.request.get("expected_sha256")
    if (current is None or previous is None or previous.line_range is None or current.path != previous.path
            or current.line_range == previous.line_range
            or not _hex_value(current_sha, 64) or not _hex_value(previous_sha, 64)
            or current_sha == previous_sha or not _hex_value(prior.request_id, 32)
            or not _hex_value(prior.advice.get("source_scope"), 64)):
        return False
    old_permissions = prior.advice.get("source_permissions")
    if type(old_permissions) is not list or not 1 <= len(old_permissions) <= MAX_REFERENCE_COUNT:
        return False
    recorded = []
    for permission in old_permissions:
        if type(permission) is not dict or permission.keys() != {"path", "line_range"}:
            return False
        reference = _recorded_reference(permission["path"], permission["line_range"])
        if reference is None or reference in recorded:
            return False
        recorded.append(reference)
    text = prior.advice.get("text")
    if previous not in recorded or type(text) is not str or not text.strip() or "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    old_span = _encode(_span(previous.line_range))
    if (previous.path, old_span) in allowed or (previous.path, "null") in allowed:
        return False
    expected_proof = _encode([current.path, _span(current.line_range), current_sha])
    return any(type(source) is list and _encode(source) == expected_proof for source in sources)


def _hex_value(value: object, length: int) -> bool:
    return type(value) is str and len(value) == length and all(c in "0123456789abcdef" for c in value)


def _recorded_reference(path: object, span: object) -> ArtifactReference | None:
    if type(path) is not str or (span is not None and (type(span) is not list or len(span) != 2)):
        return None
    try:
        return ArtifactReference(path, None if span is None else ArtifactLineRange(*span))
    except (TypeError, ValueError):
        return None


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _source_digest(sources: list[list[object]]) -> str:
    return sha256(_encode(sources).encode("utf-8")).hexdigest()
