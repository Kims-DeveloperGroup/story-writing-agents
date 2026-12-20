"""Author-facing writing rules for the structured overall outline."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

Need = Literal["required", "conditional", "optional"]


@dataclass(frozen=True, slots=True)
class FieldRule:
    key: str
    label: str
    need: Need
    purpose: str
    condition: str = ""


@dataclass(frozen=True, slots=True)
class RecordRule:
    key: str
    label: str
    need: Need
    purpose: str
    fields: tuple[FieldRule, ...]


@dataclass(frozen=True, slots=True)
class SectionRule:
    key: str
    title: str
    need: Need
    purpose: str
    fields: tuple[FieldRule, ...] = ()
    records: tuple[RecordRule, ...] = ()


def _required(key: str, label: str, purpose: str) -> FieldRule:
    return FieldRule(key, label, "required", purpose)


def _conditional(key: str, label: str, purpose: str, condition: str) -> FieldRule:
    return FieldRule(key, label, "conditional", purpose, condition)


def _optional(key: str, label: str, purpose: str) -> FieldRule:
    return FieldRule(key, label, "optional", purpose)


_intent = SectionRule(
    "intent", "주제 및 창작 의도", "required", "작품 전체의 중심 생각과 탐구 방향. 개인사·확정 교훈은 요구하지 않는다.",
    (
        _required("theme", "핵심 주제", "작품 전체의 중심 생각 하나. 제목이나 소재만으로 대신하지 않는다."),
        _required("intention", "창작 의도", "다루는 이유와 탐구하거나 드러낼 방향."),
        _optional("question", "핵심 질문", "작품으로 탐구할 질문."),
        _optional("message", "전달 메시지", "전달할 생각. 열린 질문에 메시지를 강제하지 않는다."),
        _optional("reader_experience", "독자 경험", "기대하는 경험과 감정."),
    ),
    (RecordRule("subtheme", "부주제", "optional", "부가 주제와 중심 주제의 관계.", (
        _required("theme", "부주제", "부가적인 의미."),
        _required("relation", "핵심 주제와의 연결", "보완·대조·확장의 관계."),
    )),),
)

_work = SectionRule(
    "work", "작품 기본 정보", "required", "작품의 중심 구상과 거시적인 규모. 파트별 분량 배분은 이후 작업.",
    (
        _optional("title_status", "상태", "미정, 가제, 확정 중 작품명의 상태."),
        _optional("title", "작품명", "작가가 정한 가제 또는 정식 명칭."),
        _required("main_genre", "주 장르", "주 장르 하나. 사용자 정의 장르명 허용."),
        _optional("sub_genres", "부장르", "복수의 부가 장르. 개수 제한 없음."),
        _required("logline", "한 줄 줄거리", "중심 인물 또는 대상, 핵심 상황과 해당 목표·갈등·변화. 한 문장 기본."),
        _optional("audience", "예상 독자층", "연령, 취향, 관심, 기대 경험 등을 자유롭게 요약."),
        _optional("length_type", "분량 유형", "단편, 중편, 장편 등."),
        _optional("composition", "작품 구성", "단일 작품, 연작, 시리즈 등."),
        _optional("estimated_length", "예상 분량", "전체의 예상 글자 수나 분량."),
        _optional("volumes", "권수", "예상 권수."),
        _optional("episodes", "회차", "예상 회차."),
        _optional("atmosphere", "기본 분위기", "작품 전반의 분위기."),
        _optional("emotion", "주요 정서", "전체 독서 경험의 주요 정서."),
        _optional("emotional_direction", "정서적 변화 방향", "작품 전체의 정서 변화."),
    ),
    (
        RecordRule("material", "핵심 소재", "required", "핵심 구상을 결정하는 소재 하나.", (
            _required("name", "소재명", "주요 대상이나 개념."),
            _required("role", "작품에서의 역할", "핵심 구상에 중요한 이유."),
        )),
        RecordRule("distinction", "차별점", "optional", "작가가 강조하려는 고유 특징과 영향.", (
            _required("feature", "특징", "소재·설정·인물·전개·주제의 특징."),
            _required("impact", "작품에 미치는 영향", "작품의 전체 방향과 연결. 비교 입증은 요구하지 않는다."),
        )),
    ),
)

_world = SectionRule(
    "world", "배경 및 세계관", "conditional", "인물 선택이나 사건을 제한하는 세계 전제. 역사·지리·마법 세칙은 세부 문서.",
    records=(RecordRule("setting", "배경 및 세계관", "conditional",
                        "시대·공간·사회·세계 전제가 사건 또는 선택을 제한할 때 필요한 설정.", (
        _required("premise", "핵심 전제", "거시적인 세계 전제."),
        _required("impact", "작품에 미치는 영향", "사건·인물의 선택을 어떻게 제한하거나 가능하게 하는지."),
        _optional("background", "부가 배경", "이해에 필요한 간결한 맥락."),
    )),),
)

_characters = SectionRule(
    "characters", "주요 인물", "required", "중심 주체와 독립적으로 전개에 기여하는 각 주요 인물. "
    "동행 여부와 관계없이 갈등·전환·귀결을 좌우하는 선택이나 행동을 기준으로 한다. "
    "다른 항목에서 확인된 주요 인물도 개별 항목으로 등록한다. 단순 등장 인물과 외모·이력·능력 목록은 인물 세부 문서.",
    records=(RecordRule("character", "인물", "required", "중심 주체 또는 주요 인물 한 명. 집단·비인간·의도적 익명도 허용.", (
        _required("name", "이름", "실제 이름 또는 작가가 결정한 의도적 호칭과 사유. H3 구분 제목이나 임시 호칭은 근거가 아니다."),
        _required("role", "역할", "전체 이야기와 주요 전개에서의 역할."),
        _conditional("goal", "목표", "행동을 이끄는 거시적 목표.", "목표가 행동·전개·귀결을 설명할 때."),
        _conditional("motivation", "동기", "선택과 행동의 주요 이유.", "동기가 행동·전개·귀결을 설명할 때."),
        _conditional("relationship", "핵심 관계", "관련 인물·집단과 주요 관계.", "관계가 행동·전개·귀결을 설명할 때."),
        _conditional("identity", "신분 및 정체", "이야기에 필요한 신분·실제 정체.", "신분·정체가 행동·전개·귀결을 설명할 때."),
        _conditional("change", "변화", "전체 이야기에서의 변화 방향.", "변화가 행동·전개·귀결을 설명할 때."),
        _optional("additional_traits", "보조 특징", "거시적인 역할을 보완하는 특징."),
    )),),
)

_conflicts = SectionRule(
    "conflicts", "주요 갈등", "conditional", "전개를 좌우하는 대립·딜레마·제약. 내적 갈등을 허용하며 대결을 강제하지 않는다.",
    records=(RecordRule("conflict", "갈등", "conditional", "전개에 중요한 갈등 하나.", (
        _required("parties", "대립하는 주체 또는 힘", "대립 대상, 가치 또는 힘."),
        _required("content", "갈등의 내용", "충돌하는 요구, 선택이나 제약."),
        _required("impact", "전개에 미치는 영향", "주요 전개 방향과 선택에 미치는 영향."),
        _optional("tension", "긴장 변화", "전체 긴장의 거시 흐름."),
    )),),
)

_plot = SectionRule(
    "plot", "줄거리 전개", "required", "전체 출발 상황과 주요 흐름. 장·파트·장면별 사건 진행이나 대사·연출은 이후 작업.",
    records=(RecordRule("event", "전개", "required", "이야기의 방향을 좌우하는 전개 단위 하나. 정해진 단계 수·기승전결은 강제하지 않는다.", (
        _required("content", "핵심 내용", "거시적으로 중요한 사건이나 전개의 요약."),
        _required("outcome", "기능 또는 결과", "전체 사건 전개에서의 기능, 주요 선택 또는 결과."),
        _conditional("connection", "계기 및 연결", "전개의 원인이나 배열 이유.", "다음 흐름에 인과나 배열 이유가 필요할 때."),
    )),),
)

_ending = SectionRule(
    "ending", "결말", "required", "전체 이야기의 도달점. 마지막 장면의 실제 표현은 본문.",
    (
        _required("destination", "도달점", "이야기가 도달하는 결정된 상태."),
        _conditional("resolution", "귀결 또는 열린 지점", "갈등의 처리 방향이나 작가가 결정한 열린 지점.", "중심 선택·갈등의 처리 방향이 필요할 때."),
        _optional("aftertaste", "여운", "독자에게 남길 의미나 정서."),
    ),
)

_material = SectionRule(
    "material", "중심 소재", "conditional", "경험을 묶거나 성찰을 이끄는 매개. 사물의 전체 목록 제외.",
    records=(RecordRule("material", "소재", "conditional", "경험 또는 성찰에서 중심적인 매개.", (
        _required("subject", "소재", "글의 중심 소재."),
        _required("function", "글에서의 기능", "경험·성찰을 연결하는 역할."),
        _optional("additional_material", "부가 소재", "필요한 보조 소재."),
    )),),
)

_experience = SectionRule(
    "experience", "경험 및 관찰", "required", "직접 경험·타인 관찰·읽거나 사유한 대상 중 중요한 단위. 감각 묘사와 디테일은 본문.",
    records=(RecordRule("observation", "경험·관찰", "required", "성찰의 출발점이 되는 경험이나 관찰 하나.", (
        _required("subject", "대상 및 상황", "경험 또는 관찰의 대상과 핵심 상황."),
        _required("observation", "주목한 내용", "사건·관찰에서 중요하게 본 점."),
        _conditional("context", "관점 또는 맥락", "의미를 바꾸는 관점·맥락.", "배경이 해석을 바꿀 때."),
    )),),
)

_emotion = SectionRule(
    "emotion", "감정 및 인식", "conditional", "의미를 좌우하는 감정 또는 시선의 변화. 감정 변화 강제 없음.",
    records=(RecordRule("emotion", "감정·인식", "conditional", "글의 의미에서 중요한 감정·인식 단위.", (
        _required("perception", "핵심 감정 또는 인식", "의미에 중요한 감정·시선."),
        _required("change", "계기 및 변화", "감정이나 인식이 생긴 계기와 변화의 의미."),
        _optional("nuance", "정서적 뉘앙스", "전체 정서의 보조 방향."),
    )),),
)

_reflection = SectionRule(
    "reflection", "사유 및 성찰", "required", "경험·관찰에 관련된 생각. 정해진 교훈이나 실천 계획을 강제하지 않는다.",
    (
        _required("thought", "중심 생각", "도달한 생각 또는 열린 질문이 뜻하는 바."),
        _required("connection", "경험·관찰과의 연결", "중심 생각이 경험·관찰에서 비롯된 관계."),
        _optional("remaining_question", "남은 질문", "성찰 뒤 남은 질문."),
        _optional("attitude", "이후 태도", "이후의 관점이나 태도."),
    ),
)

_flow = SectionRule(
    "flow", "글의 전개", "conditional", "여러 조각의 배치·대조·시간 이동이 의미를 좌우할 때 작성. 문단별 계획 제외.",
    records=(RecordRule("flow", "흐름", "conditional", "거시적 의미를 좌우하는 전개 단위.", (
        _required("content", "주요 흐름", "조각이나 생각이 이어지는 흐름."),
        _required("connection", "연결 이유", "배치, 대조 또는 시간 이동의 필요성."),
        _optional("direction", "진행 방향", "후속 흐름의 방향."),
    )),),
)

_essay_ending = SectionRule(
    "essay_ending", "마무리", "conditional", "성찰과 구별되는 회귀·전환·질문이 필요한 경우. 실제 마지막 문장은 본문.",
    (
        _conditional("direction", "끝맺는 방향", "글의 마무리 방향.", "성찰과 구별되는 마무리가 필요할 때."),
        _conditional("function", "마무리의 기능", "회귀, 전환 또는 질문의 기능.", "성찰과 구별되는 마무리가 필요할 때."),
        _optional("aftertaste", "여운", "남길 감정과 의미."),
    ),
)

_background = SectionRule(
    "background", "논평 대상 및 배경", "required", "논평할 대상·범위와 핵심 맥락. 사건 전체의 연혁이나 확인되지 않은 사실 제외.",
    (
        _required("subject", "논평 대상", "논평할 사건, 정책, 주장 등."),
        _required("scope", "논평 범위", "판단할 범위와 관점."),
        _conditional("context", "핵심 배경", "판단을 바꾸는 상황과 당사자.", "시점·상황·당사자·정책 내용이 판단을 바꿀 때."),
        _optional("additional_context", "부가 맥락", "거시적인 이해를 돕는 맥락."),
    ),
)

_issue = SectionRule(
    "issue", "핵심 쟁점", "required", "판단할 문제와 중요성. 단순 사건명으로는 부족.",
    records=(RecordRule("issue", "쟁점", "required", "판단할 핵심 쟁점 하나.", (
        _required("problem", "판단할 문제", "판단이 필요한 핵심 문제."),
        _required("importance", "쟁점의 중요성", "판단이 중요한 이유."),
    )),),
)

_claim = SectionRule(
    "claim", "주장 및 판단 기준", "required", "각 핵심 쟁점의 중심 주장. 조건부 판단을 허용하며 찬반을 강제하지 않는다.",
    records=(RecordRule("claim", "주장", "required", "독립적인 중심 주장 하나.", (
        _required("claim", "중심 주장", "핵심 쟁점에 관한 판단 또는 주장."),
        _required("issue", "관련 쟁점", "주장이 다루는 쟁점."),
        _conditional("criterion", "판단 기준", "주장이 의존하는 가치·비교 기준.", "특정 가치·기준·비교에 의존할 때."),
        _optional("supporting_claim", "보조 주장", "중심 주장을 보조하는 판단."),
    )),),
)

_evidence = SectionRule(
    "evidence", "근거 및 논증", "required", "각 중심 주장을 뒷받침하는 근거. 자료 전문·완성 각주 제외, 수치와 출처를 만들지 않는다.",
    records=(RecordRule("evidence", "논거", "required", "한 주장에 연결되는 주요 근거 하나.", (
        _required("summary", "근거의 요지", "주장을 뒷받침하는 확인된 근거."),
        _required("claim", "관련 주장", "이 근거가 뒷받침하는 주장."),
        _required("reasoning", "논리적 연결", "근거에서 주장을 지지하는 논리."),
        _conditional("source", "출처", "확인 가능한 실제 출처.", "외부 자료·수치·인용에 의존할 때."),
        _conditional("applicability", "적용 범위", "근거가 적용되는 범위와 제약.", "외부 자료·수치·인용에 의존할 때."),
        _optional("example", "보조 사례", "논리를 보조하는 사례."),
    )),),
)

_counterarguments = SectionRule(
    "counterarguments", "반론 및 한계", "conditional", "알려진 반례·대안·한계가 주장의 타당성을 바꿀 때. 형식적 반대 의견 강제 없음.",
    records=(RecordRule("counterargument", "반론·한계", "conditional", "타당성에 영향을 미치는 반론 또는 한계 하나.", (
        _required("objection", "핵심 이견 또는 한계", "중요한 이견이나 적용 한계."),
        _required("response", "대응 또는 수용 범위", "대응 방향이나 받아들이는 범위."),
        _optional("additional_view", "추가 관점", "다른 관련 관점."),
    )),),
)

_implications = SectionRule(
    "implications", "결론 및 시사점", "conditional", "주장의 종합·제안·독립 함의, 행동 요구가 필요할 때. 실행 계획과 본문 문장 제외.",
    (
        _conditional("judgment", "최종 판단", "논의에서 도달하는 판단.", "주장 종합·제안·독립 함의가 필요할 때."),
        _conditional("implications", "시사점", "판단에서 도출하는 의미나 제안.", "주장 종합·제안·독립 함의가 필요할 때."),
        _conditional("action_target", "행동 대상", "행동을 요청받는 당사자.", "행동을 요구할 때."),
        _conditional("action_direction", "행동 방향", "요구하는 행동의 거시 방향.", "행동을 요구할 때."),
        _optional("followup_question", "후속 질문", "논평 뒤 남은 질문."),
    ),
)

SECTIONS = MappingProxyType({
    rule.key: rule for rule in (
        _work, _intent, _world, _characters, _conflicts, _plot, _ending,
        _material, _experience, _emotion, _reflection, _flow, _essay_ending,
        _background, _issue, _claim, _evidence, _counterarguments, _implications,
    )
})

PRESET_SECTIONS = MappingProxyType({
    "novel": ("work", "intent", "world", "characters", "conflicts", "plot", "ending"),
    "essay": ("intent", "material", "experience", "emotion", "reflection", "flow", "essay_ending"),
    "commentary": ("intent", "background", "issue", "claim", "evidence", "counterarguments", "implications"),
})


def rules_for(preset: str | None, present: tuple[str, ...] = ()) -> tuple[SectionRule, ...]:
    """Current preset and additionally present optional sections in document order."""
    keys = dict.fromkeys((*PRESET_SECTIONS.get(preset, ()), *present))
    return tuple(SECTIONS[key] for key in keys if key in SECTIONS)


def section_need(preset: str, rule: SectionRule) -> Need:
    return rule.need if rule.key in PRESET_SECTIONS.get(preset, ()) else "optional"


@dataclass(frozen=True, slots=True)
class FixedGroupRule:
    key: str
    label: str
    purpose: str
    fields: tuple[str, ...]


FIXED_GROUPS = MappingProxyType({
    "work": (
        FixedGroupRule("title", "작품명", "작품명과 가제·확정의 상태.", ("title_status", "title")),
        FixedGroupRule("genre", "장르", "주 장르 하나와 필요한 부장르.", ("main_genre", "sub_genres")),
        FixedGroupRule("scale", "작품 규모", "전체 분량과 작품 구성.", (
            "length_type", "composition", "estimated_length", "volumes", "episodes",
        )),
        FixedGroupRule("tone", "분위기 및 정서", "전체 분위기와 정서 변화의 방향.", (
            "atmosphere", "emotion", "emotional_direction",
        )),
    ),
})
