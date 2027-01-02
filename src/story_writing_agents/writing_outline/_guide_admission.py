"""Pure admission and projection of independently declared Guide results."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping


AUTHOR_DECISION_STATUSES = frozenset(("confirmed", "rejected", "focused", "deferred"))
HELD_GUIDANCE = "현재 근거로 확인할 수 있는 결과만 반영했습니다."
_INSUFFICIENT = {"coverage": "insufficient", "summary": "이 결과의 전제 근거를 확인하지 못했습니다."}
_SCALARS = {
    "message": HELD_GUIDANCE,
    "question": None,
    "proposal": None,
    "suggested_preset": None,
    "switch": None,
    "author_scope": None,
    "evaluation_request": {"kind": "none", "author_evidence": ""},
    "work_transition": None,
    "recommendation": None,
    "review_recommendation": None,
    "relationship_review": _INSUFFICIENT,
    "requested_drafts": [],
}
GUIDE_SCALAR_EFFECTS = (*_SCALARS, "context_updates", "continuity_basis")
_ROWS = (
    ("new_todos", "new_todo", None),
    ("scope_assessments", "assessment", "section"),
    ("affected_scopes", "impact", "section"),
)


def _occurrences(text: str, quote: str) -> Iterator[tuple[int, int]]:
    start = text.find(quote)
    while start != -1:
        yield start, start + len(quote)
        start = text.find(quote, start + 1)


def valid_current_author_quote(
    evidence: str | None, author_input: str | None, *, independent_of: tuple[str, ...] = (),
) -> bool:
    """Verify provenance by exact span, leaving interpretation to Plot."""
    if author_input is None or evidence is None or not evidence.strip():
        return False
    other_spans = tuple(span for quote in independent_of if quote for span in _occurrences(author_input, quote))
    return any(
        all(end <= other_start or other_end <= start for other_start, other_end in other_spans)
        for start, end in _occurrences(author_input, evidence)
    )


def _idea_effects(context: dict[str, object]) -> Iterator[tuple[str, dict]]:
    yield from ((f"idea:{index}", row) for index, row in enumerate(context["ideas"]))
    yield from ((f"idea:{identity}", row) for identity, row in context["existing_ideas"].items() if row is not None)


def invalid_idea_effects(
    context: dict[str, object], current_author: str | None, protected: frozenset[str],
) -> frozenset[str]:
    rejected = set()
    for key, row in _idea_effects(context):
        evidence = row["author_evidence"]
        required = row["status"] in AUTHOR_DECISION_STATUSES or key.partition(":")[2] in protected
        if (required or evidence is not None) and not valid_current_author_quote(evidence, current_author):
            rejected.add(key)
    return frozenset(rejected)


def _row_key(prefix: str, index: int, member: str | None, row: dict) -> str:
    return f"{prefix}:{index if member is None else row[member]}"


def _effect_keys(
    reply: dict[str, object], prior_questions: tuple[str, ...], prior_review_recommendation: str | None,
) -> frozenset[str]:
    active = {key for key in _SCALARS if reply.get(key) is not None}
    if prior_review_recommendation is not None and reply["review_recommendation"] is None:
        active.add("review_recommendation")
    if not reply.get("requested_drafts"):
        active.discard("requested_drafts")
    if reply["evaluation_request"]["kind"] == "none":
        active.discard("evaluation_request")
    # Focus, detail, intent and questions are one working-context projection.
    context = reply["context_updates"]
    if (any(context[key] is not None for key in ("intent", "next_direction"))
            or reply["focus"] is not None or reply["detail"] is not None
            or tuple(context["open_questions"]) != prior_questions):
        active.add("context_updates")
    if reply["continuity_basis"]:
        active.add("continuity_basis")
    active.update(key for key, _ in _idea_effects(context))
    active.update(f"todo:{key}" for key, row in reply["todo_dispositions"].items() if row is not None)
    active.update(f"item_review:{key}" for key in reply.get("item_reviews", {}))
    for group, prefix, member in _ROWS:
        keys = [_row_key(prefix, index, member, row) for index, row in enumerate(reply[group])]
        if len(keys) != len(set(keys)):
            raise ValueError("Plot returned duplicate Guide effect identities.")
        active.update(keys)
    return frozenset(active)


def _accepted_effects(
    active: frozenset[str], declarations: dict[str, frozenset[str]], refused: frozenset[str],
) -> frozenset[str]:
    """Resolve the declared graph. Unknown references and cycles cannot qualify."""
    admitted: set[str] = set()
    remaining = active - refused
    while ready := {key for key in remaining if declarations.get(key, frozenset()) <= admitted}:
        admitted.update(ready)
        remaining -= ready
    return frozenset(admitted)


def _dependency_declarations(reply: dict[str, object]) -> dict[str, frozenset[str]]:
    declarations = {}
    for entry in reply["dependencies"]:
        key = entry["effect"]
        requires = frozenset(entry["requires"])
        if key in declarations or len(requires) != len(entry["requires"]):
            raise ValueError("Plot returned invalid Guide dependency identities.")
        declarations[key] = requires
    return declarations


def admit_guide(
    reply: dict[str, object], refused: Iterable[str], *, prior_questions: tuple[str, ...] = (),
    prior_review_recommendation: str | None = None,
    required: Mapping[str, frozenset[str]] | None = None,
    certified: frozenset[str] = frozenset(),
) -> tuple[dict[str, object], frozenset[str]]:
    """Withhold failed changes, their dependents and any unqualified results."""
    active = _effect_keys(reply, prior_questions, prior_review_recommendation)
    # A known but inactive effect can be declared. It cannot satisfy a
    # prerequisite, because only active effects enter the admitted set.
    declared = _dependency_declarations(reply)
    for key in certified & active:
        declared.setdefault(key, frozenset())
    dependencies = dict(declared)
    for key, prerequisites in (required or {}).items():
        if key in active:
            dependencies[key] = dependencies.get(key, frozenset()) | prerequisites
    refused = frozenset(refused)
    accepted = _accepted_effects(active, dependencies, refused)
    if accepted == active:
        return reply, frozenset()
    accepted = _accepted_effects(active, dependencies, refused | (active - declared.keys()))
    held = active - accepted

    admitted = dict(reply)
    for key, default in _SCALARS.items():
        if key in held:
            admitted[key] = prior_review_recommendation if key == "review_recommendation" else default
    for key in ("focus", "detail"):
        if "context_updates" in held:
            admitted[key] = None
    for group, prefix, member in _ROWS:
        admitted[group] = [row for index, row in enumerate(reply[group])
                           if _row_key(prefix, index, member, row) not in held]
    admitted["todo_dispositions"] = {
        key: None if f"todo:{key}" in held else row for key, row in reply["todo_dispositions"].items()
    }
    context = reply["context_updates"]
    admitted["context_updates"] = {
        **context,
        **({"intent": None, "open_questions": list(prior_questions), "next_direction": None}
           if "context_updates" in held else {}),
        "ideas": [row for index, row in enumerate(context["ideas"]) if f"idea:{index}" not in held],
        "existing_ideas": {
            key: None if f"idea:{key}" in held else row for key, row in context["existing_ideas"].items()
        },
    }
    if "continuity_basis" in held:
        # Restore the prior continuity if there is no admitted advice. No
        # proposal surviving admission can lose its own required basis.
        admitted["continuity_basis"] = ()
    if "item_reviews" in reply:
        admitted["item_reviews"] = {
            key: _INSUFFICIENT if f"item_review:{key}" in held else row
            for key, row in reply["item_reviews"].items()
        }
    return admitted, held


def held_results_notice(held: frozenset[str]) -> str:
    labels = (
        ("idea", "아이디어 변경"), ("message", "답변"), ("question", "질문"),
        ("proposal", "작성안"), ("suggested_preset", "추천 조합"), ("switch", "조합 변경 제안"),
        ("author_scope", "추가 범위"), ("context_updates", "작업 맥락"),
        ("new_todo", "새 작업"), ("todo", "작업 변경"), ("assessment", "항목 판정"),
        ("impact", "영향 판정"), ("continuity_basis", "이전 근거"), ("item_review", "항목 검토"), ("relationship_review", "관계 검토"),
        ("recommendation", "작업 추천"), ("review_recommendation", "검토 추천"),
        ("evaluation_request", "전체 평가 요청"), ("work_transition", "작업 전환"),
    )
    kinds = {key.partition(":")[0] for key in held}
    withheld = ", ".join(label for key, label in labels if key in kinds)
    return (
        f"현재 발언이나 결과 간 근거를 확인할 수 없어 {withheld or '일부 결과'}를 반영하지 않았습니다. "
        "해당 작가 결정과 보류 상태는 유지했습니다."
    )
