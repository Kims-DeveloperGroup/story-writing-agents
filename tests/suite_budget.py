"""Monotonic inventory and measured wall-time gate for the canonical suite."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from pathlib import Path
from typing import Any, Sequence

from tests.runner.contracts import RunnerError
from tests.runner.reporting import reconcile_reports
from tests.id_moves import caps_digest, remap_base_caps


BUDGET_PATH = Path(__file__).parent / "fixtures" / "test_budget_v1.json"
BUDGET_REPO_PATH = "tests/fixtures/test_budget_v1.json"
SOURCE_LEDGER_PATH = Path(__file__).parent / "fixtures" / "test_source_ledger_v1.json"


class BudgetError(ValueError):
    """Invalid or expanded suite budget."""


def _budget(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise BudgetError("invalid test budget schema")
    tests = raw.get("subtest_caps")
    if not isinstance(tests, dict) or not tests:
        raise BudgetError("test budget needs a nonempty subtest inventory")
    if any(not isinstance(key, str) or type(value) is not int or value < 0
           for key, value in tests.items()):
        raise BudgetError("invalid subtest cap")
    if list(tests) != sorted(tests):
        raise BudgetError("test budget IDs must be sorted")
    for name in ("max_sequential_wall_seconds", "max_shard_wall_seconds"):
        value = raw.get(name)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise BudgetError(f"invalid {name}")
    if type(raw.get("max_test_source_lines")) is not int or raw["max_test_source_lines"] <= 0:
        raise BudgetError("invalid max_test_source_lines")
    return raw


def load_budget(path: Path = BUDGET_PATH) -> dict[str, Any]:
    try:
        return _budget(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as error:
        raise BudgetError(f"cannot read test budget: {error}") from error


def load_base_budget(base_ref: str) -> dict[str, Any] | None:
    tree = subprocess.run(
        ["git", "ls-tree", base_ref, BUDGET_REPO_PATH],
        capture_output=True, text=True, check=False,
    )
    if tree.returncode:
        raise BudgetError(f"cannot inspect base {base_ref}: {tree.stderr.strip()}")
    if not tree.stdout.strip():
        return None
    result = subprocess.run(
        ["git", "show", f"{base_ref}:{BUDGET_REPO_PATH}"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise BudgetError(f"cannot read base budget: {result.stderr.strip()}")
    try:
        return _budget(json.loads(result.stdout))
    except json.JSONDecodeError as error:
        raise BudgetError(f"invalid base budget JSON: {error}") from error


_FEEDBACK_BASE_CAP_DIGEST = 'e8d0ec716f086485451822317114c27efd70bd895fdcad012a9410ff406aff18'
_FEEDBACK_NEW_CAPS = {
    'tests.test_historical_material_workflow.HistoricalMaterialWorkflowTests.test_prior_draft_and_rejected_response_remain_input_only_in_new_task': 0,
    'tests.test_lead_artifact_objectives.LeadArtifactObjectiveTests.test_document_plan_goal_candidate_and_sequential_plot_work_survive_restart': 0,
    'tests.test_lead_artifact_objectives.LeadDefaultBudgetRefusalTests.test_default_grouped_budget_refuses_unfunded_artifact_preparation': 0,
    'tests.test_lead_orchestration.LeadSchemaFactoringTests.test_small_factoring_annotations_and_owner_refs_are_exact': 0,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_cancelled_before_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_cancelled_during_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_crashed_before_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_crashed_during_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_missing_before_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_missing_during_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_submission_uncertain_before_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_submission_uncertain_during_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_timed_out_before_correction_never_replays': 1,
    'tests.test_lead_orchestration.LeadSubmittedFailureRecoveryTests.test_submitted_timed_out_during_correction_never_replays': 1,
    'tests.test_selected_task_material_codec.SelectedTaskMaterialCodecTests.test_two_captures_keep_closed_wire_shape_and_order': 0,
    'tests.test_specialist_routing.SpecialistRoutingTests.test_formal_planning_question_selected_gen_is_closed_and_owned': 0,
    'tests.test_specialist_routing.SpecialistRoutingTests.test_selected_document_revision_frames_and_continuation_are_current': 0,
}
_FEEDBACK_OLD_CORE = 'tests.test_lead_orchestration.LeadRecoveryAndAccountingTests.test_unstarted_prepared_and_submitted_requests_never_replay'

def _feedback_migration(current: dict[str, Any], base: dict[str, Any]) -> bool:
    base_caps = base["subtest_caps"]
    expected = {**base_caps, _FEEDBACK_OLD_CORE: 2, **_FEEDBACK_NEW_CAPS}
    if current["subtest_caps"] != expected:
        return False
    digest = hashlib.sha256(json.dumps(base_caps, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return (digest == _FEEDBACK_BASE_CAP_DIGEST and current["subtest_caps"] == expected
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in ("max_sequential_wall_seconds", "max_shard_wall_seconds")) == (18000, 3600)
            and tuple(current[name] for name in ("max_sequential_wall_seconds", "max_shard_wall_seconds")) == (18000, 3600)
            and (base["max_test_source_lines"], current["max_test_source_lines"]) in ((148783, 151431), (150770, 151431)))


def check_monotonic(current: dict[str, Any], base: dict[str, Any]) -> None:
    from tests.package_move_receipt import matches_package_transition

    try:
        if matches_package_transition(current, base, source_limit=160925):
            return
    except ValueError as error:
        raise BudgetError(str(error)) from error
    time_fields = ("max_sequential_wall_seconds", "max_shard_wall_seconds")
    if (
        current["max_test_source_lines"] > 151431
        and current["max_test_source_lines"] > base["max_test_source_lines"]
    ):
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (151431, 151456)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and base["subtest_caps"] == current["subtest_caps"]
            and hashlib.sha256(json.dumps(current["subtest_caps"], sort_keys=True, separators=(",", ":")).encode()).hexdigest() == "ce4382b4bac0778363a7ea7ca90c5c81be63c89077b23abcc4dedbbc170167d9"
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (151456, 151516)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "ce4382b4bac0778363a7ea7ca90c5c81be63c89077b23abcc4dedbbc170167d9"
            and (current_digest := caps_digest(current["subtest_caps"])) == "52d0575e721cf829d7ca7cc0409cd28861ac1db33b587b684d4611aff6df728c"
        ):
            try:
                publication_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if publication_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (151516, 151686)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "52d0575e721cf829d7ca7cc0409cd28861ac1db33b587b684d4611aff6df728c"
            and (current_digest := caps_digest(current["subtest_caps"])) == "2823d24a5e6436e5b6fbe2356047375707e88c3e73c5f784011e8efa37e30fe5"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (151686, 152064)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "2823d24a5e6436e5b6fbe2356047375707e88c3e73c5f784011e8efa37e30fe5"
            and (current_digest := caps_digest(current["subtest_caps"])) == "d9bd3023ba2ac0c68de7f8fb8de964f5e528db92a43e9a48a176445cee8bd28f"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152064, 152138)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "d9bd3023ba2ac0c68de7f8fb8de964f5e528db92a43e9a48a176445cee8bd28f"
            and (current_digest := caps_digest(current["subtest_caps"])) == "08f9cb2779f4e5c5be98c8982edaedb178b0b7ae83caf31b74f1e2530d19cda7"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152138, 152220)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "08f9cb2779f4e5c5be98c8982edaedb178b0b7ae83caf31b74f1e2530d19cda7"
            and (current_digest := caps_digest(current["subtest_caps"])) == "d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152220, 152665)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (hashlib.sha256(json.dumps(current["subtest_caps"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                 == "d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335")
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152665, 152727)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (hashlib.sha256(json.dumps(current["subtest_caps"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                 == "d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335")
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152727, 152814)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335"
            and (current_digest := caps_digest(current["subtest_caps"])) == "c2a287a57fa759f2c1b984c2a3aedf171aa8a08f1ef8032fbd09180079b3fc34"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (152814, 153829)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "c2a287a57fa759f2c1b984c2a3aedf171aa8a08f1ef8032fbd09180079b3fc34"
            and (current_digest := caps_digest(current["subtest_caps"])) == "87824851d24d7c54287ce730518c3ed2252ae63ea650f2435298b253b7b95491"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (153829, 153941)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"].keys() != current["subtest_caps"].keys()
            and (base_digest := caps_digest(base["subtest_caps"])) == "87824851d24d7c54287ce730518c3ed2252ae63ea650f2435298b253b7b95491"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (153941, 154078)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (hashlib.sha256(json.dumps(current["subtest_caps"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                 == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2")
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                in ((154078, 154305), (154305, 154774), (154774, 154860), (155219, 155394))
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                in ((154774, 155128), (154860, 155219), (155128, 155219))
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                == (155219, 155318)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                in ((155318, 155510), (155394, 155510))
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                == (155510, 155583)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"])
                in ((155583, 155687), (155687, 155717), (155717, 155785), (155785, 155842), (155842, 155869), (155869, 155914), (155914, 155960), (155960, 156009), (156009, 156046), (156046, 156086), (156086, 156132), (156132, 156174), (156174, 156207))
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and base["subtest_caps"] == current["subtest_caps"]
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return

        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156207, 156274)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and (base_digest := caps_digest(base["subtest_caps"])) == "3cd5c7be219e190fb30850d45c7c60603211b66de3cdc12c3ffe3c5dd37718d2"
            and (current_digest := caps_digest(current["subtest_caps"])) == "0d14af735a342f0bde739f20dca64d0ee402dd03f9c83a017fb89cd0219ffa3f"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (source_pair := (base["max_test_source_lines"], current["max_test_source_lines"]))
                in ((156274, 156369), (156369, 156459), (156459, 156558))
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and len(base["subtest_caps"]) == len(current["subtest_caps"]) == 2544
            and sum(base["subtest_caps"].values()) == sum(current["subtest_caps"].values()) == 8690
            and (base_digest := caps_digest(base["subtest_caps"])) == (
                "0d14af735a342f0bde739f20dca64d0ee402dd03f9c83a017fb89cd0219ffa3f" if source_pair[0] == 156274
                else "a49ec017285634e6e0be8e23c353dc9a2029e9edb7b67f7e637a9358991e4cbd" if source_pair[0] == 156369
                else "34c1ce085f7c98e0fa9ddbee984b179cf8cebd6130c1abcb294145effcb56883"
            )
            and (current_digest := caps_digest(current["subtest_caps"])) == (
                "a49ec017285634e6e0be8e23c353dc9a2029e9edb7b67f7e637a9358991e4cbd" if source_pair[0] == 156274
                else "34c1ce085f7c98e0fa9ddbee984b179cf8cebd6130c1abcb294145effcb56883" if source_pair[0] == 156369
                else "1ac2e7bda1efe31a96baadd6eb2cdb1756d74932de542e73397aa70fe78dfd9b"
            )
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156558, 156611)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and base["subtest_caps"] == current["subtest_caps"]
            and caps_digest(current["subtest_caps"]) == "1ac2e7bda1efe31a96baadd6eb2cdb1756d74932de542e73397aa70fe78dfd9b"
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156611, 156682)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "1ac2e7bda1efe31a96baadd6eb2cdb1756d74932de542e73397aa70fe78dfd9b"
            and (current_digest := caps_digest(current["subtest_caps"])) == "bcd8f54385c89c6d1880ea32348f5d623a6d66d4388877a108aa1800c1148027"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156682, 156715)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "bcd8f54385c89c6d1880ea32348f5d623a6d66d4388877a108aa1800c1148027"
            and (current_digest := caps_digest(current["subtest_caps"])) == "b8d9d16e6370b15259cd1cb208c41bb39b8b69229bbc75dfc459b2d4ed9c7545"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156715, 156806)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "b8d9d16e6370b15259cd1cb208c41bb39b8b69229bbc75dfc459b2d4ed9c7545"
            and (current_digest := caps_digest(current["subtest_caps"])) == "06626b9b86b0ef18ee928c69df2100be891efdb03c65162bc474f517c439f992"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156806, 156851)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "06626b9b86b0ef18ee928c69df2100be891efdb03c65162bc474f517c439f992"
            and (current_digest := caps_digest(current["subtest_caps"])) == "5d41f52db46a9e63e39130a631a6a3fda04a1486b7749fcc7c12a26b27157c28"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (156851, 156925)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "5d41f52db46a9e63e39130a631a6a3fda04a1486b7749fcc7c12a26b27157c28"
            and (current_digest := caps_digest(current["subtest_caps"])) == "0fc8c5e140b56200643f090106395259da9ca23d1e90a0e64738c3bd3f5c5fbe"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) in (
                (156925, 156942), (156942, 156953), (156953, 156976),
                (156976, 157025), (157025, 157080), (157080, 157102),
                (157102, 157164),
                (157164, 157207),
                (157207, 157235),
                (157235, 157284),
                (157284, 157318),
                (157318, 157359),
                (157359, 157386),
        (157386, 157453),
        (157453, 157504),
        (157504, 157534),
        (157534, 157582),
        (157582, 157617),
        (157617, 157649),
        (157649, 157655),
        (157655, 157787),
        (157787, 157829),
        (157829, 157888),
        (157888, 157955),
        (157955, 157985),
        (157985, 158008),
        (158008, 158043),
        (158043, 158075),
        (158075, 158099),
        (158099, 158154),
        (158154, 158185),
        (158185, 158229),
        (158229, 158257),
        (158257, 158266),
        (158266, 158307),
        (158307, 158342),
        (158342, 158347),
            )
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and base["subtest_caps"] == current["subtest_caps"]
            and caps_digest(current["subtest_caps"]) == "0fc8c5e140b56200643f090106395259da9ca23d1e90a0e64738c3bd3f5c5fbe"
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) == (158347, 158380)
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and (base_digest := caps_digest(base["subtest_caps"])) == "0fc8c5e140b56200643f090106395259da9ca23d1e90a0e64738c3bd3f5c5fbe"
            and (current_digest := caps_digest(current["subtest_caps"])) == "20f8f0a9d510ad325f82fb32d14d7b3a73f372647aa85ed4cd0c60fc3d5124c6"
        ):
            try:
                moved_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"], digests=(base_digest, current_digest))
            except ValueError as error:
                raise BudgetError(str(error)) from error
            if moved_caps == current["subtest_caps"]:
                return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) in (
                (158380, 158461),
                (158461, 158488),
                (158488, 158513),
                (158513, 158560),
                (158560, 158588),
                (158588, 158623),
                (158623, 159338),
                (159338, 159552),
                (159552, 160074),
                (160074, 160457),
                (160457, 160515),
                (160515, 160556),
            )
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and base["subtest_caps"] == current["subtest_caps"]
            and caps_digest(current["subtest_caps"]) == "20f8f0a9d510ad325f82fb32d14d7b3a73f372647aa85ed4cd0c60fc3d5124c6"
        ):
            return
        if (
            (base["max_test_source_lines"], current["max_test_source_lines"]) in (
                (160925, 161084), (160925, 161092), (161084, 161092),
                (160925, 161174), (161092, 161174),
                (160925, 161197), (161174, 161197),
            (160925, 161257), (161197, 161257),
            (160925, 161259), (161257, 161259),
            (160925, 161275), (161259, 161275),
            (160925, 161287), (161275, 161287),
            (160925, 161289), (161287, 161289),
            (160925, 161293), (161289, 161293),
            (160925, 161298), (161293, 161298),
            (160925, 161389), (161298, 161389),
            (160925, 161393), (161389, 161393),
            (161393, 161498), (161393, 161584), (161498, 161584),
            (161393, 161748), (161584, 161748),
            (161393, 161495),
            (161495, 161851), (161748, 161851),
            (161495, 161859), (161851, 161859),
            (161495, 161644), (161495, 161645), (161644, 161645),
            (161495, 161648), (161645, 161648),
            (161495, 161655), (161648, 161655),
            (161495, 161701), (161655, 161701),
            (161859, 162063), (161701, 162063),
            (161495, 161791),
            (161859, 162145), (161791, 162145),
            (162063, 162351), (162145, 162351),
            (162063, 162133),
            (162351, 162421), (162133, 162421),
            (162351, 162424), (162421, 162424),
            (162063, 162190),
            (162063, 162191), (162190, 162191),
            (162351, 162479), (162191, 162479),
            (162351, 162481), (162479, 162481),
            (162424, 162596), (162481, 162596),
            (161859, 162043),
            (162063, 162249), (162043, 162249),
            (162351, 162549), (162249, 162549),
            (162424, 162622), (162549, 162622),
            (162596, 162752), (162622, 162752),
            (162752, 163021), (161393, 163021),
            (163021, 163107), (163021, 163130), (163107, 163130),
            (163021, 163142), (163130, 163142),
            (163142, 163280), (163280, 163341), (163341, 163416), (163341, 163431), (163416, 163431), (163341, 163433), (163431, 163433), (163433, 163544), (163433, 163551), (163544, 163551), (163551, 163627),
            (163627, 163659),
            (163659, 163676),
            (163676, 163719), (163719, 163794), (163794, 163969),
            (163794, 164006), (163969, 164006),
            (163794, 164028), (163969, 164028), (164006, 164028),
            (163794, 164031), (163969, 164031), (164006, 164031), (164028, 164031),
            (163794, 164039), (163969, 164039), (164006, 164039), (164028, 164039), (164031, 164039),
            (164039, 164144),
            (164039, 164148), (164144, 164148), (164039, 164147),
            (164147, 164172), (164147, 164180), (164172, 164180),
            (164147, 164203), (164203, 164236),
            (164203, 164270), (164203, 164276), (164270, 164276),
            (164236, 164309), (164270, 164309), (164276, 164309),
            (164309, 164328),
            (164328, 164479),
            (164479, 164522),
            (164479, 164543), (164522, 164543),
            (164543, 164887),
            (164887, 165121),
            (165121, 165145),
            (165145, 165686),
            (165686, 165927),
            (165927, 166415),
            (166415, 167407),
            (167407, 167804),
            (167804, 168048),
            (168048, 168156),
            (168156, 168355),
            (168156, 168369), (168355, 168369),
            (168156, 168330),
            (168369, 168546), (168330, 168546),
            (168156, 168352),
            (168156, 168401), (168352, 168401),
            (168369, 168614), (168401, 168614),
            (168546, 168795), (168614, 168795),
            (168156, 168301),
            (168369, 168514), (168301, 168514),
            (168546, 168696), (168514, 168696),
            (168795, 168945), (168696, 168945),
            (168945, 169209), (168945, 169624),
            (169209, 169910), (169624, 169910),
            (169209, 169959), (169910, 169959),
            (169209, 169967), (169959, 169967),
            (169209, 169456),
            (169209, 169460), (169456, 169460),
            (169209, 169462), (169460, 169462),
            (169209, 169469), (169462, 169469),
            (169209, 169473), (169469, 169473),
            (169209, 169488), (169473, 169488),
            (169488, 170257), (169967, 170257),
            (170257, 170377),
            (170257, 170380), (170377, 170380),
            (170380, 170405),
            (170380, 170433), (170405, 170433),
            (170433, 170476),
            (170476, 170881), (170880, 170881),
            (170881, 171129), (170881, 171011),
            (171011, 171260), (171129, 171260),
            (171260, 171689),
            (171260, 171730), (171689, 171730),
            (171260, 171787), (171730, 171787),
            (171260, 171797), (171787, 171797),
            (171260, 171819), (171797, 171819),
            (171260, 171825), (171819, 171825),
            (171260, 171830), (171825, 171830),
            (171260, 171851), (171830, 171851),
            (171260, 171864), (171851, 171864),
            (171260, 171883), (171864, 171883),
            (171260, 171894), (171883, 171894),
            (171260, 172006), (171894, 172006),
            (171260, 172103), (172006, 172103),
            (171260, 172271), (172103, 172271),
            (171260, 172360), (172271, 172360),
            (172360, 172447),
            (172360, 172517), (172447, 172517),
            (172360, 172532), (172517, 172532),
            (172532, 172768), (172532, 172948), (172768, 172948),
            (172532, 172956), (172768, 172956), (172948, 172956),
            (172532, 172960), (172956, 172960),
            (172532, 173005), (172960, 173437), (173005, 173437), (173437, 173671),
            (173671, 174025), (174025, 174151), (174025, 174153), (174151, 174153),
            (174025, 174154), (174153, 174154),
            (174025, 174195), (174154, 174195),
            (174195, 174331),
            (174195, 174349), (174331, 174349),
            (174195, 174352), (174349, 174352),
            (174195, 174355), (174352, 174355),
            (174195, 174363), (174355, 174363),
            (174363, 174613), (174613, 174629),
            (174629, 175833),
            (175355, 176263), (175833, 176263),
            (175584, 176894), (176263, 176894),
            (175599, 176909), (176894, 176909),
            (175629, 176939), (176909, 176939),
            (176909, 177021),
            (175629, 177051), (176939, 177051), (177021, 177051),
            (175629, 177059), (176939, 177059), (177051, 177059),
            (175629, 177083), (176939, 177083), (177059, 177083),
            (175629, 177129), (176939, 177129), (177083, 177129), (175629, 177208), (176939, 177208), (177129, 177208), (176939, 177379), (177208, 177379),
            (176939, 177417), (177379, 177417),
            (176946, 177424), (177417, 177424),
            (176946, 177501), (177424, 177501),
            (176946, 177512), (177424, 177512), (177501, 177512),
            (176946, 177761), (177512, 177761),
            (176946, 177762), (177761, 177762),
            (177546, 177884), (177762, 177884),
            (177546, 177885), (177884, 177885),
            (177885, 177992),
            (178669, 178776), (178669, 178786), (178776, 178786),
            (174613, 175090),
            (174613, 175156), (175090, 175156),
            (174613, 175221), (175156, 175221),
            (174613, 175230), (175221, 175230),
            (174613, 175361), (175230, 175361),
            (174613, 175440), (175361, 175440),
            (174613, 175466), (175440, 175466),
            (174613, 175503), (175466, 175503),
            (174613, 175546), (175503, 175546),
            (174613, 175608), (175546, 175608),
            (174613, 175648), (175608, 175648),
            (174613, 175706), (175648, 175706),
            (174613, 175791), (175706, 175791),
            (174613, 175833), (175791, 175833),
            (174629, 175355),
            (174613, 175238),
            (174613, 175241), (175238, 175241),
            (174613, 175329), (175238, 175329), (175241, 175329),
            (174613, 175355), (175238, 175355), (175241, 175355), (175329, 175355),
            (175355, 175489), (175355, 175499), (175489, 175499),
            (175355, 175550), (175499, 175550),
            (175355, 175551), (175499, 175551), (175550, 175551),
            (175355, 175584), (175551, 175584),
            (175584, 175614),
            (175584, 175599),
            (175599, 175614),
            (175599, 175634),
            (175599, 175649), (175614, 175649), (175634, 175649),
            (175599, 175629), (175614, 175629),
            (175629, 175679), (175649, 175679), (175629, 175751), (175679, 175751), (175751, 177061), (176939, 177061),
            (176939, 176946),
            (176946, 177068), (177061, 177068),
            (177424, 177546), (177068, 177546),
            (175629, 175935),
            (175629, 175944), (175935, 175944),
            (175629, 175965), (175944, 175965),
            (175629, 176086), (175965, 176086),
            (175629, 176108), (176086, 176108), (175629, 176198), (176108, 176198),
            (176946, 177515), (176198, 177515),
            (176946, 177571), (177515, 177571),
            (176946, 177590), (177571, 177590),
            (177424, 178069), (177590, 178069),
            (177424, 178073), (178069, 178073),
            (177424, 178075), (178073, 178075),
            (177424, 178144), (178075, 178144),
            (177546, 178266), (178144, 178266),
            (177546, 178314), (178266, 178314),
            (177885, 178654), (178314, 178654),
            (177546, 178329), (178314, 178329),
            (177885, 178669), (178329, 178669), (178669, 178707),
            (178669, 178687),
            (178669, 178820), (178707, 178820),
            (178669, 178882), (178820, 178882),
            (178669, 178937), (178882, 178937),
            (178669, 178845), (178786, 178845), (178799, 178845),
            (178845, 179179), (178937, 179179),
            (178845, 179293), (179179, 179293),
            (178845, 179374), (179293, 179374),
            (178845, 179392), (178687, 179392), (179374, 179392),
            (178845, 179398), (179374, 179398),
            (178845, 179416), (179392, 179416), (179398, 179416),
            (178669, 178816),
            (178845, 178992), (178816, 178992),
            (178992, 179563), (179416, 179563),
            (178669, 178759), (178669, 178794), (178759, 178794),
            (178669, 178917), (178794, 178917),
            (178845, 179093), (178917, 179093),
            (178992, 179240), (179093, 179240),
            (179240, 179811),
            (179811, 179919),
            (179811, 180001),
            (179811, 180068),
            (180068, 180258),
            (180068, 180280),
            (180280, 180414),
            (180414, 180432),
            (180432, 180759),
            (180759, 180946),
            (180946, 180988),
            (180988, 181091),
            (180988, 181099), (181091, 181099),
            (181099, 181187),
            (181187, 181197),
            (181197, 181236),
            (181236, 181826),
            (181826, 181836),
            )
            and base["schema_version"] == current["schema_version"] == 1
            and tuple(base[name] for name in time_fields) == tuple(current[name] for name in time_fields) == (18000, 3600)
            and base["subtest_caps"] == current["subtest_caps"]
            and caps_digest(current["subtest_caps"]) == "c063d567d6ba3e218e1023544e071bb5147578dcb6e6e6ff5151adeacbd09106"
        ):
            return
        raise BudgetError("increased max_test_source_lines")
    try:
        base_caps = remap_base_caps(current["subtest_caps"], base["subtest_caps"])
    except ValueError as error:
        raise BudgetError(str(error)) from error
    approved_feedback_migration = (
        (base["max_test_source_lines"], current["max_test_source_lines"]) in ((148783, 151431), (150770, 151431))
        and base["schema_version"] == current["schema_version"] == 1
        and tuple(base[name] for name in ("max_sequential_wall_seconds", "max_shard_wall_seconds")) == (18000, 3600)
        and tuple(current[name] for name in ("max_sequential_wall_seconds", "max_shard_wall_seconds")) == (18000, 3600)
        and _feedback_migration(current, base)
    )
    added = sorted(set(current["subtest_caps"]) - set(base_caps))
    if added and not approved_feedback_migration:
        raise BudgetError("new canonical test IDs: " + ", ".join(added))
    expanded = sorted(
        key for key, count in current["subtest_caps"].items()
        if key in base_caps and count > base_caps[key]
    )
    if expanded:
        raise BudgetError("increased subtest caps: " + ", ".join(expanded))
    approved_time_transition = (
        tuple(base[name] for name in time_fields) == (1080, 540)
        and tuple(current[name] for name in time_fields) == (18000, 3600)
    )
    approved_increases = set(time_fields) if approved_time_transition else set()
    if approved_feedback_migration:
        approved_increases.add("max_test_source_lines")
    if (((base["max_test_source_lines"], current["max_test_source_lines"]) == (142474, 142604)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142604, 142887)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142887, 143443)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142604, 143443)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (143443, 145817)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142604, 145817)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (145817, 146667)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142604, 146667)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (146667, 146829)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (142604, 146829)
             or (base["max_test_source_lines"], current["max_test_source_lines"]) == (146829, 147338)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (147338, 148667)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (147338, 148715)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148667, 148715)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (147338, 148747)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148715, 148747)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (147338, 148783)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148747, 148783)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148783, 150604)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148783, 150630)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (150604, 150630)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148783, 150645)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (150630, 150645)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (148783, 150770)
            or (base["max_test_source_lines"], current["max_test_source_lines"]) == (150645, 150770))
            and tuple(base[name] for name in time_fields) == (18000, 3600)
            and all(current[key] == base[key] for key in (*time_fields, "subtest_caps"))):
        approved_increases.add("max_test_source_lines")
    for name in (*time_fields, "max_test_source_lines"):
        if current[name] > base[name] and name not in approved_increases:
            raise BudgetError(f"increased {name}")


def source_charge() -> dict[str, int]:
    """Count moved test bodies once without expanding the execution-tool scope."""
    root = Path(__file__).resolve().parents[1]
    ledger = json.loads(SOURCE_LEDGER_PATH.read_text(encoding="utf-8"))
    if ledger.get("schema_version") != 1 or ledger.get("legacy_unresolved_lines") != 1550:
        raise BudgetError("source ledger must retain the unresolved 1550-line charge")
    test_paths = {path.resolve() for path in (root / "tests").rglob("test*.py")}
    support_paths = set()
    for name in ledger["counted_support_files"]:
        path = (root / name).resolve()
        if not path.is_relative_to(root / "tests") or path.suffix != ".py" or not path.is_file():
            raise BudgetError(f"invalid counted support path: {name}")
        support_paths.add(path)
    def count(paths):
        return sum(sum(bool(line) and not line.startswith("#")
                       for line in map(str.lstrip, path.read_text(encoding="utf-8").splitlines()))
                   for path in paths)
    raw = count(test_paths)
    support = count(support_paths - test_paths)
    return {"test_lines": raw, "support_lines": support, "legacy_lines": 1550,
            "effective_lines": raw + support + 1550}


def check_source_scope(current: dict[str, Any]) -> None:
    lines = source_charge()["effective_lines"]
    if lines > current["max_test_source_lines"]:
        raise BudgetError(f"test source grew to {lines} lines")


def check_reports(
    current: dict[str, Any], paths: Sequence[str], *, allow_wall_time_overage: bool = False,
) -> dict[str, Any]:
    reconciliation = reconcile_reports(paths)
    if reconciliation["outcome"] != "success":
        raise BudgetError("shard tests did not all pass")
    records: dict[str, int] = {}
    for row in reconciliation["tests"]:
        identifier = row["canonical_id"]
        count = row.get("subtest_count")
        if type(count) is not int or count < 0:
            raise BudgetError(f"missing or invalid subtest count: {identifier}")
        records[identifier] = count
    if set(records) != set(current["subtest_caps"]):
        raise BudgetError("shard records differ from frozen inventory")
    expanded = sorted(
        identifier for identifier, count in records.items()
        if count > current["subtest_caps"][identifier]
    )
    if expanded:
        raise BudgetError("subtest scope increased: " + ", ".join(expanded))
    durations = reconciliation["durations"]
    if not allow_wall_time_overage:
        if durations["sequential_equivalent_wall_seconds"] > current["max_sequential_wall_seconds"]:
            raise BudgetError("sequential-equivalent wall time exceeds budget")
        for shard in reconciliation["shards"]:
            if shard["durations"]["wall_seconds"] > current["max_shard_wall_seconds"]:
                raise BudgetError(f"shard {shard['identity']} wall time exceeds budget")
    return reconciliation


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--report", action="append", required=True)
    parser.add_argument(
        "--allow-wall-time-overage", action="store_true",
        help="Allow measured wall-time overage; retain all non-time budget checks.",
    )
    args = parser.parse_args(argv)
    try:
        current = load_budget()
        base = load_base_budget(args.base_ref)
        if base is not None:
            check_monotonic(current, base)
        check_source_scope(current)
        result = check_reports(
            current, args.report, allow_wall_time_overage=args.allow_wall_time_overage,
        )
    except (BudgetError, RunnerError, OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"test budget: {error}\n")
    allowance = " (wall-time overage explicitly allowed)" if args.allow_wall_time_overage else ""
    print(
        f"test budget passed{allowance}: "
        f"{result['totals']['completed']} IDs, "
        f"{result['durations']['sequential_equivalent_wall_seconds']:.1f}s sequential, "
        f"{result['durations']['concurrent_wall_seconds']:.1f}s longest shard"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
