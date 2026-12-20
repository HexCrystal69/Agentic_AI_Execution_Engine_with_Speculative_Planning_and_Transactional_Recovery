"""Tenant-scoped async PostgreSQL repositories implementing Phase 1 contracts.

All queries use parameterized SQLAlchemy statements and strictly filter by `tenant_id`
to prevent IDOR/BOLA and cross-tenant leakage.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.core.errors import InvalidStateTransitionError
from agent_engine.domain.schemas import ExecutionEventSchema, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState, assert_transition
from agent_engine.state.database import utc_now
from agent_engine.state.models import (
    AuditRecord,
    ExecutionCheckpoint,
    ExecutionEvent,
    IdempotencyRecord,
    OutboxEvent,
    TaskAttempt,
    TaskExecution,
    WorkerLease,
    Workflow,
    WorkflowDependency,
    WorkflowExecution,
    WorkflowNode,
    WorkflowVersion,
)


def canonical_json_hash(data: Any) -> str:
    """Deterministic SHA-256 hash over canonicalized JSON."""
    serialized = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()


class SqlWorkflowRepository:
    """Tenant-scoped workflow and immutable workflow-version repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_workflow(
        self,
        *,
        tenant_id: str,
        name: str,
        description: str,
        created_by: str,
    ) -> Workflow:
        wf = Workflow(
            tenant_id=tenant_id,
            name=name,
            description=description,
            created_by=created_by,
        )
        self._session.add(wf)
        await self._session.flush()
        return wf

    async def get_workflow(self, *, tenant_id: str, workflow_id: str) -> Workflow | None:
        stmt = select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.tenant_id == tenant_id,
            Workflow.deleted_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_workflows(
        self,
        *,
        tenant_id: str,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[Sequence[Workflow], int]:
        bounded_limit = min(max(limit, 1), 100)
        bounded_offset = max(offset, 0)
        base = select(Workflow).where(
            Workflow.tenant_id == tenant_id,
            Workflow.deleted_at.is_(None),
        )
        total = (
            await self._session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        rows = (
            (
                await self._session.execute(
                    base.order_by(Workflow.created_at.desc())
                    .offset(bounded_offset)
                    .limit(bounded_limit)
                )
            )
            .scalars()
            .all()
        )
        return rows, int(total)

    async def create_version(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        dag: WorkflowDagSpec,
        dag_hash: str,
        created_by: str,
    ) -> WorkflowVersion:
        wf_stmt = (
            select(Workflow)
            .where(
                Workflow.id == workflow_id,
                Workflow.tenant_id == tenant_id,
                Workflow.deleted_at.is_(None),
            )
            .with_for_update()
        )
        wf = (await self._session.execute(wf_stmt)).scalar_one_or_none()
        if wf is None:
            raise LookupError("Workflow not found.")

        next_version = wf.latest_version + 1
        wf.latest_version = next_version
        wf.version += 1

        wv = WorkflowVersion(
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            version_number=next_version,
            dag_schema_version=dag.schema_version,
            dag_json=dag.model_dump(mode="json"),
            dag_hash=dag_hash,
            created_by=created_by,
        )
        self._session.add(wv)
        await self._session.flush()

        for node in dag.nodes:
            self._session.add(
                WorkflowNode(
                    tenant_id=tenant_id,
                    workflow_version_id=wv.id,
                    node_id=node.node_id,
                    node_type=node.node_type,
                    tool_name=node.tool_name,
                    side_effect_class=node.side_effect_class.value,
                    spec_group_id=node.spec_group_id,
                    priority=node.priority,
                    timeout_seconds=node.timeout_seconds,
                    max_retries=node.max_retries,
                    node_metadata=dict(node.metadata),
                )
            )
            seen: set[str] = set()
            for dep in node.dependencies:
                if dep in seen:
                    continue
                seen.add(dep)
                self._session.add(
                    WorkflowDependency(
                        tenant_id=tenant_id,
                        workflow_version_id=wv.id,
                        from_node_id=dep,
                        to_node_id=node.node_id,
                    )
                )

        await self._session.flush()
        return wv

    async def get_workflow_version(
        self,
        *,
        tenant_id: str,
        workflow_version_id: str,
    ) -> WorkflowVersion | None:
        stmt = select(WorkflowVersion).where(
            WorkflowVersion.id == workflow_version_id,
            WorkflowVersion.tenant_id == tenant_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_latest_version(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
    ) -> WorkflowVersion | None:
        stmt = (
            select(WorkflowVersion)
            .where(
                WorkflowVersion.tenant_id == tenant_id,
                WorkflowVersion.workflow_id == workflow_id,
            )
            .order_by(WorkflowVersion.version_number.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlExecutionRepository:
    """Tenant-scoped execution and task-execution repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count_active_for_tenant(self, *, tenant_id: str) -> int:
        stmt = (
            select(func.count())
            .select_from(WorkflowExecution)
            .where(
                WorkflowExecution.tenant_id == tenant_id,
                WorkflowExecution.status.in_(("pending", "ready", "running")),
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def get_by_idempotency_key(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
    ) -> WorkflowExecution | None:
        stmt = select(WorkflowExecution).where(
            WorkflowExecution.tenant_id == tenant_id,
            WorkflowExecution.idempotency_key == idempotency_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def create_execution(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        workflow_version_id: str,
        mode: str,
        root_input: Mapping[str, Any],
        budget_limit: Mapping[str, Any],
        correlation_id: str,
        created_by: str,
        idempotency_key: str,
        dag: WorkflowDagSpec,
    ) -> WorkflowExecution:
        execution = WorkflowExecution(
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            workflow_version_id=workflow_version_id,
            mode=mode,
            status=ExecutionState.PENDING.value,
            root_input=dict(root_input),
            budget_limit=dict(budget_limit),
            correlation_id=correlation_id,
            created_by=created_by,
            idempotency_key=idempotency_key,
        )
        self._session.add(execution)
        await self._session.flush()

        for node in sorted(dag.nodes, key=lambda n: n.node_id):
            self._session.add(
                TaskExecution(
                    tenant_id=tenant_id,
                    execution_id=execution.id,
                    node_id=node.node_id,
                    state=ExecutionState.PENDING.value,
                    priority=node.priority,
                    max_retries=node.max_retries,
                )
            )
        await self._session.flush()
        return execution

    async def get_execution(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        for_update: bool = False,
    ) -> WorkflowExecution | None:
        stmt = select(WorkflowExecution).where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == tenant_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_executions(
        self,
        *,
        tenant_id: str,
        status: str | None = None,
        workflow_id: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[Sequence[WorkflowExecution], int]:
        bounded_limit = min(max(limit, 1), 100)
        bounded_offset = max(offset, 0)
        base = select(WorkflowExecution).where(WorkflowExecution.tenant_id == tenant_id)
        if status:
            base = base.where(WorkflowExecution.status == status)
        if workflow_id:
            base = base.where(WorkflowExecution.workflow_id == workflow_id)

        total = (
            await self._session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        rows = (
            (
                await self._session.execute(
                    base.order_by(WorkflowExecution.created_at.desc())
                    .offset(bounded_offset)
                    .limit(bounded_limit)
                )
            )
            .scalars()
            .all()
        )
        return rows, int(total)

    async def list_tasks(
        self,
        *,
        tenant_id: str,
        execution_id: str,
    ) -> Sequence[TaskExecution]:
        stmt = (
            select(TaskExecution)
            .where(
                TaskExecution.tenant_id == tenant_id,
                TaskExecution.execution_id == execution_id,
            )
            .order_by(TaskExecution.priority.desc(), TaskExecution.node_id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def update_execution_status_occ(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        expected_version: int,
        to_status: ExecutionState,
        error_json: dict[str, Any] | None = None,
        finished: bool = False,
    ) -> bool:
        values: dict[str, Any] = {
            "status": to_status.value,
            "version": expected_version + 1,
        }
        if error_json is not None:
            values["error_json"] = error_json
        if finished:
            values["finished_at"] = utc_now()

        stmt = (
            update(WorkflowExecution)
            .where(
                WorkflowExecution.id == execution_id,
                WorkflowExecution.tenant_id == tenant_id,
                WorkflowExecution.version == expected_version,
            )
            .values(**values)
        )
        res = await self._session.execute(stmt)
        return (res.rowcount or 0) == 1  # type: ignore[attr-defined]


class SqlTaskAttemptRepository:
    """Lease-fenced task attempt repository preventing stale-worker commits (INV-04)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_attempt(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        task_execution_id: str,
        node_id: str,
        attempt_no: int,
        idempotency_key: str,
        is_speculative: bool = False,
        spec_group_id: str | None = None,
        branch_id: str | None = None,
    ) -> TaskAttempt:
        existing = (
            await self._session.execute(
                select(TaskAttempt).where(TaskAttempt.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        attempt = TaskAttempt(
            tenant_id=tenant_id,
            execution_id=execution_id,
            task_execution_id=task_execution_id,
            node_id=node_id,
            attempt_no=attempt_no,
            state=ExecutionState.READY.value,
            is_speculative=is_speculative,
            spec_group_id=spec_group_id,
            branch_id=branch_id,
            idempotency_key=idempotency_key,
        )
        self._session.add(attempt)
        await self._session.flush()
        return attempt

    async def acquire_lease(
        self,
        *,
        tenant_id: str,
        attempt_id: str,
        worker_id: str,
        lease_seconds: int = 30,
    ) -> int | None:
        """Atomically acquire/renew lease and mint a strictly monotonic fencing_token."""
        now = utc_now()
        expires = now + timedelta(seconds=lease_seconds)

        attempt = (
            await self._session.execute(
                select(TaskAttempt)
                .where(TaskAttempt.id == attempt_id, TaskAttempt.tenant_id == tenant_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if attempt is None:
            return None

        if attempt.state not in {
            ExecutionState.READY.value,
            ExecutionState.RUNNING.value,
        }:
            return None

        # Reject acquisition if another worker holds an unexpired lease.
        if (
            attempt.worker_id
            and attempt.worker_id != worker_id
            and attempt.lease_expires_at is not None
            and attempt.lease_expires_at > now
        ):
            return None

        task_exec = (
            await self._session.execute(
                select(TaskExecution)
                .where(
                    TaskExecution.id == attempt.task_execution_id,
                    TaskExecution.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one()

        new_token = task_exec.current_fencing_token + 1
        task_exec.current_fencing_token = new_token
        task_exec.version += 1

        attempt.worker_id = worker_id
        attempt.fencing_token = new_token
        attempt.lease_expires_at = expires
        if attempt.started_at is None:
            attempt.started_at = now
        if attempt.state == ExecutionState.READY.value:
            attempt.state = ExecutionState.RUNNING.value
            task_exec.state = ExecutionState.RUNNING.value

        # Update worker registry heartbeat.
        wl = (
            await self._session.execute(
                select(WorkerLease).where(WorkerLease.worker_id == worker_id).with_for_update()
            )
        ).scalar_one_or_none()
        if wl is None:
            wl = WorkerLease(
                worker_id=worker_id,
                status="active",
                current_task_attempt_id=attempt_id,
                fencing_token=new_token,
                last_heartbeat_at=now,
                lease_expires_at=expires,
            )
            self._session.add(wl)
        else:
            wl.status = "active"
            wl.current_task_attempt_id = attempt_id
            wl.fencing_token = max(wl.fencing_token, new_token)
            wl.last_heartbeat_at = now
            wl.lease_expires_at = expires

        await self._session.flush()
        return new_token

    async def transition_with_fence(
        self,
        *,
        tenant_id: str,
        attempt_id: str,
        fencing_token: int,
        from_state: ExecutionState,
        to_state: ExecutionState,
        output: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> bool:
        """Atomically transition attempt & parent task iff fencing_token matches current."""
        assert_transition(from_state, to_state)
        now = utc_now()

        attempt = (
            await self._session.execute(
                select(TaskAttempt)
                .where(TaskAttempt.id == attempt_id, TaskAttempt.tenant_id == tenant_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if attempt is None:
            return False

        task_exec = (
            await self._session.execute(
                select(TaskExecution)
                .where(
                    TaskExecution.id == attempt.task_execution_id,
                    TaskExecution.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one()

        # Fence check: reject stale worker token or expired lease.
        if (
            attempt.fencing_token != fencing_token
            or task_exec.current_fencing_token != fencing_token
        ):
            return False
        if attempt.state != from_state.value:
            raise InvalidStateTransitionError(
                f"Expected state '{from_state.value}', found '{attempt.state}'."
            )

        attempt.state = to_state.value
        task_exec.state = to_state.value
        task_exec.version += 1
        if output is not None:
            attempt.output_json = dict(output)
            task_exec.output_json = dict(output)
        if error is not None:
            attempt.error_json = dict(error)
            task_exec.error_json = dict(error)
        if to_state in {
            ExecutionState.COMMITTED,
            ExecutionState.FAILED,
            ExecutionState.CANCELLED,
            ExecutionState.COMPENSATED,
            ExecutionState.UNCERTAIN,
        }:
            attempt.finished_at = now

        await self._session.flush()
        return True

    async def find_expired_running_attempts(
        self,
        *,
        now: datetime | None = None,
        limit: int = 100,
    ) -> Sequence[TaskAttempt]:
        cutoff = now or utc_now()
        stmt = (
            select(TaskAttempt)
            .where(
                TaskAttempt.state == ExecutionState.RUNNING.value,
                TaskAttempt.lease_expires_at.is_not(None),
                TaskAttempt.lease_expires_at < cutoff,
            )
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()


class SqlExecutionEventRepository:
    """Append-only event log repository (INV-07; no update/delete methods)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, event: ExecutionEventSchema) -> int:
        row = ExecutionEvent(
            tenant_id=event.tenant_id,
            execution_id=event.execution_id,
            node_id=event.node_id,
            attempt_id=event.attempt_id,
            event_type=event.event_type,
            from_state=event.from_state.value if event.from_state else None,
            to_state=event.to_state.value if event.to_state else None,
            payload=dict(event.payload),
            correlation_id=event.correlation_id,
            created_at=event.timestamp,
        )
        self._session.add(row)
        await self._session.flush()
        return int(row.seq)

    async def list_events(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        after_seq: int = 0,
        limit: int = 100,
    ) -> Sequence[ExecutionEvent]:
        bounded_limit = min(max(limit, 1), 200)
        stmt = (
            select(ExecutionEvent)
            .where(
                ExecutionEvent.tenant_id == tenant_id,
                ExecutionEvent.execution_id == execution_id,
                ExecutionEvent.seq > after_seq,
            )
            .order_by(ExecutionEvent.seq.asc())
            .limit(bounded_limit)
        )
        return (await self._session.execute(stmt)).scalars().all()


class SqlCheckpointRepository:
    """Durable node checkpoint repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_checkpoint(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        attempt_id: str,
        state_snapshot: Mapping[str, Any],
    ) -> ExecutionCheckpoint:
        snap = dict(state_snapshot)
        cp = ExecutionCheckpoint(
            tenant_id=tenant_id,
            execution_id=execution_id,
            node_id=node_id,
            attempt_id=attempt_id,
            state_snapshot=snap,
            checksum=canonical_json_hash(snap),
        )
        self._session.add(cp)
        await self._session.flush()
        return cp

    async def get_latest_checkpoint(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
    ) -> ExecutionCheckpoint | None:
        stmt = (
            select(ExecutionCheckpoint)
            .where(
                ExecutionCheckpoint.tenant_id == tenant_id,
                ExecutionCheckpoint.execution_id == execution_id,
                ExecutionCheckpoint.node_id == node_id,
            )
            .order_by(ExecutionCheckpoint.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlOutboxRepository:
    """Transactional outbox enqueue & publish-mark repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        *,
        tenant_id: str,
        aggregate_id: str,
        topic: str,
        payload: Mapping[str, Any],
    ) -> OutboxEvent:
        evt = OutboxEvent(
            tenant_id=tenant_id,
            aggregate_id=aggregate_id,
            topic=topic,
            payload=dict(payload),
            status="pending",
        )
        self._session.add(evt)
        await self._session.flush()
        return evt

    async def list_pending(self, *, limit: int = 100) -> Sequence[OutboxEvent]:
        stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.status == "pending", OutboxEvent.available_at <= utc_now())
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()


class SqlAuditRepository:
    """Append-only governance and security audit log repository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        action: str,
        resource_type: str,
        decision: str,
        tenant_id: str | None = None,
        actor_id: str | None = None,
        actor_role: str | None = None,
        resource_id: str | None = None,
        correlation_id: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> AuditRecord:
        row = AuditRecord(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            decision=decision,
            correlation_id=correlation_id,
            details=dict(details or {}),
        )
        self._session.add(row)
        await self._session.flush()
        return row


class SqlIdempotencyRepository:
    """API-level idempotency record lookup and persistence."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, *, tenant_id: str, scope: str, key: str) -> IdempotencyRecord | None:
        stmt = select(IdempotencyRecord).where(
            IdempotencyRecord.tenant_id == tenant_id,
            IdempotencyRecord.scope == scope,
            IdempotencyRecord.key == key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def save(
        self,
        *,
        tenant_id: str,
        scope: str,
        key: str,
        request_hash: str,
        response_status: int,
        response_body: Mapping[str, Any],
    ) -> IdempotencyRecord:
        rec = IdempotencyRecord(
            tenant_id=tenant_id,
            scope=scope,
            key=key,
            request_hash=request_hash,
            response_status=response_status,
            response_body=dict(response_body),
        )
        self._session.add(rec)
        await self._session.flush()
        return rec
