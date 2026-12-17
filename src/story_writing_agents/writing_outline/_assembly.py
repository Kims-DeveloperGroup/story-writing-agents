"""Source coverage and deterministic assembly for Plot proposals."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from ._document import (
    REQUIRED_SECTIONS,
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


def conversion_source(original: str, target: OutlinePreset) -> ConversionSource:
    structure = inspect_outline(original)
    shared = []
    if structure.preset is not None and structure.preset != target:
        required = set(REQUIRED_SECTIONS[structure.preset]).intersection(REQUIRED_SECTIONS[target])
        for section in structure.sections:
            if section.key in required and structure.section(section.key) is not None:
                raw = original[section.start:section.end]
                if not inspect_outline(insert_block(start_outline(target), len(start_outline(target)), raw)).problems:
                    shared.append(section)
    units = tuple(
        unit for unit in source_units(original, sentences=True)
        if not any(section.start <= unit.start and unit.end <= section.end for section in shared)
    )
    return ConversionSource(
        structure.preset, units, tuple(original[section.start:section.end] for section in shared),
        structure.deferred,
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
        converted = append_to_section(converted, destination, "\n\n".join(bodies))
    if inspect_outline(converted).problems:
        raise ValueError("The conversion would create an invalid outline structure.")
    return converted


def edited_source(text: str, unit: SourceUnit, replacement: str) -> str:
    if text[unit.start:unit.end] != unit.text:
        raise ValueError("The text in the change proposal is no longer current.")
    before = inspect_outline(text)
    if unit.kind == "heading":
        raise ValueError("Edit headings directly in the preview.")
    tail = _TRAILING_WHITESPACE.search(unit.text)
    if tail is not None and replacement and not replacement.endswith(("\n", "\r")):
        replacement += tail.group()
    tokens, lines = markdown_tokens(replacement)
    check_fences(replacement, tokens, lines)
    after = text[:unit.start] + replacement + text[unit.end:]
    after_structure = inspect_outline(after)
    if (
        layout_signature(after) != layout_signature(text) or after_structure.preset != before.preset
        or after_structure.deferred != before.deferred or after_structure.metadata_valid != before.metadata_valid
    ):
        raise ValueError("The proposed edit would change the outline's headings or metadata.")
    return after


def layout_signature(text: str) -> tuple[tuple[int, str], ...]:
    tokens, _ = markdown_tokens(text)
    return tuple(
        (int(token.tag[1:]), tokens[index + 1].content)
        for index, token in enumerate(tokens) if token.type == "heading_open" and token.level == 0
    )
