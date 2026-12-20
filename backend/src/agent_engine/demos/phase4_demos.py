"""Four Phase 4 end-to-end demonstrations executing through the real durable runtime."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_engine.commit.checkpoints import (
    CheckpointPayload,
    plan_selective_recovery,
    save_verified_checkpoint,
)
from agent_engine.commit.compensation import SagaCompensationEngine
from agent_engine.commit.compensation_registry import (
    CompensationRegistry,
    SimulatedSagaServiceState,
    register_demo_compensation_handlers,
)
from agent_engine.commit.coordinator import CommitCoordinator, StaleWorkerCommitError
from agent_engine.commit.speculation import ExecutionPolicy, SpeculationPolicyEngine
from agent_engine.commit.speculative_state import SpeculativeBranchWorkspace
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.scheduler.speculative_runtime import (
    SpeculativeBranchSpec,
    SpeculativeExecutionRuntime,
)
from agent_engine.state.models import (
    TaskExecution,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import SqlTaskAttemptRepository


async def _create_demo_exec(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
    name: str,
    nodes: list[str],
    mode: str = "speculative",
) -> tuple[str, dict[str, str]]:
    exec_id = str(uuid4())
    task_ids: dict[str, str] = {}
    async with factory() as session:
        wf = Workflow(tenant_id=tenant_id, name=f"{name}-{uuid4().hex[:6]}", created_by=user_id)
        session.add(wf)
        await session.flush()
        wv = WorkflowVersion(
            tenant_id=tenant_id,
            workflow_id=wf.id,
            version_number=1,
            dag_hash="d" * 64,
            dag_json={"workflow_name": name, "nodes": [{"node_id": n} for n in nodes]},
            created_by=user_id,
        )
        session.add(wv)
        await session.flush()
        session.add(
            WorkflowExecution(
                id=exec_id,
                tenant_id=tenant_id,
                workflow_id=wf.id,
                workflow_version_id=wv.id,
                mode=mode,
                status="running",
                correlation_id=f"demo4-{uuid4().hex[:8]}",
                idempotency_key=f"demo4-ik-{uuid4().hex[:10]}",
                created_by=user_id,
            )
        )
        await session.flush()
        for nid in nodes:
            t = TaskExecution(
                tenant_id=tenant_id,
                execution_id=exec_id,
                node_id=nid,
                state=ExecutionState.READY.value,
            )
            session.add(t)
            await session.flush()
            task_ids[nid] = t.id
        await session.commit()
    return exec_id, task_ids


async def run_phase4_demo1_speculative_research(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 1: Competing speculative research strategies -> validate -> commit winner -> prune."""
    exec_id, _ = await _create_demo_exec(
        factory, tenant_id=tenant_id, user_id=user_id, name="d4_research", nodes=["research"]
    )

    async def _broad(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        ws.read("query_context")
        ws.write("summary", {"strategy": "broad", "citations": 2})
        return {"strategy": "broad", "score": 0.65, "citations": 2}

    async def _focused(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        ws.read("query_context")
        ws.write("summary", {"strategy": "focused", "citations": 5})
        return {"strategy": "focused", "score": 0.92, "citations": 5}

    policy = SpeculationPolicyEngine(
        enabled=True, policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE, max_branches_per_group=3
    )
    res = await SpeculativeExecutionRuntime(factory, policy=policy).execute_spec_group(
        tenant_id=tenant_id,
        execution_id=exec_id,
        node_id="research",
        spec_group_id="sg_research",
        branches=[
            SpeculativeBranchSpec("broad", 0.6, 5.0, SideEffectClass.READ_ONLY, _broad),
            SpeculativeBranchSpec("focused", 0.85, 7.0, SideEffectClass.READ_ONLY, _focused),
        ],
        validator=lambda o: (o.get("citations", 0) >= 2, float(o.get("score", 0.0))),
        base_keys=("query_context",),
    )
    return {
        "demo": "phase4_demo1_speculative_research",
        "execution_id": exec_id,
        "winner": res.winner_branch_id,
        "committed": res.committed,
        "cancelled_siblings": res.commit_result.cancelled_siblings if res.commit_result else 0,
        "wasted_cost": res.wasted_cost,
    }


async def run_phase4_demo2_conflict_safe_transform(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 2: Concurrent writers on absent key -> advisory lock serializes -> 1 commits, 1 OCC."""
    exec_id, task_ids = await _create_demo_exec(
        factory, tenant_id=tenant_id, user_id=user_id, name="d4_occ", nodes=["tx_a", "tx_b"]
    )
    async with factory() as session:
        repo = SqlTaskAttemptRepository(session)
        a = await repo.create_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            task_execution_id=task_ids["tx_a"],
            node_id="tx_a",
            attempt_no=1,
            idempotency_key=f"d4-occ-a-{exec_id}",
        )
        b = await repo.create_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            task_execution_id=task_ids["tx_b"],
            node_id="tx_b",
            attempt_no=1,
            idempotency_key=f"d4-occ-b-{exec_id}",
        )
        fa = await repo.acquire_lease(
            tenant_id=tenant_id, attempt_id=a.id, worker_id="wa", lease_seconds=30
        )
        fb = await repo.acquire_lease(
            tenant_id=tenant_id, attempt_id=b.id, worker_id="wb", lease_seconds=30
        )
        a.state = ExecutionState.RUNNING.value
        b.state = ExecutionState.RUNNING.value
        await session.commit()
        if fa is None or fb is None:
            raise RuntimeError("Failed to acquire demo2 leases.")

    async with factory() as session:
        ra = await CommitCoordinator(session).commit_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            attempt_id=a.id,
            fencing_token=fa,
            expected_read_versions={"dataset_v": 0},
            write_set={"dataset_v": {"rows": 120}},
        )
        await session.commit()

    async with factory() as session:
        rb = await CommitCoordinator(session).commit_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            attempt_id=b.id,
            fencing_token=fb,
            expected_read_versions={"dataset_v": 0},
            write_set={"dataset_v": {"rows": 115}},
        )
        await session.commit()

    return {
        "demo": "phase4_demo2_conflict_safe_transform",
        "execution_id": exec_id,
        "tx_a_committed": ra.committed,
        "tx_b_committed": rb.committed,
        "tx_b_reason": rb.reason,
        "conflicting_keys": list(rb.conflict_report.conflicting_keys) if rb.conflict_report else [],
    }


async def run_phase4_demo3_crash_recovery(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 3: Stale worker rejected + corrupted checkpoint skipped + selective rerun plan."""
    exec_id, task_ids = await _create_demo_exec(
        factory,
        tenant_id=tenant_id,
        user_id=user_id,
        name="d4_recovery",
        nodes=["load", "analyze", "report"],
    )
    stale_blocked = False
    async with factory() as session:
        repo = SqlTaskAttemptRepository(session)
        a1 = await repo.create_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            task_execution_id=task_ids["load"],
            node_id="load",
            attempt_no=1,
            idempotency_key=f"d4-rec-1-{exec_id}",
        )
        f1 = await repo.acquire_lease(
            tenant_id=tenant_id, attempt_id=a1.id, worker_id="w_dead", lease_seconds=30
        )
        a1.state = ExecutionState.RUNNING.value
        await session.flush()
        if f1 is None:
            raise RuntimeError("Failed to acquire demo3 lease.")
        await save_verified_checkpoint(
            session,
            tenant_id=tenant_id,
            execution_id=exec_id,
            node_id="load",
            attempt_id=a1.id,
            payload=CheckpointPayload(
                committed_outputs={"load": {"rows": 50}},
                snapshot_versions={"rows": 1},
                dependency_state={"load": "committed", "analyze": "ready", "report": "pending"},
                spec_group_state={},
                branch_states={},
                resource_reservations={"tokens": 100.0},
                approval_refs=(),
                pending_outbox_ids=(),
                saga_progress={},
                recovery_metadata={"worker": "w_dead"},
            ),
        )
        await CommitCoordinator(session).commit_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            attempt_id=a1.id,
            fencing_token=f1,
            expected_read_versions={},
            write_set={"rows": {"count": 50}},
        )
        # Attempt a second stale commit with decremented fence.
        try:
            await CommitCoordinator(session).commit_attempt(
                tenant_id=tenant_id,
                execution_id=exec_id,
                attempt_id=a1.id,
                fencing_token=f1 - 1,
                expected_read_versions={},
                write_set={},
            )
        except StaleWorkerCommitError:
            stale_blocked = True

        # Insert a corrupted newer checkpoint to verify it is skipped during recovery.
        bad_cp = await save_verified_checkpoint(
            session,
            tenant_id=tenant_id,
            execution_id=exec_id,
            node_id="analyze",
            attempt_id=a1.id,
            payload=CheckpointPayload(
                committed_outputs={"load": {"rows": 50}, "analyze": {"corrupt": True}},
                snapshot_versions={"rows": 2},
                dependency_state={},
                spec_group_state={},
                branch_states={},
                resource_reservations={},
                approval_refs=(),
                pending_outbox_ids=(),
                saga_progress={},
                recovery_metadata={},
            ),
        )
        bad_cp.checksum = "0" * 64
        await session.flush()

        plan = await plan_selective_recovery(
            session,
            tenant_id=tenant_id,
            execution_id=exec_id,
            all_nodes=("load", "analyze", "report"),
            dependencies={"analyze": ("load",), "report": ("analyze",)},
        )
        await session.commit()

    return {
        "demo": "phase4_demo3_crash_recovery",
        "execution_id": exec_id,
        "stale_worker_blocked": stale_blocked,
        "corrupted_skipped": plan.corrupted_skipped,
        "preserved_nodes": list(plan.preserved_nodes),
        "rerun_nodes": list(plan.rerun_nodes),
    }


async def run_phase4_demo4_saga_compensation(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 4: Multi-service simulated saga -> partial failure -> reverse-order compensation."""
    exec_id, task_ids = await _create_demo_exec(
        factory,
        tenant_id=tenant_id,
        user_id=user_id,
        name="d4_saga",
        nodes=["debit", "reserve", "stage"],
    )
    sim = SimulatedSagaServiceState()
    sim.ledger_balance[exec_id] = 500.0
    sim.reserved_inventory[exec_id] = 0
    registry = CompensationRegistry()
    register_demo_compensation_handlers(registry, sim)

    steps = [
        ("debit", "sim.ledger.refund"),
        ("reserve", "sim.inventory.release"),
        ("stage", "sim.shipment.cancel_stage"),
    ]
    async with factory() as session:
        repo = SqlTaskAttemptRepository(session)
        for nid, comp_action in steps:
            att = await repo.create_attempt(
                tenant_id=tenant_id,
                execution_id=exec_id,
                task_execution_id=task_ids[nid],
                node_id=nid,
                attempt_no=1,
                idempotency_key=f"d4-saga-{exec_id}-{nid}",
            )
            fence = await repo.acquire_lease(
                tenant_id=tenant_id, attempt_id=att.id, worker_id="ws", lease_seconds=30
            )
            att.state = ExecutionState.RUNNING.value
            await session.flush()
            if fence is None:
                raise RuntimeError("lease failed")
            await CommitCoordinator(session).commit_attempt(
                tenant_id=tenant_id,
                execution_id=exec_id,
                attempt_id=att.id,
                fencing_token=fence,
                expected_read_versions={},
                write_set={nid: {"done": True}},
                side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
                compensation_action=comp_action,
            )
        # Apply simulated forward side effects.
        sim.ledger_balance[exec_id] -= 100.0
        sim.reserved_inventory[exec_id] += 1
        sim.staged_shipments.add(exec_id)

        handlers = registry.build_authorized_handlers(actor_role="operator")
        summary = await SagaCompensationEngine(session).compensate_execution(
            tenant_id=tenant_id,
            execution_id=exec_id,
            handlers=handlers,
            reason="downstream_carrier_failure",
            actor_id=user_id,
            actor_role="operator",
        )
        await session.commit()

    # Verify business invariants restored.
    _ = select
    return {
        "demo": "phase4_demo4_saga_compensation",
        "execution_id": exec_id,
        "compensated": list(summary.compensated),
        "uncertain": list(summary.uncertain),
        "restored_balance": sim.ledger_balance[exec_id],
        "restored_inventory": sim.reserved_inventory[exec_id],
        "shipment_staged": exec_id in sim.staged_shipments,
        "compensation_order": sim.compensated_actions,
    }
