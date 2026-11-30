"""Source-qualified package relocation kept separate from historical fixture stages."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

RECEIPT_PATH = Path(__file__).parent / "fixtures/test_package_moves_v1.json"
RECEIPT_DIGEST = "c0e47a4b38223a442c6cc67592fc06ab608c2d3bcfffa910804af3554dfe75d5"
BASE_CAPS_DIGEST = "20f8f0a9d510ad325f82fb32d14d7b3a73f372647aa85ed4cd0c60fc3d5124c6"
PACKAGE_CAPS_DIGEST = "0996119abdd6699570e187d3e1743e31710f02f6fde7eefba3e0ea2e4d812584"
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
    """Project the package relocation back to the keys used by historical witnesses."""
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
