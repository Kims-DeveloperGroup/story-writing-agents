"""Source-qualified package relocation kept separate from historical fixture stages."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

HISTORICAL_BUDGET_PATH = Path(__file__).parent / "fixtures/test_budget_before_package_shards_v1.json"
RECEIPT_PATH = Path(__file__).parent / "fixtures/test_package_moves_v1.json"
RECEIPT_DIGEST = "b1072ace9746fddd77c6538b2c5d08b3fe960e711f8d443464059db35117448a"
BASE_CAPS_DIGEST = "20f8f0a9d510ad325f82fb32d14d7b3a73f372647aa85ed4cd0c60fc3d5124c6"
PACKAGE_CAPS_DIGEST = "c063d567d6ba3e218e1023544e071bb5147578dcb6e6e6ff5151adeacbd09106"
HISTORICAL_SOURCE_LIMIT = 160556


def digest(caps: dict[str, int]) -> str:
    return sha256(json.dumps(caps, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def moves() -> tuple[tuple[str, str, int], ...]:
    raw = RECEIPT_PATH.read_bytes()
    if sha256(raw).hexdigest() != RECEIPT_DIGEST:
        raise ValueError("package move receipt differs from approved source")
    return tuple(
        (row["old_id"], row["new_id"], row["subtest_cap"])
        for row in json.loads(raw)["moves"]
    )


def original_package_caps(caps: dict[str, int]) -> dict[str, int]:
    """Reverse the approved, cap-preserving package relocations."""
    changes = moves()
    if not any(new in caps for _, new, _ in changes):
        return caps
    result = dict(caps)
    for old, new, cap in changes:
        if result.get(new) != cap or old in result:
            raise ValueError("package move does not match its old and new source caps")
        result[old] = result.pop(new)
    return dict(sorted(result.items()))


def matches_package_transition(current: dict, base: dict, *, source_limit: int) -> bool:
    return (
        base["max_test_source_lines"] == HISTORICAL_SOURCE_LIMIT
        and current["max_test_source_lines"] == source_limit
        and current["schema_version"] == base["schema_version"] == 1
        and current["max_sequential_wall_seconds"] == base["max_sequential_wall_seconds"] == 18000
        and current["max_shard_wall_seconds"] == base["max_shard_wall_seconds"] == 3600
        and digest(base["subtest_caps"]) == BASE_CAPS_DIGEST
        and digest(current["subtest_caps"]) == PACKAGE_CAPS_DIGEST
        and original_package_caps(current["subtest_caps"]) == base["subtest_caps"]
    )
