"""Plot's immutable document sources, on-demand index and delivery observations."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Iterable, Sequence

from ..advisory_native_read import MAX_VIRTUAL_SOURCE_COUNT, NativeVirtualSnapshot
from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES, MAX_VIEWER_UTF8_BYTES

from ._catalog import FIELD_POLICIES, FIELD_SPEC_REVISION, FIXED_GROUPS, SECTIONS, rules_for
from ._document import ALL_SECTION_TITLES, OutlineStructure


DRAFT = "outline/draft"
RULES = "outline/rules"
OPTIONAL_RULES = "outline/optional-rules"
HISTORY = "outline/history"
REVIEW = "outline/review"
INDEX = "outline/index"
_SAVED_PREFIX = "saved/"
_DESCRIPTIONS = {
    DRAFT: "Current unsaved outline, including the full actual draft.",
    RULES: "Common and detailed writing rules for the current combination and actual sections.",
    OPTIONAL_RULES: "Detailed rules for other permitted optional sections. Consult only for a relevant optional addition.",
    HISTORY: "Admitted previous dialogue, exact proposed edits and author actions.",
    REVIEW: "Current review, TODO state and ongoing creative context.",
    INDEX: "Detailed scope, rule, existing TODO, proposal and replacement-source locations.",
}
_LINE = re.compile(r"[^\r\n]*(?:\r\n?|\n)|[^\r\n]+\Z")


def line_count(text: str) -> int:
    return sum(1 for _ in _LINE.finditer(text))


def text_digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class OutlineReference:
    path: str
    text: str = field(repr=False)
    start_line: int = 1
    end_line: int | None = None
    writer_selected: bool = False
    description: str = ""

    @property
    def sha256(self) -> str:
        return text_digest(self.text)

    @property
    def last_line(self) -> int:
        return self.end_line if self.end_line is not None else line_count(self.text)

    @property
    def label(self) -> str:
        return self.description or _DESCRIPTIONS.get(self.path, "Writer-selected saved document.")

    @property
    def index_path(self) -> str | None:
        return INDEX if (self.path in (DRAFT, RULES, OPTIONAL_RULES, HISTORY, REVIEW)
                         or self.path.startswith(HISTORY + "/")) else None

    def authorized_lines(self) -> tuple[str, ...]:
        last = self.last_line
        return tuple(match.group() for number, match in enumerate(_LINE.finditer(self.text), start=1)
                     if self.start_line <= number <= last)

    def __post_init__(self) -> None:
        saved = self.writer_selected and self.path.startswith(_SAVED_PREFIX)
        history_part = re.fullmatch(re.escape(HISTORY) + r"/[1-9][0-9]*", self.path) is not None
        valid_path = self.path in _DESCRIPTIONS or saved or history_part
        full_empty_saved = saved and not self.text and self.start_line == 1 and self.end_line is None
        valid_range = full_empty_saved or 1 <= self.start_line <= self.last_line <= line_count(self.text)
        if not valid_path or not valid_range or "\0" in self.text:
            raise ValueError("Invalid outline reference source or range.")


@dataclass(frozen=True, slots=True)
class OutlineDeliveredRange:
    path: str
    sha256: str
    start_line: int
    end_line: int
    call_id: str
    prior: bool = False


@dataclass(frozen=True, slots=True)
class OutlineProviderResult:
    response: dict[str, object] = field(repr=False)
    delivered: tuple[OutlineDeliveredRange, ...] = ()


@dataclass(frozen=True, slots=True)
class OutlineRange:
    path: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class OutlineReferenceIndex:
    references: tuple[OutlineReference, ...] = ()
    draft_ranges: dict[str, OutlineRange] = field(default_factory=dict)
    rule_ranges: dict[str, OutlineRange] = field(default_factory=dict)
    proposal_ranges: dict[str, OutlineRange] = field(default_factory=dict)
    proposal_locations: dict[str, tuple[OutlineRange, ...]] = field(default_factory=dict)
    history_notice: dict[str, object] | None = None

    def describe(self) -> dict[str, object]:
        # Keep the initial manifest at document/range granularity. Actual
        # field positions and proposal IDs can be read from the index source.
        result = {"sources": [
            {"path": item.path, "sha256": item.sha256, "start_line": item.start_line if item.last_line else None,
             "end_line": item.last_line if item.last_line else None, "line_count": item.last_line - item.start_line + 1,
             "utf8_bytes": len(item.text.encode("utf-8")) if not item.writer_selected else len(
                 "".join(item.authorized_lines()).encode("utf-8")),
             "writer_selected": item.writer_selected,
             "description": item.label, "index_path": item.index_path}
            for item in self.references
        ]}
        if self.history_notice is not None:
            result["history_notice"] = self.history_notice
        return result

    def validate_delivered(self, delivered: tuple[OutlineDeliveredRange, ...]) -> None:
        """Validate actual provider evidence without interpreting sufficiency."""
        for row in delivered:
            if not isinstance(row, OutlineDeliveredRange) or not row.call_id:
                raise ValueError("Invalid outline reference delivery proof.")
            versions = {item.sha256 for item in self.references if row.path == item.path}
            if versions and row.sha256 not in versions:
                raise ValueError("Outline reference delivery proof has a different source version.")
            if not any(row.path == item.path and row.sha256 == item.sha256
                       and item.start_line <= row.start_line <= row.end_line <= item.last_line
                       for item in self.references):
                raise ValueError("Outline reference delivery proof exceeds the admitted source.")


def _span(text: str, start: int, end: int, path: str) -> OutlineRange:
    # Scope offsets are Python string positions. The last character belongs
    # to the selected range; a trailing newline is part of the preceding line.
    first = 1 + len(re.findall(r"\r\n?|\n", text[:start]))
    last = first + len(re.findall(r"\r\n?|\n", text[start:max(start, end - 1)]))
    return OutlineRange(path, first, last)


def relevant_scopes(structure: OutlineStructure, focus: str | None, related: Iterable[str]) -> frozenset[str]:
    """The whole current outline is an admitted creative reference."""
    return frozenset((*ALL_SECTION_TITLES, *(item.key for item in structure.targets)))


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def reference_json(value: object) -> str:
    """Format JSON for bounded native line-range reads without losing text."""
    # Limit even a single escaped/Unicode string to comfortably below the
    # native read budget, including the tool's JSON response envelope.
    limit = min(2048, MAX_REFERENCE_UTF8_BYTES // 16)
    serialized = json.dumps(value, ensure_ascii=False, indent=2)
    for separator in ("\u0085", "\u2028", "\u2029"):
        serialized = serialized.replace(separator, f"\\u{ord(separator):04x}")
    # JSON string newlines are already escaped. Removing the physical LF
    # formatting (including wraps) therefore reconstructs the exact value.
    chunks = (line[start:start + limit] for line in serialized.split("\n")
              for start in range(0, len(line), limit))
    return "\n".join(chunks) + "\n"


def history_reference_json(
    dialogue: list[dict[str, str]], proposals: tuple[dict[str, object], ...],
) -> tuple[str, dict[str, OutlineRange]]:
    if not dialogue and not proposals:
        return "", {}
    # Keep the exact proposal records before discussion. In the exceptional
    # case where the native source capacity is exhausted, earlier persisted
    # cards remain addressable independently of the discussion's byte size.
    parts = ["{\n", '"proposals": [\n']
    offset = sum(part.count("\n") for part in parts)
    ranges = {}
    for index, proposal in enumerate(proposals):
        if index:
            parts.append(",\n")
            offset += 1
        identity = proposal["edit"]["id"]
        text = reference_json(proposal)
        last = offset + line_count(text)
        ranges[identity] = OutlineRange(HISTORY, offset + 1, last)
        parts.append(text)
        offset = last
    parts.extend(('],\n"dialogue": ', reference_json(dialogue), "}\n"))
    return "".join(parts), ranges


def review_reference_json(review: dict[str, object]) -> tuple[str, dict[str, OutlineRange], dict[str, OutlineRange]]:
    """Preserve the full review JSON and locate each actual TODO and scope judgment."""
    parts = ["{\n"]
    offset = 1
    todo_ranges: dict[str, OutlineRange] = {}
    scope_review_ranges: dict[str, OutlineRange] = {}

    def add(text: str) -> None:
        nonlocal offset
        parts.append(text)
        offset += line_count(text)

    for key, value in review.items():
        if offset > 1:
            add(",\n")
        if key in ("todos", "scope_reviews"):
            add(_json(key) + ": [\n")
            for index, item in enumerate(value):
                if index:
                    add(",\n")
                text = reference_json(item)
                ranges = todo_ranges if key == "todos" else scope_review_ranges
                identity = item["id"] if key == "todos" else item["assessment"]["section"]
                ranges[identity] = OutlineRange(REVIEW, offset + 1, offset + line_count(text))
                add(text)
            add("]\n")
        else:
            add(_json(key) + ": " + reference_json(value))
    add("}\n")
    return "".join(parts), todo_ranges, scope_review_ranges


def _history_parts(history: str, source_capacity: int) -> tuple[tuple[tuple[OutlineReference, int, int], ...], dict[str, object] | None]:
    """Partition only at the native source byte/count limits, by physical line."""
    if not history:
        return (), None
    total_lines = line_count(history)
    if source_capacity > 0 and len(history.encode("utf-8")) <= MAX_VIEWER_UTF8_BYTES:
        return ((OutlineReference(HISTORY, history), 1, total_lines),), None
    parts: list[tuple[OutlineReference, int, int]] = []
    chunk: list[str] = []
    size = 0
    start = 1
    stop = "native_source_count_limit"

    def add_chunk() -> None:
        if not chunk:
            return
        ordinal = len(parts) + 1
        path = HISTORY if ordinal == 1 else f"{HISTORY}/{ordinal}"
        last = start + len(chunk) - 1
        description = f"History part {ordinal}, logical lines {start}-{last}. Read numbered parts in order."
        parts.append((OutlineReference(path, "".join(chunk), description=description), start, last))

    for match in _LINE.finditer(history):
        if len(parts) >= source_capacity:
            break
        line = match.group()
        line_bytes = len(line.encode("utf-8"))
        if line_bytes > MAX_VIEWER_UTF8_BYTES:
            stop = "native_source_line_limit"
            break
        if size + line_bytes > MAX_VIEWER_UTF8_BYTES:
            add_chunk()
            start += len(chunk)
            chunk.clear()
            size = 0
            if len(parts) >= source_capacity:
                break
        chunk.append(line)
        size += line_bytes
    if len(parts) < source_capacity:
        add_chunk()
    admitted = parts[-1][2] if parts else 0
    notice = None if admitted == total_lines else {
        "status": "partial" if admitted else "unavailable", "available_through_line": admitted,
        "total_lines": total_lines, "reason": stop,
    }
    return tuple(parts), notice


def build_reference_index(
    structure: OutlineStructure, draft: str, allowed: frozenset[str], *, full: bool,
    history: str = "", review: str = "", foreign_sections: tuple[str, ...] = (),
    proposal_ranges: dict[str, OutlineRange] | None = None,
    proposal_details: dict[str, dict[str, object]] | None = None,
    todo_ranges: dict[str, OutlineRange] | None = None,
    todo_details: dict[str, dict[str, object]] | None = None,
    scope_review_ranges: dict[str, OutlineRange] | None = None,
    target_details: dict[str, object] | None = None,
    editable_sources: Sequence[dict[str, object]] = (),
    selected_references: tuple[NativeVirtualSnapshot, ...] = (),
) -> OutlineReferenceIndex:
    # Writer-selected sources are listed first. The domain receives only
    # pinned snapshots captured and authorized by the session owner.
    refs = [OutlineReference(item.path, item.content.decode("utf-8"), item.start_line, item.end_line,
                             writer_selected=True, description=item.description)
            for item in selected_references]
    ranges: dict[str, OutlineRange] = {}
    if draft:
        for target in (*structure.sections, *structure.targets):
            if target.start is not None and target.end is not None and target.end > target.start:
                ranges[target.key] = _span(draft, target.start, target.end, DRAFT)
        refs.append(OutlineReference(DRAFT, draft))
    rule_spans: dict[str, OutlineRange] = {}
    applicable = (tuple(SECTIONS) if structure.preset is None else tuple(rule.key for rule in rules_for(
        structure.preset, tuple(section.key for section in structure.sections))))
    header = {"revision": FIELD_SPEC_REVISION, "policies": dict(FIELD_POLICIES),
              "preset": structure.preset, "applicable_sections": applicable}
    by_id: dict[str, OutlineRange] = {}

    def encode_rules(path: str, sections: tuple[str, ...]) -> None:
        if not sections:
            return
        rows = [_json(header)]

        def add(rule, *, children: tuple[str, ...] = ()) -> None:
            value = asdict(rule)
            for key in children:
                value.pop(key, None)
            rows.append(_json(value))
            by_id[rule.id] = OutlineRange(path, len(rows), len(rows))

        for key in sections:
            section = SECTIONS[key]
            add(section, children=("records", "fields"))
            rule_spans[section.key] = by_id[section.id]
            for item in section.fields:
                add(item)
                rule_spans[f"{section.key}/f:{item.key}"] = by_id[item.id]
            for item in section.records:
                add(item, children=("fields",))
                for sub in item.fields:
                    add(sub)
            for item in FIXED_GROUPS.get(section.key, ()):
                add(item)
        refs.append(OutlineReference(path, "\n".join(rows) + "\n"))

    # The current applicable set and other available optional rules have
    # independent documents. Their actual content, never focus, determines
    # each version. Plot may still consult either source in this turn.
    encode_rules(RULES, applicable)
    encode_rules(OPTIONAL_RULES, tuple(key for key in SECTIONS if key not in applicable))
    for target in structure.targets:
        if target.spec_id in by_id:
            rule_spans[target.key] = by_id[target.spec_id]
    rule_spans["common"] = OutlineRange(RULES, 1, 1)
    rule_spans.update(by_id)
    # Reserve room for the current review and index. Every other admitted
    # reference remains available even if the history exceeds actual limits.
    history_parts, history_notice = _history_parts(history, MAX_VIRTUAL_SOURCE_COUNT - len(refs) - bool(review) - 1)
    refs.extend(part for part, _, _ in history_parts)
    if review:
        refs.append(OutlineReference(REVIEW, review))
    proposals: dict[str, OutlineRange] = {}
    proposal_locations: dict[str, tuple[OutlineRange, ...]] = {}
    proposal_rows = []
    for identity, span in (proposal_ranges or {}).items():
        locations = tuple(OutlineRange(part.path, max(span.start_line, first) - first + 1,
                                      min(span.end_line, last) - first + 1)
                          for part, first, last in history_parts
                          if span.start_line <= last and span.end_line >= first)
        available_lines = sum(item.end_line - item.start_line + 1 for item in locations)
        complete = available_lines == span.end_line - span.start_line + 1
        row = {"proposal_id": identity, **(proposal_details or {}).get(identity, {}),
               "availability": "ready" if complete else "partial" if locations else "unavailable"}
        if complete:
            proposal_locations[identity] = locations
            if len(locations) == 1:
                proposals[identity] = locations[0]
        if len(locations) == 1:
            row["location"] = asdict(locations[0])
        elif locations:
            row["locations"] = [asdict(item) for item in locations]
        proposal_rows.append(row)
    # The index is itself a regular logical source. Each row is individually
    # addressable, so a model can find the target identity and corresponding
    # draft/rule spans without repeating the whole detailed map in each turn.
    details = target_details or {}
    scope_rows = []
    for key in dict.fromkeys((*ranges, *details, *rule_spans)):
        scope_rows.append({"scope": key,
                           **({"target": details[key]} if key in details else {}),
                           **({"draft": asdict(ranges[key])} if key in ranges else {}),
                           **({"rule": asdict(rule_spans[key])} if key in rule_spans else {})})
    todo_rows = [{"todo_id": identity, **(todo_details or {}).get(identity, {}), "location": asdict(span)}
                 for identity, span in (todo_ranges or {}).items()]
    scope_review_rows = [{"scope_review": key, "location": asdict(span)}
                         for key, span in (scope_review_ranges or {}).items()]
    groups = (("todos", todo_rows), ("scopes", scope_rows), ("scope_reviews", scope_review_rows),
              ("proposals", proposal_rows), ("editable_sources", [{"editable_source": source} for source in editable_sources]))
    group_ranges = {}
    index_rows = []
    for name, rows in groups:
        if rows:
            group_ranges[name] = {"start_line": len(index_rows) + 2, "end_line": len(index_rows) + len(rows) + 1}
            index_rows.extend(_json(row) for row in rows)
    index_rows.insert(0, _json({"kind": "index", "description": _DESCRIPTIONS[INDEX],
                               "applicable_sections": applicable, "groups": group_ranges,
                               **({"history_notice": history_notice} if history_notice is not None else {})}))
    refs.append(OutlineReference(INDEX, "\n".join(index_rows) + "\n"))
    return OutlineReferenceIndex(tuple(refs), ranges, rule_spans, proposals, proposal_locations, history_notice)
