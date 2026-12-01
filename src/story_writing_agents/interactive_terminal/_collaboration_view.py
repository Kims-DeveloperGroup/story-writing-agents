"""Project validated collaboration events into safe semantic terminal views."""

from __future__ import annotations

from ..document_plan import DocumentPlanView, DocumentNodeState
from ..conversations.event_contracts.synchronization import SynchronizationPayload

from ..review_contracts import LeadPreliminaryReview
from ..specialist_routing import SpecialistStagePlan
from dataclasses import replace
from ..agents import AGENT_SPECS, LEAD_ORCHESTRATOR, PLOT_ARCHITECT, CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST

from ..core_document_readiness import AuthoringTarget, DEPENDENCIES, CoreDocumentReadiness, CoreDocumentReadinessNeeded, project_readiness

from collections.abc import Iterable, Mapping
from enum import StrEnum
from ..editorial_state import EditorialStateProjection
from ..lead_premise_decisions import PremiseDecisionReport, PremiseReportRef, premise_value_to_dict
from ..lead_task_transitions import LeadPublicResponse, task_value_to_dict

from ..conversations import (
    project_collaboration_history,
    CollaborationLeadTaskDecisionPayload,
    CollaborationLeadTaskTransitionPayload,
    CollaborationLeadMaterialCapturePayload,
    CollaborationLeadDiscussionPayload,
    CollaborationLeadPublicResponsePayload,
    CollaborationLeadExplorationRequestPayload,
    CollaborationLeadExplorationResultPayload,
    CollaborationExplorationAdoptionPayload,
    CollaborationPremiseDecisionPayload,
    CollaborationPremiseSelectionPayload,
    CollaborationPremiseFreshWorkAdmissionPayload,
    ArtifactObjectivePayload,
    ArtifactObjectivePayloadV2,
    LeadRecommendationRequestPayload,
    LeadRecommendationDecisionPayload,
    LeadRecommendationStartedPayload,
    LeadRecommendationResultPayload,
    LeadObjectiveAction,
    ArtifactApplicationDecisionPayload,
    ArtifactApplicationDecisionResult,
    ArtifactApplicationRequestPayload,
    ArtifactApplicationResultPayload,
    ArtifactProposalStatePayload,
    ArtifactProposalState,
    ArtifactReviewCandidatePayload,
    ArtifactReviewedProposal,
    ArtifactReviewFailurePayload,
    ArtifactReviewSynthesisPayload,
    CollaborationAssignment,
    CollaborationAssignmentDispatchPayload,
    CollaborationConfirmationPayload,
    CollaborationEvent,
    CollaborationExecutionResult,
    CollaborationInterruptionPayload,
    CollaborationLeadJudgmentPayload,
    CollaborationLeadEvidence,
    CollaborationLeadOutcomeFailurePayload,
    CollaborationLeadSynthesisPayload,
    CollaborationMessagePayload,
    CollaborationProposal,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    CollaborationInvocationKind,
    CollaborationSpecialistReplyPayload,
    CollaborationStepState,
    CollaborationStepStatePayload,
    CollaborationTerminalOutcomePayload,
    CollaborationNextAction,
    LeadTurnResult,
    StoryCommitDecisionPayload,
    StoryCommitDecisionResult,
    StoryCommitRequestPayload,
    StoryCommitResultPayload,
)
from ..reply_trace import ReplyTrace
from ..specialist_routing import AuthoringScope
from ..writing_artifacts import (
    ArtifactCreateOperation,
    ArtifactDeleteOperation,
    ArtifactPatchOperation,
    ArtifactRenameOperation,
    ArtifactReplaceOperation,
)
from ._model import (
    Field,
    ListView,
    Message,
    MessagePresentation,
    Notice,
    Panel,
    Prompt,
    Record,
    Section,
    SemanticRole,
    SpeakerAccent,
    ViewState,
)
from ._response_usage import ResponseUsage, response_footer, response_usage, turn_usage_summary
from ._metadata_text import format_metadata_text


def _accepted_public_event(value: LeadTurnResult | CollaborationEvent,
                           events: tuple[CollaborationEvent, ...]) -> CollaborationEvent | None:
    owner = value.payload if type(value) is CollaborationEvent else value
    invocation = getattr(owner, "provider_invocation_id", None)
    if invocation is None:
        return None
    header = (value.session_id, value.conversation_id, value.turn_id, value.step_id)
    matches = tuple(event for event in events
        if type(event.payload) is CollaborationLeadPublicResponsePayload
        and event.payload.response.acceptance.value == "accepted"
        and event.payload.response.invocation_id == invocation
        and (event.session_id, event.conversation_id, event.turn_id, event.step_id) == header
        and (type(value) is not CollaborationEvent or event.sequence < value.sequence))
    return matches[0] if len(matches) == 1 else None


def _runtime_notice(value: LeadTurnResult | CollaborationEvent,
                    events: tuple[CollaborationEvent, ...]) -> bool:
    owner = value.payload if type(value) is CollaborationEvent else value
    if type(value) is CollaborationEvent and (type(owner) not in {
            CollaborationLeadJudgmentPayload, CollaborationLeadSynthesisPayload, CollaborationMessagePayload}
            or value.sender.agent_id != LEAD_ORCHESTRATOR or value.recipient.kind.value != "user"):
        return False
    trace = getattr(owner, "trace", None)
    if trace is not None and trace.origin.value == "runtime_fallback":
        return True
    if type(value) is CollaborationEvent:
        if type(owner) is CollaborationMessagePayload:
            source = _conversation_finalized_source(value, events, {event.event_id: event for event in events})
            return source is not None and _runtime_notice(source, events)
        if type(owner) is not CollaborationLeadJudgmentPayload:
            return False
    else:
        source = _live_response_source(value, events)
        if source is not None and _runtime_notice(source, events):
            return True
    source = _accepted_public_event(value, events)
    return source is not None and source.payload.response.response_text != owner.message


def _front_response_metadata(value: LeadTurnResult | CollaborationEvent,
                             events: tuple[CollaborationEvent, ...]) -> str:
    source = _accepted_public_event(value, events)
    if source is not None:
        response = source.payload.response
        return response_footer(response.response_kind or "unavailable", _public_usage(events, response))
    owner = value.payload if type(value) is CollaborationEvent else value
    calls = tuple(event for event in events
        if type(event.payload) is CollaborationProviderCallPayload
        and event.payload.state is CollaborationProviderCallState.SUBMITTED
        and event.payload.invocation_id == getattr(owner, "provider_invocation_id", None)
        and event.payload.role == LEAD_ORCHESTRATOR
        and (event.session_id, event.conversation_id, event.turn_id, event.step_id) ==
            (value.session_id, value.conversation_id, value.turn_id, value.step_id)
        and (type(value) is not CollaborationEvent or event.sequence < value.sequence))
    usage = ResponseUsage(scope="physical_call")
    if len(calls) == 1:
        call = calls[0]
        usage = response_usage(events, session_id=call.session_id,
            conversation_id=call.conversation_id, turn_id=call.turn_id, step_id=call.step_id,
            invocation_id=call.payload.invocation_id, role=LEAD_ORCHESTRATOR,
            invocation_kinds=frozenset({call.payload.invocation_kind}), call_id=call.payload.call_id)
    return response_footer(owner.kind.value, usage)


def _live_response_source(result: LeadTurnResult,
                          events: tuple[CollaborationEvent, ...]) -> CollaborationEvent | None:
    """Resolve non-front response ownership through typed identities and finalization receipts."""
    header = (result.session_id, result.conversation_id, result.turn_id, result.step_id)
    sources = {}
    by_id = {event.event_id: event for event in events}
    for event in events:
        if (event.session_id, event.conversation_id, event.turn_id, event.step_id) != header:
            continue
        payload = event.payload
        if type(payload) in {CollaborationLeadSynthesisPayload, ArtifactReviewSynthesisPayload,
                            CollaborationLeadDiscussionPayload}:
            if (result.provider_invocation_id is not None and
                    payload.provider_invocation_id == result.provider_invocation_id):
                sources[event.event_id] = event
        elif type(payload) is CollaborationLeadExplorationResultPayload:
            calls = tuple(fact for fact in events
                if type(fact.payload) is CollaborationProviderCallPayload
                and fact.payload.state is CollaborationProviderCallState.SUBMITTED
                and fact.payload.call_id == payload.report.provider_call_id
                and fact.payload.invocation_id == result.provider_invocation_id
                and fact.payload.invocation_kind is CollaborationInvocationKind.LEAD_EXPLORATION
                and fact.payload.role == LEAD_ORCHESTRATOR
                and (fact.session_id, fact.conversation_id, fact.turn_id, fact.step_id) == header)
            if len(calls) == 1:
                sources[event.event_id] = event
        elif (type(payload) is CollaborationMessagePayload and
                payload.provider_invocation_id == result.provider_invocation_id and
                payload.content == result.message):
            if (event.sender.agent_id == LEAD_ORCHESTRATOR and event.recipient.kind.value == "user"
                    and payload.trace is not None and payload.trace.origin.value == "runtime_fallback"):
                sources[event.event_id] = event
            elif result.provider_invocation_id is not None:
                source = _conversation_finalized_source(event, events, by_id)
                if (source is not None and
                        source.payload.provider_invocation_id == result.provider_invocation_id):
                    sources[source.event_id] = source
    for source in tuple(sources.values()):
        payload = source.payload
        if type(payload) is ArtifactReviewSynthesisPayload and any(
                type(candidate.payload) is CollaborationLeadSynthesisPayload and
                _conversation_synthesis_identity(candidate) == (
                    source.session_id, source.conversation_id, source.step_id,
                    payload.consultation_proposal_id, payload.consultation_proposal_revision,
                    payload.consultation_proposal_digest, payload.execution_attempt_id,
                    payload.reply_event_ids) for candidate in sources.values()):
            sources.pop(source.event_id)
    return next(iter(sources.values())) if len(sources) == 1 else None


def _live_response_metadata(result: LeadTurnResult,
                            events: tuple[CollaborationEvent, ...]) -> str | None:
    if _accepted_public_event(result, events) is None:
        source = _live_response_source(result, events)
        if source is not None:
            payload = source.payload
            content = (payload.content if type(payload) is CollaborationMessagePayload
                else payload.report.response_text if type(payload) is CollaborationLeadDiscussionPayload
                else payload.report.message if type(payload) is CollaborationLeadExplorationResultPayload
                else payload.message)
            return _event_response_items((_message("Lead", content),), source, events)[0].metadata
    return _front_response_metadata(result, events)


def project_conversation_messages(
    events: tuple[CollaborationEvent, ...],
    *,
    history_events: tuple[CollaborationEvent, ...] | None = None,
) -> tuple[tuple[CollaborationEvent, Message], ...]:
    """Project selected durable messages with one source anchor per response.

    Complete history supplies response identity and usage context. Selection
    never promotes physical provider observations or workflow records to chat.
    """
    validate_collaboration_event_order(events)
    context = events if history_events is None else history_events
    validate_collaboration_event_order(context)
    by_id = {event.event_id: event for event in context}
    if len(by_id) != len(context) or any(by_id.get(event.event_id) != event for event in events):
        raise ValueError("conversation messages must belong to their exact history")
    suppressed: set[str] = set()
    batches: dict[str, list[CollaborationEvent]] = {}
    for event in context:
        batches.setdefault(event.batch_id, []).append(event)
    finalized_sources: dict[str, CollaborationEvent] = {}
    syntheses = tuple(event for event in context if type(event.payload) is CollaborationLeadSynthesisPayload)
    for event in context:
        payload = event.payload
        if type(payload) is ArtifactReviewSynthesisPayload:
            if any(_conversation_synthesis_identity(source) == (
                event.session_id, event.conversation_id, event.step_id,
                payload.consultation_proposal_id, payload.consultation_proposal_revision,
                payload.consultation_proposal_digest, payload.execution_attempt_id,
                payload.reply_event_ids,
            ) for source in syntheses):
                suppressed.add(event.event_id)
        source = _conversation_finalized_source(event, tuple(batches[event.batch_id]), by_id)
        if source is not None:
            suppressed.add(source.event_id)
            finalized_sources[event.event_id] = source
    projected = []
    for event in events:
        if event.event_id in suppressed:
            continue
        message = _conversation_message(event, context, finalized_sources.get(event.event_id))
        if message is not None:
            projected.append((event, message))
    return tuple(projected)


def _conversation_synthesis_identity(event: CollaborationEvent) -> tuple:
    payload = event.payload
    return (event.session_id, event.conversation_id, event.step_id,
            payload.proposal_id, payload.proposal_revision, payload.proposal_digest,
            payload.execution_attempt_id, payload.reply_event_ids)


def _conversation_finalized_source(
    notice: CollaborationEvent,
    events: tuple[CollaborationEvent, ...],
    by_id: Mapping[str, CollaborationEvent],
) -> CollaborationEvent | None:
    """Bind a final notice through its batch's durable execution-result link."""
    if (type(notice.payload) is not CollaborationMessagePayload
            or notice.sender.agent_id != LEAD_ORCHESTRATOR
            or notice.recipient.kind.value != "user"):
        return None
    source = _finalized_synthesis_source(notice, tuple(by_id.values()))
    if source is not None:
        return source
    batch = tuple(event for event in events if event.batch_id == notice.batch_id)
    notices = tuple(event for event in batch
                    if type(event.payload) is CollaborationMessagePayload
                    and event.sender.agent_id == LEAD_ORCHESTRATOR
                    and event.recipient.kind.value == "user")
    states = tuple(event for event in batch
                   if type(event.payload) is CollaborationStepStatePayload
                   and event.payload.execution_result_event_id is not None
                   and (event.session_id, event.conversation_id, event.turn_id, event.step_id)
                   == (notice.session_id, notice.conversation_id, notice.turn_id, notice.step_id))
    if len(notices) != 1 or notices[0] != notice or len(states) != 1:
        return None
    state = states[0]
    execution = by_id.get(state.payload.execution_result_event_id)
    if execution is None or type(execution.payload) is not CollaborationExecutionResult:
        return None
    result = execution.payload
    source = by_id.get(result.synthesis_result_event_id)
    if source is None or type(source.payload) is not CollaborationLeadSynthesisPayload:
        return None
    synthesis = source.payload
    identity = (result.proposal_id, result.proposal_revision, result.proposal_digest, result.execution_attempt_id)
    if (source.sender.agent_id != LEAD_ORCHESTRATOR or source.recipient.kind.value != "user"
            or any((event.session_id, event.conversation_id, event.step_id)
                   != (notice.session_id, notice.conversation_id, notice.step_id)
                   for event in (source, execution))
            or (state.payload.proposal_id, state.payload.proposal_revision,
                state.payload.proposal_digest) != identity[:3]
            or (state.payload.execution_attempt_id is not None
                and state.payload.execution_attempt_id != result.execution_attempt_id)
            or (synthesis.proposal_id, synthesis.proposal_revision,
                synthesis.proposal_digest, synthesis.execution_attempt_id) != identity
            or not source.sequence < execution.sequence < notice.sequence < state.sequence
            or (notice.payload.provider_invocation_id is not None
                and synthesis.provider_invocation_id is not None
                and notice.payload.provider_invocation_id != synthesis.provider_invocation_id)):
        return None
    return source


def _conversation_message(
    event: CollaborationEvent,
    events: tuple[CollaborationEvent, ...],
    finalized_source: CollaborationEvent | None,
) -> Message | None:
    payload = event.payload
    agent_id = event.sender.agent_id
    role = SemanticRole.AGENT
    if type(payload) is CollaborationMessagePayload:
        if ((payload.validation_details and not _runtime_notice(event, events))
                or event.sender.kind.value not in {"user", "lead", "specialist"}):
            return None
        if event.sender.kind.value != "user" and event.recipient.kind.value != "user":
            return None
        content = payload.content
        if event.sender.kind.value == "user":
            sender, role = "User", SemanticRole.DEFAULT
        else:
            sender = "Lead" if agent_id == LEAD_ORCHESTRATOR else AGENT_SPECS[agent_id].display_name
            if _runtime_notice(event, events):
                sender, role = "Runtime", SemanticRole.INFO
    elif type(payload) is CollaborationLeadPublicResponsePayload:
        if payload.response.acceptance.value != "accepted":
            return None
        judgments = tuple(fact for fact in events
            if type(fact.payload) is CollaborationLeadJudgmentPayload
            and fact.sequence > event.sequence
            and fact.payload.provider_invocation_id == payload.response.invocation_id
            and (fact.session_id, fact.conversation_id, fact.turn_id, fact.step_id) ==
                (event.session_id, event.conversation_id, event.turn_id, event.step_id))
        if len(judgments) != 1 or _accepted_public_event(judgments[0], events) != event:
            return None
        judgment = judgments[0].payload
        runtime = (judgment.trace is not None and judgment.trace.origin.value == "runtime_fallback")
        if not runtime and payload.response.response_text == judgment.message:
            return None
        content, sender = payload.response.response_text, "Lead"
    elif type(payload) in {CollaborationLeadJudgmentPayload, CollaborationLeadSynthesisPayload, ArtifactReviewSynthesisPayload}:
        content, sender = payload.message, "Lead"
        if _runtime_notice(event, events):
            sender, role = "Runtime", SemanticRole.INFO
    elif type(payload) is CollaborationLeadDiscussionPayload:
        content, sender = payload.report.response_text, "Lead"
    elif type(payload) is CollaborationLeadExplorationResultPayload:
        content, sender = payload.report.message, "Lead"
    elif type(payload) is CollaborationSpecialistReplyPayload:
        content, sender = payload.message, AGENT_SPECS[agent_id].display_name
    else:
        return None
    if finalized_source is not None:
        source_content = finalized_source.payload.message
        if content != source_content and not content.startswith(source_content + "\n\n"):
            content = f"{source_content}\n\n{content}"
    parts = [content]
    if type(payload) is CollaborationLeadExplorationResultPayload:
        parts.insert(0, "Exploration (provisional)")
        for idea in payload.report.ideas:
            parts.append(f"{idea.kind.value.replace('_', ' ')} (provisional)\n\n{idea.material_text}")
        parts.extend(observation.text for observation in payload.report.grounded_observations)
    if type(payload) is CollaborationSpecialistReplyPayload:
        if payload.premise_analysis is not None:
            parts.append("Premise alternatives (provisional)")
            for alternative in payload.premise_analysis.alternatives:
                parts.append("\n\n".join((alternative.alternative_key, alternative.premise_text,
                                           alternative.rationale, *alternative.tradeoffs)))
        parts.extend(f"Premise conflict: {conflict.reason}" for conflict in payload.premise_conflicts)
    synthesis = finalized_source.payload if finalized_source is not None else payload
    if type(synthesis) is CollaborationLeadSynthesisPayload and synthesis.premise_report is not None:
        report = synthesis.premise_report
        parts.extend(("Premise analysis (provisional)", report.spec.question))
        if content != report.summary.message and not content.startswith(report.summary.message + "\n\n"):
            parts.append(report.summary.message)
        parts.extend("\n\n".join((option.option_key, option.premise_text, option.rationale)) for option in report.options)
    usage_source = finalized_source or event
    usage_content = usage_source.payload.message if usage_source is not event else content
    message = _event_response_items((_message(sender, usage_content, role=role),), usage_source, events)[0]
    return replace(message, content="\n\n".join(parts))


_STATE_GUIDANCE = {
    CollaborationStepState.AWAITING_CONFIRMATION: (
        "Nothing has started. Confirm, reject, revise, or continue the conversation."
    ),
    CollaborationStepState.RECONFIRMATION_REQUIRED: (
        "Live start authority was lost. Review the unchanged proposal and decide again."
    ),
    CollaborationStepState.CONFIRMED: (
        "The decision is durable; this record alone cannot start work after restart."
    ),
    CollaborationStepState.RUNNING: "A fresh attempt was recorded before external work.",
    CollaborationStepState.COMPLETED: "The complete visible result is durable.",
    CollaborationStepState.REJECTED: "The proposal did not run.",
    CollaborationStepState.SUPERSEDED: (
        "This proposal is no longer confirmable; a replacement or new input took precedence."
    ),
    CollaborationStepState.INTERRUPTED: (
        "Work stopped with a known outcome. Review the visible result before continuing."
    ),
    CollaborationStepState.FAILED: "The attempt failed with inspectable terminal facts.",
    CollaborationStepState.OUTCOME_UNKNOWN: (
        "External work may have happened. Do not replay it; inspect and recover."
    ),
    CollaborationStepState.RECOVERY_REQUIRED: (
        "Authoritative history is uncertain. Normal collaboration requires recovery."
    ),
}


def project_collaboration_event(
    event: CollaborationEvent,
    *,
    show_details: bool = False,
    input_references: Mapping[str, str] | None = None,
    candidate_paths: Mapping[str, tuple[str, ...]] | None = None,
    proposals: Mapping[str, CollaborationProposal] | None = None,
    history_events: tuple[CollaborationEvent, ...] = (),
) -> Panel:
    """Return one complete semantic view for one validated durable event."""

    if type(event) is not CollaborationEvent:
        raise TypeError("event must be a CollaborationEvent")
    if type(show_details) is not bool:
        raise TypeError("show_details must be a bool")
    references = {} if input_references is None else input_references
    paths = {} if candidate_paths is None else candidate_paths
    proposal_index = {} if proposals is None else proposals

    items: list[Section | Field | Notice | Message | Record | ListView] = [
        Field("Sequence", str(event.sequence)),
        Field("Event", event.event_id),
        Field("Turn", event.turn_id),
        Field("Kind", event.kind.value),
        Field("Actors", f"{event.sender.agent_id or event.sender.kind.value} → {event.recipient.agent_id or event.recipient.kind.value}"),
        Field("From", _actor(event.sender.kind.value, event.sender.agent_id)),
        Field("To", _actor(event.recipient.kind.value, event.recipient.agent_id)),
        Field("Step", event.step_id),
    ]
    items.extend(_payload_items(event.payload, references, paths, proposal_index, session_id=event.session_id))
    if show_details:
        items.append(
            Section(
                "Record identity",
                (
                    Field("Event", event.event_id),
                    Field("Turn", event.turn_id),
                    Field("Conversation", event.conversation_id),
                    Field("Batch", event.batch_id),
                    Field("Batch position", f"{event.batch_ordinal + 1}/{event.batch_size}"),
                    Field("Timestamp", event.timestamp),
                ),
            )
        )
    items = list(_event_response_items(tuple(items), event, history_events))
    return Panel(
        f"Collaboration · {event.kind.value.replace('_', ' ')}",
        tuple(items),
        state=_event_state(event.payload),
    )


def _premise_report_items(report: PremiseDecisionReport, ref: PremiseReportRef | None = None, *, show_message=True) -> tuple:
    items = [Notice("Whole provisional options require explicit USER choice; no candidate or artifact authority.", label="Premise analysis (provisional)"),
        Field("Question", report.spec.question_id), Field("Dependency slot", report.spec.slot_id),
        _message("Unresolved premise", report.spec.question),
        Field("Analysis status", report.summary.status), Field("Report digest", report.report_digest),
        Field("Submitted analysis calls", str(report.cost.physical_calls_spent)),
        Field("Analysis call identities", _joined(report.cost.submitted_call_ids)),
        Field("Analysis rounds", str(report.cost.rounds_spent))]
    if show_message:
        items.append(_message("Exact terminal premise report", report.summary.message))
    if ref is not None:
        items.extend((Field("Source conversation", ref.source_conversation_id), Field("Report event", ref.report_event_id)))
    if report.prior_authoring_cost is not None:
        items.extend((Field("Prior authoring calls", str(report.prior_authoring_cost.physical_calls_spent)),
            Field("Prior authoring call identities", _joined(report.prior_authoring_cost.submitted_call_ids)),
            Field("Prior authoring rounds", str(report.prior_authoring_cost.rounds_spent))))
    if report.prior_analysis_report_ref is not None:
        items.append(Field("Earlier analysis cost receipt", report.prior_analysis_report_ref.report_event_id + " / " + report.prior_analysis_report_ref.report_digest))
    if report.prior_admission_ref is not None:
        items.append(Field("Earlier admitted front cost head", report.prior_admission_ref.event_id + " / " + report.prior_admission_ref.digest))
    items.extend((ListView("Whole options", tuple(Record(option.option_id, title=option.option_key,
        fields=(Field("Material SHA-256", option.material_digest), Field("Rationale", option.rationale),
            Field("Every analyst disposition", "\n".join(
                f"{item.reply_event_id}: {item.disposition}; alternatives: {_joined(item.alternative_keys)}; reason: {item.reason}; residual cost: {item.residual_cost}"
                for item in option.reply_dispositions))), content=option.premise_text) for option in report.options)),
        Field("Provisional recommended option", report.recommended_option_id or "none"),
        Notice("Costs remain on distinct lineages. Earlier report/admission receipts and other failed fronts remain in history; fresh authoring needs new Confirm. Use /premise to choose, reject or defer.", label="next action")))
    return tuple(items)


def project_editorial_state(state: EditorialStateProjection) -> Panel:
    """Display selected direction separately from observed artifact authority."""
    items = []
    for record in state.current_records:
        scoped = state.scope_state(record.ref)
        coverage = scoped.coverage
        target = "; ".join(
            item.path if item.start_line is None else
            f"{item.path}:{item.start_line}-{item.end_line} @ {item.source_sha256}"
            for item in coverage.scope.targets
        ) or "unknown: " + (coverage.scope.clarification or "clarification required")
        items.extend((
            Field(f"Editorial {record.record_id} | Revision {record.revision}",
                  f"{state.effective_approval(record.ref).value}: {record.draft.text}"),
            Field("Target coverage", target),
            Field("Remaining intent", coverage.status),
        ))
        if coverage.exclusions:
            items.append(Field("Excluded coverage", "; ".join(
                f"{item.path}:{item.start_line}-{item.end_line} @ {item.source_sha256}"
                for item in coverage.exclusions)))
        if scoped.explicit_conflicts:
            items.append(Field("Explicit USER conflicts", str(len(scoped.explicit_conflicts))))
        if scoped.unclassified_overlaps:
            items.append(Field("Geometric overlaps (unclassified)",
                               ", ".join(ref.record_id for ref in scoped.unclassified_overlaps)))
        attempts = tuple(item for item in state.application_attempts
                         if item.record_ref.record_id == record.record_id)
        for attempt in attempts:
            items.append(Field(f"Historical Apply | Editorial revision {attempt.record_ref.revision}",
                               f"{attempt.phase}: {attempt.application_id}; "
                               + ("coverage verified" if attempt.verified_coverage is not None
                                  else "coverage unverified")))
    items.append(Field("Current manuscript", "not established by editorial selection or historical Apply; current source qualification remains required"))
    return Panel("Editorial direction", tuple(items))


def project_core_document_readiness(readiness: CoreDocumentReadiness | CoreDocumentReadinessNeeded) -> Panel:
    """Expose semantic status/currentness without review or execution authority."""
    items = []
    if type(readiness) is CoreDocumentReadinessNeeded:
        items.append(Notice(readiness.message, label="needed information"))
    elif type(readiness) is CoreDocumentReadiness:
        for path, reasons in readiness.remaining:
            items.append(Field(path, "Current whole-book criteria satisfied" if not reasons else "; ".join(reasons)))
        available = tuple(target.value for target in AuthoringTarget
                          if all(dependency.value in readiness.complete_documents for dependency in DEPENDENCIES[target]))
        items.append(Field("Prerequisites permit targeted work", "; ".join(available)))
        items.append(Notice("Actual supplied grounds and separate authoring admission remain required; initial outline construction and grounded analysis may proceed while extent is clarified.", label="next work"))
    else:
        raise TypeError("readiness view must be typed")
    items.append(Notice("Document completion does not grant final review, Confirm, Apply or Commit authority.", label="authority"))
    return Panel("Whole-book document readiness", tuple(items))


def _conditional_application_fields(application: ArtifactApplicationRequestPayload) -> tuple[Field, ...]:
    if application.conditional is None:
        return ()
    return tuple(
        Field(
            f"{issue.condition.changed_path} → {issue.condition.target_path}",
            f"{issue.status.value} · {issue.condition.domain.value} · "
            f"{issue.condition.discrepancy} Next work: {issue.condition.action}",
        )
        for issue in application.conditional.issues
    )


def project_lead_confirmation(
    result: LeadTurnResult, *, commit_request: StoryCommitRequestPayload | None = None,
) -> dict:
    """Project summary facts without copying or creating decision authority."""
    request = commit_request or result.story_commit_request
    if request is not None:
        candidate = request.candidate
        return dict(prompt=Prompt("Local commit"), summary=(
            Field("Purpose", "Create the exact disclosed local session-branch commit."),
            Field("Branch", candidate.branch),
            Field("Files", _joined(tuple(item.path for item in candidate.paths))),
            *((
                Field("Reviewed Applies", _joined(candidate.application_ids)),
                Field("Prospective tree", candidate.expected_tree),
            ) if candidate.qualification_digest is not None else ()),
            *((
                Field("Paths left in worktree", _joined(tuple(item.path for item in candidate.remaining_paths))),
            ) if candidate.remaining_paths else ()),
            Field("Message", candidate.proposed_message),
            Field("Git index", "not staged"),
        ), impact=(Notice("Local staging and commit only; no remote push.", label="SCOPE"),))
    application = result.artifact_application_request
    if application is not None:
        operations = application.application_request.change_set.operations
        operation_facts = tuple(_operation_record(operation) for operation in operations)
        summary: tuple[Field | Notice, ...] = (
            Field("Purpose", "Apply the exact reviewed candidate to session files."),
            Field("Target", _operation_paths(operations)),
            Field("Changes", "; ".join(record.identity + ": " + ", ".join(
                field.label + "=" + field.value for field in record.fields)
                for record in operation_facts)),
        )
        if type(application) is ArtifactApplicationRequestPayload:
            summary += _conditional_application_fields(application)
        return dict(prompt=Prompt("Apply reviewed changes"), summary=summary, impact=(
            Notice("Artifact application only; Git index remains unstaged.", label="SCOPE"),
            Notice("A local Commit requires a separate decision.", label="SEPARATE APPROVAL", role=SemanticRole.WARNING),
        ))
    recommendation = result.recommendation_request
    if recommendation is not None:
        return dict(prompt=Prompt("Lead preparation"), summary=(
            Field("Purpose", recommendation.purpose),
            Field("Target", _joined(recommendation.target_paths)),
            Field("Specialists", _joined(recommendation.specialist_ids)),
            Field("Expected result", recommendation.expected_result),
            Field("User impact", recommendation.user_impact),
            Field("Sources", _joined(tuple(_range_reference(item.locator, item.start_line, item.end_line)
                for item in recommendation.basis.inputs))),
        ), impact=(
            Field("Additional calls", "Uncapped" if recommendation.max_preparation_physical_calls is None else f"at most {recommendation.max_preparation_physical_calls}"),
            Notice("One bounded Lead preparation; no artifact write or Git commit.", label="SCOPE"),
            Notice("Review, Apply and Commit each require their own decision.", label="SEPARATE APPROVAL", role=SemanticRole.WARNING),
        ))
    proposal = result.proposal
    if proposal is None:
        raise ValueError("a confirmation requires an exact pending request")
    inputs = {item.input_id: item for item in proposal.basis.inputs}
    specialists = tuple(Record(assignment.specialist_id,
        title=AGENT_SPECS[assignment.specialist_id].display_name,
        fields=(
            Field("Task", assignment.instruction),
            Field("Mode", assignment.mode.value if assignment.mode is not None else "consultation"),
            Field("Sources", _joined(tuple(_range_reference(inputs[input_id].locator,
                inputs[input_id].start_line, inputs[input_id].end_line)
                for input_id in assignment.input_ids if input_id in inputs))),
            Field("Calls", "Uncapped" if assignment.max_physical_calls is None else str(assignment.max_physical_calls)),
        )) for assignment in proposal.assignments)
    modes = {assignment.mode.value if assignment.mode is not None else "consultation" for assignment in proposal.assignments}
    titles = {"review": "Specialist review", "draft": "Specialist drafting",
        "constraint_assessment": "Specialist assessment", "premise_analysis": "Premise analysis",
        "consultation": "Specialist consultation"}
    title = titles[next(iter(modes))] if len(modes) == 1 else "Specialist preparation"
    summary = (Field("Purpose", proposal.purpose),
        Field("Progress", "Parallel specialist work -> Lead synthesis"),
        Field("User impact", proposal.user_impact))
    candidate_bases = tuple(assignment.review_basis.candidate_input_ids
        for assignment in proposal.assignments if assignment.review_basis is not None)
    if modes == {"review"} and len(candidate_bases) == len(proposal.assignments) and len(set(candidate_bases)) == 1:
        summary += (Field("Candidate", "All reviewers assess the same immutable candidate."),)
    budget = proposal.budget
    return dict(prompt=Prompt(title), summary=summary, specialists=specialists, impact=(
        Field("Additional calls", "Uncapped" if budget.max_additional_physical_calls is None else f"at most {budget.max_additional_physical_calls}"),
        Field("Lead synthesis", "Required" if budget.requires_synthesis else "Omitted")
        if budget.synthesis_max_physical_calls is None
        else Field("Lead synthesis calls", f"at most {budget.synthesis_max_physical_calls}"),
        Notice("Provider work only; no artifact write or Git commit.", label="SCOPE"),
    ))


def project_lead_turn_result(
    result: LeadTurnResult, *, public_response_events: tuple[CollaborationEvent, ...] = (),
    elapsed: str | None = None, show_details: bool = False,
) -> Panel:
    """Project one runtime-validated visible lead result without side effects."""

    if type(result) is not LeadTurnResult:
        raise TypeError("result must be a LeadTurnResult")
    role = (
        SemanticRole.ERROR
        if result.next_action is CollaborationNextAction.RETRY_LEAD_TURN
        else SemanticRole.AGENT
    )
    runtime = _runtime_notice(result, public_response_events)
    items: list[Section | Field | Notice | Message | Record | ListView] = [
        *(() if runtime else (_message("Lead (provisional)" if result.exploration is not None else "Lead", result.message, role=role),)),
        *(_reply_trace_items(result.trace) if show_details else ()),
    ]
    items.extend(
        Notice(line, label="validation", role=SemanticRole.ERROR)
        for detail in result.validation_details
        for line in detail.split("\n")
    )
    if result.preliminary_review is not None:
        items.extend(_preliminary_review_items(result.preliminary_review))
    if result.document_plan is not None:
        items.extend(_document_plan_items(result.document_plan))
    if result.discussion is not None:
        items.append(Notice("Read-only discussion; writing task and pending controls stay separately bound."))
        if result.discussion.associated_task_ref is not None:
            ref = result.discussion.associated_task_ref
            items.append(Field("Associated task", f"{ref.task_id} @ {ref.task_revision}"))
    latest = result.public_responses[-1] if result.public_responses else None
    for public in result.public_responses:
        shown_above = (not runtime and public is latest and public.response.acceptance.value == "accepted"
                       and public.response.response_text == result.message)
        items.extend(_public_response_items(public.response, show_text=not shown_above, usage=_public_usage(public_response_events, public.response), show_details=show_details))
    if runtime:
        items.append(_message("Runtime", result.message,
            role=SemanticRole.ERROR if role is SemanticRole.ERROR else SemanticRole.INFO))
    if result.exploration is not None:
        items.extend(_exploration_items(result.exploration))
    if result.premise_report is not None:
        items.extend(_premise_report_items(result.premise_report, result.premise_report_ref,
            show_message=not (result.message == result.premise_report.summary.message
                or result.message.startswith(result.premise_report.summary.message + "\n\nRuntime cost receipt:"))))
    if result.proposal is not None:
        items.extend(_proposal_items(result.proposal, session_id=result.session_id))
    if result.evidence is not None:
        items.extend(_evidence_items(result.evidence))
    items.append(Field("Next action", result.next_action.value))
    if result.state is not None:
        items.extend(
            (
                Field("State", result.state.value),
                Notice(
                    _STATE_GUIDANCE[result.state],
                    label="next action",
                    role=(
                        SemanticRole.ERROR
                        if result.state
                        in {
                            CollaborationStepState.OUTCOME_UNKNOWN,
                            CollaborationStepState.RECOVERY_REQUIRED,
                        }
                        else SemanticRole.INFO
                    ),
                ),
            )
        )
    if result.artifact_proposal is not None:
        items.append(
            Field("Artifact proposal", result.artifact_proposal.state.value)
        )
    if (result.artifact_proposal is not None
            and result.artifact_proposal.state is ArtifactProposalState.AWAITING_CONSULTATION_CONFIRMATION):
        items.append(Field("Semantic impact review", "Other core documents and potentially related manuscripts"))
    if result.artifact_application_request is not None:
        items.extend(
            _payload_items(result.artifact_application_request, {}, {}, {})
        )
    if result.story_commit_request is not None:
        items.extend(_payload_items(result.story_commit_request, {}, {}, {}))
    if result.recommendation_request is not None:
        items.extend(_payload_items(result.recommendation_request, {}, {}, {}, session_id=result.session_id))
    items.extend(_public_response_omission_items(result, public_response_events))
    if result.provider_invocation_id is not None or elapsed is not None:
        items.append(Record("Turn usage", content=format_metadata_text(
            turn_usage_summary(_live_usage(result, public_response_events), elapsed=elapsed))))
    return Panel("Lead", _response_items(tuple(items), result.message,
                 None if runtime else _live_response_metadata(result, public_response_events),
                 SpeakerAccent.CYAN), state=_event_state(result))



def _public_response_omission_items(
    result: LeadTurnResult, events: tuple[CollaborationEvent, ...],
) -> tuple[Notice, ...]:
    """Render persisted omissions only after full replay and exact call matching."""
    if not events:
        return ()
    project_collaboration_history(events)
    current = tuple(event for event in events
                    if (event.session_id, event.conversation_id, event.turn_id, event.step_id) == (
                        result.session_id, result.conversation_id, result.turn_id, result.step_id))
    submitted = tuple(event for event in current
                      if type(event.payload) is CollaborationProviderCallPayload
                      and event.payload.state.value == "submitted"
                      and event.payload.invocation_kind.value in {"lead", "lead_discussion"})
    available = {(event.payload.response.invocation_id, event.payload.response.call_id)
                 for event in current
                 if type(event.payload) is CollaborationLeadPublicResponsePayload}
    items = []
    for notice in current:
        payload = notice.payload
        if (type(payload) is not CollaborationMessagePayload
                or notice.sender.kind.value != "runtime" or notice.recipient.kind.value != "user"
                or payload.trace is not None or payload.validation_details
                or payload.validation_invocation_id is not None
                or payload.validation_call_id is not None):
            continue
        for source in submitted:
            call = source.payload
            identity = (call.invocation_id, call.call_id)
            if source.sequence >= notice.sequence or identity in available:
                continue
            for disposition in ("accepted", "rejected"):
                expected = (
                    f"Public response unavailable for {disposition} call {call.call_id}: "
                    "no bounded literal final response_text was recoverable."
                )
                if payload.content != expected:
                    continue
                diagnostics = tuple(event for event in current
                                    if type(event.payload) is CollaborationMessagePayload
                                    and event.sender.kind.value == "runtime"
                                    and event.recipient.kind.value == "user"
                                    and event.sequence < notice.sequence
                                    and event.payload.validation_details
                                    and (event.payload.validation_invocation_id,
                                         event.payload.validation_call_id) == identity)
                if disposition == "rejected" and not diagnostics:
                    continue
                items.append(Notice(
                    payload.content,
                    label=(f"Public response unavailable — call {call.ordinal} "
                           f"({call.call_kind.value}, {disposition})"),
                    role=SemanticRole.ERROR,
                ))
    return tuple(items)


def _public_response_items(
    response: LeadPublicResponse, *, show_text: bool = True,
    usage: ResponseUsage | None = None, show_details: bool = True,
) -> tuple[Field | Message | Notice | Record, ...]:
    items = [Field("Public response disposition", response.acceptance.value),
             Field("Provider call", f"{response.call_kind} #{response.ordinal} ({response.call_id})"),
             (_message("Lead", response.response_text, role=SemanticRole.AGENT, metadata=response_footer(response.response_kind or "unavailable", usage or ResponseUsage(scope="physical_call", call_count=1))) if show_text else
              Notice("This call's accepted text is shown in the Lead response above."))]
    if response.repair_of_call_id is not None:
        items.append(Field("Repairs call", response.repair_of_call_id))
    if response.validation_details:
        items.append(Notice("\n".join(response.validation_details),
                            label="Call validation", role=SemanticRole.ERROR))
    items.append(Notice("Selectable literal input; no draft, verified evidence or write authority."))
    if usage is not None and not show_text:
        items.append(Record("Response metadata", content=format_metadata_text(response_footer(response.response_kind or "unavailable", usage))))
    return tuple(items)


def project_lead_error_result(
    error_message: str,
    *,
    advice: str = "Inspect /history and /exchanges before continuing.",
) -> Panel:
    """Project one visible error result when a lead turn fails before validation."""

    if type(error_message) is not str or not error_message.strip():
        raise ValueError("error_message must be nonempty text")
    items = (
        Field("Outcome", "failed"),
        _message("Lead", error_message.strip(), role=SemanticRole.ERROR),
        Field("Next action", advice),
    )
    return Panel("Lead", items, state=ViewState.ERROR)


def project_specialist_results(
    events: tuple[CollaborationEvent, ...],
    proposal: CollaborationProposal,
    *, show_details: bool = False,
) -> tuple[Panel, ...]:
    """Join durable dispatch, reply, and outcome truth for one execution."""

    validate_collaboration_event_order(events)
    durable_proposals = tuple(
        event.payload
        for event in events
        if type(event.payload) is CollaborationProposal
        and event.step_id == proposal.step_id
        and event.payload.proposal_id == proposal.proposal_id
        and event.payload.proposal_revision == proposal.proposal_revision
        and event.payload.proposal_digest == proposal.proposal_digest
    )
    if len(durable_proposals) != 1 or durable_proposals[0] != proposal:
        raise ValueError("specialist result proposal does not match durable authority")

    results = tuple(
        event
        for event in events
        if type(event.payload) is CollaborationExecutionResult
        and event.step_id == proposal.step_id
        and event.payload.proposal_id == proposal.proposal_id
        and event.payload.proposal_revision == proposal.proposal_revision
        and event.payload.proposal_digest == proposal.proposal_digest
    )
    if not results:
        return ()
    if len(results) != 1:
        raise ValueError("specialist result has ambiguous execution authority")
    result = results[0].payload
    assert isinstance(result, CollaborationExecutionResult)
    dispatch_events = tuple(
        event
        for event in events
        if type(event.payload) is CollaborationAssignmentDispatchPayload
        and event.step_id == proposal.step_id
        and event.payload.proposal_id == proposal.proposal_id
        and event.payload.proposal_revision == proposal.proposal_revision
        and event.payload.proposal_digest == proposal.proposal_digest
        and event.payload.execution_attempt_id == result.execution_attempt_id
    )
    expected_assignments = proposal.assignments
    if (
        len(dispatch_events) != len(expected_assignments)
        or tuple(event.payload.assignment for event in dispatch_events)
        != expected_assignments
    ):
        raise ValueError("specialist dispatches do not match the exact proposal")
    outcomes = result.assignment_outcomes
    if tuple(item.assignment_id for item in outcomes) != tuple(
        item.assignment_id for item in expected_assignments
    ):
        raise ValueError("specialist outcomes do not match proposal order")
    reply_events = {
        event.event_id: event
        for event in events
        if type(event.payload) is CollaborationSpecialistReplyPayload
        and event.step_id == proposal.step_id
        and event.payload.execution_attempt_id == result.execution_attempt_id
    }
    expected_reply_ids = {
        item.reply_event_id for item in outcomes if item.reply_event_id is not None
    }
    if set(reply_events) != expected_reply_ids:
        raise ValueError("specialist replies do not match execution outcomes")

    panels: list[Panel] = []
    for assignment, dispatch_event, outcome in zip(
        expected_assignments,
        dispatch_events,
        outcomes,
        strict=True,
    ):
        dispatch = dispatch_event.payload
        assert isinstance(dispatch, CollaborationAssignmentDispatchPayload)
        if (
            dispatch.assignment != assignment
            or dispatch.execution_attempt_id != result.execution_attempt_id
        ):
            raise ValueError("specialist dispatch identity is inconsistent")
        durable_assignment = dispatch.assignment
        reply_event = reply_events.get(outcome.reply_event_id or "")
        reply = None if reply_event is None else reply_event.payload
        if reply is not None and (
            not isinstance(reply, CollaborationSpecialistReplyPayload)
            or reply.proposal_id != proposal.proposal_id
            or reply.proposal_revision != proposal.proposal_revision
            or reply.proposal_digest != proposal.proposal_digest
            or reply.execution_attempt_id != result.execution_attempt_id
            or reply.assignment_id != durable_assignment.assignment_id
            or reply.dispatch_event_id != dispatch_event.event_id
            or reply.input_ids != durable_assignment.input_ids
            or reply.mode is not durable_assignment.mode
            or reply_event is None
            or reply_event.sender.agent_id != durable_assignment.specialist_id
        ):
            raise ValueError("specialist reply identity is inconsistent")

        result_items: list[Section | Field | Notice | Message | Record | ListView] = [
        *((Field("Round", str(durable_assignment.round)),) if durable_assignment.round is not None else ()),
            Field(
                "Mode",
                (
                    "legacy"
                    if durable_assignment.mode is None
                    else durable_assignment.mode.value
                ),
            ),
            _message("Request", durable_assignment.instruction),
            Field("Status", outcome.outcome.value),
            Field("Provider calls", str(outcome.submitted_physical_calls)),
        ]
        if reply is not None:
            assert isinstance(reply, CollaborationSpecialistReplyPayload)
            result_items.extend(
                (
                    Field("Assessment", reply.assessment.value),
                    _message(
                        "Specialist answer",
                        reply.message,
                        role=SemanticRole.AGENT,
                    ),
                    *(_reply_trace_items(reply.trace) if show_details else ()),
                )
            )
        else:
            result_items.append(
                Notice(
                    "No specialist answer was recorded for this terminal outcome.",
                    label="specialist result",
                    role=SemanticRole.WARNING,
                )
            )
        panels.append(
            Panel(
                durable_assignment.specialist_id,
                (_event_response_items(tuple(result_items), reply_event, events)
                 if reply_event is not None else tuple(result_items)),
                state=(
                    ViewState.COMPLETED
                    if reply is not None
                    else (
                        ViewState.CANCELLED
                        if outcome.outcome.value == "cancelled"
                        else ViewState.ERROR
                    )
                ),
            )
        )
    return tuple(panels)


def project_artifact_application_decision_result(
    result: ArtifactApplicationDecisionResult,
) -> Panel:
    """Project one exact artifact decision result and optional commit request."""

    if type(result) is not ArtifactApplicationDecisionResult:
        raise TypeError("result must be an ArtifactApplicationDecisionResult")
    items: list[Section | Field | Notice | Message | Record | ListView] = [
        _message("Lead", result.message),
        *_payload_items(result.outcome, {}, {}, {}),
    ]
    items.extend(_conditional_application_fields(result.request))
    if result.commit_request is not None:
        items.extend(_payload_items(result.commit_request, {}, {}, {}))
    return Panel("Artifact application", tuple(items), state=_event_state(result.outcome))


def project_story_commit_decision_result(
    result: StoryCommitDecisionResult,
) -> Panel:
    """Project one exact local commit decision result without repository I/O."""

    if type(result) is not StoryCommitDecisionResult:
        raise TypeError("result must be a StoryCommitDecisionResult")
    return Panel(
        "Local story commit",
        (
            _message("Lead", result.message),
            *_payload_items(result.outcome, {}, {}, {}),
        ),
        state=_event_state(result.outcome),
    )


def validate_collaboration_event_order(
    events: tuple[CollaborationEvent, ...],
) -> None:
    """Reject mixed, duplicate, or out-of-order durable projections."""

    if type(events) is not tuple or any(type(item) is not CollaborationEvent for item in events):
        raise TypeError("events must be a tuple of CollaborationEvent values")
    if not events:
        return
    scope = (events[0].session_id, events[0].conversation_id)
    previous = 0
    for event in events:
        if (event.session_id, event.conversation_id) != scope:
            raise ValueError("collaboration events must share one session and conversation")
        if event.sequence <= previous:
            raise ValueError("collaboration events must be in strict durable order")
        previous = event.sequence


def collaboration_view_context(
    events: tuple[CollaborationEvent, ...],
) -> tuple[
    dict[str, str],
    dict[str, tuple[str, ...]],
    dict[str, CollaborationProposal],
]:
    """Derive visible source and candidate-path context from the same history."""

    validate_collaboration_event_order(events)
    references: dict[str, str] = {}
    candidates: dict[str, tuple[str, ...]] = {}
    proposals: dict[str, CollaborationProposal] = {}
    for event in events:
        payload = event.payload
        if type(payload) is CollaborationProposal:
            existing_proposal = proposals.setdefault(payload.proposal_id, payload)
            if existing_proposal != payload:
                raise ValueError("collaboration proposal identity changed in history")
            for item in payload.basis.inputs:
                reference = _range_reference(
                    item.locator,
                    item.start_line,
                    item.end_line,
                )
                existing = references.setdefault(item.input_id, reference)
                if existing != reference:
                    raise ValueError("collaboration input identity changed in history")
        if type(payload) is ArtifactReviewCandidatePayload:
            candidates[payload.candidate.candidate_id] = _operation_path_tuple(
                payload.candidate.change_set.operations
            )
    return references, candidates, proposals


def _exploration_items(report: object) -> tuple[Section | Field | Notice | Message | Record | ListView, ...]:
    return (
        Notice("Ideas and top message are provisional. Adoption starts fresh author drafting; no execution or writing is authorized.", label="Exploration (provisional)", role=SemanticRole.INFO),
        *(Section(f"Provisional idea {index + 1}", (Field("Kind", idea.kind.value), _message("Provisional material", idea.material_text), Field("Idea identity", idea.idea_id), Field("Material SHA-256", idea.material_digest))) for index, idea in enumerate(report.ideas)),
        *(Section("Grounded artifact READ observation", (_message("Observation", observation.text), *(Record("Qualified READ", fields=(Field("Evidence", receipt.evidence_id), Field("Source", receipt.source_id), Field("Locator", receipt.locator), Field("Revision", receipt.revision), Field("Source digest", receipt.source_digest), Field("Boundary digest", receipt.boundary_digest), Field("Range", "whole input" if receipt.start_line is None else f"{receipt.start_line}-{receipt.end_line}"))) for receipt in observation.receipts))) for observation in report.grounded_observations),
    )


def _payload_items(
    payload: object,
    input_references: Mapping[str, str],
    candidate_paths: Mapping[str, tuple[str, ...]],
    proposals: Mapping[str, CollaborationProposal],
    *,
    session_id: str | None = None,
) -> tuple[Section | Field | Notice | Message | Record | ListView, ...]:
    if type(payload) is CollaborationLeadPublicResponsePayload:
        return _public_response_items(payload.response)
    if type(payload) is CollaborationLeadDiscussionPayload:
        report = payload.report
        return (Field("Discussion", report.response_kind),
                _message("Lead discussion", report.response_text),
                Notice("Provisional discussion input; no authoring or artifact authority."))
    if type(payload) is CollaborationLeadTaskDecisionPayload:
        decision = payload.decision
        items = [Field("User task action", decision.action.value)]
        if decision.task_ref is not None:
            ref = decision.task_ref
            items.append(Field("Writing task", f"{ref.task_id} @ {ref.task_revision}"))
        if decision.text is not None:
            items.append(_message("User request", decision.text, role=SemanticRole.DEFAULT))
        return tuple(items)
    if type(payload) is CollaborationLeadTaskTransitionPayload:
        receipt = payload.receipt
        items = [Field("Recorded task action", receipt.action.value)]
        if receipt.target_task_id is not None:
            items.append(Field("Fresh proposal task",
                               f"{receipt.target_task_id} @ {receipt.target_task_revision}"))
        items.append(Notice("Task control alone does not confirm or execute a proposal."))
        return tuple(items)
    if type(payload) is CollaborationLeadMaterialCapturePayload:
        capture = payload.capture
        source = capture.source
        return (Field("Selected whole input", source.kind.value),
                Field("Source session", source.session_id),
                Field("Source conversation", source.conversation_id),
                Field("Source event", source.event_id),
                Field("Material SHA256", source.material_digest),
                _message("Selected material", capture.selected_text),
                Notice("Literal input only; current owner drafting and review require fresh confirmation."))
    if type(payload) is CollaborationPremiseDecisionPayload:
        choice = payload.selection
        return (Field("USER premise decision", choice.action.value), Field("Request", choice.request_id),
            Field("Source report", choice.report_event_id), Field("Report digest", choice.report_digest),
            Field("Question", choice.question_id), Field("Choice authority", "none" if choice.choice_policy is None else choice.choice_policy.value),
            Field("Whole option", choice.option_id or "none"), Field("Material SHA-256", choice.material_digest or "none"),
            Field("Allowed whole options", "\n".join(f"{item.option_id}: {item.material_digest}" for item in choice.allowed_choices) or "none"),
            Field("Target paths", "\n".join(choice.target_paths) or "targetless authoring"),
            Notice("This USER choice is separate from proposal Confirm, candidate review, Apply and Commit.", label="authority"))
    if type(payload) is CollaborationPremiseSelectionPayload:
        capture = payload.capture
        return (Field("Whole premise option", capture.option_id), Field("Material SHA-256", capture.material_digest),
            Field("Capture digest", capture.capture_digest), _message("Exact USER-selected premise", capture.selected_text),
            Field("Fresh task", f"{capture.authoring_task_id}@{capture.authoring_task_revision}"),
            Field("Dependency slot", capture.slot_id), Field("Affected domains", _values(capture.dependent_domains)),
            Field("Original analysis calls", str(capture.cost_link.analysis.physical_calls_spent)),
            Notice("A fresh proposal and Confirm remain required; no old drafting proof or budget is reused.", label="authority"))
    if type(payload) is CollaborationPremiseFreshWorkAdmissionPayload:
        admission = payload.admission
        return (Field("Recorded legacy front cap", str(admission.front_physical_call_limit)),
            Field("Exact USER origin", admission.source_user_event_id), Field("Invocation", admission.provider_invocation_id),
            Field("Prior admission cost head", "none" if admission.prior_admission_ref is None else admission.prior_admission_ref.event_id),
            Field("Prior analysis cost head", "none" if admission.prior_analysis_report_ref is None else admission.prior_analysis_report_ref.report_event_id),
            Notice("This receipt records call attribution. Original, READ, recovery and correction submissions share the cap for legacy executions.", label="costs"))
    if type(payload) is CollaborationLeadExplorationRequestPayload:
        return (Field("Interaction mode", "exploration"), Notice("Explicit user-selected one-turn exploration.", label="Exploration (provisional)"))
    if type(payload) is CollaborationLeadExplorationResultPayload:
        return (_message("Provisional Lead message", payload.report.message), *_exploration_items(payload.report))
    if type(payload) is CollaborationExplorationAdoptionPayload:
        capture = payload.capture
        return (Field("Selected whole idea", capture.selection.idea_id), Field("Source conversation", capture.selection.source_conversation_id), Field("Source report", capture.selection.result_event_id), Field("Material SHA-256", capture.selection.material_digest), _message("Selected provisional material", capture.selected_text), Field("Target paths", "\n".join(capture.selection.target_paths)), Field("Fresh task", f"{capture.fresh_task_id}@1"), Notice("Input to fresh owner drafting; Confirm, full candidate review, Apply and Commit remain separate.", label="Adoption"))
    if type(payload) in {ArtifactObjectivePayload, ArtifactObjectivePayloadV2}:
        return (
            _message("Artifact objective", payload.facts.request),
            Field("Action", payload.action.value),
            Field("Target paths", _joined(payload.facts.target_paths)),
            Field("Next step", payload.next_step.value if payload.next_step else "none"),
            Field("Objective", payload.facts.objective_id),
            Field("Owner conversation", payload.facts.origin_conversation_id),
            Field("Draft sources", _joined(tuple(item.event_id for item in payload.draft_sources))),
            Notice(
                "Review, Apply, and Commit have separate decisions. "
                "Only a successful Apply result completes this authoring task.",
                label="objective state",
            ),
        )
    if type(payload) is LeadRecommendationRequestPayload:
        return (
            *_document_node_items(payload.document_node, preparation=True),
            *_authoring_scope_items(payload.authoring_scope),
            *_shared_premise_items(payload, session_id=session_id),
            Field("Preparation", payload.kind.value),
            _message("Purpose", payload.purpose), _message("Instruction", payload.instruction),
            _message("Expected result", payload.expected_result),
            Field("Sources", _joined(tuple(item.locator for item in payload.basis.inputs))),
            Field("Targets", _joined(payload.target_paths)),
            Field("Specialists", _joined(payload.specialist_ids)),
            Field("Cost", f"At most {payload.max_preparation_physical_calls} provider calls; "
                          f"{payload.physical_calls_spent} already spent in this source lineage."),
            Notice(payload.user_impact, label="impact"),
        )
    if type(payload) is LeadRecommendationDecisionPayload:
        return (Field("Recommendation decision", payload.decision.kind.value),
                *((_message("Revision", payload.decision.revision_request),)
                  if payload.decision.revision_request is not None else ()))
    if type(payload) is LeadRecommendationStartedPayload:
        return (Field("Preparation", "running"), Field("Attempt", payload.execution_attempt_id))
    if type(payload) is LeadRecommendationResultPayload:
        return (Field("Preparation", payload.state.value), _message("Result", payload.message))
    if type(payload) is CollaborationMessagePayload:
        if payload.validation_details:
            return (
                *((_message("Message", payload.content),)
                  if (len(payload.validation_details) != 1
                      or payload.content != payload.validation_details[0]) else ()),
                *(
                    Notice(line, label="validation", role=SemanticRole.ERROR)
                    for detail in payload.validation_details
                    for line in detail.split("\n")
                ),
                *_reply_trace_items(payload.trace),
            )
        return (
            _message("Message", payload.content),
            *_reply_trace_items(payload.trace),
        )
    if type(payload) is CollaborationLeadJudgmentPayload:
        return (
            *(() if payload.preliminary_review is None else _preliminary_review_items(payload.preliminary_review)),
            *((Section("Captured whole-book judgment", project_core_document_readiness(
                project_readiness(payload.core_document_readiness, payload.core_document_readiness.sources)).items),)
              if payload.core_document_readiness is not None else ()),
            *_authoring_scope_items(payload.authoring_scope),
            Field("Outcome", payload.kind.value),
            _message("Lead", payload.message, role=SemanticRole.AGENT),
            *_evidence_items(payload.evidence),
            *_reply_trace_items(payload.trace),
        )
    if type(payload) is CollaborationProposal:
        return _proposal_items(payload, session_id=session_id)
    if type(payload) is CollaborationAssignmentDispatchPayload:
        return (
            *_proposal_identity(payload),
            Field("Attempt", payload.execution_attempt_id),
            Section("Assignment", _assignment_items(payload.assignment)),
        )
    if type(payload) is CollaborationSpecialistReplyPayload:
        items: list[Field | Notice | Message] = [
            *_proposal_identity(payload),
            Field("Attempt", payload.execution_attempt_id),
            Field("Assignment", payload.assignment_id),
            Field("Assessment", payload.assessment.value),
            Field("Mode", "legacy" if payload.mode is None else payload.mode.value),
            Field("Inputs read", _joined(payload.input_ids)),
            _message("Specialist reply", payload.message, role=SemanticRole.AGENT),
            *_reply_trace_items(payload.trace),
        ]
        if payload.assessment.value == "conflict":
            items.extend(
                (
                    Field(
                        "Affected sources",
                        _joined(
                            tuple(
                                input_references.get(item, item)
                                for item in payload.input_ids
                            )
                        ),
                    ),
                    Notice(
                        "The Lead must preserve this conflict, synthesize it, and propose the next exact action.",
                        label="next action",
                        role=SemanticRole.WARNING,
                    ),
                )
            )
        if payload.premise_analysis is not None:
            items.extend((Notice("Candidate-free provisional analysis; not a draft or approval.", label="authority"),
                ListView("Analyst alternatives", tuple(Record(item.alternative_key,
                    fields=(Field("Rationale", item.rationale), Field("Tradeoffs", "\n".join(item.tradeoffs)),
                            Field("Basis inputs", _joined(item.basis_input_ids))), content=item.premise_text)
                    for item in payload.premise_analysis.alternatives))))
        if payload.premise_conflicts:
            items.extend(Notice(f"{item.slot_id} / {item.capture_digest}: {item.reason}",
                label="Premise conflict — drafting proof held", role=SemanticRole.WARNING) for item in payload.premise_conflicts)
        return tuple(items)
    if type(payload) is CollaborationLeadSynthesisPayload:
        return (
            *(() if payload.premise_report is None else _premise_report_items(payload.premise_report)),
            *_authoring_scope_items(payload.authoring_scope),
            *_proposal_identity(payload),
            Field("Attempt", payload.execution_attempt_id),
            Field("Replies", _joined(payload.reply_event_ids)),
            Field("Unresolved inputs", _joined(payload.unresolved_input_ids)),
            _message("Lead synthesis", payload.message, role=SemanticRole.AGENT),
            *_evidence_items(payload.evidence),
            *_reply_trace_items(payload.trace),
        )
    if type(payload) is CollaborationStepStatePayload:
        fields: list[Field | Notice] = [
            Field("State", payload.state.value),
            *_proposal_identity(payload),
        ]
        if payload.confirmation_request_id is not None:
            fields.append(Field("Confirmation request", payload.confirmation_request_id))
        if payload.execution_attempt_id is not None:
            fields.append(Field("Attempt", payload.execution_attempt_id))
        if payload.execution_result_event_id is not None:
            fields.append(Field("Result event", payload.execution_result_event_id))
        proposal = proposals.get(payload.proposal_id)
        if payload.state in {
            CollaborationStepState.AWAITING_CONFIRMATION,
            CollaborationStepState.RECONFIRMATION_REQUIRED,
        } and proposal is not None:
            fields.append(_confirmation_summary(proposal, session_id=session_id))
        fields.append(Notice(_STATE_GUIDANCE[payload.state], label="next action"))
        return tuple(fields)
    if type(payload) is CollaborationConfirmationPayload:
        return (
            Field("Confirmation request", payload.confirmation_request_id),
            Field("Request event", payload.confirmation_request_event_id),
            *_proposal_identity(payload),
            Field("Decision", payload.decision.value),
        )
    if type(payload) is CollaborationExecutionResult:
        outcomes = tuple(
            Record(
                item.assignment_id,
                fields=(
                    Field("Outcome", item.outcome.value),
                    Field("Provider calls", str(item.submitted_physical_calls)),
                    Field("Reply event", item.reply_event_id or "none"),
                ),
            )
            for item in payload.assignment_outcomes
        )
        return (
            *_proposal_identity(payload),
            Field("Attempt", payload.execution_attempt_id),
            Field("Overall outcome", payload.overall_outcome.value),
            ListView("Assignment outcomes", outcomes),
            Field("Synthesis outcome", payload.synthesis_outcome.value),
            Field("Synthesis provider calls", str(payload.synthesis_submitted_physical_calls)),
            Field("Visible exchanges", _joined(payload.visible_exchange_event_ids)),
        )
    if type(payload) is CollaborationInterruptionPayload:
        return (Field("Attempt", payload.execution_attempt_id), _message("Interruption", payload.content))
    if type(payload) is CollaborationTerminalOutcomePayload:
        return (
            Field("Attempt", payload.execution_attempt_id),
            Field("Scope", payload.scope.value),
            Field("Assignment", payload.assignment_id or "none"),
            Field("Outcome", payload.outcome.value),
            Field("Provider calls", str(payload.submitted_physical_calls)),
        )
    if type(payload) is CollaborationProviderCallPayload:
        return (
            Field("Invocation", payload.invocation_id),
            Field("Call", payload.call_id),
            Field("Ordinal", str(payload.ordinal)),
            Field("Role", payload.role),
            Field("Invocation kind", payload.invocation_kind.value),
            Field("Call kind", payload.call_kind.value),
            Field("State", payload.state.value),
            *(
                Notice(line, label="validation", role=SemanticRole.ERROR)
                for detail in payload.validation_details
                for line in detail.split("\n")
            ),
        )
    if type(payload) is CollaborationLeadOutcomeFailurePayload:
        return (
            Field("Failure", payload.code.value),
            Field("Invocation", payload.invocation_id),
            Field("Call", payload.call_id),
            Notice("Lead outcome is unavailable. Review evidence and retry safely.", label="next action", role=SemanticRole.ERROR),
        )
    if type(payload) is ArtifactReviewCandidatePayload:
        return (
            Field("Artifact state", "proposed"),
            Field("Candidate", payload.candidate.candidate_id),
            Field("Candidate revision", str(payload.candidate.candidate_revision)),
            Field("Candidate digest", payload.candidate.candidate_digest),
            Field("Mandatory specialists", _joined(payload.mandatory_specialist_ids)),
            Field("Disclosed specialists", _joined(payload.disclosed_specialist_ids)),
            _operation_list(payload.candidate.change_set.operations, "Proposed changes"),
        )
    if type(payload) is ArtifactReviewSynthesisPayload:
        items = [
            Field("Candidate", payload.candidate_id),
            Field("Decision", payload.decision.value),
            Field("Replies", _joined(payload.reply_event_ids)),
            Field("Unresolved inputs", _joined(payload.unresolved_input_ids)),
            _message("Review synthesis", payload.message, role=SemanticRole.AGENT),
            Field("Rationale", payload.rationale),
            Field("User impact", payload.user_impact),
            Field("Limitations", payload.limitations),
        ]
        if payload.decision.value != "propose":
            items.extend(
                (
                    Field(
                        "Affected paths",
                        _joined(candidate_paths.get(payload.candidate_id, ())),
                    ),
                    Notice(
                        "Continue with the Lead to revise or reject this exact candidate before application.",
                        label="next action",
                        role=SemanticRole.WARNING,
                    ),
                )
            )
        return tuple(items)
    if type(payload) is ArtifactReviewedProposal:
        return (
            Field("Artifact state", "reviewed"),
            Field("Reviewed proposal", payload.proposal_id),
            Field("Revision", str(payload.proposal_revision)),
            Field("Digest", payload.proposal_digest),
            Field("Reviewers", _joined(payload.disclosed_specialist_ids)),
            Field("Unresolved inputs", _joined(payload.unresolved_input_ids)),
            Field("Rationale", payload.rationale),
            Field("User impact", payload.user_impact),
            Field("Limitations", payload.limitations),
            Field("Artifact write occurred", _yes_no(payload.artifact_write_occurred)),
            Field("Apply authority granted", _yes_no(payload.apply_authority_granted)),
            Field("Git action occurred", _yes_no(payload.git_action_occurred)),
            _operation_list(payload.candidate.change_set.operations, "Reviewed changes"),
        )
    if type(payload) is ArtifactProposalStatePayload:
        return (
            Field("State", payload.state.value),
            Field("Candidate", payload.candidate_id),
            Field("Candidate revision", str(payload.candidate_revision)),
            Field("Reviewed proposal", payload.reviewed_proposal_id or "none"),
            Notice("Inspect this exact artifact state before the next confirmed action.", label="next action"),
        )
    if type(payload) is ArtifactReviewFailurePayload:
        return (
            Field("Failure", payload.code.value),
            Field("Candidate", payload.candidate_id or "unavailable"),
            Notice("No artifact application was authorized. Review and revise the proposal.", label="next action", role=SemanticRole.ERROR),
        )
    if type(payload) is ArtifactApplicationRequestPayload:
        return (
            Field("Confirmation request", payload.confirmation_request_id),
            Field("Reviewed proposal", payload.reviewed_proposal.proposal_id),
            Field("Reviewed proposal digest", payload.reviewed_proposal.proposal_digest),
            Field("Application request digest", payload.application_request_digest),
            Field("Affected paths", _operation_paths(payload.application_request.change_set.operations)),
            Field("Choices", _values(payload.choices)),
            Field("Side effects", _values(payload.side_effects)),
            Field("Prohibited", _values(payload.prohibited_side_effects)),
            *_conditional_application_fields(payload),
            Field("User impact", payload.reviewed_proposal.user_impact),
            _operation_list(payload.application_request.change_set.operations, "Changes awaiting application"),
            Notice("Confirming applies artifacts only; it does not stage or commit Git changes.", label="impact"),
        )
    if type(payload) is ArtifactApplicationDecisionPayload:
        return (
            Field("Confirmation request", payload.confirmation_request_id),
            Field("Reviewed proposal", payload.reviewed_proposal_id),
            Field("Candidate", payload.candidate_id),
            Field("Application", payload.application_id),
            Field("Decision", payload.decision.value),
            Field("Revision request", payload.revision_request or "none"),
        )
    if type(payload) is ArtifactApplicationResultPayload:
        return (
            Field(
                "Artifact state",
                "applied" if payload.outcome.value == "applied" else payload.outcome.value,
            ),
            Field("Application", payload.application_id),
            Field("Outcome", payload.outcome.value),
            Field("Next action", payload.next_action.value),
            Field("Affected paths", _joined(payload.result.affected_paths) if payload.result else "none"),
            Field("Git index", "not staged"),
            Notice("Artifact application is separate from Git staging and commit.", label="boundary"),
        )
    if type(payload) is SynchronizationPayload:
        if payload.read_evidence is not None:
            return (Field("Synchronization READ evidence", str(len(payload.read_evidence.receipts))),)
        assessment = payload.assessment
        if assessment is not None:
            return (
                Field("Synchronization", "projected" if assessment.basis.projected else "current evidence"),
                Field("Changed paths", _joined(assessment.census.changes)),
                *(Field("Blocker", reason) for reason in assessment.blockers),
            )
        return (
            Field("Obligation", payload.transition.obligation_id),
            Field("Version", str(payload.transition.version)),
            *(Field(state.condition.target_path, f"{state.status.value}: {state.reason}")
              for state in payload.transition.conditions),
        )
    if type(payload) is StoryCommitRequestPayload:
        return (
            Field("Artifact state", "applied"),
            Field("Git index", "not staged; staging is inside the confirmed commit"),
            Field("Confirmation request", payload.confirmation_request_id),
            Field("Candidate", payload.candidate.candidate_id),
            Field("Branch", payload.candidate.branch),
            Field("Paths", _joined(tuple(item.path for item in payload.candidate.paths))),
            *((
                Field("Reviewed Applies", _joined(payload.candidate.application_ids)),
                Field("Prospective tree", payload.candidate.expected_tree),
            ) if payload.candidate.qualification_digest is not None else ()),
            *((
                Field("Paths left in worktree", _joined(tuple(item.path for item in payload.candidate.remaining_paths))),
            ) if payload.candidate.remaining_paths else ()),
            Field("Proposed message", payload.candidate.proposed_message),
            Field("User impact", _joined(payload.candidate.impact_boundary)),
            Field("Choices", _values(payload.choices)),
            Field("Side effects", _values(payload.side_effects)),
            Field("Prohibited", _values(payload.prohibited_side_effects)),
            Notice("This confirmation creates one local commit only; paired remote push requires another confirmation.", label="Git boundary"),
        )
    if type(payload) is StoryCommitDecisionPayload:
        return (
            Field("Confirmation request", payload.confirmation_request_id),
            Field("Candidate", payload.candidate_id),
            Field("Decision", payload.decision.value),
            Field("Revision request", payload.revision_request or "none"),
        )
    if type(payload) is StoryCommitResultPayload:
        result = payload.result
        return (
            Field(
                "Artifact state",
                "committed" if payload.outcome.value == "committed" else "applied",
            ),
            Field("Git index", "clean after commit" if payload.outcome.value == "committed" else "not staged"),
            Field("Candidate", payload.candidate_id),
            Field("Outcome", payload.outcome.value),
            Field("Next action", payload.next_action.value),
            Field("Branch", result.branch if result else "none"),
            Field("Local commit", result.commit_id if result and result.commit_id else "none"),
            Notice("No paired remote push is implied by this local commit result.", label="Git boundary"),
        )
    raise TypeError("unsupported collaboration payload")


def _authoring_scope_items(scope: AuthoringScope | None) -> tuple[Field | Notice, ...]:
    if scope is None:
        return ()
    return (
        Field("Activity", scope.activity.value),
        Field("Task", f"{scope.task_id} revision {scope.task_revision}"),
        Field("Targets", _joined(scope.target_paths)),
        Field("Domains", _joined(tuple(item.value for item in scope.domains))),
        *(
            (
                Field("Contributions", _joined(tuple(
                    f"{item.domain.value}: {item.role.value}"
                    for item in scope.contributions
                ))),
                Field("Dependency slots", _joined(tuple(
                    f"{item.slot_id}: {_joined(tuple(domain.value for domain in item.dependent_domains))}"
                    for item in scope.dependency_slots
                ))),
            )
            if scope.schema_version == 3 else ()
        ),
        Notice(scope.interpretation, label="interpretation"),
    )


def _shared_premise_items(
    payload: CollaborationProposal | LeadRecommendationRequestPayload,
    *,
    session_id: str | None = None,
) -> tuple[ListView, ...]:
    """Disclose captured choices and source facts without acquiring material."""
    scope = payload.authoring_scope
    if scope is None or scope.schema_version != 3 or payload.basis.schema_version != 2:
        return ()
    slots = {item.slot_id: item for item in scope.dependency_slots}
    return tuple(
        ListView(
            f"Shared premise · {premise.slot_id}",
            (
                Record(
                    premise.slot_id,
                    title="Selected premise",
                    fields=(
                        Field("Slot ID", premise.slot_id),
                        Field("Dependent domains", _joined(tuple(
                            item.value for item in slots[premise.slot_id].dependent_domains
                        ))),
                        *((Field("Presentation session", session_id),) if session_id is not None else ()),
                    ),
                    content=premise.selected_premise,
                ),
                *(
                    Record(
                        source.input_revision.input_id,
                        title="Captured source",
                        fields=(
                            Field("Input ID", source.input_revision.input_id),
                            Field("Kind", source.input_revision.kind.value),
                            Field("Source conversation", source.source_conversation_id or "not applicable"),
                            Field("Locator", source.input_revision.locator),
                            Field(
                                "Input range",
                                "whole input" if source.input_revision.start_line is None
                                else f"lines {source.input_revision.start_line}–{source.input_revision.end_line}",
                            ),
                            Field("State", source.input_revision.state.value),
                            Field("Revision digest", source.input_revision.revision_digest),
                        ),
                    )
                    for source in premise.sources
                ),
            ),
        )
        for premise in payload.basis.shared_premises
    )


def _proposal_items(
    payload: CollaborationProposal, *, session_id: str | None = None,
) -> tuple[Section | Field | Notice | ListView, ...]:
    assignments = tuple(
        Record(
            item.assignment_id,
            title=item.specialist_id,
            fields=(
                *((Field("Round", str(item.round)),) if item.round is not None else ()),
                Field("Mode", "legacy" if item.mode is None else item.mode.value),
                *( () if item.review_basis is None else (
                    Field("Review candidates", _joined(item.review_basis.candidate_input_ids)),
                    Field("Review criteria", item.review_basis.criteria),
                )),
                Field("Inputs", _joined(item.input_ids)),
                Field("Maximum provider calls", "Uncapped" if item.max_physical_calls is None else str(item.max_physical_calls)),
            ),
            content=item.instruction,
        )
        for item in payload.assignments
    )
    sources = tuple(
        Record(
            item.input_id,
            fields=(
                Field("Kind", item.kind.value),
                Field("Reference", _range_reference(item.locator, item.start_line, item.end_line)),
                Field("State", item.state.value),
                Field("Revision digest", item.revision_digest),
            ),
        )
        for item in payload.basis.inputs
    )
    budget = payload.budget
    return (
        *_document_node_items(payload.document_node),
        *(() if payload.stage_plan is None else _stage_plan_items(payload.stage_plan)),
        *(() if payload.premise_decision is None else (
            Notice("One terminal candidate-free premise analysis round; no drafting or automatic continuation.", label="Provisional premise analysis"),
            Field("Question identity", payload.premise_decision.question_id),
            Field("Dependency slot", payload.premise_decision.slot_id),
            Field("Affected domains", _values(payload.premise_decision.dependent_domains)),
            _message("Unresolved premise", payload.premise_decision.question),
        )),
        *_authoring_scope_items(payload.authoring_scope),
        *_shared_premise_items(payload, session_id=session_id),
        Field("Proposal", payload.proposal_id),
        Field("Revision", str(payload.proposal_revision)),
        Field("Digest", payload.proposal_digest),
        Field("Purpose", payload.purpose),
        Field("User impact", payload.user_impact),
        Field("Side effects", _values(payload.side_effects)),
        ListView("Assignments", assignments),
        ListView("Required sources", sources),
        Section(
                "Cost and review" if budget.physical_call_limit is None else "Bounded cost",
            (
                    *((Field("Round", f"{budget.rounds_spent + 1}/{budget.round_limit}"),) if budget.rounds_added else ()),
                Field("Calls already spent", str(budget.physical_calls_spent)),
                Field("Maximum additional calls", "Uncapped" if budget.max_additional_physical_calls is None else str(budget.max_additional_physical_calls)),
                Field("Physical call limit", "Uncapped" if budget.physical_call_limit is None else str(budget.physical_call_limit)),
            ),
        ),
        Notice("Choose the exact Confirm, Reject, or Revise control. Free-form text does not authorize work.", label="confirmation"),
    )


def _assignment_items(assignment: CollaborationAssignment) -> tuple[Field | Notice, ...]:
    return (
        Field("Assignment", assignment.assignment_id),
        Field("Specialist", assignment.specialist_id),
        Field("Mode", "legacy" if assignment.mode is None else assignment.mode.value),
        *( () if assignment.review_basis is None else (
            Field("Review candidates", _joined(assignment.review_basis.candidate_input_ids)),
            Field("Review criteria", assignment.review_basis.criteria),
        )),
        *((Field("Round", str(assignment.round)),) if assignment.round is not None else ()),
        Field("Inputs", _joined(assignment.input_ids)),
        Field("Maximum provider calls", "Uncapped" if assignment.max_physical_calls is None else str(assignment.max_physical_calls)),
        Notice(assignment.instruction, label="instruction"),
    )


def _confirmation_summary(
    proposal: CollaborationProposal, *, session_id: str | None = None,
) -> Section:
    budget = proposal.budget
    return Section(
        "Confirmation summary",
        (
            *(
                _authoring_scope_items(proposal.authoring_scope)
                if proposal.authoring_scope is not None
                and proposal.authoring_scope.schema_version == 3 else ()
            ),
            *_shared_premise_items(proposal, session_id=session_id),
            Field(
                "Affected agents",
                _joined(tuple(item.specialist_id for item in proposal.assignments)),
            ),
            Field(
                "Affected sources",
                _joined(
                    tuple(
                        _range_reference(item.locator, item.start_line, item.end_line)
                        for item in proposal.basis.inputs
                    )
                ),
            ),
            *((Field("Bounded round", f"{budget.rounds_spent + 1}/{budget.round_limit}"),) if budget.rounds_added else ()),
            Field(
                "Bounded provider calls",
                "Uncapped" if budget.physical_call_limit is None
                else f"{budget.max_additional_physical_calls} additional; {budget.physical_call_limit} total limit",
            ),
            Field("Side effects", _values(proposal.side_effects)),
            Field("User impact", proposal.user_impact),
        ),
    )


def _operation_list(operations: Iterable[object], title: str) -> ListView:
    records = tuple(_operation_record(operation) for operation in operations)
    return ListView(title, records)


def _operation_record(operation: object) -> Record:
    if type(operation) is ArtifactCreateOperation:
        return Record(operation.path, fields=(Field("Operation", "create"), Field("Projected digest", operation.projected_digest), Field("New UTF-8 bytes", str(len(operation.content)))))
    if type(operation) is ArtifactPatchOperation:
        changed = sum(len(item.old_text) + len(item.new_text) for item in operation.hunks)
        return Record(operation.path, fields=(Field("Operation", "patch"), Field("Base digest", operation.base_digest), Field("Projected digest", operation.projected_digest), Field("Hunks", str(len(operation.hunks))), Field("Bounded changed bytes", str(changed))))
    if type(operation) is ArtifactReplaceOperation:
        return Record(operation.path, fields=(Field("Operation", "replace"), Field("Base digest", operation.base_digest), Field("Projected digest", operation.projected_digest), Field("New UTF-8 bytes", str(len(operation.content)))))
    if type(operation) is ArtifactRenameOperation:
        return Record(operation.source_path, fields=(Field("Operation", "rename"), Field("Destination", operation.destination_path), Field("Digest", operation.base_digest)))
    if type(operation) is ArtifactDeleteOperation:
        return Record(operation.path, fields=(Field("Operation", "delete"), Field("Base digest", operation.base_digest)))
    raise TypeError("unsupported artifact change operation")


def _operation_paths(operations: Iterable[object]) -> str:
    return _joined(_operation_path_tuple(operations))


def _operation_path_tuple(operations: Iterable[object]) -> tuple[str, ...]:
    paths: list[str] = []
    for operation in operations:
        if type(operation) is ArtifactRenameOperation:
            paths.extend((operation.source_path, operation.destination_path))
        else:
            path = getattr(operation, "path", None)
            if type(path) is not str:
                raise TypeError("unsupported artifact change operation")
            paths.append(path)
    return tuple(paths)


def _proposal_identity(payload: object) -> tuple[Field, Field, Field]:
    return (
        Field("Proposal", getattr(payload, "proposal_id")),
        Field("Proposal revision", str(getattr(payload, "proposal_revision"))),
        Field("Proposal digest", getattr(payload, "proposal_digest")),
    )


def _evidence_items(evidence: CollaborationLeadEvidence) -> tuple[Field, ...]:
    return (
        Field("Evidence scope", evidence.scope.value),
        Field("Evidence status", evidence.status.value),
        Field("Evidence receipts", str(len(evidence.receipts))),
    )


def _event_state(payload: object) -> ViewState:
    if type(payload) in {ArtifactObjectivePayload, ArtifactObjectivePayloadV2} and payload.action is LeadObjectiveAction.CANCEL:
        return ViewState.CANCELLED
    if isinstance(payload, (CollaborationLeadOutcomeFailurePayload, ArtifactReviewFailurePayload)):
        return ViewState.ERROR
    state = getattr(payload, "state", None)
    if state in {CollaborationStepState.FAILED, CollaborationStepState.OUTCOME_UNKNOWN, CollaborationStepState.RECOVERY_REQUIRED}:
        return ViewState.ERROR
    if getattr(payload, "next_action", None) is CollaborationNextAction.RETRY_LEAD_TURN:
        return ViewState.ERROR
    if state is CollaborationStepState.INTERRUPTED or isinstance(payload, CollaborationInterruptionPayload):
        return ViewState.CANCELLED
    if state in {CollaborationStepState.COMPLETED, CollaborationStepState.CONFIRMED}:
        return ViewState.COMPLETED
    return ViewState.OPEN


def _response_items(items: tuple, content: str, footer: str | None, accent: SpeakerAccent) -> tuple:
    projected = []
    for item in items:
        if type(item) is Message:
            item = replace(item, accent=accent,
                           metadata=footer if footer is not None and item.content == content and item.metadata is None else item.metadata)
        elif type(item) is Section:
            item = replace(item, items=_response_items(item.items, content, footer, accent))
        projected.append(item)
    return tuple(projected)


def _speaker_accent(role: str | None) -> SpeakerAccent:
    return {LEAD_ORCHESTRATOR: SpeakerAccent.CYAN, PLOT_ARCHITECT: SpeakerAccent.YELLOW,
            CHARACTER_CUSTODIAN: SpeakerAccent.GREEN, EXECUTION_SPECIALIST: SpeakerAccent.BLUE}.get(
                role, SpeakerAccent.MAGENTA if role is None else SpeakerAccent.CYAN)


def _finalized_synthesis_source(
    notice: CollaborationEvent, events: tuple[CollaborationEvent, ...],
) -> CollaborationEvent | None:
    """Bind a host finalization notice to its exact immutable synthesis source."""
    payload = notice.payload
    if (type(payload) is not CollaborationMessagePayload
            or payload.provider_invocation_id is None
            or notice.sender.agent_id != LEAD_ORCHESTRATOR
            or notice.recipient.kind.value != "user"):
        return None
    events = tuple(event for event in events if event.sequence <= notice.sequence)
    notices = tuple(event for event in events
                    if type(event.payload) is CollaborationMessagePayload
                    and event.payload.provider_invocation_id == payload.provider_invocation_id
                    and event.sender.agent_id == LEAD_ORCHESTRATOR
                    and (event.session_id, event.conversation_id, event.turn_id, event.step_id)
                    == (notice.session_id, notice.conversation_id, notice.turn_id, notice.step_id))
    if len(notices) != 1 or notices[0] != notice:
        return None
    sources = tuple(event for event in events
                    if type(event.payload) is CollaborationLeadSynthesisPayload
                    and event.payload.provider_invocation_id == payload.provider_invocation_id)
    if len(sources) != 1:
        return None
    source = sources[0]
    if (source.sender.agent_id != LEAD_ORCHESTRATOR
            or source.recipient.kind.value != "user"
            or source.turn_id == notice.turn_id
            or (source.session_id, source.conversation_id, source.step_id)
            != (notice.session_id, notice.conversation_id, notice.step_id)):
        return None
    executions = tuple(event for event in events
                       if type(event.payload) is CollaborationExecutionResult
                       and event.payload.synthesis_result_event_id == source.event_id)
    if len(executions) != 1:
        return None
    execution = executions[0]
    synthesis = source.payload
    result = execution.payload
    if (type(synthesis) is not CollaborationLeadSynthesisPayload
            or type(result) is not CollaborationExecutionResult
            or (execution.session_id, execution.conversation_id, execution.turn_id,
                execution.step_id)
            != (source.session_id, source.conversation_id, source.turn_id, source.step_id)
            or (result.proposal_id, result.proposal_revision, result.proposal_digest,
                result.execution_attempt_id)
            != (synthesis.proposal_id, synthesis.proposal_revision, synthesis.proposal_digest,
                synthesis.execution_attempt_id)
            or not source.sequence < execution.sequence < notice.sequence):
        return None
    return source


def _live_usage(result: LeadTurnResult, events: tuple[CollaborationEvent, ...]) -> ResponseUsage:
    source = _live_response_source(result, events)
    if source is not None:
        kind = (CollaborationInvocationKind.LEAD_DISCUSSION
            if type(source.payload) is CollaborationLeadDiscussionPayload
            else CollaborationInvocationKind.LEAD_EXPLORATION
            if type(source.payload) is CollaborationLeadExplorationResultPayload
            else CollaborationInvocationKind.LEAD_SYNTHESIS)
        kinds = (frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_DISCUSSION})
            if type(source.payload) is CollaborationMessagePayload else frozenset({kind}))
        return response_usage(tuple(event for event in events if event.sequence <= source.sequence),
            session_id=source.session_id, conversation_id=source.conversation_id,
            turn_id=source.turn_id, step_id=source.step_id,
            invocation_id=result.provider_invocation_id, role=LEAD_ORCHESTRATOR,
            invocation_kinds=kinds)
    if result.kind.value == "discussion":
        kinds = frozenset({CollaborationInvocationKind.LEAD_DISCUSSION})
    elif result.kind.value == "exploration":
        kinds = frozenset({CollaborationInvocationKind.LEAD_EXPLORATION})
    elif result.trace is not None and result.trace.origin.value == "runtime_fallback":
        kinds = frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_SYNTHESIS,
                           CollaborationInvocationKind.LEAD_EXPLORATION, CollaborationInvocationKind.LEAD_DISCUSSION})
    else:
        kinds = frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_SYNTHESIS})
    notices = tuple(event for event in events
                    if type(event.payload) is CollaborationMessagePayload
                    and event.payload.provider_invocation_id == result.provider_invocation_id
                    and event.payload.content == result.message
                    and event.sender.agent_id == LEAD_ORCHESTRATOR
                    and (event.session_id, event.conversation_id, event.turn_id, event.step_id)
                    == (result.session_id, result.conversation_id, result.turn_id, result.step_id))
    if CollaborationInvocationKind.LEAD_SYNTHESIS in kinds and len(notices) == 1:
        source = _finalized_synthesis_source(notices[0], events)
        if source is not None:
            return response_usage(tuple(event for event in events if event.sequence <= source.sequence),
                session_id=source.session_id, conversation_id=source.conversation_id,
                turn_id=source.turn_id, step_id=source.step_id,
                invocation_id=result.provider_invocation_id, role=LEAD_ORCHESTRATOR,
                invocation_kinds=frozenset({CollaborationInvocationKind.LEAD_SYNTHESIS}))
    return response_usage(events, session_id=result.session_id, conversation_id=result.conversation_id,
                          turn_id=result.turn_id, step_id=result.step_id,
                          invocation_id=result.provider_invocation_id, role=LEAD_ORCHESTRATOR,
                          invocation_kinds=kinds)


def _public_usage(events: tuple[CollaborationEvent, ...], response: LeadPublicResponse) -> ResponseUsage:
    matches = tuple(event for event in events if type(event.payload) is CollaborationLeadPublicResponsePayload
                    and event.payload.response == response)
    if len(matches) != 1:
        return ResponseUsage(scope="physical_call", call_count=1)
    event = matches[0]
    events = tuple(fact for fact in events if fact.sequence <= event.sequence)
    return response_usage(events, session_id=event.session_id, conversation_id=event.conversation_id,
                          turn_id=event.turn_id, step_id=event.step_id,
                          invocation_id=response.invocation_id, role=LEAD_ORCHESTRATOR,
                          invocation_kinds=frozenset({CollaborationInvocationKind.LEAD,
                                                    CollaborationInvocationKind.LEAD_DISCUSSION}),
                          call_id=response.call_id)


def _event_response_items(items: tuple, event: CollaborationEvent, events: tuple[CollaborationEvent, ...]) -> tuple:
    events = tuple(fact for fact in events if fact.sequence <= event.sequence)
    payload = event.payload
    if _runtime_notice(event, events):
        body = payload.content if type(payload) is CollaborationMessagePayload else payload.message
        def runtime_items(values):
            projected = []
            for item in values:
                if type(item) is Message and item.content == body:
                    item = replace(item, sender="Runtime",
                        role=SemanticRole.ERROR if item.role is SemanticRole.ERROR else SemanticRole.INFO,
                        metadata=None)
                elif type(item) is Field and item.label == "Outcome":
                    item = replace(item, label="Workflow outcome")
                elif type(item) is Section:
                    item = replace(item, items=runtime_items(item.items))
                projected.append(item)
            return tuple(projected)
        projected = runtime_items(items)
        source = (_conversation_finalized_source(event, events, {fact.event_id: fact for fact in events})
            if type(payload) is CollaborationMessagePayload else None) or event
        invocation = source.payload.provider_invocation_id
        if invocation is not None:
            kinds = (frozenset({CollaborationInvocationKind.LEAD_SYNTHESIS})
                if type(source.payload) is CollaborationLeadSynthesisPayload else
                frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_DISCUSSION}))
            usage = response_usage(tuple(fact for fact in events if fact.sequence <= source.sequence),
                session_id=source.session_id, conversation_id=source.conversation_id,
                turn_id=source.turn_id, step_id=source.step_id,
                invocation_id=invocation, role=LEAD_ORCHESTRATOR, invocation_kinds=kinds)
            projected += (Record("Turn usage", content=format_metadata_text(turn_usage_summary(usage))),)
        return projected
    if type(payload) is CollaborationLeadJudgmentPayload:
        projected = _response_items(items, payload.message, _front_response_metadata(event, events), accent=SpeakerAccent.CYAN)
        if payload.provider_invocation_id is not None:
            usage = response_usage(events, session_id=event.session_id,
                conversation_id=event.conversation_id, turn_id=event.turn_id, step_id=event.step_id,
                invocation_id=payload.provider_invocation_id, role=LEAD_ORCHESTRATOR,
                invocation_kinds=frozenset({CollaborationInvocationKind.LEAD}))
            projected += (Record("Turn usage", content=format_metadata_text(turn_usage_summary(usage))),)
        return projected

    role = event.sender.agent_id
    accent = _speaker_accent(role)
    content = ""
    outcome = ""
    invocation_id = getattr(payload, "provider_invocation_id", None)
    kinds = frozenset({CollaborationInvocationKind.LEAD})
    call_id = None
    if type(payload) is CollaborationLeadJudgmentPayload:
        content, outcome, role = payload.message, payload.kind.value, LEAD_ORCHESTRATOR
    elif type(payload) is CollaborationSpecialistReplyPayload:
        content, outcome = payload.message, payload.assessment.value
        kinds = frozenset({CollaborationInvocationKind.SPECIALIST_ASSIGNMENT})
    elif type(payload) is CollaborationLeadSynthesisPayload:
        content, outcome, role = payload.message, "synthesis", LEAD_ORCHESTRATOR
        kinds = frozenset({CollaborationInvocationKind.LEAD_SYNTHESIS})
    elif type(payload) is ArtifactReviewSynthesisPayload:
        content, outcome, role = payload.message, payload.decision.value, LEAD_ORCHESTRATOR
        kinds = frozenset({CollaborationInvocationKind.LEAD_SYNTHESIS})
    elif type(payload) is CollaborationLeadDiscussionPayload:
        content, outcome, role = payload.report.response_text, payload.report.response_kind, LEAD_ORCHESTRATOR
        kinds = frozenset({CollaborationInvocationKind.LEAD_DISCUSSION})
    elif type(payload) is CollaborationLeadExplorationResultPayload:
        content, outcome, role = payload.report.message, "exploration", LEAD_ORCHESTRATOR
        kinds = frozenset({CollaborationInvocationKind.LEAD_EXPLORATION})
        matched = tuple(fact.payload.invocation_id for fact in events
                        if type(fact.payload) is CollaborationProviderCallPayload
                        and fact.payload.call_id == payload.report.provider_call_id
                        and (fact.session_id, fact.conversation_id, fact.turn_id, fact.step_id)
                        == (event.session_id, event.conversation_id, event.turn_id, event.step_id))
        invocation_id = next(iter(set(matched))) if len(set(matched)) == 1 else None
    elif type(payload) is CollaborationLeadPublicResponsePayload:
        response = payload.response
        content, outcome, role = response.response_text, response.response_kind or "unavailable", LEAD_ORCHESTRATOR
        invocation_id, call_id = response.invocation_id, response.call_id
        kinds = frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_DISCUSSION})
    elif type(payload) is CollaborationMessagePayload and (role == LEAD_ORCHESTRATOR or invocation_id is not None):
        content, outcome = payload.content, "response"
        role = payload.trace.role if payload.trace is not None else role or LEAD_ORCHESTRATOR
        kinds = frozenset({CollaborationInvocationKind.LEAD, CollaborationInvocationKind.LEAD_SYNTHESIS,
                           CollaborationInvocationKind.LEAD_EXPLORATION, CollaborationInvocationKind.LEAD_DISCUSSION})
    else:
        return _response_items(items, content, None, accent)
    usage_source = _finalized_synthesis_source(event, events)
    if usage_source is None:
        usage_source = event
    else:
        events = tuple(fact for fact in events if fact.sequence <= usage_source.sequence)
        kinds = frozenset({CollaborationInvocationKind.LEAD_SYNTHESIS})
    usage = response_usage(events, session_id=usage_source.session_id, conversation_id=usage_source.conversation_id,
                           turn_id=usage_source.turn_id, step_id=usage_source.step_id,
                           invocation_id=invocation_id, role=role or LEAD_ORCHESTRATOR,
                           invocation_kinds=kinds, call_id=call_id)
    return _response_items(items, content, response_footer(outcome, usage), _speaker_accent(role))


def _message(
    sender: str,
    content: str,
    *,
    role: SemanticRole = SemanticRole.DEFAULT,
    metadata: str | None = None,
    accent: SpeakerAccent = SpeakerAccent.CYAN,
) -> Message:
    return Message(
        sender,
        content,
        role=role,
        presentation=MessagePresentation.CHAT_BLOCK,
        metadata=metadata,
        accent=accent,
    )


def _reply_trace_items(trace: ReplyTrace | None) -> tuple[Section, ...]:
    if trace is None:
        return ()
    return (
        Section(
            "Reply construction",
            (
                Field("Role", trace.role),
                Field("Action", trace.action),
                Field("Context", _joined(trace.context_sources)),
                Field("Recovered fields", _joined(trace.recovered_fields)),
                Field("Origin", trace.origin.value),
            ),
        ),
    )


def _actor(kind: str, agent_id: str | None) -> str:
    return f"{kind}:{agent_id}" if agent_id is not None else kind


def _range_reference(locator: str, start: int | None, end: int | None) -> str:
    base = locator if locator.startswith("${") and locator.endswith("}") else f"${{{locator}}}"
    if start is None:
        return base
    suffix = f"#L{start}" if start == end else f"#L{start}-L{end}"
    return f"{base}{suffix}"


def _values(values: Iterable[StrEnum]) -> str:
    return _joined(tuple(value.value for value in values))


def _joined(values: tuple[str, ...]) -> str:
    return ", ".join(values) if values else "none"


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


__all__ = (
    "collaboration_view_context",
    "project_artifact_application_decision_result",
    "project_collaboration_event",
    "project_lead_error_result",
    "project_lead_turn_result",
    "project_specialist_results",
    "project_story_commit_decision_result",
    "validate_collaboration_event_order",
)


def _preliminary_review_items(record: LeadPreliminaryReview) -> tuple:
    return (Notice("Lead preliminary review: no final review, fulfillment, Apply or Commit authority."),
        Field("Review stage", record.stage), Field("Task", f"{record.task_id} @ {record.task_revision}"),
        ListView("Inspected / excluded targets", tuple(Record(item.input_id, fields=(
            Field("Target", item.target_id), Field("Revision", item.revision or "unavailable"),
            Field("Digest", item.content_digest or "not read"),
            Field("Availability", item.availability.value),
            Field("Source status", item.source_status or "not applicable"), Field("Coverage",
                "whole" if item.whole_source else "unread scope" if item.boundary_kind == "unread" else f"{item.boundary_kind}:{item.boundary_start}-{item.boundary_end}"),
            Field("Inspection", "inspected" if item.input_id in record.inspected_input_ids else "excluded")))
            for item in record.targets)),
        *((ListView("Preliminary findings", tuple(Record(str(index), fields=(
            Field("Sources", _joined(item.evidence_input_ids)),), content=item.message)
            for index, item in enumerate(record.findings, 1))),) if record.findings else ()),
        *((ListView("Conflicts requiring a decision", tuple(Record(str(index), fields=(
            Field("Sources", _joined(item.evidence_input_ids)),), content=item.message)
            for index, item in enumerate(record.conflicts, 1))),) if record.conflicts else ()),
        Field("Missing information", _joined(record.missing_information)),
        Field("Further review required", str(record.further_review_required)),
        Field("Next action", record.next_action.value))


def _stage_plan_items(plan: SpecialistStagePlan) -> tuple:
    return (Section("Disclosed specialist work", (
        Field("Stage", plan.stage.value), Field("Work", plan.work_kind.value),
        Field("Current task", f"{plan.task_id} @ {plan.task_revision}"),
        Field("Requested specialists", _joined(plan.specialist_ids)),
        Field("Focus domains", _joined(tuple(item.value for item in plan.focus_domains))),
        Field("Required conditions", _joined(plan.required_condition_ids)),
        Field("Agreed direction", plan.agreed_direction or "Undecided"),
        Field("Unresolved questions", _joined(plan.unresolved_questions)),
        Field("Expected result", plan.expected_result),
        ListView("Bundled questions and provenance", tuple(Record(item.question_id,
            fields=(Field("Current task", f"{item.task_id} @ {item.task_revision}"),
                    Field("Original sources", _joined(item.source_input_ids)),
                    Field("Required conditions", _joined(item.required_condition_ids))), content=item.question)
            for item in plan.questions)))),)


def _document_node_items(node, *, preparation=False) -> tuple:
    if node is None:
        return ()
    return (Section("Document node and proposed input scope", (
        Field("Plan", f"{node.plan_ref.plan_id} @ {node.plan_ref.plan_revision}"),
        Field("Node", node.node_id),
        Field("Task", f"{node.task_ref.task_id} @ {node.task_ref.task_revision}"),
        Field("Prior confirmed cursor", node.prior_confirmation_event_id or "No earlier confirmation"),
        Field("Inherited budget source", node.budget_origin_step_id),
        Notice("Confirm authorizes preparation only; the specialist proposal still needs its own Confirm."
               if preparation else "Confirm applies only to the disclosed node and input use; Apply and Commit remain separate."),
        *((ListView("Provisional predecessor candidates", tuple(Record(use.predecessor_node_id, fields=(
            Field("Candidate", f"{use.candidate.candidate_id} @ {use.candidate.candidate_revision}"),
            Field("Digest", use.candidate.candidate_digest), Field("Purpose", use.purpose),
            Field("Allowed target", _joined(tuple(item.path for item in use.permitted_scope.scope.targets)))))
            for use in node.candidate_uses)),) if node.candidate_uses else ()),
    )),)


def _document_plan_items(view: DocumentPlanView) -> tuple:
    plan = view.plan
    by_id = {node.node_id: node for node in plan.nodes}
    completed = tuple(dict.fromkeys((*view.completed_target_paths,
        *(by_id[row.node_id].target_path for row in view.nodes if row.state is DocumentNodeState.COMPLETE))))
    inactive_unfinished = tuple(path for path in plan.remaining_target_paths if path not in view.completed_target_paths)
    remaining = tuple(by_id[row.node_id].target_path for row in view.nodes if row.state is not DocumentNodeState.COMPLETE)
    next_row = next((row for row in view.nodes if row.state is DocumentNodeState.READY),
                    next((row for row in view.nodes if row.node_id == view.current_node_id
                          and row.state is not DocumentNodeState.COMPLETE),
                         next((row for row in view.nodes if row.state is not DocumentNodeState.COMPLETE), view.nodes[0])))
    node = by_id[next_row.node_id]
    required = tuple(dict.fromkeys(text for row in view.nodes for text in row.required_inputs))
    blockers = tuple(dict.fromkeys(text for row in view.nodes for text in row.blocking_conditions))
    synchronization = tuple(dict.fromkeys(
        state for row in view.nodes for state in row.synchronization_conditions
    ))
    return (Section("Document work plan", (
        Notice("Planning and provisional input are separate from final review, Apply and Commit authority."),
        Field("Original goal", view.goal_text or plan.goal_objective_id or plan.planning_goal.user_event_id),
        Field("Plan", f"{plan.ref.plan_id} @ {plan.ref.plan_revision}"),
        Field("Window status", "Proposed; exact Confirm required" if view.pending else "Current recorded window"),
        Field("Current node", "Ambiguous: independent confirmed heads" if view.cursor_ambiguous else view.current_node_id or "No node confirmed"),
        Field("Current confirmation", view.current_confirmation_event_id or "No current confirmed head"),
        Field("Completed documents", _joined(completed)),
        Field("Remaining documents", _joined((*remaining, *inactive_unfinished))),
        Field("Unplanned targets", _joined(inactive_unfinished)),
        Field("Target decision", "Exact manuscript target still required; original goal is incomplete."
              if plan.unresolved_target else "Exact active targets retained"),
        Field("Blocking conditions", _joined(blockers)),
        *(Field("Synchronization", f"{state.condition.target_path}: {state.status.value}. "
                f"{state.condition.domain.value}: {state.condition.action}. {state.condition.resolution}")
          for state in synchronization),
        Field("Next recommended work", f"{node.target_path}: {next_row.next_action.value}"),
        Field("Required input / decisions", _joined(required) if required else _joined(next_row.blocking_conditions)),
        Field("Responsible participants", _joined(tuple(f"{agent}: {mode.value}" for agent, mode in node.scope_rule.assignment_modes))),
        Field("Proposal / Apply / Commit", "A proposal needs its exact Confirm; completion needs matching evidence; Commit remains separate."),
        Field("Usage" if view.remaining_physical_calls is None else "Task budget", (
            f"{view.physical_calls_spent} calls; " if view.remaining_physical_calls is None
            else f"Current task budget unavailable; {view.physical_calls_spent} calls and {view.rounds_spent} rounds across distinct confirmed head budgets; "
            if view.cursor_ambiguous else f"{view.physical_calls_spent}/12 calls; {view.rounds_spent}/2 rounds; "
        ) + f"{view.cumulative_plan_physical_calls} cumulative plan calls"),
        ListView("Exact document nodes", tuple(Record(item.node_id, fields=(
            Field("Target", by_id[item.node_id].target_path), Field("State", item.state.value),
            Field("Current prerequisite revisions", _joined(tuple(
                f"{source.document_path} | {source.revision_digest} | READ {source.acquisition_identity}"
                for source in item.prerequisite_sources))),
            Field("Predecessors", _joined(by_id[item.node_id].predecessor_node_ids)),
            Field("Completion evidence", _joined(item.completion_event_ids)),
            Field("Provisional input confirmations", _joined(item.provisional_input_confirmation_event_ids))))
            for item in view.nodes)),
    )),)
