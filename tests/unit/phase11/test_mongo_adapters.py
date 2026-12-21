"""Phase 11 Mongo adapter contracts over fake async collections."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from packages.domain.experiments import Assignment, Exposure, Outcome
from packages.domain.monetization import (
    AdDecision,
    AdOutcomeRecord,
    AdPlacement,
    Offer,
    OfferExposure,
    Product,
    PurchaseRecord,
)
from packages.persistence.mongodb.experiments import MongoExperimentRepository
from packages.persistence.mongodb.monetization import MongoMonetizationRepository
from packages.persistence.mongodb.simulation import MongoSimulationCheckpointStore
from packages.persistence.r2.artifacts import InMemoryArtifactStore
from packages.simulation import SimulationRunner
from packages.simulation.metrics import SampleOutcome
from packages.simulation.runner import SimulationCheckpoint

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


class FakeUpdateResult:
    upserted_id = None


class FakeAsyncCollection:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []
        self.indexes: list[tuple[Any, dict[str, Any]]] = []

    async def create_index(self, keys: Any, **kwargs: Any) -> str:
        self.indexes.append((keys, kwargs))
        return str(kwargs.get("name", "index"))

    @staticmethod
    def _matches(document: dict[str, Any], query: dict[str, Any]) -> bool:
        return all(document.get(key) == value for key, value in query.items())

    async def find_one(self, query: dict[str, Any], **kwargs: Any) -> dict[str, Any] | None:
        del kwargs
        for document in self.documents:
            if self._matches(document, query):
                return deepcopy(document)
        return None

    async def update_one(
        self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> FakeUpdateResult:
        for document in self.documents:
            if self._matches(document, query):
                document.update(deepcopy(update.get("$set", {})))
                document.update(
                    {
                        key: value
                        for key, value in deepcopy(update.get("$setOnInsert", {})).items()
                        if key not in document
                    }
                )
                return FakeUpdateResult()
        if upsert:
            created = deepcopy(query)
            created.update(deepcopy(update.get("$set", {})))
            created.update(deepcopy(update.get("$setOnInsert", {})))
            self.documents.append(created)
        return FakeUpdateResult()

    async def insert_one(self, document: dict[str, Any]) -> None:
        self.documents.append(deepcopy(document))

    async def find(self, query: dict[str, Any]) -> Any:
        for document in self.documents:
            if self._matches(document, query):
                yield deepcopy(document)


class FakeAsyncDatabase:
    def __init__(self) -> None:
        self._collections: dict[str, FakeAsyncCollection] = {}

    def __getattr__(self, name: str) -> FakeAsyncCollection:
        if name not in self._collections:
            self._collections[name] = FakeAsyncCollection()
        return self._collections[name]


def _spec() -> Any:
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

    return SimulationSpec(
        engine_digest="a" * 64,
        schema_digest="b" * 64,
        definition_digest="c" * 64,
        module_digests={"idle": "d" * 64},
        save_schema_version=1,
        strategy_version="2026-12",
        profiles=default_profile_catalog(),
        cohort_size=1,
        seeds=(1,),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


def test_positive_mongo_simulation_adapter_round_trip_and_worker_wiring() -> None:
    database = FakeAsyncDatabase()
    store = MongoSimulationCheckpointStore(database)
    asyncio.run(store.ensure_indexes())
    assert {kwargs["name"] for _, kwargs in database.simulation_checkpoints.indexes} == {
        "uq_simulation_spec"
    }
    assert {kwargs["name"] for _, kwargs in database.simulation_runs.indexes} == {
        "uq_simulation_run_spec",
        "simulation_run_scope",
    }
    outcome = SampleOutcome(
        "0:0:0",
        "casual",
        0,
        0,
        0,
        1,
        "e" * 64,
        {"session_count": 1},
    )
    checkpoint = SimulationCheckpoint("f" * 64, ("0:0:0",), (outcome,))
    asyncio.run(store.save_async(checkpoint))
    assert asyncio.run(store.load_async("f" * 64)) == checkpoint
    assert store.load("f" * 64) == checkpoint

    from apps.workers.simulation_runner import (
        cancel_run,
        configure_simulation,
        start_run,
    )

    pinned = _spec()
    configure_simulation(
        SimulationRunner(),
        spec_loader=lambda digest: pinned if digest == pinned.digest else None,
        checkpoint_store=store,
        artifact_store=InMemoryArtifactStore(),
        run_store=store,
    )
    manifest = start_run.run(pinned.digest, "studio-1", "game_1")
    assert manifest["status"] == "completed"
    assert any(
        document.get("spec_digest") == pinned.digest and document.get("status") == "completed"
        for document in database.simulation_runs.documents
    )
    cancelled = cancel_run.run(pinned.digest, "operator request")
    assert cancelled["status"] == "cancelled"
    assert any(
        document.get("spec_digest") == pinned.digest and document.get("status") == "cancelled"
        for document in database.simulation_runs.documents
    )


def test_positive_mongo_experiment_and_monetization_adapters() -> None:
    database = FakeAsyncDatabase()
    experiments = MongoExperimentRepository(database)
    asyncio.run(experiments.ensure_indexes())
    assert "uq_experiment_assignment" in {
        kwargs["name"] for _, kwargs in database.experiment_assignments.indexes
    }
    asyncio.run(experiments.save_experiment({"experiment_id": "exp-1", "status": "draft"}))
    assert asyncio.run(experiments.load_experiment("exp-1")) == {
        "experiment_id": "exp-1",
        "status": "draft",
    }
    assignment = Assignment(
        "exp-1",
        "player-1",
        "control",
        42,
        1,
        "layer",
        NOW,
        {"country": "DE"},
    )
    asyncio.run(experiments.save_assignment(assignment))
    assert asyncio.run(experiments.load_assignment("exp-1", "player-1")) == assignment.as_dict()
    exposure = Exposure("exp-1", "player-1", "control", "layer", NOW, 1)
    asyncio.run(experiments.save_exposure(exposure))
    assert asyncio.run(experiments.exposures_for("exp-1")) == [exposure.as_dict()]
    outcome = Outcome("exp-1", "player-1", "conversion", "1", NOW)
    asyncio.run(experiments.save_outcome(outcome, occurred_at=NOW))
    assert len(database.experiment_outcomes.documents) == 1

    monetization = MongoMonetizationRepository(database)
    asyncio.run(monetization.ensure_indexes())
    assert "uq_purchase_provider_transaction" in {
        kwargs["name"] for _, kwargs in database.purchase_records.indexes
    }
    product = Product(
        "coins_pack",
        "game_1",
        "Coins Pack",
        "consumable",
        499,
        "USD",
        {"apple": "apple_coins_pack"},
        grant_asset="coins",
        grant_amount=100,
    )
    asyncio.run(monetization.save_product(product))
    assert database.product_catalog.documents[0]["product_id"] == "coins_pack"
    placement = AdPlacement("rewarded_shop", "game_1", "rewarded", "coins_50")
    asyncio.run(monetization.save_placement(placement))
    decision = AdDecision(
        "decision-1",
        "rewarded_shop",
        "game_1",
        "player-1",
        "rewarded",
        "session-1",
        True,
        "eligible",
        NOW,
    )
    asyncio.run(monetization.save_decision(decision))
    ad_outcome = AdOutcomeRecord(
        "outcome-1",
        "decision-1",
        "rewarded_shop",
        "player-1",
        "rewarded",
        "session-1",
        "completed",
        NOW,
        True,
        "coins_50",
    )
    asyncio.run(monetization.save_ad_outcome(ad_outcome))
    offer = Offer(
        "starter_pack",
        "game_1",
        "Starter Pack",
        ("coins_pack",),
        499,
        "USD",
        NOW - timedelta(hours=1),
        NOW + timedelta(days=1),
    )
    asyncio.run(monetization.save_offer(offer))
    offer_exposure = OfferExposure(
        "exposure-1", "starter_pack", "game_1", "player-1", "US", 499, "USD", NOW
    )
    asyncio.run(monetization.save_offer_exposure(offer_exposure))
    purchase = PurchaseRecord(
        "purchase-1",
        "studio-1",
        "game_1",
        "player-1",
        "coins_pack",
        "consumable",
        "apple",
        "",
        "pending",
        "idem-1",
        499,
        "USD",
        NOW,
    )
    asyncio.run(monetization.save_purchase(purchase))
    assert database.purchase_records.documents[0]["purchase_id"] == "purchase-1"
    asyncio.run(
        monetization.record_audit(
            {
                "audit_id": "audit-1",
                "action": "support_access",
                "purchase_id": "purchase-1",
            }
        )
    )
    assert database.purchase_audit.documents[0]["action"] == "support_access"
