"""Source coverage and deterministic assembly for Plot proposals."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from ._catalog import FIXED_GROUPS, FieldRule, SECTIONS
from ._document import (
    Destination,
    OutlinePreset,
    OutlineStructure,
    append_to_section,
    check_fences,
    inspect_outline,
    change_deferral,
    insert_block,
    markdown_tokens,
    start_outline,
    field_inventory,
    field_rule_for_scope,
    field_scope,
    fixed_group_scope,
    newline_for,
    record_heading,
    record_scope,
    required_sections,
    section_title,
    upgrade_outline,
    valid_record_title,
)

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?。！？])[ \t]+(?=\S)")
_SHORT_ABBREVIATION = re.compile(r"\b[A-Za-z]{1,3}\.$")
_TILDE_RUN = re.compile(r"~+")
_TRAILING_WHITESPACE = re.compile(r"[\r\n][ \r\n\t]*$")
_MARKDOWN_INLINE = re.compile(r"[\x60\[\]<>*\\]|(?:^|\s)_\S")


@dataclass(frozen=True, slots=True)
class SourceUnit:
    id: str
    start: int
    end: int
    text: str = field(repr=False)
    kind: str
    section: str | None


def source_units(text: str, *, sentences: bool) -> tuple[SourceUnit, ...]:
    """Find disjoint, exact ranges; omit only whitespace and recognized scaffold."""
    tokens, lines = markdown_tokens(text)
    structure = inspect_outline(text)
    if structure.structured and not sentences:
        return tuple(
            SourceUnit(f"s{index}", item.start, item.end, text[item.start:item.end], "block", item.scope)
            for index, item in enumerate(structure.unclassified, 1)
        )
    ranges: list[tuple[int, int, str]] = []
    end_of_previous = 0
    for index, token in enumerate(tokens):
        if token.level != 0 or token.nesting < 0 or token.map is None or token.type == "inline":
            continue
        start, end = lines[token.map[0]], lines[token.map[1]]
        if start < end_of_previous:
            continue
        if text[end_of_previous:start].strip():
            ranges.append((end_of_previous, start, "block"))
        raw = text[start:end]
        if token.type == "heading_open":
            title = tokens[index + 1].content
            structural_title = (
                token.tag == "h1" and not text[:start].strip()
                and title.casefold() in ("전체 개요", "global outline")
                or token.tag == "h2" and any(section.start == start for section in structure.sections)
            )
            if not sentences or not structural_title:
                ranges.append((start, end, "heading"))
        elif token.type == "paragraph_open":
            ranges.extend(_paragraph_ranges(raw, start, end, sentences))
        elif token.type == "bullet_list_open":
            ranges.extend((left, right, "block") for left, right in _without_metadata(
                start, end, structure.metadata_ranges,
            ))
        else:
            ranges.append((start, end, "block"))
        end_of_previous = end
    if text[end_of_previous:].strip():
        ranges.append((end_of_previous, len(text), "block"))
    return tuple(
        SourceUnit(f"s{index}", start, end, text[start:end], kind, _containing_section(structure, start))
        for index, (start, end, kind) in enumerate(ranges, 1)
        if text[start:end].strip()
    )


def _without_metadata(
    start: int, end: int, metadata: tuple[tuple[int, int], ...],
) -> list[tuple[int, int]]:
    """Retain writer items in a list that also holds structural declarations."""
    spans = []
    previous = start
    for metadata_start, metadata_end in sorted(metadata):
        if start <= metadata_start < metadata_end <= end:
            if previous < metadata_start:
                spans.append((previous, metadata_start))
            previous = metadata_end
    if previous < end:
        spans.append((previous, end))
    return spans


def _containing_section(structure: OutlineStructure, start: int) -> str | None:
    return next((section.key for section in structure.sections if section.start <= start < section.end), None)


def _paragraph_ranges(raw: str, start: int, end: int, sentences: bool) -> list[tuple[int, int, str]]:
    if not sentences or _MARKDOWN_INLINE.search(raw) or any(char in raw for char in '"“”‘’'):
        return [(start, end, "text")]
    cuts = [start]
    for match in _SENTENCE_BOUNDARY.finditer(raw):
        if not _SHORT_ABBREVIATION.search(raw, max(0, match.start() - 5), match.start()):
            cuts.append(start + match.end())
    cuts.append(end)
    return [(left, right, "text") for left, right in zip(cuts, cuts[1:])]


@dataclass(frozen=True, slots=True)
class ConversionUnit:
    action: str
    destination: Destination | None
    replacement: str | None = field(repr=False)
    merge_into: str | None = None


@dataclass(frozen=True, slots=True)
class ConversionSource:
    previous: OutlinePreset | None
    units: tuple[SourceUnit, ...]
    shared: tuple[str, ...] = field(repr=False)
    deferred: frozenset[str]
    structured: bool = False


def conversion_source(original: str, target: OutlinePreset) -> ConversionSource:
    structure = inspect_outline(original)
    shared = []
    if structure.preset is not None and structure.preset != target:
        target_base = start_outline(target)
        if structure.structured:
            target_base = upgrade_outline(target_base)
        required = set(required_sections(structure)).intersection(required_sections(inspect_outline(target_base)))
        for section in structure.sections:
            if section.key in required and structure.section(section.key) is not None:
                raw = original[section.start:section.end]
                if not inspect_outline(insert_block(target_base, len(target_base), raw)).problems:
                    shared.append(section)
    units = tuple(
        unit for unit in source_units(original, sentences=True)
        if not any(section.start <= unit.start and unit.end <= section.end for section in shared)
    )
    return ConversionSource(
        structure.preset, units, tuple(original[section.start:section.end] for section in shared),
        structure.deferred, structure.structured,
    )


def assemble_conversion(
    source: ConversionSource,
    target: OutlinePreset,
    plan: Mapping[str, ConversionUnit],
) -> str:
    units = source.units
    source_by_id = {unit.id: unit for unit in units}
    if set(plan) != set(source_by_id) or len(source_by_id) != len(units):
        raise ValueError("The conversion must account for each source segment.")
    positions: dict[Destination, list[str]] = {}
    kept: list[str] = []
    for unit in units:
        operation = plan[unit.id]
        if operation.action == "keep":
            kept.append(unit.text)
        elif operation.action == "place":
            if operation.destination is None or (unit.kind == "block" and operation.replacement is not None):
                raise ValueError("The conversion would alter a structured source block.")
            body = unit.text if operation.replacement is None else operation.replacement
            if not body.strip():
                raise ValueError("The conversion would replace a source segment with empty text.")
            positions.setdefault(operation.destination, []).append(body)
        elif operation.action == "merge":
            leader_id = operation.merge_into
            leader_unit = source_by_id.get(leader_id) if leader_id is not None else None
            if (
                leader_unit is None or leader_unit.kind != "text" or unit.kind != "text"
                or leader_unit.start >= unit.start
            ):
                raise ValueError("Invalid source merge.")
            leader = plan[leader_unit.id]
            if leader.action != "place" or leader.replacement is None:
                kept.append(unit.text)
        else:
            raise ValueError("Unknown conversion action.")
    converted = start_outline(target)
    if source.structured:
        converted = upgrade_outline(converted)
    for key in sorted(source.deferred):
        converted = change_deferral(converted, key, True)
    if kept:
        # Literal source preserves ambiguous headings and metadata without
        # interpreting them as sections of the destination preset.
        raw = "\n".join(kept)
        fence = "~" * max(3, 1 + max((len(match.group()) for match in _TILDE_RUN.finditer(raw)), default=0))
        converted = insert_block(converted, len(converted), f"{fence}\n{raw}\n{fence}")
    for raw in source.shared:
        converted = insert_block(converted, len(converted), raw)
    for destination, bodies in positions.items():
        converted = append_to_section(converted, destination, "\n\n".join(bodies), converting=source.structured)
    if inspect_outline(converted).problems:
        raise ValueError("The conversion would create an invalid outline structure.")
    return converted


@dataclass(frozen=True, slots=True)
class StructuredEdit:
    scope: str
    original: str
    replacement: str
    text: str


def _field_line(section: str, rule: FieldRule, value: str, newline: str) -> str:
    """Keep a generated field in one literal list item, never a new Markdown block."""
    if (
        not isinstance(value, str) or not value.strip() or value != value.strip()
        or any(ord(character) < 32 for character in value)
    ):
        raise ValueError(f"Write one nonblank line for {rule.label} or leave it undecided.")
    if rule.validation.kind == "title_status" and value not in rule.validation.allowed_values:
        raise ValueError(f"Choose the title status from {', '.join(rule.validation.allowed_values)}.")
    if rule.validation.kind == "single_genre" and any(separator in value for separator in (",", "，", ";", "；")):
        raise ValueError("Write one main genre name.")
    return f"- {rule.label}: {value}{newline}"


def _field_lines(section: str, fields: tuple[FieldRule, ...], values: object, newline: str) -> tuple[str, dict[str, str]]:
    if not isinstance(values, dict) or values.keys() != {rule.key for rule in fields}:
        raise ValueError("The writing proposal does not match the available fields.")
    selected = {rule.key: values[rule.key] for rule in fields if values[rule.key] is not None}
    if not selected:
        raise ValueError("Include at least one proposed draft field.")
    return "".join(_field_line(section, rule, selected[rule.key], newline)
                   for rule in fields if rule.key in selected), selected


def _new_section_text(section: str, content: str, newline: str) -> str:
    return f"## {section_title(section, True)}{newline}{newline}{content}"


def _section_insert(text: str, structure: OutlineStructure, section: str, body: str,
                    *, singleton: bool, newline: str) -> str:
    existing = structure.section(section)
    if existing is None:
        return insert_block(text, len(text), _new_section_text(section, body, newline))
    position = existing.details[0].start if singleton and existing.details else existing.end
    return insert_block(text, position, body)


def _set_field(text: str, structure: OutlineStructure, operation: Mapping[str, object],
               newline: str) -> StructuredEdit:
    target_key, value = operation["target"], operation["value"]
    target = structure.target(target_key)
    if target is None or target.kind != "field":
        raise ValueError("Choose a current outline field.")
    section, rule = field_rule_for_scope(target.key)
    if value is None and target.start is None:
        raise ValueError("There is no existing field value to clear.")
    line = "" if value is None else _field_line(section, rule, value, newline)
    original = ""
    if target.start is not None:
        original = text[target.start:target.end]
        trailing = _TRAILING_WHITESPACE.search(original)
        replacement = "" if not line else line.rstrip("\r\n") + (
            trailing.group() if trailing is not None else newline
        )
        result = text[:target.start] + replacement + text[target.end:]
    else:
        parent = structure.target(target.parent)
        if parent is not None and parent.kind != "fixed_group":
            if parent.kind != "record" or parent.end is None:
                raise ValueError("Create the containing outline record first.")
            result = insert_block(text, parent.end, line)
        else:
            result = _section_insert(text, structure, section, line, singleton=True, newline=newline)
    expected = field_inventory(structure)
    if value is None:
        del expected[target.key]
    else:
        expected[target.key] = value
    _verify_structured_result(result, structure, expected)
    return StructuredEdit(target.key, original, line, result)


def _create_section(text: str, structure: OutlineStructure, operation: Mapping[str, object],
                    newline: str) -> StructuredEdit:
    section = operation["section"]
    rule = SECTIONS[section]
    fields, values = _field_lines(section, rule.fields, operation["values"], newline)
    if any(item.start is not None and item.key.startswith(section + "/f:") for item in structure.targets):
        raise ValueError("Revise an existing section one field at a time.")
    result = _section_insert(text, structure, section, fields, singleton=True, newline=newline)
    expected = {**field_inventory(structure), **{field_scope(section, key): value for key, value in values.items()}}
    _verify_structured_result(result, structure, expected)
    return StructuredEdit(section, "", fields, result)


def _create_group(text: str, structure: OutlineStructure, operation: Mapping[str, object],
                  newline: str) -> StructuredEdit:
    section, group_key = operation["section"], operation["group"]
    group = next((item for item in FIXED_GROUPS.get(section, ()) if item.key == group_key), None)
    if group is None:
        raise ValueError("Choose a known fixed group.")
    rules = tuple(rule for rule in SECTIONS[section].fields if rule.key in group.fields)
    if any(
        (target := structure.target(field_scope(section, rule.key))) is not None and target.start is not None
        for rule in rules
    ):
        raise ValueError("Revise the existing fixed group one field at a time.")
    body, values = _field_lines(section, rules, operation["values"], newline)
    result = _section_insert(text, structure, section, body, singleton=True, newline=newline)
    expected = {**field_inventory(structure), **{field_scope(section, key): value for key, value in values.items()}}
    _verify_structured_result(result, structure, expected)
    return StructuredEdit(fixed_group_scope(section, group_key), "", body, result)


def _create_record(text: str, structure: OutlineStructure, operation: Mapping[str, object],
                   newline: str) -> StructuredEdit:
    section, kind, title = operation["section"], operation["kind"], operation["title"]
    record = next((item for item in SECTIONS[section].records if item.key == kind), None)
    if record is None or not isinstance(title, str) or not valid_record_title(title):
        raise ValueError("Choose a valid record title and kind within the section.")
    heading = record_heading(section, record, title)
    if not valid_record_title(heading):
        raise ValueError("Use a shorter plain record heading.")
    target = record_scope(section, kind, title)
    if structure.target(target) is not None:
        raise ValueError("Use a distinct record title or revise the existing record's field.")
    fields, values = _field_lines(section, record.fields, operation["values"], newline)
    replacement = f"### {heading}{newline}{newline}{fields}"
    result = _section_insert(text, structure, section, replacement, singleton=False, newline=newline)
    expected = {**field_inventory(structure), target: "",
                **{field_scope(target, key): value for key, value in values.items()}}
    _verify_structured_result(result, structure, expected)
    return StructuredEdit(target, "", replacement, result)


def _verify_structured_result(text: str, previous: OutlineStructure, expected: dict[str, str]) -> None:
    current = inspect_outline(text)
    if (
        current.problems or not current.structured or current.preset != previous.preset
        or current.deferred != previous.deferred or field_inventory(current) != expected
    ):
        raise ValueError("The proposal would change unintended structured outline content.")


def structured_edit(text: str, operation: Mapping[str, object]) -> StructuredEdit:
    """Assemble an exact target change and leave all other source bytes alone."""
    structure = inspect_outline(text)
    action = operation["operation"]
    if action == "upgrade_structure":
        upgraded = upgrade_outline(text)
        return StructuredEdit("overall", text, upgraded, upgraded)
    if structure.preset is None or structure.problems:
        raise ValueError("Choose a valid outline before using its fields.")
    if not structure.structured:
        if not structure.blank:
            raise ValueError("Approve the structured format before writing structured fields.")
        text = upgrade_outline(text)
        structure = inspect_outline(text)
    newline = newline_for(text)
    if action == "set_field":
        return _set_field(text, structure, operation, newline)
    if action == "create_section":
        return _create_section(text, structure, operation, newline)
    if action == "create_record":
        return _create_record(text, structure, operation, newline)
    if action == "create_group":
        return _create_group(text, structure, operation, newline)
    raise ValueError("Unknown structured outline operation.")


def edited_source(text: str, unit: SourceUnit, replacement: str) -> str:
    if text[unit.start:unit.end] != unit.text:
        raise ValueError("The text in the change proposal is no longer current.")
    before = inspect_outline(text)
    if unit.kind == "heading":
        raise ValueError("Edit headings directly in the preview.")
    if before.structured and not any(
        item.start <= unit.start < unit.end <= item.end and item.scope == unit.section
        for item in before.unclassified
    ):
        raise ValueError("Use a field-writing proposal for structured outline fields.")
    tail = _TRAILING_WHITESPACE.search(unit.text)
    if tail is not None and replacement and not replacement.endswith(("\n", "\r")):
        replacement += tail.group()
    tokens, lines = markdown_tokens(replacement)
    check_fences(replacement, tokens, lines)
    after = text[:unit.start] + replacement + text[unit.end:]
    after_structure = inspect_outline(after)
    expected_layout = layout_signature(text[:unit.start] + text[unit.end:]) if before.structured else layout_signature(text)
    if (
        layout_signature(after) != expected_layout or after_structure.preset != before.preset
        or after_structure.deferred != before.deferred or after_structure.metadata_valid != before.metadata_valid
        or after_structure.structured != before.structured
        or (before.structured and field_inventory(after_structure) != field_inventory(before))
    ):
        raise ValueError("The proposed edit would change the outline's headings or metadata.")
    return after


def layout_signature(text: str) -> tuple[tuple[int, str], ...]:
    tokens, _ = markdown_tokens(text)
    return tuple(
        (int(token.tag[1:]), tokens[index + 1].content)
        for index, token in enumerate(tokens) if token.type == "heading_open" and token.level == 0
    )
