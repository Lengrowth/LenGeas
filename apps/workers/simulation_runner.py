"""Celery workflow for headless simulation runs on the simulation queue."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Coroutine, Mapping
from typing import Any, cast

from apps.workers.celery_app import celery_app

_composition: dict[str, Any] = {}


def _resolve_store_call(value: Any) -> Any:
    if not inspect.isawaitable(value):
        return value
    if not inspect.iscoroutine(value):
        raise RuntimeError("simulation_store_awaitable_unsupported")
    coroutine = cast(Coroutine[Any, Any, Any], value)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    coroutine.close()
    raise RuntimeError("simulation_store_async_context_required")


def _save_run(run_store: Any, manifest: dict[str, Any]) -> None:
    if run_store is None or not hasattr(run_store, "save_run"):
        return
    _resolve_store_call(run_store.save_run(manifest))


def configure_simulation(
    runner: Any,
    *,
    spec_loader: Callable[[str], Any],
    checkpoint_store: Any,
    artifact_store: Any,
    run_store: Any | None = None,
) -> None:
    """Wire the runner, pinned-spec loader, checkpoint store, and R2 artifacts."""
    _composition.update(
        runner=runner,
        spec_loader=spec_loader,
        checkpoint_store=checkpoint_store,
        artifact_store=artifact_store,
        run_store=run_store,
    )


def _require() -> dict[str, Any]:
    if "runner" not in _composition:
        raise RuntimeError("simulation_runner_unconfigured")
    return _composition


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.simulation.start",
    queue="simulation",
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=120,
    soft_time_limit=30,
    time_limit=60,
)
def start_run(
    self: Any,
    spec_digest: str,
    studio_id: str,
    game_id: str,
) -> dict[str, Any]:
    """Start or resume one pinned simulation run and return its manifest."""
    del self
    composition = _require()
    spec = composition["spec_loader"](spec_digest)
    if spec.digest != spec_digest:
        raise RuntimeError("simulation_spec_digest_mismatch")
    try:
        result = composition["runner"].run(
            spec,
            studio_id=studio_id,
            game_id=game_id,
            checkpoint_store=composition["checkpoint_store"],
            artifact_store=composition["artifact_store"],
        )
    except Exception as error:
        if str(error) != "simulation_interrupted":
            raise
        return {"spec_digest": spec_digest, "status": "interrupted"}
    manifest: dict[str, Any] = dict(result.manifest())
    _save_run(composition.get("run_store"), manifest)
    return manifest


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.simulation.run_shard",
    queue="simulation",
    max_retries=5,
    retry_backoff=True,
    retry_backoff_max=300,
    soft_time_limit=900,
    time_limit=960,
)
def run_shard(
    self: Any,
    spec_digest: str,
    studio_id: str,
    game_id: str,
    stop_after_samples: int | None = None,
) -> dict[str, Any]:
    """Execute a resumable shard; Spot termination leaves checkpointed progress."""
    del self
    composition = _require()
    spec = composition["spec_loader"](spec_digest)
    if spec.digest != spec_digest:
        raise RuntimeError("simulation_spec_digest_mismatch")
    stop_at = stop_after_samples
    should_stop = None if stop_at is None else (lambda completed: completed >= stop_at)
    try:
        result = composition["runner"].run(
            spec,
            studio_id=studio_id,
            game_id=game_id,
            checkpoint_store=composition["checkpoint_store"],
            artifact_store=composition["artifact_store"],
            should_stop=should_stop,
        )
    except Exception as error:
        if str(error) != "simulation_interrupted":
            raise
        checkpoint = composition["checkpoint_store"].load(spec_digest)
        return {
            "spec_digest": spec_digest,
            "status": "interrupted",
            "completed_samples": checkpoint.completed if checkpoint is not None else 0,
        }
    manifest: dict[str, Any] = dict(result.manifest())
    return manifest


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.simulation.aggregate",
    queue="simulation",
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=120,
    soft_time_limit=120,
    time_limit=180,
)
def aggregate_run(
    self: Any,
    spec_digest: str,
    studio_id: str,
    game_id: str,
) -> dict[str, Any]:
    """Aggregate checkpointed samples into the content-addressed run result."""
    del self
    composition = _require()
    spec = composition["spec_loader"](spec_digest)
    if spec.digest != spec_digest:
        raise RuntimeError("simulation_spec_digest_mismatch")
    result = composition["runner"].run(
        spec,
        studio_id=studio_id,
        game_id=game_id,
        checkpoint_store=composition["checkpoint_store"],
        artifact_store=composition["artifact_store"],
    )
    manifest: dict[str, Any] = dict(result.manifest())
    _save_run(composition.get("run_store"), manifest)
    return manifest


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.simulation.cancel",
    queue="simulation",
    max_retries=1,
    soft_time_limit=15,
    time_limit=30,
)
def cancel_run(self: Any, spec_digest: str, reason: str) -> dict[str, Any]:
    """Cancel a queued/running run by marking its operation terminal."""
    del self
    composition = _require()
    run_store = composition.get("run_store")
    if run_store is not None and hasattr(run_store, "cancel_run"):
        _resolve_store_call(run_store.cancel_run(spec_digest, reason))
    return {"spec_digest": spec_digest, "status": "cancelled", "reason": reason}


def simulation_manifest(result: Mapping[str, Any]) -> dict[str, Any]:
    """Project one result manifest into the Studio/API status shape."""
    return {
        "spec_digest": result.get("spec_digest"),
        "result_digest": result.get("result_digest"),
        "status": result.get("status"),
        "completed_samples": result.get("completed_samples"),
        "total_samples": result.get("total_samples"),
        "artifacts": dict(result.get("artifacts", {})),
        "runtime": dict(result.get("runtime", {})),
    }
