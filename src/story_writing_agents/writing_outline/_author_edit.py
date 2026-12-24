"""Project and splice direct author edits using canonical outline target ranges."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from ._catalog import rules_for, section_need
from ._document import (
    OutlineStructure, OutlineTarget, _fixed_group, _record_for_heading, _record_rule,
    _scope_parts, field_rule_for_scope, inspect_outline, insert_block, newline_for,
    record_heading, record_scope, section_title, valid_record_title, within_scope,
)

_LINE_END = re.compile(r"\r\n|\r|\n")
# Two spaces are the field item's continuation indentation, including an
# intentionally empty author line. Unindented blank lines separate blocks.
_TRAILING_SEPARATOR = re.compile(r"(?:(?:\r\n|\r|\n)[ \t]{0,1})+\Z")


@dataclass(frozen=True, slots=True)
class EditorNode:
    key: str
    parent: str
    label: str
    kind: str
    need: str | None = None
    required: bool = False
    present: bool = False
    has_content: bool = False
    start: int | None = None
    end: int | None = None
    value: str | None = None
    title: str | None = None
    record_kind: str | None = None
    local_need: str | None = None


@dataclass(frozen=True, slots=True)
class EditorProjection:
    available: bool
    reason: str | None = None
    problem_scope: str | None = None
    nodes: tuple[EditorNode, ...] = ()


@dataclass(frozen=True, slots=True)
class AuthorChange:
    text: str
    renamed: tuple[str, str] | None = None


def _field_parts(text: str, target: OutlineTarget) -> tuple[str, str, str]:
    """Separate the source prefix, display value and untouched line separators."""
    _, rule = field_rule_for_scope(target.key)
    if target.start is None or target.end is None:
        return f"- {rule.label}: ", "", ""
    raw = text[target.start:target.end]
    prefix = f"- {rule.label}:"
    if not raw.startswith(prefix):
        raise ValueError("필드의 원문 경계를 구별할 수 없습니다.")
    if raw[len(prefix):].startswith((" ", "\t")):
        prefix += raw[len(prefix)]
    body = raw[len(prefix):]
    separator = _TRAILING_SEPARATOR.search(body)
    suffix = separator[0] if separator else ""
    body = body[:separator.start()] if separator else body
    lines = _LINE_END.split(body)
    value = "\n".join((lines[0], *(line.removeprefix("  ") for line in lines[1:])))
    return prefix, value, suffix


def _record_title(structure: OutlineStructure, target: OutlineTarget) -> str:
    section_key, _, _, _ = _scope_parts(target.key)
    section = structure.section(section_key)
    heading = next((item for item in section.details if item.start == target.start), None) if section else None
    record = _record_for_heading(section_key, heading.title) if heading else None
    if record is None:
        raise ValueError("기록 제목의 원문 경계를 구별할 수 없습니다.")
    return record[1]


def _target_node(text: str, structure: OutlineStructure, target: OutlineTarget) -> EditorNode:
    title = value = record_kind = None
    present = target.start is not None
    if target.kind == "field":
        _, rule = field_rule_for_scope(target.key)
        label = rule.label
        _, value, _ = _field_parts(text, target)
    elif target.kind == "fixed_group":
        label = _fixed_group(target.key).label
        present = any(item.start is not None and within_scope(item.key, target.key) for item in structure.targets)
    else:
        section, record_kind, _, _ = _scope_parts(target.key)
        if target.kind == "record":
            title = label = _record_title(structure, target)
        else:
            label = _record_rule(section, record_kind).label
            present = any(item.kind == "record" and item.parent == target.key for item in structure.targets)
    return EditorNode(target.key, target.parent, label, target.kind, target.need, target.required,
                      present, target.has_content, target.start, target.end, value, title, record_kind, target.local_need)


def project_editor(text: str, structure: OutlineStructure) -> EditorProjection:
    if not structure.structured:
        return EditorProjection(False, "기존 개요 형식입니다. Markdown에서 편집할 수 있습니다.", "overall")
    if structure.problems or structure.preset is None:
        return EditorProjection(False, "\n".join(structure.problems) or "개요 형식을 확인하세요.", "overall")
    try:
        nodes = []
        for rule in rules_for(structure.preset, tuple(item.key for item in structure.sections)):
            section = structure.section(rule.key)
            need = section_need(structure.preset, rule)
            nodes.append(EditorNode(rule.key, "overall", section_title(rule.key, True), "section", need,
                                    need == "required", section is not None, section.has_content if section else False,
                                    section.start if section else None, section.end if section else None,
                                    local_need=rule.need))
        # Recognized legacy top-level sections with no structured field rule
        # are still readable containers for their original unclassified bodies.
        known = {node.key for node in nodes}
        nodes.extend(EditorNode(section.key, "overall", section_title(section.key, True), "section", "optional",
                                present=True, has_content=section.has_content, start=section.start, end=section.end)
                     for section in structure.sections if section.key not in known)
        nodes.extend(_target_node(text, structure, target) for target in structure.targets)
        nodes.extend(EditorNode(f"raw:{item.start}:{item.end}", item.scope, "미분류 원문", "unclassified",
                                present=True, has_content=True, start=item.start, end=item.end,
                                value=text[item.start:item.end]) for item in structure.unclassified)
        keys = {node.key for node in nodes}
        if len(keys) != len(nodes) or any(node.parent != "overall" and node.parent not in keys for node in nodes):
            raise ValueError("개요 대상의 소속을 구별할 수 없습니다.")
        # A virtual group has no source span. Place it at its earliest actual
        # child, then expose unwritten nodes in the catalog's order.
        positions = {node.key: node.start for node in nodes if node.start is not None}
        for node in nodes:
            if node.kind in ("group", "fixed_group"):
                children = [item.start for item in nodes if item.parent == node.key and item.start is not None]
                if children:
                    positions[node.key] = min(children)
        nodes.sort(key=lambda node: (positions.get(node.key, len(text) + 1), node.kind not in ("section", "group", "fixed_group", "record")))
        return EditorProjection(True, nodes=tuple(nodes))
    except ValueError as error:
        return EditorProjection(False, str(error), "overall")


def _value_body(value: str, newline: str) -> str:
    lines = _LINE_END.split(value)
    return newline.join((lines[0], *("  " + line for line in lines[1:])))


def _field_parent(structure: OutlineStructure, target: OutlineTarget) -> tuple[int | None, str]:
    section_key, kind, title, _ = _scope_parts(target.key)
    section = structure.section(section_key)
    if kind is not None:
        record = structure.target(record_scope(section_key, kind, title))
        if record is None or record.end is None:
            raise ValueError("먼저 반복 기록을 추가하세요.")
        return record.end, section_key
    if section is None:
        return None, section_key
    return section.details[0].start if section.details else section.end, section_key


def _set_field(text: str, structure: OutlineStructure, target: OutlineTarget, value: str) -> str:
    prefix, old_value, suffix = _field_parts(text, target)
    value = _LINE_END.sub("\n", value)
    if value == old_value:
        return text
    newline = newline_for(text)
    body = prefix + _value_body(value, newline)
    if target.start is not None:
        if value.endswith("\n") and not suffix:
            suffix = newline
        return text[:target.start] + body + suffix + text[target.end:]
    if not value:
        return text
    position, section = _field_parent(structure, target)
    if position is None:
        body = f"## {section_title(section, True)}{newline}{newline}{body}"
        position = len(text)
    return insert_block(text, position, body)


def _validate_title(structure: OutlineStructure, target: OutlineTarget, title: str) -> tuple[str, str]:
    section, kind, _, _ = _scope_parts(target.key)
    if not valid_record_title(title):
        raise ValueError("비어 있지 않은 유효한 기록 구분 제목을 입력하세요.")
    identity = record_scope(section, kind, title)
    existing = structure.target(identity)
    if existing is not None and existing.key != target.key:
        raise ValueError("같은 반복군에 이미 있는 기록 제목입니다.")
    return identity, record_heading(section, _record_rule(section, kind), title)


def _add_record(text: str, structure: OutlineStructure, group: OutlineTarget, title: str) -> tuple[str, str]:
    identity, heading = _validate_title(structure, group, title)
    section_key = group.key.partition("/")[0]
    section = structure.section(section_key)
    existing = [item for item in structure.targets if item.kind == "record" and item.parent == group.key]
    newline = newline_for(text)
    body = f"### {heading}"
    if section is None:
        body = f"## {section_title(section_key, True)}{newline}{newline}{body}"
        position = len(text)
    else:
        position = max(item.end for item in existing) if existing else section.end
    return insert_block(text, position, body), identity


def _move_record(text: str, structure: OutlineStructure, record: OutlineTarget, direction: str) -> str:
    siblings = sorted((item for item in structure.targets if item.kind == "record" and item.parent == record.parent),
                      key=lambda item: item.start)
    index = siblings.index(record)
    destination = index + (-1 if direction == "up" else 1)
    if not 0 <= destination < len(siblings):
        raise ValueError("같은 반복군 안에서 이동할 위치가 없습니다.")
    first, second = sorted((record, siblings[destination]), key=lambda item: item.start)
    left, right = text[first.start:first.end], text[second.start:second.end]
    # Keep the exact separators in their slots (including EOF without a final
    # newline), and swap only the actual record bodies.
    left_body, right_body = left.rstrip("\r\n"), right.rstrip("\r\n")
    return (text[:first.start] + right_body + left[len(left_body):] + text[first.end:second.start]
            + left_body + right[len(right_body):] + text[second.end:])


def _rename_record(text: str, structure: OutlineStructure, record: OutlineTarget, heading: str) -> str:
    section = structure.section(record.key.partition("/")[0])
    old = next(item for item in section.details if item.start == record.start)
    source = text[old.start:old.end]
    line_end = _LINE_END.search(source)
    # A valid record heading may have trailing whitespace or ATX closing
    # marks. Preserve its actual line ending and all content after the heading.
    return text[:old.start] + f"### {heading}" + (source[line_end.start():] if line_end else "") + text[old.end:]


def _owned_deferrals(text: str, structure: OutlineStructure, old: str, new: str | None) -> str:
    for start, end in sorted(structure.metadata_ranges, reverse=True):
        raw = text[start:end]
        match = re.match(r"(- 보류 항목:[ \t]*)([^\r\n]+?)([ \t]*(?:\r\n|\r|\n|$)[\s]*)\Z", raw)
        if match is None or not within_scope(match[2], old):
            continue
        changed = "" if new is None else match[1] + new + match[2][len(old):] + match[3]
        # Deleting the declaration removes only the declaration's own line,
        # not its following whitespace separators.
        if new is None:
            ending = _LINE_END.search(raw)
            changed = raw[ending.end():] if ending is not None else ""
        text = text[:start] + changed + text[end:]
    return text


def _verify_change(before: EditorProjection, after: EditorProjection, *, field: str | None = None,
                   value: str | None = None, removed: str | None = None, renamed: str | None = None,
                   added: str | None = None) -> None:
    if not after.available:
        raise ValueError("해당 입력을 하나의 개요 대상으로 안전하게 표현할 수 없습니다.")
    old = {node.key: node for node in before.nodes if node.kind in ("field", "record")}
    new = {node.key: node for node in after.nodes if node.kind in ("field", "record")}
    for key, node in old.items():
        if removed is not None and within_scope(key, removed):
            if renamed is None:
                continue
            key = renamed + key[len(removed):]
        actual = new.get(key)
        if actual is None or actual.kind != node.kind:
            raise ValueError("이웃 개요 대상의 경계가 변경됩니다.")
        if node.kind == "field" and key != field and (actual.value, actual.present) != (node.value, node.present):
            raise ValueError("다른 필드의 값이 변경됩니다.")
    expected_records = {key for key, item in old.items() if item.kind == "record" and key != removed}
    expected_records.update(key for key in (renamed, added) if key is not None)
    if expected_records != {key for key, item in new.items() if item.kind == "record"}:
        raise ValueError("반복 기록의 경계가 변경됩니다.")
    old_residue = Counter()
    for node in before.nodes:
        if node.kind != "unclassified":
            continue
        parent = node.parent
        if removed is not None and within_scope(parent, removed):
            if renamed is None:
                continue
            parent = renamed + parent[len(removed):]
        old_residue[parent, node.value.strip()] += 1
    new_residue = Counter((node.parent, node.value.strip()) for node in after.nodes if node.kind == "unclassified")
    if old_residue != new_residue:
        raise ValueError("미분류 원문의 경계가 변경됩니다.")
    if field is not None and (field not in new or new[field].value != _LINE_END.sub("\n", value)):
        raise ValueError("입력을 해당 필드의 한 값으로 안전하게 보관할 수 없습니다.")


_CHANGE_KEYS = {
    "set-field": {"kind", "key", "value"},
    "add-record": {"kind", "key", "title"},
    "move-record": {"kind", "key", "direction"},
    "delete-record": {"kind", "key", "confirmed"},
    "rename-record": {"kind", "key", "title", "confirmed"},
}


def edit_author_value(text: str, structure: OutlineStructure, change: dict[str, object]) -> AuthorChange:
    """Apply a validated local author operation; reject all ambiguous boundaries."""
    if type(change) is not dict or not isinstance(change.get("kind"), str):
        raise ValueError("개요 편집 작업을 선택하세요.")
    kind = change["kind"]
    if kind not in _CHANGE_KEYS or change.keys() != _CHANGE_KEYS[kind] or not isinstance(change.get("key"), str):
        raise ValueError("개요 편집 작업의 입력을 확인하세요.")
    before = project_editor(text, structure)
    if not before.available:
        raise ValueError(before.reason)
    key = change["key"]
    target = structure.target(key)
    expected_kind = "field" if kind == "set-field" else "group" if kind == "add-record" else "record"
    if target is None or target.kind != expected_kind:
        raise ValueError("현재 초안의 편집 대상을 다시 선택하세요.")
    if kind in ("delete-record", "rename-record") and change["confirmed"] is not True:
        raise ValueError("확인한 반복 기록에만 변경을 적용할 수 있습니다.")
    field = value = removed = renamed = added = None
    if kind == "set-field":
        value = change["value"]
        if not isinstance(value, str) or "\0" in value:
            raise ValueError("편집할 필드 값을 입력하세요.")
        field = key
        candidate = _set_field(text, structure, target, value)
    elif kind == "move-record":
        direction = change["direction"]
        if direction not in ("up", "down"):
            raise ValueError("기록을 이동할 방향을 선택하세요.")
        candidate = _move_record(text, structure, target, direction)
    elif kind == "delete-record":
        removed = key
        candidate = text[:target.start] + text[target.end:]
    else:
        title = change["title"]
        if not isinstance(title, str):
            raise ValueError("기록 구분 제목을 입력하세요.")
        if kind == "add-record":
            candidate, added = _add_record(text, structure, target, title)
        else:
            renamed, heading = _validate_title(structure, target, title)
            if title == _record_title(structure, target):
                return AuthorChange(text)
            removed = key
            candidate = _rename_record(text, structure, target, heading)
    # Header metadata offsets precede all record ranges and are unchanged by
    # these record-body splices. Rewrite only an explicitly affected entry.
    if removed is not None and removed != renamed:
        candidate = _owned_deferrals(candidate, structure, removed, renamed)
    after = project_editor(candidate, inspect_outline(candidate))
    _verify_change(before, after, field=field, value=value, removed=removed, renamed=renamed, added=added)
    return AuthorChange(candidate, (removed, renamed) if removed is not None and renamed is not None and removed != renamed else None)
