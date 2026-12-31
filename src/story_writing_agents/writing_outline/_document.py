"""Preset declarations and structure of the v3 overall outline."""

from __future__ import annotations

from collections.abc import Iterator

import re
import unicodedata
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType

from markdown_it import MarkdownIt
from markdown_it.token import Token

from ._catalog import FIXED_GROUPS, FieldRule, RecordRule, SECTIONS, guide_rule, rules_for, section_need


class OutlinePreset(StrEnum):
    NOVEL = "novel"
    ESSAY = "essay"
    COMMENTARY = "commentary"


PRESET_TITLES = MappingProxyType({
    OutlinePreset.NOVEL: "소설",
    OutlinePreset.ESSAY: "에세이",
    OutlinePreset.COMMENTARY: "논평",
})
SECTION_TITLES = MappingProxyType({
    "intent": "주제 및 기획 의도",
    "characters": "주요 인물",
    "plot": "줄거리 전개",
    "ending": "결말",
    "world": "세계관 개요",
    "experience": "경험 또는 관찰",
    "reflection": "성찰",
    "issue": "쟁점",
    "claim": "주장",
    "evidence": "근거",
    "background": "배경",
    "analysis": "분석",
    "implications": "시사점",
})
REQUIRED_SECTIONS = MappingProxyType({
    OutlinePreset.NOVEL: ("intent", "characters", "plot", "ending"),
    OutlinePreset.ESSAY: ("intent", "experience", "reflection"),
    OutlinePreset.COMMENTARY: ("intent", "issue", "claim", "evidence"),
})
DETAIL_PARENTS = MappingProxyType({"갈등": "plot", "감정": "experience"})
_TITLE = "전체 개요"
_PRESETS_BY_TITLE = {title: preset for preset, title in PRESET_TITLES.items()}
_SECTIONS_BY_TITLE = {title: key for key, title in SECTION_TITLES.items()}
STRUCTURED_MARKER = "구조화 1"
STRUCTURED_SECTION_TITLES = MappingProxyType({key: rule.title for key, rule in SECTIONS.items()})
ALL_SECTION_TITLES = MappingProxyType({**SECTION_TITLES, **STRUCTURED_SECTION_TITLES})
_STRUCTURED_TITLES = {**_SECTIONS_BY_TITLE, **{title: key for key, title in STRUCTURED_SECTION_TITLES.items()}}
_META_ITEM = re.compile(r"- (기본 조합|보류 항목|개요 형식):[ \t]*(.*)")
_LINE_END = re.compile(r"\r\n|\r|\n")
_HEADING_CHAR = r"[^#*_\x60<>\[\]\\\x00-\x1f]"
_HEADING_EDGE = r"[^\s#*_\x60<>\[\]\\\x00-\x1f]"
DETAIL_TITLE_PATTERN = rf"^{_HEADING_EDGE}(?:{_HEADING_CHAR}*{_HEADING_EDGE})?\z"
_PLAIN_HEADING = re.compile(DETAIL_TITLE_PATTERN.removesuffix(r"\z") + r"\Z")
_PLACEHOLDER = re.compile(
    r"[\s\[\]().…]*(?:작성 예정|내용 작성 예정|작성 내용|미정|보류|내용 없음|to do|todo|tbd|pending)[\s\[\]().…]*",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _Heading:
    level: int
    title: str
    start: int
    end: int
    token_index: int


@dataclass(frozen=True, slots=True)
class OutlineSection:
    key: str
    text: str = field(repr=False)
    has_content: bool
    start: int
    end: int
    heading_end: int
    details: tuple[_Heading, ...]


@dataclass(frozen=True, slots=True)
class OutlineTarget:
    key: str
    label: str
    kind: str
    need: str
    required: bool
    rule: str
    parent: str
    start: int | None = None
    end: int | None = None
    text: str = field(default="", repr=False)
    has_content: bool = False
    local_need: str = "optional"
    purpose: str = ""
    spec_id: str = ""


@dataclass(frozen=True, slots=True)
class UnclassifiedOutlineRange:
    scope: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class OutlineStructure:
    preset: OutlinePreset | None
    sections: tuple[OutlineSection, ...]
    deferred: frozenset[str]
    problems: tuple[str, ...]
    heading_valid: bool
    metadata_valid: bool
    blank: bool
    metadata_ranges: tuple[tuple[int, int], ...]
    structured: bool = False
    targets: tuple[OutlineTarget, ...] = ()
    unclassified: tuple[UnclassifiedOutlineRange, ...] = ()

    def section(self, key: str) -> OutlineSection | None:
        matches = tuple(section for section in self.sections if section.key == key)
        return matches[0] if len(matches) == 1 else None

    def target(self, key: str) -> OutlineTarget | None:
        return next((item for item in self.targets if item.key == key), None)

    def scope_text(self, key: str) -> str | None:
        target = self.target(key)
        if target is not None:
            return target.text if target.start is not None else None
        section = self.section(key)
        return section.text if section else None

    def is_deferred(self, key: str) -> bool:
        return any(within_scope(key, deferred) for deferred in self.deferred)

    def structural_status(self, key: str) -> str:
        if self.is_deferred(key):
            return "deferred"
        target = self.target(key)
        if target is not None:
            if target.has_content:
                return "present"
            return "missing" if target.start is None else "empty"
        section = self.section(key)
        if not self.heading_valid or section is None:
            return "missing"
        return "present" if section.has_content else "empty"

    def scope_at(self, position: int) -> str | None:
        document_end = max((item.end for item in self.sections), default=-1)
        matches = [
            (item.key, item.start, item.end)
            for item in (*self.sections, *self.targets)
            if item.start is not None and item.end is not None and (
                item.start <= position < item.end or position == item.end == document_end
            )
        ]
        return min(matches, key=lambda item: item[2] - item[1])[0] if matches else None



@dataclass(frozen=True, slots=True)
class Destination:
    section: str
    detail: str | None = None

    def __post_init__(self) -> None:
        if self.section not in ALL_SECTION_TITLES:
            if self.detail is None and self.section != "overall" and valid_scope(self.section):
                return
            raise ValueError("Unknown outline section.")
        title = self.detail
        if title is not None and (
            not title or title != title.strip() or len(title) > 100
            or _PLAIN_HEADING.fullmatch(title) is None
            or any(ord(character) < 32 for character in title)
            or title in _SECTIONS_BY_TITLE or title == _TITLE
            or DETAIL_PARENTS.get(title, self.section) != self.section
        ):
            raise ValueError("Invalid outline detail title.")


def suggested_destination(section: str, detail: str | None) -> Destination:
    """Use a Plot detail only when it belongs under the selected section."""
    if detail is not None and (
        detail in _SECTIONS_BY_TITLE or detail == _TITLE
        or DETAIL_PARENTS.get(detail, section) != section
    ):
        detail = None
    return Destination(section, detail)


def markdown_tokens(text: str) -> tuple[list[Token], tuple[int, ...]]:
    offsets = [0, *(match.end() for match in _LINE_END.finditer(text))]
    if offsets[-1] != len(text):
        offsets.append(len(text))
    return MarkdownIt("commonmark", {"html": False, "maxNesting": 32}).enable("table").parse(text), tuple(offsets)


def _headings(tokens: list[Token], lines: tuple[int, ...]) -> tuple[_Heading, ...]:
    return tuple(
        _Heading(int(token.tag[1:]), tokens[index + 1].content, lines[token.map[0]],
                 lines[token.map[1]], index)
        for index, token in enumerate(tokens)
        if token.type == "heading_open" and token.level == 0 and token.map is not None
    )


def _metadata(
    text: str, tokens: list[Token], lines: tuple[int, ...], start: int, end: int,
) -> tuple[tuple[_Heading, ...], tuple[_Heading, ...], tuple[_Heading, ...]]:
    presets = []
    deferrals = []
    formats = []
    for index, token in enumerate(tokens):
        if token.type != "list_item_open" or token.level != 1 or token.map is None:
            continue
        item_start, item_end = lines[token.map[0]], lines[token.map[1]]
        if not start <= item_start < end:
            continue
        match = _META_ITEM.fullmatch(text[item_start:item_end].rstrip())
        if match is not None:
            group = {"기본 조합": presets, "보류 항목": deferrals, "개요 형식": formats}[match[1]]
            group.append(_Heading(0, match[2], item_start, item_end, index))
    return tuple(presets), tuple(deferrals), tuple(formats)


def _body_tokens(tokens: list[Token]) -> Iterator[Token]:
    for index, token in enumerate(tokens):
        if token.type == "inline" and (index == 0 or tokens[index - 1].type != "heading_open"):
            yield token
        elif token.type in ("fence", "code_block"):
            yield token


def _substantive(tokens: list[Token]) -> bool:
    return any(token.content.strip() and (
        token.type != "inline" or _PLACEHOLDER.fullmatch(token.content.strip()) is None
    ) for token in _body_tokens(tokens))


def substantive_text(text: str, *, literal: bool = False) -> bool:
    """Detect written Markdown body, with literal values in named free-text fields."""
    tokens, _ = markdown_tokens(text)
    return any(token.content.strip() for token in _body_tokens(tokens)) if literal else _substantive(tokens)


def substantive_evidence(text: str, evidence: str) -> bool:
    """Verify exact evidence falls in Markdown body, leaving meaning to Plot."""
    if not evidence.strip() or evidence not in text:
        return False
    tokens, _ = markdown_tokens(text)
    quote = _LINE_END.sub("\n", evidence)
    return any(quote in _LINE_END.sub("\n", token.content) for token in _body_tokens(tokens))


_FIELD_LINE = re.compile(r"- ([^:\r\n]+):[ \t]*([^\r\n]*)")
_FIELD_PLACEHOLDER = re.compile(
    r"[\s\[\]().…*_-]*(?:미정|미확정|나중에|추후[ ]?결정|결정[ ]?예정|임시[ ]?구분명|"
    r"보류|작성[ ]?예정|미작성|내용[ ]?없음|없음|to do|todo|tbd|pending|\?+)[\s\[\]().…*_-]*",
    re.IGNORECASE,
)
_GENERIC_NAME = re.compile(
    r"(?:소년|소녀|친구|소년의 친구|주인공|주요 인물|남자|여자|아이|사람|그|그녀|"
    r"특사|비밀 특사|왕자|밀무역상|길잡이|인물[ \t]*[A-Za-z0-9]*|이름 없음)"
)
_OMISSION = re.compile(r"의도적으로 이름 없음[ ]*—[ ]*호칭:[ ]*(.+?)[ ]*—[ ]*사유:[ ]*(.+)")


def section_title(key: str, structured: bool) -> str:
    return (STRUCTURED_SECTION_TITLES if structured else SECTION_TITLES).get(key, ALL_SECTION_TITLES.get(key, key))


def valid_record_title(title: str) -> bool:
    return bool(
        title and title == title.strip() and len(title) <= 100
        and _PLAIN_HEADING.fullmatch(title) is not None
    )


def _escape_title(title: str) -> str:
    return unicodedata.normalize("NFC", title).replace("~", "~0").replace("/", "~1")


def _unescape_title(title: str) -> str:
    return title.replace("~1", "/").replace("~0", "~")


def fixed_group_scope(section: str, group: str) -> str:
    return f"{section}/g:{group}"


def _fixed_group(key: str):
    section, marker, name = key.partition("/g:")
    if not marker or "/" in name:
        return None
    return next((group for group in FIXED_GROUPS.get(section, ()) if group.key == name), None)


def _field_group(section: str, field_key: str):
    return next((group for group in FIXED_GROUPS.get(section, ()) if field_key in group.fields), None)


def record_scope(section: str, kind: str, title: str = "") -> str:
    return f"{section}/r:{kind}:{_escape_title(title)}"


def field_scope(parent: str, key: str) -> str:
    return f"{parent}/f:{key}"


def _scope_parts(key: str) -> tuple[str, str | None, str | None, str | None]:
    parts = key.split("/")
    section = parts[0]
    kind = title = field_key = None
    if len(parts) > 1 and parts[1].startswith("r:"):
        prefix = parts.pop(1).split(":", 2)
        if len(prefix) != 3:
            raise ValueError("Invalid outline record scope.")
        _, kind, escaped = prefix
        title = _unescape_title(escaped)
        if (title and not valid_record_title(title)) or _escape_title(title) != escaped:
            raise ValueError("Invalid outline record title.")
    if len(parts) == 2 and parts[1].startswith("f:"):
        field_key = parts.pop()[2:]
    if len(parts) != 1 or not section:
        raise ValueError("Invalid outline scope.")
    return section, kind, title, field_key


def _record_rule(section: str, kind: str) -> RecordRule | None:
    rule = SECTIONS.get(section)
    return next((item for item in rule.records if item.key == kind), None) if rule else None


def valid_scope(key: object) -> bool:
    """Validate persisted target identities independently of record order and current existence."""
    if not isinstance(key, str) or not key or len(key) > 256:
        return False
    if key in ALL_SECTION_TITLES or key == "overall" or _fixed_group(key) is not None:
        return True
    try:
        section, kind, title, field_key = _scope_parts(key)
    except ValueError:
        return False
    rule = SECTIONS.get(section)
    if rule is None:
        return False
    if kind is not None:
        record = _record_rule(section, kind)
        if record is None or (not title and field_key is not None):
            return False
        return field_key is None or any(item.key == field_key for item in record.fields)
    return field_key is not None and any(item.key == field_key for item in rule.fields)


def within_scope(key: str, parent: str) -> bool:
    if parent == "overall":
        return True
    if key == parent or key.startswith(parent + "/"):
        return True
    group = _fixed_group(parent)
    if group is not None:
        section = parent.partition("/g:")[0]
        return any(key == field_scope(section, field) for field in group.fields)
    if "/r:" in parent:
        try:
            _, kind, title, field_key = _scope_parts(parent)
        except ValueError:
            return False
        return kind is not None and title == "" and field_key is None and key.startswith(parent)
    return False


def missing_local_record_field(structure: OutlineStructure, target: OutlineTarget) -> bool:
    """Identify an optional field required to complete an existing record."""
    if target.kind != "field" or target.need != "optional" or target.local_need != "required" or target.has_content:
        return False
    parent = structure.target(target.parent)
    return parent is not None and parent.kind == "record" and parent.start is not None


def scope_label(key: str, *, structured: bool = True) -> str:
    if key == "overall":
        return _TITLE
    if not valid_scope(key):
        return key
    group = _fixed_group(key)
    if group is not None:
        return section_title(key.partition("/g:")[0], structured) + " › " + group.label
    section, kind, title, field_key = _scope_parts(key)
    label = section_title(section, structured)
    rule = SECTIONS.get(section)
    if rule is None:
        return label
    fields = rule.fields
    if kind is not None:
        record = _record_rule(section, kind)
        if record is None:
            return label
        label += " › " + (record.label if not title or rule.fields or len(rule.records) > 1 else title)
        if title and (rule.fields or len(rule.records) > 1):
            label += " › " + title
        fields = record.fields
    if field_key:
        field_rule = next((item for item in fields if item.key == field_key), None)
        group = _field_group(section, field_key) if kind is None else None
        if group is not None:
            label += " › " + group.label
        label += " › " + (field_rule.label if field_rule is not None else field_key)
    return label


def record_heading(section: str, record: RecordRule, title: str) -> str:
    rule = SECTIONS[section]
    return title if len(rule.records) == 1 and not rule.fields else f"{record.label} — {title}"


def _record_for_heading(section: str, title: str) -> tuple[RecordRule, str] | None:
    rule = SECTIONS[section]
    for record in rule.records:
        prefix = f"{record.label} — "
        name = title.removeprefix(prefix) if rule.fields or len(rule.records) > 1 else title
        if (not rule.fields and len(rule.records) == 1 or title.startswith(prefix)) and valid_record_title(name):
            return record, name
    return None


def field_value_valid(section: str, rule: FieldRule, value: str) -> bool:
    value = value.strip()
    if rule.validation.kind == "title_status":
        return value in rule.validation.allowed_values
    if rule.validation.kind == "text":
        return bool(value and substantive_text(value, literal=True))
    if not value or _FIELD_PLACEHOLDER.fullmatch(value) or not substantive_text(value):
        return False
    if rule.validation.kind == "single_genre":
        return not any(separator in value for separator in (",", "，", ";", "；", "\n", "\r"))
    if rule.validation.kind == "character_name":
        if value.startswith("의도적으로 이름 없음"):
            match = _OMISSION.fullmatch(value)
            return bool(match and all(
                item.strip() and not _FIELD_PLACEHOLDER.fullmatch(item.strip()) and substantive_text(item)
                for item in match.groups()
            ))
        if re.search(r"(?:이름[ ]*(?:미정|미확정|미결정|나중에)|임시[ ]*호칭)", value):
            return False
        if _GENERIC_NAME.fullmatch(value) or (
            re.match(r"([^（(—:]+)[（(—:]", value)
            and _GENERIC_NAME.fullmatch(re.match(r"([^（(—:]+)[（(—:]", value)[1].strip())
        ):
            return False
        return True
    return True


def field_rule_for_scope(key: str) -> tuple[str, FieldRule]:
    section, kind, title, field_key = _scope_parts(key)
    rule = SECTIONS[section]
    if kind is None:
        fields = rule.fields
    else:
        record = _record_rule(section, kind)
        if record is None or not title:
            raise ValueError("Choose an existing outline record.")
        fields = record.fields
    match = next((field for field in fields if field.key == field_key), None)
    if match is None:
        raise ValueError("Choose a known outline field.")
    return section, match


def placeholder_field_value(value: str) -> bool:
    return _FIELD_PLACEHOLDER.fullmatch(value.strip()) is not None


def _field_ranges(text: str, tokens: list[Token], lines: tuple[int, ...],
                  start: int, end: int, labels: dict[str, FieldRule]) -> dict[str, list[tuple[int, int, str]]]:
    ranges: dict[str, list[tuple[int, int, str]]] = {}
    for token in tokens:
        if token.type != "list_item_open" or token.level != 1 or token.map is None:
            continue
        left, right = lines[token.map[0]], min(lines[token.map[1]], end)
        if not start <= left < end:
            continue
        match = _FIELD_LINE.match(text[left:right])
        if match is None or match[1] not in labels:
            continue
        rule = labels[match[1]]
        value = text[left + match.start(2):right].strip()
        ranges.setdefault(rule.key, []).append((left, right, value))
    return ranges


def _unclassified_ranges(text: str, scope: str, start: int, end: int,
                         occupied: list[tuple[int, int]]) -> list[UnclassifiedOutlineRange]:
    ranges = []
    for left, right in (*sorted(occupied), (end, end)):
        if start < left and text[start:left].strip():
            ranges.append(UnclassifiedOutlineRange(scope, start, left))
        start = max(start, right)
    return ranges


def _inspect_fields(
    text: str, tokens: list[Token], lines: tuple[int, ...], parent: str, section: str,
    fields: tuple[FieldRule, ...], start: int, end: int, inherited_need: str,
    *, exists: bool,
) -> tuple[list[OutlineTarget], list[UnclassifiedOutlineRange], list[str]]:
    by_label = {rule.label: rule for rule in fields}
    ranges = _field_ranges(text, tokens, lines, start, end, by_label) if exists else {}
    targets, problems, occupied = [], [], []
    for rule in fields:
        matches = ranges.get(rule.key, [])
        occupied.extend((left, right) for left, right, _ in matches)
        key = field_scope(parent, rule.key)
        need = "optional" if inherited_need == "optional" else (
            "conditional" if inherited_need == "conditional" and rule.need == "required" else rule.need
        )
        required = need == "required"
        if len(matches) > 1:
            problems.append(f"Duplicate outline field: {scope_label(key)}")
        left, right, value = matches[0] if matches else (None, None, "")
        valid = len(matches) == 1 and field_value_valid(section, rule, value)
        targets.append(OutlineTarget(
            key, scope_label(key), "field", need, required,
            guide_rule(rule), parent, left, right, value, valid,
            local_need=rule.need, purpose=rule.purpose, spec_id=rule.id,
        ))
    return targets, _unclassified_ranges(text, parent, start, end, occupied) if exists else [], problems


def _inspect_targets(text: str, tokens: list[Token], lines: tuple[int, ...],
                     sections: tuple[OutlineSection, ...], preset: OutlinePreset,
                     header_start: int, header_end: int,
                     metadata: tuple[tuple[int, int], ...]) -> tuple[
                         tuple[OutlineTarget, ...], tuple[UnclassifiedOutlineRange, ...], tuple[str, ...]
                     ]:
    targets: list[OutlineTarget] = []
    unclassified = _unclassified_ranges(text, "overall", header_start, header_end, list(metadata))
    problems: list[str] = []
    index = {section.key: section for section in sections}
    for rule in rules_for(preset, tuple(index)):
        section = index.get(rule.key)
        need = section_need(preset, rule)
        bound = section.details[0].start if section and section.details else section.end if section else 0
        field_targets, residue, errors = _inspect_fields(
            text, tokens, lines, rule.key, rule.key, rule.fields, section.heading_end if section else 0, bound,
            need, exists=section is not None,
        )
        visible_groups = set()
        for item in field_targets:
            _, _, _, field_key = _scope_parts(item.key)
            group = _field_group(rule.key, field_key)
            if group is not None:
                group_key = fixed_group_scope(rule.key, group.key)
                if group_key not in visible_groups:
                    children = [target for target in field_targets
                                if any(target.key == field_scope(rule.key, key) for key in group.fields)]
                    required = any(target.required for target in children)
                    group_need = "required" if required else (
                        "conditional" if any(target.need == "conditional" for target in children) else "optional"
                    )
                    targets.append(OutlineTarget(
                        group_key, scope_label(group_key), "fixed_group", group_need, required, guide_rule(group),
                        rule.key, has_content=any(target.has_content for target in children),
                        local_need=group.need, purpose=group.purpose, spec_id=group.id,
                    ))
                    visible_groups.add(group_key)
                item = replace(item, parent=group_key)
            targets.append(item)
        unclassified.extend(residue)
        problems.extend(errors)
        records: dict[str, list[tuple[_Heading, int, RecordRule, str]]] = {}
        if section is not None:
            for i, child in enumerate(section.details):
                end = section.details[i + 1].start if i + 1 < len(section.details) else section.end
                match = _record_for_heading(rule.key, child.title)
                if match is None:
                    unclassified.extend(_unclassified_ranges(text, rule.key, child.start, end, []))
                    continue
                record, title = match
                records.setdefault(record.key, []).append((child, end, record, title))
        for group in rule.records:
            entries = records.get(group.key, [])
            group_key = record_scope(rule.key, group.key)
            group_need = "optional" if need == "optional" else group.need
            targets.append(OutlineTarget(
                group_key, scope_label(group_key), "group", group_need, group_need == "required",
                guide_rule(group), rule.key, has_content=bool(entries), local_need=group.need, purpose=group.purpose, spec_id=group.id,
            ))
            for child, end, record, title in entries:
                key = record_scope(rule.key, group.key, title)
                record_fields, residue, errors = _inspect_fields(
                    text, tokens, lines, key, rule.key, record.fields, child.end, end, group_need, exists=True,
                )
                targets.append(OutlineTarget(
                    key, scope_label(key), "record", group_need, group_need == "required", guide_rule(record),
                    group_key, child.start, end, text[child.end:end], any(item.has_content for item in record_fields),
                    local_need=record.need, purpose=record.purpose, spec_id=record.id,
                ))
                targets.extend(record_fields)
                unclassified.extend(residue)
                problems.extend(errors)
    for section in sections:
        if section.key not in SECTIONS:
            unclassified.extend(_unclassified_ranges(text, section.key, section.heading_end, section.end, []))
    return tuple(targets), tuple(unclassified), tuple(problems)


def field_inventory(structure: OutlineStructure) -> dict[str, str]:
    """Actual structured fields and record identities for scope-preserving edits."""
    return {
        target.key: target.text if target.kind == "field" else ""
        for target in structure.targets if target.start is not None
    }


def required_sections(structure: OutlineStructure) -> tuple[str, ...]:
    if structure.preset is None:
        return ()
    if not structure.structured:
        return REQUIRED_SECTIONS[structure.preset]
    return tuple(rule.key for rule in rules_for(structure.preset) if rule.need == "required")


def upgrade_outline(text: str) -> str:
    """Introduce the structured format and standard headings, preserving writer body bytes."""
    before = inspect_outline(text)
    if before.structured:
        return text
    if before.preset is None or before.problems:
        raise ValueError("Choose a valid preset outline before upgrading its structure.")
    newline = newline_for(text)
    tokens, lines = markdown_tokens(text)
    headings = _headings(tokens, lines)
    title = headings[0]
    end = headings[1].start if len(headings) > 1 else len(text)
    presets, _, _ = _metadata(text, tokens, lines, title.end, end)
    edits = [
        (heading.start, heading.end, f"## {STRUCTURED_SECTION_TITLES[_SECTIONS_BY_TITLE[heading.title]]}{newline}")
        for heading in headings if heading.level == 2 and _SECTIONS_BY_TITLE.get(heading.title) in STRUCTURED_SECTION_TITLES
        and heading.title != STRUCTURED_SECTION_TITLES[_SECTIONS_BY_TITLE[heading.title]]
    ]
    for start, stop, replacement in reversed(edits):
        text = text[:start] + replacement + text[stop:]
    text = insert_block(text, presets[0].end, f"- 개요 형식: {STRUCTURED_MARKER}")
    if not inspect_outline(text).structured:
        raise ValueError("The outline could not be upgraded safely.")
    return text


def _inspect_sections(
    text: str, tokens: list[Token], headings: tuple[_Heading, ...], *, structured: bool,
) -> tuple[tuple[OutlineSection, ...], tuple[str, ...]]:
    section_titles = _STRUCTURED_TITLES if structured else _SECTIONS_BY_TITLE
    sections = []
    problems = []
    seen: set[str] = set()
    index = 0
    while index < len(headings):
        heading = headings[index]
        if heading.level != 2 or heading.title not in section_titles:
            problems.append(f"Invalid outline heading: {heading.title}")
            index += 1
            continue
        key = section_titles[heading.title]
        if key in seen:
            problems.append(f"Duplicate outline section: {heading.title}")
        seen.add(key)
        index += 1
        children = []
        details: set[str] = set()
        while index < len(headings) and headings[index].level > 2:
            child = headings[index]
            index += 1
            identity = unicodedata.normalize("NFC", child.title) if structured else child.title
            if child.level != 3 or identity in details:
                problems.append(f"Invalid or duplicate outline detail: {child.title}")
                continue
            try:
                if structured:
                    if not valid_record_title(child.title):
                        raise ValueError("Invalid record title.")
                else:
                    Destination(key, child.title)
            except ValueError:
                problems.append(f"Invalid outline detail: {child.title}")
                continue
            details.add(identity)
            children.append(child)
        next_heading = headings[index] if index < len(headings) else None
        end = len(text) if next_heading is None else next_heading.start
        token_end = len(tokens) if next_heading is None else next_heading.token_index
        sections.append(OutlineSection(
            key, text[heading.end:end], _substantive(tokens[heading.token_index + 3:token_end]),
            heading.start, end, heading.end, tuple(children),
        ))
    return tuple(sections), tuple(problems)


def inspect_outline(text: str) -> OutlineStructure:
    tokens, lines = markdown_tokens(text)
    headings = _headings(tokens, lines)
    title = headings[0] if headings and headings[0].level == 1 and headings[0].title == _TITLE else None
    heading_valid = (
        title is not None and not text[:title.start].strip()
        and sum(heading.level == 1 for heading in headings) == 1
    )
    end = headings[1].start if title is not None and len(headings) > 1 else len(text)
    presets, deferred_items, formats = _metadata(text, tokens, lines, title.end, end) if title else ((), (), ())
    preset = _PRESETS_BY_TITLE.get(presets[0].title) if len(presets) == 1 else None
    structured = len(formats) == 1 and formats[0].title == STRUCTURED_MARKER
    section_titles = _STRUCTURED_TITLES if structured else _SECTIONS_BY_TITLE
    deferred_keys = tuple(
        section_titles.get(item.title, item.title if structured and valid_scope(item.title) else None)
        for item in deferred_items
    )
    metadata_valid = (
        preset is not None and (not formats or structured)
        and None not in deferred_keys and "overall" not in deferred_keys
        and len(set(deferred_keys)) == len(deferred_keys)
    )
    sections, problems = _inspect_sections(text, tokens, headings[1:] if title else headings, structured=structured)
    if not heading_valid:
        problems += ("An outline requires one top-level title.",)
    if not metadata_valid:
        problems += (("An outline requires a recognized preset, format and valid deferred sections." if formats
                      else "An outline requires a recognized preset and valid deferred sections."),)
    blank = not text.strip() or (
        heading_valid and _scaffold_only(text, headings, (*presets, *deferred_items, *formats),
                                        structured=structured)
    )
    metadata = tuple((item.start, item.end) for item in (*presets, *deferred_items, *formats)) if metadata_valid else ()
    targets, unclassified = (), ()
    if structured and preset is not None:
        targets, unclassified, field_problems = _inspect_targets(
            text, tokens, lines, sections, preset, title.end if title else 0, end, metadata,
        )
        problems += field_problems
    return OutlineStructure(
        preset, sections, frozenset(key for key in deferred_keys if key is not None),
        problems, heading_valid, metadata_valid, blank, metadata, structured, targets, unclassified,
    )


def _scaffold_only(
    text: str, headings: tuple[_Heading, ...], metadata: tuple[_Heading, ...], *, structured: bool,
) -> bool:
    structural = [
        (heading.start, heading.end) for heading in headings
        if heading.level == 1
        or (heading.level == 2 and heading.title in (_STRUCTURED_TITLES if structured else _SECTIONS_BY_TITLE))
        or (heading.level == 3 and heading.title in DETAIL_PARENTS)
    ]
    structural.extend((item.start, item.end) for item in metadata)
    end = 0
    for start, stop in sorted(structural):
        if text[end:start].strip():
            return False
        end = max(end, stop)
    return not text[end:].strip()


def declared_outline_preset(text: str) -> OutlinePreset | None:
    """Recognize the v3 preset document even while its sections are incomplete."""
    structure = inspect_outline(text)
    return structure.preset if structure.heading_valid else None


def start_outline(preset: OutlinePreset) -> str:
    return f"# {_TITLE}\n\n- 기본 조합: {PRESET_TITLES[preset]}\n"


def blank_outline_with_preset(text: str, preset: OutlinePreset) -> str:
    if not text.strip():
        return start_outline(preset)
    newline = newline_for(text)
    tokens, lines = markdown_tokens(text)
    headings = _headings(tokens, lines)
    title = headings[0]
    header_end = headings[1].start if len(headings) > 1 else len(text)
    existing, _, _ = _metadata(text, tokens, lines, title.end, header_end)
    if len(existing) == 1:
        item = existing[0]
        line = text[item.start:item.end]
        marker, value = line.split(":", 1)
        prefix = value[:len(value) - len(value.lstrip(" \t"))]
        suffix = value[len(value.rstrip()):]
        return text[:item.start] + f"{marker}:{prefix}{PRESET_TITLES[preset]}{suffix}" + text[item.end:]
    return insert_block(text, title.end, f"- 기본 조합: {PRESET_TITLES[preset]}{newline}")


def change_deferral(text: str, section: str, deferred: bool) -> str:
    structure = inspect_outline(text)
    if (
        structure.preset is None or not structure.metadata_valid or section == "overall"
        or (not valid_scope(section) if structure.structured else section not in SECTION_TITLES)
    ):
        raise ValueError("Choose a preset and a known section to defer.")
    if deferred == (section in structure.deferred):
        return text
    tokens, lines = markdown_tokens(text)
    headings = _headings(tokens, lines)
    title = headings[0]
    end = headings[1].start if len(headings) > 1 else len(text)
    presets, deferrals, _ = _metadata(text, tokens, lines, title.end, end)
    section_titles = _STRUCTURED_TITLES if structure.structured else _SECTIONS_BY_TITLE
    display = STRUCTURED_SECTION_TITLES.get(section, section) if structure.structured else SECTION_TITLES[section]
    if deferred:
        return insert_block(text, presets[0].end, f"- 보류 항목: {display}")
    item = next(item for item in deferrals if section_titles.get(item.title, item.title) == section)
    return text[:item.start] + text[item.end:]


def newline_for(text: str) -> str:
    match = _LINE_END.search(text)
    return match.group(0) if match else "\n"


def insert_block(text: str, position: int, body: str) -> str:
    newline = newline_for(text)
    left, right = text[:position], text[position:]
    prefix = "" if not left else _separate(left, newline)
    suffix = _separate(body, newline) if right else ("" if body.endswith(("\r", "\n")) else newline)
    return left + prefix + body + suffix + right


def _separate(text: str, newline: str) -> str:
    if text.endswith(newline * 2):
        return ""
    return newline if text.endswith(("\r", "\n")) else newline * 2


def append_to_section(
    text: str, destination: Destination, body: str, *, converting: bool = False,
) -> str:
    return _append_section_body(text, destination.section, destination.detail, body, converting=converting)


def append_structured_answer(text: str, section: str, detail: str | None, body: str) -> str:
    """Place a raw answer at the exact admitted section or existing H3 as unclassified prose."""
    structure = inspect_outline(text)
    existing = structure.section(section)
    if (
        not structure.structured or section not in ALL_SECTION_TITLES
        or (detail is not None and (
            existing is None or not any(child.title == detail for child in existing.details)
        ))
    ):
        raise ValueError("Choose a current structured section or record for this answer.")
    return _append_section_body(text, section, detail, body, converting=False)


def _append_section_body(
    text: str, section_key: str, detail_title: str | None, body: str, *, converting: bool,
) -> str:
    parsed = inspect_outline(text)
    if section_key not in ALL_SECTION_TITLES:
        raise ValueError("Choose a section or use a structured field-writing proposal.")
    if parsed.problems or not body.strip():
        raise ValueError("The outline or selected answer needs a Markdown structure correction.")
    tokens, lines = markdown_tokens(body)
    if _headings(tokens, lines):
        raise ValueError("The selected text contains headings. Edit it directly in the preview.")
    check_fences(body, tokens, lines)
    section = parsed.section(section_key)
    newline = newline_for(text)
    if section is None:
        header = f"## {section_title(section_key, parsed.structured)}{newline}{newline}"
        if detail_title is not None:
            header += f"### {detail_title}{newline}{newline}"
        position, addition = len(text), header + body
    elif detail_title is None:
        position = section.details[0].start if section.details else section.end
        addition = body
    else:
        detail_index = next(
            (index for index, detail in enumerate(section.details) if detail.title == detail_title), None,
        )
        if detail_index is None:
            position = section.end
            addition = f"### {detail_title}{newline}{newline}{body}"
        else:
            next_index = detail_index + 1
            position = section.details[next_index].start if next_index < len(section.details) else section.end
            addition = body
    result = insert_block(text, position, addition)
    verified = inspect_outline(result)
    expected_sections = {item.key for item in parsed.sections} | {section_key}
    if verified.problems or {item.key for item in verified.sections} != expected_sections:
        raise ValueError("The inserted text would change existing headings.")
    for previous in parsed.sections:
        current = verified.section(previous.key)
        assert current is not None
        expected_details = {detail.title for detail in previous.details}
        if previous.key == section_key and detail_title is not None:
            expected_details.add(detail_title)
        if {detail.title for detail in current.details} != expected_details:
            raise ValueError("The inserted text would change existing headings.")
    if parsed.structured and not converting and field_inventory(parsed) != field_inventory(verified):
        raise ValueError("This raw answer would create or change a structured field. "
                         "Ask Plot for a field-writing proposal or edit it directly in the preview.")
    return result


def check_fences(text: str, tokens: list[Token], lines: tuple[int, ...]) -> None:
    """Keep an unterminated generated block from consuming adjacent writer text."""
    for token in tokens:
        if token.type == "fence" and token.map is not None:
            start, end = token.map
            closing = text[lines[end - 1]:lines[end]].strip(" \t>\r\n")
            if end - start < 2 or len(closing) < len(token.markup) or set(closing) != {token.markup[0]}:
                raise ValueError("Close the Markdown code fence or edit the text directly.")
