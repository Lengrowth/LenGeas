"""Phase 11 release gate: blocked/successful evidence and publishing integration."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.domain.balance_assertions import (
    AssertionReport,
    BalanceTarget,
    evaluate_assertions,
)
from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository
from packages.domain.experiments import (
    Experiment,
    ExperimentService,
    SecretStore,
    Variant,
)
from packages.domain.monetization import (
    AdPlacement,
    AdService,
    Offer,
    OfferService,
    ProductCatalog,
    PurchaseService,
)
from packages.domain.publishing import InMemoryPublishingService
from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
    ModuleLock,
    ModuleRelease,
)
from packages.domain.release_gate import (
    DataQualityEvidence,
    ExperimentCompatibilityReport,
    GateFinding,
    MonetizationSafetyReport,
    ReleaseEvidence,
    ReleaseGateError,
    ReleaseGateService,
    SimulationEvidence,
    experiment_compatibility_from_service,
    monetization_safety_from_services,
)
from packages.domain.simulation_spec import (
    ARTIFACT_KINDS,
    PROFILE_KINDS,
    REQUIRED_METRICS,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")


def simulation_evidence(**overrides: object) -> SimulationEvidence:
    defaults: dict[str, object] = {
        "spec_digest": "a" * 64,
        "result_digest": "b" * 64,
        "repeated_digests_match": True,
        "artifact_digests": {kind: "c" * 64 for kind in ARTIFACT_KINDS},
        "profiles": PROFILE_KINDS,
        "metrics": REQUIRED_METRICS,
        "cost_usd": "1.5",
        "cost_budget_usd": "5",
    }
    defaults.update(overrides)
    return SimulationEvidence(**defaults)  # type: ignore[arg-type]


def passing_balance() -> AssertionReport:
    aggregate = {
        "sample_count": 11,
        "overall": {
            "sample_count": 11,
            "session_count": {
                "count": 11,
                "mean": "2",
                "stddev": "0.5",
                "p50": "2",
                "p90": "3",
                "p95": "3",
                "p99": "3",
                "min": "1",
                "max": "3",
                "sum": "22",
            },
        },
        "cohorts": {},
    }
    return evaluate_assertions(
        (BalanceTarget("sessions", "session_count", min_value=Decimal(1)),), aggregate
    )


def warning_balance(*, approved: bool = False) -> AssertionReport:
    aggregate = {
        "sample_count": 11,
        "overall": {
            "sample_count": 11,
            "session_count": {
                "count": 11,
                "mean": "2",
                "stddev": "0.5",
                "p50": "2",
                "p90": "3",
                "p95": "3",
                "p99": "3",
                "min": "1",
                "max": "3",
                "sum": "22",
            },
        },
        "cohorts": {},
    }
    target = BalanceTarget(
        "warning_sessions",
        "session_count",
        max_value=Decimal(0),
        severity="warning",
    )
    comments = {"warning_sessions": "approved launch exception"} if approved else None
    return evaluate_assertions((target,), aggregate, approval_comments=comments)


def evidence(**overrides: object) -> ReleaseEvidence:
    defaults: dict[str, object] = {
        "studio_id": "studio-1",
        "game_id": "game_1",
        "simulation": simulation_evidence(),
        "balance_report": passing_balance(),
        "experiment_compatibility": ExperimentCompatibilityReport(),
        "monetization_safety": MonetizationSafetyReport(True, True, True, True),
        "data_quality": DataQualityEvidence(True),
    }
    defaults.update(overrides)
    return ReleaseEvidence(**defaults)  # type: ignore[arg-type]


def gate() -> ReleaseGateService:
    return ReleaseGateService(clock=lambda: NOW)


def test_positive_complete_evidence_passes_release_gate() -> None:
    report = gate().evaluate(evidence())
    assert report.passed is True
    assert report.blockers == ()
    assert report.warnings == ()
    assert len(report.report_digest) == 64
    assert len(report.evidence_digest) == 64
    assert report.as_dict()["passed"] is True
    # Approved warnings are recorded without blocking publication.
    approved = gate().evaluate(evidence(balance_report=warning_balance(approved=True)))
    assert approved.passed is True
    assert [warning.code for warning in approved.warnings] == ["balance_warning_approved"]
    assert gate().evaluate(evidence()).report_digest == report.report_digest


def test_failure_each_required_gate_blocks_publication() -> None:
    service = gate()
    cases: list[tuple[ReleaseEvidence, str]] = [
        (
            evidence(simulation=simulation_evidence(repeated_digests_match=False)),
            "simulation_digests_mismatch",
        ),
        (
            evidence(simulation=simulation_evidence(profiles=PROFILE_KINDS[:2])),
            "simulation_profiles_incomplete",
        ),
        (
            evidence(simulation=simulation_evidence(metrics=REQUIRED_METRICS[:2])),
            "simulation_metrics_incomplete",
        ),
        (
            evidence(
                simulation=simulation_evidence(
                    artifact_digests={kind: "c" * 64 for kind in ARTIFACT_KINDS[:2]}
                )
            ),
            "simulation_artifacts_incomplete",
        ),
        (
            evidence(simulation=simulation_evidence(cost_usd="9", cost_budget_usd="5")),
            "cost_budget_exceeded",
        ),
        (evidence(balance_report=None), "balance_evidence_missing"),
        (evidence(balance_report=warning_balance(approved=False)), "balance_warning_unapproved"),
        (
            evidence(
                experiment_compatibility=ExperimentCompatibilityReport(
                    incompatible=("exp_1:control",),
                    blockers=("experiment_variant_fields_incompatible",),
                )
            ),
            "experiment_incompatible",
        ),
        (
            evidence(
                experiment_compatibility=ExperimentCompatibilityReport(
                    invalid_results=("exp_1",), blockers=("experiment_results_invalid",)
                )
            ),
            "experiment_results_invalid",
        ),
        (
            evidence(monetization_safety=MonetizationSafetyReport(True, True, False, True)),
            "monetization_kill_switch_unavailable",
        ),
        (
            evidence(monetization_safety=MonetizationSafetyReport(True, True, True, False)),
            "monetization_purchase_reconciliation_failed",
        ),
        (
            evidence(
                data_quality=DataQualityEvidence(
                    False, ("experiment:development:game_1:exp_1",), "quality failed"
                )
            ),
            "data_quality_invalid",
        ),
        (evidence(experiment_compatibility=None), "experiment_compatibility_missing"),
        (evidence(monetization_safety=None), "monetization_safety_missing"),
        (evidence(data_quality=None), "data_quality_missing"),
    ]
    for candidate, expected_code in cases:
        report = service.evaluate(candidate)
        assert report.passed is False, expected_code
        assert expected_code in {blocker.code for blocker in report.blockers}, expected_code
        assert isinstance(report.blockers[0], GateFinding)


def test_failure_blocking_balance_assertion_blocks_publication() -> None:
    aggregate = {
        "sample_count": 11,
        "overall": {
            "sample_count": 11,
            "resource_faucet": {
                "count": 11,
                "mean": "1000",
                "stddev": "1",
                "p50": "1000",
                "p90": "1000",
                "p95": "1000",
                "p99": "1000",
                "min": "1000",
                "max": "1000",
                "sum": "11000",
            },
        },
        "cohorts": {},
    }
    report = evaluate_assertions(
        (BalanceTarget("faucet_cap", "resource_faucet", max_value=Decimal(500)),),
        aggregate,
    )
    result = gate().evaluate(evidence(balance_report=report))
    assert result.passed is False
    assert result.blockers[0].code == "balance_assertion_blocked"
    assert result.blockers[0].refs == ("faucet_cap",)


def test_negative_evidence_validation_and_naive_clock_fail_closed() -> None:
    with pytest.raises(ReleaseGateError, match="simulation_spec_digest_invalid"):
        simulation_evidence(spec_digest="short")
    with pytest.raises(ReleaseGateError, match="simulation_artifact_kind_invalid"):
        simulation_evidence(artifact_digests={"screenshots": "c" * 64})
    with pytest.raises(ReleaseGateError, match="simulation_cost_invalid"):
        simulation_evidence(cost_usd="-1")
    with pytest.raises(ReleaseGateError, match="simulation_cost_invalid"):
        simulation_evidence(cost_budget_usd="0")
    with pytest.raises(ReleaseGateError, match="release_evidence_scope_required"):
        evidence(studio_id="")
    with pytest.raises(ReleaseGateError, match="release_definition_digest_invalid"):
        evidence(definition_digest="bad")
    with pytest.raises(ReleaseGateError, match="release_gate_clock_invalid"):
        ReleaseGateService(clock=lambda: datetime(2026, 1, 1)).evaluate(evidence())


def test_positive_evidence_builders_from_phase11_services() -> None:
    secrets = SecretStore()
    secrets.add_version(1, b"release-gate-secret-material")
    experiments = ExperimentService(secrets, clock=lambda: NOW)
    experiment = experiments.create(
        Experiment(
            "exp_release",
            "hypothesis",
            "owner-1",
            "studio-1",
            "game_1",
            {"segment": "all"},
            "pricing",
            (
                Variant("control", 50, {"price_display": "standard"}),
                Variant("treatment", 50, {"price_display": "localized"}),
            ),
            ("conversion",),
            (),
            NOW - timedelta(hours=1),
            NOW + timedelta(days=1),
            1,
            {"primary_metric": "conversion"},
            {"direction": "increase", "minimum_lift": "0.01"},
            ("price_display",),
        )
    )
    experiments.start(experiment.experiment_id, actor=OWNER)
    compatibility = experiment_compatibility_from_service(
        experiments, "game_1", allowed_schema_fields=("price_display",)
    )
    assert compatibility.ok is True
    incompatible = experiment_compatibility_from_service(
        experiments, "game_1", allowed_schema_fields=("other_field",)
    )
    assert incompatible.ok is False
    assert incompatible.incompatible == ("exp_release:control", "exp_release:treatment")

    ads = AdService(clock=lambda: NOW)
    ads.create_placement(AdPlacement("rewarded_shop", "game_1", "rewarded", "coins_50"))
    offers = OfferService(clock=lambda: NOW)
    offers.create(
        Offer(
            "starter_pack",
            "game_1",
            "Starter",
            ("coins_pack",),
            499,
            "USD",
            NOW - timedelta(hours=1),
            NOW + timedelta(days=1),
        )
    )
    purchases = PurchaseService(
        ProductCatalog(), InMemoryEntitlementRepository(), InMemoryEconomyLedger()
    )
    safety = monetization_safety_from_services(ads, offers, purchases, "game_1")
    assert safety.ok is True
    unsafe = monetization_safety_from_services(None, offers, purchases, "game_1")
    assert unsafe.kill_switches_ready is False


def _published_version(
    registry: InMemoryDefinitionRegistry,
    modules: InMemoryModuleRegistry,
    *,
    version: int = 1,
    parent: int | None = None,
) -> int:
    if not any(release.version == "1.0.0" for release in modules.releases()):
        modules.publish(
            ModuleRelease("idle_module", "1.0.0", "e" * 64, "^1.0.0", "sig", NOW),
            OWNER,
            reason="release",
            now=NOW,
        )
    draft = registry.create_draft("game_1", "studio-1", {"game": {}}, OWNER, reason="seed", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    created = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=(ModuleLock("idle_module", "1.0.0", "e" * 64),),
        localization_digests={"en": "b" * 64},
        actor=OWNER,
        reason="seed",
        now=NOW,
    )
    assert created.version == version
    if version == 1:
        for target in ("testing", "staging", "published"):
            registry.transition_version("game_1", version, target, OWNER, reason="seed", now=NOW)
        registry.point_channel("game_1", "production", version, OWNER, reason="anchor", now=NOW)
    return version


def _publisher(
    registry: InMemoryDefinitionRegistry,
    modules: InMemoryModuleRegistry,
    holder: dict[str, ReleaseEvidence],
) -> InMemoryPublishingService:
    return InMemoryPublishingService(
        registry,
        modules,
        stage_hooks={
            "test": lambda stage, context: {"conformance": "passed"},
            "migrate": lambda stage, context: {"dry_run": "passed"},
            "simulate": lambda stage, context: {"balance": "passed"},
        },
        health_monitor=lambda game_id, step: {},
        signer=lambda payload: "sig-" + str(len(payload)),
        release_gate=gate(),
        release_evidence_provider=lambda operation: holder["evidence"],
        soak=timedelta(0),
        clock=lambda: NOW,
    )


def test_failure_and_success_publishing_release_scenarios() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first = _published_version(registry, modules, version=1)
    assert first == 1
    # A second immutable version requires a fresh frozen draft; the registry
    # assigns monotonic versions from draft creation.
    draft = registry.create_draft(
        "game_1", "studio-1", {"game": {"v": 2}}, OWNER, reason="seed", now=NOW
    )
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    second_version = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=(ModuleLock("idle_module", "1.0.0", "e" * 64),),
        localization_digests={"en": "b" * 64},
        actor=OWNER,
        reason="seed",
        now=NOW,
    )
    assert second_version.version == 2
    holder = {"evidence": evidence()}
    publisher = _publisher(registry, modules, holder)
    operation = publisher.create_operation(
        "game_1", "production", second_version.version, OWNER, reason="release"
    )
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    # Blocked release scenario: repeated digests mismatch stops at report stage.
    holder["evidence"] = evidence(simulation=simulation_evidence(repeated_digests_match=False))
    blocked = publisher.advance(operation.operation_id, OWNER)
    assert blocked.status == "failed"
    assert blocked.failure_code == "release_gate_blocked:simulation_digests_mismatch"
    report_stage = next(stage for stage in blocked.stages if stage.stage == "report")
    assert report_stage.status == "failed"
    blocked_report = json.loads(publisher.release_report(operation.operation_id))
    assert blocked_report["release_gate"]["passed"] is False
    assert blocked_report["release_gate"]["blockers"][0]["code"] == ("simulation_digests_mismatch")
    assert registry.read_channel("game_1", "production").current_version == 1
    # Successful release scenario after evidence is repaired and operation resumed.
    holder["evidence"] = evidence()
    succeeded = publisher.resume(operation.operation_id, OWNER)
    assert succeeded.status == "succeeded"
    assert registry.read_channel("game_1", "production").current_version == 2
    succeeded_report = json.loads(publisher.release_report(operation.operation_id))
    assert succeeded_report["release_gate"]["passed"] is True
    assert succeeded_report["release_gate"]["blockers"] == []


def test_negative_publishing_gate_configuration_fails_closed() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    _published_version(registry, modules, version=1)
    publisher = InMemoryPublishingService(
        registry,
        modules,
        stage_hooks={
            "test": lambda stage, context: {"conformance": "passed"},
            "migrate": lambda stage, context: {"dry_run": "passed"},
            "simulate": lambda stage, context: {"balance": "passed"},
        },
        health_monitor=lambda game_id, step: {},
        release_gate=gate(),
        soak=timedelta(0),
        clock=lambda: NOW,
    )
    operation = publisher.create_operation("game_1", "production", 1, OWNER, reason="release")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "release_gate_unconfigured"
