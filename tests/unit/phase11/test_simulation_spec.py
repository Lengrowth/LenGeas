"""Phase 11 simulation specification unit tests."""

from __future__ import annotations

import pytest

from packages.domain.simulation_spec import (
    PROFILE_KINDS,
    REQUIRED_METRICS,
    ResultCache,
    SessionSchedule,
    SimulationBudget,
    SimulationError,
    SimulationSpec,
    StoredResult,
    SyntheticProfile,
    default_profile_catalog,
)


def spec(**overrides: object) -> SimulationSpec:
    defaults: dict[str, object] = {
        "engine_digest": "a" * 64,
        "schema_digest": "b" * 64,
        "definition_digest": "c" * 64,
        "module_digests": {"idle": "d" * 64},
        "save_schema_version": 1,
        "strategy_version": "2026-12",
        "profiles": default_profile_catalog(),
        "cohort_size": 4,
        "seeds": (0x9E3779B97F4A7C15, 0xBF58476D1CE4E5B9),
        "simulated_hours": 24,
        "schedule": SessionSchedule(),
        "network": None,
        "payment": None,
        "ad": None,
        "metrics": REQUIRED_METRICS,
        "budget": SimulationBudget(),
    }
    from packages.domain.simulation_spec import AdBehavior, NetworkBehavior, PaymentBehavior

    defaults["network"] = NetworkBehavior()
    defaults["payment"] = PaymentBehavior()
    defaults["ad"] = AdBehavior()
    defaults.update(overrides)
    return SimulationSpec(**defaults)  # type: ignore[arg-type]


def test_positive_spec_is_fully_pinned_and_content_addressed() -> None:
    first = spec()
    again = spec()
    assert first.digest == again.digest
    assert first.cache_key == first.digest
    assert len(first.digest) == 64
    # Any pinned field changes the content address.
    assert spec(seeds=(1,)).digest != first.digest
    assert spec(cohort_size=5).digest != first.digest
    assert spec(definition_digest="e" * 64).digest != first.digest


def test_positive_default_catalog_covers_every_documented_profile() -> None:
    catalog = default_profile_catalog()
    assert tuple(profile.kind for profile in catalog) == PROFILE_KINDS
    assert len(catalog) == 11
    for profile in catalog:
        assert 0.0 <= profile.spend_probability <= 1.0
        assert profile.goal


def test_positive_player_seed_derivation_is_deterministic_and_distinct() -> None:
    first = spec()
    seeds_a = first.player_seeds(0)
    seeds_b = first.player_seeds(0)
    assert seeds_a == seeds_b
    assert len(seeds_a) == len(first.profiles) * first.cohort_size
    assert len(set(seeds_a)) == len(seeds_a)
    assert all(0 <= seed < (1 << 128) for seed in seeds_a)
    assert first.player_seeds(1) != seeds_a
    with pytest.raises(SimulationError, match="seed_index_invalid"):
        first.player_seeds(9)


def test_positive_result_cache_returns_stored_results() -> None:
    cache = ResultCache()
    pinned = spec()
    stored = StoredResult(pinned.digest, "f" * 64, {"aggregate": "studio/game/aggregate/x"})
    assert cache.lookup(pinned) is None
    cache.store(stored)
    assert cache.lookup(pinned) == stored
    # Repeated specs return the stored result; force recompute bypasses.
    assert cache.lookup(spec()).result_digest == stored.result_digest
    forced = spec(force_recompute=True)
    assert cache.lookup(forced) is None
    conflicting = StoredResult(pinned.digest, "0" * 64)
    with pytest.raises(SimulationError, match="result_cache_conflict"):
        cache.store(conflicting)


def test_positive_artifact_keys_follow_the_r2_layout() -> None:
    pinned = spec()
    keys = pinned.artifact_keys("studio-1", "game_1")
    assert set(keys) == set(pinned.artifacts)
    for artifact, key in keys.items():
        assert key == f"studio-1/game_1/{artifact}/{pinned.digest}"


def test_negative_specs_fail_closed_on_validation() -> None:
    with pytest.raises(SimulationError, match="engine_digest_invalid"):
        spec(engine_digest="short")
    with pytest.raises(SimulationError, match="module_digest_invalid"):
        spec(module_digests={"idle": "zz"})
    with pytest.raises(SimulationError, match="save_schema_invalid"):
        spec(save_schema_version=0)
    with pytest.raises(SimulationError, match="profiles_required"):
        spec(profiles=())
    with pytest.raises(SimulationError, match="cohort_invalid"):
        spec(cohort_size=0)
    with pytest.raises(SimulationError, match="seeds_duplicate"):
        spec(seeds=(1, 1))
    with pytest.raises(SimulationError, match="seed_range_invalid"):
        spec(seeds=(1 << 128,))
    with pytest.raises(SimulationError, match="duration_invalid"):
        spec(simulated_hours=0)
    with pytest.raises(SimulationError, match="metric_not_registered"):
        spec(metrics=("fun_factor",))
    with pytest.raises(SimulationError, match="metrics_duplicate"):
        spec(metrics=("session_count", "session_count"))
    with pytest.raises(SimulationError, match="artifact_kind_invalid"):
        spec(artifacts=("screenshots",))


def test_negative_profiles_schedules_and_budgets_validate() -> None:
    with pytest.raises(SimulationError, match="profile_kind_invalid"):
        SyntheticProfile("whale", 1, 10, 10, 0.1, 0.1, 0.1, "goal")
    with pytest.raises(SimulationError, match="profile_schedule_invalid"):
        SyntheticProfile("casual", 0, 10, 10, 0.1, 0.1, 0.1, "goal")
    with pytest.raises(SimulationError, match="profile_probability_invalid"):
        SyntheticProfile("casual", 1, 10, 10, 1.5, 0.1, 0.1, "goal")
    with pytest.raises(SimulationError, match="profile_goal_required"):
        SyntheticProfile("casual", 1, 10, 10, 0.1, 0.1, 0.1, "")
    with pytest.raises(SimulationError, match="schedule_hours_invalid"):
        SessionSchedule(active_hours=(25,))
    with pytest.raises(SimulationError, match="schedule_hours_duplicate"):
        SessionSchedule(active_hours=(9, 9))
    with pytest.raises(SimulationError, match="schedule_days_invalid"):
        SessionSchedule(days=0)
    with pytest.raises(SimulationError, match="budget_invalid"):
        SimulationBudget(cpu_seconds=0)
    with pytest.raises(SimulationError, match="budget_invalid"):
        SimulationBudget(cost_usd_cap=0.0)


def test_determinism_canonical_payload_is_byte_stable() -> None:
    first = spec()
    second = spec()
    assert first.canonical_payload() == second.canonical_payload()
    payload = first.canonical_payload()
    import json

    decoded = json.loads(payload)
    assert decoded["seeds"] == list(first.seeds)
    assert decoded["profiles"][0]["kind"] == "casual"
    assert decoded["metrics"] == list(REQUIRED_METRICS)
