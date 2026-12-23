"""Immutable logical Plot sources and delivery coverage, independent of transport."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Iterable

from ..writing_artifacts import MAX_REFERENCE_UTF8_BYTES

from ._catalog import FIELD_POLICIES, FIELD_SPEC_REVISION, FIXED_GROUPS, SECTIONS, rules_for
from ._document import ALL_SECTION_TITLES, OutlineStructure, field_rule_for_scope, within_scope


DRAFT = "outline/draft"
RULES = "outline/rules"
HISTORY = "outline/history"
REVIEW = "outline/review"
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

    @property
    def sha256(self) -> str:
        return text_digest(self.text)

    @property
    def last_line(self) -> int:
        return self.end_line if self.end_line is not None else line_count(self.text)

    def __post_init__(self) -> None:
        if (self.path not in (DRAFT, RULES, HISTORY, REVIEW) or not self.text or "\0" in self.text
                or not 1 <= self.start_line <= self.last_line <= line_count(self.text)):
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
    full_review: bool = False
    admitted_scopes: frozenset[str] = frozenset()
    existing_scopes: frozenset[str] = frozenset()
    draft_origin_ranges: dict[str, OutlineRange] = field(default_factory=dict)
    required_rule_scopes: frozenset[str] = frozenset()
    proposal_ranges: dict[str, OutlineRange] = field(default_factory=dict)

    def describe(self) -> dict[str, object]:
        return {
            "sources": [
                {"path": item.path, "sha256": item.sha256, "start_line": item.start_line,
                 "end_line": item.last_line} for item in self.references
            ],
            "draft_scopes": {key: asdict(value) for key, value in self.draft_ranges.items()},
            "rule_scopes": {key: asdict(value) for key, value in self.rule_ranges.items()},
            "draft_origin_scopes": {key: asdict(value) for key, value in self.draft_origin_ranges.items()},
            "proposal_ranges": {key: asdict(value) for key, value in self.proposal_ranges.items()},
        }

    def coverage(self, delivered: tuple[OutlineDeliveredRange, ...]) -> "ReferenceCoverage":
        return ReferenceCoverage(self, delivered)


class ReferenceCoverage:
    """Trust only independently verified transport ranges of admitted snapshots."""

    def __init__(self, index: OutlineReferenceIndex, delivered: tuple[OutlineDeliveredRange, ...]) -> None:
        self.index = index
        self._delivered: dict[str, list[tuple[int, int]]] = {}
        for row in delivered:
            if not isinstance(row, OutlineDeliveredRange) or not row.call_id:
                raise ValueError("Invalid outline reference delivery proof.")
            versions = {item.sha256 for item in index.references if row.path == item.path}
            if versions and row.sha256 not in versions:
                raise ValueError("Outline reference delivery proof has a different source version.")
            if not any(
                row.path == item.path and row.sha256 == item.sha256
                and item.start_line <= row.start_line <= row.end_line <= item.last_line
                for item in index.references
            ):
                raise ValueError("Outline reference delivery proof exceeds the admitted source.")
            self._delivered.setdefault(row.path, []).append((row.start_line, row.end_line))

    def contains(self, value: OutlineRange) -> bool:
        needed = value.start_line
        for start, end in sorted(self._delivered.get(value.path, ())):
            if start > needed:
                break
            needed = max(needed, end + 1)
            if needed > value.end_line:
                return True
        return False

    def scope(self, scope: str) -> bool:
        # Missing/empty targets are known from the admitted structural map.
        # Any existing prose and applicable detailed rule must be delivered.
        if scope != "overall" and scope not in self.index.admitted_scopes:
            return False
        if scope == "overall":
            return self.full()
        draft = self.index.draft_ranges.get(scope)
        if scope in self.index.existing_scopes and draft is None:
            return False
        rule = self.index.rule_ranges.get(scope)
        if scope in self.index.required_rule_scopes and rule is None:
            return False
        if draft is not None and not self.contains(draft):
            return False
        if rule is not None and not self.contains(rule):
            return False
        common = self.index.rule_ranges.get("common")
        return common is not None and self.contains(common)

    def rule(self, identity: str) -> bool:
        span = self.index.rule_ranges.get(identity)
        return span is not None and self.contains(span)

    def proposal(self, identity: str) -> bool:
        span = self.index.proposal_ranges.get(identity)
        return span is not None and self.contains(span)

    def path(self, path: str) -> bool:
        refs = tuple(item for item in self.index.references if item.path == path)
        return bool(refs) and all(self.contains(OutlineRange(item.path, item.start_line, item.last_line)) for item in refs)

    def full(self) -> bool:
        return not self.missing_full_ranges()

    def missing_full_ranges(self) -> tuple[str, ...]:
        missing = [f"{item.path}:{item.start_line}-{item.last_line}" for item in self.index.references
                   if item.path in (DRAFT, RULES) and not self.contains(OutlineRange(item.path, item.start_line, item.last_line))]
        if not any(item.path == RULES for item in self.index.references):
            missing.append(RULES)
        missing.extend(sorted(scope for scope in self.index.required_rule_scopes if scope not in self.index.rule_ranges))
        return tuple(missing)


def _span(text: str, start: int, end: int, path: str) -> OutlineRange:
    # Scope offsets are Python string positions. The last character belongs
    # to the selected range; a trailing newline is part of the preceding line.
    first = 1 + len(re.findall(r"\r\n?|\n", text[:start]))
    last = first + len(re.findall(r"\r\n?|\n", text[start:max(start, end - 1)]))
    return OutlineRange(path, first, last)


def _merge(ranges: Iterable[OutlineRange]) -> tuple[OutlineRange, ...]:
    result: list[OutlineRange] = []
    for item in sorted(ranges, key=lambda span: (span.path, span.start_line, span.end_line)):
        if result and result[-1].path == item.path and item.start_line <= result[-1].end_line + 1:
            former = result[-1]
            result[-1] = OutlineRange(item.path, former.start_line, max(former.end_line, item.end_line))
        else:
            result.append(item)
    return tuple(result)


def relevant_scopes(structure: OutlineStructure, focus: str | None, related: Iterable[str]) -> frozenset[str]:
    keys = tuple(dict.fromkeys((*ALL_SECTION_TITLES.keys(), *(item.key for item in structure.targets))))
    if focus is None or focus == "overall":
        return frozenset(keys)
    seeds = {focus, *related}
    seeds.discard("overall")
    selected = {key for key in keys if any(within_scope(key, seed) for seed in seeds)}
    # Catalog connections identify direct comparison candidates. Same-record
    # sibling fields stay on that record. Cross-section candidates are limited
    # to their named rule types and never expanded recursively through the graph.
    field_seeds = tuple(target for target in structure.targets
                        if target.kind == "field" and target.key in selected)
    for target in field_seeds:
        _, rule = field_rule_for_scope(target.key)
        for candidate in structure.targets:
            if candidate.kind != "field":
                continue
            _, candidate_rule = field_rule_for_scope(candidate.key)
            linked = (candidate_rule.id in {*rule.boundaries, *rule.dependencies}
                      or rule.id in {*candidate_rule.boundaries, *candidate_rule.dependencies})
            if linked and (candidate.parent == target.parent or candidate.key.split("/", 1)[0] != target.key.split("/", 1)[0]):
                selected.add(candidate.key)
    return frozenset(selected | seeds)


def _compact_sources(
    refs: list[OutlineReference], spans: dict[str, OutlineRange], path: str,
) -> tuple[list[OutlineReference], dict[str, OutlineRange]]:
    selected = [item for item in refs if item.path == path]
    if not selected or (len(selected) == 1 and selected[0].start_line == 1 and selected[0].end_line is None):
        return refs, spans
    # The logical document contains only admitted pieces. Preserve scope
    # identity in the line map and never grant intervening unrelated bytes.
    source_lines = tuple(match.group() for match in _LINE.finditer(selected[0].text))
    parts: list[str] = []
    mapped: dict[str, OutlineRange] = {}
    offset = 0
    for ref in selected:
        names = sorted(key for key, span in spans.items()
                       if ref.start_line <= span.start_line <= span.end_line <= ref.last_line)
        # Scope identity and original source location belong to the virtual
        # snapshot digest, so identical prose in a different target cannot
        # authorize reuse of this range's prior delivery.
        parts.append(_json({"origin_start": ref.start_line, "origin_end": ref.last_line,
                           "origin_version": ref.sha256, "scopes": names}) + "\n")
        offset += 1
        parts.extend(source_lines[ref.start_line - 1:ref.last_line])
        if parts and not parts[-1].endswith(("\r", "\n")):
            parts[-1] += "\n"
        for key, span in spans.items():
            if ref.start_line <= span.start_line <= span.end_line <= ref.last_line:
                mapped[key] = OutlineRange(path, offset + span.start_line - ref.start_line + 1,
                                           offset + span.end_line - ref.start_line + 1)
        offset += ref.last_line - ref.start_line + 1
    combined = OutlineReference(path, "".join(parts))
    return [item for item in refs if item.path != path] + [combined], mapped


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def reference_json(value: object) -> str:
    """Format JSON for bounded native line-range reads without losing text."""
    # Limit even a single escaped/Unicode string to comfortably below the
    # native read budget, including the tool's JSON response envelope.
    limit = MAX_REFERENCE_UTF8_BYTES // 16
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
) -> OutlineReferenceIndex:
    refs: list[OutlineReference] = []
    existing_scopes: frozenset[str] = frozenset()
    ranges: dict[str, OutlineRange] = {}
    if draft:
        for target in (*structure.sections, *structure.targets):
            if target.start is not None and target.end is not None and target.end > target.start:
                ranges[target.key] = _span(draft, target.start, target.end, DRAFT)
        if full or not structure.preset or (allowed == relevant_scopes(structure, None, ())):
            refs.append(OutlineReference(DRAFT, draft))
        else:
            refs.extend(OutlineReference(DRAFT, draft, span.start_line, span.end_line)
                        for span in _merge(ranges[key] for key in allowed if key in ranges))
        existing_scopes = frozenset(ranges)
        ranges = {key: span for key, span in ranges.items() if any(
            ref.path == DRAFT and ref.start_line <= span.start_line <= span.end_line <= ref.last_line for ref in refs
        )}
    rule_spans: dict[str, OutlineRange] = {}
    # One line per detailed rule identity avoids repeated catalog descriptions
    # for every actual instance of a repeat group. The entire logical rule
    # document has a version and is stable while the same preset is in use.
    rows = [_json({"revision": FIELD_SPEC_REVISION, "policies": dict(FIELD_POLICIES)})]
    by_id: dict[str, OutlineRange] = {}
    active = tuple(SECTIONS.values()) if structure.preset is None else rules_for(
        structure.preset, (*tuple(section.key for section in structure.sections), *foreign_sections))
    def add(rule, *, children: tuple[str, ...] = ()) -> None:
        value = asdict(rule)
        for key in children:
            value.pop(key, None)
        rows.append(_json(value))
        by_id[rule.id] = OutlineRange(RULES, len(rows), len(rows))
    for section in active:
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
    for target in structure.targets:
        if target.spec_id in by_id:
            rule_spans[target.key] = by_id[target.spec_id]
    rule_spans["common"] = OutlineRange(RULES, 1, 1)
    rule_spans.update(by_id)
    rules = "\n".join(rows) + "\n"
    if full or structure.preset is None or allowed == relevant_scopes(structure, None, ()):
        refs.append(OutlineReference(RULES, rules))
    else:
        selected = [rule_spans[key] for key in allowed if key in rule_spans]
        selected.extend(rule_spans[key.split("/", 1)[0]] for key in allowed if key.split("/", 1)[0] in rule_spans)
        # Group creation can set any of its declared child fields even before
        # the first actual record exists; include those exact rules in authority.
        for target in structure.targets:
            if target.key in allowed and target.kind in ("group", "fixed_group"):
                selected.extend(span for identity, span in by_id.items()
                                if identity.startswith(target.spec_id + "."))
                for group in FIXED_GROUPS.get(target.key.split("/", 1)[0], ()):
                    if group.id == target.spec_id:
                        selected.extend(by_id[rule.id] for rule in next(section.fields for section in active
                                        if section.key == target.key.split("/", 1)[0]) if rule.key in group.fields)
        for section in active:
            if section.key in allowed:
                selected.extend(span for identity, span in by_id.items() if identity.startswith(section.id + "."))
        selected.append(rule_spans["common"])
        refs.extend(OutlineReference(RULES, rules, item.start_line, item.end_line) for item in _merge(selected))
    required_rule_scopes = frozenset(key for key in allowed if key in rule_spans)
    rule_spans = {key: span for key, span in rule_spans.items() if any(
        ref.path == RULES and ref.start_line <= span.start_line <= span.end_line <= ref.last_line for ref in refs
    )}
    origins = dict(ranges)
    if not full:
        refs, ranges = _compact_sources(refs, ranges, DRAFT)
        refs, rule_spans = _compact_sources(refs, rule_spans, RULES)
    if history:
        refs.append(OutlineReference(HISTORY, history))
    if review:
        refs.append(OutlineReference(REVIEW, review))
    return OutlineReferenceIndex(tuple(refs), ranges, rule_spans, full, allowed, existing_scopes, origins,
                                 required_rule_scopes, proposal_ranges or {})
