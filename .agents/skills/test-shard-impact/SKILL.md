---
name: test-shard-impact
description: Review package test scope for a planned change, actual candidate, or review fix using the same package plan as CI.
---

# Test shard impact

Use this skill for a delegated test impact review. Follow the existing
[test impact handoff](../subagent-routing/SKILL.md#test-impact-handoff) and the root's
accepted source, scope, and verification authority.

## Initial plan

Read the owning Issue's acceptance criteria and scope. For each planned file, contract,
or fixture change, identify its owner and confirmed direct and indirect consumers. Record
the test packages to run, the reason to include or exclude each relevant package,
specific diagnostic test IDs when useful, and consumers to confirm against an actual diff.
Treat this as a proposed scope until the candidate exists.

## Candidate and review fixes

Open the CI `test-shard-plan` artifact or reproduce it with
`PYTHONPATH=src python -m tests.runner plan-shards --base <base> --checkout <commit> --json <report>`.
Compare the full base and checkout SHAs, tree, catalogue digest, and test manifest with the
candidate. For a local candidate, inspect staged, unstaged, and in-scope new files as part
of the actual-diff review. A commit-based plan represents only the named committed trees.

Confirm the three boundaries for each distinct shard:

- Change scope owns its exact paths or directory prefixes. A path consumed by several
  shards belongs in the shared input catalogue, with each verified consumer recorded.
- Test scope is the complete set of canonical IDs collected in the leaf package. Check
  `tests.runner list --package-shard <package>` against the catalogue and frozen inventory.
  A shard starts independently, with its own fixtures and disposable state.
- Impact scope maps a changed contract or fixture to actual consumers and their packages.
  Trace re-exports, inherited definitions, path-based resources, and strings used in mocks
  when those mechanisms apply. Check the committed catalogue against those findings.

Include directly changed executable packages. Report shared consumers, unregistered
packages, and unresolved dependencies explicitly. Recommend full verification when
the affected scope cannot be bounded. The legacy selection commands can help locate a
diagnostic case. They do not establish the package review.

When the actual diff changes, compare it with the previous review and record additions,
removals, and reasons. Identify which same-input reports can be reused and which checks
must run against the new source. A package plan with unassigned cases is partial evidence.

## Report

Use the existing result packet. Put reviewed identity and scope in `changed_inputs`,
coverage and the recommended execution plan in `findings`, remaining uncertainty in
`risks`, and actual commands, IDs, outcomes, and artifacts in `evidence`. The root
confirms execution scope. Run only the checks assigned by the root.

Contribute the initial plan and material changes to the next working-status report before
the related normal execution. Identify old and new scope, why it changed, checks to rerun,
reusable evidence, and reports. Separate planned checks from observed results.
