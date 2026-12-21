"""Phase 11 simulation runner, checkpoint, artifact, and Celery workflow tests."""

from __future__ import annotations

import pytest

from packages.domain.simulation_spec import (
    REQUIRED_METRICS,
    AdBehavior,
    NetworkBehavior,
    PaymentBehavior,
    SessionSchedule,
    SimulationBudget,
    SimulationSpec,
    default_profile_catalog,
)
from packages.persistence.r2.artifacts import InMemoryArtifactStore, digest_bytes
from packages.simulation import (
    InMemorySimulationCheckpointStore,
    SimulationInterrupted,
    SimulationRunner,
)
from packages.simulation.metrics import ModelBehavior


def spec(**overrides: object) -> SimulationSpec:
    defaults: dict[str, object] = {
        "engine_digest": "a" * 64,
        "schema_digest": "b" * 64,
        "definition_digest": "c" * 64,
        "module_digests": {"idle": "d" * 64},
        "save_schema_version": 1,
        "strategy_version": "2026-12",
        "profiles": default_profile_catalog(),
        "cohort_size": 1,
        "seeds": (0x9E3779B97F4A7C15,),
        "simulated_hours": 24,
        "schedule": SessionSchedule(active_hours=(9,), days=1),
        "network": NetworkBehavior(),
        "payment": PaymentBehavior(),
        "ad": AdBehavior(),
        "metrics": REQUIRED_METRICS,
        "budget": SimulationBudget(),
    }
    defaults.update(overrides)
    return SimulationSpec(**defaults)  # type: ignore[arg-type]


def test_positive_runner_is_deterministic_and_content_addressed() -> None:
    pinned = spec()
    first = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    second = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    assert first.result_digest == second.result_digest
    assert first.spec_digest == pinned.digest
    assert first.completed_samples == first.total_samples == 11
    assert first.status == "completed"
    assert first.aggregate["sample_count"] == 11
    assert set(first.aggregate["cohorts"]) == set(pinned.profiles[i].kind for i in range(11))
    for metric in REQUIRED_METRICS:
        assert metric in first.aggregate["overall"]
    # Artifacts are content-addressed and their digests match stored payloads.
    assert set(first.artifacts) == set(pinned.artifacts)
    for kind, artifact in first.artifacts.items():
        assert len(artifact["digest"]) == 64
        assert artifact["key"].endswith(f"/{kind}/{artifact['digest']}")
        assert artifact["spec_key"] == f"studio-1/game_1/{kind}/{pinned.digest}"


def test_positive_artifact_store_and_result_cache_return_stored_result() -> None:
    store = InMemoryArtifactStore()
    runner = SimulationRunner()
    pinned = spec()
    first = runner.run(pinned, studio_id="studio-1", game_id="game_1", artifact_store=store)
    assert first.cached is False
    for kind, artifact in first.artifacts.items():
        payload = store.get(
            studio_id="studio-1",
            game_id="game_1",
            artifact_type=kind,
            digest=artifact["digest"],
        )
        assert digest_bytes(payload) == artifact["digest"]
    cached = runner.run(pinned, studio_id="studio-1", game_id="game_1", artifact_store=store)
    assert cached.cached is True
    assert cached.result_digest == first.result_digest
    assert cached.artifacts == first.artifacts
    forced = runner.run(
        spec(force_recompute=True),
        studio_id="studio-1",
        game_id="game_1",
        artifact_store=store,
    )
    assert forced.cached is False
    assert forced.result_digest == first.result_digest


def test_positive_result_cache_is_scoped_to_studio_and_game() -> None:
    pinned = spec()
    store = InMemoryArtifactStore()
    runner = SimulationRunner()
    first = runner.run(pinned, studio_id="studio-1", game_id="game_1", artifact_store=store)
    other = runner.run(pinned, studio_id="studio-2", game_id="game_2", artifact_store=store)
    assert other.cached is False
    assert other.result_digest == first.result_digest
    assert other.artifacts["aggregate"]["spec_key"] == (
        f"studio-2/game_2/aggregate/{pinned.digest}"
    )
    assert other.artifacts["aggregate"]["key"].startswith("studio-2/game_2/aggregate/")
    for kind, artifact in other.artifacts.items():
        payload = store.get(
            studio_id="studio-2",
            game_id="game_2",
            artifact_type=kind,
            digest=artifact["digest"],
        )
        assert digest_bytes(payload) == artifact["digest"]
    again = runner.run(pinned, studio_id="studio-2", game_id="game_2", artifact_store=store)
    assert again.cached is True


def test_positive_interrupted_spot_run_resumes_without_duplicate_samples() -> None:
    pinned = spec()
    baseline = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    checkpoints = InMemorySimulationCheckpointStore()
    runner = SimulationRunner()

    def stop_after_two(completed: int) -> bool:
        return completed >= 2

    with pytest.raises(SimulationInterrupted) as interrupted:
        runner.run(
            pinned,
            studio_id="studio-1",
            game_id="game_1",
            checkpoint_store=checkpoints,
            should_stop=stop_after_two,
        )
    checkpoint = interrupted.value.checkpoint
    assert checkpoint.completed == 2
    assert len(set(checkpoint.completed_keys)) == 2
    stored = checkpoints.load(pinned.digest)
    assert stored is not None and stored.completed == 2
    resumed = SimulationRunner().run(
        pinned,
        studio_id="studio-1",
        game_id="game_1",
        checkpoint_store=checkpoints,
    )
    assert resumed.result_digest == baseline.result_digest
    assert resumed.completed_samples == baseline.completed_samples
    final = checkpoints.load(pinned.digest)
    assert final is not None
    assert final.completed == baseline.total_samples
    assert len(final.completed_keys) == len(set(final.completed_keys))


def test_negative_runner_fails_closed_on_invalid_scope_and_checkpoint() -> None:
    pinned = spec()
    runner = SimulationRunner()
    with pytest.raises(Exception, match="simulation_scope_required"):
        runner.run(pinned, studio_id="", game_id="game_1")
    with pytest.raises(Exception, match="checkpoint_interval_invalid"):
        runner.run(
            pinned,
            studio_id="studio-1",
            game_id="game_1",
            checkpoint_interval=0,
        )
    with pytest.raises(Exception, match="behavior_ad_pressure_invalid"):
        ModelBehavior(ad_pressure=0)


def test_determinism_parquet_aggregate_bytes_are_stable() -> None:
    pinned = spec()
    first = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    second = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    assert first.artifacts["aggregate"]["digest"] == second.artifacts["aggregate"]["digest"]
    assert first.artifacts["inputs"]["digest"] == digest_bytes(pinned.canonical_payload())


def test_positive_celery_simulation_workflow_composes_and_resumes() -> None:
    from apps.workers.simulation_runner import (
        aggregate_run,
        cancel_run,
        configure_simulation,
        run_shard,
        start_run,
    )

    pinned = spec()
    checkpoints = InMemorySimulationCheckpointStore()
    artifacts = InMemoryArtifactStore()
    configure_simulation(
        SimulationRunner(),
        spec_loader=lambda digest: pinned if digest == pinned.digest else None,
        checkpoint_store=checkpoints,
        artifact_store=artifacts,
    )
    interrupted = run_shard.run(pinned.digest, "studio-1", "game_1", stop_after_samples=3)
    assert interrupted["status"] == "interrupted"
    assert interrupted["completed_samples"] == 3
    manifest = aggregate_run.run(pinned.digest, "studio-1", "game_1")
    assert manifest["status"] == "completed"
    assert manifest["completed_samples"] == 11
    started = start_run.run(pinned.digest, "studio-1", "game_1")
    assert started["result_digest"] == manifest["result_digest"]
    cancelled = cancel_run.run(pinned.digest, "operator request")
    assert cancelled["status"] == "cancelled"
    assert start_run.name == "lengeas.simulation.start"
    assert run_shard.name == "lengeas.simulation.run_shard"
