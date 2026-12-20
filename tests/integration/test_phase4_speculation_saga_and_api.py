"""Phase 4 integration, concurrency, fault-injection & API tests against live PostgreSQL."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from agent_engine.auth.service import AuthService
from agent_engine.commit.compensation import SagaCompensationEngine
from agent_engine.commit.coordinator import CommitCoordinator, StaleWorkerCommitError
from agent_engine.commit.outbox import TransactionalOutboxRelay
from agent_engine.commit.speculative_state import SpeculativeBranchWorkspace
from agent_engine.core.config import Settings
from agent_engine.core.errors import InvalidStateTransitionError, PolicyViolationError
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.main import create_app
from agent_engine.scheduler.speculative_runtime import (
    SpeculativeBranchSpec,
    SpeculativeExecutionRuntime,
)
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import (
    OutboxEvent,
    SpeculationBranch,
    StateKV,
    TaskAttempt,
    TaskExecution,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import SqlTaskAttemptRepository

DB_URL = os.environ.get("TEST_DATABASE_URL", "")
SECRET_KEY = "phase4-test-secret-key-must-be-at-least-32-chars-long-abc"
HMAC_KEY = "phase4-test-hmac-key-must-be-distinct-32-chars-long-xyz"

pytestmark = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")


async def _seed_execution(
    factory: Any,
    node_ids: list[str],
    *,
    mode: str = "speculative",
) -> tuple[str, str, str, str, str]:
    suffix = uuid4().hex[:8]
    admin_email = f"admin-{suffix}@t4.local"
    pw = "StrongPhase4!Pass123"
    exec_id = str(uuid4())
    cfg = Settings(
        app_env="test",
        secret_key=SECRET_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
    )
    async with factory() as session:
        tenant, u, _ = await AuthService(session, cfg).register_tenant_admin(
            tenant_name=f"P4 {suffix}",
            email=admin_email,
            password=pw,
        )
        tid = tenant.id
        wf = Workflow(tenant_id=tid, name=f"wf4-{suffix}", created_by=u.id)
        session.add(wf)
        await session.flush()
        wv = WorkflowVersion(
            tenant_id=tid,
            workflow_id=wf.id,
            version_number=1,
            dag_hash="a" * 64,
            dag_json={"workflow_name": "p4", "nodes": [{"node_id": n} for n in node_ids]},
            created_by=u.id,
        )
        session.add(wv)
        await session.flush()
        session.add(
            WorkflowExecution(
                id=exec_id,
                tenant_id=tid,
                workflow_id=wf.id,
                workflow_version_id=wv.id,
                mode=mode,
                status="running",
                correlation_id=f"c4-{suffix}",
                idempotency_key=f"ik4-{suffix}",
                created_by=u.id,
            )
        )
        await session.flush()
        for nid in node_ids:
            session.add(
                TaskExecution(
                    tenant_id=tid,
                    execution_id=exec_id,
                    node_id=nid,
                    state=ExecutionState.READY.value,
                )
            )
        await session.commit()
    return tid, exec_id, admin_email, pw, u.id


@pytest.mark.integration
async def test_speculative_winner_prunes_losers_and_blocks_mutating_branch() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    try:
        tid, exec_id, _, _, _ = await _seed_execution(factory, ["n_spec"])

        async def _b1(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
            ws.read("seed")
            ws.write("answer", {"choice": "b1", "score": 0.7})
            return {"choice": "b1", "score": 0.7}

        async def _b2(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
            ws.read("seed")
            ws.write("answer", {"choice": "b2", "score": 0.95})
            return {"choice": "b2", "score": 0.95}

        async def _b3_mut(_ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
            raise AssertionError("INV-02 must block mutating branch from executing!")

        runtime = SpeculativeExecutionRuntime(factory)
        res = await runtime.execute_spec_group(
            tenant_id=tid,
            execution_id=exec_id,
            node_id="n_spec",
            spec_group_id="sg1",
            branches=[
                SpeculativeBranchSpec("b1", 0.6, 10.0, SideEffectClass.READ_ONLY, _b1),
                SpeculativeBranchSpec("b2", 0.8, 12.0, SideEffectClass.SANDBOXED_SIMULATED, _b2),
                SpeculativeBranchSpec(
                    "b3", 0.99, 5.0, SideEffectClass.IRREVERSIBLE_EXTERNAL, _b3_mut
                ),
            ],
            validator=lambda out: (True, float(out.get("score", 0.0))),
            base_keys=("seed",),
        )
        assert res.committed is True
        assert res.winner_branch_id == "b2"
        assert res.admitted_branches == ("b1", "b2")
        assert len(res.rejected_branches) == 1
        assert "INV-02" in res.rejected_branches[0][1]
        assert res.wasted_cost == pytest.approx(10.0)
        assert res.commit_result is not None
        assert res.commit_result.cancelled_siblings == 1

        async with factory() as session:
            kv = (
                await session.execute(
                    select(StateKV).where(
                        StateKV.tenant_id == tid,
                        StateKV.execution_id == exec_id,
                        StateKV.key == "answer",
                    )
                )
            ).scalar_one()
            assert kv.value_json == {"choice": "b2", "score": 0.95}
            assert kv.version == 1

            branches = (
                (
                    await session.execute(
                        select(SpeculationBranch).where(SpeculationBranch.execution_id == exec_id)
                    )
                )
                .scalars()
                .all()
            )
            outcomes = {b.branch_id: b.outcome for b in branches}
            assert outcomes == {"b1": "pruned", "b2": "committed"}
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.security
async def test_occ_conflict_stale_fence_duplicate_commit_and_inv08() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    try:
        tid, exec_id, _, _, _ = await _seed_execution(factory, ["n1", "n2", "n3"])

        async with factory() as session:
            tasks = {
                t.node_id: t
                for t in (
                    await session.execute(
                        select(TaskExecution).where(TaskExecution.execution_id == exec_id)
                    )
                )
                .scalars()
                .all()
            }
            repo = SqlTaskAttemptRepository(session)
            a1 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                task_execution_id=tasks["n1"].id,
                node_id="n1",
                attempt_no=1,
                is_speculative=False,
                idempotency_key=f"ik-a1-{exec_id}",
            )
            a2 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                task_execution_id=tasks["n2"].id,
                node_id="n2",
                attempt_no=1,
                is_speculative=False,
                idempotency_key=f"ik-a2-{exec_id}",
            )
            a3 = await repo.create_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                task_execution_id=tasks["n3"].id,
                node_id="n3",
                attempt_no=1,
                is_speculative=False,
                idempotency_key=f"ik-a3-{exec_id}",
            )
            f1 = await repo.acquire_lease(
                tenant_id=tid,
                attempt_id=a1.id,
                worker_id="w1",
                lease_seconds=30,
            )
            f2 = await repo.acquire_lease(
                tenant_id=tid,
                attempt_id=a2.id,
                worker_id="w2",
                lease_seconds=30,
            )
            f3 = await repo.acquire_lease(
                tenant_id=tid,
                attempt_id=a3.id,
                worker_id="w3",
                lease_seconds=30,
            )
            a1.state = ExecutionState.RUNNING.value
            a2.state = ExecutionState.RUNNING.value
            a3.state = ExecutionState.RUNNING.value
            await session.commit()
            assert f1 is not None and f2 is not None and f3 is not None

        # 1. INV-08 blocks irreversible commit without verified approval.
        async with factory() as session:
            with pytest.raises(PolicyViolationError, match="INV-08"):
                await CommitCoordinator(session).commit_attempt(
                    tenant_id=tid,
                    execution_id=exec_id,
                    attempt_id=a3.id,
                    fencing_token=f3,
                    expected_read_versions={},
                    write_set={},
                    side_effect_class=SideEffectClass.IRREVERSIBLE_EXTERNAL,
                    approval_verified=False,
                )

        # 2. Stale fencing token rejected (INV-04).
        async with factory() as session:
            with pytest.raises(StaleWorkerCommitError):
                await CommitCoordinator(session).commit_attempt(
                    tenant_id=tid,
                    execution_id=exec_id,
                    attempt_id=a1.id,
                    fencing_token=f1 - 1,
                    expected_read_versions={},
                    write_set={"balance": {"amt": 10}},
                )

        # 3. Attempt 1 commits balance=100 (version 1); duplicate commit is idempotent.
        async with factory() as session:
            r1 = await CommitCoordinator(session).commit_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                attempt_id=a1.id,
                fencing_token=f1,
                expected_read_versions={"balance": 0},
                write_set={"balance": {"amt": 100}},
                side_effect_class=SideEffectClass.LOCAL_DB_MUTATION,
                compensation_action="undo:balance",
            )
            assert r1.committed is True
            assert r1.new_versions == {"balance": 1}
            await session.commit()

        async with factory() as session:
            dup = await CommitCoordinator(session).commit_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                attempt_id=a1.id,
                fencing_token=f1,
                expected_read_versions={"balance": 0},
                write_set={"balance": {"amt": 999}},
            )
            assert dup.committed is True
            assert dup.reason == "idempotent_already_committed"

        # 4. Attempt 2 presenting stale expected_read_versions={'balance': 0} -> OCC_CONFLICT!
        async with factory() as session:
            r2 = await CommitCoordinator(session).commit_attempt(
                tenant_id=tid,
                execution_id=exec_id,
                attempt_id=a2.id,
                fencing_token=f2,
                expected_read_versions={"balance": 0},
                write_set={"balance": {"amt": 50}},
            )
            assert r2.committed is False
            assert r2.reason == "occ_conflict"
            assert r2.conflict_report is not None
            assert r2.conflict_report.conflicting_keys == ("balance",)
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_saga_reverse_order_uncertain_reconcile_outbox_and_phase4_apis() -> None:
    app = create_app(
        Settings(
            app_env="test",
            secret_key=SECRET_KEY,
            approval_hmac_key=HMAC_KEY,
            database_url=DB_URL,
            redis_url="",
            allow_test_providers=True,
        )
    )
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    app.state.db_engine = engine
    app.state.session_factory = factory
    try:
        tid, exec_id, admin_email, pw, uid = await _seed_execution(factory, ["s1", "s2"])
        undo_order: list[str] = []

        # Commit s1 then s2 as reversible mutations.
        async with factory() as session:
            tasks = {
                t.node_id: t
                for t in (
                    await session.execute(
                        select(TaskExecution).where(TaskExecution.execution_id == exec_id)
                    )
                )
                .scalars()
                .all()
            }
            repo = SqlTaskAttemptRepository(session)
            for idx, nid in enumerate(["s1", "s2"], start=1):
                att = await repo.create_attempt(
                    tenant_id=tid,
                    execution_id=exec_id,
                    task_execution_id=tasks[nid].id,
                    node_id=nid,
                    attempt_no=1,
                    is_speculative=False,
                    idempotency_key=f"ik-saga-{exec_id}-{nid}",
                )
                fence = await repo.acquire_lease(
                    tenant_id=tid,
                    attempt_id=att.id,
                    worker_id="wsaga",
                    lease_seconds=30,
                )
                assert fence is not None
                att.state = ExecutionState.RUNNING.value
                await session.flush()
                await CommitCoordinator(session).commit_attempt(
                    tenant_id=tid,
                    execution_id=exec_id,
                    attempt_id=att.id,
                    fencing_token=fence,
                    expected_read_versions={},
                    write_set={f"k{idx}": {"v": idx}},
                    side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
                    compensation_action=f"undo:{nid}",
                )
            await session.commit()

        async def _undo_s1(_rec: Any) -> Any:
            undo_order.append("s1")
            return "ok"

        async def _undo_s2_timeout(_rec: Any) -> Any:
            undo_order.append("s2")
            return "uncertain"

        async with factory() as session:
            summary = await SagaCompensationEngine(session).compensate_execution(
                tenant_id=tid,
                execution_id=exec_id,
                handlers={"undo:s1": _undo_s1, "undo:s2": _undo_s2_timeout},
                reason="downstream_failure",
                actor_id=uid,
                actor_role="admin",
            )
            await session.commit()
        assert undo_order == ["s2", "s1"]  # strict reverse commit order
        assert summary.compensated == ("s1",)
        assert summary.uncertain == ("s2",)

        # Reconcile UNCERTAIN s2 via REST API + verify emergency stop & branches/compensations APIs.
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": admin_email, "password": pw},
                )
            ).json()["access_token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            r_rec = await ac.post(
                f"/api/v1/executions/{exec_id}/tasks/s2/reconcile",
                json={"resolution": "compensated", "note": "Verified refunded externally"},
                headers=hdr,
            )
            assert r_rec.status_code == 200
            assert r_rec.json()["state"] == "compensated"

            # Reconciling again must return 409 (not UNCERTAIN anymore).
            r_rec_dup = await ac.post(
                f"/api/v1/executions/{exec_id}/tasks/s2/reconcile",
                json={"resolution": "committed"},
                headers=hdr,
            )
            assert r_rec_dup.status_code == 409

            r_comp = await ac.get(f"/api/v1/executions/{exec_id}/compensations", headers=hdr)
            assert r_comp.status_code == 200
            assert len(r_comp.json()["items"]) == 2

            r_br = await ac.get(f"/api/v1/executions/{exec_id}/branches", headers=hdr)
            assert r_br.status_code == 200

            r_stop = await ac.post("/api/v1/executions/emergency-stop", headers=hdr)
            assert r_stop.status_code == 200
            assert r_stop.json()["cancelled_executions"] >= 1

        # Transactional Outbox Relay: survive simulated broker outage then publish.
        async with factory() as session:
            ev = OutboxEvent(
                tenant_id=tid,
                aggregate_id=exec_id,
                topic="phase4.test",
                payload={"x": 1},
                status="pending",
                available_at=utc_now() - timedelta(days=1),
                created_at=utc_now() - timedelta(days=365),
            )
            session.add(ev)
            await session.commit()
            ev_id = ev.id

        async def _down(_ev: OutboxEvent) -> None:
            raise ConnectionError("redis temporarily down")

        async with factory() as session:
            stats1 = await TransactionalOutboxRelay(
                session, max_attempts=3, base_backoff_seconds=0.05
            ).relay_batch(_down, batch_size=200)
            await session.commit()
            assert stats1.retried >= 1

        # Reset available_at for immediate retry test with healthy publisher.
        async with factory() as session:
            row = await session.get(OutboxEvent, ev_id)
            assert row is not None and row.status == "pending"
            row.available_at = utc_now() - timedelta(days=1)
            await session.commit()

        seen_ids: list[str] = []

        async def _up(e: OutboxEvent) -> None:
            seen_ids.append(e.id)

        async with factory() as session:
            stats2 = await TransactionalOutboxRelay(session).relay_batch(_up, batch_size=200)
            await session.commit()
            assert stats2.published >= 1
            assert ev_id in seen_ids

        # Negative test: cannot reconcile non-existent task.
        async with factory() as session:
            with pytest.raises(InvalidStateTransitionError):
                await SagaCompensationEngine(session).reconcile_uncertain(
                    tenant_id=tid,
                    execution_id=exec_id,
                    node_id="s1",
                    resolution="committed",
                    actor_id=uid,
                    actor_role="admin",
                )
        _ = TaskAttempt
    finally:
        await engine.dispose()
