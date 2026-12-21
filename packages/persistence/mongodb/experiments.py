"""MongoDB adapters for experiments, assignments, exposures, and outcomes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from packages.domain.experiments import Assignment, Exposure, Outcome


class MongoExperimentRepository:
    """Experiments and their immutable assignment/exposure records."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.experiments = database.experiments
        self.assignments = database.experiment_assignments
        self.exposures = database.experiment_exposures
        self.outcomes = database.experiment_outcomes

    async def ensure_indexes(self) -> None:
        await self.experiments.create_index("experiment_id", unique=True, name="uq_experiment_id")
        await self.experiments.create_index(
            [("studio_id", 1), ("game_id", 1), ("layer", 1), ("status", 1)],
            name="experiment_layer_scope",
        )
        await self.assignments.create_index(
            [("experiment_id", 1), ("player_id", 1)], unique=True, name="uq_experiment_assignment"
        )
        await self.assignments.create_index(
            [("experiment_id", 1), ("layer", 1), ("variant", 1)],
            name="experiment_assignment_cohort",
        )
        await self.exposures.create_index(
            [("experiment_id", 1), ("player_id", 1)], unique=True, name="uq_experiment_exposure"
        )
        await self.outcomes.create_index(
            [("experiment_id", 1), ("player_id", 1), ("metric", 1)],
            name="experiment_outcome_player_metric",
        )

    async def save_experiment(self, document: dict[str, Any]) -> None:
        await self.experiments.update_one(
            {"experiment_id": document["experiment_id"]},
            {"$set": dict(document)},
            upsert=True,
        )

    async def load_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        document = await self.experiments.find_one({"experiment_id": experiment_id})
        if document is None:
            return None
        document.pop("_id", None)
        return dict(document)

    async def save_assignment(self, assignment: Assignment) -> None:
        await self.assignments.update_one(
            {"experiment_id": assignment.experiment_id, "player_id": assignment.player_id},
            {"$set": assignment.as_dict()},
            upsert=True,
        )

    async def load_assignment(self, experiment_id: str, player_id: str) -> dict[str, Any] | None:
        document = await self.assignments.find_one(
            {"experiment_id": experiment_id, "player_id": player_id}
        )
        if document is None:
            return None
        document.pop("_id", None)
        return dict(document)

    async def save_exposure(self, exposure: Exposure) -> None:
        await self.exposures.update_one(
            {"experiment_id": exposure.experiment_id, "player_id": exposure.player_id},
            {"$setOnInsert": exposure.as_dict()},
            upsert=True,
        )

    async def exposures_for(self, experiment_id: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        async for document in self.exposures.find({"experiment_id": experiment_id}):
            document.pop("_id", None)
            found.append(dict(document))
        return found

    async def save_outcome(self, outcome: Outcome, *, occurred_at: datetime) -> None:
        await self.outcomes.insert_one({**outcome.as_dict(), "occurred_at": occurred_at})
