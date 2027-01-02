"""Immutable authorship and evidence for an applied outline edit."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from collections.abc import Mapping

from ._document import OutlineStructure, substantive_evidence, within_scope
from ._catalog import FIELD_SPEC_REVISION
from ._item_review import retained_applied_relationship
from ._review import OutlineReviewState, OutlineTodo, scope_version
from ._work import OutlineEdit


MAX_DRAFT_REQUESTS = 8
MAX_APPLIED_REVIEWS = 48
MAX_EFFECT_CONNECTIONS = 8
MAX_EFFECT_QUOTE = 512
MAX_CHANGE_SOURCE = 8192


@dataclass(frozen=True, slots=True)
class RequestedDraft:
    work_key: str
    scope: str
    answer_id: str
    quote: str = field(repr=False)
    scope_version: str
    decision_version: str
    proposal_id: str
    authority_record_id: str | None
    routed_record_id: str | None = None


@dataclass(frozen=True, slots=True)
class AppliedConnection:
    scope: str
    quote: str = field(repr=False)
    reason: str
    record_id: str | None = None


@dataclass(frozen=True, slots=True)
class PendingConnection:
    scope: str
    reason: str


@dataclass(frozen=True, slots=True)
class AppliedEffect:
    scope: str
    assessment: str
    reason: str
    before_quote: str | None = field(repr=False)
    after_quote: str | None = field(repr=False)
    connections: tuple[AppliedConnection, ...]
    source_versions: tuple[tuple[str, str], ...]
    record_id: str | None = None
    pending_connections: tuple[PendingConnection, ...] = ()


@dataclass(frozen=True, slots=True)
class AppliedSource:
    scope: str
    before: str = field(repr=False)
    after: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AppliedApplication:
    proposal_id: str
    draft_revision: int
    draft_sha256: str
    changes: tuple[str, ...]
    change_sources: tuple[AppliedSource, ...] = field(default=(), repr=False)

    def lineage(self) -> dict[str, object]:
        return {"proposal_id": self.proposal_id, "draft_revision": self.draft_revision,
                "draft_sha256": self.draft_sha256, "changes": self.changes}


@dataclass(frozen=True, slots=True)
class RevertedAssessment:
    assessment: str
    reason: str
    scope: str | None
    quote: str | None = field(repr=False)
    decision_key: str | None = None


@dataclass(frozen=True, slots=True)
class AppliedReview:
    id: str
    proposal_id: str
    work_key: str
    draft_revision: int
    draft_sha256: str
    changes: tuple[str, ...]
    status: str = "queued"
    record_id: str | None = None
    attempt_id: str | None = None
    reason: str | None = None
    findings: tuple[AppliedEffect, ...] = ()
    unresolved: tuple[str, ...] = ()
    completed_todo_id: str | None = None
    decision_version: str | None = None
    change_sources: tuple[AppliedSource, ...] = field(default=(), repr=False)
    continuation_state: str = "ready"
    originally_open_todo: bool = False
    applications: tuple[AppliedApplication, ...] = ()
    awaited_scope: str | None = None
    awaited_proposal_id: str | None = None
    reverted_scopes: tuple[str, ...] = ()
    reverted_assessment: RevertedAssessment | None = None

    @property
    def fully_reverted(self) -> bool:
        return bool(self.changes) and self.changes == self.reverted_scopes


def captured_applied_sources(
    edit: OutlineEdit, before: OutlineStructure, after: OutlineStructure, scopes: tuple[str, ...],
) -> tuple[AppliedSource, ...]:
    sources = []
    for scope in scopes:
        old, new = before.scope_text(scope), after.scope_text(scope)
        if old is None and new is None:
            old, new = edit.original, edit.replacement
        sources.append(AppliedSource(scope, old or "", new or ""))
    return tuple(sources)


def bounded_applied_source(source: AppliedSource) -> AppliedSource:
    pivot = 0
    for left, right in zip(source.before, source.after):
        if left != right:
            break
        pivot += 1
    start = max(0, pivot - MAX_EFFECT_QUOTE)
    stop = start + MAX_CHANGE_SOURCE
    return AppliedSource(source.scope, source.before[start:stop], source.after[start:stop])


def combined_applied_sources(
    previous: tuple[AppliedSource, ...], latest: tuple[AppliedSource, ...],
) -> tuple[AppliedSource, ...] | None:
    merged = {source.scope: source for source in previous}
    for current in latest:
        prior = merged.get(current.scope)
        if prior is None:
            merged[current.scope] = current
        elif prior.after == current.before:
            merged[current.scope] = AppliedSource(current.scope, prior.before, current.after)
        else:
            return None
    return tuple(merged.values())


def reverted_decision_sources(review: OutlineReviewState, scope: str) -> dict[str, tuple[str, ...]]:
    """Exact sources from author decisions relevant to a current reverted scope."""
    def related(target: str | None) -> bool:
        return target is None or within_scope(scope, target) or within_scope(target, scope)

    sources = {
        "idea:" + idea.id: (idea.text, idea.author_evidence)
        for idea in review.working_context.ideas
        if idea.status in ("confirmed", "rejected") and idea.author_evidence and related(idea.source_scope)
    }
    sources.update({
        "todo:" + todo.id: (decision.reason,)
        for todo in review.todos if (decision := todo.author_decision) is not None and decision.reason
        and any(related(target) for target in (todo.scope, *todo.related_sections))
    })
    return sources


def assess_reverted_scope(
    structure: OutlineStructure, review: OutlineReviewState, scopes: tuple[str, ...], check: Mapping[str, object],
) -> RevertedAssessment:
    """Evaluate the current observation separately from actual edit findings."""
    assessment, reason = check["assessment"], check["reason"]
    evidence = check["evidence"]
    if assessment == "insufficient" or evidence is None and assessment == "no_material_change":
        return RevertedAssessment(assessment, reason, None, None)
    if evidence is not None:
        scope, quote = evidence["scope"], evidence["quote"]
        decision_key = evidence.get("decision_key")
        if scope in scopes and quote.strip():
            current_quote = substantive_evidence(structure.scope_text(scope) or "", quote)
            if assessment == "no_material_change" and decision_key is None and current_quote:
                return RevertedAssessment(assessment, reason, scope, quote, None)
            if assessment == "decision_impact" and decision_key is not None:
                sources = reverted_decision_sources(review, scope).get(decision_key, ())
                if sources and (current_quote or any(quote in source for source in sources)):
                    return RevertedAssessment(assessment, reason, scope, quote, decision_key)
    return RevertedAssessment(
        "insufficient", "현재 원문이나 작가가 확정한 관련 결정에서 영향의 근거를 확인하지 못했습니다.", None, None,
    )


def _qualified_changed_quotes(
    source: AppliedSource, before: str | None, after: str | None,
) -> tuple[str | None, str | None]:
    if before is None and after is None:
        return None, None
    prefix = 0
    for left, right in zip(source.before, source.after):
        if left != right:
            break
        prefix += 1
    before_core, after_core = source.before[prefix:], source.after[prefix:]
    suffix = 0
    for left, right in zip(reversed(before_core), reversed(after_core)):
        if left != right:
            break
        suffix += 1
    if suffix:
        before_core, after_core = before_core[:-suffix], after_core[:-suffix]
    # Bound an adversarial repeated residual without treating its entire
    # unchanged text as a broad replacement.
    if len(before_core) * len(after_core) > MAX_CHANGE_SOURCE * MAX_EFFECT_QUOTE:
        return None, None

    def overlaps(text: str, quote: str | None, start: int, end: int) -> bool:
        return bool(quote and start < end
                    and text.find(quote, max(0, start - len(quote) + 1), end + len(quote) - 1) >= 0)

    changed_before = changed_after = False
    for kind, old_start, old_end, new_start, new_end in SequenceMatcher(
        None, before_core, after_core, autojunk=False,
    ).get_opcodes():
        if kind == "equal":
            continue
        changed_before |= overlaps(source.before, before, old_start + prefix, old_end + prefix)
        changed_after |= overlaps(source.after, after, new_start + prefix, new_end + prefix)
    return before if changed_before else None, after if changed_after else None


def accepted_applied_effect(
    source: AppliedSource, structure: OutlineStructure, row: Mapping[str, object], record_id: str | None,
) -> AppliedEffect | None:
    """Keep only findings tied to the exact change and supported direct connections."""
    scope = source.scope
    assessment, reason = row["assessment"], row["reason"]
    if assessment == "insufficient":
        return None
    offered = row["before_quote"], row["after_quote"]
    before, after = _qualified_changed_quotes(source, *offered)
    if before is None and after is None:
        return None
    if (before, after) != offered:
        reason += " 변경 구간을 가리키지 않는 인용은 제외했습니다."
    finding = AppliedEffect(
        scope, assessment, reason, before, after, (), ((scope, scope_version(structure, scope)),), record_id,
    )
    if len({connection["scope"] for connection in row["connections"]}) != len(row["connections"]):
        counts = {}
        for connection in row["connections"]:
            key = connection["scope"]
            counts[key] = counts.get(key, 0) + 1
        connections = {
            connection["scope"]: connection if counts[connection["scope"]] == 1
            else {"quote": None, "reason": "동일한 연결에 서로 다른 근거가 제출되었습니다."}
            for connection in row["connections"]
        }
    else:
        connections = {connection["scope"]: connection for connection in row["connections"]}
    return accept_applied_connections(finding, structure, connections, record_id)


def accept_applied_connections(
    finding: AppliedEffect, structure: OutlineStructure, offered: Mapping[str, Mapping[str, object]], record_id: str | None,
) -> AppliedEffect:
    """Admit exact link evidence independently of the already verified edit."""
    accepted = {connection.scope: connection for connection in finding.connections}
    pending = {connection.scope: connection for connection in finding.pending_connections}
    for scope, row in offered.items():
        source = structure.scope_text(scope)
        quote = row["quote"]
        if scope != finding.scope and quote is not None and source and substantive_evidence(source, quote):
            accepted[scope] = AppliedConnection(scope, quote, row["reason"], record_id)
            pending.pop(scope, None)
        elif scope not in accepted:
            reason = row["reason"] if quote is None else "이 연결의 인용을 해당 원문에서 확인하지 못했습니다."
            pending[scope] = PendingConnection(scope, reason)
    versions = tuple((scope, scope_version(structure, scope)) for scope in (finding.scope, *accepted))
    return replace(finding, connections=tuple(accepted.values()), pending_connections=tuple(pending.values()),
                   source_versions=versions)


def applied_task_evidence(
    todo: OutlineTodo, structure: OutlineStructure, review: OutlineReviewState,
    check: Mapping[str, object] | None, retained: tuple[AppliedEffect, ...],
) -> tuple[tuple[str, str], ...]:
    """Validate task closure evidence only for that task's own complete scope."""
    if check is None or todo.author_protected or todo.scope_excess or todo.optional_omission:
        return ()
    scopes = {key for key in (todo.scope, *todo.related_sections) if key != "overall"}
    evidence = {}
    for row in check["quotes"]:
        key, quote = row["scope"], row["quote"]
        source = structure.scope_text(key)
        if key not in scopes or key in evidence or not source or not substantive_evidence(source, quote):
            return ()
        evidence[key] = quote
    for finding in retained:
        if any(scope_version(structure, key) != digest for key, digest in finding.source_versions):
            continue
        for scope, quote in ((finding.scope, finding.after_quote), *((link.scope, link.quote) for link in finding.connections)):
            if scope in scopes and quote and substantive_evidence(structure.scope_text(scope) or "", quote):
                evidence.setdefault(scope, quote)

    relationship_retained = retained_applied_relationship(todo, structure, review)
    if relationship_retained:
        for result in review.scope_reviews:
            judgment = result.assessment
            if (judgment.section in scopes and judgment.satisfied and judgment.evidence and result.invalidated_reason is None
                    and result.rule_version == FIELD_SPEC_REVISION and all(
                        scope_version(structure, key) == digest for key, digest in result.source_versions
                    )):
                evidence.setdefault(judgment.section, judgment.evidence)
    if not scopes or set(evidence) != scopes:
        return ()
    return tuple(evidence.items())


def covered_applied_relationship(
    todo: OutlineTodo, structure: OutlineStructure, review: OutlineReviewState, findings: tuple[AppliedEffect, ...],
) -> bool:
    required = set(key for key in (todo.scope, *todo.related_sections) if key != "overall")
    if len(required) <= 1 or retained_applied_relationship(todo, structure, review):
        return True

    def root(scope: str) -> str | None:
        return max((key for key in required if within_scope(scope, key)), key=len, default=None)

    connected = {key: set() for key in required}
    for finding in findings:
        if any(scope_version(structure, key) != digest for key, digest in finding.source_versions):
            continue
        source = root(finding.scope)
        if source is not None:
            for link in finding.connections:
                target = root(link.scope)
                if target is not None:
                    connected[source].add(target)
                    connected[target].add(source)
    covered = {min(required)}
    while more := set().union(*(connected[key] for key in covered)) - covered:
        covered.update(more)
    return covered == required
