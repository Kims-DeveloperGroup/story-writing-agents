"""Verify successful package reports against official Actions evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

from package_shard_campaign import scope_digest
from tests.runner.contracts import RunnerError
from tests.runner.evidence import load_json_object, write_json
from tests.runner.package_reporting import reconcile_package_reports
from tests.runner.package_shards import KEY, ROOT, git, pinned_commit


REPORT_LIMIT = 64 * 1024 * 1024
CAMPAIGN_FILE = "campaign.json"
REPORT_FILE = "report.json"
JOB_PREFIX = "Runtime package "


def positive_id(value: object) -> bool:
    return type(value) is int and value > 0


def validate_campaign(campaign: dict, repository: str) -> tuple[str, ...]:
    names = campaign.get("packages")
    if (
        type(campaign.get("schema_version")) is not int or campaign["schema_version"] != 1
        or campaign.get("repository") != repository
        or not positive_id(campaign.get("pr"))
        or campaign.get("selection") not in ("affected", "full")
        or not isinstance(names, list) or not names
        or any(not isinstance(name, str) or not KEY.fullmatch(name) for name in names)
        or names != sorted(set(names))
        or campaign.get("campaign_digest") != scope_digest(campaign)
    ):
        raise RunnerError("invalid prior package campaign")
    return tuple(names)


def checked_artifacts(
    source: dict, campaign: dict, packages: tuple[str, ...], *,
    repository: str, repository_id: int, workflow_id: int, origin_run_id: int,
) -> tuple[dict, dict[str, dict | None]]:
    run = source["run"]
    run_id, attempt = run["id"], run["run_attempt"]
    repository_info = run.get("repository") or {}
    head_repository = run.get("head_repository") or {}
    if (
        not positive_id(run_id) or run_id > origin_run_id or not positive_id(attempt)
        or repository_info.get("id") != repository_id
        or repository_info.get("full_name") != repository
        or head_repository.get("id") != repository_id
        or run.get("workflow_id") != workflow_id
        or run.get("head_sha") != campaign["head_sha"]
        or run.get("status") != "completed"
        or run.get("event") not in ("pull_request", "workflow_dispatch")
    ):
        raise RunnerError("unrelated or unfinished Actions run")
    if run["event"] == "pull_request" and not any(
        pull.get("number") == campaign["pr"]
        and (pull.get("base") or {}).get("sha") == campaign["base_sha"]
        and (pull.get("head") or {}).get("sha") == campaign["head_sha"]
        for pull in run.get("pull_requests", [])
    ):
        raise RunnerError("prior Actions run has different pull request inputs")

    successful = set()
    seen_jobs = set()
    for job in source["jobs"]:
        name = job["name"]
        if not name.startswith(JOB_PREFIX):
            continue
        package = name.removeprefix(JOB_PREFIX)
        if package not in packages or package in seen_jobs or (
            job.get("run_id") != run_id
            or job.get("run_attempt") != attempt
            or job.get("head_sha") != campaign["head_sha"]
            or job.get("status") != "completed"
        ):
            raise RunnerError("unrelated, duplicated or unfinished Actions package job")
        seen_jobs.add(package)
        if job.get("conclusion") == "success":
            successful.add(package)

    plan_attempt = source.get("plan_attempt", attempt)
    if not positive_id(plan_attempt) or plan_attempt > attempt:
        raise RunnerError("invalid Actions campaign producing attempt")
    campaign_name = f"package-campaign-a{plan_attempt}"
    prefix = f"package-results-a{attempt}-"
    wanted = {campaign_name, *(prefix + name for name in packages)}
    found: dict[str, dict] = {}
    seen_ids = set()
    for artifact in source["artifacts"]:
        name = artifact["name"]
        if name not in wanted:
            if name.startswith(prefix):
                raise RunnerError("unexpected package report artifact")
            continue
        artifact_id = artifact.get("id")
        binding = artifact.get("workflow_run") or {}
        if (
            name in found or not positive_id(artifact_id) or artifact_id in seen_ids
            or binding.get("id") != run_id or binding.get("repository_id") != repository_id
            or binding.get("head_repository_id") != repository_id
            or binding.get("head_sha") != campaign["head_sha"]
            or type(artifact.get("expired")) is not bool
        ):
            raise RunnerError("unrelated or duplicate Actions package artifact")
        seen_ids.add(artifact_id)
        found[name] = artifact
    original = found.get(campaign_name)
    if not original or original["expired"]:
        raise RunnerError("prior campaign artifact is missing or expired")
    reports = dict.fromkeys(sorted(seen_jobs))
    for package in sorted(successful):
        report = found.get(prefix + package)
        if report is not None and not report["expired"]:
            reports[package] = report
    for artifact in (original, *reports.values()):
        if artifact is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest") or ""):
            raise RunnerError("Actions package artifact has no immutable digest")
    return original, reports


def archive_entry(directory: Path, artifact: dict, member: str) -> bytes:
    path = directory / f"{artifact['id']}.zip"
    with path.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
        if f"sha256:{digest}" != artifact["digest"]:
            raise RunnerError(f"Actions package artifact digest differs: {artifact['id']}")
        archive.seek(0)
        with ZipFile(archive) as bundle:
            entries = [entry for entry in bundle.infolist() if entry.filename == member]
            if (
                len(entries) != 1 or entries[0].flag_bits & 1
                or not 0 < entries[0].file_size <= REPORT_LIMIT
            ):
                raise RunnerError(f"Actions package artifact has invalid entry: {member}")
            return bundle.read(entries[0])


def select_sources(
    inputs: list[dict], campaign: dict, *, repository: str, repository_id: int,
    workflow_id: int, origin_run_id: int,
) -> list[tuple[dict, dict, dict[str, dict | None]]]:
    packages = validate_campaign(campaign, repository)
    sources = []
    attempts = set()
    for source in inputs:
        key = (source["run"]["id"], source["run"]["run_attempt"])
        original, reports = checked_artifacts(
            source, campaign, packages, repository=repository, repository_id=repository_id,
            workflow_id=workflow_id, origin_run_id=origin_run_id,
        )
        if key in attempts:
            raise RunnerError("duplicate source Actions run attempt")
        attempts.add(key)
        sources.append((source["run"], original, reports))
    if not any(run_id == origin_run_id for run_id, _ in attempts):
        raise RunnerError("original Actions run is absent")
    return sorted(sources, key=lambda item: (item[0]["id"], item[0]["run_attempt"]), reverse=True)


def newest_reports(
    sources: list[tuple[dict, dict, dict[str, dict | None]]],
) -> dict[str, tuple[dict, dict]]:
    """A newer attempted package blocks earlier evidence if it did not succeed."""
    seen = set()
    chosen = {}
    for run, _, reports in sources:
        for package, artifact in reports.items():
            if package in seen:
                continue
            seen.add(package)
            if artifact is not None:
                chosen[package] = (run, artifact)
    return chosen


def verify_sources(
    sources: list[tuple[dict, dict, dict[str, dict | None]]], campaign: dict, archives: Path,
    reports_directory: Path,
) -> dict[str, object]:
    checkout = pinned_commit(ROOT, "HEAD")
    tree = git(ROOT, "rev-parse", checkout + "^{tree}").decode().strip()
    if checkout != campaign.get("checkout_sha") or tree != campaign.get("checkout_tree"):
        raise RunnerError("package evidence requires the original checkout and tree")
    for _, original, _ in sources:
        original_payload = json.loads(archive_entry(archives, original, CAMPAIGN_FILE))
        if not isinstance(original_payload, dict) or original_payload.get("campaign") != campaign:
            raise RunnerError("Actions source has a different package campaign")
    chosen: dict[str, dict] = {}
    for package, (run, artifact) in newest_reports(sources).items():
        raw = archive_entry(archives, artifact, REPORT_FILE)
        (reports_directory / f"{package}.json").write_bytes(raw)
        chosen[package] = {
            "package": package, "run_id": run["id"], "run_attempt": run["run_attempt"],
            "artifact_id": artifact["id"], "report_sha256": hashlib.sha256(raw).hexdigest(),
        }
    packages = sorted(chosen)
    if packages:
        result = reconcile_package_reports(
            [str(reports_directory / f"{package}.json") for package in packages],
            packages=packages,
        )
        if result["outcome"] != "success":
            raise RunnerError("successful Actions job has a failed package report")
        environment = result["common_environment"]
        if (
            result["execution"]["mode"] != "hosted-whole-method"
            or environment["system"] != "Linux" or environment["machine"] != "aarch64"
            or environment["python_implementation"] != "CPython"
            or not environment["python_version"].startswith("3.11.")
        ):
            raise RunnerError("Actions retry requires reports from the hosted profile")
    return {
        "campaign_digest": campaign["campaign_digest"],
        "reports": [chosen[package] for package in packages],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", required=True)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--repository-id", type=int, required=True)
    parser.add_argument("--workflow-id", type=int, required=True)
    parser.add_argument("--origin-run-id", type=int, required=True)
    parser.add_argument("--archives", type=Path, help="Verify downloaded <artifact-id>.zip files")
    parser.add_argument("--reports-directory", type=Path, help="Write verified reports here")
    parser.add_argument("--json", required=True)
    args = parser.parse_args()
    try:
        if args.reports_directory and not args.archives:
            raise RunnerError("report destination requires downloaded archives")
        campaign = load_json_object(args.campaign)
        sources = select_sources(
            [load_json_object(path) for path in args.source], campaign,
            repository=args.repository, repository_id=args.repository_id,
            workflow_id=args.workflow_id, origin_run_id=args.origin_run_id,
        )
        if args.archives is None:
            ids = {original["id"] for _, original, _ in sources}
            ids.update(artifact["id"] for _, artifact in newest_reports(sources).values())
            result = {"artifact_ids": sorted(ids)}
        elif args.reports_directory:
            args.reports_directory.mkdir(mode=0o700)
            result = verify_sources(sources, campaign, args.archives, args.reports_directory)
        else:
            with tempfile.TemporaryDirectory(prefix="package-reports-") as directory:
                result = verify_sources(sources, campaign, args.archives, Path(directory))
        write_json(args.json, result)
    except (BadZipFile, RunnerError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"package-shard evidence: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
