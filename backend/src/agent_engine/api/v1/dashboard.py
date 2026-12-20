"""Phase 5 dashboard, SSE streaming, checkpoints, recovery, benchmarks, workers & metrics APIs."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import get_db_session, require_permission
from agent_engine.auth.permissions import PermissionCode
from agent_engine.auth.security import AuthenticatedPrincipal
from agent_engine.commit.checkpoints import verify_checkpoint_integrity
from agent_engine.commit.compensation_registry import (
    CompensationRegistry,
    SimulatedSagaServiceState,
    get_metadata_snapshot,
    register_demo_compensation_handlers,
)
from agent_engine.core.config import Settings
from agent_engine.observability.metrics import METRICS
from agent_engine.state.models import (
    ApprovalRequest,
    CompensationRecord,
    ExecutionCheckpoint,
    ExecutionEvent,
    SpeculationBranch,
    TaskExecution,
    WorkerLease,
    WorkflowExecution,
)
from agent_engine.state.repositories import SqlExecutionRepository

router = APIRouter(tags=["phase5-dashboard"])

_BENCHMARKS_RAW_DIR = Path("benchmarks/raw")


def _default_comp_registry() -> CompensationRegistry:
    reg = CompensationRegistry()
    register_demo_compensation_handlers(reg, SimulatedSagaServiceState())
    return reg


@router.get("/metrics", response_class=PlainTextResponse)
async def prometheus_metrics() -> PlainTextResponse:
    """Prometheus text exposition metrics (no sensitive or high-cardinality labels)."""
    return PlainTextResponse(
        content=METRICS.render_prometheus(),
        media_type="text/plain; version=0.0.4",
    )


@router.get("/api/v1/overview")
async def get_overview(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Live tenant-scoped operational summary (explicit nulls when unavailable)."""
    tid = principal.tenant_id
    exec_rows = (
        await session.execute(
            select(WorkflowExecution.status, func.count())
            .where(WorkflowExecution.tenant_id == tid)
            .group_by(WorkflowExecution.status)
        )
    ).all()
    exec_counts = {str(s): int(c) for s, c in exec_rows}

    task_rows = (
        await session.execute(
            select(TaskExecution.state, func.count())
            .where(TaskExecution.tenant_id == tid)
            .group_by(TaskExecution.state)
        )
    ).all()
    task_counts = {str(s): int(c) for s, c in task_rows}

    pending_approvals = int(
        (
            await session.execute(
                select(func.count())
                .select_from(ApprovalRequest)
                .where(ApprovalRequest.tenant_id == tid, ApprovalRequest.status == "pending")
            )
        ).scalar_one()
    )

    branch_rows = (
        await session.execute(
            select(SpeculationBranch.outcome, func.count())
            .where(SpeculationBranch.tenant_id == tid)
            .group_by(SpeculationBranch.outcome)
        )
    ).all()
    branch_counts = {str(s): int(c) for s, c in branch_rows}

    uncertain_tasks = task_counts.get("uncertain", 0)
    active_workers = int(
        (
            await session.execute(
                select(func.count()).select_from(WorkerLease).where(WorkerLease.status == "active")
            )
        ).scalar_one()
    )

    recent_execs = (
        (
            await session.execute(
                select(WorkflowExecution)
                .where(WorkflowExecution.tenant_id == tid)
                .order_by(WorkflowExecution.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )

    settings: Settings = request.app.state.settings
    return {
        "executions": {
            "active": exec_counts.get("running", 0) + exec_counts.get("pending", 0),
            "completed": exec_counts.get("committed", 0),
            "failed": exec_counts.get("failed", 0),
            "cancelled": exec_counts.get("cancelled", 0),
            "by_status": exec_counts,
        },
        "tasks": {
            "queued": task_counts.get("ready", 0) + task_counts.get("pending", 0),
            "running": task_counts.get("running", 0),
            "speculative": task_counts.get("speculative", 0),
            "uncertain": uncertain_tasks,
            "by_state": task_counts,
        },
        "speculation": {
            "active_branches": branch_counts.get("active", 0),
            "committed_branches": branch_counts.get("committed", 0),
            "cancelled_branches": branch_counts.get("pruned", 0)
            + branch_counts.get("cancelled", 0),
            "conflicts": branch_counts.get("conflict", 0),
        },
        "pending_approvals": pending_approvals,
        "workers_online": active_workers,
        "llm_provider": settings.llm_provider,
        "ollama_default_model": settings.ollama_default_model,
        "recent_executions": [
            {
                "id": e.id,
                "workflow_id": e.workflow_id,
                "mode": e.mode,
                "status": e.status,
                "created_at": e.created_at.isoformat(),
            }
            for e in recent_execs
        ],
    }


@router.get("/api/v1/executions/{execution_id}/stream")
async def stream_execution_events(
    execution_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    max_events: int = Query(default=200, ge=1, le=500),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    """Tenant-scoped SSE stream backed by durable PostgreSQL execution_events."""
    ex = await SqlExecutionRepository(session).get_execution(
        tenant_id=principal.tenant_id, execution_id=execution_id
    )
    if ex is None:
        raise HTTPException(status_code=404, detail="Execution not found.")

    start_seq = 0
    if last_event_id and last_event_id.isdigit():
        start_seq = int(last_event_id)

    events = (
        (
            await session.execute(
                select(ExecutionEvent)
                .where(
                    ExecutionEvent.tenant_id == principal.tenant_id,
                    ExecutionEvent.execution_id == execution_id,
                    ExecutionEvent.seq > start_seq,
                )
                .order_by(ExecutionEvent.seq.asc())
                .limit(max_events)
            )
        )
        .scalars()
        .all()
    )

    async def _gen() -> AsyncIterator[str]:
        for ev in events:
            if await request.is_disconnected():
                return
            payload = {
                "seq": ev.seq,
                "event_type": ev.event_type,
                "node_id": ev.node_id,
                "attempt_id": ev.attempt_id,
                "from_state": ev.from_state,
                "to_state": ev.to_state,
                "payload": ev.payload,
                "created_at": ev.created_at.isoformat(),
            }
            yield f"id: {ev.seq}\nevent: execution_event\ndata: {json.dumps(payload)}\n\n"
        yield ": heartbeat\n\n"
        await asyncio.sleep(0)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/v1/executions/{execution_id}/checkpoints")
async def list_execution_checkpoints(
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
                select(ExecutionCheckpoint)
                .where(
                    ExecutionCheckpoint.tenant_id == principal.tenant_id,
                    ExecutionCheckpoint.execution_id == execution_id,
                )
                .order_by(ExecutionCheckpoint.created_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return {
        "execution_id": execution_id,
        "items": [
            {
                "id": cp.id,
                "node_id": cp.node_id,
                "attempt_id": cp.attempt_id,
                "checksum": cp.checksum,
                "integrity_valid": verify_checkpoint_integrity(cp),
                "committed_nodes": sorted(cp.state_snapshot.get("committed_outputs", {}).keys()),
                "created_at": cp.created_at.isoformat(),
            }
            for cp in rows
        ],
    }


@router.get("/api/v1/recovery/summary")
async def get_recovery_summary(
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    tid = principal.tenant_id
    tasks = (
        (
            await session.execute(
                select(TaskExecution)
                .where(
                    TaskExecution.tenant_id == tid,
                    TaskExecution.state.in_(["failed", "uncertain", "compensating"]),
                )
                .order_by(TaskExecution.updated_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    comps = (
        (
            await session.execute(
                select(CompensationRecord)
                .where(CompensationRecord.tenant_id == tid)
                .order_by(CompensationRecord.updated_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return {
        "attention_tasks": [
            {
                "execution_id": t.execution_id,
                "node_id": t.node_id,
                "state": t.state,
                "dead_lettered": t.dead_lettered,
                "error_json": t.error_json,
                "updated_at": t.updated_at.isoformat(),
            }
            for t in tasks
        ],
        "compensations": [
            {
                "id": c.id,
                "execution_id": c.execution_id,
                "node_id": c.node_id,
                "commit_seq": c.commit_seq,
                "side_effect_class": c.side_effect_class,
                "compensation_action": c.compensation_action,
                "status": c.status,
                "attempts": c.attempts,
            }
            for c in comps
        ],
    }


@router.get("/api/v1/compensations/contracts")
async def list_compensation_contracts(
    _principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
) -> dict[str, object]:
    return {"items": get_metadata_snapshot(_default_comp_registry())}


@router.get("/api/v1/workers")
async def list_workers(
    _principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    rows = (
        (
            await session.execute(
                select(WorkerLease).order_by(WorkerLease.last_heartbeat_at.desc()).limit(100)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "worker_id": w.worker_id,
                "hostname": w.hostname,
                "status": w.status,
                "current_task_attempt_id": w.current_task_attempt_id,
                "fencing_token": w.fencing_token,
                "last_heartbeat_at": w.last_heartbeat_at.isoformat(),
                "lease_expires_at": w.lease_expires_at.isoformat(),
            }
            for w in rows
        ]
    }


def _load_benchmark_suites() -> list[dict[str, Any]]:
    suites: list[dict[str, Any]] = []
    if _BENCHMARKS_RAW_DIR.is_dir():
        for path in sorted(_BENCHMARKS_RAW_DIR.glob("*.jsonl")):
            records: list[dict[str, Any]] = []
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped:
                    records.append(json.loads(stripped))
            suites.append({"suite": path.stem, "filename": path.name, "records": records})
    return suites


@router.get("/api/v1/benchmarks")
async def list_benchmarks(
    _principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_READ)),
) -> dict[str, object]:
    """Return actual persisted JSONL benchmark artifacts from benchmarks/raw/."""
    suites = await asyncio.to_thread(_load_benchmark_suites)
    return {"suites": suites}


@router.get("/api/v1/settings/runtime")
async def get_runtime_settings(
    request: Request,
    _principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.TENANT_ADMIN)),
) -> dict[str, object]:
    """Expose non-secret server-enforced runtime policy configuration."""
    s: Settings = request.app.state.settings
    return {
        "app_env": s.app_env,
        "llm_provider": s.llm_provider,
        "ollama_default_model": s.ollama_default_model,
        "llm_max_concurrent_local": s.llm_max_concurrent_local,
        "dag_max_nodes": s.dag_max_nodes,
        "dag_max_edges": s.dag_max_edges,
        "dag_max_depth": s.dag_max_depth,
        "max_concurrent_executions_per_tenant": s.max_concurrent_executions_per_tenant,
        "max_concurrent_tasks": s.max_concurrent_tasks,
        "speculation_enabled": s.speculation_enabled,
        "speculation_max_branches": s.speculation_max_branches,
        "default_lease_seconds": s.default_lease_seconds,
        "enable_code_execution_sandbox": s.enable_code_execution_sandbox,
    }
