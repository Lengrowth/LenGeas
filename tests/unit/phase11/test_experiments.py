"""Phase 11 experiment assignment, exposure, guardrail, and analysis tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.domain.experiments import (
    Experiment,
    ExperimentError,
    ExperimentService,
    Guardrail,
    SecretStore,
    Variant,
    assign_variant,
    sample_ratio_check,
)
from packages.domain.registry import ActorRef

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")
AI = ActorRef("agent-1", "ai_agent")


def make_experiment(
    *,
    experiment_id: str = "exp_checkout",
    layer: str = "checkout_layer",
    weights: tuple[int, int] = (50, 50),
    start_at: datetime = NOW - timedelta(hours=1),
    end_at: datetime = NOW + timedelta(days=1),
    minimum_sample: int = 4,
    guardrails: tuple[Guardrail, ...] = (),
    eligible_population: dict[str, object] | None = None,
    schema_fields: tuple[str, ...] = ("price_display",),
    variants: tuple[Variant, ...] | None = None,
) -> Experiment:
    return Experiment(
        experiment_id=experiment_id,
        hypothesis="clearer price display increases conversion",
        owner="owner-1",
        studio_id="studio-1",
        game_id="game_1",
        eligible_population=eligible_population or {"segment": "all"},
        layer=layer,
        variants=variants
        or (
            Variant("control", weights[0], {"price_display": "standard"}),
            Variant("treatment", weights[1], {"price_display": "localized"}),
        ),
        metrics=("conversion",),
        guardrails=guardrails,
        start_at=start_at,
        end_at=end_at,
        minimum_sample=minimum_sample,
        analysis_plan={"primary_metric": "conversion", "method": "two_proportion_z"},
        decision_rule={"direction": "increase", "minimum_lift": "0.01"},
        schema_fields=schema_fields,
        secret_version=1,
    )


def make_service() -> tuple[ExperimentService, SecretStore, dict[str, datetime]]:
    secrets = SecretStore()
    secrets.add_version(1, b"secret-version-one-material")
    clock = {"now": NOW}
    service = ExperimentService(secrets, clock=lambda: clock["now"])
    return service, secrets, clock


def test_positive_assignment_is_deterministic_and_persisted_before_exposure() -> None:
    service, secrets, _ = make_service()
    experiment = service.create(make_experiment())
    service.start(experiment.experiment_id, actor=OWNER)
    first = service.assign(experiment.experiment_id, "player-1")
    assert first is not None
    again = service.assign(experiment.experiment_id, "player-1")
    assert again == first
    assert first.variant in {"control", "treatment"}
    assert 0 <= first.bucket < 10_000
    assert first.secret_version == 1
    # Assignment exists before behavior observes a variant; no exposure yet.
    assert service.exposures(experiment.experiment_id) == ()
    assert service.exposure(experiment.experiment_id, "player-1") is None
    exposure = service.record_exposure(
        experiment.experiment_id, "player-1", observed_variant=first.variant
    )
    assert exposure.variant == first.variant
    assert exposure.late is False
    duplicate = service.record_exposure(
        experiment.experiment_id, "player-1", observed_variant=first.variant
    )
    assert duplicate == exposure
    assert len(service.exposures(experiment.experiment_id)) == 1
    # Pure assignment matches the persisted bucket for the same secret version.
    variant, bucket = assign_variant(experiment, "player-1", secret=secrets.secret(1))
    assert (variant, bucket) == (first.variant, first.bucket)


def test_positive_weights_produce_expected_bucket_distribution() -> None:
    secrets = SecretStore()
    secrets.add_version(1, b"distribution-secret-material")
    experiment = make_experiment(weights=(80, 20))
    counts = {"control": 0, "treatment": 0}
    for index in range(500):
        variant, _ = assign_variant(experiment, f"player-{index}", secret=secrets.secret(1))
        counts[variant] += 1
    assert counts["control"] > counts["treatment"]
    assert counts["treatment"] > 50
    assert counts["control"] + counts["treatment"] == 500


def test_failure_layer_exclusivity_and_eligibility_snapshot() -> None:
    service, _, _ = make_service()
    first = service.create(make_experiment())
    service.start(first.experiment_id, actor=OWNER)
    with pytest.raises(ExperimentError, match="experiment_layer_conflict"):
        service.create(make_experiment(experiment_id="exp_overlap"))
    other_layer = service.create(
        make_experiment(experiment_id="exp_other_layer", layer="pricing_layer")
    )
    service.start(other_layer.experiment_id, actor=OWNER)
    restricted = service.create(
        make_experiment(
            experiment_id="exp_restricted",
            layer="restricted_layer",
            eligible_population={"player_ids": ["player-1"]},
        )
    )
    service.start(restricted.experiment_id, actor=OWNER)
    assert service.assign(restricted.experiment_id, "player-2") is None
    assignment = service.assign(
        restricted.experiment_id, "player-1", context={"country": "DE", "tier": "new"}
    )
    assert assignment is not None
    assert assignment.eligibility_snapshot == {"country": "DE", "tier": "new"}
    # Closing the first experiment frees the layer for a new overlapping experiment.
    service.close(first.experiment_id, actor=OWNER)
    replacement = service.create(
        make_experiment(experiment_id="exp_replacement", layer="checkout_layer")
    )
    assert replacement.status == "draft"


def test_failure_exposure_requires_assignment_and_declared_fields() -> None:
    service, _, _ = make_service()
    experiment = service.create(make_experiment())
    service.start(experiment.experiment_id, actor=OWNER)
    with pytest.raises(ExperimentError, match="experiment_assignment_required"):
        service.record_exposure(experiment.experiment_id, "player-unknown")
    assignment = service.assign(experiment.experiment_id, "player-1")
    assert assignment is not None
    with pytest.raises(ExperimentError, match="experiment_variant_mismatch"):
        service.record_exposure(
            experiment.experiment_id,
            "player-1",
            observed_variant="treatment" if assignment.variant == "control" else "control",
        )
    with pytest.raises(ExperimentError, match="experiment_field_undeclared"):
        service.record_exposure(
            experiment.experiment_id,
            "player-1",
            observed_fields={"undeclared_field": True},
        )
    exposure = service.record_exposure(
        experiment.experiment_id,
        "player-1",
        observed_fields={"price_display": "standard"},
    )
    assert exposure.variant == assignment.variant


def test_failure_late_exposure_is_flagged() -> None:
    service, _, clock = make_service()
    experiment = service.create(make_experiment())
    service.start(experiment.experiment_id, actor=OWNER)
    service.assign(experiment.experiment_id, "player-1")
    clock["now"] = NOW + timedelta(days=2)
    late = service.record_exposure(experiment.experiment_id, "player-1")
    assert late.late is True
    analysis = service.analysis(experiment.experiment_id)
    assert analysis["late_exposures"] == 1
    assert analysis["valid"] is False


def test_failure_exposure_after_stop_is_late_and_rebucket_requires_running() -> None:
    service, _, clock = make_service()
    experiment = service.create(make_experiment())
    service.start(experiment.experiment_id, actor=OWNER)
    service.assign(experiment.experiment_id, "player-1")
    service.stop(experiment.experiment_id, actor=OWNER, reason="manual stop")
    clock["now"] = NOW + timedelta(minutes=1)
    exposure = service.record_exposure(experiment.experiment_id, "player-1")
    assert exposure.late is True
    with pytest.raises(ExperimentError, match="experiment_transition_invalid"):
        service.rebucket(experiment.experiment_id, 1)


def test_positive_key_rotation_and_rebucket_keep_exposed_players_locked() -> None:
    service, secrets, _ = make_service()
    experiment = service.create(make_experiment())
    service.start(experiment.experiment_id, actor=OWNER)
    assignments = {}
    for index in range(40):
        player = f"player-{index}"
        assignment = service.assign(experiment.experiment_id, player)
        assert assignment is not None
        assignments[player] = assignment
    exposed_player = "player-0"
    service.record_exposure(experiment.experiment_id, exposed_player)
    exposed_before = assignments[exposed_player].variant
    new_version = secrets.rotate(b"secret-version-two-material")
    assert new_version == 2
    new_assignment = service.assign(experiment.experiment_id, "player-new")
    assert new_assignment is not None
    assert new_assignment.secret_version == 2
    changed = service.rebucket(experiment.experiment_id, 2)
    assert changed > 0
    exposed_after = service.assignment(experiment.experiment_id, exposed_player)
    assert exposed_after is not None
    assert exposed_after.variant == exposed_before
    assert exposed_after.secret_version == 1
    for player in assignments:
        if player == exposed_player:
            continue
        updated = service.assignment(experiment.experiment_id, player)
        assert updated is not None
        assert updated.secret_version == 2
    with pytest.raises(ExperimentError, match="experiment_secret_version_missing"):
        service.rebucket(experiment.experiment_id, 99)


def test_positive_guardrails_stop_on_integrity_crash_latency_economy_purchase() -> None:
    guardrails = (
        Guardrail("crash_rate", "<=", Decimal("0.01")),
        Guardrail("latency_p95", "<=", Decimal("250")),
        Guardrail("economy_inflation", "<=", Decimal("1.5")),
        Guardrail("purchase_reconciliation_gap", "<=", Decimal("0")),
        Guardrail("integrity_findings", "<=", Decimal("0")),
    )
    service, _, _ = make_service()
    experiment = service.create(make_experiment(guardrails=guardrails))
    service.start(experiment.experiment_id, actor=OWNER)
    clean = service.evaluate_guardrails(
        experiment.experiment_id,
        {
            "crash_rate": "0.001",
            "latency_p95": "120",
            "economy_inflation": "1.1",
            "purchase_reconciliation_gap": "0",
            "integrity_findings": "0",
        },
    )
    assert clean == ()
    assert service.experiment(experiment.experiment_id).status == "running"
    breaches = service.evaluate_guardrails(
        experiment.experiment_id,
        {"crash_rate": "0.05", "latency_p95": "500"},
    )
    assert {breach.metric for breach in breaches} == {"crash_rate", "latency_p95"}
    stopped = service.experiment(experiment.experiment_id)
    assert stopped.status == "stopped"
    assert stopped.stop_reason == "guardrail_breach:crash_rate"
    assert stopped.stopped_by == "guardrail_automation"
    # Idempotent stop and no further assignments while stopped.
    assert (
        service.stop(experiment.experiment_id, actor=OWNER, reason="already stopped").status
        == "stopped"
    )
    with pytest.raises(ExperimentError, match="experiment_not_running"):
        service.assign(experiment.experiment_id, "player-1")


def test_positive_stop_close_and_owner_decision_state_machine() -> None:
    service, _, _ = make_service()
    experiment = service.create(make_experiment())
    with pytest.raises(ExperimentError, match="experiment_transition_invalid"):
        service.close(experiment.experiment_id, actor=OWNER)
    service.start(experiment.experiment_id, actor=OWNER)
    stopped = service.stop(experiment.experiment_id, actor=OWNER, reason="manual owner stop")
    assert stopped.status == "stopped"
    closed = service.close(experiment.experiment_id, actor=OWNER)
    assert closed.status == "closed"
    with pytest.raises(ExperimentError, match="experiment_decision_requires_owner"):
        service.decide(experiment.experiment_id, {"decision": "ship"}, actor=AI)
    with pytest.raises(ExperimentError, match="experiment_decision_requires_owner"):
        service.decide(experiment.experiment_id, {"decision": "ship"}, actor="owner-1")
    with pytest.raises(ExperimentError, match="experiment_decision_invalid"):
        service.decide(experiment.experiment_id, {"decision": "launch"}, actor=OWNER)
    decided = service.decide(
        experiment.experiment_id,
        {"decision": "ship", "reason": "positive lift"},
        actor=OWNER,
    )
    assert decided.status == "decided"
    assert decided.decided_by == "owner-1"
    assert decided.decision == {"decision": "ship", "reason": "positive lift"}
    with pytest.raises(ExperimentError, match="experiment_decision_already_recorded"):
        service.decide(experiment.experiment_id, "iterate", actor=OWNER)


def test_positive_analysis_lift_sample_ratio_and_data_quality_invalidation() -> None:
    service, _, _ = make_service()
    experiment = service.create(make_experiment(minimum_sample=4))
    service.start(experiment.experiment_id, actor=OWNER)
    exposed = {"control": 0, "treatment": 0}
    index = 0
    while min(exposed.values()) < 3 and index < 200:
        player = f"player-{index}"
        assignment = service.assign(experiment.experiment_id, player)
        assert assignment is not None
        service.record_exposure(
            experiment.experiment_id, player, observed_variant=assignment.variant
        )
        value = "10" if assignment.variant == "control" else "15"
        service.record_outcome(experiment.experiment_id, player, "conversion", value)
        exposed[assignment.variant] += 1
        index += 1
    analysis = service.analysis(experiment.experiment_id)
    assert analysis["valid"] is True
    assert analysis["primary_metric"] == "conversion"
    assert analysis["control"] in {"control", "treatment"}
    assert analysis["lift"] == "0.5"
    assert analysis["recommendation"] == "ship"
    assert len(analysis["digest"]) == 64
    invalid = service.analysis(
        experiment.experiment_id,
        data_quality_invalid=True,
        data_quality_reason="sample ratio mismatch",
    )
    assert invalid["valid"] is False
    assert invalid["recommendation"] == "insufficient_data"
    healthy = sample_ratio_check({"control": 25, "treatment": 25}, {"control": 50, "treatment": 50})
    assert healthy.mismatch is False
    skewed = sample_ratio_check({"control": 40, "treatment": 10}, {"control": 50, "treatment": 50})
    assert skewed.mismatch is True
    assert Decimal(skewed.chi_square) > 0
    with pytest.raises(ExperimentError, match="experiment_sample_ratio_invalid"):
        sample_ratio_check({}, {"control": 1, "treatment": 1})


def test_negative_experiment_validation_fails_closed() -> None:
    with pytest.raises(ExperimentError, match="experiment_variants_required"):
        make_experiment(variants=(Variant("control", 1),))
    with pytest.raises(ExperimentError, match="experiment_variant_field_undeclared"):
        make_experiment(variants=(Variant("control", 1, {"undeclared": 1}), Variant("t", 1)))
    with pytest.raises(ExperimentError, match="experiment_window_invalid"):
        make_experiment(start_at=NOW, end_at=NOW - timedelta(hours=1))
    with pytest.raises(ExperimentError, match="experiment_minimum_sample_invalid"):
        make_experiment(minimum_sample=0)
    with pytest.raises(ExperimentError, match="experiment_guardrail_comparator_invalid"):
        Guardrail("crash_rate", "~=", Decimal("1"))
    secrets = SecretStore()
    with pytest.raises(ExperimentError, match="experiment_secret_too_short"):
        secrets.add_version(1, b"short")
    service, secrets, _ = make_service()
    experiment = service.create(make_experiment())
    with pytest.raises(ExperimentError, match="experiment_not_running"):
        service.assign(experiment.experiment_id, "player-1")
    service.start(experiment.experiment_id, actor=OWNER)
    with pytest.raises(ExperimentError, match="experiment_metric_not_registered"):
        service.record_outcome(experiment.experiment_id, "player-1", "unknown_metric", 1)
    assert service.experiment(experiment.experiment_id).status == "running"
    with pytest.raises(ExperimentError, match="experiment_exists"):
        service.create(make_experiment(layer="another_layer"))
    del secrets
