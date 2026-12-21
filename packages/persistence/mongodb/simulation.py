"""MongoDB adapters for simulation runs, checkpoints, and samples."""

from __future__ import annotations

from typing import Any

from packages.simulation.metrics import SampleOutcome
from packages.simulation.runner import SimulationCheckpoint


class MongoSimulationCheckpointStore:
    """Checkpoint documents in `simulation_checkpoints`, keyed by spec digest."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.checkpoints = database.simulation_checkpoints
        self.runs = database.simulation_runs
        self.samples = database.simulation_samples

    async def ensure_indexes(self) -> None:
        await self.checkpoints.create_index("spec_digest", unique=True, name="uq_simulation_spec")
        await self.runs.create_index("spec_digest", unique=True, name="uq_simulation_run_spec")
        await self.runs.create_index(
            [("studio_id", 1), ("game_id", 1), ("created_at", -1)], name="simulation_run_scope"
        )
        await self.samples.create_index(
            [("spec_digest", 1), ("sample_key", 1)], unique=True, name="uq_simulation_sample"
        )

    def load(self, spec_digest: str) -> SimulationCheckpoint | None:
        raise RuntimeError("mongo_async_required")

    async def load_async(self, spec_digest: str) -> SimulationCheckpoint | None:
        document = await self.checkpoints.find_one({"spec_digest": spec_digest})
        if document is None:
            return None
        outcomes = tuple(
            SampleOutcome(
                str(item["key"]),
                str(item["profile_kind"]),
                int(item["profile_index"]),
                int(item["member"]),
                int(item["seed_index"]),
                int(item["seed"]),
                str(item["digest"]),
                dict(item["metrics"]),
            )
            for item in document.get("outcomes", [])
        )
        return SimulationCheckpoint(
            str(document["spec_digest"]),
            tuple(str(key) for key in document.get("completed_keys", [])),
            outcomes,
        )

    async def save_async(self, checkpoint: SimulationCheckpoint) -> None:
        await self.checkpoints.update_one(
            {"spec_digest": checkpoint.spec_digest},
            {
                "$set": {
                    "spec_digest": checkpoint.spec_digest,
                    "completed_keys": list(checkpoint.completed_keys),
                    "outcomes": [outcome.as_dict() for outcome in checkpoint.outcomes],
                    "completed": checkpoint.completed,
                }
            },
            upsert=True,
        )

    async def save_run(self, manifest: dict[str, Any]) -> None:
        await self.runs.update_one(
            {"spec_digest": manifest["spec_digest"]},
            {"$set": dict(manifest)},
            upsert=True,
        )

    async def save_sample(self, spec_digest: str, outcome: SampleOutcome) -> None:
        await self.samples.update_one(
            {"spec_digest": spec_digest, "sample_key": outcome.key},
            {"$set": {"spec_digest": spec_digest, "sample_key": outcome.key, **outcome.as_dict()}},
            upsert=True,
        )
