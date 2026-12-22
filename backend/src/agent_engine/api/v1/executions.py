"""Version 1 authenticated execution lifecycle APIs (/api/v1/executions)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import get_db_session, require_permission
from agent_engine.auth.permissions import PermissionCode
from agent_engine.auth.security import AuthenticatedPrincipal
from agent_engine.commit.compensation import SagaCompensationEngine
from agent_engine.core.config import Settings
from agent_engine.core.errors import InvalidStateTransitionError
from agent_engine.core.logging import correlation_id_ctx
from agent_engine.domain.schemas import ExecutionEventSchema, StrictModel, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import utc_now
from agent_engine.state.models import (
    CompensationRecord,
    SpeculationBranch,
    TaskAttempt,
    TaskExecution,
    WorkflowExecution,
)
from agent_engine.state.repositories import (
    SqlAuditRepository,
    SqlExecutionEventRepository,
    SqlExecutionRepository,
    SqlIdempotencyRepository,
    SqlOutboxRepository,
    SqlTaskAttemptRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)
from agent_engine.workers.celery_app import celery_app
from agent_engine.workers.tasks import execute_attempt_task

router = APIRouter(prefix="/api/v1/executions", tags=["executions"])


class StartExecutionRequest(StrictModel):
    workflow_id: str = Field(min_length=1, max_length=36)
    workflow_version_id: str | None = Field(default=None, max_length=36)
    mode: Literal[
        "sequential",
        "parallel",
        "speculative",
        "speculative_fixed",
        "speculative_confidence",
        "speculative_adaptive",
    ] = "parallel"
    root_input: dict[str, Any] = Field(default_factory=dict)
    budget_limit: dict[str, Any] = Field(default_factory=dict)


class CompensateExecutionRequest(StrictModel):
    reason: str = Field(min_length=1, max_length=500)


class ReconcileTaskRequest(StrictModel):
    resolution: Literal["committed", "compensated", "failed"]
    note: str = Field(default="", max_length=500)


@router.post("/emergency-stop")
async def emergency_stop(
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.TENANT_ADMIN)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Immediately cancel all active executions and speculative branches for the tenant."""
    now = utc_now()
    active_states = [
        ExecutionState.PENDING.value,
        ExecutionState.READY.value,
        ExecutionState.RUNNING.value,
        ExecutionState.SPECULATIVE.value,
    ]
    exec_res = await session.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.tenant_id == principal.tenant_id,
            WorkflowExecution.status.in_(active_states),
        )
        .values(
            cancel_requested=True,
            status=ExecutionState.CANCELLED.value,
            finished_at=now,
        )
        .returning(WorkflowExecution.id)
    )
    cancelled_exec_ids = list(exec_res.scalars().all())
    spec_res = await session.execute(
        update(SpeculationBranch)
        .where(
            SpeculationBranch.tenant_id == principal.tenant_id,
            SpeculationBranch.outcome == "active",
        )
        .values(state=ExecutionState.CANCELLED.value, outcome="cancelled", resolved_at=now)
        .returning(SpeculationBranch.attempt_id)
    )
    attempt_ids = [a for a in spec_res.scalars().all() if a is not None]
    if attempt_ids:
        await session.execute(
            update(TaskAttempt)
            .where(
                TaskAttempt.tenant_id == principal.tenant_id,
                TaskAttempt.id.in_(attempt_ids),
                TaskAttempt.state.in_(active_states),
            )
            .values(state=ExecutionState.CANCELLED.value, finished_at=now)
        )
    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="execution.emergency_stop",
        resource_type="tenant",
        resource_id=principal.tenant_id,
        decision="allow",
        correlation_id=correlation_id_ctx.get(),
        details={
            "cancelled_executions": len(cancelled_exec_ids),
            "cancelled_speculative_branches": len(attempt_ids),
        },
    )
    await session.commit()
    return {
        "cancelled_executions": len(cancelled_exec_ids),
        "cancelled_speculative_branches": len(attempt_ids),
    }


@router.post("", status_code=201)
async def start_execution(
    payload: StartExecutionRequest,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=128),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_START)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    exec_repo = SqlExecutionRepository(session)
    wf_repo = SqlWorkflowRepository(session)

    # Idempotent replay check scoped to caller's tenant AND bound to request payload hash.
    req_hash = canonical_json_hash(payload.model_dump(mode="json"))
    idem_repo = SqlIdempotencyRepository(session)
    existing_idem = await idem_repo.get(
        tenant_id=principal.tenant_id,
        scope="execution.start",
        key=idempotency_key,
    )
    if existing_idem is not None:
        if existing_idem.request_hash != req_hash:
            raise HTTPException(
                status_code=409,
                detail="Idempotency-Key was already used with a different request payload.",
            )
        replay_body = dict(existing_idem.response_body)
        replay_body["idempotent_replay"] = True
        return replay_body

    existing = await exec_repo.get_by_idempotency_key(
        tenant_id=principal.tenant_id,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        return {
            "id": existing.id,
            "workflow_id": existing.workflow_id,
            "workflow_version_id": existing.workflow_version_id,
            "mode": existing.mode,
            "status": existing.status,
            "idempotent_replay": True,
        }

    active_count = await exec_repo.count_active_for_tenant(tenant_id=principal.tenant_id)
    if active_count >= settings.max_concurrent_executions_per_tenant:
        raise HTTPException(
            status_code=429,
            detail="Tenant concurrent execution limit reached.",
        )

    if payload.workflow_version_id:
        wv = await wf_repo.get_workflow_version(
            tenant_id=principal.tenant_id,
            workflow_version_id=payload.workflow_version_id,
        )
    else:
        wv = await wf_repo.get_latest_version(
            tenant_id=principal.tenant_id,
            workflow_id=payload.workflow_id,
        )
    if wv is None:
        raise HTTPException(status_code=404, detail="Workflow version not found.")

    dag = WorkflowDagSpec.model_validate(wv.dag_json)
    cid = correlation_id_ctx.get() or "unknown"
    # Map explicit 5-policy names to canonical DB mode while preserving policy metadata.
    db_mode = "speculative" if payload.mode.startswith("speculative_") else payload.mode
    root_input = dict(payload.root_input)
    if payload.mode.startswith("speculative_"):
        root_input.setdefault("execution_policy", payload.mode)
    execution = await exec_repo.create_execution(
        tenant_id=principal.tenant_id,
        workflow_id=wv.workflow_id,
        workflow_version_id=wv.id,
        mode=db_mode,
        root_input=root_input,
        budget_limit=payload.budget_limit,
        correlation_id=cid,
        created_by=principal.user_id,
        idempotency_key=idempotency_key,
        dag=dag,
    )
    await SqlExecutionEventRepository(session).append(
        ExecutionEventSchema(
            event_type="execution.created",
            execution_id=execution.id,
            tenant_id=principal.tenant_id,
            to_state=ExecutionState.PENDING,
            correlation_id=cid,
            timestamp=utc_now(),
            payload={"mode": payload.mode, "workflow_version_id": wv.id},
        )
    )
    outbox_evt = await SqlOutboxRepository(session).enqueue(
        tenant_id=principal.tenant_id,
        aggregate_id=execution.id,
        topic="execution.requested",
        payload={"execution_id": execution.id, "mode": payload.mode},
    )
    should_dispatch = (
        bool(settings.redis_url)
        and settings.app_env != "test"
        and not bool(celery_app.conf.task_always_eager)
    )
    pending_dispatches: list[dict[str, str]] = []
    if should_dispatch:
        root_node_ids = sorted(n.node_id for n in dag.nodes if not n.dependencies)
        tasks_rows = await exec_repo.list_tasks(
            tenant_id=principal.tenant_id, execution_id=execution.id
        )
        by_node = {t.node_id: t for t in tasks_rows}
        attempt_repo = SqlTaskAttemptRepository(session)
        for node_id in root_node_ids:
            task_row = by_node.get(node_id)
            if task_row is None:
                continue
            task_row.state = ExecutionState.READY.value
            task_row.attempt_count += 1
            att = await attempt_repo.create_attempt(
                tenant_id=principal.tenant_id,
                execution_id=execution.id,
                task_execution_id=task_row.id,
                node_id=node_id,
                attempt_no=task_row.attempt_count,
                idempotency_key=f"exec:{execution.id}:{node_id}:a{task_row.attempt_count}",
            )
            pending_dispatches.append({"node_id": node_id, "attempt_id": att.id})

    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="execution.start",
        resource_type="execution",
        resource_id=execution.id,
        decision="allow",
        correlation_id=cid,
    )
    response_body: dict[str, object] = {
        "id": execution.id,
        "workflow_id": execution.workflow_id,
        "workflow_version_id": execution.workflow_version_id,
        "mode": execution.mode,
        "status": execution.status,
        "idempotent_replay": False,
        "dispatched_tasks": [],
    }
    idem_rec = await idem_repo.save(
        tenant_id=principal.tenant_id,
        scope="execution.start",
        key=idempotency_key,
        request_hash=req_hash,
        response_status=201,
        response_body=response_body,
    )
    await session.commit()

    dispatched_tasks: list[dict[str, str]] = []
    if pending_dispatches:
        ev_repo = SqlExecutionEventRepository(session)
        for item in pending_dispatches:
            try:
                async_res = execute_attempt_task.delay(
                    principal.tenant_id,
                    execution.id,
                    item["attempt_id"],
                    item["node_id"],
                    settings.default_lease_seconds,
                )
                task_id = str(getattr(async_res, "id", "") or "")
                dispatched_tasks.append(
                    {
                        "node_id": item["node_id"],
                        "attempt_id": item["attempt_id"],
                        "celery_task_id": task_id,
                    }
                )
                await ev_repo.append(
                    ExecutionEventSchema(
                        event_type="execution.dispatched",
                        execution_id=execution.id,
                        tenant_id=principal.tenant_id,
                        node_id=item["node_id"],
                        attempt_id=item["attempt_id"],
                        from_state=ExecutionState.PENDING,
                        to_state=ExecutionState.READY,
                        correlation_id=cid,
                        timestamp=utc_now(),
                        payload={
                            "celery_task_id": task_id,
                            "attempt_id": item["attempt_id"],
                            "workflow_version_id": wv.id,
                            "task_always_eager": False,
                        },
                    )
                )
            except Exception as exc:
                await ev_repo.append(
                    ExecutionEventSchema(
                        event_type="execution.dispatch_failed",
                        execution_id=execution.id,
                        tenant_id=principal.tenant_id,
                        node_id=item["node_id"],
                        attempt_id=item["attempt_id"],
                        to_state=ExecutionState.READY,
                        correlation_id=cid,
                        timestamp=utc_now(),
                        payload={"error_type": type(exc).__name__},
                    )
                )
        if dispatched_tasks:
            outbox_evt.status = "published"
            outbox_evt.published_at = utc_now()
        response_body["dispatched_tasks"] = dispatched_tasks
        idem_rec.response_body = dict(response_body)
        await session.commit()
    return response_body


@router.get("")
async def list_executions(
    status: str | None = Query(default=None, max_length=32, pattern=r"^[a-z_]+$"),
    workflow_id: str | None = Query(default=None, max_length=36, pattern=r"^[a-zA-Z0-9_-]+$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    exec_repo = SqlExecutionRepository(session)
    rows, total = await exec_repo.list_executions(
        tenant_id=principal.tenant_id,
        status=status,
        workflow_id=workflow_id,
        offset=offset,
        limit=limit,
    )
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": [
            {
                "id": ex.id,
                "workflow_id": ex.workflow_id,
                "workflow_version_id": ex.workflow_version_id,
                "mode": ex.mode,
                "status": ex.status,
                "cancel_requested": ex.cancel_requested,
                "created_at": ex.created_at.isoformat(),
                "finished_at": ex.finished_at.isoformat() if ex.finished_at else None,
            }
            for ex in rows
        ],
    }


@router.get("/{execution_id}")
async def get_execution(
    execution_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    exec_repo = SqlExecutionRepository(session)
    ex = await exec_repo.get_execution(tenant_id=principal.tenant_id, execution_id=execution_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    tasks = await exec_repo.list_tasks(tenant_id=principal.tenant_id, execution_id=ex.id)
    return {
        "id": ex.id,
        "workflow_id": ex.workflow_id,
        "workflow_version_id": ex.workflow_version_id,
        "mode": ex.mode,
        "status": ex.status,
        "cancel_requested": ex.cancel_requested,
        "version": ex.version,
        "error": ex.error_json,
        "created_at": ex.created_at.isoformat(),
        "started_at": ex.started_at.isoformat() if ex.started_at else None,
        "finished_at": ex.finished_at.isoformat() if ex.finished_at else None,
        "tasks": [
            {
                "node_id": t.node_id,
                "state": t.state,
                "priority": t.priority,
                "attempt_count": t.attempt_count,
                "dead_lettered": t.dead_lettered,
                "output": t.output_json,
                "error": t.error_json,
            }
            for t in tasks
        ],
    }


@router.get("/{execution_id}/events")
async def list_execution_events(
    execution_id: str,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    exec_repo = SqlExecutionRepository(session)
    ex = await exec_repo.get_execution(tenant_id=principal.tenant_id, execution_id=execution_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    events = await SqlExecutionEventRepository(session).list_events(
        tenant_id=principal.tenant_id,
        execution_id=execution_id,
        after_seq=after_seq,
        limit=limit,
    )
    return {
        "execution_id": execution_id,
        "items": [
            {
                "seq": ev.seq,
                "event_type": ev.event_type,
                "node_id": ev.node_id,
                "attempt_id": ev.attempt_id,
                "from_state": ev.from_state,
                "to_state": ev.to_state,
                "payload": ev.payload,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in events
        ],
    }


@router.post("/{execution_id}/cancel")
async def cancel_execution(
    execution_id: str,
    principal: AuthenticatedPrincipal = Depends(
        require_permission(PermissionCode.EXECUTION_CANCEL)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    exec_repo = SqlExecutionRepository(session)
    ex = await exec_repo.get_execution(
        tenant_id=principal.tenant_id, execution_id=execution_id, for_update=True
    )
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    if ex.status in {
        ExecutionState.COMMITTED.value,
        ExecutionState.CANCELLED.value,
        ExecutionState.COMPENSATED.value,
    }:
        raise HTTPException(status_code=409, detail="Execution is already terminal.")

    ex.cancel_requested = True
    ex.version += 1
    if ex.status == ExecutionState.PENDING.value:
        ex.status = ExecutionState.CANCELLED.value
        ex.finished_at = utc_now()

    await SqlExecutionEventRepository(session).append(
        ExecutionEventSchema(
            event_type="execution.cancel_requested",
            execution_id=ex.id,
            tenant_id=principal.tenant_id,
            to_state=ExecutionState(ex.status),
            correlation_id=correlation_id_ctx.get(),
            timestamp=utc_now(),
            payload={"requested_by": principal.user_id},
        )
    )
    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="execution.cancel",
        resource_type="execution",
        resource_id=ex.id,
        decision="allow",
        correlation_id=correlation_id_ctx.get(),
    )
    await session.commit()
    return {"id": ex.id, "status": ex.status, "cancel_requested": ex.cancel_requested}


@router.post("/{execution_id}/tasks/{node_id}/retry")
async def retry_task(
    execution_id: str,
    node_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_RETRY)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    stmt = (
        select(TaskExecution)
        .where(
            TaskExecution.tenant_id == principal.tenant_id,
            TaskExecution.execution_id == execution_id,
            TaskExecution.node_id == node_id,
        )
        .with_for_update()
    )
    task = (await session.execute(stmt)).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    if task.state != ExecutionState.FAILED.value:
        raise HTTPException(status_code=409, detail="Only failed tasks may be retried.")

    max_existing_no = int(
        (
            await session.execute(
                select(func.coalesce(func.max(TaskAttempt.attempt_no), 0)).where(
                    TaskAttempt.tenant_id == principal.tenant_id,
                    TaskAttempt.task_execution_id == task.id,
                )
            )
        ).scalar_one()
    )
    next_attempt_no = max(task.attempt_count, max_existing_no) + 1
    task.state = ExecutionState.READY.value
    task.dead_lettered = False
    task.next_retry_at = utc_now()
    task.attempt_count = next_attempt_no
    task.version += 1
    new_attempt = await SqlTaskAttemptRepository(session).create_attempt(
        tenant_id=principal.tenant_id,
        execution_id=execution_id,
        task_execution_id=task.id,
        node_id=node_id,
        attempt_no=next_attempt_no,
        idempotency_key=f"exec:{execution_id}:{node_id}:a{next_attempt_no}",
    )
    await SqlExecutionEventRepository(session).append(
        ExecutionEventSchema(
            event_type="task.manual_retry",
            execution_id=execution_id,
            tenant_id=principal.tenant_id,
            node_id=node_id,
            attempt_id=new_attempt.id,
            from_state=ExecutionState.FAILED,
            to_state=ExecutionState.READY,
            correlation_id=correlation_id_ctx.get(),
            timestamp=utc_now(),
            payload={"retried_by": principal.user_id, "attempt_no": task.attempt_count},
        )
    )
    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="task.manual_retry",
        resource_type="task",
        resource_id=f"{execution_id}:{node_id}",
        decision="allow",
        correlation_id=correlation_id_ctx.get(),
    )
    await session.commit()
    celery_task_id: str | None = None
    if (
        bool(settings.redis_url)
        and settings.app_env != "test"
        and not bool(celery_app.conf.task_always_eager)
    ):
        try:
            async_res = execute_attempt_task.delay(
                principal.tenant_id,
                execution_id,
                new_attempt.id,
                node_id,
                settings.default_lease_seconds,
            )
            celery_task_id = str(getattr(async_res, "id", "") or "") or None
        except Exception:
            celery_task_id = None
    return {
        "execution_id": execution_id,
        "node_id": node_id,
        "state": task.state,
        "attempt_id": new_attempt.id,
        "celery_task_id": celery_task_id,
    }


@router.get("/{execution_id}/branches")
async def list_speculation_branches(
    execution_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    ex = await SqlExecutionRepository(session).get_execution(
        tenant_id=principal.tenant_id, execution_id=execution_id
    )
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    rows = (
        (
            await session.execute(
                select(SpeculationBranch)
                .where(
                    SpeculationBranch.tenant_id == principal.tenant_id,
                    SpeculationBranch.execution_id == execution_id,
                )
                .order_by(SpeculationBranch.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "execution_id": execution_id,
        "items": [
            {
                "id": b.id,
                "spec_group_id": b.spec_group_id,
                "branch_id": b.branch_id,
                "node_id": b.node_id,
                "attempt_id": b.attempt_id,
                "confidence": b.confidence,
                "estimated_cost": b.estimated_cost,
                "actual_cost": b.actual_cost,
                "state": b.state,
                "outcome": b.outcome,
            }
            for b in rows
        ],
    }


@router.get("/{execution_id}/compensations")
async def list_compensations(
    execution_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    ex = await SqlExecutionRepository(session).get_execution(
        tenant_id=principal.tenant_id, execution_id=execution_id
    )
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    rows = (
        (
            await session.execute(
                select(CompensationRecord)
                .where(
                    CompensationRecord.tenant_id == principal.tenant_id,
                    CompensationRecord.execution_id == execution_id,
                )
                .order_by(CompensationRecord.commit_seq.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "execution_id": execution_id,
        "items": [
            {
                "id": c.id,
                "node_id": c.node_id,
                "commit_seq": c.commit_seq,
                "side_effect_class": c.side_effect_class,
                "compensation_action": c.compensation_action,
                "status": c.status,
                "attempts": c.attempts,
                "reconciled_by": c.reconciled_by,
            }
            for c in rows
        ],
    }


@router.post("/{execution_id}/compensate")
async def trigger_compensation(
    execution_id: str,
    payload: CompensateExecutionRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_permission(PermissionCode.EXECUTION_CANCEL)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    ex = await SqlExecutionRepository(session).get_execution(
        tenant_id=principal.tenant_id, execution_id=execution_id
    )
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    engine = SagaCompensationEngine(session)
    # Without external handler registry wired, non-irreversible effects move safely to UNCERTAIN.
    summary = await engine.compensate_execution(
        tenant_id=principal.tenant_id,
        execution_id=execution_id,
        handlers={},
        reason=payload.reason,
        actor_id=principal.user_id,
        actor_role=principal.role,
        correlation_id=correlation_id_ctx.get() or "saga",
    )
    await session.commit()
    return {
        "execution_id": execution_id,
        "compensated": list(summary.compensated),
        "uncertain": list(summary.uncertain),
        "skipped": list(summary.skipped),
    }


@router.post("/{execution_id}/tasks/{node_id}/reconcile")
async def reconcile_task(
    execution_id: str,
    node_id: str,
    payload: ReconcileTaskRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.APPROVAL_DECIDE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    engine = SagaCompensationEngine(session)
    try:
        task = await engine.reconcile_uncertain(
            tenant_id=principal.tenant_id,
            execution_id=execution_id,
            node_id=node_id,
            resolution=payload.resolution,
            actor_id=principal.user_id,
            actor_role=principal.role,
            note=payload.note,
            correlation_id=correlation_id_ctx.get() or "reconcile",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Task not found.") from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    return {"execution_id": execution_id, "node_id": node_id, "state": task.state}
