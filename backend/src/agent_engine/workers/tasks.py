"""Idempotent, lease-fenced Celery worker tasks (PostgreSQL remains authoritative)."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from datetime import datetime
from typing import Any

from sqlalchemy import select

from agent_engine.domain.schemas import ExecutionEventSchema, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import (
    TaskExecution,
    TenantMembership,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import (
    SqlCheckpointRepository,
    SqlExecutionEventRepository,
    SqlTaskAttemptRepository,
)
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.gateway import GatewayContext, ZeroTrustToolGateway
from agent_engine.tools.registry import ZeroTrustToolRegistry
from agent_engine.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _build_tool_arguments(
    *,
    tool_name: str,
    root_input: dict[str, Any],
    node_metadata: dict[str, Any],
) -> dict[str, Any]:
    """Construct validated tool input arguments dynamically from execution root_input."""
    explicit_args = node_metadata.get("arguments")
    if isinstance(explicit_args, dict) and explicit_args:
        return dict(explicit_args)

    rows = root_input.get("rows")
    dataset_name = str(root_input.get("dataset_name") or "dataset")
    if tool_name == "data.inspect_schema" and isinstance(rows, list):
        return {"dataset_name": dataset_name, "rows": rows}
    if tool_name == "data.check_anomalies":
        col = str(root_input.get("column") or "amount")
        values = root_input.get("values")
        if not isinstance(values, list) and isinstance(rows, list):
            values = [
                float(r[col])
                for r in rows
                if isinstance(r, dict) and isinstance(r.get(col), (int, float))
            ]
        return {"column": col, "values": values or [0.0]}
    if tool_name == "research.local_corpus":
        return {
            "source_id": str(root_input.get("source_id") or "policy_docs"),
            "query": str(root_input.get("query") or "execution policy"),
        }
    if tool_name == "data.transform_dataset" and isinstance(rows, list):
        return {
            "dataset_name": dataset_name,
            "operation": str(root_input.get("operation") or "drop_nulls"),
            "target_column": str(root_input.get("target_column") or "amount"),
            "rows": rows,
        }
    return dict(root_input)


async def _resolve_actor_role(session: Any, *, tenant_id: str, user_id: str | None) -> str:
    if not user_id:
        return "viewer"
    stmt = select(TenantMembership.role_name).where(
        TenantMembership.tenant_id == tenant_id,
        TenantMembership.user_id == user_id,
        TenantMembership.is_active.is_(True),
    )
    role = (await session.execute(stmt)).scalar_one_or_none()
    return str(role) if role else "viewer"


async def _finalize_or_dispatch_downstream(
    *,
    session: Any,
    tenant_id: str,
    execution: WorkflowExecution,
    dag: WorkflowDagSpec | None,
    worker_id: str,
    celery_task_id: str | None,
    lease_seconds: int,
) -> list[dict[str, str]]:
    """Dispatch newly-ready downstream nodes or mark the execution committed."""
    tasks = (
        (
            await session.execute(
                select(TaskExecution).where(
                    TaskExecution.tenant_id == tenant_id,
                    TaskExecution.execution_id == execution.id,
                )
            )
        )
        .scalars()
        .all()
    )
    by_node = {t.node_id: t for t in tasks}
    committed_nodes = {t.node_id for t in tasks if t.state == ExecutionState.COMMITTED.value}
    dispatched: list[dict[str, str]] = []

    if dag is not None:
        node_map = {n.node_id: n for n in dag.nodes}
        attempt_repo = SqlTaskAttemptRepository(session)
        for node_id in sorted(node_map.keys()):
            task_row = by_node.get(node_id)
            if task_row is None or task_row.state != ExecutionState.PENDING.value:
                continue
            deps = set(node_map[node_id].dependencies)
            if not deps.issubset(committed_nodes):
                continue
            task_row.state = ExecutionState.READY.value
            task_row.attempt_count += 1
            att = await attempt_repo.create_attempt(
                tenant_id=tenant_id,
                execution_id=execution.id,
                task_execution_id=task_row.id,
                node_id=node_id,
                attempt_no=task_row.attempt_count,
                idempotency_key=f"exec:{execution.id}:{node_id}:a{task_row.attempt_count}",
            )
            dispatched.append(
                {
                    "node_id": node_id,
                    "attempt_id": att.id,
                    "execution_id": execution.id,
                    "tenant_id": tenant_id,
                }
            )

    if tasks and all(t.state == ExecutionState.COMMITTED.value for t in tasks):
        now: datetime = utc_now()
        execution.status = ExecutionState.COMMITTED.value
        execution.finished_at = now
        execution.version += 1
        outputs = {t.node_id: t.output_json for t in sorted(tasks, key=lambda x: x.node_id)}
        await SqlExecutionEventRepository(session).append(
            ExecutionEventSchema(
                event_type="execution.committed",
                execution_id=execution.id,
                tenant_id=tenant_id,
                from_state=ExecutionState.RUNNING,
                to_state=ExecutionState.COMMITTED,
                correlation_id=execution.correlation_id,
                timestamp=now,
                payload={
                    "worker_id": worker_id,
                    "celery_task_id": celery_task_id,
                    "workflow_version_id": execution.workflow_version_id,
                    "outputs": outputs,
                },
            )
        )
    return dispatched


async def execute_fenced_attempt(
    *,
    database_url: str,
    tenant_id: str,
    execution_id: str,
    attempt_id: str,
    node_id: str,
    worker_id: str,
    lease_seconds: int = 30,
    celery_task_id: str | None = None,
    dispatch_downstream: bool = False,
) -> dict[str, Any]:
    """Acquire lease, run ZeroTrustToolGateway if configured, commit with fencing token."""
    engine = build_async_engine(database_url)
    factory = build_session_factory(engine)
    downstream_to_enqueue: list[dict[str, str]] = []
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
                await session.rollback()
                return {"status": "skipped_duplicate_or_leased", "attempt_id": attempt_id}

            execution = (
                await session.execute(
                    select(WorkflowExecution)
                    .where(
                        WorkflowExecution.id == execution_id,
                        WorkflowExecution.tenant_id == tenant_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if execution is not None:
                if execution.cancel_requested or execution.status == ExecutionState.CANCELLED.value:
                    await attempt_repo.transition_with_fence(
                        tenant_id=tenant_id,
                        attempt_id=attempt_id,
                        fencing_token=fence,
                        from_state=ExecutionState.RUNNING,
                        to_state=ExecutionState.CANCELLED,
                        error={"reason": "execution_cancelled"},
                    )
                    execution.status = ExecutionState.CANCELLED.value
                    execution.finished_at = utc_now()
                    await SqlExecutionEventRepository(session).append(
                        ExecutionEventSchema(
                            event_type="worker.task_cancelled",
                            execution_id=execution_id,
                            tenant_id=tenant_id,
                            node_id=node_id,
                            attempt_id=attempt_id,
                            from_state=ExecutionState.RUNNING,
                            to_state=ExecutionState.CANCELLED,
                            correlation_id=execution.correlation_id,
                            timestamp=utc_now(),
                            payload={
                                "worker_id": worker_id,
                                "celery_task_id": celery_task_id,
                                "fencing_token": fence,
                            },
                        )
                    )
                    await session.commit()
                    return {
                        "status": "cancelled",
                        "attempt_id": attempt_id,
                        "fencing_token": fence,
                    }

                if execution.status == ExecutionState.PENDING.value:
                    execution.status = ExecutionState.RUNNING.value
                    execution.started_at = utc_now()
                    execution.version += 1

            await SqlExecutionEventRepository(session).append(
                ExecutionEventSchema(
                    event_type="worker.task_received",
                    execution_id=execution_id,
                    tenant_id=tenant_id,
                    node_id=node_id,
                    attempt_id=attempt_id,
                    from_state=ExecutionState.READY,
                    to_state=ExecutionState.RUNNING,
                    correlation_id=execution.correlation_id if execution else None,
                    timestamp=utc_now(),
                    payload={
                        "worker_id": worker_id,
                        "celery_task_id": celery_task_id,
                        "fencing_token": fence,
                        "task_always_eager": bool(celery_app.conf.task_always_eager),
                    },
                )
            )
            await session.commit()

        # Load workflow DAG node & execute via ZeroTrustToolGateway when tool_name is present.
        dag: WorkflowDagSpec | None = None
        tool_name: str | None = None
        node_metadata: dict[str, Any] = {}
        root_input: dict[str, Any] = {}
        actor_id: str | None = None
        actor_role = "viewer"
        result_payload: dict[str, Any] = {
            "node_id": node_id,
            "worker_id": worker_id,
            "fencing_token": fence,
            "status": "completed",
        }
        gateway_decision = "not_applicable"
        tool_args_hash: str | None = None

        async with factory() as session:
            execution = (
                await session.execute(
                    select(WorkflowExecution).where(
                        WorkflowExecution.id == execution_id,
                        WorkflowExecution.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if execution is not None:
                root_input = dict(execution.root_input or {})
                actor_id = execution.created_by
                actor_role = await _resolve_actor_role(
                    session, tenant_id=tenant_id, user_id=actor_id
                )
                wv = (
                    await session.execute(
                        select(WorkflowVersion).where(
                            WorkflowVersion.id == execution.workflow_version_id,
                            WorkflowVersion.tenant_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if wv is not None and isinstance(wv.dag_json, dict):
                    dag = WorkflowDagSpec.model_validate(wv.dag_json)
                    for n in dag.nodes:
                        if n.node_id == node_id:
                            tool_name = n.tool_name
                            node_metadata = dict(n.metadata or {})
                            break

            if tool_name:
                registry = ZeroTrustToolRegistry()
                register_builtin_tools(registry)
                gateway = ZeroTrustToolGateway(
                    registry,
                    approval_hmac_key=os.environ.get("APPROVAL_HMAC_KEY", ""),
                )
                raw_args = _build_tool_arguments(
                    tool_name=tool_name,
                    root_input=root_input,
                    node_metadata=node_metadata,
                )
                try:
                    gw_res = await gateway.execute(
                        ctx=GatewayContext(
                            tenant_id=tenant_id,
                            actor_id=actor_id or "system",
                            actor_role=actor_role,
                            execution_id=execution_id,
                            attempt_id=attempt_id,
                            node_id=node_id,
                            state=ExecutionState.RUNNING,
                            is_speculative=False,
                            idempotency_key=f"gw:{attempt_id}:{tool_name}",
                        ),
                        tool_name=tool_name,
                        raw_arguments=raw_args,
                        session=session,
                    )
                    gateway_decision = "allow"
                    tool_args_hash = gw_res.args_sha256
                    result_payload = {
                        "node_id": node_id,
                        "tool_name": gw_res.tool_name,
                        "tool_version": gw_res.tool_version,
                        "args_sha256": gw_res.args_sha256,
                        "gateway_decision": "allow",
                        "worker_id": worker_id,
                        "celery_task_id": celery_task_id,
                        "fencing_token": fence,
                        "result": gw_res.output,
                        "status": "completed",
                    }
                    await SqlExecutionEventRepository(session).append(
                        ExecutionEventSchema(
                            event_type="worker.tool_executed",
                            execution_id=execution_id,
                            tenant_id=tenant_id,
                            node_id=node_id,
                            attempt_id=attempt_id,
                            from_state=ExecutionState.RUNNING,
                            to_state=ExecutionState.RUNNING,
                            correlation_id=execution.correlation_id if execution else None,
                            timestamp=utc_now(),
                            payload={
                                "tool_name": gw_res.tool_name,
                                "gateway_decision": "allow",
                                "args_sha256": gw_res.args_sha256,
                                "worker_id": worker_id,
                                "celery_task_id": celery_task_id,
                            },
                        )
                    )
                except Exception as exc:
                    err_info = {"error_type": type(exc).__name__, "message": str(exc)[:300]}
                    attempt_repo = SqlTaskAttemptRepository(session)
                    await attempt_repo.transition_with_fence(
                        tenant_id=tenant_id,
                        attempt_id=attempt_id,
                        fencing_token=fence,
                        from_state=ExecutionState.RUNNING,
                        to_state=ExecutionState.FAILED,
                        error=err_info,
                    )
                    if execution is not None:
                        execution.status = ExecutionState.FAILED.value
                        execution.error_json = err_info
                        execution.finished_at = utc_now()
                        execution.version += 1
                    await SqlExecutionEventRepository(session).append(
                        ExecutionEventSchema(
                            event_type="worker.task_failed",
                            execution_id=execution_id,
                            tenant_id=tenant_id,
                            node_id=node_id,
                            attempt_id=attempt_id,
                            from_state=ExecutionState.RUNNING,
                            to_state=ExecutionState.FAILED,
                            correlation_id=execution.correlation_id if execution else None,
                            timestamp=utc_now(),
                            payload={
                                "worker_id": worker_id,
                                "celery_task_id": celery_task_id,
                                "tool_name": tool_name,
                                **err_info,
                            },
                        )
                    )
                    await session.commit()
                    return {
                        "status": "failed",
                        "attempt_id": attempt_id,
                        "fencing_token": fence,
                        "error": err_info,
                    }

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
                    correlation_id=execution.correlation_id if execution else None,
                    timestamp=utc_now(),
                    payload={
                        "worker_id": worker_id,
                        "celery_task_id": celery_task_id,
                        "fencing_token": fence,
                        "tool_name": tool_name,
                        "gateway_decision": gateway_decision,
                        "args_sha256": tool_args_hash,
                    },
                )
            )
            if dispatch_downstream and execution is not None:
                downstream_to_enqueue = await _finalize_or_dispatch_downstream(
                    session=session,
                    tenant_id=tenant_id,
                    execution=execution,
                    dag=dag,
                    worker_id=worker_id,
                    celery_task_id=celery_task_id,
                    lease_seconds=lease_seconds,
                )
            await session.commit()

        for item in downstream_to_enqueue:
            try:
                execute_attempt_task.delay(
                    item["tenant_id"],
                    item["execution_id"],
                    item["attempt_id"],
                    item["node_id"],
                    lease_seconds,
                )
            except Exception as exc:
                logger.warning(
                    "Downstream Celery dispatch failed for %s: %s",
                    item["node_id"],
                    type(exc).__name__,
                )

        return {
            "status": "committed",
            "attempt_id": attempt_id,
            "fencing_token": fence,
            "worker_id": worker_id,
            "celery_task_id": celery_task_id,
            "tool_name": tool_name,
            "gateway_decision": gateway_decision,
        }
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
    celery_task_id = str(getattr(self.request, "id", "") or "") or None
    return asyncio.run(
        execute_fenced_attempt(
            database_url=database_url,
            tenant_id=tenant_id,
            execution_id=execution_id,
            attempt_id=attempt_id,
            node_id=node_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            celery_task_id=celery_task_id,
            dispatch_downstream=True,
        )
    )
