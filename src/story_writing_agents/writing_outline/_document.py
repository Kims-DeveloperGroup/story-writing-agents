"""Preset declarations and structure of the v3 overall outline."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from markdown_it import MarkdownIt
from markdown_it.token import Token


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
_META_ITEM = re.compile(r"- (기본 조합|보류 항목):[ \t]*(.*)")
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
class OutlineStructure:
    preset: OutlinePreset | None
    sections: tuple[OutlineSection, ...]
    deferred: frozenset[str]
    problems: tuple[str, ...]
    heading_valid: bool
    metadata_valid: bool
    blank: bool
    metadata_ranges: tuple[tuple[int, int], ...]

    def section(self, key: str) -> OutlineSection | None:
        matches = tuple(section for section in self.sections if section.key == key)
        return matches[0] if len(matches) == 1 else None

    def structural_status(self, key: str) -> str:
        section = self.section(key)
        if key in self.deferred:
            return "deferred"
        if not self.heading_valid or section is None:
            return "missing"
        return "present" if section.has_content else "empty"


@dataclass(frozen=True, slots=True)
class Destination:
    section: str
    detail: str | None = None

    def __post_init__(self) -> None:
        if self.section not in SECTION_TITLES:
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
) -> tuple[tuple[_Heading, ...], tuple[_Heading, ...]]:
    presets = []
    deferrals = []
    for index, token in enumerate(tokens):
        if token.type != "list_item_open" or token.level != 1 or token.map is None:
            continue
        item_start, item_end = lines[token.map[0]], lines[token.map[1]]
        if not start <= item_start < end:
            continue
        match = _META_ITEM.fullmatch(text[item_start:item_end].rstrip())
        if match is not None:
            group = presets if match[1] == "기본 조합" else deferrals
            group.append(_Heading(0, match[2], item_start, item_end, index))
    return tuple(presets), tuple(deferrals)


def _substantive(tokens: list[Token]) -> bool:
    for index, token in enumerate(tokens):
        if token.type == "inline" and (index == 0 or tokens[index - 1].type != "heading_open"):
            if token.content.strip() and _PLACEHOLDER.fullmatch(token.content.strip()) is None:
                return True
        if token.type in {"fence", "code_block"} and token.content.strip():
            return True
    return False


def substantive_text(text: str) -> bool:
    """Use the same Markdown and placeholder rules as section inspection."""
    tokens, _ = markdown_tokens(text)
    return _substantive(tokens)


def substantive_evidence(text: str, evidence: str) -> bool:
    """Qualify a verbatim quote within an actual substantive Markdown span."""
    if evidence not in text or not substantive_text(evidence):
        return False
    tokens, _ = markdown_tokens(text)
    quote = _LINE_END.sub("\n", evidence)
    for index, token in enumerate(tokens):
        if token.type == "inline" and (index == 0 or tokens[index - 1].type != "heading_open"):
            content = token.content
        elif token.type in ("fence", "code_block"):
            content = token.content
        else:
            continue
        # Work within a Markdown inline/code unit. A placeholder line cannot
        # borrow substantive evidence from a different line in that unit.
        run: list[str] = []
        for line in _LINE_END.sub("\n", content).split("\n"):
            if line.strip() and _PLACEHOLDER.fullmatch(line.strip()) is not None:
                if quote in "\n".join(run):
                    return True
                run = []
            else:
                run.append(line)
        if quote in "\n".join(run):
            return True
    return False


def _inspect_sections(
    text: str, tokens: list[Token], headings: tuple[_Heading, ...],
) -> tuple[tuple[OutlineSection, ...], tuple[str, ...]]:
    sections = []
    problems = []
    seen: set[str] = set()
    index = 0
    while index < len(headings):
        heading = headings[index]
        if heading.level != 2 or heading.title not in _SECTIONS_BY_TITLE:
            problems.append(f"Invalid outline heading: {heading.title}")
            index += 1
            continue
        key = _SECTIONS_BY_TITLE[heading.title]
        if key in seen:
            problems.append(f"Duplicate outline section: {heading.title}")
        seen.add(key)
        index += 1
        children = []
        details: set[str] = set()
        while index < len(headings) and headings[index].level > 2:
            child = headings[index]
            index += 1
            if child.level != 3 or child.title in details:
                problems.append(f"Invalid or duplicate outline detail: {child.title}")
                continue
            try:
                Destination(key, child.title)
            except ValueError:
                problems.append(f"Invalid outline detail: {child.title}")
                continue
            details.add(child.title)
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
    presets, deferred_items = _metadata(text, tokens, lines, title.end, end) if title else ((), ())
    preset = _PRESETS_BY_TITLE.get(presets[0].title) if len(presets) == 1 else None
    deferred_keys = tuple(_SECTIONS_BY_TITLE.get(item.title) for item in deferred_items)
    metadata_valid = (
        preset is not None and None not in deferred_keys and len(set(deferred_keys)) == len(deferred_keys)
    )
    sections, problems = _inspect_sections(text, tokens, headings[1:] if title else headings)
    if not heading_valid:
        problems += ("An outline requires one top-level title.",)
    if not metadata_valid:
        problems += ("An outline requires a recognized preset and valid deferred sections.",)
    blank = not text.strip() or (
        heading_valid and _scaffold_only(text, headings, (*presets, *deferred_items))
    )
    return OutlineStructure(
        preset, sections, frozenset(key for key in deferred_keys if key is not None),
        problems, heading_valid, metadata_valid, blank,
        tuple((item.start, item.end) for item in (*presets, *deferred_items)) if metadata_valid else (),
    )


def _scaffold_only(
    text: str, headings: tuple[_Heading, ...], metadata: tuple[_Heading, ...],
) -> bool:
    structural = [
        (heading.start, heading.end) for heading in headings
        if heading.level == 1
        or (heading.level == 2 and heading.title in _SECTIONS_BY_TITLE)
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
    existing, _ = _metadata(text, tokens, lines, title.end, header_end)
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
    if structure.preset is None or not structure.metadata_valid or section not in SECTION_TITLES:
        raise ValueError("Choose a preset and a known section to defer.")
    if deferred == (section in structure.deferred):
        return text
    tokens, lines = markdown_tokens(text)
    headings = _headings(tokens, lines)
    title = headings[0]
    end = headings[1].start if len(headings) > 1 else len(text)
    presets, deferrals = _metadata(text, tokens, lines, title.end, end)
    if deferred:
        return insert_block(text, presets[0].end, f"- 보류 항목: {SECTION_TITLES[section]}")
    item = next(item for item in deferrals if item.title == SECTION_TITLES[section])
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


def append_to_section(text: str, destination: Destination, body: str) -> str:
    parsed = inspect_outline(text)
    if parsed.problems or not body.strip():
        raise ValueError("The outline or selected answer needs a Markdown structure correction.")
    tokens, lines = markdown_tokens(body)
    if _headings(tokens, lines):
        raise ValueError("The selected text contains headings. Edit it directly in the preview.")
    check_fences(body, tokens, lines)
    section = parsed.section(destination.section)
    newline = newline_for(text)
    if section is None:
        header = f"## {SECTION_TITLES[destination.section]}{newline}{newline}"
        if destination.detail is not None:
            header += f"### {destination.detail}{newline}{newline}"
        position, addition = len(text), header + body
    elif destination.detail is None:
        position = section.details[0].start if section.details else section.end
        addition = body
    else:
        detail_index = next(
            (index for index, detail in enumerate(section.details) if detail.title == destination.detail), None,
        )
        if detail_index is None:
            position = section.end
            addition = f"### {destination.detail}{newline}{newline}{body}"
        else:
            next_index = detail_index + 1
            position = section.details[next_index].start if next_index < len(section.details) else section.end
            addition = body
    result = insert_block(text, position, addition)
    verified = inspect_outline(result)
    expected_sections = {item.key for item in parsed.sections} | {destination.section}
    if verified.problems or {item.key for item in verified.sections} != expected_sections:
        raise ValueError("The inserted text would change existing headings.")
    for previous in parsed.sections:
        current = verified.section(previous.key)
        assert current is not None
        expected_details = {detail.title for detail in previous.details}
        if previous.key == destination.section and destination.detail is not None:
            expected_details.add(destination.detail)
        if {detail.title for detail in current.details} != expected_details:
            raise ValueError("The inserted text would change existing headings.")
    return result

def check_fences(text: str, tokens: list[Token], lines: tuple[int, ...]) -> None:
    """Keep an unterminated generated block from consuming adjacent writer text."""
    for token in tokens:
        if token.type == "fence" and token.map is not None:
            start, end = token.map
            closing = text[lines[end - 1]:lines[end]].strip(" \t>\r\n")
            if end - start < 2 or len(closing) < len(token.markup) or set(closing) != {token.markup[0]}:
                raise ValueError("Close the Markdown code fence or edit the text directly.")
