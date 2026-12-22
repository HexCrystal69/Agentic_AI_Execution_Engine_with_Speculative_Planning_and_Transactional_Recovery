"""Authoritative PostgreSQL CommitCoordinator: fencing, OCC, winner commit & outbox."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.commit.occ import ConflictReport, detect_conflicts
from agent_engine.core.errors import ConflictError, PolicyViolationError
from agent_engine.domain.schemas import ExecutionEventSchema
from agent_engine.domain.states import (
    ExecutionState,
    SideEffectClass,
    assert_transition,
)
from agent_engine.state.database import utc_now
from agent_engine.state.models import (
    CompensationRecord,
    SpeculationBranch,
    StateKV,
    TaskAttempt,
    TaskExecution,
    WorkflowExecution,
)
from agent_engine.state.repositories import (
    SqlExecutionEventRepository,
    SqlOutboxRepository,
)


@dataclass(frozen=True)
class CommitResult:
    committed: bool
    conflict_report: ConflictReport | None
    attempt_id: str
    node_id: str
    fencing_token: int
    new_versions: dict[str, int]
    cancelled_siblings: int
    compensation_record_id: str | None = None
    reason: str = ""


class StaleWorkerCommitError(ConflictError):
    """Raised when an attempt presents a stale or mismatched fencing token (INV-04)."""

    code = "STALE_FENCING_TOKEN"


class CommitCoordinator:
    """Executes atomic conflict-safe commits and sibling pruning in PostgreSQL."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load_current_versions(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        keys: set[str],
        for_update: bool = False,
    ) -> dict[str, StateKV]:
        if not keys:
            return {}
        stmt = select(StateKV).where(
            StateKV.tenant_id == tenant_id,
            StateKV.execution_id == execution_id,
            StateKV.key.in_(sorted(keys)),
        )
        if for_update:
            stmt = stmt.order_by(StateKV.key.asc()).with_for_update()
        rows = (await self._session.execute(stmt)).scalars().all()
        return {row.key: row for row in rows}

    async def commit_attempt(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        attempt_id: str,
        fencing_token: int,
        expected_read_versions: Mapping[str, int],
        write_set: Mapping[str, Mapping[str, Any]],
        output: Mapping[str, Any] | None = None,
        side_effect_class: SideEffectClass = SideEffectClass.READ_ONLY,
        compensation_action: str | None = None,
        spec_group_id: str | None = None,
        branch_id: str | None = None,
        approval_verified: bool = False,
        correlation_id: str = "commit",
    ) -> CommitResult:
        """Atomically validate fencing token, OCC versions, and policy, then commit."""
        if side_effect_class == SideEffectClass.IRREVERSIBLE_EXTERNAL and not approval_verified:
            raise PolicyViolationError(
                "INV-08 violation: irreversible external commit requires verified bound approval."
            )

        # Determine parent task_execution_id without locking the attempt first, then ALWAYS
        # lock TaskExecution BEFORE TaskAttempt (strict hierarchical lock ordering prevents
        # deadlocks when two speculative siblings race to commit and cancel each other).
        task_exec_id = (
            await self._session.execute(
                select(TaskAttempt.task_execution_id).where(
                    TaskAttempt.id == attempt_id,
                    TaskAttempt.tenant_id == tenant_id,
                    TaskAttempt.execution_id == execution_id,
                )
            )
        ).scalar_one_or_none()
        if task_exec_id is None:
            raise LookupError(f"Task attempt {attempt_id} not found for tenant {tenant_id}.")

        task = (
            await self._session.execute(
                select(TaskExecution)
                .where(
                    TaskExecution.id == task_exec_id,
                    TaskExecution.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one()

        # Lock task attempt and verify monotonic fencing token (INV-04).
        attempt = (
            await self._session.execute(
                select(TaskAttempt)
                .where(
                    TaskAttempt.id == attempt_id,
                    TaskAttempt.tenant_id == tenant_id,
                    TaskAttempt.execution_id == execution_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if attempt is None:
            raise LookupError(f"Task attempt {attempt_id} not found for tenant {tenant_id}.")
        if attempt.fencing_token != fencing_token:
            raise StaleWorkerCommitError(
                f"Stale fencing token {fencing_token}; authoritative token is "
                f"{attempt.fencing_token}."
            )
        # For non-speculative attempts, enforce task-level monotonic fencing (INV-04).
        # For speculative sibling attempts running concurrently in the same spec_group_id,
        # each branch validates against its own attempt.fencing_token above while the
        # FOR UPDATE task lock + spec_group single-winner check below enforce uniqueness.
        is_concurrent_spec_branch = bool(
            attempt.is_speculative and spec_group_id and attempt.spec_group_id == spec_group_id
        )
        if not is_concurrent_spec_branch and task.current_fencing_token > fencing_token:
            raise StaleWorkerCommitError(
                f"Task {task.node_id} already fenced at {task.current_fencing_token} "
                f"(attempt presented {fencing_token})."
            )

        # Recheck authoritative execution-level cancellation before mutating state
        # (unless this is an idempotent replay of an already-committed attempt).
        current_state = ExecutionState(attempt.state)
        if current_state != ExecutionState.COMMITTED:
            exec_row = (
                await self._session.execute(
                    select(WorkflowExecution.cancel_requested, WorkflowExecution.status).where(
                        WorkflowExecution.id == execution_id,
                        WorkflowExecution.tenant_id == tenant_id,
                    )
                )
            ).one_or_none()
            if exec_row is not None and (
                bool(exec_row[0]) or str(exec_row[1]) == ExecutionState.CANCELLED.value
            ):
                return CommitResult(
                    committed=False,
                    conflict_report=None,
                    attempt_id=attempt.id,
                    node_id=attempt.node_id,
                    fencing_token=fencing_token,
                    new_versions={},
                    cancelled_siblings=0,
                    reason="execution_cancelled",
                )
        if current_state == ExecutionState.COMMITTED:
            # Idempotent duplicate commit delivery: return committed without re-applying writes.
            return CommitResult(
                committed=True,
                conflict_report=None,
                attempt_id=attempt.id,
                node_id=attempt.node_id,
                fencing_token=fencing_token,
                new_versions={},
                cancelled_siblings=0,
                reason="idempotent_already_committed",
            )
        if current_state == ExecutionState.CANCELLED and is_concurrent_spec_branch:
            # Sibling already won while this speculative attempt waited on the task lock.
            return CommitResult(
                committed=False,
                conflict_report=None,
                attempt_id=attempt.id,
                node_id=attempt.node_id,
                fencing_token=fencing_token,
                new_versions={},
                cancelled_siblings=0,
                reason="spec_group_already_won",
            )
        if current_state in {ExecutionState.RUNNING, ExecutionState.SPECULATIVE}:
            assert_transition(current_state, ExecutionState.VALIDATED)
            attempt.state = ExecutionState.VALIDATED.value
            current_state = ExecutionState.VALIDATED
        assert_transition(current_state, ExecutionState.COMMITTED)

        # Lock all touched OCC keys using transaction-scoped advisory locks in deterministic
        # sorted order BEFORE querying rows. This serializes concurrent insertions of
        # previously absent keys (phantom protection that SELECT ... FOR UPDATE alone lacks).
        touched_keys = sorted(set(expected_read_versions.keys()) | set(write_set.keys()))
        for key in touched_keys:
            await self._session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"{execution_id}:{key}"},
            )
        existing_kv = await self.load_current_versions(
            tenant_id=tenant_id,
            execution_id=execution_id,
            keys=set(touched_keys),
            for_update=True,
        )

        # Enforce at-most-one committed winner per mutually exclusive speculation group.
        if spec_group_id and branch_id:
            existing_winner = (
                await self._session.execute(
                    select(SpeculationBranch.branch_id).where(
                        SpeculationBranch.tenant_id == tenant_id,
                        SpeculationBranch.execution_id == execution_id,
                        SpeculationBranch.spec_group_id == spec_group_id,
                        SpeculationBranch.outcome == "committed",
                    )
                )
            ).scalar_one_or_none()
            if existing_winner is not None and existing_winner != branch_id:
                attempt.state = ExecutionState.CANCELLED.value
                attempt.finished_at = utc_now()
                return CommitResult(
                    committed=False,
                    conflict_report=None,
                    attempt_id=attempt.id,
                    node_id=attempt.node_id,
                    fencing_token=fencing_token,
                    new_versions={},
                    cancelled_siblings=0,
                    reason="spec_group_already_won",
                )
        current_versions = {k: row.version for k, row in existing_kv.items()}
        report = detect_conflicts(
            expected_read_versions=expected_read_versions,
            write_keys=sorted(write_set.keys()),
            current_versions=current_versions,
        )
        if report.has_conflict:
            attempt.state = ExecutionState.FAILED.value
            attempt.error_json = {
                "code": "OCC_CONFLICT",
                "conflicting_keys": list(report.conflicting_keys),
            }
            attempt.finished_at = utc_now()
            if spec_group_id and branch_id:
                await self._session.execute(
                    update(SpeculationBranch)
                    .where(
                        SpeculationBranch.tenant_id == tenant_id,
                        SpeculationBranch.execution_id == execution_id,
                        SpeculationBranch.spec_group_id == spec_group_id,
                        SpeculationBranch.branch_id == branch_id,
                    )
                    .values(
                        state=ExecutionState.FAILED.value,
                        outcome="conflict",
                        resolved_at=utc_now(),
                    )
                )
            await SqlExecutionEventRepository(self._session).append(
                ExecutionEventSchema(
                    event_type="commit.occ_conflict",
                    execution_id=execution_id,
                    tenant_id=tenant_id,
                    node_id=attempt.node_id,
                    attempt_id=attempt.id,
                    from_state=ExecutionState.VALIDATED,
                    to_state=ExecutionState.FAILED,
                    correlation_id=correlation_id,
                    timestamp=utc_now(),
                    payload={"conflicting_keys": list(report.conflicting_keys)},
                )
            )
            return CommitResult(
                committed=False,
                conflict_report=report,
                attempt_id=attempt.id,
                node_id=attempt.node_id,
                fencing_token=fencing_token,
                new_versions={},
                cancelled_siblings=0,
                reason="occ_conflict",
            )

        # Apply buffered writes and bump versions atomically.
        now = utc_now()
        new_versions: dict[str, int] = {}
        for key in sorted(write_set.keys()):
            val = dict(write_set[key])
            row = existing_kv.get(key)
            if row is None:
                row = StateKV(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    key=key,
                    value_json=val,
                    version=1,
                    updated_by_attempt_id=attempt.id,
                    updated_at=now,
                )
                self._session.add(row)
                new_versions[key] = 1
            else:
                row.value_json = val
                row.version += 1
                row.updated_by_attempt_id = attempt.id
                row.updated_at = now
                new_versions[key] = row.version

        # Commit attempt and logical task execution.
        attempt.state = ExecutionState.COMMITTED.value
        attempt.output_json = dict(output) if output is not None else attempt.output_json
        attempt.finished_at = now

        task.state = ExecutionState.COMMITTED.value
        task.current_fencing_token = fencing_token
        task.output_json = attempt.output_json
        task.version += 1

        # Winner selection + atomic cancellation of losing speculative siblings.
        cancelled_siblings = 0
        if spec_group_id and branch_id:
            await self._session.execute(
                update(SpeculationBranch)
                .where(
                    SpeculationBranch.tenant_id == tenant_id,
                    SpeculationBranch.execution_id == execution_id,
                    SpeculationBranch.spec_group_id == spec_group_id,
                    SpeculationBranch.branch_id == branch_id,
                )
                .values(
                    state=ExecutionState.COMMITTED.value,
                    outcome="committed",
                    resolved_at=now,
                )
            )
            sib_res = await self._session.execute(
                update(SpeculationBranch)
                .where(
                    SpeculationBranch.tenant_id == tenant_id,
                    SpeculationBranch.execution_id == execution_id,
                    SpeculationBranch.spec_group_id == spec_group_id,
                    SpeculationBranch.branch_id != branch_id,
                    SpeculationBranch.outcome == "active",
                )
                .values(
                    state=ExecutionState.CANCELLED.value,
                    outcome="pruned",
                    resolved_at=now,
                )
                .returning(SpeculationBranch.attempt_id)
            )
            loser_attempt_ids = [aid for aid in sib_res.scalars().all() if aid is not None]
            cancelled_siblings = len(loser_attempt_ids)
            if loser_attempt_ids:
                await self._session.execute(
                    update(TaskAttempt)
                    .where(
                        TaskAttempt.tenant_id == tenant_id,
                        TaskAttempt.id.in_(loser_attempt_ids),
                        TaskAttempt.state.in_(
                            [ExecutionState.READY.value, ExecutionState.SPECULATIVE.value]
                        ),
                    )
                    .values(state=ExecutionState.CANCELLED.value, finished_at=now)
                )

        # Register saga compensation record for reversible mutations.
        comp_id: str | None = None
        if side_effect_class in {
            SideEffectClass.LOCAL_DB_MUTATION,
            SideEffectClass.REVERSIBLE_EXTERNAL,
        }:
            existing_seqs = (
                await self._session.execute(
                    select(CompensationRecord.commit_seq)
                    .where(
                        CompensationRecord.tenant_id == tenant_id,
                        CompensationRecord.execution_id == execution_id,
                    )
                    .order_by(CompensationRecord.commit_seq.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            next_seq = (existing_seqs or 0) + 1
            comp = CompensationRecord(
                tenant_id=tenant_id,
                execution_id=execution_id,
                task_execution_id=task.id,
                attempt_id=attempt.id,
                node_id=attempt.node_id,
                commit_seq=next_seq,
                side_effect_class=side_effect_class.value,
                compensation_action=compensation_action or f"undo:{attempt.node_id}",
                idempotency_key=f"comp:{execution_id}:{attempt.id}",
                status="pending",
            )
            self._session.add(comp)
            await self._session.flush()
            comp_id = comp.id

        await SqlExecutionEventRepository(self._session).append(
            ExecutionEventSchema(
                event_type="commit.succeeded",
                execution_id=execution_id,
                tenant_id=tenant_id,
                node_id=attempt.node_id,
                attempt_id=attempt.id,
                from_state=ExecutionState.VALIDATED,
                to_state=ExecutionState.COMMITTED,
                correlation_id=correlation_id,
                timestamp=now,
                payload={
                    "fencing_token": fencing_token,
                    "new_versions": new_versions,
                    "cancelled_siblings": cancelled_siblings,
                    "spec_group_id": spec_group_id,
                    "branch_id": branch_id,
                },
            )
        )
        await SqlOutboxRepository(self._session).enqueue(
            tenant_id=tenant_id,
            aggregate_id=execution_id,
            topic="task.committed",
            payload={
                "execution_id": execution_id,
                "node_id": attempt.node_id,
                "attempt_id": attempt.id,
                "fencing_token": fencing_token,
            },
        )
        return CommitResult(
            committed=True,
            conflict_report=None,
            attempt_id=attempt.id,
            node_id=attempt.node_id,
            fencing_token=fencing_token,
            new_versions=new_versions,
            cancelled_siblings=cancelled_siblings,
            compensation_record_id=comp_id,
            reason="committed",
        )
