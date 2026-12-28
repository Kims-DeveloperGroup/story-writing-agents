# AGY ACP review of saved manuscript lines

Version 0.1.6-ACP.1. [Accepted scope and user decision](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1226#issuecomment-8139143632).

## SPEC-ACP1 · First line-range review

An expert selected for Antigravity can review an inclusive range from a saved manuscript, from the ordinary review form or as the first turn of an empty named conversation. The request uses the selected provider, model and effort. Review starts from the existing warning and saved-revision checks. Complete-document review, prior-turn continuation, Ask and Plot are outside the ACP addition.

## SPEC-ACP2 · Authorization and isolation

Use the existing Google login through local `agy acp`, and verify the effective model and effort before sending the prompt. The process uses isolated invocation state. Tool authority is limited to the original authorized line range, the role's required saved sources and explicitly approved optional sources. The initial request includes source descriptors and zero manuscript body bytes. The command admits only authorized reads and uses operating-system protection against arbitrary reads, external writes, processes and cross-provider credentials. Account or isolation failure stops before a review can return source content. Preserve the active provider and existing saved preferences across errors.

## SPEC-ACP3 · Evidence in the current turn

Bind each approved read to a current fresh session, one prompt, one completed tool execution and its exact output. The host checks immutable bounds, source revision and result bytes. Each required source must be covered before the single final user-visible response starts. Only completed reads before that response may be cited. The current prompt must end successfully. Cancellation, timeouts, premature responses, missing or extra output bytes and foreign sessions never produce verified reads.

## SPEC-ACP4 · Advice and history

The ACP route uses the existing closed Story response contract for nonblank `response_text` up to 2,000 characters and model-selected `cited_read_ids`. Require at least one valid current-turn citation. Preserve exact role, scope, saved-revision and response validation. The ACP route qualifies same-turn reads using SPEC-ACP3 and records that provenance in the result and its History. A later lookup preserves the evidence and source version available at completion. The ACP route has no independent model-input witness or provider schema echo. Codex's existing validation and evidence criteria continue to apply to Codex.

## SPEC-ACP5 · Verification

Use deterministic affected and full GitHub Actions verification for the approved path, equality and denial checks, cancellation and compatibility. In the actual macOS Story candidate, exercise the normal first line-range review with Hydrogen / low and existing login. The synthetic Pilot 5–8 excerpt is 132 bytes with SHA-256 `aebd2664b69b8c880ec932ec93d2b1c7ecb6280c76da18b5dc42a2daa641f936`. Compare the recorded source and response and then reopen the existing History surface. Verify the allowed read and the unapproved read, write, process and credential boundaries with synthetic inputs. Record the selected model, effort, current candidate and exact outcomes without source bytes outside the synthetic fixture.
