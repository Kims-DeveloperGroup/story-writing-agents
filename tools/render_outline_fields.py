"""Render human-readable field requirements and specifications from the packaged source."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

LABELS = {
    "common": "공통",
    "novel": "소설",
    "essay": "에세이",
    "commentary": "논평",
}
REQUIREMENTS = {
    "common": "FR-21. 공통 주제 및 창작 의도",
    "novel": "FR-22–23. 소설 작품 기본 정보 및 전체 전개",
    "essay": "FR-24. 에세이",
    "commentary": "FR-25. 논평",
}
NEEDS = {"required": "필수", "conditional": "조건부 필수", "optional": "선택"}
KINDS = {
    "text": "일반 텍스트",
    "title_status": "작품명 상태 열거",
    "single_genre": "주 장르 단일값",
    "character_name": "인물 이름 검사",
    "structure_and_semantics": "구조·의미",
}


def _cell(value: object) -> str:
    return str(value).replace("|", "&#124;").replace("\n", "<br>")


def _table(pairs: list[tuple[str, object]]) -> list[str]:
    rows = [f"| {_cell(key)} | {_cell(value)} |" for key, value in pairs]
    return ["| 속성 | 정의 |", "|---|---|", *rows, ""]


def _node(rule: dict, title: str, heading: str) -> list[str]:
    pairs = [
        ("작성 목적", rule["purpose"]),
        ("핵심 질문", rule["core_question"]),
        ("포함 범위", rule["included_scope"]),
        ("제외 범위", rule["excluded_scope"]),
        ("상세 수준", rule["detail_level"]),
        ("충족 조건", rule["minimum_specificity"]),
    ]
    if "need" in rule:
        pairs.insert(0, ("필수 수준", NEEDS[rule["need"]]))
    if rule.get("condition"):
        pairs.append(("적용 조건", rule["condition"]))
    if "cardinality" in rule:
        cardinality = rule["cardinality"]
        maximum = cardinality["max"] if cardinality["max"] is not None else "제한 없음"
        pairs.append(("반복 개수", f"최소 {cardinality['min']}, 최대 {maximum} (적용되는 조합 기준)"))
    pairs.append(("공통 규칙", ", ".join(rule["rule_refs"])))
    return [f"{heading} {title} (`{rule['id']}`)", "", *_table(pairs)]


def _field(rule: dict, heading: str, technical: bool) -> list[str]:
    pairs = [
        ("작성 목적", rule["purpose"]),
        ("핵심 질문", rule["core_question"]),
        ("작성 형식", rule["format"]),
        ("필드 값 개수", "대상당 최대 1 (선택·조건 미적용·초안 미정은 생략 가능)"),
        ("전체 필수 수준", NEEDS[rule["overall_need"]]),
        ("대상 내부 기준", NEEDS[rule["need"]]),
        ("적용 조건", rule["applicability"]),
        ("포함 범위", rule["included_scope"]),
        ("제외 범위", rule["excluded_scope"]),
        ("상세 수준", rule["detail_level"]),
        ("최소 구체성 및 충족", rule["minimum_specificity"]),
        ("예외", rule["exception_policy"]),
        ("인접 필드 및 변경 영향", ", ".join(f"`{value}`" for value in rule["boundaries"])),
        ("작성 규칙", rule["writing_rules"]),
        ("평가 규칙", rule["evaluation_rules"]),
        ("공통 규칙", ", ".join(rule["rule_refs"])),
        ("검증 주체", f"앱의 {KINDS[rule['validation']['kind']]} 및 Plot 의미 평가, 작가 결정"),
        ("인수 ID", rule["acceptance_id"]),
    ]
    if technical:
        pairs.extend([
            ("카탈로그 key", rule["key"]),
            ("값 검사", rule["validation"]["kind"]),
            ("허용 열거값", ", ".join(rule["validation"]["allowed_values"]) or "해당 없음"),
            ("의존 필드", ", ".join(rule["dependencies"])),
        ])
    examples = rule["examples"]
    return [
        f"{heading} {rule['label']} (`{rule['id']}`)", "",
        *_table(pairs),
        "| 사례 | 내용 |", "|---|---|",
        f"| 적합 | {_cell(examples['valid'])} |",
        f"| 부족 | {_cell(examples['insufficient'])} |",
        f"| 범위 검토 | {_cell(examples['excessive'])} |", "",
        "인수 시나리오에서 적합한 확인 정보는 충족으로 평가하고 부족한 정보는 "
        "적용 필수 수준에 따라 미충족 또는 개선으로 안내한다. 범위 초과가 확인되면 FR-02–07을 적용한다.",
        "",
    ]


def _section(data: dict, key: str, technical: bool) -> list[str]:
    section = data["sections"][key]
    lines = _node(section, section["title"], "##")
    group_fields = set()
    for group in data["fixed_groups"].get(key, []):
        lines.extend(_node(group, group["label"], "###"))
        for field in section["fields"]:
            if field["key"] in group["fields"]:
                lines.extend(_field(field, "####", technical))
                group_fields.add(field["key"])
    for field in section["fields"]:
        if field["key"] not in group_fields:
            lines.extend(_field(field, "###", technical))
    for record in section["records"]:
        lines.extend(_node(record, record["label"], "###"))
        for field in record["fields"]:
            lines.extend(_field(field, "####", technical))
    return lines


def render(data: dict, technical: bool = False) -> dict[str, str]:
    outputs = {}
    for kind, label in LABELS.items():
        sections = (
            ["intent"] if kind == "common"
            else [key for key in data["preset_sections"][kind] if key != "intent"]
        )
        mode = "구현 명세" if technical else "요구사항"
        lines = [
            f"# 전체 개요 항목 및 필드 {mode} — {label}", "",
            f"명세 버전 {data['version']}. [관리 기준](README.md). "
            "작성 안내 사례는 설명용이며 실제 작품 설정의 결정은 작가에게 있다.", "",
            f"**적용 요구사항** {REQUIREMENTS[kind]}", "",
        ]
        if kind == "common":
            lines.extend([
                "## 공통 작성 및 평가 정책", "",
                *(f"- **{key}** {value}" for key, value in data["policies"].items()),
                "",
            ])
        else:
            lines.extend(["[공통 주제 및 창작 의도와 공통 정책](common.md)을 함께 적용한다.", ""])
        for key in sections:
            lines.extend(_section(data, key, technical))
        outputs[kind + ".md"] = "\n".join(lines).rstrip() + "\n"
    return outputs


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if checked-in references differ.")
    args = parser.parse_args()
    source = root / "src/story_writing_agents/writing_outline/field_specs.json"
    data = json.loads(source.read_text(encoding="utf-8"))
    for directory, technical in (("requirements", False), ("specifications", True)):
        output = root / "docs" / directory / "overall-outline-fields"
        for name, content in render(data, technical).items():
            path = output / name
            if args.check:
                if not path.exists() or path.read_text(encoding="utf-8") != content:
                    raise SystemExit(f"Field specification drift: {path}")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
