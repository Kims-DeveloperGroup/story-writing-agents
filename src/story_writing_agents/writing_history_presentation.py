"""Inert display data for both writing-session history browsers."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from io import StringIO
from typing import TYPE_CHECKING, Literal

from .agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from .writing_outline import decode_outline_full_review_display
from .writing_ui_text import display_notice, response_metadata_payload, role_label
from .writing_history import (
    HistoryDetail, HistoryEntry, HistoryEvent, HistoryPage, HistoryReadIssue, HistoryWarning, is_local_outline_display,
    outline_review_request_sha256,
)


if TYPE_CHECKING:
    from .advisory_native_read import NativeReadReceipt
    from .writing_outline import OutlineGuidance


SourceEvidence = Literal["acp_same_turn", "model_delivery", "unverified"]
ReadIdentity = tuple[str, str, str, str, str, tuple[int, int] | None]
EvidenceByRead = dict[ReadIdentity, SourceEvidence]
SOURCE_EVIDENCE_LABELS: dict[SourceEvidence, str] = {
    "acp_same_turn": "같은 턴에서 도구 결과 확인",
    "model_delivery": "모델 입력 확인",
    "unverified": "미확인",
}


AGENT_LABELS = {agent: role_label(agent) for agent in (
    LEAD_ORCHESTRATOR, PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST,
)}
ACTIVITY_LABELS = {
    "ask": "질문", "review": "검토", "workflow_advice": "총괄 경고",
    "outline_guide": "개요 안내", "outline_review": "전체 개요 평가", "outline_placement": "개요 배치",
    "outline_applied-review": "반영 효과 검토",
    "outline_edit": "개요 편집", "outline_transform": "개요 변환",
}
STATUS_LABELS = {
    "completed": "완료", "failed": "실패", "cancelled": "취소됨",
    "interrupted": "중단됨", "in_progress": "진행 중", "reserved": "준비 대기 중",
    "submitted": "제출됨 (결과 대기 중)", "unsent": "미전송",
}
TRANSMISSION_LABELS = {
    "not_sent": "미전송", "unknown": "전송 미확인", "handed_off": "전송 계층에 전달됨",
}
ACCEPTANCE_LABELS = {
    "not_applicable": "해당 없음", "unknown": "접수 미확인", "accepted": "제공자가 접수함",
}
EVENT_LABELS = {
    "instructions": "역할 지침", "prompt": "제출된 프롬프트", "tool_call": "도구 호출",
    "tool_result": "모델 도구 결과 확인", "source_read": "일치한 자료 프레임",
    "raw_response": "응답 원문", "outcome": "기록된 결과", "turn_started": "제공자가 대화를 접수함",
    "agent_message": "에이전트 메시지", "agent_message_delta": "응답 조각",
    "recording_error": "기록 오류", "turn_submit_attempt": "전송 시도됨",
    "host_snapshot": "호스트 읽기 스냅샷", "tool_return": "도구 반환 확인",
    "source_delivery": "자료 전달 확인", "source_reused": "이전 전달 근거 재사용",
    "thread_configuration": "보고된 스레드 설정",
    "model_rerouted": "보고된 모델 전환",
}
_READ_ISSUE_LABELS = {
    "unreadable_record": "기록 사용 불가", "unreadable_section": "항목 사용 불가",
    "unconfirmed_publication": "게시 미확인",
}
WARNING_LABELS = {
    "unavailable": "이력 기록을 사용할 수 없습니다.",
    "incomplete": "이력 기록이 불완전합니다.",
}
_TITLE_LENGTH = 80
_TITLE_DOCUMENT_CHARS = 256 * 1024
_RESPONSE_TITLE_FIELDS = ("message", "answer", "summary", "text")
_OUTCOME_STAGES = {
    "provider_turn": "제공자 대화", "turn": "네이티브 대화", "submit": "요청 제출",
    "receive": "응답 수신", "response_validation": "응답 검증",
    "provider_rpc": "제공자 RPC", "provider_notification": "제공자 알림",
}


def _short_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    title = " ".join("".join(char if char.isprintable() else " " for char in value[:512]).split())
    return title if len(title) <= _TITLE_LENGTH else title[:_TITLE_LENGTH - 1].rstrip() + "…"


def _started_label(value: str | None) -> str:
    if value is None:
        return "시간 알 수 없음"
    try:
        return datetime.fromisoformat(value).isoformat(sep=" ", timespec="seconds").replace("+00:00", " UTC")
    except ValueError:
        return "시간 사용 불가"


def entry_payload(entry: HistoryEntry) -> dict[str, object]:
    """Keep stable query identities alongside human-readable state labels."""
    legacy = entry.sequence is None
    if legacy:
        recording = "이전 형식의 세부 정보 없음"
    elif entry.status == "in_progress":
        recording = "기록 진행 중"
    else:
        recording = "기록됨" if entry.recording_complete else "기록 불완전"
    values = asdict(entry)
    values.pop("missing_requested_fields")
    return {
        **values,
        "agent_label": AGENT_LABELS[entry.agent_id],
        "display_title": _short_title(entry.title) or ACTIVITY_LABELS[entry.activity],
        "activity_label": ACTIVITY_LABELS[entry.activity],
        "status_label": STATUS_LABELS.get(entry.status, entry.status),
        "transmission_label": TRANSMISSION_LABELS[entry.transmission],
        "acceptance_label": ACCEPTANCE_LABELS[entry.acceptance],
        "recording_label": recording,
        "started_label": _started_label(entry.started_at),
        "group_label": entry.group_title or entry.group_id or "대화 없음",
    }


def _read_issue_payload(issue: HistoryReadIssue) -> dict[str, object]:
    return {**asdict(issue), "message": _READ_ISSUE_LABELS.get(issue.code, "이력 세부 정보 사용 불가")}


def page_payload(page: HistoryPage) -> dict[str, object]:
    return {
        "entries": [entry_payload(entry) for entry in page.entries],
        "next_cursor": page.next_cursor,
        "read_issues": [_read_issue_payload(issue) for issue in page.read_issues],
        "has_records": page.has_records,
        "recording_unavailable": page.recording_unavailable,
    }


def _literal(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(", ", ": "),
    )
    # Preserve valid text and make an isolated surrogate visible as a literal escape.
    return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


_TRANSCRIPT_FIELD_LABELS = {
    "purpose": "목적", "question": "질문", "mode": "문서 모드", "sources": "참고 자료",
    "target_path": "대상 경로", "target_range": "대상 범위", "expected_sha256": "예상 SHA-256",
    "prior_review_id": "이전 검토 ID", "writer_task": "작가 작업", "warnings": "경고",
    "answer": "답변", "answer_id": "답변 ID", "focus": "집중 항목", "reevaluate": "재평가",
    "selected_answers": "선택한 답변", "directive": "지시", "target": "대상", "previous": "이전 값",
    "text": "본문", "source_scope": "참고 자료 범위", "source_permissions": "참고 자료 권한",
    "previous_revision": "이전 버전", "read_sources": "읽은 참고 자료",
}


def _record_text(values: dict[str, object], *, transcript: bool = False) -> str:
    if transcript:
        return "\n\n".join(
            f"{_TRANSCRIPT_FIELD_LABELS.get(name, '필드: ' + name)}\n{_literal(value)}"
            for name, value in values.items()
        )
    return "\n\n".join(f"{name.replace('_', ' ').capitalize()}\n{_literal(value)}" for name, value in values.items())


_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\[\s\S])*(?:"|\\?\Z)|[{}\[\],:]|[^"{}\[\],: \t\r\n]+')
_HISTORY_ITEM_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_TRUNCATED_NUMBER = re.compile(r"(?:^|[,\[:])[ \t\r\n]*-?(?:0|[1-9][0-9]*)(?:\.|(?:\.[0-9]+)?[eE][+-]?)\Z")
_TRUNCATED_UNICODE = re.compile(r"u[0-9a-fA-F]{0,4}\Z")
_TRANSPORT_FIELDS = {
    "prompt": {"text": {"user_request": {}}, "schema": {}},
    "tool_call": {"arguments": {}, "input": {}},
    "tool_result": {"output": {}},
}


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values: dict[str, object] = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Duplicate JSON field")
        values[key] = value
    return values


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def _is_json_document(value: str, *, partial: bool = False) -> bool:
    if not value.lstrip().startswith(("{", "[")):
        return False
    try:
        json.loads(value, object_pairs_hook=_unique_object, parse_constant=_reject_constant,
                   parse_int=str, parse_float=str)
    except json.JSONDecodeError as error:
        if not partial:
            return False
        tail = value[error.pos:]
        return (
            not tail
            or error.msg.startswith("Unterminated string")
            or (error.msg == "Invalid \\uXXXX escape" and _TRUNCATED_UNICODE.fullmatch(tail) is not None)
            or (error.msg == "Expecting value" and (tail == "-" or any(word.startswith(tail) for word in ("true", "false", "null"))))
            or (error.msg == "Expecting ',' delimiter" and tail in (".", "e", "E", "e+", "e-", "E+", "E-")
                and _TRUNCATED_NUMBER.search(value) is not None)
        )
    except (ValueError, RecursionError):
        return False
    return True


def _format_json_tokens(value: str, maximum: int, fields: dict, *, initial_depth: int = 0) -> str | None:
    # The caller validates a complete document or a plausible acquired prefix.
    # Preserve ordinary tokens, expanding only the explicitly identified
    # transport envelopes. A writer's JSON-looking prose stays a string.
    output = StringIO()
    containers: list[str] = []
    allowed: list[dict] = []
    keys: list[str | None] = []
    previous = ""
    for match in _JSON_TOKEN.finditer(value):
        token = match.group()
        prefix = ""
        if token in ("}", "]"):
            if not containers or containers[-1] != ("{" if token == "}" else "["):
                return None
            containers.pop()
            allowed.pop()
            keys.pop()
            if previous not in ("{", "["):
                prefix = "\n" + "  " * (initial_depth + len(containers))
        elif previous in ("{", "[", ","):
            prefix = "\n" + "  " * (initial_depth + len(containers))

        part = ": " if token == ":" else token
        child = allowed[-1].get(keys[-1], {}) if containers and previous == ":" else {}
        if token.startswith('"') and allowed and allowed[-1]:
            if previous in ("{", ",") and containers[-1] == "{":
                keys[-1] = json.loads(token)
            elif previous == ":" and keys[-1] in allowed[-1]:
                decoded = json.loads(token)
                if _is_json_document(decoded):
                    nested = _format_json_tokens(decoded, maximum - output.tell() - len(prefix), child,
                                                 initial_depth=initial_depth + len(containers))
                    if nested is not None:
                        part = nested
        if token in ("{", "["):
            allowed.append((fields if not containers else child) if token == "{" else {})
            keys.append(None)
            containers.append(token)
        if output.tell() + len(prefix) + len(part) > maximum:
            return None
        output.write(prefix)
        output.write(part)
        previous = token
    return output.getvalue()


def _display_json(value: str, *, partial: bool = False, fields: dict | None = None) -> tuple[str, bool]:
    if not _is_json_document(value, partial=partial):
        return _literal(value), False
    # Bound indentation and nested-document expansion. Fall back to the acquired
    # text at full length rather than dropping any recorded content.
    maximum = max(len(value), min(8 * 1024 * 1024, max(64 * 1024, len(value) * 8)))
    formatted = _format_json_tokens(value, maximum, fields or {})
    return _literal(value if formatted is None else formatted), True


def _exchange_projection(kind: str, content: dict[str, object]) -> tuple[str, str, bool]:
    value = content.get("text")
    if kind in ("raw_response", "agent_message") and isinstance(value, str):
        original = _literal(value) if len(content) == 1 else _literal(content)
        text, is_json = _display_json(value)
        return original, text, is_json
    if kind not in _TRANSPORT_FIELDS:
        original = _record_text(content)
        return original, original, False
    # A sole text field is the message itself; multiple input fields make one
    # event document with its structured input, output and metadata together.
    sole_text = len(content) == 1 and isinstance(value, str)
    original = _literal(value) if sole_text else _literal(content)
    fields = _TRANSPORT_FIELDS[kind]
    text, is_json = _display_json(original, fields=fields.get("text", {}) if sole_text else fields)
    return original, text, is_json


def _response_groups(detail: HistoryDetail) -> dict[int, tuple[HistoryEvent, ...]]:
    """Map one message anchor to its verified fragment ordinals within this record."""
    # Recorded message events have an item ID but no turn ID. Multiple observed
    # turn starts in one record make the association ambiguous.
    turns = [event.ordinal for event in detail.events if event.kind == "turn_started"]
    if len(turns) > 1 or (turns and (type(turns[0]) is not int or turns[0] < 0)):
        return {}
    items: dict[str, list[HistoryEvent]] = {}
    for event in detail.events:
        if event.kind not in ("agent_message_delta", "agent_message", "raw_response"):
            continue
        item_id = event.content.get("item_id")
        if type(item_id) is str and _HISTORY_ITEM_ID.fullmatch(item_id):
            items.setdefault(item_id, []).append(event)

    groups = {}
    for events in items.values():
        fragments = tuple(event for event in events if event.kind == "agent_message_delta")
        if not fragments:
            continue
        if any(type(event.ordinal) is not int or event.ordinal < 0
               or type(event.content.get("text")) is not str for event in events):
            continue
        if turns and any(event.ordinal <= turns[0] for event in events):
            continue
        if any(left.ordinal >= right.ordinal for left, right in zip(events, events[1:])):
            continue
        if any(fragment.content.get("partial") is not True for fragment in fragments):
            continue
        if len(events) == len(fragments):
            anchor = fragments[0]
        elif (len(events) == len(fragments) + 1 and events[-1].kind != "agent_message_delta"
              and events[-1].content.get("partial") is not True):
            anchor = events[-1]
        else:
            continue
        groups[anchor.ordinal] = fragments
    return groups


def _response_title(value: object, *, partial: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    partial = partial or len(value) > _TITLE_DOCUMENT_CHARS
    value = value[:_TITLE_DOCUMENT_CHARS]
    if not value.lstrip().startswith(("{", "[")):
        title = _short_title(value)
        return title if any(char.isalnum() for char in title) else ""
    if not value.lstrip().startswith("{") or not _is_json_document(value, partial=partial):
        return ""

    candidates = {}
    depth = 0
    previous = ""
    key = None
    for match in _JSON_TOKEN.finditer(value):
        token = match.group()
        if depth == 1 and token.startswith('"'):
            if previous in ("{", ","):
                try:
                    key = json.loads(token)
                except ValueError:
                    break
            elif previous == ":" and key in _RESPONSE_TITLE_FIELDS:
                try:
                    observed = json.loads(token)
                except ValueError:
                    observed = token[1:] if partial else ""
                candidate = _short_title(observed)
                if candidate:
                    candidates[key] = candidate
                    if key == "message":
                        return candidate
        if token in ("{", "["):
            depth += 1
        elif token in ("}", "]"):
            depth -= 1
        previous = token
    return next((candidates[key] for key in _RESPONSE_TITLE_FIELDS if key in candidates), "")


def _fragment_prefix(fragments: tuple[HistoryEvent, ...]) -> str:
    parts = []
    remaining = _TITLE_DOCUMENT_CHARS
    for fragment in fragments:
        if not remaining:
            break
        text = fragment.content["text"][:remaining]
        parts.append(text)
        remaining -= len(text)
    return "".join(parts)


def _event_title(detail: HistoryDetail, event: HistoryEvent, label: str,
                 fragments: tuple[HistoryEvent, ...] = ()) -> str:
    content = event.content
    kind = event.kind
    agent = AGENT_LABELS[detail.entry.agent_id]
    request = _short_title(detail.entry.title)
    title = label
    if kind == "instructions":
        title = f"{agent}: {'상속된 지침' if content.get('inherited') is True else '역할 지침'}"
    elif kind == "prompt":
        title = request or label
    elif kind == "turn_submit_attempt":
        title = f"요청 전송 대상 {agent}"
    elif kind == "turn_started":
        title = f"제공자 접수: {agent} 요청"
    elif kind in ("raw_response", "agent_message", "agent_message_delta"):
        partial = kind == "agent_message_delta" and bool(fragments)
        if partial:
            title = _response_title(_fragment_prefix(fragments), partial=True) or (f"부분 응답 대상 {request}" if request else label)
        elif kind != "agent_message_delta":
            title = _response_title(content.get("text")) or (f"응답 대상 {request}" if request else label)
    elif kind == "outcome":
        if content.get("outcome") == "timeout":
            title = label
        else:
            stage = _short_title(content.get("stage"))
            status = _short_title(content.get("status")) or _short_title(content.get("outcome"))
            title = ": ".join(filter(None, (_OUTCOME_STAGES.get(stage, stage or "기록된 작업"),
                                              STATUS_LABELS.get(status, status))))
    elif kind == "tool_call":
        name = _short_title(content.get("name")) or _short_title(content.get("tool"))
        title = f"요청됨 {name}" if name else label
    elif kind == "tool_result":
        name = _short_title(content.get("name")) or _short_title(content.get("tool"))
        call = content.get("call_id")
        if not name and type(call) is str and call and type(event.ordinal) is int:
            matching = [item for item in detail.events if item.kind == "tool_call" and item.content.get("call_id") == call
                        and type(item.ordinal) is int and item.ordinal < event.ordinal]
            if len(matching) == 1:
                name = _short_title(matching[0].content.get("name")) or _short_title(matching[0].content.get("tool"))
        title = f"결과 {name}" if name else label
    elif kind in ("host_snapshot", "source_read", "source_delivery", "source_reused", "tool_return"):
        path = _short_title(content.get("path"))
        if path:
            range_key = "requested_range" if content.get("status") == "denied" else "line_range"
            title = f"{path}: {_range_label(content, range_key)}"
        elif kind == "tool_return" and (transport := _short_title(content.get("transport"))):
            title = f"{transport}: {_short_title(content.get('status')) or label}"
    elif kind == "thread_configuration":
        title = ", ".join(filter(None, (_short_title(content.get("model")),
                                         _short_title(content.get("model_provider")),
                                         _short_title(content.get("effort"))))) or label
    elif kind == "model_rerouted":
        before = _short_title(content.get("from_model"))
        after = _short_title(content.get("to_model"))
        if before and after:
            title = f"{before} → {after}"
    return _short_title(title) or label


def _exchange_direction(event: HistoryEvent, partial: bool) -> str | None:
    """Classify recorded model-visible traffic without inferring delivery."""
    if event.kind in ("prompt", "tool_result") or (event.kind == "instructions" and event.content.get("inherited") is False):
        return "input"
    if event.kind in ("raw_response", "agent_message", "tool_call") or partial:
        return "output"
    return None


def _exchange_rows(detail: HistoryDetail, evidence: EvidenceByRead) -> tuple[
    list[dict[str, object]], list[dict[str, object]], list[dict[str, object]],
]:
    groups = _response_groups(detail)
    hidden = {fragment.ordinal for anchor, fragments in groups.items()
              for fragment in fragments if fragment.ordinal != anchor}
    rows = []
    model_exchanges = []
    execution_events = []
    for event in detail.events:
        if event.ordinal in hidden:
            continue
        fragments = groups.get(event.ordinal, ())
        partial = event.kind == "agent_message_delta" and bool(fragments)
        label = "부분 응답" if partial else _event_label(event, evidence)
        row = {"ordinal": event.ordinal, "kind": event.kind,
               "label": label, "title": _event_title(detail, event, label, fragments)}
        rows.append(row)
        direction = _exchange_direction(event, partial)
        if direction is not None:
            model_exchanges.append({**row, "direction": direction})
        else:
            execution_events.append(row)
    return rows, model_exchanges, execution_events


def _message_payload(event: HistoryEvent, text: str, label: str, is_json: bool,
                     fragments: tuple[HistoryEvent, ...]) -> dict[str, object] | None:
    if not fragments:
        return None
    partial = event.kind == "agent_message_delta"
    original = event.content["text"]
    if partial:
        label = "부분 응답"
        original = "".join(fragment.content["text"] for fragment in fragments)
        text, is_json = _display_json(original, partial=True)
    return {"label": label, "text": text, "is_json": is_json,
            "original_text": _literal(original), "original_is_json": _is_json_document(original, partial=partial),
            "fragments": [
        {"ordinal": fragment.ordinal, "label": EVENT_LABELS[fragment.kind]} for fragment in fragments
    ]}


def recorded_read_identity(content: dict[str, object]) -> ReadIdentity | None:
    """Return the complete source identity shared by one stored read and its witness."""
    execution_id, read_id, path, sha256, selected_sha256 = (content.get(name) for name in (
        "execution_id", "read_id", "path", "sha256", "selected_sha256",
    ))
    if not all(type(value) is str and value for value in (execution_id, read_id, path, sha256, selected_sha256)):
        return None
    if "line_range" not in content:
        return None
    span = content["line_range"]
    if span is not None and (
        type(span) is not list or len(span) != 2 or any(type(line) is not int for line in span)
        or not 1 <= span[0] <= span[1]
    ):
        return None
    return execution_id, read_id, path, sha256, selected_sha256, (span[0], span[1]) if span is not None else None


def receipt_read_identity(receipt: NativeReadReceipt) -> ReadIdentity:
    span = receipt.line_range
    return (
        receipt.execution_id, receipt.read_id, receipt.path, receipt.source_sha256, receipt.selected_sha256,
        (span.start, span.end) if span is not None else None,
    )


def _read_evidence(detail: HistoryDetail) -> EvidenceByRead:
    entry = detail.entry
    unconfirmed = {
        issue.section for issue in detail.read_issues
        if issue.record_id == entry.record_id and issue.code == "unconfirmed_publication"
    }
    evidence: EvidenceByRead = {}
    for event in detail.events:
        if event.ordinal is None or f"event:{event.ordinal}" in unconfirmed:
            continue
        content = event.content
        if entry.provider == "codex" and event.kind == "source_delivery":
            response_id = content.get("response_id")
            if not isinstance(response_id, str) or not response_id:
                continue
            state: SourceEvidence = "model_delivery"
        elif entry.provider == "antigravity" and event.kind == "source_read" and content.get("evidence") == "acp_same_turn":
            if (type(content.get("prompt_rpc_id")) is not int
                    or not all(isinstance(value, str) and value for value in (content.get("session_id"), content.get("message_id")))):
                continue
            state = "acp_same_turn"
        else:
            continue
        key = recorded_read_identity(content)
        if key is not None:
            evidence[key] = state
    return evidence


def advisory_read_evidence(
    read_history: Callable[[str], HistoryDetail], record_id: object, request_id: str | None, agent_id: str,
    *, conversation_id: str | None = None,
) -> EvidenceByRead:
    """Find evidence only on the saved record belonging to the displayed Advice request."""
    if not isinstance(record_id, str) or not record_id or not request_id:
        return {}
    try:
        detail = read_history(record_id)
    except (OSError, RuntimeError, ValueError):
        return {}
    entry = detail.entry
    if (entry.record_id != record_id or (entry.request_id or entry.command_id) != request_id
            or entry.status != "completed" or not entry.recording_complete
            or entry.agent_id != agent_id or entry.activity not in ("ask", "review")
            or (conversation_id is not None and entry.conversation_id != conversation_id)):
        return {}
    return _read_evidence(detail)


def _event_evidence(event: HistoryEvent, evidence: EvidenceByRead) -> SourceEvidence:
    if event.kind not in ("tool_return", "source_read", "source_delivery") or event.content.get("status") == "denied":
        return "unverified"
    key = recorded_read_identity(event.content)
    return evidence.get(key, "unverified") if key is not None else "unverified"


def _event_label(event: HistoryEvent, evidence: EvidenceByRead) -> str:
    if event.kind == "tool_return" and event.content.get("status") == "denied":
        return "도구 반환: 거부됨"
    if event.kind == "host_snapshot" and event.content.get("kind") == "virtual_outline":
        return "개요 스냅샷 준비"
    if event.kind in ("tool_return", "source_read", "source_delivery"):
        state = _event_evidence(event, evidence)
        if event.kind == "source_delivery":
            return EVENT_LABELS[event.kind] if state == "model_delivery" else "자료 전달 기록"
        if state == "acp_same_turn" and event.kind == "source_read":
            return EVENT_LABELS[event.kind]
        legacy = "전달 확인" if state == "model_delivery" else "전달 미확인"
        return f"{EVENT_LABELS[event.kind]}: {legacy}"
    if event.kind == "outcome" and event.content.get("outcome") == "timeout":
        return "응답 시간 초과"
    if event.kind == "instructions" and event.content.get("inherited") is True:
        return "상속된 역할 지침"
    if (event.kind == "thread_configuration" and event.content.get("source") == "session/update"
            and event.content.get("model_provider") == "antigravity"):
        return "전송 후 관찰한 ACP 설정"
    if event.kind == "thread_configuration" and event.content.get("inherited") is True:
        return "상속된 보고된 설정"
    return EVENT_LABELS[event.kind]


def _range_label(content: dict[str, object], key: str) -> str:
    if key not in content:
        return "범위 사용 불가"
    span = content[key]
    if span is None:
        return "전체 문서"
    if type(span) is list and len(span) == 2 and all(type(line) is int for line in span):
        return f"줄 {span[0]}–{span[1]}"
    return "범위 사용 불가"


def _reference_evidence(detail: HistoryDetail, evidence: EvidenceByRead) -> list[dict[str, object]]:
    references = []
    request = detail.request or {}
    sources = request.get("sources")
    if isinstance(sources, list):
        for source in sources:
            if type(source) is dict and type(source.get("path")) is str:
                virtual = source.get("kind") == "virtual_outline"
                references.append({"path": source["path"], "line_range": source.get("line_range"),
                                   "range_label": _range_label(source, "line_range"),
                                   "sha256": source.get("sha256") if virtual else None,
                                   "label": "허용된 개요 참조" if virtual else "선택한 참고 자료",
                                   "evidence": "unverified", "ordinal": None})
    target = request.get("target_path")
    if type(target) is str:
        references.append({"path": target, "line_range": request.get("target_range"),
                           "range_label": _range_label(request, "target_range"),
                           "sha256": request.get("expected_sha256"), "label": "선택한 검토 대상",
                           "evidence": "unverified", "ordinal": None})
    for event in detail.events:
        if event.kind not in ("host_snapshot", "tool_return", "source_read", "source_delivery", "source_reused"):
            continue
        content = event.content
        if type(content.get("path")) is str:
            range_key = "requested_range" if content.get("status") == "denied" else "line_range"
            references.append({
                "path": content["path"], "line_range": content.get(range_key), "sha256": content.get("sha256"),
                "range_label": _range_label(content, range_key),
                "label": _event_label(event, evidence), "ordinal": event.ordinal,
                "evidence": _event_evidence(event, evidence),
            })
    records = (detail.response or {}).get("read_sources")
    if isinstance(records, list):
        for record in records:
            if type(record) is not dict or type(record.get("path")) is not str or record.get("cited") is not True:
                continue
            key = recorded_read_identity(record)
            references.append({
                "path": record["path"], "line_range": record.get("line_range"), "sha256": record.get("sha256"),
                "range_label": _range_label(record, "line_range"), "label": "인용한 자료", "ordinal": None,
                "evidence": evidence.get(key, "unverified") if key is not None else "unverified",
            })
    return references


def _execution_metadata(detail: HistoryDetail) -> list[dict[str, str]]:
    entry = detail.entry
    unknown = "미확인"

    def requested(value: str | None, name: str) -> str:
        if value is None and entry.provider and name not in entry.missing_requested_fields:
            return "제공자 기본값(요청됨)"
        return value or unknown

    elapsed = unknown
    if entry.elapsed_seconds is not None:
        elapsed = "< 0.001 s" if 0 < entry.elapsed_seconds < 0.001 else f"{entry.elapsed_seconds:.3f} s"
    rows = [
        ("요청한 제공자(Story)", entry.provider or unknown),
        ("요청한 모델", requested(entry.model, "model")),
        ("요청한 추론 수준", requested(entry.effort, "effort")),
        ("응답 제한 시간", f"{entry.timeout_seconds} s" if entry.timeout_seconds is not None else unknown),
        ("로컬 소요 시간(호출)", elapsed),
    ]
    if entry.language is not None:
        rows.append(("언어", entry.language))

    reported = {"model_provider": unknown, "model": unknown, "effort": unknown}
    reroute = "관련 모델 전환 기록 없음"
    reroutes = 0
    for event in detail.events:
        content = event.content
        source = content.get("source")
        if event.kind == "thread_configuration" and (
            source in ("thread/start", "thread/settings/updated")
            or (source in ("session/new", "session/set_config_option", "session/update")
                and content.get("model_provider") == "antigravity")
        ):
            provenance = source + (", 상속됨" if content.get("inherited") is True else "")
            if source == "session/update":
                provenance += ", 전송 후 관찰"
            for key in reported:
                if key == "effort" and source == "session/update":
                    selector = content.get("effort_selector")
                    if selector == "absent":
                        reported[key] = f"추론 수준 선택 항목 없음 ({provenance})"
                        continue
                    if selector == "unknown":
                        reported[key] = f"미확인 ({provenance})"
                        continue
                redacted = content.get("redacted_fields")
                if (source == "session/update" and type(redacted) is list
                        and key in redacted):
                    reported[key] = f"미확인(값 표시 제한, {provenance})"
                    continue
                value = content.get(key)
                if type(value) is str and value:
                    reported[key] = f"{_literal(value)} ({provenance})"
                elif key == "effort" and key in content and value is None:
                    reported[key] = f"미지정(보고된 null, {provenance})"
        elif event.kind == "model_rerouted" and source == "model/rerouted":
            previous, current = content.get("from_model"), content.get("to_model")
            if type(previous) is str and type(current) is str and previous and current:
                reroutes += 1
                reroute = f"{_literal(previous)} → {_literal(current)} ({source})"
    if reroutes > 1:
        reroute += f" (기록된 변경 {reroutes}개, 실행 세부 정보 참고)"
    rows.extend((
        ("마지막으로 보고된 스레드 모델 제공자", reported["model_provider"]),
        ("마지막으로 보고된 스레드 모델", reported["model"]),
        ("마지막으로 보고된 스레드 추론 수준", reported["effort"]),
        ("마지막으로 보고된 모델 전환", reroute),
        ("상위 모델 및 추론 수준", unknown),
    ))
    return [{"label": label, "value": _literal(value)} for label, value in rows]


def plot_response_payload(phase: str, guidance: OutlineGuidance) -> dict[str, object]:
    """Project one accepted live Plot result independently of optional History."""
    return {
        "response_id": guidance.response_id,
        "record_id": guidance.response_record_id,
        "phase": "outline_" + phase,
        **({"review_kind": "full-review"} if phase == "review" else {}),
        **({"review_kind": "applied-review"} if phase == "applied-review" else {}),
        "message": guidance.message,
        "question": guidance.question,
        "response": "\n".join(filter(None, (guidance.message, guidance.question))),
        "response_metadata": response_metadata_payload(guidance.response_metadata),
        **({"review": guidance.review.payload()} if phase == "review" and guidance.review is not None else {}),
    }


def _displayed_parts(response: dict[str, object]) -> tuple[str | None, str | None]:
    displayed = response.get("displayed")
    message = displayed.get("message") if isinstance(displayed, dict) else response.get("text")
    question = displayed.get("question") if isinstance(displayed, dict) else None
    return message if isinstance(message, str) else None, question if isinstance(question, str) else None


def _displayed_response_metadata(
    detail: HistoryDetail, message: str | None, question: str | None,
) -> dict[str, str] | None:
    if detail.entry.status != "completed" or not any(part and part.strip() for part in (message, question)):
        return None
    if is_local_outline_display(detail.entry.activity, detail.response or {}, message, question):
        return None
    return response_metadata_payload(detail.response_metadata)


def outline_dialogue_turn(
    detail: HistoryDetail, *, work_key: str | None = None,
    plot_accepted: bool | None = None, proposal_id: str | None = None,
    accepted_work_key: str | None = None, repeat_author: bool = False,
) -> dict[str, object]:
    """Project one exact recorded outline turn without inferring proposal identity."""
    request, response = detail.request or {}, detail.response or {}
    author = request.get("answer") or request.get("directive")
    message, question = _displayed_parts(response)
    action = request.get("action")
    action_kind = action.get("kind") if isinstance(action, dict) else None
    action_proposal = action.get("proposal_id") if isinstance(action, dict) else None
    timeout = next((event.content.get("message") for event in reversed(detail.events)
                    if event.kind == "outcome" and event.content.get("outcome") == "timeout"), None)
    displayed_response = "\n".join(filter(None, (message, question))) or None
    response_metadata = _displayed_response_metadata(detail, message, question)
    review_kind = None
    if detail.entry.agent_id == PLOT_ARCHITECT:
        if detail.entry.activity == "outline_applied-review" and request.get("purpose") == "applied-review":
            review_kind = "applied-review"
        elif detail.entry.activity == "outline_review" and request.get("purpose") == "review":
            review_kind = "full-review"
        elif detail.entry.activity == "outline_guide" and request.get("purpose") == "guide" and action_kind == "review_items":
            review_kind = "legacy-applied-review" if isinstance(action_proposal, str) else "item-review"
    accepted_key = accepted_work_key or work_key
    output_work_key = accepted_key if (
        review_kind is None and plot_accepted is True and response_metadata is not None and accepted_key is not None
        and accepted_key.startswith(("todo:", "scope:")) and accepted_key != "scope:overall"
    ) else None
    review = None
    applied_review = None
    review_accepted = plot_accepted is True and detail.entry.status == "completed"
    recorded_summary = (
        review_accepted and bool(message and message.strip()) and question is None
        and response.get("displayed_local_notice") is False
    )
    if review_kind == "full-review" and work_key == "evaluation" and recorded_summary:
        try:
            checked = decode_outline_full_review_display(
                response.get("outline_review_display"), detail.entry.record_id,
            )
            digest = (outline_review_request_sha256(request) if "sources" in request
                      else request.get("outline_draft_sha256"))
            if checked.outline_sha256 == digest:
                review = checked.payload()
        except ValueError:
            pass
    if review_kind == "full-review":
        review_accepted = review is not None or (
            work_key == "evaluation" and recorded_summary and "outline_review_display" not in response
        )
    elif review_kind in ("item-review", "legacy-applied-review"):
        review_accepted = work_key == "item-review" and recorded_summary
    elif review_kind == "applied-review":
        if review_accepted and isinstance(response.get("outline_applied_review"), dict):
            applied_review = response["outline_applied_review"]
        review_accepted = applied_review is not None
    return {
        "id": detail.entry.record_id, "work_key": work_key,
        "output_work_key": output_work_key,
        "text": author if not repeat_author and isinstance(author, str) else None,
        "response": displayed_response,
        "response_metadata": response_metadata,
        "message": message, "question": question,
        "error": display_notice(timeout) if isinstance(timeout, str) else None,
        "accepted": detail.entry.acceptance == "accepted" or plot_accepted is True,
        "plot_accepted": plot_accepted, "state": detail.entry.status,
        "phase": detail.entry.activity,
        "action": action_kind if isinstance(action_kind, str) else None,
        "action_proposal_id": action_proposal if isinstance(action_proposal, str) else None,
        "proposal_id": proposal_id,
        **({"review_kind": review_kind, "review_accepted": review_accepted} if review_kind is not None else {}),
        **({"review_notice": displayed_response}
           if review_kind is not None and response.get("displayed_local_notice") is True else {}),
        **({"review": review} if review is not None else {}),
        **({"applied_review": applied_review} if applied_review is not None else {}),
    }


def detail_payload(detail: HistoryDetail) -> dict[str, object]:
    """Describe the stored transcript and list exchange sections without copying their bodies."""
    transcript: list[dict[str, object]] = [
        {"label": "제출된 요청", "text": _record_text(detail.request, transcript=True)
         if detail.request is not None else "요청 세부 정보 사용 불가."},
    ]
    if detail.response is None:
        transcript.append({"label": "표시된 응답", "text": "기록된 표시 응답 없음."})
    else:
        displayed = detail.response.get("text")
        if isinstance(displayed, str):
            section: dict[str, object] = {"label": "표시된 응답", "text": _literal(displayed)}
            execution = _displayed_response_metadata(detail, *_displayed_parts(detail.response)) if displayed.strip() else None
            if execution is not None:
                section["response_metadata"] = execution
            transcript.append(section)
            metadata = {name: value for name, value in detail.response.items()
                        if name not in ("text", "history_record_id", "outline_review_display")}
            sources = metadata.get("read_sources")
            if isinstance(sources, list):
                metadata["read_sources"] = [
                    {name: item[name] for name in ("path", "line_range", "sha256", "cited") if name in item}
                    for item in sources if type(item) is dict
                ]
            if metadata:
                transcript.append({"label": "응답 세부 정보", "text": _record_text(metadata, transcript=True)})
        else:
            transcript.append({"label": "기록된 응답", "text": _record_text(detail.response, transcript=True)})
    for event in detail.events:
        if event.kind == "outcome" and event.content.get("outcome") == "timeout":
            message = event.content.get("message")
            if isinstance(message, str):
                transcript.append({"label": "기록된 결과", "text": _literal(message)})
    evidence = _read_evidence(detail)
    events, model_exchanges, execution_events = _exchange_rows(detail, evidence)
    return {
        "entry": entry_payload(detail.entry),
        "execution_metadata": _execution_metadata(detail),
        "transcript": transcript,
        "events": events,
        "model_exchanges": model_exchanges,
        "execution_events": execution_events,
        "reference_evidence": _reference_evidence(detail, evidence),
        "related_entries": [entry_payload(entry) for entry in detail.related_entries],
        "disposition": asdict(detail.disposition) if detail.disposition is not None else None,
        "authoritative_state": detail.authoritative_state,
        "read_issues": [_read_issue_payload(issue) for issue in detail.read_issues],
    }


def event_payload(detail: HistoryDetail, ordinal: int) -> dict[str, object]:
    """Reveal the exact selected event by its persisted ordinal, even when other sections were lost."""
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError("이력의 통신 내역을 선택하세요.")
    event = next((item for item in detail.events if item.ordinal == ordinal), None)
    if event is None:
        raise ValueError("선택한 통신 내역을 사용할 수 없습니다.")
    label = _event_label(event, _read_evidence(detail))
    fragments = _response_groups(detail).get(event.ordinal, ())
    display_label = "부분 응답" if event.kind == "agent_message_delta" and fragments else label
    original_text, text, is_json = _exchange_projection(event.kind, event.content)
    return {
        "ordinal": event.ordinal, "kind": event.kind, "label": label,
        "title": _event_title(detail, event, display_label, fragments),
        "text": text, "content": event.content, "is_json": is_json,
        "original_text": original_text if original_text != text else None,
        "original_is_json": _is_json_document(original_text),
        "message": _message_payload(event, text, label, is_json, fragments),
    }


def warning_payload(warnings: tuple[HistoryWarning, ...]) -> list[dict[str, object]]:
    return [{**asdict(warning), "message": WARNING_LABELS[warning.code]} for warning in warnings]


def warning_text(warnings: tuple[HistoryWarning, ...]) -> str:
    return " ".join(dict.fromkeys(WARNING_LABELS[warning.code] for warning in warnings))
