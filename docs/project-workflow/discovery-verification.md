# Planning discovery verification specification

| Item | Value |
|---|---|
| Version | v1.0 |
| Requirements | [Analyst FR-18–23 and AC-29–40](requirements-analyst.md), [history FR-13](requirements-discussion-history.md) |
| Scope | Development planning evidence, including reuse and approved exceptions |

## SPEC-1. Discovery participation

At each Planning entry and product scope change, root applies the [Requirement Gate](../../GITHUB_WORKFLOW.md#requirement-gate) and [routing policy](../../.agents/skills/subagent-routing/SKILL.md#requirements-discovery-handoff). Root records the document path, analyst decision, and decision authority with actual evidence in the existing Issue discovery record. Preserve the user decision owner when there is no explicit delegation. Record the one-time reconfirmation and any reply without making that reply a prerequisite for discovery. An analyst call, its initial list, or a complete-looking draft alone cannot establish agreement.

## SPEC-2. Discovery evidence

The analyst owns the integrated list. Root independently prepares its initial list before seeing the analyst's and verifies coverage after exchange. Use the existing [summary](../../.github/templates/requirements-discussion-summary.md) and [topic](../../.github/templates/requirements-discussion-topic.md) templates. Initial list references R-N and A-N connect to T-N rows of the unified list. Derived topics cite an existing parent using `derived:T-N` and give the rationale for a necessary omission or a limited improvement. For an improvement, record its direct benefit, smallest change and impact within the agreed scope. New in-scope topics first found during specification review use `review:N` (1–3) with zero discovery rounds. Stable topic IDs persist across suspension and resumption.

Each independently decidable topic captures its actual state, proposal and review, authority, outcome and impact. For a material challenge to root's request, root checks the example, differing outcomes, actual question and reply. Check the scope rationale for a derived proposal and the authorized decision before treating it as agreed. Use the existing topic record for these checks. The discovery count is 0–2 and is independent of the specification count (0–3). For an agreed new discovery decision use 1–2 discovery rounds. Previously agreed decisions, excluded or deferred topics may have zero when supported by the available evidence. Users decide residual disagreements after the applicable limit.

## SPEC-3. Completion and final agreement

A completed delegated discovery has DC-01–07 satisfied, every initial entry accounted for, and no unresolved topic. Root verifies the analyst's completion declaration before accepting specification drafting. Final agreement requires a verified same-version specification with RC-01–10 satisfied or justified N/A and 1–3 specification review rounds. Any in-scope new requirement discovered during final review remains in those rounds. User-selected substitution or skip records the actual actor and decision basis.

## SPEC-4. Records and recovery

Maintain existing local Markdown and GitHub summary/topic publication format, grouping related round history in the same topic. Use actual work messages or explicitly identified summaries. A local summary can refer to locally prepared topic records before publication. At completion or suspension, create the local records together and publish using the existing stable markers. On interruption retain earlier decisions and counts. On recording, checker or publication failure report the gap, recover missing evidence, and proceed when actual agreement and other readiness are verified. No extra remote validation check depends on those files or comments.

## SPEC-5. Advisory check

Run with the repository's existing Node environment at Planning readiness:

```sh
node .github/scripts/requirements-discovery-check.mjs ISSUE_FILE [SUMMARY_FILE]
```

ISSUE_FILE is the local Issue body. Its exact discovery disposition is `delegated`, `reused`, `skipped` or `root_fallback` with a rationale, collaboration state (NOT_APPLICABLE for reuse or skip) and evidence naming the actual basis. Delegated work also uses a local summary based on actual exchanged messages before or independently of posting comments. Check its structured metadata, both initial lists, integrated topic coverage, references, states, round counts and completion disposition. For reuse, skip or approved fallback, evidence is checked for presence; root verifies substantive applicability. No new provider response fields or persistent tracking file are required.

Exit 0 reports the checked record structure. Exit 1 lists missing/inconsistent evidence, including a still-open or suspended collaboration. Exit 2 identifies unavailable or unreadable input. These are advisory results. Root verifies the Requirement Gate and actual conversation to distinguish recording omissions from genuinely missing discovery or decisions. Use the existing discovery fields and actual evidence for this review. Record failures and recover the existing files or comments under the established workflow. Confirmed unresolved material decisions or omitted required work defer dependent planning. Preserve the existing readiness and accepted specification publication conditions.

## SPEC-6. Project workflow documentation location

Keep current Project workflow requirements and technical specifications in this folder. Preserve existing requirement IDs, supersede changed policy within the current owning document, update relative references and index links, and use prior commit permalinks for historical baselines. Apply the existing requirements-only Planning publication and implementation-stage technical specification rules to the new path.

## Verification

The advisory module's Node tests cover completed evidence, unaccounted initial entries, unmatched derived parents, unresolved topic states, counts, missing assessments, invalid disposition, allowed skip/reuse/fallback, and unreadable input. The existing workflow entry points, root and analyst instructions, document links and templates are checked against the requirements. Actual decisions and substantive discussion quality require agent examination of real conversation evidence.
