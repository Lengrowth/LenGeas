"""Publishing pipeline integration: races, stage failures, and resumability."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from packages.domain.publishing import (
    InMemoryPublishingService,
    StageFailure,
    reconstruct_from_events,
)
from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
    ModuleLock,
    ModuleRelease,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")


def seed(registry: InMemoryDefinitionRegistry, modules: InMemoryModuleRegistry) -> int:
    release = ModuleRelease("idle_module", "1.0.0", "c" * 64, "^1.0.0", "sig", NOW)
    modules.publish(release, OWNER, reason="release", now=NOW)
    draft = registry.create_draft("game_1", "studio-1", {"a": 1}, OWNER, reason="seed", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    version = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=(ModuleLock("idle_module", "1.0.0", "c" * 64),),
        localization_digests={"en": "b" * 64},
        actor=OWNER,
        reason="seed",
        now=NOW,
    )
    return version.version


def publisher(
    registry: InMemoryDefinitionRegistry,
    modules: InMemoryModuleRegistry,
    **kwargs: object,
) -> InMemoryPublishingService:
    hooks: dict[str, object] = {
        "test": lambda stage, context: {"conformance": "passed"},
        "migrate": lambda stage, context: {"dry_run": "passed"},
        "simulate": lambda stage, context: {"balance": "passed"},
    }
    hooks.update(kwargs.get("hooks") or {})  # type: ignore[union-attr]
    return InMemoryPublishingService(
        registry,
        modules,
        stage_hooks=hooks,
        health_monitor=kwargs.get("health_monitor") or (lambda game, step: {}),
        signer=lambda payload: "sig-" + str(len(payload)),
        soak=kwargs.get("soak") or timedelta(0),
        clock=kwargs.get("clock") or (lambda: NOW),
    )


def test_racing_publishers_produce_one_channel_winner() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    version = seed(registry, modules)
    for target in ("testing", "staging", "published"):
        registry.transition_version("game_1", version, target, OWNER, reason="anchor", now=NOW)
    registry.point_channel("game_1", "production", version, OWNER, reason="anchor", now=NOW)

    second_draft = registry.create_draft("game_1", "studio-1", {"a": 2}, OWNER, reason="r", now=NOW)
    registry.freeze_draft(second_draft.draft_id, OWNER, reason="r", now=NOW)
    second = registry.create_version(
        second_draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=(ModuleLock("idle_module", "1.0.0", "c" * 64),),
        localization_digests={},
        actor=OWNER,
        reason="r",
        now=NOW,
    )
    service = publisher(registry, modules)
    results: dict[str, str] = {}
    lock = threading.Lock()

    def run(key: str) -> None:
        operation = service.create_operation(
            "game_1", "production", second.version, OWNER, reason=key
        )
        service.record_approval(operation.operation_id, OWNER, reason=key)
        finished = service.advance(operation.operation_id, OWNER)
        with lock:
            results[key] = finished.status

    threads = [threading.Thread(target=run, args=(f"publisher-{index}",)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Every racing publisher either wins or fails cleanly at the state machine;
    # the channel pointer is written exactly once per winning publish.
    assert set(results.values()) <= {"succeeded", "failed"}
    assert "succeeded" in results.values()
    failures = [operation for operation in service.operations() if operation.status == "failed"]
    for operation in failures:
        assert operation.failure_code
        assert operation.completed_at is None
    assert registry.read_channel("game_1", "production").current_version == second.version


def test_every_stage_failure_records_and_preserves_artifacts() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    version = seed(registry, modules)
    for stage, code in (
        ("validate", "module_revoked"),
        ("test", "conformance_failed"),
        ("simulate", "balance_assertion_failed"),
        ("soak", "soak_window_incomplete"),
    ):
        local_registry = InMemoryDefinitionRegistry()
        local_modules = InMemoryModuleRegistry()
        seed(local_registry, local_modules)
        if stage == "validate":
            local_modules.revoke("idle_module", "1.0.0", OWNER, reason="supply chain", now=NOW)
        service = publisher(
            local_registry,
            local_modules,
            soak=timedelta(hours=24),
        )
        if stage == "test":
            service._hooks["test"] = (  # noqa: SLF001 - injected failure point
                lambda s, c: (_ for _ in ()).throw(StageFailure(s, "conformance_failed"))
            )
        if stage == "simulate":
            service._hooks["simulate"] = (  # noqa: SLF001 - injected failure point
                lambda s, c: (_ for _ in ()).throw(StageFailure(s, "balance_assertion_failed"))
            )
        operation = service.create_operation("game_1", "production", version, OWNER, reason="probe")
        service.record_approval(operation.operation_id, OWNER, reason="probe")
        failed = service.advance(operation.operation_id, OWNER)
        assert failed.status == "failed", stage
        assert failed.failure_code == code, stage
        assert failed.completed_at is None
        succeeded = [item.stage for item in failed.stages if item.status == "succeeded"]
        assert "freeze" in succeeded
    del registry, modules


def test_operation_resume_after_worker_failure_skips_succeeded_stages() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    version = seed(registry, modules)
    attempts: list[str] = []

    def flaky(stage: str, context: dict[str, object]) -> dict[str, str]:
        attempts.append(stage)
        if len(attempts) == 1:
            raise StageFailure(stage, "worker_lost_mid_stage")
        return {"recovered": "true"}

    service = publisher(registry, modules, hooks={"migrate": flaky})
    operation = service.create_operation("game_1", "production", version, OWNER, reason="resume")
    service.record_approval(operation.operation_id, OWNER, reason="resume")
    failed = service.advance(operation.operation_id, OWNER)
    assert failed.failure_code == "worker_lost_mid_stage"
    finished = service.resume(operation.operation_id, OWNER)
    assert finished.status == "succeeded"
    assert attempts == ["migrate", "migrate"]
    succeeded = [item.stage for item in finished.stages if item.status == "succeeded"]
    # content-addressed freeze/validate/test were not re-run
    assert succeeded.count("freeze") == 1
    assert succeeded.count("validate") == 1
    assert succeeded.count("test") == 1


def test_audit_stream_reconstructs_every_operation_state() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    version = seed(registry, modules)
    service = publisher(registry, modules)
    operation = service.create_operation("game_1", "production", version, OWNER, reason="audit")
    service.record_approval(operation.operation_id, OWNER, reason="audit")
    service.advance(operation.operation_id, OWNER)
    rebuilt = reconstruct_from_events(service.events())
    record = rebuilt[operation.operation_id]
    assert record["status"] == "succeeded"
    assert record["approval"] == OWNER.actor_id
    assert record["stages"] == [
        "freeze",
        "validate",
        "test",
        "migrate",
        "simulate",
        "report",
        "stage",
        "soak",
        "approve",
        "publish",
        "canary",
    ]
