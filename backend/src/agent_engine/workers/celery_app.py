"""Celery distributed worker application configured for at-least-once safe execution."""

from __future__ import annotations

import os

from celery import Celery


def build_celery_app(broker_url: str | None = None) -> Celery:
    """Create a hardened Celery app with Redis transport (non-authoritative)."""
    url = broker_url or os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    app = Celery(
        "agent_engine",
        broker=url,
        backend=None,
        include=["agent_engine.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        worker_cancel_long_running_tasks_on_connection_loss=True,
        task_time_limit=600,
        task_soft_time_limit=540,
        broker_connection_retry_on_startup=True,
        timezone="UTC",
        enable_utc=True,
    )
    return app


celery_app = build_celery_app()
