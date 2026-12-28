# Story Advice response timeout requirements

Status: accepted for [#1356](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1356).

Story Settings retain confirmed execution preferences in the current workspace.
A default 60-second provider request limit can interrupt an Advice or overall-
outline request that is still generating a response.

## Functional requirements

- **FR-1** Settings display the last accepted workspace-wide response timeout, or 60
  seconds when the workspace has no stored timeout. The author can enter any
  positive whole number of seconds that the runtime can represent directly.
- **FR-2** Each subsequent provider-backed Advice or Plot overall-outline
  assistance request uses the last accepted timeout. This includes continuation
  requests and requests from existing, opened, or newly created writing sessions
  in the same workspace, including after Story restarts. In-flight requests
  retain their original limit and existing cancellation semantics.
- **FR-3** Empty, zero, negative, fractional, non-numeric, or unrepresentable
  input produces feedback and preserves the previous effective value. Cancelling
  editing likewise preserves it. The timeout is independent of provider catalog
  availability and per-agent provider, model, and reasoning settings.
- **FR-4** WebKit Settings present an accessible global numeric input with the
  seconds unit and current value in light and dark. Terminal Settings present a
  focusable row showing the current value and a direct numeric entry. Enter
  confirms and Escape cancels. All settings remain reachable at 100×30 and
  38×12 terminal sizes.

## Acceptance scenarios

1. A workspace without a stored limit shows 60 seconds. The author enters 180 and applies it. New
   Advice and Plot requests use 180 seconds, including continuations and requests
   from another session within that launch.
2. With 180 active, the author enters an invalid value or cancels editing.
   Settings and subsequent requests continue to use 180 seconds.
3. The model catalog is unavailable. The author can still update the timeout.
4. Quit and relaunch Story in the same workspace. Settings and new requests use
   the last accepted limit. Another workspace uses its own limit or 60 seconds.

Accepted [planning snapshot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1356#issuecomment-7868566513).

## Workspace-local agent settings persistence (#1362)

- **FR-5** Each workspace remembers the active provider for each agent and the last confirmed model and model-qualified reasoning selection for each provider separately. Restore them whenever that provider becomes active, including after switching away, opening another session, changing Story interfaces or restarting Story. Preserve prior v3 Codex choices. Keep the workspace-wide timeout independent. Other workspaces keep their own private choices outside manuscript changes and commits. Explicit launch overrides remain launch-local. Preserve a legacy v3 selection when its original provider ownership, value types, character safety and model-to-effort association are valid. Do not infer that an earlier catalog approved the selection.
- **FR-6** Use the applicable defaults for missing or malformed data only where affected. Never execute a value that fails stored-data validation. A previously confirmed choice remains stored and visible when discovery is pending, unavailable, or reports that the choice is no longer supported. Distinguish unknown availability from known unavailability. A hidden entry, incomplete listing, first page alone or insufficient catalog access does not establish that a saved choice is unsupported. With unknown availability, only use the exact saved choice when existing safety checks allow it. If execution is unavailable, explain how to correct or recheck it. Never silently substitute another provider, model, effort or default. Once support returns, the next request can use the same choice without re-entry or automatic resubmission. An explicit default clears the corresponding override. An explicit model change retains only a compatible effort. Invalid input, cancellation and failed persistence preserve the prior confirmed choices and show feedback. Timeout editing remains independent of catalog availability. An absent historical approval record or a missing catalog entry alone does not make a safe legacy value malformed. Preserve it across switches, saves and restarts. Apply the same availability and execution checks as for other restored values.
- **FR-7** New Advice and Plot requests, including continuations and requests from sessions opened after a change, use the current restored selections and timeout. Each launch-only model applies only to agents using that provider, with individual confirmed model selections retaining priority. In-flight requests retain their original admission-time values.

Acceptance follows [Writing provider parity](writing-provider-parity.md) FR-01–04 and AC-001–042, AC-267–276 and AC-290–293. Confirm a Codex model and effort, an AGY model and supported effort or default, and a 300-second timeout. Switch in both directions, reopen in the other interface and another session, and compare another workspace. Exercise temporary catalog failure, incomplete results, hidden entries, insufficient permissions, discontinued model and effort independently, restored availability, explicit correction and clearing, legacy and malformed data, canceled and failed saves, mixed launch options and an in-flight request. Verify previous choices remain available for the appropriate provider and that no unavailable choice is silently replaced.

Accepted [#1362 snapshot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1362#issuecomment-7882068288).

## Explicit response timeout outcome (#1365)

- **FR-8** A confirmed expiration of Story’s response deadline in Advice or
  Plot displays a specific timeout message with the original request limit in
  seconds, through the existing error surface in WebKit and Terminal. History
  identifies the timed-out request as such. External cancellation, provider
  failure, decoding, schema validation and unrelated cleanup errors remain
  distinguishable.
- **FR-9** Timeout preserves the existing manuscript/draft, last valid Plot
  evaluation and TODO decisions, context and existing retry actions. Writing
  restrictions are released as appropriate, late results cannot modify current
  work, and history recording warnings remain independent.

Acceptance: expire a request configured for 300 seconds in Advice and automatic
Plot reevaluation. Both error surfaces and the recorded outcome identify the
limit, and the author can continue or retry. Compare cancellation, other
provider errors, late results and history storage failure.

Accepted [#1365 snapshot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1365#issuecomment-7882068296).
