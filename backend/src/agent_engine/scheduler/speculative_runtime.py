"""Speculative branch execution runtime backed by isolated state, OCC & CommitCoordinator.

Supports two explicit winner contracts:
- ``ranked_best`` (default, ``early_commit=False``): waits for all admitted branches and
  deterministically selects the highest-scoring valid candidate via ``select_winner``.
- ``first_eligible`` (opt-in, ``early_commit=True``): incrementally observes completions
  with a bounded ``asyncio.wait(..., return_when=FIRST_COMPLETED)`` loop, validates each
  candidate deterministically (stable ``branch_id`` order on simultaneous completion),
  commits the first eligible validated winner atomically in PostgreSQL while slow siblings
  are still running, then cancels and drains remaining local tasks collecting all errors.
"""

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
    time_to_commit_ms: float | None = None
    cleanup_ms: float = 0.0
    winner_contract: str = "ranked_best"
    timed_out: bool = False
    cancelled: bool = False
    cancelled_local_tasks: int = 0
    rejected_candidates: tuple[tuple[str, str], ...] = ()
    branch_errors: tuple[tuple[str, str], ...] = ()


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
        early_commit: bool = False,
        deadline_seconds: float | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._policy = policy or SpeculationPolicyEngine(enabled=True, max_branches_per_group=3)
        self._state_store = state_store or SpeculativeStateStore()
        self._lease_seconds = lease_seconds
        self._worker_id = worker_id
        self._early_commit = early_commit
        self._deadline_seconds = deadline_seconds

    async def _drain_tasks(
        self,
        pending: set[
            asyncio.Task[
                tuple[
                    SpeculativeBranchSpec,
                    bool,
                    float,
                    float,
                    dict[str, Any],
                    BranchSnapshot,
                    str | None,
                ]
            ]
        ],
        task_to_branch: dict[asyncio.Task[Any], str],
        errors_out: list[tuple[str, str]],
    ) -> int:
        if not pending:
            return 0
        for task in pending:
            task.cancel()
        outcomes = await asyncio.gather(*pending, return_exceptions=True)
        for task, outcome in zip(pending, outcomes, strict=True):
            if isinstance(outcome, BaseException) and not isinstance(
                outcome, asyncio.CancelledError
            ):
                errors_out.append((task_to_branch.get(task, "unknown"), type(outcome).__name__))
        return len(pending)

    async def _commit_candidate(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        spec_group_id: str,
        spec: SpeculativeBranchSpec,
        attempt_id: str,
        fence: int,
        output: dict[str, Any],
        snap: BranchSnapshot,
        correlation_id: str,
    ) -> CommitResult:
        async with self._session_factory() as session:
            coord = CommitCoordinator(session)
            result = await coord.commit_attempt(
                tenant_id=tenant_id,
                execution_id=execution_id,
                attempt_id=attempt_id,
                fencing_token=fence,
                expected_read_versions=snap.read_versions,
                write_set=snap.write_set,
                output=output,
                side_effect_class=spec.side_effect_class,
                spec_group_id=spec_group_id,
                branch_id=spec.branch_id,
                correlation_id=correlation_id,
            )
            await session.commit()
            return result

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
        early_commit: bool | None = None,
        deadline_seconds: float | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> SpeculativeGroupResult:
        t0 = time.perf_counter()
        use_early = self._early_commit if early_commit is None else early_commit
        contract = "first_eligible" if use_early else "ranked_best"
        eff_deadline = self._deadline_seconds if deadline_seconds is None else deadline_seconds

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
                winner_contract=contract,
            )

        # 2. Load base OCC snapshot & register authoritative TaskAttempt + SpeculationBranch rows.
        base_values: dict[str, dict[str, Any]] = {}
        base_versions: dict[str, int] = {}
        attempt_map: dict[str, tuple[str, int]] = {}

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
                session.add(
                    SpeculationBranch(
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
                )
                attempt_map[spec.branch_id] = (attempt.id, fence)
            task.attempt_count += len(admitted)
            await session.commit()

        # 3. Execute admitted branches inside isolated spec/<branch_id> workspaces.
        async def _run_branch(
            spec: SpeculativeBranchSpec,
        ) -> tuple[
            SpeculativeBranchSpec, bool, float, float, dict[str, Any], BranchSnapshot, str | None
        ]:
            ws = self._state_store.create(
                execution_id=execution_id,
                branch_id=spec.branch_id,
                base_values=base_values,
                base_versions=base_versions,
            )
            b_start = time.perf_counter()
            err_kind: str | None = None
            try:
                output = await spec.executor(ws)
                valid, score = validator(output)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                output = {}
                valid, score = False, 0.0
                err_kind = type(exc).__name__
            latency = (time.perf_counter() - b_start) * 1000.0
            return spec, valid, score, latency, output, ws.snapshot(), err_kind

        total_cost = sum(s.estimated_cost for s in admitted)
        rejected_candidates: list[tuple[str, str]] = []
        branch_errors: list[tuple[str, str]] = []
        time_to_commit_ms: float | None = None
        cleanup_ms = 0.0
        cancelled_local_tasks = 0
        timed_out = False
        was_cancelled = False
        commit_result: CommitResult | None = None
        committed = False
        winner_branch_id: str | None = None
        wasted_cost = total_cost

        try:
            if not use_early:
                # Default ranked-best contract: wait for all branches, pick highest score.
                results = await asyncio.gather(*(_run_branch(s) for s in admitted))
                candidates: list[BranchCandidate] = []
                by_branch: dict[
                    str, tuple[dict[str, Any], BranchSnapshot, SpeculativeBranchSpec]
                ] = {}
                for spec, valid, score, latency, output, snap, err_kind in results:
                    by_branch[spec.branch_id] = (output, snap, spec)
                    if err_kind is not None:
                        branch_errors.append((spec.branch_id, err_kind))
                        rejected_candidates.append((spec.branch_id, f"exception:{err_kind}"))
                    elif not valid:
                        rejected_candidates.append((spec.branch_id, "invalid_output"))
                    else:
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
                if winner is not None:
                    win_out, win_snap, win_spec = by_branch[winner.branch_id]
                    win_aid, win_fence = attempt_map[winner.branch_id]
                    commit_result = await self._commit_candidate(
                        tenant_id=tenant_id,
                        execution_id=execution_id,
                        spec_group_id=spec_group_id,
                        spec=win_spec,
                        attempt_id=win_aid,
                        fence=win_fence,
                        output=win_out,
                        snap=win_snap,
                        correlation_id=correlation_id,
                    )
                    committed = commit_result.committed
                    if committed:
                        time_to_commit_ms = (time.perf_counter() - t0) * 1000.0
                        winner_branch_id = winner.branch_id
                        wasted_cost = total_cost - win_spec.estimated_cost
            else:
                # Opt-in safe FIRST_COMPLETED loop: commit first eligible valid winner atomically,
                # then cancel and drain remaining local tasks.
                deadline = (time.monotonic() + eff_deadline) if eff_deadline is not None else None
                task_to_branch: dict[asyncio.Task[Any], str] = {}
                pending: set[
                    asyncio.Task[
                        tuple[
                            SpeculativeBranchSpec,
                            bool,
                            float,
                            float,
                            dict[str, Any],
                            BranchSnapshot,
                            str | None,
                        ]
                    ]
                ] = set()
                for spec in admitted:
                    tk = asyncio.create_task(_run_branch(spec), name=f"spec:{spec.branch_id}")
                    task_to_branch[tk] = spec.branch_id
                    pending.add(tk)

                while pending:
                    if cancel_event is not None and cancel_event.is_set():
                        was_cancelled = True
                        tc0 = time.perf_counter()
                        cancelled_local_tasks += await self._drain_tasks(
                            pending, task_to_branch, branch_errors
                        )
                        cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                        pending.clear()
                        break

                    timeout: float | None = None
                    if deadline is not None:
                        timeout = deadline - time.monotonic()
                        if timeout <= 0:
                            timed_out = True
                            tc0 = time.perf_counter()
                            cancelled_local_tasks += await self._drain_tasks(
                                pending, task_to_branch, branch_errors
                            )
                            cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                            pending.clear()
                            break

                    done, pending = await asyncio.wait(
                        pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                    )
                    if not done:
                        timed_out = True
                        tc0 = time.perf_counter()
                        cancelled_local_tasks += await self._drain_tasks(
                            pending, task_to_branch, branch_errors
                        )
                        cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                        pending.clear()
                        break

                    # Stable deterministic ordering for simultaneous completions.
                    for tk in sorted(done, key=lambda t: task_to_branch.get(t, "")):
                        bid = task_to_branch.get(tk, "unknown")
                        if tk.cancelled():
                            rejected_candidates.append((bid, "cancelled"))
                            continue
                        exc = tk.exception()
                        if exc is not None:
                            branch_errors.append((bid, type(exc).__name__))
                            rejected_candidates.append((bid, f"exception:{type(exc).__name__}"))
                            continue
                        spec, valid, _score, _lat, output, snap, err_kind = tk.result()
                        if err_kind is not None:
                            branch_errors.append((spec.branch_id, err_kind))
                            rejected_candidates.append((spec.branch_id, f"exception:{err_kind}"))
                            continue
                        if not valid:
                            rejected_candidates.append((spec.branch_id, "invalid_output"))
                            continue
                        if cancel_event is not None and cancel_event.is_set():
                            was_cancelled = True
                            break

                        aid, fence = attempt_map[spec.branch_id]
                        res = await self._commit_candidate(
                            tenant_id=tenant_id,
                            execution_id=execution_id,
                            spec_group_id=spec_group_id,
                            spec=spec,
                            attempt_id=aid,
                            fence=fence,
                            output=output,
                            snap=snap,
                            correlation_id=correlation_id,
                        )
                        commit_result = res
                        if res.committed:
                            committed = True
                            winner_branch_id = spec.branch_id
                            time_to_commit_ms = (time.perf_counter() - t0) * 1000.0
                            wasted_cost = total_cost - spec.estimated_cost
                            tc0 = time.perf_counter()
                            cancelled_local_tasks += await self._drain_tasks(
                                pending, task_to_branch, branch_errors
                            )
                            cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                            pending.clear()
                            break
                        if res.reason in {"spec_group_already_won", "execution_cancelled"}:
                            was_cancelled = res.reason == "execution_cancelled"
                            tc0 = time.perf_counter()
                            cancelled_local_tasks += await self._drain_tasks(
                                pending, task_to_branch, branch_errors
                            )
                            cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                            pending.clear()
                            break
                        # Recoverable commit rejection (e.g. occ_conflict): continue with siblings.
                        rejected_candidates.append((spec.branch_id, res.reason or "rejected"))

                    if (
                        committed
                        or was_cancelled
                        or (
                            commit_result is not None
                            and commit_result.reason == "spec_group_already_won"
                        )
                    ):
                        break
                    if cancel_event is not None and cancel_event.is_set() and pending:
                        was_cancelled = True
                        tc0 = time.perf_counter()
                        cancelled_local_tasks += await self._drain_tasks(
                            pending, task_to_branch, branch_errors
                        )
                        cleanup_ms = (time.perf_counter() - tc0) * 1000.0
                        pending.clear()
                        break
        finally:
            for spec in admitted:
                self._state_store.discard(execution_id=execution_id, branch_id=spec.branch_id)

        return SpeculativeGroupResult(
            spec_group_id=spec_group_id,
            winner_branch_id=winner_branch_id,
            committed=committed,
            commit_result=commit_result,
            admitted_branches=tuple(s.branch_id for s in admitted),
            rejected_branches=tuple(rejected),
            wasted_cost=wasted_cost,
            total_cost=total_cost,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            time_to_commit_ms=time_to_commit_ms,
            cleanup_ms=cleanup_ms,
            winner_contract=contract,
            timed_out=timed_out,
            cancelled=was_cancelled,
            cancelled_local_tasks=cancelled_local_tasks,
            rejected_candidates=tuple(rejected_candidates),
            branch_errors=tuple(branch_errors),
        )
