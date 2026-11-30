"""Build deterministic collaboration editorial histories."""

from __future__ import annotations

from dataclasses import replace

from story_writing_agents import editorial_scope as scopes
from story_writing_agents import editorial_state as editorial
from story_writing_agents.conversations import CollaborationEventKind, events as events_owner
from story_writing_agents.conversations.session_context import project_editorial_state
from tests.collaboration_contract_fixture import (
    CONVERSATION_ID,
    LEAD,
    SESSION_ID,
    USER,
    make_batch,
    make_draft,
    store_batch,
)


EDITORIAL_TEXT = "선택한 방향\r\nProtect intentional ambiguity.\t "
EDITORIAL_REASON = "Explicit USER choice; keep the narrator's allegiance unresolved."


def editorial_request(request_id, *, kind=editorial.EditorialRecordKind.DIRECTION,
                      action=editorial.EditorialAction.DIRECTIVE, provenance_refs=()):
    draft = editorial.EditorialRecordDraft(
        kind, EDITORIAL_TEXT, EDITORIAL_REASON,
        alternatives=(editorial.EditorialAlternative('discarded', 'Resolve the allegiance now.', 'USER rejected this explanation.', editorial.EditorialApprovalState.REJECTED),), provenance_refs=provenance_refs)
    return editorial.EditorialRecordRequest(request_id, action, EDITORIAL_REASON, draft=draft)


def editorial_history(kind=editorial.EditorialRecordKind.DIRECTION, provenance_refs=()):
    record = editorial.build_editorial_revision(editorial_request("memory_fixture", kind=kind, provenance_refs=provenance_refs),
        session_id=SESSION_ID, conversation_id=CONVERSATION_ID, event_id="memory_record",
        record_id="editorial_direction", previous=None)
    draft = make_draft("memory_record", CollaborationEventKind.EDITORIAL_RECORD, USER, LEAD,
                      events_owner.CollaborationEditorialRecordPayload(record))
    return store_batch((), make_batch((), "memory_batch", draft))


def editorial_append(history, request):
    previous = history[-1].payload.record
    event_id = f"memory_revision_{len(history) + 1}"
    record = editorial.build_editorial_revision(request, session_id=SESSION_ID, conversation_id=CONVERSATION_ID, event_id=event_id, record_id=previous.record_id, previous=previous)
    draft = make_draft(event_id, CollaborationEventKind.EDITORIAL_RECORD, USER, LEAD,
                      events_owner.CollaborationEditorialRecordPayload(record))
    return store_batch(history, make_batch(history, event_id + "_batch", draft))


def scoped_editorial_history(history=(), *, relation_kind=editorial.EditorialRelationKind.REPLACE,
    relation_scope=None):
    outline = "core_documents/global_outline.md"
    declared = scopes.EditorialScope(scopes.EditorialScopeKind.KNOWN, targets=(scopes.EditorialScopeTarget(outline), scopes.EditorialScopeTarget('core_documents/character_sheets.md')))
    for index, scope in enumerate((declared, scopes.EditorialScope.whole(outline),
                                   scopes.EditorialScope.whole("core_documents/narrative_rules.md"))):
        draft = replace(editorial_request(f"scoped_fixture_{index}").draft, scope=scope)
        request = editorial.EditorialRecordRequest.directive(draft, transition_reason='Explicit USER direction.', request_id=f'scoped_request_{index}')
        refs = ()
        if index == 1:
            state = project_editorial_state(SESSION_ID, history)
            other = history[-1].payload.record.ref
            refs = state.context_refs((other,))
            relation = editorial.EditorialRelationDecision(other, relation_kind,
                           "Named USER relation.", scope=relation_scope)
            request = replace(request, relation_decisions=(relation,),
                              expected_editorial_context_digest=state.context_digest((other,)))
        event_id = f"scoped_event_{index}"
        record = editorial.build_editorial_revision(request, session_id=SESSION_ID, conversation_id=CONVERSATION_ID, event_id=event_id, record_id=f'scoped_record_{index}', previous=None, context_refs=refs)
        event = make_draft(event_id, CollaborationEventKind.EDITORIAL_RECORD, USER, LEAD,
                           events_owner.CollaborationEditorialRecordPayload(record))
        history = store_batch(history, make_batch(history, event_id + "_batch", event))
    return history
