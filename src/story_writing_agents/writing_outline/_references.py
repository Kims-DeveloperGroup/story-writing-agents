"""Plot's immutable document sources, on-demand index and delivery observations."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Iterable, Sequence

from ..advisory_native_read import NativeVirtualSnapshot
from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES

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
    INDEX: "Detailed scope, rule, proposal and replacement-source locations.",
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
        return INDEX if self.path in (DRAFT, RULES, OPTIONAL_RULES, HISTORY, REVIEW) else None

    def authorized_lines(self) -> tuple[str, ...]:
        last = self.last_line
        return tuple(match.group() for number, match in enumerate(_LINE.finditer(self.text), start=1)
                     if self.start_line <= number <= last)

    def __post_init__(self) -> None:
        saved = self.writer_selected and self.path.startswith(_SAVED_PREFIX)
        valid_path = self.path in _DESCRIPTIONS or saved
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

    def describe(self) -> dict[str, object]:
        # Keep the initial manifest at document/range granularity. Actual
        # field positions and proposal IDs can be read from the index source.
        return {"sources": [
            {"path": item.path, "sha256": item.sha256, "start_line": item.start_line if item.last_line else None,
             "end_line": item.last_line if item.last_line else None, "line_count": item.last_line - item.start_line + 1,
             "utf8_bytes": len(item.text.encode("utf-8")) if not item.writer_selected else len(
                 "".join(item.authorized_lines()).encode("utf-8")),
             "writer_selected": item.writer_selected,
             "description": item.label, "index_path": item.index_path}
            for item in self.references
        ]}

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
    # Preserve the same lossless JSON object and give each proposal its own
    # independently readable range, including the exact wording and action.
    parts = ["{\n", '"dialogue": ', reference_json(dialogue), ',\n"proposals": [\n']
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
    parts.append("]\n}\n")
    return "".join(parts), ranges


def build_reference_index(
    structure: OutlineStructure, draft: str, allowed: frozenset[str], *, full: bool,
    history: str = "", review: str = "", foreign_sections: tuple[str, ...] = (),
    proposal_ranges: dict[str, OutlineRange] | None = None,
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
    if history:
        refs.append(OutlineReference(HISTORY, history))
    if review:
        refs.append(OutlineReference(REVIEW, review))
    proposals = proposal_ranges or {}
    # The index is itself a regular logical source. Each row is individually
    # addressable, so a model can find the target identity and corresponding
    # draft/rule spans without repeating the whole detailed map in each turn.
    details = target_details or {}
    index_rows = [_json({"kind": "index", "description": _DESCRIPTIONS[INDEX],
                         "applicable_sections": applicable})]
    for key in dict.fromkeys((*ranges, *details, *rule_spans)):
        index_rows.append(_json({"scope": key,
                                 **({"target": details[key]} if key in details else {}),
                                 **({"draft": asdict(ranges[key])} if key in ranges else {}),
                                 **({"rule": asdict(rule_spans[key])} if key in rule_spans else {})}))
    index_rows.extend(_json({"proposal_id": key, "location": asdict(span)}) for key, span in proposals.items())
    index_rows.extend(_json({"editable_source": source}) for source in editable_sources)
    refs.append(OutlineReference(INDEX, "\n".join(index_rows) + "\n"))
    return OutlineReferenceIndex(tuple(refs), ranges, rule_spans, proposals)
