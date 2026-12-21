"""Inert display data for both writing-session history browsers."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import datetime
from io import StringIO

from .agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from .writing_history import HistoryDetail, HistoryEntry, HistoryEvent, HistoryPage, HistoryReadIssue, HistoryWarning


AGENT_LABELS = {
    LEAD_ORCHESTRATOR: "Lead Orchestrator", PLOT_ARCHITECT: "Plot Architect",
    CHARACTER_CUSTODIAN: "Character Custodian", EXECUTION_SPECIALIST: "Execution Specialist",
}
ACTIVITY_LABELS = {
    "ask": "Ask", "review": "Review", "workflow_advice": "Lead warning",
    "outline_guide": "Outline guide", "outline_placement": "Outline placement",
    "outline_edit": "Outline edit", "outline_transform": "Outline transform",
}
STATUS_LABELS = {
    "completed": "Completed", "failed": "Failed", "cancelled": "Cancelled",
    "interrupted": "Interrupted", "in_progress": "In progress", "reserved": "Pending preparation",
    "submitted": "Submitted · result pending", "unsent": "Unsent",
}
TRANSMISSION_LABELS = {
    "not_sent": "Not sent", "unknown": "Transmission unconfirmed", "handed_off": "Handed to transport",
}
ACCEPTANCE_LABELS = {
    "not_applicable": "Not applicable", "unknown": "Acceptance unconfirmed", "accepted": "Accepted by provider",
}
EVENT_LABELS = {
    "instructions": "Role instructions", "prompt": "Submitted prompt", "tool_call": "Tool call",
    "tool_result": "Model tool result observed", "source_read": "Matched source frame",
    "raw_response": "Raw response", "outcome": "Observed outcome", "turn_started": "Provider accepted turn",
    "agent_message": "Agent message", "agent_message_delta": "Response fragment",
    "recording_error": "Recording error", "turn_submit_attempt": "Transmission attempted",
    "host_snapshot": "Host read snapshot", "tool_return": "Tool return observed",
    "source_delivery": "Source delivery confirmed",
    "thread_configuration": "Reported thread configuration",
    "model_rerouted": "Reported model reroute",
}
_READ_ISSUE_LABELS = {
    "unreadable_record": "Record unavailable", "unreadable_section": "Section unavailable",
    "unconfirmed_publication": "Publication unconfirmed",
}
_WARNING_LABELS = {
    "unavailable": "History recording unavailable.",
    "incomplete": "History recording incomplete.",
}
_TITLE_LENGTH = 80
_TITLE_DOCUMENT_CHARS = 256 * 1024
_RESPONSE_TITLE_FIELDS = ("message", "answer", "summary", "text")
_OUTCOME_STAGES = {
    "provider_turn": "Provider turn", "turn": "Native turn", "submit": "Request submission",
    "receive": "Response receipt", "response_validation": "Response validation",
    "provider_rpc": "Provider RPC", "provider_notification": "Provider notification",
}


def _short_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    title = " ".join("".join(char if char.isprintable() else " " for char in value[:512]).split())
    return title if len(title) <= _TITLE_LENGTH else title[:_TITLE_LENGTH - 1].rstrip() + "…"


def _started_label(value: str | None) -> str:
    if value is None:
        return "Time unknown"
    try:
        return datetime.fromisoformat(value).isoformat(sep=" ", timespec="seconds").replace("+00:00", " UTC")
    except ValueError:
        return "Time unavailable"


def entry_payload(entry: HistoryEntry) -> dict[str, object]:
    """Keep stable query identities alongside human-readable state labels."""
    legacy = entry.sequence is None
    if legacy:
        recording = "Legacy details unavailable"
    elif entry.status == "in_progress":
        recording = "Recording in progress"
    else:
        recording = "Recorded" if entry.recording_complete else "Recording incomplete"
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
        "group_label": entry.group_title or entry.group_id or "No conversation",
    }


def _read_issue_payload(issue: HistoryReadIssue) -> dict[str, object]:
    return {**asdict(issue), "message": _READ_ISSUE_LABELS.get(issue.code, "History detail unavailable")}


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


def _record_text(values: dict[str, object]) -> str:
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
        title = f"{agent} · {'Inherited instructions' if content.get('inherited') is True else 'Role instructions'}"
    elif kind == "prompt":
        title = request or label
    elif kind == "turn_submit_attempt":
        title = f"Send request to {agent}"
    elif kind == "turn_started":
        title = f"Provider accepted {agent} request"
    elif kind in ("raw_response", "agent_message", "agent_message_delta"):
        partial = kind == "agent_message_delta" and bool(fragments)
        if partial:
            title = _response_title(_fragment_prefix(fragments), partial=True) or (f"Partial response to {request}" if request else label)
        elif kind != "agent_message_delta":
            title = _response_title(content.get("text")) or (f"Response to {request}" if request else label)
    elif kind == "outcome":
        if content.get("outcome") == "timeout":
            title = label
        else:
            stage = _short_title(content.get("stage"))
            status = _short_title(content.get("status")) or _short_title(content.get("outcome"))
            title = " · ".join(filter(None, (_OUTCOME_STAGES.get(stage, stage or "Recorded operation"),
                                              STATUS_LABELS.get(status, status))))
    elif kind == "tool_call":
        name = _short_title(content.get("name")) or _short_title(content.get("tool"))
        title = f"Requested {name}" if name else label
    elif kind == "tool_result":
        name = _short_title(content.get("name")) or _short_title(content.get("tool"))
        call = content.get("call_id")
        if not name and type(call) is str and call and type(event.ordinal) is int:
            matching = [item for item in detail.events if item.kind == "tool_call" and item.content.get("call_id") == call
                        and type(item.ordinal) is int and item.ordinal < event.ordinal]
            if len(matching) == 1:
                name = _short_title(matching[0].content.get("name")) or _short_title(matching[0].content.get("tool"))
        title = f"Result of {name}" if name else label
    elif kind in ("host_snapshot", "source_read", "source_delivery", "tool_return"):
        path = _short_title(content.get("path"))
        if path:
            title = f"{path} · {_range_label(content, 'line_range')}"
        elif kind == "tool_return" and (transport := _short_title(content.get("transport"))):
            title = f"{transport} · {_short_title(content.get('status')) or label}"
    elif kind == "thread_configuration":
        title = " · ".join(filter(None, (_short_title(content.get("model")),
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


def _exchange_rows(detail: HistoryDetail, delivered: set[tuple[object, ...]]) -> tuple[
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
        label = "Partial response" if partial else _event_label(event, delivered)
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
        label = "Partial response"
        original = "".join(fragment.content["text"] for fragment in fragments)
        text, is_json = _display_json(original, partial=True)
    return {"label": label, "text": text, "is_json": is_json,
            "original_text": _literal(original), "original_is_json": _is_json_document(original, partial=partial),
            "fragments": [
        {"ordinal": fragment.ordinal, "label": EVENT_LABELS[fragment.kind]} for fragment in fragments
    ]}


def _delivery_key(event: HistoryEvent) -> tuple[object, ...] | None:
    content = event.content
    fields = tuple(content.get(name) for name in (
        "execution_id", "read_id", "path", "sha256", "selected_sha256",
    ))
    if not all(type(value) is str for value in fields):
        return None
    if "line_range" not in content:
        return None
    span = content.get("line_range")
    if span is not None and (type(span) is not list or len(span) != 2 or any(type(line) is not int for line in span)):
        return None
    return (*fields, tuple(span) if span is not None else None)


def _deliveries(detail: HistoryDetail) -> set[tuple[object, ...]]:
    return {key for event in detail.events if event.kind == "source_delivery"
            if (key := _delivery_key(event)) is not None}


def _event_label(event: HistoryEvent, delivered: set[tuple[object, ...]]) -> str:
    if event.kind == "tool_return" and event.content.get("status") == "denied":
        return "Tool return · denied"
    if event.kind in ("tool_return", "source_read"):
        confirmed = _delivery_key(event) in delivered
        state = "delivery confirmed" if confirmed else "delivery unconfirmed"
        return f"{EVENT_LABELS[event.kind]} · {state}"
    if event.kind == "outcome" and event.content.get("outcome") == "timeout":
        return "Response timed out"
    if event.kind == "instructions" and event.content.get("inherited") is True:
        return "Inherited role instructions"
    if event.kind == "thread_configuration" and event.content.get("inherited") is True:
        return "Inherited reported configuration"
    return EVENT_LABELS[event.kind]


def _range_label(content: dict[str, object], key: str) -> str:
    if key not in content:
        return "Range unavailable"
    span = content[key]
    if span is None:
        return "Whole document"
    if type(span) is list and len(span) == 2 and all(type(line) is int for line in span):
        return f"Lines {span[0]}–{span[1]}"
    return "Range unavailable"


def _reference_evidence(detail: HistoryDetail, delivered: set[tuple[object, ...]]) -> list[dict[str, object]]:
    references = []
    request = detail.request or {}
    sources = request.get("sources")
    if isinstance(sources, list):
        for source in sources:
            if type(source) is dict and type(source.get("path")) is str:
                references.append({"path": source["path"], "line_range": source.get("line_range"),
                                   "range_label": _range_label(source, "line_range"),
                                   "sha256": None, "label": "Selected reference", "ordinal": None})
    target = request.get("target_path")
    if type(target) is str:
        references.append({"path": target, "line_range": request.get("target_range"),
                           "range_label": _range_label(request, "target_range"),
                           "sha256": request.get("expected_sha256"), "label": "Selected review target", "ordinal": None})
    for event in detail.events:
        if event.kind not in ("host_snapshot", "tool_return", "source_read", "source_delivery"):
            continue
        content = event.content
        if type(content.get("path")) is str:
            references.append({
                "path": content["path"], "line_range": content.get("line_range"), "sha256": content.get("sha256"),
                "range_label": _range_label(content, "line_range"),
                "label": _event_label(event, delivered), "ordinal": event.ordinal,
            })
    return references


def _execution_metadata(detail: HistoryDetail) -> list[dict[str, str]]:
    entry = detail.entry
    unknown = "Unconfirmed"

    def requested(value: str | None, name: str) -> str:
        if value is None and entry.provider and name not in entry.missing_requested_fields:
            return "Provider default (requested)"
        return value or unknown

    elapsed = unknown
    if entry.elapsed_seconds is not None:
        elapsed = "< 0.001 s" if 0 < entry.elapsed_seconds < 0.001 else f"{entry.elapsed_seconds:.3f} s"
    rows = [
        ("Requested provider (Story)", entry.provider or unknown),
        ("Requested model", requested(entry.model, "model")),
        ("Requested reasoning effort", requested(entry.effort, "effort")),
        ("Response timeout", f"{entry.timeout_seconds} s" if entry.timeout_seconds is not None else unknown),
        ("Local elapsed (invocation)", elapsed),
    ]
    if entry.language is not None:
        rows.append(("Language", entry.language))

    reported = {"model_provider": unknown, "model": unknown, "effort": unknown}
    reroute = "No correlated reroute recorded"
    reroutes = 0
    for event in detail.events:
        content = event.content
        source = content.get("source")
        if event.kind == "thread_configuration" and source in ("thread/start", "thread/settings/updated"):
            provenance = source + (", inherited" if content.get("inherited") is True else "")
            for key in reported:
                value = content.get(key)
                if type(value) is str and value:
                    reported[key] = f"{_literal(value)} ({provenance})"
                elif key == "effort" and key in content and value is None:
                    reported[key] = f"Unspecified (reported null, {provenance})"
        elif event.kind == "model_rerouted" and source == "model/rerouted":
            previous, current = content.get("from_model"), content.get("to_model")
            if type(previous) is str and type(current) is str and previous and current:
                reroutes += 1
                reroute = f"{_literal(previous)} → {_literal(current)} ({source})"
    if reroutes > 1:
        reroute += f" · {reroutes} recorded changes · see Execution details"
    rows.extend((
        ("Last reported thread model provider", reported["model_provider"]),
        ("Last reported thread model", reported["model"]),
        ("Last reported thread reasoning effort", reported["effort"]),
        ("Last reported model reroute", reroute),
        ("Upstream model and reasoning effort", unknown),
    ))
    return [{"label": label, "value": _literal(value)} for label, value in rows]


def detail_payload(detail: HistoryDetail) -> dict[str, object]:
    """Describe the stored transcript and list exchange sections without copying their bodies."""
    transcript = [{"label": "Submitted request", "text": _record_text(detail.request)
                   if detail.request is not None else "Request detail unavailable."}]
    if detail.response is None:
        transcript.append({"label": "Displayed response", "text": "No recorded displayed response."})
    else:
        displayed = detail.response.get("text")
        if isinstance(displayed, str):
            transcript.append({"label": "Displayed response", "text": _literal(displayed)})
            metadata = {name: value for name, value in detail.response.items() if name != "text"}
            if metadata:
                transcript.append({"label": "Response details", "text": _record_text(metadata)})
        else:
            transcript.append({"label": "Recorded response", "text": _record_text(detail.response)})
    for event in detail.events:
        if event.kind == "outcome" and event.content.get("outcome") == "timeout":
            message = event.content.get("message")
            if isinstance(message, str):
                transcript.append({"label": "Observed outcome", "text": _literal(message)})
    delivered = _deliveries(detail)
    events, model_exchanges, execution_events = _exchange_rows(detail, delivered)
    return {
        "entry": entry_payload(detail.entry),
        "execution_metadata": _execution_metadata(detail),
        "transcript": transcript,
        "events": events,
        "model_exchanges": model_exchanges,
        "execution_events": execution_events,
        "reference_evidence": _reference_evidence(detail, delivered),
        "related_entries": [entry_payload(entry) for entry in detail.related_entries],
        "disposition": asdict(detail.disposition) if detail.disposition is not None else None,
        "authoritative_state": detail.authoritative_state,
        "read_issues": [_read_issue_payload(issue) for issue in detail.read_issues],
    }


def event_payload(detail: HistoryDetail, ordinal: int) -> dict[str, object]:
    """Reveal the exact selected event by its persisted ordinal, even when other sections were lost."""
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError("Choose a history exchange.")
    event = next((item for item in detail.events if item.ordinal == ordinal), None)
    if event is None:
        raise ValueError("The selected exchange is unavailable.")
    label = _event_label(event, _deliveries(detail))
    fragments = _response_groups(detail).get(event.ordinal, ())
    display_label = "Partial response" if event.kind == "agent_message_delta" and fragments else label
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
    return [{**asdict(warning), "message": _WARNING_LABELS[warning.code]} for warning in warnings]


def warning_text(warnings: tuple[HistoryWarning, ...]) -> str:
    return " ".join(dict.fromkeys(_WARNING_LABELS[warning.code] for warning in warnings))
