"""Create and validate the Phase evidence manifest without hidden state."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_PATHS = (
    ".tool-versions",
    "Taskfile.yml",
    "package.json",
    "pnpm-lock.yaml",
    "pyproject.toml",
    ".gitignore",
    "uv.lock",
    "compose.yaml",
    ".github",
    "infrastructure/docker",
    "infrastructure/aws",
    "packages/schemas/evidence/phase-manifest.schema.json",
    "packages/shared-types/generated",
    "tools/dev",
    "tests",
    "docs/evidence/phase-01/operations/server-bundle-manifest.json",
    "docs/evidence/phase-01/operations/server-runtime.json",
)
PHASE02_ARTIFACT_PATHS = (
    "infrastructure/terraform",
    "infrastructure/policies",
    "tools/dev/phase02_checks.py",
    "docs/runbooks",
    "docs/evidence/phase-02/tasks",
    "docs/evidence/phase-02/security",
    "docs/evidence/phase-02/performance",
    "docs/evidence/phase-02/operations",
    "docs/phases/02-cloud-foundation.md",
)
PHASE03_ARTIFACT_PATHS = (
    ".github/workflows/verify.yml",
    "pyproject.toml",
    "uv.lock",
    "packages/domain/identity",
    "packages/domain/tenancy",
    "packages/domain/authorization",
    "packages/domain/audit",
    "packages/domain/coordination.py",
    "packages/domain/coordination_memory.py",
    "packages/persistence/mongodb",
    "apps/api/app/composition.py",
    "apps/api/app/e2e.py",
    "apps/api/app/auth",
    "apps/api/app/main.py",
    "apps/api/app/users",
    "apps/api/app/players",
    "apps/api/app/studios",
    "apps/api/app/permissions",
    "apps/api/app/audit",
    "packages/schemas/api/v1",
    "tests/unit/identity",
    "tests/property/identity",
    "tests/contract/identity",
    "tests/integration/identity",
    "tests/e2e/identity",
    "tests/security/identity",
    "docs/evidence/phase-03/tasks",
    "docs/evidence/phase-03/security",
    "docs/evidence/phase-03/performance",
    "docs/evidence/phase-03/operations",
    "docs/phases/03-identity-tenancy-authorization.md",
    "docs/evidence/phase-03/handoff.md",
    "docs/evidence/phase-03/blockers.md",
    "docs/evidence/phase-03/decisions.md",
    "docs/evidence/phase-03/commands.ndjson",
    "docs/evidence/phase-03/test-report.xml",
    "docs/evidence/phase-03/coverage.json",
    ".env.example",
)
PHASE04_ARTIFACT_PATHS = (
    "packages/schemas/definition/v0.1",
    "packages/schemas/definition_runtime.py",
    "packages/schemas/definition_validation.py",
    "tools/dev/definition_schemas.py",
    "tools/dev/definition_cli.py",
    "tools/dev/sign_definition_release.py",
    "tools/dev/generate_definition_models.py",
    "tools/dev/generate.py",
    "packages/sdk-python/definition_v0_1.py",
    "packages/sdk-typescript/src/definition-v0_1.ts",
    "packages/sdk-typescript/package.json",
    "packages/sdk-typescript/README.md",
    "pnpm-lock.yaml",
    "tests/unit/definitions",
    "tests/security/definitions",
    "tests/conformance/fixtures/definitions",
    "docs/phases/04-definition-schema.md",
    "docs/05-game-definition-schema-v0.1.md",
    "docs/14-mechanics-packages.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/governance/traceability-matrix.generated.md",
    "docs/reference/definition-schema-v0.1.md",
    "docs/reference/definition-schema-compatibility.md",
    "Taskfile.yml",
    "tools/dev/task_runner.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/typecheck.py",
    "docs/evidence/phase-04/blockers.md",
    "docs/evidence/phase-04/decisions.md",
    "docs/evidence/phase-04/handoff.md",
    "docs/evidence/phase-04/commands.ndjson",
    "docs/evidence/phase-04/test-report.xml",
    "docs/evidence/phase-04/coverage.json",
    "docs/evidence/phase-04/tasks",
    "docs/evidence/phase-04/security",
    "docs/evidence/phase-04/performance",
    "docs/evidence/phase-04/operations",
)
PHASE05_ARTIFACT_PATHS = (
    "packages/runtime/src/lengeas_runtime",
    "packages/runtime/__init__.py",
    "packages/runtime/README.md",
    "packages/domain/actions.py",
    "packages/domain/event_delivery.py",
    "packages/persistence/mongodb/actions.py",
    "packages/persistence/mongodb/event_inbox.py",
    "apps/api/app/runtime_api.py",
    "pyproject.toml",
    ".gitignore",
    "Taskfile.yml",
    ".github/workflows/verify.yml",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/generate.py",
    "tools/dev/runtime_benchmark.py",
    "tools/dev/runtime_replay.py",
    "tools/dev/runtime_reference.py",
    "docs/06-runtime-and-rules.md",
    "docs/reference/runtime-v1.md",
    "docs/phases/05-runtime-primitives.md",
    "docs/23-traceability-matrix.md",
    "tests/unit/runtime",
    "tests/property/runtime",
    "tests/contract/runtime",
    "tests/integration/runtime",
    "tests/e2e/runtime",
    "tests/security/runtime",
    "tests/performance/runtime",
    "tests/determinism/runtime",
    "docs/evidence/phase-05/tasks",
    "docs/evidence/phase-05/security",
    "docs/evidence/phase-05/performance",
    "docs/evidence/phase-05/operations",
    "docs/evidence/phase-05/handoff.md",
    "docs/evidence/phase-05/blockers.md",
    "docs/evidence/phase-05/decisions.md",
    "docs/evidence/phase-05/commands.ndjson",
    "docs/evidence/phase-05/test-report.xml",
    "docs/evidence/phase-05/coverage.json",
)
PHASE06_ARTIFACT_PATHS = (
    "pyproject.toml",
    "uv.lock",
    "Taskfile.yml",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/value_qualification.py",
    "apps/api/app/state_economy_api.py",
    "apps/workers/reconciliation.py",
    "packages/domain/player_state.py",
    "packages/domain/economy.py",
    "packages/domain/economy_runtime.py",
    "packages/domain/inventory.py",
    "packages/domain/entitlements.py",
    "packages/domain/cross_game.py",
    "packages/domain/reconciliation.py",
    "packages/domain/providers",
    "packages/persistence/mongodb/player_state.py",
    "packages/persistence/mongodb/state_economy.py",
    "packages/persistence/mongodb/inventory.py",
    "packages/persistence/mongodb/cross_game.py",
    "packages/persistence/mongodb/reconciliation.py",
    "packages/schemas/domain",
    "tests/unit/phase06",
    "tests/property/phase06",
    "tests/contract/phase06",
    "tests/integration/phase06",
    "tests/e2e/phase06",
    "tests/security/phase06",
    "tests/performance/phase06",
    ".github/workflows/phase-06-qualification.yml",
    "docs/phases/06-state-economy-inventory.md",
    "docs/07-data-and-persistence.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/governance/traceability-matrix.generated.md",
    "docs/reference/state-economy-inventory-v1.md",
    "docs/runbooks/economy-inventory-support.md",
    "docs/evidence/phase-06/tasks/P06-T01.md",
    "docs/evidence/phase-06/tasks/P06-T02.md",
    "docs/evidence/phase-06/tasks/P06-T03.md",
    "docs/evidence/phase-06/tasks/P06-T04.md",
    "docs/evidence/phase-06/tasks/P06-T05.md",
    "docs/evidence/phase-06/tasks/P06-T06.md",
    "docs/evidence/phase-06/tasks/P06-T07.md",
    "docs/evidence/phase-06/tasks/P06-T08.md",
    "docs/evidence/phase-06/security/README.md",
    "docs/evidence/phase-06/performance/README.md",
    "docs/evidence/phase-06/performance/local-smoke.json",
    "docs/evidence/phase-06/performance/hosted-qualification.json",
    "docs/evidence/phase-06/performance/partitions",
    "docs/evidence/phase-06/operations/README.md",
    "docs/evidence/phase-06/blockers.md",
    "docs/evidence/phase-06/decisions.md",
    "docs/evidence/phase-06/handoff.md",
    "docs/evidence/phase-06/commands.ndjson",
    "docs/evidence/phase-06/test-report.xml",
    "docs/evidence/phase-06/coverage.json",
)
PHASE07_ARTIFACT_PATHS = (
    "Taskfile.yml",
    "tsconfig.json",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/generate.py",
    "tools/dev/typecheck.py",
    "tools/dev/ci_checks.py",
    "tools/dev/sdk_generate.py",
    "tools/dev/sdk_conformance.py",
    "tools/dev/sdk_release.py",
    "apps/api/app/progression_api.py",
    "packages/domain/progression.py",
    "packages/domain/progression_runtime.py",
    "packages/domain/quests.py",
    "packages/domain/achievements.py",
    "packages/domain/modifiers.py",
    "packages/persistence/mongodb/progression.py",
    "packages/schemas/sdk",
    "packages/sdk-python/lengeas_sdk",
    "packages/sdk-python/pyproject.toml",
    "packages/sdk-python/README.md",
    "packages/sdk-typescript/src",
    "packages/sdk-typescript/README.md",
    "packages/sdk-csharp",
    "packages/sdk-kotlin",
    "packages/sdk-swift",
    "tests/unit/phase07",
    "tests/property/phase07",
    "tests/contract/phase07",
    "tests/integration/phase07",
    "tests/e2e/phase07",
    "tests/security/phase07",
    "tests/performance/phase07",
    "tests/contract/sdk-conformance",
    ".github/workflows/phase-07-qualification.yml",
    "docs/phases/07-progression-and-sdks.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/governance/traceability-matrix.generated.md",
    "docs/reference/progression-quests-achievements-v1.md",
    "docs/reference/sdks-v1.md",
    "docs/runbooks/progression-support.md",
    "docs/evidence/phase-07/tasks/P07-T01.md",
    "docs/evidence/phase-07/tasks/P07-T02.md",
    "docs/evidence/phase-07/tasks/P07-T03.md",
    "docs/evidence/phase-07/tasks/P07-T04.md",
    "docs/evidence/phase-07/tasks/P07-T05.md",
    "docs/evidence/phase-07/tasks/P07-T06.md",
    "docs/evidence/phase-07/tasks/P07-T07.md",
    "docs/evidence/phase-07/tasks/P07-T08.md",
    "docs/evidence/phase-07/security/README.md",
    "docs/evidence/phase-07/performance/README.md",
    "docs/evidence/phase-07/performance/local-parity.json",
    "docs/evidence/phase-07/performance/hosted-qualification.json",
    "docs/evidence/phase-07/operations/README.md",
    "docs/evidence/phase-07/blockers.md",
    "docs/evidence/phase-07/decisions.md",
    "docs/evidence/phase-07/handoff.md",
    "docs/evidence/phase-07/commands.ndjson",
    "docs/evidence/phase-07/test-report.xml",
    "docs/evidence/phase-07/coverage.json",
)
PHASE08_ARTIFACT_PATHS = (
    "Taskfile.yml",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "apps/api/app/registry_api.py",
    "apps/api/app/liveops_api.py",
    "apps/workers/publishing_workflow.py",
    "apps/workers/asset_worker",
    "packages/domain/registry.py",
    "packages/domain/publishing.py",
    "packages/domain/definition_migration.py",
    "packages/domain/remote_config.py",
    "packages/domain/liveops.py",
    "packages/domain/assets.py",
    "packages/domain/localization.py",
    "packages/persistence/mongodb/registry.py",
    "packages/persistence/r2",
    "packages/schemas/domain/definition-version.schema.json",
    "packages/schemas/domain/remote-override.schema.json",
    "tests/unit/phase08",
    "tests/contract/publishing",
    "tests/integration/publishing",
    "tests/e2e/publishing",
    "tests/security/publishing",
    ".github/workflows/phase-08-qualification.yml",
    "docs/phases/08-registry-publishing-liveops.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/governance/traceability-matrix.generated.md",
    "docs/reference/registry-publishing-liveops-v1.md",
    "docs/runbooks/definition-publish.md",
    "docs/runbooks/definition-rollback.md",
    "docs/runbooks/bad-definition.md",
    "docs/runbooks/module-revocation.md",
    "docs/runbooks/liveops-kill-switch.md",
    "docs/evidence/phase-08/tasks/P08-T01.md",
    "docs/evidence/phase-08/tasks/P08-T02.md",
    "docs/evidence/phase-08/tasks/P08-T03.md",
    "docs/evidence/phase-08/tasks/P08-T04.md",
    "docs/evidence/phase-08/tasks/P08-T05.md",
    "docs/evidence/phase-08/tasks/P08-T06.md",
    "docs/evidence/phase-08/tasks/P08-T07.md",
    "docs/evidence/phase-08/tasks/P08-T08.md",
    "docs/evidence/phase-08/tasks/P08-T09.md",
    "docs/evidence/phase-08/security/README.md",
    "docs/evidence/phase-08/performance/README.md",
    "docs/evidence/phase-08/performance/hosted-qualification.json",
    "docs/evidence/phase-08/operations/README.md",
    "docs/evidence/phase-08/blockers.md",
    "docs/evidence/phase-08/decisions.md",
    "docs/evidence/phase-08/handoff.md",
    "docs/evidence/phase-08/commands.ndjson",
    "docs/evidence/phase-08/test-report.xml",
    "docs/evidence/phase-08/coverage.json",
)
PHASE08_TASKS = tuple(f"P08-T0{number}" for number in range(1, 10))
PHASE09_ARTIFACT_PATHS = (
    "Taskfile.yml",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/save_migration_cli.py",
    "apps/api/app/sync_api.py",
    "packages/domain/saves.py",
    "packages/domain/save_migrations.py",
    "packages/domain/journal.py",
    "packages/domain/sync.py",
    "packages/domain/offline_progress.py",
    "packages/domain/sync_security.py",
    "packages/persistence/mongodb/saves.py",
    "tests/conformance/fixtures/saves",
    "tests/unit/phase09",
    "tests/contract/saves",
    "tests/integration/saves",
    "tests/e2e/saves",
    "tests/security/saves",
    ".github/workflows/phase-09-qualification.yml",
    "docs/phases/09-saves-and-offline-sync.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/reference/saves-offline-sync-v1.md",
    "docs/runbooks/save-sync-support.md",
    "docs/evidence/phase-09/tasks/P09-T01.md",
    "docs/evidence/phase-09/tasks/P09-T02.md",
    "docs/evidence/phase-09/tasks/P09-T03.md",
    "docs/evidence/phase-09/tasks/P09-T04.md",
    "docs/evidence/phase-09/tasks/P09-T05.md",
    "docs/evidence/phase-09/tasks/P09-T06.md",
    "docs/evidence/phase-09/tasks/P09-T07.md",
    "docs/evidence/phase-09/tasks/P09-T08.md",
    "docs/evidence/phase-09/security/README.md",
    "docs/evidence/phase-09/performance/README.md",
    "docs/evidence/phase-09/performance/hosted-qualification.json",
    "docs/evidence/phase-09/operations/README.md",
    "docs/evidence/phase-09/blockers.md",
    "docs/evidence/phase-09/decisions.md",
    "docs/evidence/phase-09/handoff.md",
    "docs/evidence/phase-09/commands.ndjson",
    "docs/evidence/phase-09/test-report.xml",
    "docs/evidence/phase-09/coverage.json",
)
PHASE09_TASKS = tuple(f"P09-T0{number}" for number in range(1, 9))
PHASE10_ARTIFACT_PATHS = (
    "Taskfile.yml",
    "pyproject.toml",
    "uv.lock",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/ci_checks.py",
    "apps/workers/celery_app.py",
    "apps/workers/monitoring.py",
    "apps/workers/outbox_publisher.py",
    "apps/workers/timer_scheduler.py",
    "apps/workers/analytics_ingest.py",
    "apps/workers/data_quality.py",
    "apps/workers/notifications_worker.py",
    "apps/api/app/analytics_api.py",
    "apps/api/app/notifications_api.py",
    "packages/domain/outbox.py",
    "packages/domain/event_catalog.py",
    "packages/domain/event_consumers.py",
    "packages/domain/task_catalog.py",
    "packages/domain/tasks.py",
    "packages/domain/timers.py",
    "packages/domain/telemetry.py",
    "packages/domain/analytics",
    "packages/domain/notifications",
    "packages/persistence/mongodb/outbox.py",
    "packages/persistence/mongodb/consumer_offsets.py",
    "packages/persistence/mongodb/task_idempotency.py",
    "packages/persistence/mongodb/timers.py",
    "packages/persistence/mongodb/analytics.py",
    "packages/persistence/mongodb/notifications.py",
    "packages/persistence/r2/analytics.py",
    "packages/schemas/events",
    "packages/schemas/tasks",
    "packages/schemas/analytics",
    "tests/unit/phase10",
    "tests/property/phase10",
    "tests/contract/events",
    "tests/integration/events",
    "tests/e2e/events",
    "tests/security/events",
    "tests/performance/phase10",
    "infrastructure/observability",
    "infrastructure/terraform/modules/msk/topics.tf",
    "infrastructure/terraform/modules/r2/analytics.tf",
    ".github/workflows/phase-10-qualification.yml",
    "docs/phases/10-events-jobs-timers-analytics.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/reference/events-jobs-timers-analytics-v1.md",
    "docs/runbooks/outbox-stall.md",
    "docs/runbooks/kafka-lag.md",
    "docs/runbooks/queue-backlog.md",
    "docs/runbooks/timer-backlog.md",
    "docs/runbooks/analytics-partitions.md",
    "docs/runbooks/notifications-delivery.md",
    "docs/evidence/phase-10/tasks/P10-T01.md",
    "docs/evidence/phase-10/tasks/P10-T02.md",
    "docs/evidence/phase-10/tasks/P10-T03.md",
    "docs/evidence/phase-10/tasks/P10-T04.md",
    "docs/evidence/phase-10/tasks/P10-T05.md",
    "docs/evidence/phase-10/tasks/P10-T06.md",
    "docs/evidence/phase-10/tasks/P10-T07.md",
    "docs/evidence/phase-10/tasks/P10-T08.md",
    "docs/evidence/phase-10/tasks/P10-T09.md",
    "docs/evidence/phase-10/security/README.md",
    "docs/evidence/phase-10/performance/README.md",
    "docs/evidence/phase-10/performance/hosted-qualification.json",
    "docs/evidence/phase-10/operations/README.md",
    "docs/evidence/phase-10/blockers.md",
    "docs/evidence/phase-10/decisions.md",
    "docs/evidence/phase-10/handoff.md",
    "docs/evidence/phase-10/commands.ndjson",
    "docs/evidence/phase-10/test-report.xml",
    "docs/evidence/phase-10/coverage.json",
)
PHASE10_TASKS = tuple(f"P10-T0{number}" for number in range(1, 10))
PHASE11_ARTIFACT_PATHS = (
    "Taskfile.yml",
    "pyproject.toml",
    "uv.lock",
    "tools/dev/test_harness.py",
    "tools/dev/evidence.py",
    "tools/dev/phase_gate.py",
    "tools/dev/ci_checks.py",
    "tools/dev/phase11_corpus.py",
    ".github/workflows/phase-11-qualification.yml",
    "packages/domain/simulation_spec.py",
    "packages/domain/balance_assertions.py",
    "packages/domain/experiments.py",
    "packages/domain/release_gate.py",
    "packages/domain/studio_views.py",
    "packages/domain/monetization",
    "packages/domain/entitlements.py",
    "packages/domain/publishing.py",
    "packages/simulation",
    "packages/persistence/mongodb/simulation.py",
    "packages/persistence/mongodb/experiments.py",
    "packages/persistence/mongodb/monetization.py",
    "packages/schemas/events/catalog.yaml",
    "packages/schemas/analytics/catalog.yaml",
    "packages/schemas/tasks/catalog.yaml",
    "apps/workers/celery_app.py",
    "apps/workers/simulation_runner.py",
    "apps/api/app/simulation_api.py",
    "apps/api/app/experiments_api.py",
    "apps/api/app/monetization_api.py",
    "apps/studio/src/phase11.ts",
    "apps/studio/src/index.ts",
    "infrastructure/terraform/modules/simulation",
    "infrastructure/terraform/modules/msk/topics.tf",
    "infrastructure/observability/dashboards/platform-services.json",
    "infrastructure/observability/alerts/platform-alerts.json",
    "tests/unit/phase11",
    "tests/property/phase11",
    "tests/contract/simulation",
    "tests/integration/simulation",
    "tests/e2e/simulation",
    "tests/security/simulation",
    "tests/performance/phase11",
    "tests/determinism/phase11",
    "docs/phases/11-simulation-experiments-monetization.md",
    "docs/23-traceability-matrix.md",
    "docs/governance/requirement-register.yaml",
    "docs/governance/requirements.yaml",
    "docs/reference/simulation-experiments-monetization-v1.md",
    "docs/runbooks/simulation-runs.md",
    "docs/runbooks/balance-regression.md",
    "docs/runbooks/experiment-integrity.md",
    "docs/runbooks/monetization-incidents.md",
    "docs/evidence/phase-11/tasks/P11-T01.md",
    "docs/evidence/phase-11/tasks/P11-T02.md",
    "docs/evidence/phase-11/tasks/P11-T03.md",
    "docs/evidence/phase-11/tasks/P11-T04.md",
    "docs/evidence/phase-11/tasks/P11-T05.md",
    "docs/evidence/phase-11/tasks/P11-T06.md",
    "docs/evidence/phase-11/tasks/P11-T07.md",
    "docs/evidence/phase-11/tasks/P11-T08.md",
    "docs/evidence/phase-11/security/README.md",
    "docs/evidence/phase-11/performance/README.md",
    "docs/evidence/phase-11/performance/hosted-qualification.json",
    "docs/evidence/phase-11/operations/README.md",
    "docs/evidence/phase-11/operations/corpus-report.json",
    "docs/evidence/phase-11/blockers.md",
    "docs/evidence/phase-11/decisions.md",
    "docs/evidence/phase-11/handoff.md",
    "docs/evidence/phase-11/commands.ndjson",
    "docs/evidence/phase-11/test-report.xml",
    "docs/evidence/phase-11/coverage.json",
)
PHASE11_TASKS = tuple(f"P11-T0{number}" for number in range(1, 9))
TEXT_SUFFIXES = {
    ".env",
    ".hcl",
    ".js",
    ".json",
    ".jsx",
    ".lock",
    ".md",
    ".pem",
    ".ps1",
    ".py",
    ".sig",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".tf",
    ".yaml",
    ".yml",
}
TEXT_NAMES = {".gitattributes", ".gitignore", "CODEOWNERS", "Dockerfile", "Makefile"}


def normalized_file_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if path.name in TEXT_NAMES or path.suffix.lower() in TEXT_SUFFIXES:
        return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return data


def tracked_files(path: Path) -> list[Path]:
    relative = path.relative_to(ROOT).as_posix()
    output = subprocess.check_output(["git", "ls-files", "-z", "--", relative], cwd=ROOT)
    return [
        ROOT / value.decode("utf-8")
        for value in output.split(b"\0")
        if value and (ROOT / value.decode("utf-8")).is_file()
    ]


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    if path.is_file():
        hasher.update(normalized_file_bytes(path))
    else:
        for child in sorted(
            tracked_files(path), key=lambda item: item.relative_to(path).as_posix()
        ):
            hasher.update(child.relative_to(path).as_posix().encode("utf-8"))
            hasher.update(bytes.fromhex(digest(child)))
    return hasher.hexdigest()


def git_head() -> str:
    evidence_commit = os.environ.get("LENGEAS_EVIDENCE_COMMIT", "").strip()
    if evidence_commit:
        return evidence_commit
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def schema() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads(
            (ROOT / "packages" / "schemas" / "evidence" / "phase-manifest.schema.json").read_text(
                encoding="utf-8"
            )
        ),
    )


def validate_schema(manifest: dict[str, object]) -> None:
    from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]

    errors = sorted(
        Draft202012Validator(schema(), format_checker=FormatChecker()).iter_errors(manifest),
        key=str,
    )
    if errors:
        raise SystemExit(
            "evidence manifest schema validation failed: "
            + "; ".join(error.message for error in errors)
        )


def load_manifest(path: Path) -> dict[str, object]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"evidence manifest could not be read: {error}") from error
    if not isinstance(manifest, dict):
        raise SystemExit("evidence manifest must be a JSON object")
    return manifest


def verify_manifest(manifest: dict[str, object]) -> None:
    validate_schema(manifest)
    artifacts = manifest.get("artifacts", [])
    if not isinstance(artifacts, list):
        raise SystemExit("evidence manifest artifacts must be a list")
    mismatches: list[str] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        relative = str(artifact.get("path", ""))
        expected = str(artifact.get("sha256", ""))
        path = ROOT / relative
        if not path.exists():
            mismatches.append(f"{relative} (missing)")
            continue
        actual = digest(path)
        if expected != actual:
            mismatches.append(f"{relative} (manifest={expected}; actual={actual})")
    if mismatches:
        raise SystemExit("evidence artifact digest mismatches:\n" + "\n".join(mismatches))


def verify_phase03_completeness(manifest: dict[str, object]) -> None:
    required = {
        "manifest.json",
        "handoff.md",
        "blockers.md",
        "decisions.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
    }
    evidence = ROOT / "docs" / "evidence" / "phase-03"
    present = {path.name for path in evidence.iterdir() if path.is_file()}
    present |= {f"tasks/{path.name}" for path in (evidence / "tasks").glob("P03-T*.md")}
    present |= {f"security/{path.name}" for path in (evidence / "security").glob("*")}
    present |= {f"performance/{path.name}" for path in (evidence / "performance").glob("*")}
    present |= {f"operations/{path.name}" for path in (evidence / "operations").glob("*")}
    required |= {f"tasks/P03-T0{number}.md" for number in range(1, 9)}
    required |= {"security/README.md", "performance/README.md", "operations/README.md"}
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 03 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") not in {"in_review", "accepted"} or manifest.get("blockers") != []:
        raise SystemExit("Phase 03 evidence must be in_review or accepted with no blockers")
    if manifest.get("completed_task_ids") != [f"P03-T0{number}" for number in range(1, 9)]:
        raise SystemExit("Phase 03 evidence must list P03-T01 through P03-T08")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures != 0 or errors != 0:
        raise SystemExit("Phase 03 test report contains failures or errors")
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 03 coverage report has no numeric totals.percent_covered")
    if tests < 24:
        raise SystemExit("Phase 03 test report is missing the behavioral regression tests")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    exact_pytest = (
        "pytest -q tests/unit/identity tests/property/identity tests/contract/identity "
        "tests/integration/identity tests/e2e/identity tests/security/identity"
    )
    if exact_pytest not in commands:
        raise SystemExit("Phase 03 evidence does not record the exact identity pytest command")


def verify_phase04_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-04"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/local-smoke.json",
        "operations/README.md",
        *{f"tasks/P04-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 04 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") not in {"in_review", "accepted"} or manifest.get("blockers") != []:
        raise SystemExit("Phase 04 must be in_review or accepted with no entry blockers")
    expected_tasks = [f"P04-T0{number}" for number in range(1, 9)]
    if manifest.get("completed_task_ids") != expected_tasks:
        raise SystemExit("Phase 04 manifest must list P04-T01 through P04-T08")
    task_status = "accepted" if manifest.get("status") == "accepted" else "in_review"
    for task_id in expected_tasks:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if f"`{task_status}`" not in task_text:
            raise SystemExit(f"{task_id} evidence must be {task_status} with the phase status")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 30:
        raise SystemExit("Phase 04 test report must contain at least 30 passing tests")
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 04 coverage report has no numeric totals.percent_covered")


def verify_phase05_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-05"
    required = {
        "manifest.json",
        "handoff.md",
        "blockers.md",
        "decisions.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "operations/README.md",
        *{f"tasks/P05-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 05 evidence is incomplete: " + ", ".join(missing))
    status = manifest.get("status")
    if status not in {"in_review", "accepted"}:
        raise SystemExit("Phase 05 evidence must be in_review or accepted")
    if manifest.get("completed_task_ids") != [f"P05-T0{number}" for number in range(1, 9)]:
        raise SystemExit("Phase 05 manifest must list P05-T01 through P05-T08")
    task_status = "accepted" if status == "accepted" else "in_review"
    for number in range(1, 9):
        task_text = (evidence / "tasks" / f"P05-T0{number}.md").read_text(encoding="utf-8")
        if f"`{task_status}`" not in task_text:
            raise SystemExit(f"P05-T0{number} evidence must be {task_status}")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 30:
        raise SystemExit("Phase 05 report must contain at least 30 passing behavioral tests")
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 05 coverage report has no numeric totals.percent_covered")
    runtime_files = [
        detail.get("summary", {})
        for path, detail in coverage.get("files", {}).items()
        if "packages/runtime/src/lengeas_runtime/" in path.replace("\\", "/")
    ]
    statements = sum(int(item.get("num_statements", 0)) for item in runtime_files)
    covered = sum(int(item.get("covered_lines", 0)) for item in runtime_files)
    runtime_percent = 100 * covered / statements if statements else 0
    if runtime_percent < 95:
        raise SystemExit("Phase 05 core runtime coverage is below the 95% contract")
    branches = sum(int(item.get("num_branches", 0)) for item in runtime_files)
    covered_branches = sum(int(item.get("covered_branches", 0)) for item in runtime_files)
    branch_percent = 100 * covered_branches / branches if branches else 100
    if branch_percent < 95:
        raise SystemExit("Phase 05 core runtime branch coverage is below the 95% contract")


def verify_phase06_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-06"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/hosted-qualification.json",
        "operations/README.md",
        *{f"tasks/P06-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 06 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 06 evidence must remain in_review with no implementation blockers")
    expected_tasks = [f"P06-T0{number}" for number in range(1, 9)]
    if manifest.get("completed_task_ids") != expected_tasks:
        raise SystemExit("Phase 06 manifest must list P06-T01 through P06-T08")
    for task_id in expected_tasks:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 30:
        raise SystemExit(
            "Phase 06 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 06 coverage report has no numeric totals.percent_covered")
    qualification = json.loads(
        (evidence / "performance" / "hosted-qualification.json").read_text(encoding="utf-8")
    )
    partitions = qualification.get("partitions", [])
    if (
        qualification.get("run_result") != "success"
        or qualification.get("operation_count") != 1_000_000_000
        or qualification.get("partition_count") != 100
        or qualification.get("operations_per_partition") != 10_000_000
        or qualification.get("asset_total") != 0
        or qualification.get("raw_operations_retained") is not False
        or len(partitions) != 100
    ):
        raise SystemExit("Phase 06 hosted qualification evidence does not meet the run contract")
    cursor = 0
    for index, partition in enumerate(partitions):
        if (
            partition.get("partition") != index
            or partition.get("operation_start") != cursor
            or partition.get("operation_end_exclusive") - cursor != 10_000_000
            or partition.get("operation_count") != 10_000_000
            or len(partition.get("digest_sha256", "")) != 64
        ):
            raise SystemExit("Phase 06 hosted qualification partition evidence is incomplete")
        cursor = partition["operation_end_exclusive"]
    if cursor != 1_000_000_000:
        raise SystemExit("Phase 06 hosted qualification ranges do not cover one billion operations")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task phase:gate PHASE=06",
        "task evidence PHASE=06",
        "task test:unit -- phase06",
        "task test:property -- phase06",
        "task test:contract -- phase06",
        "task test:integration -- phase06",
        "task test:e2e -- phase06",
        "task test:security -- phase06",
        "task test:performance -- phase06",
        "task lint",
        "task typecheck",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 06 evidence does not record: {command}")


def build_phase06_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-06" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    expected_tasks = [f"P06-T0{number}" for number in range(1, 9)]
    artifacts: list[dict[str, str]] = []
    for value in PHASE06_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 06 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "06",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "celery": "5.6.0",
            "mongodb": "unavailable on workstation",
            "hosted_qualification": (
                f"passed; {qualification['run_url']} on {qualification['workflow_head_sha']}"
            ),
        },
        "completed_task_ids": expected_tasks,
        "requirement_ids": ["RQ-004", "RQ-020"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- phase06",
            "task test:property -- phase06",
            "task test:contract -- phase06",
            "task test:integration -- phase06 (in-memory atomicity and concurrency adapters)",
            "task test:e2e -- phase06 (authenticated state API TestClient)",
            "task test:security -- phase06",
            "task test:performance -- phase06",
            (
                "uv run --frozen python tools/dev/value_qualification.py "
                "(2-partition, 2,000-operation smoke)"
            ),
            "task lint",
            "task typecheck",
            "task phase:gate PHASE=06",
            "task evidence PHASE=06",
            (
                f"GitHub Actions hosted qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
            ),
        ],
        "open_risks": [
            (
                "MongoDB replica-set transaction, index, race, and process-failure tests were "
                "unavailable: Docker and MONGODB_URI are not configured."
            ),
            (
                "Live Apple and Google sandbox verification, webhook delivery, refunds, and "
                "chargebacks were unavailable; only fixture-based provider contracts ran."
            ),
            (
                "Production API principal/repository composition and Celery/RabbitMQ retry "
                "behavior were not exercised on this workstation."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 07 consumes the namespace state repository API, ledger transaction "
                "schema, item and entitlement handlers, provider configuration names, "
                "reconciliation task, and cross-game delivery contract documented in the "
                "Phase 06 handoff."
            )
        ],
        "blockers": [],
    }


def verify_phase07_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-07"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/local-parity.json",
        "performance/hosted-qualification.json",
        "operations/README.md",
        *{f"tasks/P07-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 07 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 07 evidence must remain in_review with no implementation blockers")
    expected_tasks = [f"P07-T0{number}" for number in range(1, 9)]
    if manifest.get("completed_task_ids") != expected_tasks:
        raise SystemExit("Phase 07 manifest must list P07-T01 through P07-T08")
    for task_id in expected_tasks:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 60:
        raise SystemExit(
            "Phase 07 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 07 coverage report has no numeric totals.percent_covered")
    parity = json.loads(
        (evidence / "performance" / "local-parity.json").read_text(encoding="utf-8")
    )
    results = parity.get("results", {})
    for language in ("python", "typescript"):
        if results.get(language, {}).get("status") != "pass":
            raise SystemExit(f"Phase 07 local parity is not passing for {language}")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task test:unit -- phase07",
        "task test:property -- phase07",
        "task test:contract -- phase07",
        "task test:integration -- phase07",
        "task test:e2e -- phase07",
        "task test:security -- phase07",
        "task test:performance -- phase07",
        "task lint",
        "task typecheck",
        "task generate",
        "task phase:gate PHASE=07",
        "task evidence PHASE=07",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 07 evidence does not record: {command}")


def build_phase07_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-07" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    expected_tasks = [f"P07-T0{number}" for number in range(1, 9)]
    artifacts: list[dict[str, str]] = []
    for value in PHASE07_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 07 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "07",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "node": "22.16.0",
            "pnpm": "11.20.0",
            "typescript": "5.9.2",
            "dotnet": "8.0.428 via temporary portable SDK (not installed system-wide)",
            "gradle": "unavailable on workstation",
            "swift": "unavailable on workstation",
            "hosted_qualification": (
                f"{qualification['run_result']}; {qualification['run_url']}"
                if qualification.get("run_url")
                else str(qualification.get("run_result", "pending"))
            ),
        },
        "completed_task_ids": expected_tasks,
        "requirement_ids": ["RQ-005", "RQ-022"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- phase07",
            "task test:property -- phase07",
            "task test:contract -- phase07 (API contract, documentation contract, and SDK schemas)",
            "task test:contract -- phase07 (five-SDK conformance parity gate)",
            "task test:integration -- phase07 (in-memory atomicity and concurrency adapters)",
            "task test:e2e -- phase07 (authenticated progression API TestClient)",
            "task test:security -- phase07",
            "task test:performance -- phase07",
            "uv run --frozen python tools/dev/sdk_conformance.py run --language python",
            "uv run --frozen python tools/dev/sdk_conformance.py run --language typescript",
            (
                "uv run --frozen python tools/dev/sdk_conformance.py run --language csharp "
                "(portable .NET SDK 8.0.428)"
            ),
            "uv run --frozen python tools/dev/sdk_release.py build and verify-install",
            "task lint",
            "task typecheck",
            "task generate",
            "task phase:gate PHASE=07",
            "task evidence PHASE=07",
            (
                f"GitHub Actions hosted SDK qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
                if qualification.get("run_url")
                else "GitHub Actions hosted SDK qualification pending dispatch"
            ),
        ],
        "open_risks": [
            (
                "Kotlin and Swift toolchains are not installed on this workstation; those "
                "SDKs were compiled and conformance-tested only in the hosted CI matrix. "
                "The C# SDK was verified locally with a temporary portable .NET SDK."
            ),
            (
                "MongoDB replica-set index and transaction behavior for the progression, "
                "quest, and achievement repositories was not exercised locally: Docker and "
                "MONGODB_URI are not configured."
            ),
            (
                "Live private-registry publish credentials are not configured; packages "
                "were built and clean-install verified, and the registry publish remains "
                "an owner-configured deployment step."
            ),
            (
                "Production API composition (trusted principal, published-definition "
                "providers, and requirement evaluator) must be wired by the deployment "
                "composition before progression routes serve traffic."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 08 consumes the progression/quest/achievement projections, the "
                "modifier order contract, generated schema and catalog digests, SDK "
                "package coordinates, and the compatibility-test commands documented in "
                "the Phase 07 handoff."
            )
        ],
        "blockers": [],
    }


def verify_phase08_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-08"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/hosted-qualification.json",
        "operations/README.md",
        *{f"tasks/P08-T0{number}.md" for number in range(1, 10)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 08 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 08 evidence must remain in_review with no implementation blockers")
    if manifest.get("completed_task_ids") != list(PHASE08_TASKS):
        raise SystemExit("Phase 08 manifest must list P08-T01 through P08-T09")
    for task_id in PHASE08_TASKS:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 60:
        raise SystemExit(
            "Phase 08 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 08 coverage report has no numeric totals.percent_covered")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task test:unit -- phase08",
        "task test:contract -- phase08",
        "task test:integration -- phase08",
        "task test:e2e -- phase08",
        "task test:security -- phase08",
        "task lint",
        "task typecheck",
        "task phase:gate PHASE=08",
        "task evidence PHASE=08",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 08 evidence does not record: {command}")


def build_phase08_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-08" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    artifacts: list[dict[str, str]] = []
    for value in PHASE08_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 08 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "08",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "celery": "5.6.0",
            "mongodb": "unavailable on workstation",
            "clamav": "unavailable on workstation (injected scanner fixtures ran)",
            "hosted_qualification": (
                f"{qualification['run_result']}; {qualification['run_url']}"
                if qualification.get("run_url")
                else str(qualification.get("run_result", "pending"))
            ),
        },
        "completed_task_ids": list(PHASE08_TASKS),
        "requirement_ids": ["RQ-009", "RQ-013", "RQ-025"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- phase08",
            "task test:contract -- phase08 (registry, publishing, LiveOps, asset, and localization API contracts)",  # noqa: E501
            "task test:integration -- phase08 (pipeline races, stage failures, resume, audit reconstruction)",  # noqa: E501
            "task test:e2e -- phase08 (author-to-publish-to-rollback flow)",
            "task test:security -- phase08 (AI approval prohibition, allowlists, bounds, revocation, immutability)",  # noqa: E501
            "task lint",
            "task typecheck",
            "task phase:gate PHASE=08",
            "task evidence PHASE=08",
            (
                f"GitHub Actions hosted qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
                if qualification.get("run_url")
                else "GitHub Actions hosted qualification pending dispatch"
            ),
        ],
        "open_risks": [
            (
                "MongoDB registry and channel index/transaction behavior was not exercised "
                "locally: Docker and MONGODB_URI are not configured."
            ),
            (
                "Live ClamAV scanning, R2 event notifications, and Cloudflare Images delivery "
                "were unavailable locally; fixture scanners and in-process stores ran instead."
            ),
            (
                "Production composition must wire the registry, publishing, and LiveOps "
                "services to durable Mongo repositories and the Celery broker before traffic."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 09 consumes the active-definition resolver, channel and pinning "
                "interface, bundle/signature contract, migration hook, operation API, "
                "remote-config resolver, LiveOps timer needs, asset and localization APIs, "
                "audit event list, and rollback runbooks documented in the Phase 08 handoff."
            )
        ],
        "blockers": [],
    }


def verify_phase09_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-09"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/hosted-qualification.json",
        "operations/README.md",
        *{f"tasks/P09-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 09 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 09 evidence must remain in_review with no implementation blockers")
    if manifest.get("completed_task_ids") != list(PHASE09_TASKS):
        raise SystemExit("Phase 09 manifest must list P09-T01 through P09-T08")
    for task_id in PHASE09_TASKS:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 60:
        raise SystemExit(
            "Phase 09 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 09 coverage report has no numeric totals.percent_covered")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task test:unit -- phase09",
        "task test:contract -- phase09",
        "task test:integration -- phase09",
        "task test:e2e -- phase09",
        "task test:security -- phase09",
        "uv run --frozen python tools/dev/save_migration_cli.py validate",
        "task lint",
        "task typecheck",
        "task phase:gate PHASE=09",
        "task evidence PHASE=09",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 09 evidence does not record: {command}")


def build_phase09_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-09" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    artifacts: list[dict[str, str]] = []
    for value in PHASE09_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 09 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "09",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "mongodb": "unavailable on workstation",
            "hosted_qualification": (
                f"{qualification['run_result']}; {qualification['run_url']}"
                if qualification.get("run_url")
                else str(qualification.get("run_result", "pending"))
            ),
        },
        "completed_task_ids": list(PHASE09_TASKS),
        "requirement_ids": ["RQ-008"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- phase09",
            "task test:contract -- phase09 (checkpoint, sync preview/commit, offline, quarantine routes)",  # noqa: E501
            "task test:integration -- phase09 (concurrent divergent syncs, retry-after-loss, rejection escalation)",  # noqa: E501
            "task test:e2e -- phase09 (two-device deterministic resolution, migration reporting, idempotent commit)",  # noqa: E501
            "task test:security -- phase09 (stolen key, tampered digests, clock rollback, cap abuse, scoping)",  # noqa: E501
            "uv run --frozen python tools/dev/save_migration_cli.py validate",
            "uv run --frozen python tools/dev/save_migration_cli.py matrix",
            "task lint",
            "task typecheck",
            "task phase:gate PHASE=09",
            "task evidence PHASE=09",
            (
                f"GitHub Actions hosted qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
                if qualification.get("run_url")
                else "GitHub Actions hosted qualification pending dispatch"
            ),
        ],
        "open_risks": [
            (
                "Mongo checkpoint/index transaction behavior was not exercised locally: "
                "Docker and MONGODB_URI are not configured."
            ),
            (
                "Atlas and Valkey failover drills require hosted infrastructure; the local "
                "chaos suite covers concurrency, retry-after-loss, and rejection escalation "
                "on in-memory adapters."
            ),
            (
                "Production composition must wire the sync router to durable repositories, "
                "the runtime action applier, and the timer catch-up interface."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 10 consumes the checkpoint/journal/sync schemas, migration registry, "
                "device verification interface, timer offline-catch-up interface, fraud "
                "signals, quarantine workflow, SDK journal status, and sync performance "
                "baseline documented in the Phase 09 handoff."
            )
        ],
        "blockers": [],
    }


def verify_phase10_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-10"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/hosted-qualification.json",
        "operations/README.md",
        *{f"tasks/P10-T0{number}.md" for number in range(1, 10)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 10 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 10 evidence must remain in_review with no implementation blockers")
    if manifest.get("completed_task_ids") != list(PHASE10_TASKS):
        raise SystemExit("Phase 10 manifest must list P10-T01 through P10-T09")
    for task_id in PHASE10_TASKS:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 100:
        raise SystemExit(
            "Phase 10 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 10 coverage report has no numeric totals.percent_covered")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task test:unit -- phase10",
        "task test:contract -- phase10",
        "task test:integration -- phase10",
        "task test:e2e -- phase10",
        "task test:security -- phase10",
        "task test:performance -- phase10",
        "task lint",
        "task typecheck",
        "task phase:gate PHASE=10",
        "task evidence PHASE=10",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 10 evidence does not record: {command}")


def build_phase10_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-10" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    artifacts: list[dict[str, str]] = []
    for value in PHASE10_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 10 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "10",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "celery": "5.6.0",
            "pyarrow": "26.0.1",
            "mongodb": "unavailable on workstation",
            "terraform": "1.15.8",
            "hosted_qualification": (
                f"{qualification['run_result']}; {qualification['run_url']}"
                if qualification.get("run_url")
                else str(qualification.get("run_result", "pending"))
            ),
        },
        "completed_task_ids": list(PHASE10_TASKS),
        "requirement_ids": ["RQ-010", "RQ-012", "RQ-021", "RQ-025"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- phase10 (104 tests: outbox, catalog, consumers, "
            "Celery, timers, analytics, quality, notifications)",
            "task test:property -- phase10 (outbox replay and partition-order invariants)",
            "task test:contract -- phase10 (analytics and notifications API contracts)",
            (
                "task test:integration -- phase10 (outage replay, consumer chaos, "
                "broker failover, timer chaos, analytics partitions, data-quality "
                "injections, trace propagation, notification failure matrix)"
            ),
            (
                "task test:e2e -- phase10 (publication flow, projection rebuild, "
                "timer lifecycle, analytics pipeline, notification claim flow)"
            ),
            "task test:security -- phase10 (outbox, analytics, and notification controls)",
            "task test:performance -- phase10 (pruning and bounded query latency)",
            "task lint",
            "task typecheck",
            "task phase:gate PHASE=10",
            "task evidence PHASE=10",
            (
                f"GitHub Actions hosted qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
                if qualification.get("run_url")
                else "GitHub Actions hosted qualification pending dispatch"
            ),
        ],
        "open_risks": [
            (
                "Live MSK, RabbitMQ, and Valkey operation was unavailable locally; "
                "outage replay, broker failover, and lease drills ran on deterministic "
                "adapters and the hosted qualification runs the Compose stack."
            ),
            (
                "Cloudflare Pipelines, Basin Catalog/R2 SQL, and R2 buckets need "
                "owner-configured provider access; the export/recovery acceptance "
                "test runs at that point."
            ),
            (
                "Live Resend, Amazon SNS, and VAPID endpoints need owner-configured "
                "credentials; provider-faithful in-memory adapters carried the "
                "failure matrix."
            ),
            (
                "The Phase 06/08 service Celery apps remain separate from the "
                "canonical app; consolidation is a production-composition step."
            ),
            (
                "Dashboard and alert definitions are checked in but apply only with "
                "the production observability stack (ADR-0011 gate)."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 11 consumes the event/task/timer catalogs and APIs, the "
                "simulation queue SLA, the R2 Iceberg/R2 SQL analytics contract, "
                "the data-quality status API, metrics/alerts, replay commands, and "
                "the failure-tested runbooks documented in the Phase 10 handoff."
            )
        ],
        "blockers": [],
    }


def verify_phase11_completeness(manifest: dict[str, object]) -> None:
    evidence = ROOT / "docs" / "evidence" / "phase-11"
    required = {
        "blockers.md",
        "decisions.md",
        "handoff.md",
        "commands.ndjson",
        "test-report.xml",
        "coverage.json",
        "security/README.md",
        "performance/README.md",
        "performance/hosted-qualification.json",
        "operations/README.md",
        "operations/corpus-report.json",
        *{f"tasks/P11-T0{number}.md" for number in range(1, 9)},
    }
    present = {
        path.relative_to(evidence).as_posix() for path in evidence.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit("Phase 11 evidence is incomplete: " + ", ".join(missing))
    if manifest.get("status") != "in_review" or manifest.get("blockers") != []:
        raise SystemExit("Phase 11 evidence must remain in_review with no implementation blockers")
    if manifest.get("completed_task_ids") != list(PHASE11_TASKS):
        raise SystemExit("Phase 11 manifest must list P11-T01 through P11-T08")
    for task_id in PHASE11_TASKS:
        task_text = (evidence / "tasks" / f"{task_id}.md").read_text(encoding="utf-8")
        if "**Status:** `in_review`" not in task_text:
            raise SystemExit(f"{task_id} evidence must remain in_review")
    import xml.etree.ElementTree as ET

    report = ET.parse(evidence / "test-report.xml").getroot()
    suites = [report] if report.tag == "testsuite" else list(report)
    failures = sum(int(suite.attrib.get("failures", "0")) for suite in suites)
    errors = sum(int(suite.attrib.get("errors", "0")) for suite in suites)
    tests = sum(int(suite.attrib.get("tests", "0")) for suite in suites)
    if failures or errors or tests < 75:
        raise SystemExit(
            "Phase 11 test report is failing or lacks required local behavior coverage"
        )
    coverage = json.loads((evidence / "coverage.json").read_text(encoding="utf-8"))
    totals = coverage.get("totals", {})
    if not isinstance(totals, dict) or not isinstance(totals.get("percent_covered"), (int, float)):
        raise SystemExit("Phase 11 coverage report has no numeric totals.percent_covered")
    commands = (evidence / "commands.ndjson").read_text(encoding="utf-8")
    for command in (
        "task test:unit -- phase11",
        "task test:property -- phase11",
        "task test:contract -- phase11",
        "task test:integration -- phase11",
        "task test:e2e -- phase11",
        "task test:security -- phase11",
        "task test:performance -- phase11",
        "task test:determinism -- phase11",
        "task lint",
        "task typecheck",
        "task phase:gate PHASE=11",
        "task evidence PHASE=11",
    ):
        if command not in commands:
            raise SystemExit(f"Phase 11 evidence does not record: {command}")
    corpus_path = evidence / "operations" / "corpus-report.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from packages.simulation.corpus import verify_corpus_report

    if not verify_corpus_report(corpus):
        raise SystemExit("Phase 11 signed corpus report failed verification")
    if not (
        corpus.get("signed")
        and corpus.get("baseline_ok")
        and corpus.get("required_profiles_covered")
        and corpus.get("required_metrics_covered")
        and corpus.get("defects_caught")
    ):
        raise SystemExit("Phase 11 corpus report does not meet coverage or defect requirements")
    qualification = json.loads(
        (evidence / "performance" / "hosted-qualification.json").read_text(encoding="utf-8")
    )
    if qualification.get("run_result") not in {"success", "pending"}:
        raise SystemExit("Phase 11 hosted qualification evidence is failing")
    if not qualification.get("workflow_head_sha") or not isinstance(
        qualification.get("jobs"), list
    ):
        raise SystemExit("Phase 11 hosted qualification evidence is incomplete")


def build_phase11_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    qualification = json.loads(
        (
            ROOT / "docs" / "evidence" / "phase-11" / "performance" / "hosted-qualification.json"
        ).read_text(encoding="utf-8")
    )
    artifacts: list[dict[str, str]] = []
    for value in PHASE11_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 11 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "11",
        "status": "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "OpenCode phase agent",
        "toolchain": {
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "celery": "5.6.0",
            "pyarrow": "26.0.1",
            "mongodb": "unavailable on workstation",
            "terraform": "1.15.8",
            "hosted_qualification": (
                f"{qualification['run_result']}; {qualification['run_url']}"
                if qualification.get("run_url")
                else str(qualification.get("run_result", "pending"))
            ),
        },
        "completed_task_ids": list(PHASE11_TASKS),
        "requirement_ids": ["RQ-011", "RQ-012", "RQ-013", "RQ-020"],
        "artifacts": artifacts,
        "tests": [
            (
                "task test:unit -- phase11 (58 tests: specification, runner, balance "
                "assertions, experiments, ads/offers, purchases/subscriptions, corpus, "
                "release gate, simulation service, and Studio view models)"
            ),
            "task test:property -- phase11 (seed derivation, assertion bounds, assignment, SRM)",
            "task test:contract -- phase11 (experiments, monetization, simulation APIs)",
            (
                "task test:integration -- phase11 (checkpoint recovery, signed corpus CLI, "
                "full simulation-to-release-gate evidence chain)"
            ),
            "task test:e2e -- phase11 (fixture store sandbox purchase/subscription flow)",
            "task test:security -- phase11 (scope, owner decisions, consent, conflicts, gate)",
            "task test:performance -- phase11 (bounded simulation, corpus, assignment, purchases)",
            (
                "task test:determinism -- phase11 (repeated digests for runs, "
                "corpus, experiments, gates)"
            ),
            "task lint",
            "task typecheck",
            "task phase:gate PHASE=11",
            "task evidence PHASE=11",
            (
                f"GitHub Actions hosted qualification {qualification['run_url']}: "
                f"{qualification['run_result']} on {qualification['workflow_head_sha']}"
                if qualification.get("run_url")
                else "GitHub Actions hosted qualification pending dispatch"
            ),
        ],
        "open_risks": [
            (
                "Simulation ECS capacity remains inactive under ADR-0011; local evidence "
                "uses the in-process deterministic runtime, in-memory checkpoint/artifact "
                "stores, and the hosted qualification Compose stack."
            ),
            (
                "Live Apple App Store and Google Play sandbox receipt verification needs "
                "owner-configured provider credentials; provider-faithful fixture contracts "
                "carried the local suites."
            ),
            (
                "Dashboards and alerts are checked in as JSON definitions and apply only "
                "with the production observability stack under the ADR-0011 gate."
            ),
            (
                "The checked-in signed corpus report uses an ephemeral Ed25519 key whose "
                "public key and signature are recorded; the private key is not persisted."
            ),
            (
                "Mongo transactions, hosted qualification, and live provider outages remain "
                "hosted/production work disclosed in blockers."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 12 consumes the simulation, experiment, monetization, and release-gate "
                "APIs and view models, run status and artifact digests, assertion/experiment "
                "state machines, saved analytics queries, monetization catalog/bounds, "
                "dashboards, and kill-switch operations documented in the Phase 11 handoff."
            )
        ],
        "blockers": [],
    }


def build_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    artifacts = []
    for value in ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    task_ids = [f"P01-T0{number}" for number in range(1, 9)]
    existing = existing or {}
    status = existing.get("status", "in_review")
    if status not in {"in_review", "accepted"}:
        status = "in_review"
    return {
        "schema_version": "1.0.0",
        "phase": "01",
        "status": status,
        "start_utc": existing.get("start_utc", "2026-09-13T09:02:42Z"),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", "28bd5d577c7f990854b364b4aa89a41fb144b4fa"),
        "final_commit": existing.get("final_commit", git_head()),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "powershell": "7.6.5",
            "python": "3.13.5 via uv 0.11.29",
            "node": "22.16.0",
            "pnpm": "11.20.0",
            "terraform": "1.15.8",
            "task": "3.53.1",
            "git": "2.49.0.windows.1",
            "docker": "unavailable",
        },
        "completed_task_ids": task_ids,
        "requirement_ids": [
            "RQ-001",
            "RQ-003",
            "RQ-007",
            "RQ-019",
            "RQ-020",
            "RQ-021",
            "RQ-022",
            "RQ-024",
        ],
        "artifacts": artifacts,
        "tests": [
            "task bootstrap",
            "task generate twice",
            "task format",
            "task lint",
            "task typecheck",
            "dependency-free synthetic suites",
            "local policy checks",
            "read-only manifest verification (zero mismatches)",
            "server-side Compose smoke (passed; Docker was not run locally)",
            "server-side integration and server-local/public E2E harnesses (passed)",
            "GitHub hosted verify run 34759754929 (passed)",
            "GitHub keyless release run 34760098397 for v0.1.1 (passed)",
            (
                "task phase:gate PHASE=01 (accepted historical gate)"
                if status == "accepted"
                else "task phase:gate PHASE=01 (review gate; acceptance remains external)"
            ),
        ],
        "open_risks": [
            "Docker intentionally unavailable on developer workstation; "
            "server and hosted CI runtime passed",
            "Dependabot #7: pytest 8.4.2 moderate test-only risk; "
            "owner infrastructure_owner; Dependabot PR #5 target 2026-09-20",
            "Dependabot #6: turbo 2.5.6 moderate build-only risk; "
            "owner infrastructure_owner; Dependabot PR #4 target 2026-09-20",
            "Dependabot #5: turbo 2.5.6 low build-only risk; "
            "owner infrastructure_owner; Dependabot PR #4 target 2026-09-20",
            "Dependabot #4: turbo 2.5.6 moderate build-only risk; "
            "owner infrastructure_owner; Dependabot PR #4 target 2026-09-20",
            "Dependabot #3: turbo 2.5.6 low build-only risk; "
            "owner infrastructure_owner; Dependabot PR #4 target 2026-09-20",
        ],
        "next_phase_prerequisites": (
            []
            if status == "accepted"
            else [
                "Review recommendation and resolution of all mandatory findings",
                "Explicit repository-owner acceptance",
            ]
        ),
        "blockers": [],
    }


def build_phase02_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    """Build Phase 02 evidence without hashing the manifest itself."""
    existing = existing or {}
    status = existing.get("status", "in_review")
    if status not in {"in_progress", "in_review", "accepted", "blocked"}:
        status = "in_review"
    artifacts = []
    for value in PHASE02_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 02 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    blockers = existing.get("blockers", [])
    if not isinstance(blockers, list):
        blockers = []
    return {
        "schema_version": "1.0.0",
        "phase": "02",
        "status": status,
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", "4902c6fbdd099e6b31402aedfc23faed7b3039dd"),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "powershell": "7.6.5",
            "python": "3.13.5 via uv 0.11.29",
            "node": "22.16.0",
            "pnpm": "11.20.0",
            "terraform": "1.15.8",
            "git": "2.49.0.windows.1",
            "task": "3.53.1 (not on PATH; python runner used)",
            "docker": "unavailable and not installed per Phase 01 constraint",
        },
        "completed_task_ids": (
            [f"P02-T0{number}" for number in range(1, 10)]
            if status in {"in_review", "accepted"}
            else []
        ),
        "requirement_ids": ["RQ-019", "RQ-020", "RQ-021"],
        "artifacts": artifacts,
        "tests": [
            "Phase 01 accepted gate: uv run --frozen python tools/dev/task_runner.py phase-gate 01",
            "read-only AWS development-host inventory",
            "public development health and version checks: HTTP 200",
            "server bundle, loopback dependency, deployment, and rollback contract review",
            "production-target module/root static policy",
            "production-target mandatory negative-control policy",
            "Terraform fmt and provider-backed validation of disabled reference modules",
            "live production apply, failover, reachability, managed providers, "
            "and DR: deferred and not claimed",
        ],
        "open_risks": [
            "Development runs on one t3.medium in one availability zone with no "
            "production availability or DR guarantee.",
            "The development root EBS volume is unencrypted; only synthetic "
            "non-sensitive data is permitted.",
            "The development endpoint is DNS-only and reaches the public origin "
            "directly; no production edge protection is claimed.",
            "The instance has no IAM profile and detailed monitoring is disabled.",
            "Disabled production-target Terraform may drift and must be refreshed at rollout.",
        ],
        "next_phase_prerequisites": (
            []
            if status == "accepted"
            else [
                "Independent review and resolution of mandatory findings",
                "Explicit repository-owner acceptance",
            ]
        ),
        "blockers": blockers,
    }


def build_phase03_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    status = existing.get("status", "in_review")
    if status not in {"in_review", "accepted"}:
        status = "in_review"
    artifacts = []
    for value in PHASE03_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 03 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "03",
        "status": status,
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", "c704e4409c4ef3e004a3b57dddaeec52919dc351"),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "powershell": "7.6.5",
            "python": "3.13.5 via uv 0.11.29",
            "node": "22.16.0",
            "pnpm": "11.20.0",
            "git": "2.49.0.windows.1",
            "task": "3.53.1 (python runner used)",
            "docker": "unavailable and not installed per Phase 01 constraint",
        },
        "completed_task_ids": [f"P03-T0{number}" for number in range(1, 9)],
        "requirement_ids": ["RQ-006", "RQ-007", "RQ-010", "RQ-020"],
        "artifacts": artifacts,
        "tests": [
            "Phase 02 accepted gate and read-only manifest verification",
            "task bootstrap",
            "task generate twice with identical output",
            "task format",
            "task lint",
            "task typecheck",
            "task test:unit -- identity",
            "task test:property -- identity",
            "task test:contract -- auth",
            "task test:integration -- supabase,mongodb (fails closed without Docker/Mongo)",
            (
                "task test:e2e -- identity (fails closed without deployed API URL and "
                "guest credentials)"
            ),
            (
                "hosted E2E identity selector (deployed FastAPI boundary; guest replay and "
                "full identity/tenancy/privacy lifecycle)"
            ),
            "task test:security -- tenancy,authorization",
            (
                "uv run --frozen pytest -q tests/unit/identity tests/property/identity "
                "tests/contract/identity tests/integration/identity tests/e2e/identity "
                "tests/security/identity (24 passed, 3 skipped; total coverage 62.13%)"
            ),
            "full dependency-free suites",
            "read-only Phase 03 manifest verification",
            "task phase:gate PHASE=03",
        ],
        "open_risks": [
            "Docker is unavailable on the Windows workstation; MongoDB Compose execution "
            "is delegated to hosted CI.",
            "Supabase and Turnstile production projects are intentionally not activated "
            "under ADR-0011; provider-faithful adapters and test boundaries are present.",
            "Production API composition requires all MongoDB, Supabase JWKS, and Turnstile "
            "settings; partial configuration fails closed.",
            "Deployed E2E requires LENGEAS_E2E_BASE_URL, LENGEAS_E2E_GUEST_PROOF, and "
            "LENGEAS_E2E_DEVICE_PUBLIC_KEY; absent dependencies fail the selector.",
            "Hosted verification uses the provider-independent identity API boundary in "
            "apps/api/app/e2e.py; production provider credentials remain external.",
            "Development remains synthetic-data-only on the accepted Phase 02 host.",
        ],
        "next_phase_prerequisites": (
            []
            if status == "accepted"
            else [
                "Repository-owner review and explicit acceptance",
                "Phase 04 must use the actor/scope and definition-ownership rules in handoff.md",
            ]
        ),
        "blockers": [],
    }


def build_phase04_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    artifacts = []
    for value in PHASE04_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 04 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "04",
        "status": existing.get("status", "in_review")
        if existing.get("status") in {"in_review", "accepted"}
        else "in_review",
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", "4a2cb0c0076ee2a5f391e4be19dd75cf48e08bbd"),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "powershell": "7.6.5",
            "python": "3.13.5 via uv 0.11.29",
            "node": "22.16.0",
            "pnpm": "11.20.0",
            "ajv": "8.20.0",
            "ajv-formats": "3.0.1",
            "git": "2.49.0.windows.1",
            "task": "3.53.1",
            "docker": "unavailable and not required for schema validation",
        },
        "completed_task_ids": [f"P04-T0{number}" for number in range(1, 9)],
        "requirement_ids": ["RQ-001", "RQ-002"],
        "artifacts": artifacts,
        "tests": [
            "task generate twice with zero second-run diff",
            "definition schema compilation and compatibility checks",
            "valid and invalid definition fixture conformance suite",
            (
                "GitHub Actions verify run 38227181466 attempt 2 on commit "
                "efb7ddc7c07eff27fc18d3663c29743c4b1f9405: "
                "full verify and definition-cross-platform passed on ubuntu-24.04 and windows-2025"
            ),
            "generated Python and TypeScript model compilation",
            (
                "Generated TypeScript validators were executed for every $defs name and valid/"
                "invalid bundle and Item fixtures"
            ),
            "documentation generation and validation",
            (
                "task phase:gate PHASE=04 (review gate; phase acceptance is recorded by the "
                "repository owner in decisions.md)"
            ),
        ],
        "open_risks": [
            (
                "Internal registry publication requires owner-managed registry credentials "
                "and endpoint; signed artifact is reviewable locally."
            ),
            (
                "The Phase 04 release public key is self-supplied and has no independent "
                "trust anchor; the signature verifies artifact integrity but not signer identity."
            ),
            (
                "Runtime execution and full game-balance simulation remain conformance_only; "
                "staging eligibility stays false until later-phase consumers exist."
            ),
            (
                "Negative-balance approval metadata is self-asserted; publication must verify "
                "the referenced security review through an authorized review system."
            ),
        ],
        "next_phase_prerequisites": [
            (
                "Phase 05 must consume the frozen schema digest and generated model imports "
                "in handoff.md"
            ),
        ],
        "blockers": [],
    }


def build_phase05_manifest(existing: dict[str, object] | None) -> dict[str, object]:
    existing = existing or {}
    status = existing.get("status", "in_review")
    if status not in {"in_review", "accepted"}:
        status = "in_review"
    artifacts = []
    for value in PHASE05_ARTIFACT_PATHS:
        path = ROOT / value
        if not path.exists():
            raise SystemExit(f"Phase 05 evidence artifact is missing: {value}")
        artifacts.append({"path": value, "sha256": digest(path)})
    return {
        "schema_version": "1.0.0",
        "phase": "05",
        "status": status,
        "start_utc": existing.get(
            "start_utc", datetime.now(UTC).isoformat().replace("+00:00", "Z")
        ),
        "end_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": existing.get("base_commit", git_head()),
        "final_commit": git_head(),
        "agent_identity": "Codex root phase agent",
        "toolchain": {
            "git": "2.49.0.windows.1",
            "python": "3.13.5 via uv 0.11.29",
            "task": "3.53.1",
            "pytest": "8.4.2",
            "ruff": "0.13.1",
            "mypy": "1.18.2",
            "docker": "unavailable on workstation",
            "arm64_runner": "hosted workflow configured; run not available locally",
        },
        "completed_task_ids": [f"P05-T0{number}" for number in range(1, 9)],
        "requirement_ids": ["RQ-003", "RQ-007", "RQ-010", "RQ-020"],
        "artifacts": artifacts,
        "tests": [
            "task test:unit -- runtime",
            "task test:property -- runtime",
            "task test:contract -- runtime",
            "task test:integration -- runtime (in-memory atomic adapter contract)",
            "task test:e2e -- runtime (local API TestClient)",
            "task test:security -- runtime (dependency boundary)",
            "task test:performance -- runtime",
            "task test:determinism -- runtime",
            "task runtime:replay",
            "task runtime:benchmark",
            (
                "uv run --frozen mypy --strict packages/runtime/src/lengeas_runtime "
                "apps/api/app/runtime_api.py packages/domain/actions.py "
                "packages/persistence/mongodb/actions.py"
            ),
            "task phase:gate PHASE=05",
            "task evidence PHASE=05",
        ],
        "open_risks": [
            (
                "Docker/MongoDB is unavailable locally; real Mongo transaction failure injection, "
                "version races, and before/after-commit process-kill integration remain unverified."
            ),
            (
                "The hosted ARM64/x86-64 replay workflow is configured but has not run from this "
                "local checkout; equality remains unverified until CI reports both jobs."
            ),
            (
                "Production runtime API composition must inject the Phase 03 trusted principal "
                "provider and durable Mongo repository; local E2E uses the in-memory adapter."
            ),
            (
                "The local replay report is unsigned because no owner-managed signing key is "
                "configured; required signed evidence remains pending."
            ),
            (
                "The benchmark's reference CPU threshold still needs confirmation on the "
                "designated runner."
            ),
        ],
        "next_phase_prerequisites": [
            *(
                []
                if status == "accepted"
                else ["Repository owner reviews and explicitly accepts Phase 05."]
            ),
            "Phase 06 consumes the runtime plan interface and supplies economy/inventory "
            "transaction handlers for typed reward grants.",
        ],
        "blockers": [],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase")
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="rewrite the manifest from the current tree; normal verification is read-only",
    )
    args = parser.parse_args()
    if args.phase == "02":
        evidence = ROOT / "docs" / "evidence" / "phase-02"
        manifest_path = evidence / "manifest.json"
        if not manifest_path.exists():
            raise SystemExit(f"Phase 02 evidence manifest is missing: {manifest_path}")
        existing = load_manifest(manifest_path)
        if not args.regenerate:
            verify_manifest(existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        validate_schema(existing)
        manifest = build_phase02_manifest(existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 02 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "03":
        evidence = ROOT / "docs" / "evidence" / "phase-03"
        manifest_path = evidence / "manifest.json"
        if not manifest_path.exists():
            raise SystemExit(f"Phase 03 evidence manifest is missing: {manifest_path}")
        existing = load_manifest(manifest_path)
        if not args.regenerate:
            verify_manifest(existing)
            verify_phase03_completeness(existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        validate_schema(existing)
        manifest = build_phase03_manifest(existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 03 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "04":
        evidence = ROOT / "docs" / "evidence" / "phase-04"
        manifest_path = evidence / "manifest.json"
        if not manifest_path.exists() and not args.regenerate:
            raise SystemExit(f"Phase 04 evidence manifest is missing: {manifest_path}")
        phase04_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            assert phase04_existing is not None
            verify_manifest(phase04_existing)
            verify_phase04_completeness(phase04_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase04_manifest(phase04_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 04 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "05":
        evidence = ROOT / "docs" / "evidence" / "phase-05"
        manifest_path = evidence / "manifest.json"
        if not manifest_path.exists() and not args.regenerate:
            raise SystemExit(f"Phase 05 evidence manifest is missing: {manifest_path}")
        phase05_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            assert phase05_existing is not None
            verify_manifest(phase05_existing)
            verify_phase05_completeness(phase05_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase05_manifest(phase05_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 05 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "06":
        evidence = ROOT / "docs" / "evidence" / "phase-06"
        manifest_path = evidence / "manifest.json"
        phase06_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase06_existing is None:
                raise SystemExit(f"Phase 06 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase06_existing)
            verify_phase06_completeness(phase06_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase06_manifest(phase06_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 06 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "07":
        evidence = ROOT / "docs" / "evidence" / "phase-07"
        manifest_path = evidence / "manifest.json"
        phase07_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase07_existing is None:
                raise SystemExit(f"Phase 07 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase07_existing)
            verify_phase07_completeness(phase07_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase07_manifest(phase07_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 07 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "08":
        evidence = ROOT / "docs" / "evidence" / "phase-08"
        manifest_path = evidence / "manifest.json"
        phase08_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase08_existing is None:
                raise SystemExit(f"Phase 08 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase08_existing)
            verify_phase08_completeness(phase08_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase08_manifest(phase08_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 08 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "09":
        evidence = ROOT / "docs" / "evidence" / "phase-09"
        manifest_path = evidence / "manifest.json"
        phase09_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase09_existing is None:
                raise SystemExit(f"Phase 09 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase09_existing)
            verify_phase09_completeness(phase09_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase09_manifest(phase09_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 09 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "10":
        evidence = ROOT / "docs" / "evidence" / "phase-10"
        manifest_path = evidence / "manifest.json"
        phase10_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase10_existing is None:
                raise SystemExit(f"Phase 10 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase10_existing)
            verify_phase10_completeness(phase10_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase10_manifest(phase10_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 10 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase == "11":
        evidence = ROOT / "docs" / "evidence" / "phase-11"
        manifest_path = evidence / "manifest.json"
        phase11_existing = load_manifest(manifest_path) if manifest_path.exists() else None
        if not args.regenerate:
            if phase11_existing is None:
                raise SystemExit(f"Phase 11 evidence manifest is missing: {manifest_path}")
            verify_manifest(phase11_existing)
            verify_phase11_completeness(phase11_existing)
            print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
            return 0
        manifest = build_phase11_manifest(phase11_existing)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        verify_manifest(load_manifest(manifest_path))
        print(
            "PASS Phase 11 evidence manifest regenerated and verified: "
            f"{manifest_path.relative_to(ROOT)}"
        )
        return 0
    if args.phase != "01":
        raise SystemExit("supported evidence phases are 01 through 11")
    evidence = ROOT / "docs" / "evidence" / "phase-01"
    manifest_path = evidence / "manifest.json"
    if not args.regenerate:
        manifest = load_manifest(manifest_path)
        verify_manifest(manifest)
        print(f"PASS evidence manifest verified (read-only): {manifest_path.relative_to(ROOT)}")
        return 0

    previous = load_manifest(manifest_path) if manifest_path.exists() else None
    if previous is not None:
        validate_schema(previous)
    manifest = build_manifest(previous)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    verify_manifest(load_manifest(manifest_path))
    print(f"PASS evidence manifest regenerated and verified: {manifest_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
