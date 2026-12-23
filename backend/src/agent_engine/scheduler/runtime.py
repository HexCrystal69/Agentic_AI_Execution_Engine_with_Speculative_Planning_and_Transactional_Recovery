"""Durable non-speculative DAG execution engine (Phase 2 sequential & parallel baselines).

PostgreSQL is the sole authoritative state store. Redis is never relied upon for
durability. Speculative execution is intentionally deferred to Phase 4.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import DagNodeSpec, ExecutionEventSchema, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import utc_now
from agent_engine.state.models import TaskExecution, WorkflowExecution, WorkflowVersion
from agent_engine.state.repositories import (
    SqlCheckpointRepository,
    SqlExecutionEventRepository,
    SqlExecutionRepository,
    SqlOutboxRepository,
    SqlTaskAttemptRepository,
)

TaskRunner = Callable[
    [DagNodeSpec, dict[str, Any], int],
    Awaitable[dict[str, Any]],
]


class RetryableTaskError(RuntimeError):
    """Explicitly retryable task failure."""


class NonRetryableTaskError(RuntimeError):
    """Permanent task failure; must not be retried."""


def compute_backoff_seconds(
    attempt_no: int,
    *,
    base_seconds: float = 0.05,
    max_seconds: float = 5.0,
    seed: int | None = None,
) -> float:
    """Jittered exponential backoff bounded to [0, max_seconds]."""
    exp = min(base_seconds * (2 ** max(attempt_no - 1, 0)), max_seconds)
    rng = random.Random(seed) if seed is not None else random.SystemRandom()  # noqa: S311  # nosec B311 - retry jitter, not crypto
    return float(exp * (0.5 + 0.5 * rng.random()))


class DurableDagRuntime:
    """Executes validated DAGs in `sequential` or `parallel` non-speculative mode."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        worker_id: str = "coordinator-local",
        max_concurrency: int = 4,
        lease_seconds: int = 30,
        max_stored_output_bytes: int = 262_144,
        backoff_base_seconds: float = 0.02,
    ) -> None:
        self._session_factory = session_factory
        self._worker_id = worker_id
        self._max_concurrency = max(1, max_concurrency)
        self._lease_seconds = lease_seconds
        self._max_stored_output_bytes = max_stored_output_bytes
        self._backoff_base_seconds = backoff_base_seconds

    async def run_execution(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        runner: TaskRunner,
    ) -> WorkflowExecution:
        """Drive an execution to completion, failure, or cancellation using durable state."""
        async with self._session_factory() as session:
            exec_repo = SqlExecutionRepository(session)
            execution = await exec_repo.get_execution(
                tenant_id=tenant_id, execution_id=execution_id
            )
            if execution is None:
                raise LookupError("Execution not found.")
            wv = (
                await session.execute(
                    select(WorkflowVersion).where(
                        WorkflowVersion.id == execution.workflow_version_id,
                        WorkflowVersion.tenant_id == tenant_id,
                    )
                )
            ).scalar_one()
            dag = WorkflowDagSpec.model_validate(wv.dag_json)
            validate_dag(dag)
            mode = execution.mode
            correlation_id = execution.correlation_id

            if execution.status == ExecutionState.PENDING.value:
                execution.status = ExecutionState.RUNNING.value
                execution.started_at = utc_now()
                execution.version += 1
                await SqlExecutionEventRepository(session).append(
                    ExecutionEventSchema(
                        event_type="execution.started",
                        execution_id=execution_id,
                        tenant_id=tenant_id,
                        from_state=ExecutionState.PENDING,
                        to_state=ExecutionState.RUNNING,
                        correlation_id=correlation_id,
                        timestamp=utc_now(),
                        payload={"mode": mode},
                    )
                )
            await session.commit()

        nodes_by_id = {n.node_id: n for n in dag.nodes}
        deps_by_id = {n.node_id: set(n.dependencies) for n in dag.nodes}
        concurrency = 1 if mode == "sequential" else self._max_concurrency
        semaphore = asyncio.Semaphore(concurrency)

        while True:
            # Check cancellation & compute ready/blocked/done sets from PostgreSQL.
            async with self._session_factory() as session:
                exec_repo = SqlExecutionRepository(session)
                ev_repo = SqlExecutionEventRepository(session)
                execution = await exec_repo.get_execution(
                    tenant_id=tenant_id, execution_id=execution_id, for_update=True
                )
                if execution is None:
                    raise LookupError("Execution not found.")
                tasks = await exec_repo.list_tasks(tenant_id=tenant_id, execution_id=execution_id)
                task_by_node = {t.node_id: t for t in tasks}

                if execution.cancel_requested:
                    for t in tasks:
                        if t.state in {ExecutionState.PENDING.value, ExecutionState.READY.value}:
                            old_s = ExecutionState(t.state)
                            t.state = ExecutionState.CANCELLED.value
                            t.version += 1
                            await ev_repo.append(
                                ExecutionEventSchema(
                                    event_type="task.cancelled",
                                    execution_id=execution_id,
                                    tenant_id=tenant_id,
                                    node_id=t.node_id,
                                    from_state=old_s,
                                    to_state=ExecutionState.CANCELLED,
                                    correlation_id=correlation_id,
                                    timestamp=utc_now(),
                                    payload={"reason": "execution_cancelled"},
                                )
                            )
                    execution.status = ExecutionState.CANCELLED.value
                    execution.finished_at = utc_now()
                    execution.version += 1
                    await session.commit()
                    return execution

                # Propagate upstream failures/cancellations to pending downstream nodes.
                progressed_propagation = False
                for nid, task in task_by_node.items():
                    if task.state != ExecutionState.PENDING.value:
                        continue
                    dep_states = {task_by_node[d].state for d in deps_by_id[nid]}
                    if dep_states & {
                        ExecutionState.FAILED.value,
                        ExecutionState.CANCELLED.value,
                    }:
                        task.state = ExecutionState.CANCELLED.value
                        task.version += 1
                        progressed_propagation = True
                        await ev_repo.append(
                            ExecutionEventSchema(
                                event_type="task.cancelled",
                                execution_id=execution_id,
                                tenant_id=tenant_id,
                                node_id=nid,
                                from_state=ExecutionState.PENDING,
                                to_state=ExecutionState.CANCELLED,
                                correlation_id=correlation_id,
                                timestamp=utc_now(),
                                payload={"reason": "upstream_failed_or_cancelled"},
                            )
                        )

                # Discover nodes whose dependencies are all committed.
                now = utc_now()
                ready_nodes: list[str] = []
                for nid, task in task_by_node.items():
                    if task.state == ExecutionState.PENDING.value and all(
                        task_by_node[d].state == ExecutionState.COMMITTED.value
                        for d in deps_by_id[nid]
                    ):
                        task.state = ExecutionState.READY.value
                        task.version += 1
                        await ev_repo.append(
                            ExecutionEventSchema(
                                event_type="task.ready",
                                execution_id=execution_id,
                                tenant_id=tenant_id,
                                node_id=nid,
                                from_state=ExecutionState.PENDING,
                                to_state=ExecutionState.READY,
                                correlation_id=correlation_id,
                                timestamp=now,
                            )
                        )
                        ready_nodes.append(nid)
                    elif task.state == ExecutionState.READY.value and (
                        task.next_retry_at is None or task.next_retry_at <= now
                    ):
                        ready_nodes.append(nid)

                # Build committed outputs snapshot for passing upstream results.
                committed_outputs: dict[str, dict[str, Any]] = {
                    nid: dict(t.output_json or {})
                    for nid, t in task_by_node.items()
                    if t.state == ExecutionState.COMMITTED.value
                }

                states = {t.state for t in tasks}
                if not ready_nodes:
                    # Wait briefly if a retry backoff is pending.
                    waiting_retries = [
                        t.next_retry_at
                        for t in tasks
                        if t.state == ExecutionState.READY.value
                        and t.next_retry_at is not None
                        and t.next_retry_at > now
                    ]
                    if waiting_retries:
                        await session.commit()
                        delay = min((min(waiting_retries) - now).total_seconds(), 0.25)
                        await asyncio.sleep(max(delay, 0.01))
                        continue

                    if progressed_propagation:
                        await session.commit()
                        continue

                    if states and states <= {ExecutionState.COMMITTED.value}:
                        execution.status = ExecutionState.COMMITTED.value
                    elif ExecutionState.UNCERTAIN.value in states:
                        execution.status = ExecutionState.UNCERTAIN.value
                    elif ExecutionState.FAILED.value in states:
                        execution.status = ExecutionState.FAILED.value
                    elif states <= {ExecutionState.CANCELLED.value}:
                        execution.status = ExecutionState.CANCELLED.value
                    else:
                        execution.status = ExecutionState.FAILED.value

                    execution.finished_at = utc_now()
                    execution.version += 1
                    await ev_repo.append(
                        ExecutionEventSchema(
                            event_type="execution.finished",
                            execution_id=execution_id,
                            tenant_id=tenant_id,
                            from_state=ExecutionState.RUNNING,
                            to_state=ExecutionState(execution.status),
                            correlation_id=correlation_id,
                            timestamp=utc_now(),
                        )
                    )
                    await session.commit()
                    return execution

                await session.commit()

            # Deterministic ordering: highest priority first, then node_id ascending.
            ready_nodes.sort(key=lambda nid: (-nodes_by_id[nid].priority, nid))
            batch = ready_nodes[:1] if mode == "sequential" else ready_nodes
            outputs_snapshot = committed_outputs

            async def _run_bounded(
                nid: str,
                _outputs: dict[str, dict[str, Any]] = outputs_snapshot,
            ) -> None:
                async with semaphore:
                    await self._execute_single_node(
                        tenant_id=tenant_id,
                        execution_id=execution_id,
                        node=nodes_by_id[nid],
                        upstream_outputs={
                            d: _outputs[d] for d in sorted(deps_by_id[nid]) if d in _outputs
                        },
                        correlation_id=correlation_id,
                        runner=runner,
                    )

            await asyncio.gather(*(_run_bounded(nid) for nid in batch))

    async def _execute_single_node(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node: DagNodeSpec,
        upstream_outputs: dict[str, dict[str, Any]],
        correlation_id: str,
        runner: TaskRunner,
    ) -> None:
        # 1. Create attempt, acquire lease + monotonic fencing token, append outbox/event.
        async with self._session_factory() as session:
            t_stmt = (
                select(TaskExecution)
                .where(
                    TaskExecution.tenant_id == tenant_id,
                    TaskExecution.execution_id == execution_id,
                    TaskExecution.node_id == node.node_id,
                )
                .with_for_update()
            )
            task_exec = (await session.execute(t_stmt)).scalar_one()
            if task_exec.state != ExecutionState.READY.value:
                await session.rollback()
                return

            attempt_no = task_exec.attempt_count + 1
            task_exec.attempt_count = attempt_no
            attempt_repo = SqlTaskAttemptRepository(session)
            attempt = await attempt_repo.create_attempt(
                tenant_id=tenant_id,
                execution_id=execution_id,
                task_execution_id=task_exec.id,
                node_id=node.node_id,
                attempt_no=attempt_no,
                idempotency_key=f"{execution_id}:{node.node_id}:a{attempt_no}",
            )
            fence = await attempt_repo.acquire_lease(
                tenant_id=tenant_id,
                attempt_id=attempt.id,
                worker_id=self._worker_id,
                lease_seconds=self._lease_seconds,
            )
            if fence is None:
                await session.rollback()
                return

            await SqlOutboxRepository(session).enqueue(
                tenant_id=tenant_id,
                aggregate_id=execution_id,
                topic="task.dispatched",
                payload={
                    "execution_id": execution_id,
                    "node_id": node.node_id,
                    "attempt_id": attempt.id,
                    "fencing_token": fence,
                },
            )
            await SqlExecutionEventRepository(session).append(
                ExecutionEventSchema(
                    event_type="task.running",
                    execution_id=execution_id,
                    tenant_id=tenant_id,
                    node_id=node.node_id,
                    attempt_id=attempt.id,
                    from_state=ExecutionState.READY,
                    to_state=ExecutionState.RUNNING,
                    correlation_id=correlation_id,
                    timestamp=utc_now(),
                    payload={"attempt_no": attempt_no, "fencing_token": fence},
                )
            )
            attempt_id = attempt.id
            await session.commit()

        # 2. Execute user/task logic outside DB transaction with strict timeout.
        output: dict[str, Any] | None = None
        error_payload: dict[str, Any] | None = None
        retryable = False
        try:
            candidate = await asyncio.wait_for(
                runner(node, upstream_outputs, attempt_no),
                timeout=float(node.timeout_seconds),
            )
            encoded_len = len(json.dumps(candidate, default=str).encode())
            if encoded_len > self._max_stored_output_bytes:
                raise NonRetryableTaskError(
                    f"Task output exceeds max_stored_output_bytes ({encoded_len})."
                )
            output = candidate
        except asyncio.TimeoutError:
            error_payload = {"type": "TIMEOUT", "message": "Task exceeded timeout."}
            retryable = True
        except RetryableTaskError as exc:
            error_payload = {"type": "RETRYABLE_ERROR", "message": str(exc)[:256]}
            retryable = True
        except NonRetryableTaskError as exc:
            error_payload = {"type": "NON_RETRYABLE_ERROR", "message": str(exc)[:256]}
            retryable = False
        except Exception as exc:
            error_payload = {"type": type(exc).__name__, "message": str(exc)[:256]}
            retryable = False

        # 3. Atomically validate + checkpoint + commit (or retry / dead-letter) with fence check.
        async with self._session_factory() as session:
            attempt_repo = SqlTaskAttemptRepository(session)
            ev_repo = SqlExecutionEventRepository(session)
            cp_repo = SqlCheckpointRepository(session)

            if output is not None:
                validated = await attempt_repo.transition_with_fence(
                    tenant_id=tenant_id,
                    attempt_id=attempt_id,
                    fencing_token=fence,
                    from_state=ExecutionState.RUNNING,
                    to_state=ExecutionState.VALIDATED,
                    output=output,
                )
                if not validated:
                    await session.rollback()
                    return
                await cp_repo.save_checkpoint(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    node_id=node.node_id,
                    attempt_id=attempt_id,
                    state_snapshot=output,
                )
                committed = await attempt_repo.transition_with_fence(
                    tenant_id=tenant_id,
                    attempt_id=attempt_id,
                    fencing_token=fence,
                    from_state=ExecutionState.VALIDATED,
                    to_state=ExecutionState.COMMITTED,
                    output=output,
                )
                if not committed:
                    await session.rollback()
                    return
                await ev_repo.append(
                    ExecutionEventSchema(
                        event_type="task.committed",
                        execution_id=execution_id,
                        tenant_id=tenant_id,
                        node_id=node.node_id,
                        attempt_id=attempt_id,
                        from_state=ExecutionState.VALIDATED,
                        to_state=ExecutionState.COMMITTED,
                        correlation_id=correlation_id,
                        timestamp=utc_now(),
                        payload={"fencing_token": fence},
                    )
                )
                await session.commit()
                return

            # Failure path: fenced transition -> FAILED, then optional bounded retry -> READY.
            failed = await attempt_repo.transition_with_fence(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                fencing_token=fence,
                from_state=ExecutionState.RUNNING,
                to_state=ExecutionState.FAILED,
                error=error_payload,
            )
            if not failed:
                await session.rollback()
                return

            task_exec = (
                await session.execute(
                    select(TaskExecution)
                    .where(
                        TaskExecution.tenant_id == tenant_id,
                        TaskExecution.execution_id == execution_id,
                        TaskExecution.node_id == node.node_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            can_retry = retryable and task_exec.attempt_count <= node.max_retries
            if can_retry:
                delay = compute_backoff_seconds(
                    task_exec.attempt_count,
                    base_seconds=self._backoff_base_seconds,
                )
                task_exec.state = ExecutionState.READY.value
                task_exec.next_retry_at = utc_now() + timedelta(seconds=delay)
                task_exec.version += 1
                await ev_repo.append(
                    ExecutionEventSchema(
                        event_type="task.retry_scheduled",
                        execution_id=execution_id,
                        tenant_id=tenant_id,
                        node_id=node.node_id,
                        attempt_id=attempt_id,
                        from_state=ExecutionState.FAILED,
                        to_state=ExecutionState.READY,
                        correlation_id=correlation_id,
                        timestamp=utc_now(),
                        payload={
                            "attempt_no": task_exec.attempt_count,
                            "delay_seconds": round(delay, 4),
                            "error": error_payload,
                        },
                    )
                )
            else:
                task_exec.dead_lettered = True
                task_exec.version += 1
                await SqlOutboxRepository(session).enqueue(
                    tenant_id=tenant_id,
                    aggregate_id=execution_id,
                    topic="task.dead_letter",
                    payload={
                        "execution_id": execution_id,
                        "node_id": node.node_id,
                        "attempt_id": attempt_id,
                        "error": error_payload,
                    },
                )
                await ev_repo.append(
                    ExecutionEventSchema(
                        event_type="task.failed",
                        execution_id=execution_id,
                        tenant_id=tenant_id,
                        node_id=node.node_id,
                        attempt_id=attempt_id,
                        from_state=ExecutionState.RUNNING,
                        to_state=ExecutionState.FAILED,
                        correlation_id=correlation_id,
                        timestamp=utc_now(),
                        payload={"dead_lettered": True, "error": error_payload},
                    )
                )
            await session.commit()

    async def recover_expired_leases(self, *, now_override: Mapping[str, Any] | None = None) -> int:
        """Reclaim abandoned running attempts whose worker leases expired."""
        _ = now_override
        recovered = 0
        async with self._session_factory() as session:
            attempt_repo = SqlTaskAttemptRepository(session)
            expired = await attempt_repo.find_expired_running_attempts()
            for attempt in expired:
                ok = await attempt_repo.transition_with_fence(
                    tenant_id=attempt.tenant_id,
                    attempt_id=attempt.id,
                    fencing_token=attempt.fencing_token,
                    from_state=ExecutionState.RUNNING,
                    to_state=ExecutionState.FAILED,
                    error={"type": "LEASE_EXPIRED", "message": "Worker lease expired."},
                )
                if not ok:
                    continue
                task_exec = (
                    await session.execute(
                        select(TaskExecution)
                        .where(TaskExecution.id == attempt.task_execution_id)
                        .with_for_update()
                    )
                ).scalar_one()
                if task_exec.attempt_count <= task_exec.max_retries:
                    task_exec.state = ExecutionState.READY.value
                    task_exec.next_retry_at = utc_now()
                    task_exec.version += 1
                    ev_type = "task.lease_reclaimed_retry"
                    to_state = ExecutionState.READY
                else:
                    task_exec.dead_lettered = True
                    ev_type = "task.lease_reclaimed_failed"
                    to_state = ExecutionState.FAILED
                await SqlExecutionEventRepository(session).append(
                    ExecutionEventSchema(
                        event_type=ev_type,
                        execution_id=attempt.execution_id,
                        tenant_id=attempt.tenant_id,
                        node_id=attempt.node_id,
                        attempt_id=attempt.id,
                        from_state=ExecutionState.RUNNING,
                        to_state=to_state,
                        timestamp=utc_now(),
                        payload={"previous_worker": attempt.worker_id},
                    )
                )
                recovered += 1
            await session.commit()
        return recovered
