"""Reconcile complete evidence for an explicitly selected set of package shards."""

from __future__ import annotations

from typing import Sequence

from .collection import discover_canonical
from .contracts import CanonicalInventory, RUNNER_NAME, RunnerError, SCHEMA_VERSION
from .evidence import load_json_object, manifest, required_dict, required_ids, required_report_identity
from .package_shards import load_catalogue
from .profile import execution_metadata
from .reporting import (
    MAX_FULL_WALL_SECONDS,
    MAX_SHARD_WALL_SECONDS,
    frozen_subtest_caps,
    package_work_limit,
    validate_shard_records,
    validate_terminal_report,
    verify_report_source,
)


def reconcile_package_reports(
    paths: Sequence[str], *, packages: Sequence[str], full: bool = False,
) -> dict[str, object]:
    """Validate all reports for the requested packages against the current checkout."""
    if not packages or len(packages) != len(set(packages)):
        raise RunnerError("reconcile-packages requires distinct package names")
    if len(paths) != len(packages) or len(paths) != len(set(paths)):
        raise RunnerError("reconcile-packages requires one distinct report path per requested package")

    caps = frozen_subtest_caps()
    canonical_ids = tuple(sorted(caps))
    catalogue = load_catalogue()
    assignments = catalogue.cases(CanonicalInventory(canonical_ids))
    if set(packages) - assignments.keys():
        raise RunnerError("reconcile-packages contains an unknown package")
    identities = tuple(sorted(packages))
    expected_ids = tuple(sorted(case_id for package in identities for case_id in assignments[package]))
    if full and (set(identities) != assignments.keys() or expected_ids != canonical_ids):
        raise RunnerError("full package reconciliation requires an exhaustive package catalogue")

    by_package: dict[str, dict[str, object]] = {}
    durations_by_package: dict[str, dict[str, float]] = {}
    work_by_package: dict[str, float] = {}
    bindings = []
    modes = []
    records: dict[str, dict[str, object]] = {}
    for path in paths:
        report = load_json_object(path)
        validate_terminal_report(report, path)
        selection = required_dict(report, "selection")
        package = selection.get("package_shard")
        if (type(package) is not str or package not in identities or package in by_package
                or selection != {"tiers": [], "shard": None, "package_shard": package}):
            raise RunnerError("reports must have complementary unique requested package identities")
        provenance = required_dict(report, "collection_provenance")
        if (provenance != {"kind": "package_discovery", "canonical_basis": "frozen_inventory",
                           "fresh_full_discovery": False}
                or provenance["fresh_full_discovery"] is not False):
            raise RunnerError(f"package {package} requires fresh package discovery")
        if report.get("package_catalogue_digest") != catalogue.digest:
            raise RunnerError(f"package {package} differs from the current package catalogue")
        if required_ids(report, "canonical_manifest") != canonical_ids:
            raise RunnerError(f"package {package} differs from the frozen canonical inventory")
        ids = required_ids(report, "selection_manifest")
        if ids != assignments[package]:
            raise RunnerError(f"package {package} differs from its ordered package selection")
        bindings.append(required_report_identity(report))
        durations = validate_shard_records(report, f"package {package}")
        wall_seconds = durations["wall_seconds"]
        if wall_seconds > MAX_SHARD_WALL_SECONDS:
            raise RunnerError(f"package {package} exceeds the shard wall time budget")
        mode = execution_metadata(report)
        work_seconds = report.get("package_work_seconds") if mode[0] == "hosted-whole-method" else wall_seconds
        if type(work_seconds) not in (int, float) or not 0 <= work_seconds <= wall_seconds:
            raise RunnerError(f"package {package} has invalid work timing")
        if work_seconds > package_work_limit(package):
            raise RunnerError(f"package {package} exceeds its work time budget")
        for row in report["tests"]:
            identifier = row["canonical_id"]
            if identifier in records:
                raise RunnerError("package selections overlap")
            if row["subtest_count"] > caps[identifier]:
                raise RunnerError(f"package {package} exceeds the subtest cap for {identifier}")
            records[identifier] = row
        modes.append(mode)
        work_by_package[package] = work_seconds
        by_package[package] = report
        durations_by_package[package] = durations

    if any(binding != bindings[0] for binding in bindings[1:]):
        raise RunnerError("package source or execution environments disagree")
    if any(mode != modes[0] for mode in modes[1:]):
        raise RunnerError("package execution modes, profiles or timing bases disagree")
    if tuple(sorted(records)) != expected_ids:
        raise RunnerError("package reports do not cover the requested selection")
    walls = [durations_by_package[package]["wall_seconds"] for package in identities]
    sequential_wall = sum(walls)
    if full and sequential_wall > MAX_FULL_WALL_SECONDS:
        raise RunnerError("full package reconciliation exceeds the sequential wall time budget")

    source, environment = bindings[0]
    verify_report_source(source, paths)
    if full:
        if discover_canonical().ids != canonical_ids:
            raise RunnerError("fresh full discovery differs from the frozen canonical inventory")
        verify_report_source(source, paths)

    mode, profile, timing_basis = modes[0]
    summaries = [{
        "identity": package,
        "outcome": by_package[package]["outcome"],
        "selection_manifest": by_package[package]["selection_manifest"],
        "totals": by_package[package]["totals"],
        "details": by_package[package]["details"],
        "durations": durations_by_package[package],
        "work_seconds": work_by_package[package],
    } for package in identities]
    return {
        "schema_version": SCHEMA_VERSION, "runner": RUNNER_NAME, "kind": "package_reconciliation",
        "scope": "full" if full else "partial",
        "outcome": "success" if all(row["outcome"] == "success" for row in summaries) else "failure",
        "canonical_manifest": manifest(canonical_ids), "selection_manifest": manifest(expected_ids),
        "package_catalogue_digest": catalogue.digest, "source_binding": source,
        "common_environment": environment,
        "collection_provenance": {
            "kind": "fresh_discovery" if full else "package_discovery",
            "canonical_basis": "fresh_discovery" if full else "frozen_inventory",
            "fresh_full_discovery": full,
        },
        "execution": {"version": 1, "mode": mode, "profile": profile, "timing_basis": timing_basis},
        "packages": summaries, "tests": [records[case_id] for case_id in expected_ids],
        "totals": {"selected": len(expected_ids), "completed": len(expected_ids)}, "unexecuted_ids": [],
        "durations": {"sequential_equivalent_wall_seconds": sequential_wall,
                      "concurrent_wall_seconds": max(walls),
                      "cumulative_test_seconds": sum(row["cumulative_test_seconds"]
                                                     for row in durations_by_package.values())},
    }
