"""Save migration CLI: register chains, validate fixtures, and build matrices."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.domain.save_migrations import (  # noqa: E402
    MigrationStep,
    SaveMigrationRegistry,
)

FIXTURE_ROOT = ROOT / "tests" / "conformance" / "fixtures" / "saves"


def build_registry() -> SaveMigrationRegistry:
    """The canonical fixture registry: v1 -> v2 -> v3 with golden states."""

    def v1_to_v2(state: dict[str, Any]) -> dict[str, Any]:
        updated = dict(state)
        updated["v2_flag"] = True
        return updated

    def v2_to_v3(state: dict[str, Any]) -> dict[str, Any]:
        updated = dict(state)
        updated["gold"] = int(updated.get("gold", 0)) * 2
        updated["v3_denormalized"] = f"{updated.get('gold', 0)}g"
        return updated

    def m1(state: Mapping[str, Any]) -> Mapping[str, Any]:
        return v1_to_v2(dict(state))

    def m2(state: Mapping[str, Any]) -> Mapping[str, Any]:
        return v2_to_v3(dict(state))

    registry = SaveMigrationRegistry(current_version=3)
    registry.register(MigrationStep(1, 2, m1, "add v2 flag"))
    registry.register(MigrationStep(2, 3, m2, "double gold and denormalize"))
    return registry


def load_fixture(version: int) -> dict[str, Any]:
    path = FIXTURE_ROOT / f"v{version}" / "before.json"
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def validate_command() -> int:
    registry = build_registry()
    problems: list[str] = []
    for version in registry.supported_versions():
        fixture_dir = FIXTURE_ROOT / f"v{version}"
        before_path = fixture_dir / "before.json"
        after_path = fixture_dir / "after.json"
        if not before_path.is_file() or not after_path.is_file():
            if version == registry.current_version:
                continue
            problems.append(f"v{version}: missing fixture")
            continue
        before = json.loads(before_path.read_text(encoding="utf-8"))
        expected_after = json.loads(after_path.read_text(encoding="utf-8"))
        result = registry.migrate_state(before, start_version=version, dry_run=True)
        if result.state != expected_after:
            problems.append(f"v{version}: migration output does not match golden after.json")
        digest_path = fixture_dir / "digest.txt"
        if digest_path.is_file():
            expected_digest = digest_path.read_text(encoding="utf-8").strip()
            if result.final_digest != expected_digest:
                problems.append(f"v{version}: digest mismatch")
        rerun = registry.migrate_state(before, start_version=version, dry_run=True)
        if rerun.final_digest != result.final_digest:
            problems.append(f"v{version}: rerun is not deterministic")
    if problems:
        print("FAIL save migration fixtures: " + "; ".join(problems), file=sys.stderr)
        return 1
    print(f"PASS save migration fixtures: versions {list(registry.supported_versions())}")
    return 0


def matrix_command() -> int:
    registry = build_registry()
    rows = []
    for version in registry.supported_versions():
        try:
            before = load_fixture(version)
        except FileNotFoundError:
            continue
        result = registry.migrate_state(before, start_version=version, dry_run=True)
        rows.append(
            {
                "from_version": version,
                "to_version": result.end_version,
                "steps": list(result.steps),
                "digest": result.final_digest,
            }
        )
    print(json.dumps({"matrix": rows}, indent=2, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate")
    subparsers.add_parser("matrix")
    args = parser.parse_args()
    if args.command == "validate":
        return validate_command()
    return matrix_command()


if __name__ == "__main__":
    raise SystemExit(main())
