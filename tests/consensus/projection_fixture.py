"""Deterministic inputs and helpers for phase-confirmed consensus tests."""

from __future__ import annotations

import hashlib

from story_writing_agents import authoring_admission as admission
from story_writing_agents.consensus import (
    AuthoringIntent,
    ConsensusDecision,
    ConsensusEvent,
    ConsensusInputKind,
    ConsensusPhaseDecision,
)
from story_writing_agents.consensus.contracts import candidate_material_handle
from story_writing_agents.core_document_readiness import (
    AuthoringTarget,
    project_readiness,
    require_readiness,
)
from tests.lead_fixtures.preparation_data import (
    fixture_assessment as _fixture_assessment,
)
from tests.lead_fixtures.specialist_routing import ADMISSION_BRIEF as _ADMISSION_BRIEF


_FIXTURE_DRAFT = _ADMISSION_BRIEF + "\nSupplied opening: Nora discovers the letter is missing before the oath."
_FIXTURE_RULING = _ADMISSION_BRIEF + "\nKeep the reveal in chapter three and preserve the supplied motive."
_FIXTURE_TEXTS = {hashlib.sha256(v.encode()).hexdigest(): v for v in (
    _ADMISSION_BRIEF, _FIXTURE_DRAFT, _FIXTURE_RULING,
)}
_UNIT_DIRECTION = candidate_material_handle(hashlib.sha256(_ADMISSION_BRIEF.encode()).hexdigest())
_USER_ASSESSMENT = _fixture_assessment()
_MATERIAL_ASSESSMENT = _fixture_assessment(foundation_ids=("input_material",), user_id="user_direction")
_RULING_ASSESSMENT = _fixture_assessment(user_id="ruling_input")

def _fixture_qualification(texts, identity, workflow_id, material, assessment, *, input_kind,
                           direction_material=None, ruling_material=None,
                           source_revision_id="r0", authoring_target=None):
    user_input = input_kind is ConsensusInputKind.PROMPT and material.locator.startswith("candidate:")
    rows = (("user_input" if user_input else "input_material", material,
        admission.AdmissionSourceKind.USER if user_input else admission.AdmissionSourceKind.MATERIAL),
        ("user_direction", direction_material, admission.AdmissionSourceKind.USER),
        ("ruling_input", ruling_material, admission.AdmissionSourceKind.USER))
    facts = []
    for alias, handle, kind in rows:
        if handle is None:
            continue
        text = texts.get(handle.digest)
        if text is None or hashlib.sha256(text.encode()).hexdigest() != handle.digest:
            return admission.AuthoringAdmissionNeeded(
                admission.AdmissionStatus.NEEDS_INFORMATION, ("Supply registered concrete fixture material.",), (),
            )
        facts.append(admission.AdmissionSource(
            alias, kind, handle.locator, "sha256:" + handle.digest,
            "literal_user" if kind is admission.AdmissionSourceKind.USER else "input_only", len(text.encode()),
        ))
    request = {
        "input": material.digest,
        "direction": None if direction_material is None else direction_material.digest,
        "ruling": None if ruling_material is None else ruling_material.digest,
    }
    scope = {"session_id": identity.session_id, "conversation_id": identity.conversation_id,
        "workflow_id": workflow_id, "input_kind": input_kind.value,
             "authoring_target": None if authoring_target is None else authoring_target.value, "input_locator": material.locator,
        "direction_locator": None if direction_material is None else direction_material.locator,
        "ruling_locator": None if ruling_material is None else ruling_material.locator,
        "source_revision_id": source_revision_id, "intent": "authoring"}
    return admission.qualify_authoring_assessment(
        assessment, sources=tuple(facts), request_digest=admission.admission_digest(request), task_id=workflow_id,
        task_revision=int(source_revision_id.removeprefix("r")) + (2 if ruling_material is not None else 1),
        scope_digest=admission.admission_digest(scope),
    )

def _unit_basis(identity, workflow_id, material, assessment, *, input_kind):
    return _fixture_qualification(
        _FIXTURE_TEXTS, identity, workflow_id, material, assessment,
        input_kind=input_kind, direction_material=_UNIT_DIRECTION,
        authoring_target=AuthoringTarget.GLOBAL_OUTLINE,
    )

def _qualify_readiness_fixture_port(self, identity, target):
    return require_readiness(target, project_readiness(None, ()))


def _qualify_fixture_port(self, identity, workflow_id, material, assessment, *, input_kind,
                          direction_material=None, ruling_material=None, source_revision_id="r0",
                          source_workflow_id=None, authoring_target=None):
    if input_kind is ConsensusInputKind.CONTINUATION:
        original = self.load_workflow(
            identity.session_id,
            identity.conversation_id,
            source_workflow_id or workflow_id,
        )
        if original is None or original.submission.input_material != material:
            raise ValueError("fixture continuation original material differs")
        if original.submission.authoring_direction != direction_material:
            raise ValueError("fixture continuation original direction differs")
        original_sources = original.submission.authoring_admission.sources
        input_kind = (ConsensusInputKind.PROMPT if any(v.source_id == "user_input" for v in original_sources)
                      else ConsensusInputKind.SUPPLIED_DRAFT)
    return _fixture_qualification(
        self.fixture_materials, identity, workflow_id, material, assessment, input_kind=input_kind,
        direction_material=direction_material, ruling_material=ruling_material, source_revision_id=source_revision_id,
        authoring_target=authoring_target,
    )

def _capture_fixture_direction(self, text):
    handle = candidate_material_handle(hashlib.sha256(text.encode()).hexdigest())
    self.fixture_materials[handle.digest] = text
    return handle

def _validate_fixture_port(self, request):
    if request.intent is AuthoringIntent.REVIEW_ONLY:
        return
    stored = self.load_workflow(
        request.execution_identity.session_id,
        request.execution_identity.conversation_id,
        request.workflow_id,
    )
    if stored is None or stored.submission.input_material != request.input_material:
        raise ValueError("fixture current original material differs")
    if stored.submission.authoring_direction != request.authoring_direction:
        raise ValueError("fixture current original direction differs")
    continuation = request.continuation
    qualified = self.qualify_consensus_authoring(
        request.execution_identity,
        request.workflow_id,
        request.input_material,
        request.authoring_admission.assessment,
        input_kind=stored.submission.input_kind,
        direction_material=request.authoring_direction,
        ruling_material=None if continuation is None else continuation.ruling_material,
        source_revision_id="r0" if continuation is None else continuation.source_revision_id,
        source_workflow_id=None if continuation is None else continuation.source_workflow_id,
        authoring_target=request.authoring_target,
    )
    if qualified != request.authoring_admission:
        raise ValueError("fixture captured authoring basis differs")


def _phase_decision(
    request,
    request_event: ConsensusEvent,
    choice: ConsensusDecision = ConsensusDecision.CONFIRM,
    *,
    confirmation_id: str = "confirmation-1",
) -> ConsensusPhaseDecision:
    return ConsensusPhaseDecision(
        confirmation_id=confirmation_id,
        **{field: getattr(request, field) for field in (
            "phase_request_id", "proposal_id", "execution_identity", "revision_id", "request_digest")},
        request_event_id=request_event.event_id,
        request_event_sequence=request_event.sequence,
        decision=choice,
        revision_request="Repair the conflict."
        if choice is ConsensusDecision.REVISE
        else None,
    )
