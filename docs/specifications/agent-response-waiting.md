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

The GUI and Terminal use the Story v3 design references and the independently reviewed [WebKit waiting states](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1162-34323) and [Terminal waiting states](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1163-34568). In the ordinary request flow, the composer has an anchored indeterminate progress indicator, task-specific label, elapsed time and reason for disabled submission. The transcript can be scrolled separately. Evaluation uses an overlay centered on the working-outline pane, signifying the protected evaluation target. The Plot composer conveys the reason for the temporary submission lock. The UI supports compact layouts, keyboard and pointer interaction and no-color terminal hosts. WebKit displays a stationary indicator when reduced motion is enabled.

The [WebKit ordinary request](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1162-34517) and [Terminal ordinary request](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1163-34569) use a chronological transcript and fixed composer. The composer conveys the actual agent/job and elapsed time, and does not depend on the transcript scroll offset. Only the active request key disables its input. Use the existing themed 6px waiting track in graphical views, and a cell-bounded indeterminate indicator in the terminal.

The [automatic evaluation](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1162-34866) and [terminal evaluation](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1163-34875) distinguish the protected working outline pane. WebKit centers a 384×132px card within a 32% scrim, safely wraps at smaller widths and keeps other panes available. Terminal centers a card in the target pane, with a compact 33×5-cell reference at 38×12. The [compact Plot view](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1162-35130) retains waiting information when the target pane is hidden. The overlay and input lock cover actual target operations including keyboard shortcuts and selection. A standalone Plot edit proposal uses its [ordinary composer pending state](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1165-34640), preserving permitted outline editing.

The WebKit Outline Help Plot transcript uses the chronological turn collection for history hydration and request correlation, rendering turns in reverse order. Each turn retains the writer statement, Plot response and error order. A fresh opening or authored send starts at the top. On a new Plot response or error, align the start of that result with the guide viewport within its scrollable range. Consume that scroll target once it is visible, deferring while the guide pane is hidden. State-only, historical-page and repeated-result updates retain the current scroll offset within the scrollable range. The composer and other guidance controls retain their existing layout. See [#1387](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1387) and FR-02 / AC-16.

## Decisions and history

The accepted requirements document fixes the user-visible behavior. The core/API and UI deliveries provide separately verified contracts and rendering. Their dispositions and evidence identify their candidate revisions on the owning issues.
