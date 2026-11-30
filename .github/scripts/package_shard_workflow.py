"""Connect the package campaign and its verified reports to GitHub Actions."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import BadZipFile

from package_shard_campaign import prepare, retry, scope_digest
from package_shard_evidence import (
    JOB_PREFIX, archive_entry, newest_reports, positive_id, select_sources, verify_sources,
)
from tests.runner.contracts import RunnerError
from tests.runner.evidence import load_json_object, write_json
from tests.runner.package_reporting import reconcile_package_reports
from tests.runner.package_shards import ROOT, git
from tests.suite_budget import check_monotonic, check_source_scope, load_base_budget, load_budget


def api(path: str, *, collection: str | None = None):
    command = ["gh", "api", path]
    if collection:
        command += ["--paginate", "--slurp"]
    data = json.loads(subprocess.check_output(command, timeout=45))
    if collection is None:
        return data
    rows = [row for page in data for row in page[collection]]
    if not data or len(rows) != data[0]["total_count"]:
        raise RunnerError(f"incomplete Actions {collection} list")
    return rows


def api_source(repository: str, identifier: int, attempt: int, artifacts: list[dict] | None = None) -> dict:
    endpoint = f"repos/{repository}/actions/runs/{identifier}"
    run = api(f"{endpoint}/attempts/{attempt}")
    if run["id"] != identifier or run["run_attempt"] != attempt:
        raise RunnerError("Actions returned a different run or attempt")
    return {
        "run": run,
        "jobs": api(f"{endpoint}/attempts/{attempt}/jobs?per_page=100", collection="jobs"),
        "artifacts": artifacts if artifacts is not None else api(
            f"{endpoint}/artifacts?per_page=100", collection="artifacts",
        ),
    }


def download(repository: str, archives: Path, identifier: int) -> None:
    path = archives / f"{identifier}.zip"
    if path.exists():
        return
    with path.open("xb") as target:
        subprocess.run(
            ["gh", "api", f"repos/{repository}/actions/artifacts/{identifier}/zip"],
            stdout=target, check=True, timeout=60,
        )


def validate_checkout(args: argparse.Namespace) -> None:
    checkout = git(ROOT, "rev-parse", "HEAD").decode().strip()
    if checkout != args.checkout:
        raise RunnerError("workflow checkout differs from the selected source")
    if args.pr and git(ROOT, "show", "-s", "--format=%P", checkout).decode().split() != [
        args.base, args.head,
    ]:
        raise RunnerError("PR validation checkout has different base or head parents")


def producing_campaign(source: dict) -> tuple[int, dict]:
    requested = source["run"]["run_attempt"]
    producers = []
    for artifact in source["artifacts"]:
        match = re.fullmatch(r"package-campaign-a([1-9][0-9]*)", artifact["name"])
        if match and int(match[1]) <= requested:
            producers.append((int(match[1]), artifact))
    if not producers:
        raise RunnerError("origin does not have an available campaign artifact")
    latest = max(attempt for attempt, _ in producers)
    available = [artifact for attempt, artifact in producers if attempt == latest]
    if len(available) != 1 or available[0].get("expired") or not positive_id(available[0].get("id")):
        raise RunnerError("origin does not have one available campaign artifact")
    return latest, available[0]


def campaign_sources(repository: str, source: dict, producing: int) -> list[dict]:
    current, run_id = source["run"]["run_attempt"], source["run"]["id"]
    earlier = [
        api_source(repository, run_id, attempt, source["artifacts"])
        for attempt in range(producing, current)
    ]
    attempts = [*earlier, source]
    producers = [
        job for job in attempts[0]["jobs"]
        if job["name"] == "Plan package validation" and job.get("run_id") == run_id
        and job.get("run_attempt") == producing and job.get("head_sha") == source["run"]["head_sha"]
        and job.get("status") == "completed"
        and job.get("conclusion") == "success"
    ]
    if len(producers) != 1:
        raise RunnerError("cannot confirm the campaign-producing Actions job")
    return [{**attempt, "plan_attempt": producing} for attempt in attempts]


def preparation(args: argparse.Namespace) -> dict:
    validate_checkout(args)
    identity = {
        "base": args.base, "head": args.head, "checkout": args.checkout,
        "repository": args.repository, "pr": args.pr,
    }
    if args.mode != "retry":
        approval = json.loads(args.approval) if args.approval else {}
        if args.mode == "review" and (
            not isinstance(approval, dict) or set(approval) != {"analysis_digest", "packages"}
            or not isinstance(approval["analysis_digest"], str)
            or not isinstance(approval["packages"], list)
            or any(not isinstance(name, str) for name in approval["packages"])
        ):
            raise RunnerError("review approval must contain the analysis digest and the package list")
        if args.mode != "review" and approval:
            raise RunnerError("package approval is only valid for a reviewed selection")
        result = prepare(
            **identity, mode=args.mode, approved=tuple(approval.get("packages", [])),
            analysis_digest=approval.get("analysis_digest"),
        )
        return {**result, "history": [], "reused": []}

    if args.approval or not 0 < args.origin_run < args.run_id or args.origin_attempt < 1:
        raise RunnerError("retry requires one earlier run and attempt")
    origin = api_source(args.repository, args.origin_run, args.origin_attempt)
    archives = args.directory / "archives"
    archives.mkdir()
    producing, artifact = producing_campaign(origin)
    download(args.repository, archives, artifact["id"])
    previous = json.loads(archive_entry(archives, artifact, "campaign.json"))
    original = previous["campaign"]
    auto = prepare(**identity, mode="auto")
    if original["selection"] == "full":
        prepared = prepare(**identity, mode="full")
    elif auto["campaign"]["selection"] == "review_required":
        prepared = prepare(
            **identity, mode="review", approved=tuple(original["packages"]),
            analysis_digest=original["analysis_digest"],
        )
    else:
        prepared = auto
    if original != prepared["campaign"]:
        raise RunnerError("origin campaign is stale or belongs to another scope")

    history = previous.get("history", [])
    if not isinstance(history, list) or any(
        not isinstance(row, dict) or set(row) != {"run_id", "attempt"}
        or not positive_id(row["run_id"]) or not positive_id(row["attempt"])
        or row["run_id"] >= args.origin_run for row in history
    ):
        raise RunnerError("invalid earlier package attempt history")
    history = [*history, {"run_id": args.origin_run, "attempt": args.origin_attempt}]
    if len({row["run_id"] for row in history}) != len(history):
        raise RunnerError("duplicate prior package run")
    prior_sources = []
    for row in history[:-1]:
        source = api_source(args.repository, row["run_id"], row["attempt"])
        source_producer, _ = producing_campaign(source)
        prior_sources.extend(campaign_sources(args.repository, source, source_producer))
    prior_sources.extend(campaign_sources(args.repository, origin, producing))
    sources = select_sources(
        prior_sources, original, repository=args.repository, repository_id=args.repository_id,
        workflow_id=args.workflow_id, origin_run_id=args.origin_run,
    )
    required = {artifact["id"] for _, artifact, _ in sources}
    required.update(artifact["id"] for _, artifact in newest_reports(sources).values())
    for identifier in sorted(required):
        download(args.repository, archives, identifier)
    reports = args.directory / "reused"
    reports.mkdir()
    verified = verify_sources(sources, original, archives, reports)
    return {
        **prepared, **retry(prepared["campaign"], original, verified, args.origin_run),
        "history": history,
    }


def report_attempts(
    campaign: dict, packages: list[str], plan_attempt: int, attempt: int, run_id: int,
) -> dict[str, int]:
    if plan_attempt < 1 or attempt < plan_attempt:
        raise RunnerError("invalid package campaign producing attempt")
    if plan_attempt == attempt or not packages:
        return dict.fromkeys(packages, attempt)
    pending = set(packages)
    producing = {}
    for number in range(attempt, plan_attempt - 1, -1):
        jobs = api(
            f"repos/{campaign['repository']}/actions/runs/{run_id}/attempts/{number}/jobs?per_page=100",
            collection="jobs",
        )
        seen = set()
        for job in jobs:
            name = job["name"]
            package = name.removeprefix(JOB_PREFIX)
            if not name.startswith(JOB_PREFIX) or package not in packages:
                continue
            if package in seen:
                raise RunnerError(f"duplicate package job in producing attempt: {package}")
            seen.add(package)
            if package not in pending:
                continue
            if (
                job.get("run_id") != run_id or job.get("run_attempt") != number
                or job.get("head_sha") != campaign["head_sha"]
                or job.get("status") != "completed" or job.get("conclusion") != "success"
            ):
                raise RunnerError(f"latest package job is not successful: {package}")
            producing[package] = number
            pending.remove(package)
        if not pending:
            return producing
    raise RunnerError("no producing attempt for package reports: " + ", ".join(sorted(pending)))


def collect_reports(repository: str, repository_id: int, run_id: int, head: str,
                    wanted: set[str], destination: Path) -> None:
    """Fetch the complete attempt reports by immutable ID from the paginated API."""
    if not wanted:
        return
    artifacts = api(f"repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100",
                    collection="artifacts")
    selected = {}
    identifiers = set()
    for artifact in artifacts:
        name = artifact["name"]
        if name not in wanted:
            continue
        binding = artifact.get("workflow_run") or {}
        identifier = artifact.get("id")
        if (
            name in selected or not positive_id(identifier) or identifier in identifiers
            or artifact.get("expired") is not False
            or binding.get("id") != run_id or binding.get("repository_id") != repository_id
            or binding.get("head_sha") != head
        ):
            raise RunnerError(f"invalid package result artifact: {name}")
        selected[name] = artifact
        identifiers.add(identifier)
    if selected.keys() != wanted:
        raise RunnerError("missing package result artifacts: " + ", ".join(sorted(wanted - selected.keys())))
    destination.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-download-") as directory:
        archives = Path(directory)

        def restore(item):
            name, artifact = item
            download(repository, archives, artifact["id"])
            path = destination / name
            path.mkdir()
            (path / "report.json").write_bytes(archive_entry(archives, artifact, "report.json"))

        with ThreadPoolExecutor(max_workers=6) as pool:
            for _ in pool.map(restore, sorted(selected.items())):
                pass


def reconcile(args: argparse.Namespace) -> dict:
    plan = load_json_object(args.campaign)
    campaign = plan["campaign"]
    packages = campaign["packages"]
    matrix = plan["matrix"]["package"]
    reused = {item["package"]: item["report_sha256"] for item in plan["reused"]}
    if (
        campaign["campaign_digest"] != scope_digest(campaign)
        or campaign["selection"] not in ("affected", "full")
        or len(reused) != len(plan["reused"])
        or set(matrix) & reused.keys() or sorted([*matrix, *reused]) != sorted(packages)
        or campaign["base_sha"] != args.base
        or git(ROOT, "rev-parse", "HEAD").decode().strip() != campaign["checkout_sha"]
    ):
        raise RunnerError("package reports do not match the current campaign")
    producing = report_attempts(campaign, matrix, args.plan_attempt, args.attempt, args.run_id)
    expected = {f"package-results-a{attempt}-{package}" for package, attempt in producing.items()}
    if reused:
        expected.add(f"package-reused-a{args.plan_attempt}")
    if args.from_actions:
        collect_reports(campaign["repository"], args.repository_id, args.run_id,
                        campaign["head_sha"], set(expected) - {f"package-reused-a{args.plan_attempt}"},
                        args.results)
    actual = {entry.name for entry in args.results.iterdir()}
    if not expected.issubset(actual) or (args.plan_attempt == 1 and args.attempt == 1 and actual != expected):
        raise RunnerError("package report directories differ from campaign: " + ", ".join(sorted(expected ^ actual)))

    paths = []
    for package in packages:
        if package in reused:
            path = args.results / f"package-reused-a{args.plan_attempt}" / f"{package}.json"
            if sha256(path.read_bytes()).hexdigest() != reused[package]:
                raise RunnerError(f"reused package report changed: {package}")
        else:
            path = args.results / f"package-results-a{producing[package]}-{package}" / "report.json"
        paths.append(str(path))
    full = campaign["selection"] == "full"
    result = reconcile_package_reports(paths, packages=packages, full=full)
    if full:
        current = load_budget()
        base = load_base_budget(args.base)
        if base is None:
            raise RunnerError("cannot find the accepted test budget")
        check_monotonic(current, base)
        check_source_scope(current)
    return {**result, "campaign_digest": campaign["campaign_digest"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    planning = commands.add_parser("prepare")
    for name in ("base", "head", "checkout", "repository", "mode"):
        planning.add_argument("--" + name, required=True)
    for name in ("pr", "run-id", "repository-id", "workflow-id", "origin-run", "origin-attempt"):
        planning.add_argument("--" + name, type=int, default=0)
    planning.add_argument("--approval", default="")
    planning.add_argument("--directory", type=Path, required=True)
    final = commands.add_parser("reconcile")
    final.add_argument("--campaign", required=True)
    final.add_argument("--base", required=True)
    final.add_argument("--attempt", type=int, required=True)
    final.add_argument("--plan-attempt", type=int, required=True)
    final.add_argument("--run-id", type=int, required=True)
    final.add_argument("--from-actions", action="store_true")
    final.add_argument("--repository-id", type=int)
    final.add_argument("--results", type=Path, required=True)
    final.add_argument("--json", required=True)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            args.directory.mkdir()
            payload = preparation(args)
            write_json(str(args.directory / "campaign.json"), payload)
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
                print(f"matrix={json.dumps(payload['matrix'], separators=(',', ':'))}", file=out)
                print(f"scheduled={len(payload['matrix']['package'])}", file=out)
                print(f"reused={len(payload['reused'])}", file=out)
                print(f"selected={len(payload['campaign']['packages'])}", file=out)
                print(f"selection={payload['campaign']['selection']}", file=out)
            print(f"Package plan: {payload['campaign']['selection']}; {len(payload['matrix']['package'])} scheduled")
        else:
            result = reconcile(args)
            write_json(args.json, result)
            print(f"Package reconciliation: {result['scope']}; {result['totals']['completed']} cases")
            return int(result["outcome"] != "success")
    except (BadZipFile, ValueError, TypeError, KeyError, OSError, RunnerError, subprocess.SubprocessError) as error:
        print(f"package workflow: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
