"""Immutable writing rules loaded from the packaged overall-outline specification."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.resources import files
from types import MappingProxyType
from typing import Literal

Need = Literal["required", "conditional", "optional"]
ValueKind = Literal["text", "title_status", "single_genre", "character_name"]


@dataclass(frozen=True, slots=True)
class RuleExamples:
    valid: str
    insufficient: str
    excessive: str


@dataclass(frozen=True, slots=True)
class Cardinality:
    min: int
    max: int | None


@dataclass(frozen=True, slots=True)
class FieldValidation:
    kind: ValueKind
    semantic: bool
    allowed_values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuideRule:
    id: str
    purpose: str
    core_question: str
    included_scope: str
    excluded_scope: str
    minimum_specificity: str
    detail_level: str
    examples: RuleExamples
    rule_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FieldRule(GuideRule):
    key: str
    label: str
    need: Need
    condition: str
    overall_need: Need
    applicability: str
    format: str
    boundaries: tuple[str, ...]
    cardinality: Cardinality
    validation: FieldValidation
    acceptance_id: str
    exception_policy: str
    writing_rules: str
    evaluation_rules: str
    dependencies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecordRule(GuideRule):
    key: str
    label: str
    need: Need
    condition: str
    cardinality: Cardinality
    validation: str
    fields: tuple[FieldRule, ...]


@dataclass(frozen=True, slots=True)
class SectionRule(GuideRule):
    key: str
    title: str
    need: Need
    validation: str
    fields: tuple[FieldRule, ...]
    records: tuple[RecordRule, ...]


@dataclass(frozen=True, slots=True)
class FixedGroupRule(GuideRule):
    key: str
    label: str
    need: Need
    validation: str
    fields: tuple[str, ...]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key in outline specification: {key}")
        result[key] = value
    return result


def _string_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or any(type(item) is not str or not item.strip() for item in value):
        raise ValueError("Expected a list of nonblank outline specification strings.")
    if len(value) != len(set(value)):
        raise ValueError("Duplicate string in outline specification list.")
    return tuple(value)


def _nonblank(value: object) -> bool:
    return type(value) is str and bool(value.strip())


def _valid_key(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[a-z][a-z0-9_]*", value) is not None


def _valid_label(value: object) -> bool:
    return _nonblank(value) and not any(char in value for char in (":", "\r", "\n"))


def _base_fields(item: dict[str, object]) -> dict[str, object]:
    result = {**item, "examples": RuleExamples(**item["examples"]), "rule_refs": _string_tuple(item["rule_refs"])}
    return result


def _field_rule(item: dict[str, object]) -> FieldRule:
    validation = item["validation"]
    return FieldRule(**{
        **_base_fields(item),
        "boundaries": _string_tuple(item["boundaries"]),
        "dependencies": _string_tuple(item["dependencies"]),
        "cardinality": Cardinality(**item["cardinality"]),
        "validation": FieldValidation(**{
            **validation, "allowed_values": _string_tuple(validation["allowed_values"]),
        }),
    })


def _record_rule(item: dict[str, object]) -> RecordRule:
    return RecordRule(**{
        **_base_fields(item), "cardinality": Cardinality(**item["cardinality"]),
        "fields": tuple(_field_rule(field) for field in item["fields"]),
    })


def _section_rule(item: dict[str, object]) -> SectionRule:
    return SectionRule(**{
        **_base_fields(item), "fields": tuple(_field_rule(field) for field in item["fields"]),
        "records": tuple(_record_rule(record) for record in item["records"]),
    })


def _group_rule(item: dict[str, object]) -> FixedGroupRule:
    return FixedGroupRule(**{**_base_fields(item), "fields": _string_tuple(item["fields"])})


def _inherited_need(parent: Need, local: Need) -> Need:
    if "optional" in (parent, local):
        return "optional"
    if "conditional" in (parent, local):
        return "conditional"
    return "required"


def _validate_common(rule: GuideRule, identity: str, policies: dict[str, str], identities: set[str]) -> None:
    if rule.id != identity or rule.id in identities:
        raise ValueError(f"Invalid or duplicate outline specification ID: {rule.id}")
    identities.add(rule.id)
    if not all(_nonblank(value) for value in (
        rule.purpose, rule.core_question, rule.included_scope, rule.excluded_scope, rule.minimum_specificity,
        rule.detail_level, rule.examples.valid, rule.examples.insufficient, rule.examples.excessive,
    )) or not rule.rule_refs or any(ref not in policies for ref in rule.rule_refs):
        raise ValueError(f"Incomplete writing rule: {rule.id}")


def _validate_need(need: Need) -> None:
    if need not in ("required", "conditional", "optional"):
        raise ValueError(f"Unknown outline requirement level: {need}")


def _validate_cardinality(rule: FieldRule | RecordRule) -> None:
    cardinality = rule.cardinality
    if (type(cardinality.min) is not int or cardinality.min != int(rule.need == "required")
            or (cardinality.max is not None and type(cardinality.max) is not int)
            or cardinality.max != (1 if isinstance(rule, FieldRule) else None)):
        raise ValueError(f"Invalid outline cardinality: {rule.id}")


def _validate_fields(
    fields: tuple[FieldRule, ...], parent_id: str, parent_need: Need,
    policies: dict[str, str], identities: set[str], field_index: dict[str, FieldRule],
) -> None:
    keys, labels = set(), set()
    for rule in fields:
        _validate_common(rule, f"{parent_id}.{rule.key}", policies, identities)
        _validate_need(rule.need)
        _validate_cardinality(rule)
        if (not _valid_key(rule.key) or not _valid_label(rule.label) or rule.key in keys or rule.label in labels
                or rule.overall_need != _inherited_need(parent_need, rule.need)
                or type(rule.condition) is not str or (rule.need == "conditional" and not rule.condition.strip())
                or rule.acceptance_id != f"FIELD-{rule.id}"
                or not all(_nonblank(value) for value in (
                    rule.applicability, rule.format, rule.exception_policy, rule.writing_rules, rule.evaluation_rules,
                ))):
            raise ValueError(f"Invalid outline field rule: {rule.id}")
        validation = rule.validation
        if (validation.kind not in ("text", "title_status", "single_genre", "character_name")
                or validation.semantic is not True
                or bool(validation.allowed_values) != (validation.kind == "title_status")):
            raise ValueError(f"Invalid outline field validation: {rule.id}")
        keys.add(rule.key)
        labels.add(rule.label)
        field_index[rule.id] = rule


def _validate_catalog(
    sections: dict[str, SectionRule], presets: dict[str, tuple[str, ...]],
    groups: dict[str, tuple[FixedGroupRule, ...]], policies: dict[str, str],
) -> None:
    if (set(presets) != {"novel", "essay", "commentary"} or any(not keys or not set(keys) <= sections.keys()
            for keys in presets.values()) or {key for keys in presets.values() for key in keys} != sections.keys()):
        raise ValueError("Invalid outline preset section references.")
    if not policies or not all(_nonblank(key) and _nonblank(value) for key, value in policies.items()):
        raise ValueError("Invalid outline writing policies.")
    identities: set[str] = set()
    field_index: dict[str, FieldRule] = {}
    section_titles = set()
    for key, section in sections.items():
        _validate_need(section.need)
        _validate_common(section, key, policies, identities)
        if (section.key != key or not _valid_key(section.key) or not _valid_label(section.title)
                or section.title in section_titles or section.validation != "structure_and_semantics"):
            raise ValueError(f"Invalid outline section: {key}")
        section_titles.add(section.title)
        _validate_fields(section.fields, key, section.need, policies, identities, field_index)
        record_keys, record_labels = set(), set()
        for record in section.records:
            _validate_common(record, f"{key}.{record.key}", policies, identities)
            _validate_need(record.need)
            _validate_cardinality(record)
            if (not _valid_key(record.key) or not _valid_label(record.label) or record.key in record_keys
                    or record.label in record_labels or record.validation != "structure_and_semantics"
                    or type(record.condition) is not str
                    or (record.need == "conditional" and not record.condition.strip())):
                raise ValueError(f"Invalid outline record: {record.id}")
            record_keys.add(record.key)
            record_labels.add(record.label)
            _validate_fields(record.fields, record.id, _inherited_need(section.need, record.need),
                             policies, identities, field_index)
    if not groups.keys() <= sections.keys():
        raise ValueError("Unknown section for outline fixed group.")
    for section, section_groups in groups.items():
        assigned = set()
        section_fields = {field.key: field for field in sections[section].fields}
        for group in section_groups:
            _validate_common(group, f"{section}.group.{group.key}", policies, identities)
            _validate_need(group.need)
            if (not _valid_key(group.key) or not _valid_label(group.label) or group.validation != "structure_and_semantics"
                    or not group.fields or not set(group.fields) <= section_fields.keys()
                    or assigned.intersection(group.fields)):
                raise ValueError(f"Invalid outline fixed group: {group.id}")
            member_needs = {section_fields[key].need for key in group.fields}
            expected_need = "required" if "required" in member_needs else (
                "conditional" if "conditional" in member_needs else "optional"
            )
            if group.need != expected_need:
                raise ValueError(f"Incorrect outline fixed group requirement level: {group.id}")
            assigned.update(group.fields)
    validation_by_kind: dict[ValueKind, FieldValidation] = {}
    for field in field_index.values():
        if not set((*field.boundaries, *field.dependencies)) <= field_index.keys():
            raise ValueError(f"Unknown related outline field: {field.id}")
        prior = validation_by_kind.setdefault(field.validation.kind, field.validation)
        if prior != field.validation:
            raise ValueError(f"Conflicting validation profiles: {field.id}")


def _load_catalog() -> tuple[
    str, str, dict[str, SectionRule], dict[str, tuple[str, ...]], dict[str, tuple[FixedGroupRule, ...]], dict[str, str],
]:
    raw = json.loads(files(__package__).joinpath("field_specs.json").read_text(encoding="utf-8"),
                     object_pairs_hook=_unique_object)
    if set(raw) != {"version", "sections", "preset_sections", "fixed_groups", "policies"} or not _nonblank(raw["version"]):
        raise ValueError("Invalid outline specification envelope.")
    sections = {key: _section_rule(value) for key, value in raw["sections"].items()}
    presets = {key: _string_tuple(value) for key, value in raw["preset_sections"].items()}
    groups = {key: tuple(_group_rule(group) for group in value) for key, value in raw["fixed_groups"].items()}
    _validate_catalog(sections, presets, groups, raw["policies"])
    canonical = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    revision = raw["version"] + ":" + sha256(canonical).hexdigest()
    return raw["version"], revision, sections, presets, groups, raw["policies"]


_version, _revision, _sections, _presets, _groups, _policies = _load_catalog()
FIELD_SPEC_VERSION = _version
FIELD_SPEC_REVISION = _revision
SECTIONS = MappingProxyType(_sections)
PRESET_SECTIONS = MappingProxyType(_presets)
FIXED_GROUPS = MappingProxyType(_groups)
FIELD_POLICIES = MappingProxyType(_policies)


def rules_for(preset: str | None, present: tuple[str, ...] = ()) -> tuple[SectionRule, ...]:
    """Current preset and additionally present optional sections in document order."""
    keys = dict.fromkeys((*PRESET_SECTIONS.get(preset, ()), *present))
    return tuple(SECTIONS[key] for key in keys if key in SECTIONS)


def section_need(preset: str, rule: SectionRule) -> Need:
    return rule.need if rule.key in PRESET_SECTIONS.get(preset, ()) else "optional"


def field_rules() -> tuple[FieldRule, ...]:
    return tuple(field for section in SECTIONS.values()
                 for field in (*section.fields, *(item for record in section.records for item in record.fields)))


def guide_rule(rule: GuideRule) -> str:
    """Detailed author-facing rule shared by both outline help adapters."""
    parts = [rule.purpose, f"핵심 질문: {rule.core_question}", f"포함 범위: {rule.included_scope}",
             f"제외 범위: {rule.excluded_scope}", f"상세 수준: {rule.detail_level}",
             f"충족 조건: {rule.minimum_specificity}"]
    if isinstance(rule, FieldRule):
        parts.extend((f"형식: {rule.format}", f"적용 조건: {rule.applicability}",
                      f"예외: {rule.exception_policy}", f"인접 필드: {', '.join(rule.boundaries)}",
                      f"작성 규칙: {rule.writing_rules}", f"평가 규칙: {rule.evaluation_rules}"))
    elif isinstance(rule, RecordRule) and rule.condition:
        parts.append(f"적용 조건: {rule.condition}")
    parts.extend((f"적합: {rule.examples.valid}", f"부족: {rule.examples.insufficient}",
                  f"범위 검토: {rule.examples.excessive}"))
    return "\n".join(parts)


def _shared_attributes(items: tuple[dict[str, object], ...], keys: tuple[str, ...]) -> dict[str, object]:
    if not items:
        return {}
    return {key: items[0][key] for key in keys if all(item[key] == items[0][key] for item in items)}


def catalog_payload(active: tuple[SectionRule, ...]) -> dict[str, object]:
    """Supply complete applicable rules while transmitting identical rule attributes once."""
    sections = {rule.key: asdict(rule) for rule in active}
    groups = {key: [asdict(group) for group in FIXED_GROUPS[key]] for key in sections if key in FIXED_GROUPS}
    nodes = tuple((*sections.values(), *(record for section in sections.values() for record in section["records"]),
                   *(group for group_list in groups.values() for group in group_list)))
    leaves = tuple(field for section in sections.values()
                   for field in (*section["fields"], *(field for record in section["records"] for field in record["fields"])))
    node_defaults = _shared_attributes(nodes, ("detail_level", "rule_refs", "validation"))
    field_defaults = _shared_attributes(leaves, ("detail_level", "rule_refs", "writing_rules", "evaluation_rules"))
    # The common validation profile and stable admission rules are provided once.
    common_validation = {"kind": "text", "semantic": True, "allowed_values": ()}
    field_defaults["validation"] = common_validation
    defaults_by_need: dict[str, dict[str, str]] = {}
    for need in ("required", "conditional", "optional"):
        defaults = {}
        for key in ("applicability", "exception_policy"):
            ranked = Counter(item[key] for item in leaves if item["overall_need"] == need).most_common(1)
            if ranked and ranked[0][1] > 1:
                defaults[key] = ranked[0][0]
        if defaults:
            defaults_by_need[need] = defaults
    for node in nodes:
        for key in node_defaults:
            del node[key]
        if node["examples"]["valid"] == node["included_scope"]:
            del node["examples"]["valid"]
        if node["examples"]["excessive"] == node["excluded_scope"]:
            del node["examples"]["excessive"]
    for leaf in leaves:
        for key, value in field_defaults.items():
            if leaf[key] == value:
                del leaf[key]
        for key, value in defaults_by_need.get(leaf["overall_need"], {}).items():
            if leaf[key] == value:
                del leaf[key]
        if leaf["condition"] == "":
            del leaf["condition"]
        if leaf["cardinality"] == {"min": int(leaf["need"] == "required"), "max": 1}:
            del leaf["cardinality"]
        if leaf["dependencies"] == leaf["boundaries"]:
            del leaf["dependencies"]
        if leaf["acceptance_id"] == f"FIELD-{leaf['id']}":
            del leaf["acceptance_id"]
    return {
        "version": FIELD_SPEC_VERSION, "revision": FIELD_SPEC_REVISION,
        "preset_sections": dict(PRESET_SECTIONS), "sections": sections,
        "fixed_groups": groups, "policies": dict(FIELD_POLICIES),
        "node_defaults": node_defaults, "field_defaults": field_defaults,
        "field_defaults_by_need": defaults_by_need,
    }
