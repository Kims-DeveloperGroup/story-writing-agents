"""Build a pinned package campaign for CI and select same-campaign retries."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys

from tests.runner.collection import load_inventory
from tests.runner.contracts import RunnerError
from tests.runner.evidence import load_json_object, manifest, write_json
from tests.runner.package_shards import ROOT, git, load_catalogue, pinned_commit, plan_shards


def digest(data: dict[str, object]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def scope_digest(campaign: dict[str, object]) -> str:
    payload = {k: v for k, v in campaign.items() if k != "campaign_digest"}
    return digest(payload)


def inventory_names(analysis: dict[str, object]) -> tuple[str, ...]:
    inventory = load_inventory()
    catalogue = load_catalogue()
    packages = catalogue.cases(inventory)
    if catalogue.digest != analysis["catalogue_digest"] or manifest(inventory.ids) != analysis["canonical_manifest"]:
        raise RunnerError("checkout catalogue or inventory does not match the analysis")
    if len(packages) > 256:
        raise RunnerError("package catalogue exceeds the GitHub job matrix limit")
    return tuple(packages)


def prepare(
    *, base: str, head: str, checkout: str, repository: str, pr: int, mode: str,
    approved: tuple[str, ...] = (), analysis_digest: str | None = None,
) -> dict[str, object]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or pr < 0:
        raise RunnerError("invalid campaign repository or pull request number")
    if (
        any(pinned_commit(ROOT, ref) != ref for ref in (base, head, checkout))
        or checkout != pinned_commit(ROOT, "HEAD")
    ):
        raise RunnerError("campaign requires full pinned SHAs and the current validation checkout")
    for ancestor in (base, head):
        git(ROOT, "merge-base", "--is-ancestor", ancestor, checkout)
    analysis = plan_shards(base, checkout)
    available = inventory_names(analysis)
    if analysis["unassigned_cases"]:
        raise RunnerError("package campaign requires exhaustive registered test ownership")
    if analysis_digest is not None and analysis["plan_digest"] != analysis_digest:
        raise RunnerError("the approved package analysis differs from the current checkout")
    if approved and mode != "review":
        raise RunnerError("explicit package names require reviewed selection")
    if mode == "review" and analysis["mode"] != "review":
        raise RunnerError("reviewed packages require an analysis that requested review")
    if mode == "full" or analysis["mode"] == "full":
        selection = "full"
        selected = list(available)
    elif mode == "review":
        if analysis_digest is None:
            raise RunnerError("reviewed packages require the original review analysis digest")
        if not approved or len(set(approved)) != len(approved) or not set(approved).issubset(available):
            raise RunnerError("reviewed selection must name distinct registered packages")
        required = set(analysis["direct_packages"])
        required.update(package for consumers in analysis["shared_inputs"].values() for package in consumers)
        if not required.issubset(approved):
            raise RunnerError("reviewed selection omits a package affected by a declared change")
        selection = "affected"
        selected = sorted(approved)
    else:
        selection = {"packages": "affected", "review": "review_required", "static": "no_changes"}[analysis["mode"]]
        selected = [row["name"] for row in analysis["packages"]]
    if selection == "affected" and not selected:
        raise RunnerError("affected campaign is empty")
    campaign: dict[str, object] = {
        "schema_version": 1,
        "repository": repository,
        "pr": pr,
        "base_sha": base,
        "head_sha": head,
        "checkout_sha": checkout,
        "checkout_tree": analysis["checkout_tree"],
        "analysis_digest": analysis["plan_digest"],
        "catalogue_digest": analysis["catalogue_digest"],
        "canonical_digest": analysis["canonical_manifest"]["digest"],
        "selection": selection,
        "packages": selected,
    }
    campaign["campaign_digest"] = scope_digest(campaign)
    return {"analysis": analysis, "campaign": campaign, "matrix": {"package": selected}}


def retry(
    campaign: dict[str, object], original: dict[str, object],
    verified: dict[str, object], origin_run_id: int,
) -> dict[str, object]:
    if original != campaign or original.get("campaign_digest") != scope_digest(original):
        raise RunnerError("prior campaign differs from the current validation scope")
    if original.get("selection") not in ("affected", "full") or not original["packages"]:
        raise RunnerError("prior campaign did not select runnable packages")
    if origin_run_id < 1 or verified.get("campaign_digest") != campaign["campaign_digest"]:
        raise RunnerError("verified reports do not belong to the original campaign")
    rows = verified.get("reports")
    if not isinstance(rows, list):
        raise RunnerError("verified prior reports must be a list")
    selected = original["packages"]
    reused: dict[str, dict[str, object]] = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "package", "run_id", "run_attempt", "artifact_id", "report_sha256",
        }:
            raise RunnerError("invalid verified package reference")
        name, run_id = row["package"], row["run_id"]
        if (
            not isinstance(name, str) or name not in selected or name in reused
            or type(run_id) is not int or not 0 < run_id <= origin_run_id
            or any(type(row[key]) is not int or row[key] < 1 for key in ("run_attempt", "artifact_id"))
            or not isinstance(row["report_sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", row["report_sha256"])
        ):
            raise RunnerError("duplicate, stale, or unselected verified package reference")
        reused[name] = row
    return {
        "campaign": campaign,
        "reused": [reused[name] for name in sorted(reused)],
        "matrix": {"package": [name for name in selected if name not in reused]},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pr", type=int, default=0)
    parser.add_argument("--mode", choices=("auto", "full", "review"), required=True)
    parser.add_argument("--approved", action="append", default=[])
    parser.add_argument("--analysis-digest")
    parser.add_argument("--original")
    parser.add_argument("--origin-run-id", type=int)
    parser.add_argument("--verified")
    parser.add_argument("--json", required=True)
    args = parser.parse_args()
    retry_values = (args.original, args.origin_run_id, args.verified)
    if any(value is not None for value in retry_values) and any(value is None for value in retry_values):
        parser.error("--original, --origin-run-id, and --verified must be supplied together")
    try:
        result = prepare(
            base=args.base, head=args.head, checkout=args.checkout, repository=args.repository, pr=args.pr,
            mode=args.mode, approved=tuple(args.approved), analysis_digest=args.analysis_digest,
        )
        if args.original is not None:
            result = retry(
                result["campaign"], load_json_object(args.original), load_json_object(args.verified),
                args.origin_run_id,
            )
        write_json(args.json, result)
        return 0
    except (RunnerError, OSError) as error:
        print(f"package campaign: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
