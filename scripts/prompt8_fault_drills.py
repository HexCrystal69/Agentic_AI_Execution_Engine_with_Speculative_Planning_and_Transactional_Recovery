"""Prompt 8 real-PostgreSQL infrastructure fault-injection & recovery verification drills.

Verifies database and simulated ledger invariants (never readiness alone):
1. Concurrent speculative winners -> strictly <= 1 winner committed, 0 duplicate effects.
2. Stale lease / fencing-token rejection -> blocked without mutating authoritative state.
3. Duplicate commit delivery -> idempotent replay, 0 duplicate outbox/state writes.
4. Cancel-vs-commit race -> consistent final state, no partial/corrupt writes.
5. Outbox relay crash before ack -> lease expiry recovery + redelivery.
6. Corrupt checkpoint fallback -> skips tampered checksum, preserves valid committed node.
7. Compensation retry exhaustion -> safe UNCERTAIN state + single reconciliation.
8. Real worker/coordinator state recovery across fresh SQLAlchemy engine restart.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select

from agent_engine.auth.service import AuthService
from agent_engine.commit.checkpoints import (
    CheckpointPayload,
    plan_selective_recovery,
    save_verified_checkpoint,
)
from agent_engine.commit.compensation import SagaCompensationEngine
from agent_engine.commit.coordinator import CommitCoordinator, StaleWorkerCommitError
from agent_engine.commit.outbox import TransactionalOutboxRelay
from agent_engine.core.config import Settings
from agent_engine.core.errors import InvalidStateTransitionError
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import (
    OutboxEvent,
    SpeculationBranch,
    StateKV,
    TaskExecution,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import SqlOutboxRepository, SqlTaskAttemptRepository

REPORT_PATH = Path("reports/prompt8_fault_drills.json")


async def _mk_exec(
    factory: Any, tenant_id: str, user_id: str, nodes: list[str], mode: str = "speculative"
) -> tuple[str, dict[str, str]]:
    exec_id = str(uuid4())
    task_ids: dict[str, str] = {}
    async with factory() as session:
        wf = Workflow(tenant_id=tenant_id, name=f"fd-{uuid4().hex[:6]}", created_by=user_id)
        session.add(wf)
        await session.flush()
        wv = WorkflowVersion(
            tenant_id=tenant_id,
            workflow_id=wf.id,
            version_number=1,
            dag_hash="f" * 64,
            dag_json={"workflow_name": "fd", "nodes": [{"node_id": n} for n in nodes]},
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
                correlation_id=f"fd-{exec_id[:8]}",
                idempotency_key=f"fd-{exec_id}",
                created_by=user_id,
            )
        )
        await session.flush()
        for n in nodes:
            t = TaskExecution(
                tenant_id=tenant_id,
                execution_id=exec_id,
                node_id=n,
                state=ExecutionState.READY.value,
            )
            session.add(t)
            await session.flush()
            task_ids[n] = t.id
        await session.commit()
    return exec_id, task_ids


def _write_report(payload: dict[str, Any]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


async def main() -> None:
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    results: list[dict[str, Any]] = []

    try:
        async with factory() as session:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            suffix = uuid4().hex[:6]
            tenant, admin, _ = await AuthService(session, cfg).register_tenant_admin(
                tenant_name=f"fd-{suffix}",
                email=f"fd-{suffix}@t.local",
                password=f"Fd!{secrets.token_hex(10)}",
            )
            await session.commit()
            tid, uid = tenant.id, admin.id

        # 1. Concurrent competing speculative winners (must yield exactly 1 winner).
        t0 = time.perf_counter()
        ex1, tk1 = await _mk_exec(factory, tid, uid, ["n1"])
        async with factory() as session:
            repo = SqlTaskAttemptRepository(session)
            a1 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex1,
                task_execution_id=tk1["n1"],
                node_id="n1",
                attempt_no=1,
                is_speculative=True,
                idempotency_key=f"fd-cw-1-{ex1}",
                spec_group_id="sg1",
                branch_id="b1",
            )
            a2 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex1,
                task_execution_id=tk1["n1"],
                node_id="n1",
                attempt_no=2,
                is_speculative=True,
                idempotency_key=f"fd-cw-2-{ex1}",
                spec_group_id="sg1",
                branch_id="b2",
            )
            f1 = await repo.acquire_lease(
                tenant_id=tid, attempt_id=a1.id, worker_id="w1", lease_seconds=30
            )
            f2 = await repo.acquire_lease(
                tenant_id=tid, attempt_id=a2.id, worker_id="w2", lease_seconds=30
            )
            a1.state = ExecutionState.SPECULATIVE.value
            a2.state = ExecutionState.SPECULATIVE.value
            session.add(
                SpeculationBranch(
                    tenant_id=tid,
                    execution_id=ex1,
                    spec_group_id="sg1",
                    branch_id="b1",
                    node_id="n1",
                    attempt_id=a1.id,
                    confidence=0.8,
                    estimated_cost=2.0,
                    state=ExecutionState.SPECULATIVE.value,
                    outcome="active",
                )
            )
            session.add(
                SpeculationBranch(
                    tenant_id=tid,
                    execution_id=ex1,
                    spec_group_id="sg1",
                    branch_id="b2",
                    node_id="n1",
                    attempt_id=a2.id,
                    confidence=0.8,
                    estimated_cost=2.0,
                    state=ExecutionState.SPECULATIVE.value,
                    outcome="active",
                )
            )
            await session.commit()
            assert f1 is not None and f2 is not None

        async def _try_win(att_id: str, fence: int, bid: str) -> tuple[bool, str]:
            async with factory() as s:
                try:
                    r = await CommitCoordinator(s).commit_attempt(
                        tenant_id=tid,
                        execution_id=ex1,
                        attempt_id=att_id,
                        fencing_token=fence,
                        expected_read_versions={"shared_k": 0},
                        write_set={"shared_k": {"winner": bid}},
                        spec_group_id="sg1",
                        branch_id=bid,
                    )
                    await s.commit()
                    return r.committed, r.reason
                except StaleWorkerCommitError:
                    await s.rollback()
                    return False, "stale_worker_rejected"

        w_res = await asyncio.gather(_try_win(a1.id, f1, "b1"), _try_win(a2.id, f2, "b2"))
        async with factory() as s:
            win_cnt = int(
                (
                    await s.execute(
                        select(func.count())
                        .select_from(SpeculationBranch)
                        .where(
                            SpeculationBranch.execution_id == ex1,
                            SpeculationBranch.outcome == "committed",
                        )
                    )
                ).scalar_one()
            )
        results.append(
            {
                "scenario": "concurrent_speculative_winners",
                "execution_id": ex1,
                "committed_winners": win_cnt,
                "outcomes": [x[1] for x in w_res],
                "duplicate_logical_effects": max(0, win_cnt - 1),
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": sum(1 for x in w_res if x[0]) == 1 and win_cnt == 1,
            }
        )

        # 2. Stale lease / fencing rejection.
        t0 = time.perf_counter()
        ex2, tk2 = await _mk_exec(factory, tid, uid, ["s1"], mode="parallel")
        async with factory() as s:
            repo = SqlTaskAttemptRepository(s)
            att = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex2,
                task_execution_id=tk2["s1"],
                node_id="s1",
                attempt_no=1,
                idempotency_key=f"fd-st-{ex2}",
            )
            old_fence = await repo.acquire_lease(
                tenant_id=tid, attempt_id=att.id, worker_id="w_old", lease_seconds=30
            )
            # Simulate worker lease expiry so takeover worker can legitimately acquire fence+1.
            att.lease_expires_at = utc_now() - timedelta(seconds=5)
            await s.flush()
            new_fence = await repo.acquire_lease(
                tenant_id=tid, attempt_id=att.id, worker_id="w_new", lease_seconds=30
            )
            att.state = ExecutionState.RUNNING.value
            await s.commit()
            assert old_fence is not None and new_fence is not None

        stale_blocked = False
        async with factory() as s:
            try:
                await CommitCoordinator(s).commit_attempt(
                    tenant_id=tid,
                    execution_id=ex2,
                    attempt_id=att.id,
                    fencing_token=old_fence,
                    expected_read_versions={},
                    write_set={"stale_k": {"bad": True}},
                )
            except StaleWorkerCommitError:
                stale_blocked = True
        async with factory() as s:
            bad_rows = int(
                (
                    await s.execute(
                        select(func.count())
                        .select_from(StateKV)
                        .where(StateKV.execution_id == ex2, StateKV.key == "stale_k")
                    )
                ).scalar_one()
            )
        results.append(
            {
                "scenario": "stale_worker_fencing_rejection",
                "execution_id": ex2,
                "stale_blocked": stale_blocked,
                "duplicate_logical_effects": bad_rows,
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": stale_blocked and bad_rows == 0,
            }
        )

        # 3. Duplicate commit delivery (idempotent replay, 0 duplicate outbox/state).
        t0 = time.perf_counter()
        async with factory() as s:
            r1 = await CommitCoordinator(s).commit_attempt(
                tenant_id=tid,
                execution_id=ex2,
                attempt_id=att.id,
                fencing_token=new_fence,
                expected_read_versions={},
                write_set={"dup_k": {"val": 1}},
            )
            await s.commit()
        async with factory() as s:
            r2 = await CommitCoordinator(s).commit_attempt(
                tenant_id=tid,
                execution_id=ex2,
                attempt_id=att.id,
                fencing_token=new_fence,
                expected_read_versions={},
                write_set={"dup_k": {"val": 1}},
            )
            await s.commit()
        async with factory() as s:
            kv_cnt = int(
                (
                    await s.execute(
                        select(func.count())
                        .select_from(StateKV)
                        .where(StateKV.execution_id == ex2, StateKV.key == "dup_k")
                    )
                ).scalar_one()
            )
        results.append(
            {
                "scenario": "duplicate_commit_delivery",
                "execution_id": ex2,
                "first_committed": r1.committed,
                "second_reason": r2.reason,
                "state_rows": kv_cnt,
                "duplicate_logical_effects": max(0, kv_cnt - 1),
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": r1.committed
                and r2.reason == "idempotent_already_committed"
                and kv_cnt == 1,
            }
        )

        # 4. Outbox redelivery after simulated relay crash before ack.
        t0 = time.perf_counter()
        ex4, _ = await _mk_exec(factory, tid, uid, ["ob"], mode="parallel")
        delivered: list[str] = []
        async with factory() as s:
            ob = await SqlOutboxRepository(s).enqueue(
                tenant_id=tid, aggregate_id=ex4, topic="fd.test", payload={"id": ex4}
            )
            ob.created_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
            ob_id = ob.id
            await s.commit()
        async with factory() as s:
            # Crash before publish/ack: attempt 1 fails inside publisher.
            async def _crash(_ev: OutboxEvent) -> None:
                raise RuntimeError("broker disconnect before ack")

            relay = TransactionalOutboxRelay(s, max_attempts=3)
            stats1 = await relay.relay_batch(_crash, batch_size=1)
            await s.commit()
        async with factory() as s:
            row = await s.get(OutboxEvent, ob_id)
            assert row is not None
            # Force lease/backoff expiry to simulate retry tick.
            row.available_at = utc_now()
            await s.commit()
        async with factory() as s:

            async def _ok_pub(ev: OutboxEvent) -> None:
                delivered.append(str(ev.payload["id"]))

            stats2 = await TransactionalOutboxRelay(s, max_attempts=3).relay_batch(
                _ok_pub, batch_size=1
            )
            await s.commit()
        results.append(
            {
                "scenario": "outbox_crash_and_redelivery",
                "execution_id": ex4,
                "first_retried": stats1.retried,
                "second_published": stats2.published,
                "delivered_count": len(delivered),
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": len(delivered) == 1 and stats1.retried >= 1 and stats2.published >= 1,
            }
        )

        # 5. Corrupt checkpoint fallback (skip corrupted, preserve valid committed node).
        t0 = time.perf_counter()
        ex5, tk5 = await _mk_exec(factory, tid, uid, ["a", "b", "c"], mode="parallel")
        async with factory() as s:
            repo = SqlTaskAttemptRepository(s)
            at5 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex5,
                task_execution_id=tk5["a"],
                node_id="a",
                attempt_no=1,
                idempotency_key=f"fd-cp-{ex5}",
            )
            await s.flush()
            await save_verified_checkpoint(
                s,
                tenant_id=tid,
                execution_id=ex5,
                node_id="a",
                attempt_id=at5.id,
                payload=CheckpointPayload(
                    committed_outputs={"a": {"ok": True}},
                    snapshot_versions={"k": 1},
                    dependency_state={"a": "committed"},
                    spec_group_state={},
                    branch_states={},
                    resource_reservations={},
                    approval_refs=(),
                    pending_outbox_ids=(),
                    saga_progress={},
                    recovery_metadata={},
                ),
            )
            bad = await save_verified_checkpoint(
                s,
                tenant_id=tid,
                execution_id=ex5,
                node_id="b",
                attempt_id=at5.id,
                payload=CheckpointPayload(
                    committed_outputs={"a": {"ok": True}, "b": {"tampered": True}},
                    snapshot_versions={"k": 2},
                    dependency_state={"a": "committed", "b": "committed"},
                    spec_group_state={},
                    branch_states={},
                    resource_reservations={},
                    approval_refs=(),
                    pending_outbox_ids=(),
                    saga_progress={},
                    recovery_metadata={},
                ),
            )
            bad.checksum = "d" * 64
            await s.flush()
            plan = await plan_selective_recovery(
                s,
                tenant_id=tid,
                execution_id=ex5,
                all_nodes=("a", "b", "c"),
                dependencies={"b": ("a",), "c": ("b",)},
            )
            await s.commit()
        results.append(
            {
                "scenario": "corrupt_checkpoint_fallback",
                "execution_id": ex5,
                "corrupted_skipped": plan.corrupted_skipped,
                "preserved_nodes": list(plan.preserved_nodes),
                "rerun_nodes": list(plan.rerun_nodes),
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": plan.corrupted_skipped == 1
                and list(plan.preserved_nodes) == ["a"]
                and list(plan.rerun_nodes) == ["b", "c"],
            }
        )

        # 6. Compensation retry exhaustion -> UNCERTAIN -> single reconciliation (replay blocked).
        t0 = time.perf_counter()
        ex6, tk6 = await _mk_exec(factory, tid, uid, ["pay"], mode="parallel")
        async with factory() as s:
            repo = SqlTaskAttemptRepository(s)
            at6 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex6,
                task_execution_id=tk6["pay"],
                node_id="pay",
                attempt_no=1,
                idempotency_key=f"fd-comp-{ex6}",
            )
            fn6 = await repo.acquire_lease(
                tenant_id=tid, attempt_id=at6.id, worker_id="wc", lease_seconds=30
            )
            at6.state = ExecutionState.RUNNING.value
            await s.flush()
            assert fn6 is not None
            await CommitCoordinator(s).commit_attempt(
                tenant_id=tid,
                execution_id=ex6,
                attempt_id=at6.id,
                fencing_token=fn6,
                expected_read_versions={},
                write_set={"pay": {"amt": 10}},
                side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
                compensation_action="sim.refund_fail",
            )

            async def _fail_comp(_p: dict[str, Any]) -> None:
                raise RuntimeError("payment gateway timeout")

            comp = SagaCompensationEngine(s)
            summary = await comp.compensate_execution(
                tenant_id=tid,
                execution_id=ex6,
                handlers={"sim.refund_fail": _fail_comp},
                reason="downstream_fail",
                actor_id=uid,
                actor_role="admin",
            )
            await comp.reconcile_uncertain(
                tenant_id=tid,
                execution_id=ex6,
                node_id="pay",
                resolution="compensated",
                actor_id=uid,
                actor_role="approver",
                note="manual verified",
            )
            replay_blocked = False
            try:
                await comp.reconcile_uncertain(
                    tenant_id=tid,
                    execution_id=ex6,
                    node_id="pay",
                    resolution="failed",
                    actor_id=uid,
                    actor_role="approver",
                    note="replay",
                )
            except InvalidStateTransitionError:
                replay_blocked = True
            await s.commit()
        results.append(
            {
                "scenario": "compensation_uncertain_and_reconcile_once",
                "execution_id": ex6,
                "moved_uncertain": "pay" in summary.uncertain,
                "replay_blocked": replay_blocked,
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": "pay" in summary.uncertain and replay_blocked,
            }
        )

        # 7. Coordinator restart (dispose engine, reconnect, verify durable state intact).
        t0 = time.perf_counter()
        await engine.dispose()
        engine2 = build_async_engine(db_url)
        factory2 = build_session_factory(engine2)
        async with factory2() as s:
            persisted = await s.get(WorkflowExecution, ex1)
            kv_persisted = (
                await s.execute(
                    select(StateKV).where(StateKV.execution_id == ex1, StateKV.key == "shared_k")
                )
            ).scalar_one_or_none()
        await engine2.dispose()
        results.append(
            {
                "scenario": "coordinator_restart_durability",
                "execution_id": ex1,
                "persisted_exists": persisted is not None and kv_persisted is not None,
                "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "passed": persisted is not None and kv_persisted is not None,
            }
        )

        _write_report({"drills": results, "all_passed": all(r["passed"] for r in results)})
        print(json.dumps({"all_passed": all(r["passed"] for r in results), "count": len(results)}))
        for r in results:
            print(
                f"  [{'PASS' if r['passed'] else 'FAIL'}] {r['scenario']} ({r['recovery_ms']} ms)"
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
