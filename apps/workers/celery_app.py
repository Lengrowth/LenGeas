"""Canonical Celery application: queue topology, routing, and beat schedule.

Production workers run this app. The queue topology uses durable quorum
queues with dead-letter exchanges, publisher confirms, late acks, and
short-lived results in the Valkey backend. Task bodies live in their
service modules; the task catalog
(`packages/schemas/tasks/catalog.yaml`) is the routing and retry
authority, and the tests hold the two in sync.
"""

from __future__ import annotations

import os

from celery import Celery  # type: ignore[import-untyped]
from kombu import Exchange, Queue  # type: ignore[import-untyped]

celery_app = Celery(
    "lengeas",
    broker=os.environ.get("CELERY_BROKER_URL"),
    backend=os.environ.get("CELERY_RESULT_BACKEND") or None,
)

DEFAULT_EXCHANGE = Exchange("lengeas", type="direct")
QUEUE_NAMES = ("critical", "default", "simulation", "email", "maintenance")

celery_app.conf.update(
    task_default_queue="default",
    task_default_exchange="lengeas",
    task_queues=(
        Queue(
            "critical",
            DEFAULT_EXCHANGE,
            routing_key="critical",
            durable=True,
            queue_arguments={"x-queue-type": "quorum", "x-dead-letter-exchange": "lengeas.dlx"},
        ),
        Queue(
            "default",
            DEFAULT_EXCHANGE,
            routing_key="default",
            durable=True,
            queue_arguments={"x-queue-type": "quorum", "x-dead-letter-exchange": "lengeas.dlx"},
        ),
        Queue(
            "simulation",
            DEFAULT_EXCHANGE,
            routing_key="simulation",
            durable=True,
            queue_arguments={"x-queue-type": "quorum", "x-dead-letter-exchange": "lengeas.dlx"},
        ),
        Queue(
            "email",
            DEFAULT_EXCHANGE,
            routing_key="email",
            durable=True,
            queue_arguments={"x-queue-type": "quorum", "x-dead-letter-exchange": "lengeas.dlx"},
        ),
        Queue(
            "maintenance",
            DEFAULT_EXCHANGE,
            routing_key="maintenance",
            durable=True,
            queue_arguments={"x-queue-type": "quorum", "x-dead-letter-exchange": "lengeas.dlx"},
        ),
    ),
    task_create_missing_queues=False,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_track_started=True,
    broker_transport_options={"confirm_timeout": 5.0},
    task_publish_retry=True,
    task_publish_retry_policy={
        "max_retries": 12,
        "interval_start": 0.5,
        "interval_step": 2.0,
        "interval_max": 30.0,
    },
    result_expires=3600,
    task_routes={
        "lengeas.publishing.advance": {"queue": "critical"},
        "lengeas.publishing.resume": {"queue": "critical"},
        "lengeas.outbox.replay": {"queue": "critical"},
        "lengeas.outbox.stall_report": {"queue": "maintenance"},
        "lengeas.timers.scan": {"queue": "critical"},
        "lengeas.timers.fire": {"queue": "critical"},
        "lengeas.reconciliation.run": {"queue": "maintenance"},
        "lengeas.analytics.ingest_batch": {"queue": "default"},
        "lengeas.data_quality.daily": {"queue": "maintenance"},
        "lengeas.notifications.dispatch": {"queue": "email"},
        "lengeas.notifications.sweep": {"queue": "maintenance"},
    },
    beat_schedule={
        "outbox-replay": {
            "task": "lengeas.outbox.replay",
            "schedule": 5.0,
            "options": {"queue": "critical"},
        },
        "outbox-stall-report": {
            "task": "lengeas.outbox.stall_report",
            "schedule": 86400.0,
            "options": {"queue": "maintenance"},
        },
    },
    worker_send_task_events=True,
    worker_prefetch_multiplier=1,
)

# Task registration for the canonical app happens through service modules.
from apps.workers import outbox_publisher  # noqa: E402,F401
