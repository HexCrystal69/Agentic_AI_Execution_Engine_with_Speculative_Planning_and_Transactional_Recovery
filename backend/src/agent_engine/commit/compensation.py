"""Saga compensation engine (reverse commit order) and uncertain-outcome reconciliation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.core.errors import InvalidStateTransitionError
from agent_engine.domain.schemas import ExecutionEventSchema
from agent_engine.domain.states import ExecutionState, SideEffectClass, assert_transition
from agent_engine.state.database import utc_now
from agent_engine.state.models import CompensationRecord, TaskExecution
from agent_engine.state.repositories import SqlAuditRepository, SqlExecutionEventRepository

CompensationHandler = Callable[[CompensationRecord], Awaitable[Literal["ok", "uncertain"]]]


@dataclass(frozen=True)
class CompensationSummary:
    compensated: tuple[str, ...]
    uncertain: tuple[str, ...]
    skipped: tuple[str, ...]


class SagaCompensationEngine:
    """Executes compensating actions strictly in reverse commit order.

    Never claims universal rollback: irreversible external effects are skipped
    and recorded explicitly, while timeouts/ambiguous results transition to
    `UNCERTAIN` for manual or automated reconciliation.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def compensate_execution(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        handlers: dict[str, CompensationHandler],
        reason: str,
        actor_id: str | None = None,
        actor_role: str | None = None,
        correlation_id: str = "saga",
    ) -> CompensationSummary:
        records = (
            (
                await self._session.execute(
                    select(CompensationRecord)
                    .where(
                        CompensationRecord.tenant_id == tenant_id,
                        CompensationRecord.execution_id == execution_id,
                        CompensationRecord.status == "pending",
                    )
                    .order_by(CompensationRecord.commit_seq.desc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        compensated: list[str] = []
        uncertain: list[str] = []
        skipped: list[str] = []

        for rec in records:
            if rec.side_effect_class == SideEffectClass.IRREVERSIBLE_EXTERNAL.value:
                rec.status = "skipped"
                rec.error_json = {"reason": "irreversible_external_not_compensatable"}
                skipped.append(rec.node_id)
                continue

            handler = handlers.get(rec.compensation_action)
            task = (
                await self._session.execute(
                    select(TaskExecution).where(
                        TaskExecution.id == rec.task_execution_id,
                        TaskExecution.tenant_id == tenant_id,
                    )
                )
            ).scalar_one()

            task_state = ExecutionState(task.state)
            if task_state in {ExecutionState.COMMITTED, ExecutionState.FAILED}:
                assert_transition(task_state, ExecutionState.COMPENSATING)
                task.state = ExecutionState.COMPENSATING.value

            rec.status = "compensating"
            rec.attempts += 1

            if handler is None:
                rec.status = "uncertain"
                rec.error_json = {
                    "reason": f"No compensation handler registered for '{rec.compensation_action}'."
                }
                task.state = ExecutionState.UNCERTAIN.value
                uncertain.append(rec.node_id)
                await self._emit(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    node_id=rec.node_id,
                    attempt_id=rec.attempt_id,
                    to_state=ExecutionState.UNCERTAIN,
                    event_type="compensation.uncertain",
                    correlation_id=correlation_id,
                    payload={"reason": "missing_handler", "action": rec.compensation_action},
                )
                continue

            try:
                outcome = await handler(rec)
            except Exception as exc:
                rec.status = "uncertain"
                rec.error_json = {"error_type": type(exc).__name__, "reason": str(exc)[:300]}
                task.state = ExecutionState.UNCERTAIN.value
                uncertain.append(rec.node_id)
                await self._emit(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    node_id=rec.node_id,
                    attempt_id=rec.attempt_id,
                    to_state=ExecutionState.UNCERTAIN,
                    event_type="compensation.uncertain",
                    correlation_id=correlation_id,
                    payload={"error_type": type(exc).__name__},
                )
                continue

            if outcome == "ok":
                assert_transition(ExecutionState.COMPENSATING, ExecutionState.COMPENSATED)
                rec.status = "compensated"
                task.state = ExecutionState.COMPENSATED.value
                compensated.append(rec.node_id)
                await self._emit(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    node_id=rec.node_id,
                    attempt_id=rec.attempt_id,
                    to_state=ExecutionState.COMPENSATED,
                    event_type="compensation.succeeded",
                    correlation_id=correlation_id,
                    payload={"commit_seq": rec.commit_seq, "reason": reason},
                )
            else:
                assert_transition(ExecutionState.COMPENSATING, ExecutionState.UNCERTAIN)
                rec.status = "uncertain"
                task.state = ExecutionState.UNCERTAIN.value
                uncertain.append(rec.node_id)
                await self._emit(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    node_id=rec.node_id,
                    attempt_id=rec.attempt_id,
                    to_state=ExecutionState.UNCERTAIN,
                    event_type="compensation.uncertain",
                    correlation_id=correlation_id,
                    payload={"reason": "ambiguous_external_outcome"},
                )

        await SqlAuditRepository(self._session).record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_role=actor_role,
            action="execution.compensate",
            resource_type="execution",
            resource_id=execution_id,
            decision="allow",
            correlation_id=correlation_id,
            details={
                "reason": reason,
                "compensated": compensated,
                "uncertain": uncertain,
                "skipped": skipped,
            },
        )
        return CompensationSummary(
            compensated=tuple(compensated),
            uncertain=tuple(uncertain),
            skipped=tuple(skipped),
        )

    async def reconcile_uncertain(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        resolution: Literal["committed", "compensated", "failed"],
        actor_id: str,
        actor_role: str,
        note: str = "",
        correlation_id: str = "reconcile",
    ) -> TaskExecution:
        """Explicitly resolve an UNCERTAIN task node with full audit traceability."""
        task = (
            await self._session.execute(
                select(TaskExecution)
                .where(
                    TaskExecution.tenant_id == tenant_id,
                    TaskExecution.execution_id == execution_id,
                    TaskExecution.node_id == node_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if task is None:
            raise LookupError(f"Task '{node_id}' not found in execution {execution_id}.")
        current = ExecutionState(task.state)
        if current != ExecutionState.UNCERTAIN:
            raise InvalidStateTransitionError(
                f"Cannot reconcile task in state '{current.value}'; expected 'uncertain'."
            )
        target = ExecutionState(resolution)
        assert_transition(current, target)
        task.state = target.value
        task.version += 1

        now = utc_now()
        comp = (
            await self._session.execute(
                select(CompensationRecord)
                .where(
                    CompensationRecord.tenant_id == tenant_id,
                    CompensationRecord.task_execution_id == task.id,
                    CompensationRecord.status == "uncertain",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if comp is not None:
            comp.status = (
                "reconciled_commit"
                if target == ExecutionState.COMMITTED
                else "reconciled_compensated"
            )
            comp.reconciled_by = actor_id
            comp.reconciled_at = now
            comp.error_json = {"resolution_note": note[:500]}

        await self._emit(
            tenant_id=tenant_id,
            execution_id=execution_id,
            node_id=node_id,
            attempt_id=None,
            to_state=target,
            event_type="task.reconciled",
            correlation_id=correlation_id,
            payload={"resolution": resolution, "actor_id": actor_id, "note": note[:200]},
        )
        await SqlAuditRepository(self._session).record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_role=actor_role,
            action="task.reconcile",
            resource_type="task_execution",
            resource_id=task.id,
            decision="allow",
            correlation_id=correlation_id,
            details={"execution_id": execution_id, "node_id": node_id, "resolution": resolution},
        )
        return task

    async def _emit(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        attempt_id: str | None,
        to_state: ExecutionState,
        event_type: str,
        correlation_id: str,
        payload: dict[str, object],
    ) -> None:
        await SqlExecutionEventRepository(self._session).append(
            ExecutionEventSchema(
                event_type=event_type,
                execution_id=execution_id,
                tenant_id=tenant_id,
                node_id=node_id,
                attempt_id=attempt_id,
                to_state=to_state,
                correlation_id=correlation_id,
                timestamp=utc_now(),
                payload=payload,
            )
        )
