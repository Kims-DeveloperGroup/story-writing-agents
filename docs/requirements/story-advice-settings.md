# Story Advice response timeout requirements

Status: accepted for [#1356](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1356).

The existing Story Settings apply for a single Story process. A fixed 60-second
provider request limit can interrupt an Advice or overall-outline request that is
still generating a response.

## Functional requirements

- **FR-1** Settings display a global response timeout of 60 seconds on a fresh
  Story launch. The author can enter any positive whole number of seconds that
  the runtime can represent directly.
- **FR-2** Each subsequent provider-backed Advice or Plot overall-outline
  assistance request uses the last accepted timeout. This includes continuation
  requests and requests from existing, opened, or newly created writing sessions
  in the same Story process. In-flight requests retain their original limit and
  existing cancellation semantics.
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

1. A fresh launch shows 60 seconds. The author enters 180 and applies it. New
   Advice and Plot requests use 180 seconds, including continuations and requests
   from another session within that launch.
2. With 180 active, the author enters an invalid value or cancels editing.
   Settings and subsequent requests continue to use 180 seconds.
3. The model catalog is unavailable. The author can still update the timeout.
4. Quit and relaunch Story. Settings and new requests again use 60 seconds.

Accepted [planning snapshot](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1356#issuecomment-7868566513).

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
