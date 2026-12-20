from __future__ import annotations

import pytest

from packages.domain.save_migrations import (
    MigrationResult,
    MigrationStep,
    SaveMigrationRegistry,
)
from packages.domain.saves import SaveError, canonical_state_digest


def step(from_version: int, notes: str = "seed") -> MigrationStep:
    return MigrationStep(
        from_version,
        from_version + 1,
        lambda state, _from=from_version: {**state, f"v{_from + 1}_marker": True},
        notes,
    )


def registry(current: int = 3) -> SaveMigrationRegistry:
    service = SaveMigrationRegistry(current_version=current)
    for version in range(1, current):
        service.register(step(version))
    return service


def test_chain_resolution_from_every_supported_version() -> None:
    service = registry(current=4)
    for start in (1, 2, 3, 4):
        chain = service.chain(start)
        assert len(chain) == 4 - start
    assert service.supported_versions() == (1, 2, 3, 4)


def test_missing_step_breaks_the_chain() -> None:
    service = SaveMigrationRegistry(current_version=3)
    service.register(step(1))
    with pytest.raises(SaveError, match="migration_step_missing"):
        service.chain(1)
    assert service.supported_versions() == (3,)


def test_migration_runs_purely_and_reports_notes() -> None:
    service = registry(current=3)
    result = service.migrate_state({"gold": 5}, start_version=1)
    assert isinstance(result, MigrationResult)
    assert result.end_version == 3
    assert result.steps == (
        "1->2:seed",
        "2->3:seed",
    )
    assert result.state["v2_marker"] is True
    assert result.state["v3_marker"] is True
    assert result.state["gold"] == 5
    assert result.final_digest == canonical_state_digest(result.state)


def test_rerun_produces_identical_digest() -> None:
    service = registry(current=3)
    first = service.migrate_state({"gold": 5}, start_version=1)
    second = service.migrate_state({"gold": 5}, start_version=1)
    assert first.final_digest == second.final_digest
    assert first.state == second.state


def test_dry_run_flag_is_recorded_in_telemetry() -> None:
    service = registry(current=2)
    service.migrate_state({"gold": 5}, start_version=1, dry_run=True)
    service.migrate_state({"gold": 5}, start_version=1, dry_run=False)
    events = service.events()
    assert [event["dry_run"] for event in events] == [True, False]


def test_migration_failure_is_a_domain_fact() -> None:
    failing = MigrationStep(
        1,
        2,
        lambda state: (_ for _ in ()).throw(RuntimeError("boom")),
        "fails",
    )
    service = SaveMigrationRegistry(current_version=2)
    service.register(failing)
    with pytest.raises(SaveError, match="migration_failed:1:RuntimeError"):
        service.migrate_state({"gold": 5}, start_version=1)


def test_non_mapping_output_is_rejected() -> None:
    service = SaveMigrationRegistry(current_version=2)
    service.register(MigrationStep(1, 2, lambda state: [state], "bad"))
    with pytest.raises(SaveError, match="migration_output_invalid"):
        service.migrate_state({"gold": 5}, start_version=1)


def test_adjacent_versions_only_and_notes_required() -> None:
    with pytest.raises(SaveError, match="migration_not_adjacent"):
        MigrationStep(1, 3, lambda state: state, "skip")
    with pytest.raises(SaveError, match="migration_notes_required"):
        MigrationStep(1, 2, lambda state: state, "")


def test_duplicate_registration_is_rejected() -> None:
    service = SaveMigrationRegistry(current_version=2)
    service.register(step(1))
    with pytest.raises(SaveError, match="migration_step_duplicate"):
        service.register(step(1))


def test_unsupported_start_version() -> None:
    service = registry(current=3)
    with pytest.raises(SaveError, match="migration_version_unsupported"):
        service.chain(0)
    with pytest.raises(SaveError, match="migration_version_unsupported"):
        service.chain(4)
