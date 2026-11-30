"""Package ownership and conservative selection for a pinned validation tree."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import unittest

from .collection import canonicalize
from .contracts import CanonicalInventory, PolicySelection, RunnerError
from .evidence import manifest


ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = "tests/fixtures/test_package_shards_v1.json"
INVENTORY = "tests/fixtures/test_budget_v1.json"
KEY = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){0,2}")
GLOBAL_PATHS = {
    CATALOGUE, "pyproject.toml", "uv.lock", "MANIFEST.in", ".gitmodules",
    "tests/suite_policy.py", "tests/suite_budget.py", "TEST_POLICY.md",
    ".github/workflows/pr-validation.yml", ".github/scripts/package_shard_campaign.py",
    ".github/scripts/package_shard_evidence.py", ".github/scripts/package_shard_workflow.py",
}
VALUE_ASSERTIONS = {
    "assertEqual", "assertNotEqual", "assertTrue", "assertFalse", "assertIs", "assertIsNot",
    "assertIsNone", "assertIsNotNone", "assertIn", "assertNotIn", "assertGreater", "assertGreaterEqual",
    "assertLess", "assertLessEqual", "assertAlmostEqual", "assertNotAlmostEqual", "assertCountEqual",
    "assertListEqual", "assertTupleEqual", "assertSetEqual", "assertDictEqual", "assertMultiLineEqual",
}


@dataclass(frozen=True)
class PackageCatalogue:
    packages: dict[str, tuple[str, ...]]
    owners: dict[str, str]
    shared: dict[str, tuple[str, ...]]
    digest: str

    def cases(self, inventory: CanonicalInventory) -> dict[str, tuple[str, ...]]:
        cases: dict[str, list[str]] = {package: [] for package in self.packages}
        for identifier in inventory.ids:
            parent = identifier.rsplit(".", 3)[0]
            if parent.startswith("tests.") and parent[6:] in cases:
                cases[parent[6:]].append(identifier)
        if any(not identifiers for identifiers in cases.values()):
            raise RunnerError("every registered package shard must contain cases")
        return {package: tuple(identifiers) for package, identifiers in cases.items()}


def package_path(package: str) -> str:
    return "tests/" + package.replace(".", "/")


def path_matches(path: str, scope: str) -> bool:
    return path.startswith(scope) if scope.endswith("/") else path == scope


def valid_scope(scope: object) -> bool:
    if not isinstance(scope, str) or not scope or "\\" in scope or "\x00" in scope:
        return False
    path = PurePosixPath(scope)
    return (
        not path.is_absolute()
        and path.as_posix() not in (".", "..")
        and ".." not in path.parts
        and path.as_posix() == scope.removesuffix("/")
    )


def unique_object(entries: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(entries)
    if len(result) != len(entries):
        raise RunnerError("duplicate package shard catalogue key")
    return result


def decode_catalogue(raw: bytes) -> PackageCatalogue:
    try:
        data = json.loads(raw, object_pairs_hook=unique_object)
    except (ValueError, UnicodeError) as error:
        raise RunnerError(f"invalid package shard catalogue: {error}") from error
    if not isinstance(data, dict) or set(data) != {"schema_version", "packages", "shared_inputs"}:
        raise RunnerError("invalid package shard catalogue fields")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise RunnerError("unknown package shard catalogue version")
    packages = data["packages"]
    shared = data["shared_inputs"]
    if not isinstance(packages, dict) or not packages or not isinstance(shared, dict):
        raise RunnerError("package shard catalogue must declare packages and shared inputs")
    owners: dict[str, str] = {}
    for package, scopes in sorted(packages.items()):
        if not KEY.fullmatch(package) or not isinstance(scopes, list):
            raise RunnerError(f"invalid leaf package: {package}")
        if any(not valid_scope(scope) for scope in scopes):
            raise RunnerError(f"invalid change scope for {package}")
        for scope in (package_path(package) + "/", *scopes):
            if scope in owners:
                raise RunnerError(f"duplicate package change scope: {scope}")
            owners[scope] = package
    for scope, consumers in shared.items():
        if (
            not valid_scope(scope) or not isinstance(consumers, list) or not consumers
            or any(not isinstance(name, str) or name not in packages for name in consumers)
            or len(set(consumers)) != len(consumers)
        ):
            raise RunnerError(f"invalid shared input: {scope}")
    scopes = sorted(set(owners) | set(shared))
    for index, scope in enumerate(scopes):
        if scope in owners and scope in shared:
            raise RunnerError(f"change scope is both shared and owned: {scope}")
        if any(
            path_matches(other.removesuffix("/"), scope)
            or path_matches(scope.removesuffix("/"), other)
            or scope.removesuffix("/") == other.removesuffix("/")
            for other in scopes[index + 1:]
        ):
            raise RunnerError(f"overlapping package change scope: {scope}")
    return PackageCatalogue(
        {key: tuple(scopes) for key, scopes in sorted(packages.items())},
        owners,
        {key: tuple(sorted(value)) for key, value in sorted(shared.items())},
        "sha256:" + sha256(raw).hexdigest(),
    )


def load_catalogue() -> PackageCatalogue:
    return decode_catalogue((ROOT / CATALOGUE).read_bytes())


def package_selection(inventory: CanonicalInventory, package: str, *, run: bool) -> PolicySelection:
    catalogue = load_catalogue()
    assignment = catalogue.cases(inventory)
    if package not in assignment:
        raise RunnerError(f"unknown package shard: {package}")
    expected = assignment[package]
    if run:
        loader = unittest.TestLoader()
        suite = loader.discover(str(ROOT / package_path(package)), top_level_dir=str(ROOT))
        selection = canonicalize(suite, loader_errors=loader.errors)
        if selection.ids != expected:
            raise RunnerError(f"package shard {package} differs from the frozen inventory")
    else:
        selection = CanonicalInventory(expected)
    return PolicySelection(selection, {
        "selection": {"tiers": [], "shard": None, "package_shard": package},
        "collection_provenance": {
            "kind": "package_discovery" if run else "targeted",
            "canonical_basis": "frozen_inventory", "fresh_full_discovery": False,
        },
        "package_catalogue_digest": catalogue.digest,
    })


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True)
    if result.returncode:
        raise RunnerError(f"cannot inspect validation tree: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def pinned_commit(root: Path, ref: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def versioned_catalogue(root: Path, commit: str) -> PackageCatalogue | None:
    if not git(root, "ls-tree", "-z", commit, "--", CATALOGUE):
        return None
    return decode_catalogue(git(root, "show", f"{commit}:{CATALOGUE}"))


def versioned_inventory(root: Path, commit: str) -> CanonicalInventory:
    try:
        caps = json.loads(git(root, "show", f"{commit}:{INVENTORY}"))["subtest_caps"]
    except (KeyError, TypeError, ValueError) as error:
        raise RunnerError("invalid validation-tree test inventory") from error
    if not isinstance(caps, dict) or not caps or any(
        not key.startswith("tests.") or type(cap) is not int or cap < 0
        for key, cap in caps.items()
    ):
        raise RunnerError("invalid validation-tree test inventory")
    return CanonicalInventory(tuple(sorted(caps)))


def changes(root: Path, base: str, checkout: str) -> list[dict[str, str]]:
    raw = git(root, "diff", "--no-ext-diff", "--name-status", "-z", "--find-renames", base, checkout, "--")
    fields = iter(raw.split(b"\x00")[:-1])
    result = []
    for status in fields:
        path = next(fields).decode(errors="surrogateescape")
        kind = status.decode()
        row = {"status": kind, "path": path}
        if kind.startswith(("R", "C")):
            row = {"status": kind, "old_path": path, "path": next(fields).decode(errors="surrogateescape")}
        result.append(row)
    return result


def change_owner(catalogue: PackageCatalogue | None, path: str) -> str | None:
    if catalogue is None:
        return None
    return next((owner for scope, owner in catalogue.owners.items() if path_matches(path, scope)), None)


def global_change(path: str) -> bool:
    return path in GLOBAL_PATHS or path.startswith(("tests/runner/", "tests/local_ci", "vendor/"))


def assertion_value(node: ast.expr) -> ast.expr:
    # Leave lookup strings and expressions that could acquire fixture inputs intact.
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bytes) or (
            isinstance(node.value, str) and any(mark in node.value for mark in ("/", "\\", "."))
        ):
            return node
        return ast.Constant(value=None)
    if isinstance(node, ast.Compare):
        node.left = assertion_value(node.left)
        node.comparators = [assertion_value(value) for value in node.comparators]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.BoolOp)):
        values = node.values if isinstance(node, ast.BoolOp) else node.elts
        values[:] = [assertion_value(value) for value in values]
    return node


def normalize_assertions(node: ast.AST) -> None:
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return
    if isinstance(node, ast.Assert):
        node.test = assertion_value(node.test)
        if node.msg is not None:
            node.msg = assertion_value(node.msg)
        return
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        call = node.value
        if (
            isinstance(call.func, ast.Attribute) and call.func.attr in VALUE_ASSERTIONS
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "self"
        ):
            call.args = [assertion_value(value) for value in call.args]
            for keyword in call.keywords:
                if keyword.arg == "msg":
                    keyword.value = assertion_value(keyword.value)
        return
    for child in ast.iter_child_nodes(node):
        normalize_assertions(child)


def private_test_shape(
    root: Path, commit: str, path: str, methods: set[tuple[str, str]],
) -> tuple[bytes, str] | None:
    entry = git(root, "--literal-pathspecs", "ls-tree", "-z", commit, "--", path)
    mode = entry.split(b" ", 1)[0]
    if mode not in (b"100644", b"100755"):
        return None
    try:
        module = ast.parse(git(root, "show", f"{commit}:{path}"))
    except (SyntaxError, ValueError):
        return None
    for cls in module.body:
        if isinstance(cls, ast.ClassDef):
            for method in cls.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and (cls.name, method.name) in methods:
                    for statement in method.body:
                        normalize_assertions(statement)
    return mode, ast.dump(module)


def private_test_change(root: Path, base: str, checkout: str, path: str, methods: set[tuple[str, str]]) -> bool:
    prior = private_test_shape(root, base, path, methods)
    return prior is not None and prior == private_test_shape(root, checkout, path, methods)


def plan_shards(base_ref: str, checkout_ref: str, *, root: Path = ROOT) -> dict[str, object]:
    base = pinned_commit(root, base_ref)
    checkout = pinned_commit(root, checkout_ref)
    tree = git(root, "rev-parse", checkout + "^{tree}").decode().strip()
    before = versioned_catalogue(root, base)
    catalogue = versioned_catalogue(root, checkout)
    if catalogue is None:
        raise RunnerError("validation tree has no package shard catalogue")
    inventory = versioned_inventory(root, checkout)
    assignments = catalogue.cases(inventory)
    modules: dict[str, set[tuple[str, str]]] = {}
    for ids in assignments.values():
        for identifier in ids:
            module, cls, method = identifier.rsplit(".", 2)
            modules.setdefault(module.replace(".", "/") + ".py", set()).add((cls, method))
    direct: set[str] = set()
    review: set[str] = set()
    full: set[str] = set()
    rows = changes(root, base, checkout)
    for row in rows:
        path = row["path"]
        old_path = row.get("old_path", path)
        previous = change_owner(before, old_path) if row["status"] != "A" else None
        current = change_owner(catalogue, path) if row["status"] != "D" else None
        direct.update(owner for owner in (previous, current) if owner in assignments)
        if global_change(path) or global_change(old_path):
            full.add(path)
        elif not (
            row["status"] == "M" and current and current == previous
            and path in modules
            and PurePosixPath(path).parent.as_posix() == package_path(current)
            and private_test_change(root, base, checkout, path, modules[path])
        ):
            review.add(path)
    registered = {identifier for ids in assignments.values() for identifier in ids}
    mode = "full" if full else "review" if review else "packages" if direct else "static"
    unassigned = len(inventory.ids) - len(registered)
    selected = sorted(direct) if mode == "packages" else []
    if mode == "full" and not unassigned:
        selected = list(assignments)
    data: dict[str, object] = {
        "schema_version": 1, "base_sha": base, "checkout_sha": checkout, "checkout_tree": tree,
        "catalogue_digest": catalogue.digest, "canonical_manifest": manifest(inventory.ids),
        "unassigned_cases": unassigned,
        "mode": mode, "changed_paths": rows, "direct_packages": sorted(direct),
        "review_paths": sorted(review), "full_paths": sorted(full),
        "shared_inputs": {
            scope: list(consumers) for scope, consumers in catalogue.shared.items()
            if any(path_matches(path, scope) for row in rows for path in (row["path"], row.get("old_path", row["path"])))
        },
        "packages": [
            {"name": package, "test_manifest": manifest(assignments[package])}
            for package in selected
        ],
    }
    data["plan_digest"] = "sha256:" + sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data
