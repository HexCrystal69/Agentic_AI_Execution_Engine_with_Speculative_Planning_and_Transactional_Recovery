"""Idempotent, lease-fenced Celery worker tasks (PostgreSQL remains authoritative)."""

from __future__ import annotations

import asyncio
import os
import socket
from typing import Any

from agent_engine.domain.schemas import ExecutionEventSchema
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.repositories import (
    SqlCheckpointRepository,
    SqlExecutionEventRepository,
    SqlTaskAttemptRepository,
)
from agent_engine.workers.celery_app import celery_app


async def execute_fenced_attempt(
    *,
    database_url: str,
    tenant_id: str,
    execution_id: str,
    attempt_id: str,
    node_id: str,
    worker_id: str,
    lease_seconds: int = 30,
) -> dict[str, Any]:
    """Acquire lease, enforce duplicate-delivery idempotency, and commit with fencing token."""
    engine = build_async_engine(database_url)
    factory = build_session_factory(engine)
    try:
        async with factory() as session:
            attempt_repo = SqlTaskAttemptRepository(session)
            fence = await attempt_repo.acquire_lease(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
            )
            if fence is None:
                # Already committed/cancelled or held by another live worker.
                await session.rollback()
                return {"status": "skipped_duplicate_or_leased", "attempt_id": attempt_id}
            await session.commit()

        result_payload: dict[str, Any] = {
            "node_id": node_id,
            "worker_id": worker_id,
            "fencing_token": fence,
            "status": "completed",
        }

        async with factory() as session:
            attempt_repo = SqlTaskAttemptRepository(session)
            validated = await attempt_repo.transition_with_fence(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                fencing_token=fence,
                from_state=ExecutionState.RUNNING,
                to_state=ExecutionState.VALIDATED,
                output=result_payload,
            )
            if not validated:
                await session.rollback()
                return {"status": "rejected_stale_fence", "attempt_id": attempt_id}

            await SqlCheckpointRepository(session).save_checkpoint(
                tenant_id=tenant_id,
                execution_id=execution_id,
                node_id=node_id,
                attempt_id=attempt_id,
                state_snapshot=result_payload,
            )
            committed = await attempt_repo.transition_with_fence(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                fencing_token=fence,
                from_state=ExecutionState.VALIDATED,
                to_state=ExecutionState.COMMITTED,
                output=result_payload,
            )
            if not committed:
                await session.rollback()
                return {"status": "rejected_stale_fence", "attempt_id": attempt_id}

            await SqlExecutionEventRepository(session).append(
                ExecutionEventSchema(
                    event_type="worker.task_committed",
                    execution_id=execution_id,
                    tenant_id=tenant_id,
                    node_id=node_id,
                    attempt_id=attempt_id,
                    from_state=ExecutionState.VALIDATED,
                    to_state=ExecutionState.COMMITTED,
                    timestamp=utc_now(),
                    payload={"worker_id": worker_id, "fencing_token": fence},
                )
            )
            await session.commit()
            return {"status": "committed", "attempt_id": attempt_id, "fencing_token": fence}
    finally:
        await engine.dispose()


@celery_app.task(name="agent_engine.execute_attempt", bind=True)
def execute_attempt_task(
    self: Any,
    tenant_id: str,
    execution_id: str,
    attempt_id: str,
    node_id: str,
    lease_seconds: int = 30,
) -> dict[str, Any]:
    """Celery entrypoint wrapping async lease-fenced execution."""
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required for worker task execution.")
    worker_id = f"{socket.gethostname()}:{getattr(self.request, 'hostname', 'worker')}"
    return asyncio.run(
        execute_fenced_attempt(
            database_url=database_url,
            tenant_id=tenant_id,
            execution_id=execution_id,
            attempt_id=attempt_id,
            node_id=node_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )
    )
