"""Phase 11 property tests: seeds, assertions, assignment, and SRM invariants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from packages.domain.balance_assertions import BalanceTarget, evaluate_assertion
from packages.domain.experiments import (
    Experiment,
    SecretStore,
    Variant,
    assign_variant,
    sample_ratio_check,
)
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

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def _spec(cohort_size: int, seed_count: int) -> SimulationSpec:
    return SimulationSpec(
        engine_digest="a" * 64,
        schema_digest="b" * 64,
        definition_digest="c" * 64,
        module_digests={"idle": "d" * 64},
        save_schema_version=1,
        strategy_version="2026-12",
        profiles=default_profile_catalog(),
        cohort_size=cohort_size,
        seeds=tuple(range(1, seed_count + 1)),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


@given(st.integers(min_value=1, max_value=4), st.integers(min_value=1, max_value=3))
@settings(max_examples=12, deadline=None)
def test_property_seed_derivation_is_deterministic_and_distinct(
    cohort_size: int, seed_count: int
) -> None:
    first = _spec(cohort_size, seed_count)
    second = _spec(cohort_size, seed_count)
    assert first.digest == second.digest
    for seed_index in range(seed_count):
        derived = first.player_seeds(seed_index)
        assert derived == second.player_seeds(seed_index)
        assert len(derived) == len(first.profiles) * cohort_size
        assert len(set(derived)) == len(derived)
        assert all(0 <= seed < (1 << 128) for seed in derived)
        if seed_count > 1:
            other_index = (seed_index + 1) % seed_count
            assert derived != first.player_seeds(other_index)


@given(st.integers(min_value=-100, max_value=100))
@settings(max_examples=25, deadline=None)
def test_property_balance_range_evaluation_matches_bounds(mean: int) -> None:
    aggregate = {
        "sample_count": 10,
        "overall": {
            "sample_count": 10,
            "session_count": {
                "count": 10,
                "mean": str(mean),
                "stddev": "1",
                "p50": str(mean),
                "p90": str(mean),
                "p95": str(mean),
                "p99": str(mean),
                "min": str(mean),
                "max": str(mean),
                "sum": str(mean * 10),
            },
        },
        "cohorts": {},
    }
    target = BalanceTarget(
        "range",
        "session_count",
        min_value=Decimal(-50),
        max_value=Decimal(50),
    )
    result = evaluate_assertion(target, aggregate)
    in_range = -50 <= mean <= 50
    assert result.status == ("pass" if in_range else "fail")
    assert result.publication_blocking is (not in_range)
    if not in_range:
        assert result.code in {"below_minimum", "above_maximum"}


@given(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=32),
    st.integers(min_value=1, max_value=100),
    st.integers(min_value=1, max_value=100),
)
@settings(max_examples=25, deadline=None)
def test_property_assignment_is_deterministic_and_bounded(
    player_id: str, first_weight: int, second_weight: int
) -> None:
    secrets = SecretStore()
    secrets.add_version(1, b"property-secret-material")
    experiment = Experiment(
        experiment_id="exp_property",
        hypothesis="property",
        owner="owner-1",
        studio_id="studio-1",
        game_id="game_1",
        eligible_population={"segment": "all"},
        layer="property_layer",
        variants=(
            Variant("control", first_weight),
            Variant("treatment", second_weight),
        ),
        metrics=("conversion",),
        guardrails=(),
        start_at=NOW - timedelta(hours=1),
        end_at=NOW + timedelta(days=1),
        minimum_sample=1,
        analysis_plan={"primary_metric": "conversion"},
        decision_rule={"direction": "increase"},
    )
    first = assign_variant(experiment, player_id, secret=secrets.secret(1))
    second = assign_variant(experiment, player_id, secret=secrets.secret(1))
    assert first == second
    assert first[0] in {"control", "treatment"}
    assert 0 <= first[1] < 10_000


@given(
    st.integers(min_value=1, max_value=100),
    st.integers(min_value=1, max_value=100),
    st.integers(min_value=1, max_value=100),
)
@settings(max_examples=20, deadline=None)
def test_property_sample_ratio_expected_counts_conserve_total(
    control: int, treatment: int, weight: int
) -> None:
    result = sample_ratio_check(
        {"control": control, "treatment": treatment},
        {"control": weight, "treatment": weight},
    )
    assert Decimal(result.expected["control"]) + Decimal(result.expected["treatment"]) == (
        Decimal(control + treatment)
    )
    assert result.mismatch == (
        Decimal(result.chi_square) > Decimal("3.84")
        and Decimal(result.max_deviation) > Decimal("0.05")
    )
