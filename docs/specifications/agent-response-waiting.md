# Agent response waiting design

## Scope and revision

Accepted scope is [#1370](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1370) and its [requirements snapshot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1370#issuecomment-7888889149). The [feature requirements](../requirements/agent-response-waiting.md) are the stable behavioral contract. Core delivery is [#1372](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1372), with GUI and Terminal delivery in [#1371](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1371). The starting source is fc58163c5d34a6f9f4673a7c6be60691c5bf3fc1.

## Technical design

The session owns active UI Advice requests. An ordinary request is keyed by the exact document path and specialist identity. A named conversation has its own conversation key. The submitted arguments and current execution settings are captured at admission. A different key may run independently. Each request owns the execution and warning-decision lifetime, reports its own elapsed time and observed activity, and can be inspected without changing the selected editor document.

Keep the existing synchronous command APIs for local actions and existing callers. A background request owns its worker-local artifact binding and its own command host while using the session's guarded History and conversation stores. A warning decision consumes the exact pending ID of the request and is scoped to that request. Session retirement, generation changes and cancellation revoke pending authority before resources are discarded. No background request may replace a document buffer as a result of an Advice response.

Outline Help shares the existing domain's draft and review versions. Evaluation acquires a mutation-excluding scope before its provider request and releases it when the request settles, even when evaluation fails. Host-level admission and pending states cover the brief interval before the provider worker enters the domain. Automatic evaluation, explicit reevaluation and guide requests including TODO-start evaluation use this scope. Existing exclusive writes continue to protect automatic outline modifications. The evaluation indicator and a write indicator distinguish their actual operations.

## Detailed specification

- SPEC-1 (FR-01, FR-02, FR-05, FR-06): request admission retains immutable submitted arguments. A duplicate active key is rejected. Other keys may proceed. A response belongs to its key and request identity for its whole lifetime.
- SPEC-2 (FR-04, FR-07, FR-09): request snapshots provide a state, elapsed time, observed reasoning/acceptance and terminal outcome or error. A warning is a separate decision state and never represents a completed specialist response. A provider acceptance marker must reflect the actual correlated request.
- SPEC-3 (FR-08, FR-10): a needed initial evaluation is started from the chosen outline source, with target mutations prohibited until its evaluation settles. A valid current evaluation avoids a redundant initial request. Failure and cancellation preserve the target draft and release the evaluation scope.
- SPEC-4 (NFR-01–04): called from both UI adaptations through their own renderers. Existing direct command and warning authority, stored document revisions, provider response contracts and History record custody apply.

## UI and interaction design

The GUI and Terminal use the existing Story v3-r18 references and the approved new states tracked in #1371. In the ordinary request flow, the composer has an anchored indeterminate progress indicator, task-specific label, elapsed time and reason for disabled submission. The transcript can be scrolled separately. Evaluation uses an overlay centered on the working-outline pane, signifying the protected evaluation target. The Plot composer conveys the reason for the temporary submission lock. Compact layouts, keyboard and pointer interaction, reduced motion and no-color terminal hosts are verified by the UI delivery.

## Decisions and history

The accepted requirements document fixes the user-visible behavior. The core/API and UI deliveries provide separately verified contracts and rendering. Their dispositions and evidence identify their candidate revisions on the owning issues.
