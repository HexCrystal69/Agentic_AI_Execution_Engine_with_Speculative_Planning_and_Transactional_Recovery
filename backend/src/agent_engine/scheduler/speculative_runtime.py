"""Speculative branch execution runtime backed by isolated state, OCC & CommitCoordinator."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_engine.commit.coordinator import CommitCoordinator, CommitResult
from agent_engine.commit.occ import BranchCandidate, select_winner
from agent_engine.commit.speculation import SpeculationAdmissionRequest, SpeculationPolicyEngine
from agent_engine.commit.speculative_state import (
    BranchSnapshot,
    SpeculativeBranchWorkspace,
    SpeculativeStateStore,
)
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.state.models import SpeculationBranch, StateKV, TaskExecution
from agent_engine.state.repositories import SqlTaskAttemptRepository

BranchExecutor = Callable[[SpeculativeBranchWorkspace], Awaitable[dict[str, Any]]]
BranchValidator = Callable[[dict[str, Any]], tuple[bool, float]]


@dataclass(frozen=True)
class SpeculativeBranchSpec:
    """Definition of one competing speculative branch inside a speculation group."""

    branch_id: str
    confidence: float
    estimated_cost: float
    side_effect_class: SideEffectClass
    executor: BranchExecutor
    requires_gpu: bool = False


@dataclass(frozen=True)
class SpeculativeGroupResult:
    spec_group_id: str
    winner_branch_id: str | None
    committed: bool
    commit_result: CommitResult | None
    admitted_branches: tuple[str, ...]
    rejected_branches: tuple[tuple[str, str], ...]
    wasted_cost: float
    total_cost: float
    elapsed_ms: float


class SpeculativeExecutionRuntime:
    """Runs competing read-only/simulated branches in isolation and commits only the winner."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        policy: SpeculationPolicyEngine | None = None,
        state_store: SpeculativeStateStore | None = None,
        lease_seconds: int = 30,
        worker_id: str = "spec-coordinator",
    ) -> None:
        self._session_factory = session_factory
        self._policy = policy or SpeculationPolicyEngine(enabled=True, max_branches_per_group=3)
        self._state_store = state_store or SpeculativeStateStore()
        self._lease_seconds = lease_seconds
        self._worker_id = worker_id

    async def execute_spec_group(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        spec_group_id: str,
        branches: Sequence[SpeculativeBranchSpec],
        validator: BranchValidator,
        remaining_budget: float = 100.0,
        available_gpu_slots: int = 1,
        base_keys: Sequence[str] = (),
        correlation_id: str = "spec",
    ) -> SpeculativeGroupResult:
        t0 = time.perf_counter()
        admitted: list[SpeculativeBranchSpec] = []
        rejected: list[tuple[str, str]] = []

        # 1. Policy admission (INV-02, branch cap, confidence, cost, GPU slots).
        for spec in branches:
            decision = self._policy.evaluate(
                SpeculationAdmissionRequest(
                    spec_group_id=spec_group_id,
                    branch_id=spec.branch_id,
                    side_effect_class=spec.side_effect_class,
                    confidence=spec.confidence,
                    estimated_cost=spec.estimated_cost,
                    active_branches_in_group=len(admitted),
                    remaining_budget=remaining_budget - sum(b.estimated_cost for b in admitted),
                    requires_gpu=spec.requires_gpu,
                    available_gpu_slots=available_gpu_slots,
                )
            )
            if decision.allowed:
                admitted.append(spec)
            else:
                rejected.append((spec.branch_id, decision.reason))

        if not admitted:
            return SpeculativeGroupResult(
                spec_group_id=spec_group_id,
                winner_branch_id=None,
                committed=False,
                commit_result=None,
                admitted_branches=(),
                rejected_branches=tuple(rejected),
                wasted_cost=0.0,
                total_cost=0.0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 2. Load base OCC snapshot & register authoritative TaskAttempt + SpeculationBranch rows.
        base_values: dict[str, dict[str, Any]] = {}
        base_versions: dict[str, int] = {}
        attempt_map: dict[str, tuple[str, int]] = {}  # branch_id -> (attempt_id, fencing_token)

        async with self._session_factory() as session:
            if base_keys:
                kv_rows = (
                    (
                        await session.execute(
                            select(StateKV).where(
                                StateKV.tenant_id == tenant_id,
                                StateKV.execution_id == execution_id,
                                StateKV.key.in_(sorted(set(base_keys))),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in kv_rows:
                    base_values[row.key] = dict(row.value_json)
                    base_versions[row.key] = row.version

            task = (
                await session.execute(
                    select(TaskExecution).where(
                        TaskExecution.tenant_id == tenant_id,
                        TaskExecution.execution_id == execution_id,
                        TaskExecution.node_id == node_id,
                    )
                )
            ).scalar_one()

            attempt_repo = SqlTaskAttemptRepository(session)
            for idx, spec in enumerate(admitted, start=1):
                attempt = await attempt_repo.create_attempt(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    task_execution_id=task.id,
                    node_id=node_id,
                    attempt_no=task.attempt_count + idx,
                    is_speculative=True,
                    idempotency_key=f"spec:{execution_id}:{spec_group_id}:{spec.branch_id}",
                    spec_group_id=spec_group_id,
                    branch_id=spec.branch_id,
                )
                fence = await attempt_repo.acquire_lease(
                    tenant_id=tenant_id,
                    attempt_id=attempt.id,
                    worker_id=f"{self._worker_id}:{spec.branch_id}",
                    lease_seconds=self._lease_seconds,
                )
                if fence is None:
                    raise RuntimeError(
                        f"Failed to acquire lease for speculative attempt {attempt.id}."
                    )
                attempt.state = ExecutionState.SPECULATIVE.value
                branch_row = SpeculationBranch(
                    tenant_id=tenant_id,
                    execution_id=execution_id,
                    spec_group_id=spec_group_id,
                    branch_id=spec.branch_id,
                    node_id=node_id,
                    attempt_id=attempt.id,
                    confidence=spec.confidence,
                    estimated_cost=spec.estimated_cost,
                    actual_cost=spec.estimated_cost,
                    state=ExecutionState.SPECULATIVE.value,
                    outcome="active",
                )
                session.add(branch_row)
                attempt_map[spec.branch_id] = (attempt.id, fence)
            task.attempt_count += len(admitted)
            await session.commit()

        # 3. Execute all admitted branches concurrently inside isolated spec/<branch_id> workspaces.
        async def _run_branch(
            spec: SpeculativeBranchSpec,
        ) -> tuple[SpeculativeBranchSpec, bool, float, float, dict[str, Any], BranchSnapshot]:
            ws = self._state_store.create(
                execution_id=execution_id,
                branch_id=spec.branch_id,
                base_values=base_values,
                base_versions=base_versions,
            )
            b_start = time.perf_counter()
            try:
                output = await spec.executor(ws)
                valid, score = validator(output)
            except Exception:
                output = {}
                valid, score = False, 0.0
            latency = (time.perf_counter() - b_start) * 1000.0
            return spec, valid, score, latency, output, ws.snapshot()

        results = await asyncio.gather(*(_run_branch(s) for s in admitted))
        total_cost = sum(s.estimated_cost for s in admitted)

        candidates: list[BranchCandidate] = []
        result_by_branch: dict[
            str, tuple[dict[str, Any], BranchSnapshot, SpeculativeBranchSpec]
        ] = {}
        for spec, valid, score, latency, output, snap in results:
            result_by_branch[spec.branch_id] = (output, snap, spec)
            if valid:
                aid, _ = attempt_map[spec.branch_id]
                candidates.append(
                    BranchCandidate(
                        branch_id=spec.branch_id,
                        attempt_id=aid,
                        score=score,
                        estimated_cost=spec.estimated_cost,
                        latency_ms=latency,
                    )
                )

        winner = select_winner(candidates)
        commit_result: CommitResult | None = None
        committed = False
        wasted_cost = total_cost

        try:
            async with self._session_factory() as session:
                coord = CommitCoordinator(session)
                if winner is not None:
                    win_output, win_snap, win_spec = result_by_branch[winner.branch_id]
                    win_attempt_id, win_fence = attempt_map[winner.branch_id]
                    commit_result = await coord.commit_attempt(
                        tenant_id=tenant_id,
                        execution_id=execution_id,
                        attempt_id=win_attempt_id,
                        fencing_token=win_fence,
                        expected_read_versions=win_snap.read_versions,
                        write_set=win_snap.write_set,
                        output=win_output,
                        side_effect_class=win_spec.side_effect_class,
                        spec_group_id=spec_group_id,
                        branch_id=winner.branch_id,
                        correlation_id=correlation_id,
                    )
                    committed = commit_result.committed
                    if committed:
                        wasted_cost = total_cost - win_spec.estimated_cost
                await session.commit()
        finally:
            # Always discard isolated branch workspaces after commit/abort.
            for spec in admitted:
                self._state_store.discard(execution_id=execution_id, branch_id=spec.branch_id)

        return SpeculativeGroupResult(
            spec_group_id=spec_group_id,
            winner_branch_id=winner.branch_id if winner else None,
            committed=committed,
            commit_result=commit_result,
            admitted_branches=tuple(s.branch_id for s in admitted),
            rejected_branches=tuple(rejected),
            wasted_cost=wasted_cost,
            total_cost=total_cost,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
