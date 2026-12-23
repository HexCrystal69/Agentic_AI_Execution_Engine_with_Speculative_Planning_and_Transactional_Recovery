"""Real PostgreSQL 16 integration, AuthN/RBAC, runtime, recovery, and security tests.

Run inside Docker against live Postgres + Redis (skips automatically if DATABASE_URL unset).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from agent_engine.core.config import Settings
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.main import create_app
from agent_engine.scheduler.runtime import (
    DurableDagRuntime,
    NonRetryableTaskError,
    RetryableTaskError,
)
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import TaskAttempt, TaskExecution, WorkflowExecution
from agent_engine.state.repositories import (
    SqlCheckpointRepository,
    SqlExecutionRepository,
    SqlTaskAttemptRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)
from agent_engine.workers.tasks import execute_fenced_attempt

DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="DATABASE_URL / TEST_DATABASE_URL not configured"),
]

STRONG_PW = "Phase2-Strong!Pass9"
SIGNING_KEY = "k9M2pQ7sV4xZ8bN1dF6hJ3lM5qT0yW2sU4vX7zB9aC1e"
HMAC_KEY = "r4T8wZ2bN6dF0hJ5lM9qS3uW7yA1cE5gI9kM3oQ7sU1v"


async def _make_app_and_client() -> tuple[Any, httpx.AsyncClient]:
    cfg = Settings(
        app_env="test",
        secret_key=SIGNING_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
        redis_url=os.environ.get("REDIS_URL", ""),
        max_concurrent_executions_per_tenant=50,
    )
    app = create_app(settings=cfg)
    engine = build_async_engine(DB_URL)
    app.state.db_engine = engine
    app.state.session_factory = build_session_factory(engine)
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    return app, client


async def _dispose_app(app: Any, client: httpx.AsyncClient) -> None:
    await client.aclose()
    if app.state.db_engine is not None:
        await app.state.db_engine.dispose()


async def _register_and_login(
    client: httpx.AsyncClient,
    suffix: str,
) -> tuple[str, str, str, str]:
    tenant_name = f"tenant-{suffix}-{uuid.uuid4().hex[:6]}"
    email = f"admin-{suffix}-{uuid.uuid4().hex[:6]}@example.test"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"tenant_name": tenant_name, "email": email, "password": STRONG_PW},
    )
    assert reg.status_code == 201, reg.text
    tid = reg.json()["tenant_id"]
    uid = reg.json()["user_id"]
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": STRONG_PW})
    assert login.status_code == 200, login.text
    data = login.json()
    return tid, uid, data["access_token"], data["refresh_token"]


def _auth_headers(token: str, idem: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if idem:
        headers["Idempotency-Key"] = idem
    return headers


@pytest.mark.security
async def test_auth_lifecycle_rotation_reuse_lockout_and_cross_tenant_isolation() -> None:
    app, client = await _make_app_and_client()
    try:
        tid_a, _uid_a, token_a, refresh_a = await _register_and_login(client, "a")
        tid_b, _uid_b, token_b, _refresh_b = await _register_and_login(client, "b")
        assert tid_a != tid_b

        # /me returns server-derived claims.
        me = await client.get("/api/v1/auth/me", headers=_auth_headers(token_a))
        assert me.status_code == 200
        assert me.json()["tenant_id"] == tid_a

        # Provision viewer in Tenant A and test vertical privilege escalation denial.
        v_email = f"viewer-{uuid.uuid4().hex[:6]}@example.test"
        prov = await client.post(
            "/api/v1/auth/members",
            headers=_auth_headers(token_a),
            json={"email": v_email, "password": STRONG_PW, "role_name": "viewer"},
        )
        assert prov.status_code == 201
        v_login = await client.post(
            "/api/v1/auth/login", json={"email": v_email, "password": STRONG_PW}
        )
        v_token = v_login.json()["access_token"]

        wf_payload = {
            "name": f"wf-{uuid.uuid4().hex[:6]}",
            "dag": {
                "workflow_name": "simple",
                "nodes": [{"node_id": "a"}, {"node_id": "b", "dependencies": ["a"]}],
            },
        }
        # Viewer cannot write workflows or provision members.
        assert (
            await client.post("/api/v1/workflows", headers=_auth_headers(v_token), json=wf_payload)
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/auth/members",
                headers=_auth_headers(v_token),
                json={"email": "x@y.test", "password": STRONG_PW, "role_name": "admin"},
            )
        ).status_code == 403

        # Admin A creates workflow + immutable v2 + execution with idempotency.
        created = await client.post(
            "/api/v1/workflows", headers=_auth_headers(token_a), json=wf_payload
        )
        assert created.status_code == 201
        wf_id = created.json()["id"]
        assert created.json()["latest_version"] == 1

        v2 = await client.post(
            f"/api/v1/workflows/{wf_id}/versions",
            headers=_auth_headers(token_a),
            json={"dag": {"workflow_name": "v2", "nodes": [{"node_id": "only"}]}},
        )
        assert v2.status_code == 201
        assert v2.json()["version_number"] == 2

        idem = f"idem-{uuid.uuid4().hex}"
        ex1 = await client.post(
            "/api/v1/executions",
            headers=_auth_headers(token_a, idem=idem),
            json={"workflow_id": wf_id, "mode": "parallel"},
        )
        ex2 = await client.post(
            "/api/v1/executions",
            headers=_auth_headers(token_a, idem=idem),
            json={"workflow_id": wf_id, "mode": "parallel"},
        )
        assert ex1.status_code == 201
        assert ex2.status_code == 201
        assert ex1.json()["id"] == ex2.json()["id"]
        assert ex2.json()["idempotent_replay"] is True
        exec_id = ex1.json()["id"]

        # Cross-tenant IDOR/BOLA checks: Tenant B gets 404 on every Tenant A resource.
        assert (
            await client.get(f"/api/v1/workflows/{wf_id}", headers=_auth_headers(token_b))
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/executions/{exec_id}", headers=_auth_headers(token_b))
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/executions/{exec_id}/events", headers=_auth_headers(token_b))
        ).status_code == 404
        assert (
            await client.post(
                f"/api/v1/executions/{exec_id}/cancel", headers=_auth_headers(token_b)
            )
        ).status_code == 404

        # SQL injection attempt is rejected at strict allowlist validation (422) before SQL;
        # a valid-format unknown status safely returns 0 items via parameterized query.
        sqli = await client.get(
            "/api/v1/executions?status=' OR '1'='1", headers=_auth_headers(token_a)
        )
        assert sqli.status_code == 422
        unknown_status = await client.get(
            "/api/v1/executions?status=nonexistent_status", headers=_auth_headers(token_a)
        )
        assert unknown_status.status_code == 200
        assert unknown_status.json()["total"] == 0

        # Refresh rotation + reuse detection revokes entire token family.
        rot = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_a})
        assert rot.status_code == 200
        refresh_a2 = rot.json()["refresh_token"]
        assert refresh_a2 != refresh_a

        reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_a})
        assert reuse.status_code == 401
        # Newly rotated token in same compromised family MUST also be revoked now.
        after_reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_a2})
        assert after_reuse.status_code == 401

        # Generic login failure (enumeration resistance) + lockout.
        bad_user = await client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.test", "password": "Wrong!Password1"},
        )
        bad_pw = await client.post(
            "/api/v1/auth/login",
            json={"email": v_email, "password": "Wrong!Password1"},
        )
        assert bad_user.status_code == bad_pw.status_code == 401
        assert bad_user.json()["message"] == bad_pw.json()["message"]

        # Exhaust login failures -> account locks out even with correct password.
        for _ in range(4):
            resp = await client.post(
                "/api/v1/auth/login",
                json={"email": v_email, "password": "Wrong!Password1"},
            )
            assert resp.status_code == 401
        locked = await client.post(
            "/api/v1/auth/login",
            json={"email": v_email, "password": STRONG_PW},
        )
        assert locked.status_code == 401

        # Exercise list/get/events/cancel/logout/404 API endpoints for full contract coverage.
        wf_list = await client.get("/api/v1/workflows", headers=_auth_headers(token_a))
        assert wf_list.status_code == 200 and wf_list.json()["total"] >= 1
        wf_get = await client.get(f"/api/v1/workflows/{wf_id}", headers=_auth_headers(token_a))
        assert wf_get.status_code == 200 and wf_get.json()["latest_version"] == 2
        ex_list = await client.get("/api/v1/executions", headers=_auth_headers(token_a))
        assert ex_list.status_code == 200 and ex_list.json()["total"] >= 1
        ex_get = await client.get(f"/api/v1/executions/{exec_id}", headers=_auth_headers(token_a))
        assert ex_get.status_code == 200 and len(ex_get.json()["tasks"]) == 1
        ev_get = await client.get(
            f"/api/v1/executions/{exec_id}/events", headers=_auth_headers(token_a)
        )
        assert ev_get.status_code == 200 and len(ev_get.json()["items"]) >= 1
        cancelled = await client.post(
            f"/api/v1/executions/{exec_id}/cancel", headers=_auth_headers(token_a)
        )
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        assert (
            await client.post(
                f"/api/v1/executions/{exec_id}/cancel", headers=_auth_headers(token_a)
            )
        ).status_code == 409
        logout_resp = await client.post("/api/v1/auth/logout", json={"refresh_token": refresh_a2})
        assert logout_resp.status_code == 204
    finally:
        await _dispose_app(app, client)


async def _seed_execution(
    session_factory: Any,
    dag: WorkflowDagSpec,
    mode: str = "parallel",
) -> tuple[str, str, str]:
    from agent_engine.auth.security import hash_password
    from agent_engine.state.models import Tenant, User

    async with session_factory() as session:
        t = Tenant(name=f"rt-{uuid.uuid4().hex[:8]}", status="active")
        u = User(
            email=f"u-{uuid.uuid4().hex[:8]}@example.test",
            password_hash=hash_password(STRONG_PW),
        )
        session.add(t)
        session.add(u)
        await session.flush()

        wf_repo = SqlWorkflowRepository(session)
        wf = await wf_repo.create_workflow(
            tenant_id=t.id, name=f"wf-{uuid.uuid4().hex[:6]}", description="", created_by=u.id
        )
        wv = await wf_repo.create_version(
            tenant_id=t.id,
            workflow_id=wf.id,
            dag=dag,
            dag_hash=canonical_json_hash(dag.model_dump(mode="json")),
            created_by=u.id,
        )
        ex = await SqlExecutionRepository(session).create_execution(
            tenant_id=t.id,
            workflow_id=wf.id,
            workflow_version_id=wv.id,
            mode=mode,
            root_input={},
            budget_limit={},
            correlation_id="test-cid",
            created_by=u.id,
            idempotency_key=f"exec-{uuid.uuid4().hex}",
            dag=dag,
        )
        await session.commit()
        return t.id, u.id, ex.id


async def test_sequential_parallel_failure_retry_and_checkpoint_recovery() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    runtime = DurableDagRuntime(factory, max_concurrency=4, backoff_base_seconds=0.01)
    try:
        # 1. Sequential workflow.
        order: list[str] = []
        seq_dag = WorkflowDagSpec(
            workflow_name="seq",
            nodes=[
                DagNodeSpec(node_id="n1"),
                DagNodeSpec(node_id="n2", dependencies=["n1"]),
                DagNodeSpec(node_id="n3", dependencies=["n2"]),
            ],
        )
        tid, _uid, ex_seq = await _seed_execution(factory, seq_dag, mode="sequential")

        async def seq_runner(
            node: DagNodeSpec, upstream: dict[str, Any], attempt: int
        ) -> dict[str, Any]:
            order.append(node.node_id)
            return {"node": node.node_id, "upstream_keys": sorted(upstream.keys())}

        done_seq = await runtime.run_execution(
            tenant_id=tid, execution_id=ex_seq, runner=seq_runner
        )
        assert done_seq.status == ExecutionState.COMMITTED.value
        assert order == ["n1", "n2", "n3"]

        # 2. Parallel fan-out / fan-in runs independent branches concurrently.
        par_dag = WorkflowDagSpec(
            workflow_name="par",
            nodes=[
                DagNodeSpec(node_id="root"),
                DagNodeSpec(node_id="b1", dependencies=["root"]),
                DagNodeSpec(node_id="b2", dependencies=["root"]),
                DagNodeSpec(node_id="b3", dependencies=["root"]),
                DagNodeSpec(node_id="join", dependencies=["b1", "b2", "b3"]),
            ],
        )
        tid_p, _u, ex_par = await _seed_execution(factory, par_dag, mode="parallel")

        barrier = asyncio.Barrier(3)
        active_now = 0
        max_concurrent = 0

        async def par_runner(node: DagNodeSpec, _up: dict[str, Any], _a: int) -> dict[str, Any]:
            nonlocal active_now, max_concurrent
            if node.node_id.startswith("b"):
                active_now += 1
                max_concurrent = max(max_concurrent, active_now)
                try:
                    # Mathematically proves all 3 independent branches execute concurrently.
                    await asyncio.wait_for(barrier.wait(), timeout=5.0)
                finally:
                    active_now -= 1
            return {"ok": True}

        done_par = await runtime.run_execution(
            tenant_id=tid_p, execution_id=ex_par, runner=par_runner
        )
        assert done_par.status == ExecutionState.COMMITTED.value
        assert max_concurrent == 3

        # 3. Retryable failure succeeds on retry.
        retry_dag = WorkflowDagSpec(
            workflow_name="retry",
            nodes=[DagNodeSpec(node_id="flaky", max_retries=2)],
        )
        tid_r, _u, ex_r = await _seed_execution(factory, retry_dag)
        seen_attempts: list[int] = []

        async def flaky_runner(
            _node: DagNodeSpec, _up: dict[str, Any], attempt: int
        ) -> dict[str, Any]:
            seen_attempts.append(attempt)
            if attempt == 1:
                raise RetryableTaskError("transient boom")
            return {"recovered_on": attempt}

        done_r = await runtime.run_execution(
            tenant_id=tid_r, execution_id=ex_r, runner=flaky_runner
        )
        assert done_r.status == ExecutionState.COMMITTED.value
        assert seen_attempts == [1, 2]

        # 4. Non-retryable failure dead-letters & cancels downstream.
        fail_dag = WorkflowDagSpec(
            workflow_name="fail",
            nodes=[
                DagNodeSpec(node_id="boom", max_retries=3),
                DagNodeSpec(node_id="down", dependencies=["boom"]),
            ],
        )
        tid_f, _u, ex_f = await _seed_execution(factory, fail_dag)

        async def fail_runner(_node: DagNodeSpec, _up: dict[str, Any], _a: int) -> dict[str, Any]:
            raise NonRetryableTaskError("fatal")

        done_f = await runtime.run_execution(tenant_id=tid_f, execution_id=ex_f, runner=fail_runner)
        assert done_f.status == ExecutionState.FAILED.value
        async with factory() as session:
            tasks_f = await SqlExecutionRepository(session).list_tasks(
                tenant_id=tid_f, execution_id=ex_f
            )
            by_node = {t.node_id: t for t in tasks_f}
            assert by_node["boom"].dead_lettered is True
            assert by_node["boom"].attempt_count == 1
            assert by_node["down"].state == ExecutionState.CANCELLED.value

        # Also verify authorized manual retry API resets a failed task to READY.
        app_r, client_r = await _make_app_and_client()
        try:
            _, _, tok_r, _ = await _register_and_login(client_r, "retry")
            wf_r = await client_r.post(
                "/api/v1/workflows",
                headers=_auth_headers(tok_r),
                json={
                    "name": f"wf-retry-{uuid.uuid4().hex[:6]}",
                    "dag": {"workflow_name": "r", "nodes": [{"node_id": "boom"}]},
                },
            )
            ex_r_resp = await client_r.post(
                "/api/v1/executions",
                headers=_auth_headers(tok_r, idem=f"retry-idem-{uuid.uuid4().hex}"),
                json={"workflow_id": wf_r.json()["id"], "mode": "sequential"},
            )
            ex_r_id = ex_r_resp.json()["id"]
            async with app_r.state.session_factory() as session:
                await session.execute(
                    update(TaskExecution)
                    .where(TaskExecution.execution_id == ex_r_id, TaskExecution.node_id == "boom")
                    .values(state=ExecutionState.FAILED.value, dead_lettered=True)
                )
                await session.commit()
            manual_retry = await client_r.post(
                f"/api/v1/executions/{ex_r_id}/tasks/boom/retry",
                headers=_auth_headers(tok_r),
            )
            assert manual_retry.status_code == 200
            assert manual_retry.json()["state"] == "ready"
            assert (
                await client_r.post(
                    f"/api/v1/executions/{ex_r_id}/tasks/boom/retry",
                    headers=_auth_headers(tok_r),
                )
            ).status_code == 409
        finally:
            await _dispose_app(app_r, client_r)

        # 5. Checkpoint resume skips already-committed nodes.
        cp_dag = WorkflowDagSpec(
            workflow_name="cp",
            nodes=[
                DagNodeSpec(node_id="step1"),
                DagNodeSpec(node_id="step2", dependencies=["step1"]),
            ],
        )
        tid_c, _u, ex_c = await _seed_execution(factory, cp_dag, mode="sequential")
        ran_nodes: list[str] = []

        async def cp_runner_fail(node: DagNodeSpec, _up: dict[str, Any], _a: int) -> dict[str, Any]:
            ran_nodes.append(node.node_id)
            if node.node_id == "step2":
                raise NonRetryableTaskError("crash before step2 commit")
            return {"step1": "saved"}

        await runtime.run_execution(tenant_id=tid_c, execution_id=ex_c, runner=cp_runner_fail)
        assert ran_nodes == ["step1", "step2"]

        # Manually re-queue step2 (operator recovery) and re-run — step1 MUST NOT re-execute.
        async with factory() as session:
            cp = await SqlCheckpointRepository(session).get_latest_checkpoint(
                tenant_id=tid_c, execution_id=ex_c, node_id="step1"
            )
            assert cp is not None
            await session.execute(
                update(TaskExecution)
                .where(TaskExecution.execution_id == ex_c, TaskExecution.node_id == "step2")
                .values(state=ExecutionState.READY.value, dead_lettered=False)
            )
            await session.execute(
                update(WorkflowExecution)
                .where(WorkflowExecution.id == ex_c)
                .values(status=ExecutionState.RUNNING.value)
            )
            await session.commit()

        ran_after: list[str] = []

        async def cp_runner_ok(node: DagNodeSpec, up: dict[str, Any], _a: int) -> dict[str, Any]:
            ran_after.append(node.node_id)
            return {"upstream": up}

        resumed = await runtime.run_execution(
            tenant_id=tid_c, execution_id=ex_c, runner=cp_runner_ok
        )
        assert resumed.status == ExecutionState.COMMITTED.value
        assert ran_after == ["step2"]  # step1 skipped via durable checkpoint!
    finally:
        await engine.dispose()


@pytest.mark.security
async def test_fencing_duplicate_delivery_lease_recovery_and_cancellation() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    runtime = DurableDagRuntime(factory, lease_seconds=10)
    try:
        dag = WorkflowDagSpec(workflow_name="fence", nodes=[DagNodeSpec(node_id="n1")])
        tid, _uid, ex_id = await _seed_execution(factory, dag)

        async with factory() as session:
            task = (
                await session.execute(
                    select(TaskExecution).where(TaskExecution.execution_id == ex_id)
                )
            ).scalar_one()
            task.state = ExecutionState.READY.value
            task.attempt_count = 1
            repo = SqlTaskAttemptRepository(session)
            attempt = await repo.create_attempt(
                tenant_id=tid,
                execution_id=ex_id,
                task_execution_id=task.id,
                node_id="n1",
                attempt_no=1,
                idempotency_key=f"{ex_id}:n1:dup",
            )
            # Worker A acquires lease -> fence=1.
            fence_a = await repo.acquire_lease(
                tenant_id=tid, attempt_id=attempt.id, worker_id="worker-a", lease_seconds=30
            )
            assert fence_a == 1
            # Simulate expired lease so Worker B takes over -> fence=2.
            attempt.lease_expires_at = utc_now() - timedelta(seconds=5)
            await session.commit()

        async with factory() as session:
            repo = SqlTaskAttemptRepository(session)
            fence_b = await repo.acquire_lease(
                tenant_id=tid, attempt_id=attempt.id, worker_id="worker-b", lease_seconds=30
            )
            assert fence_b == 2
            # Stale Worker A tries to commit with fence=1 -> MUST BE REJECTED!
            stale_ok = await repo.transition_with_fence(
                tenant_id=tid,
                attempt_id=attempt.id,
                fencing_token=1,
                from_state=ExecutionState.RUNNING,
                to_state=ExecutionState.VALIDATED,
                output={"evil": "stale"},
            )
            assert stale_ok is False
            await session.commit()

        # Worker B commits via fenced helper; duplicate delivery MUST skip cleanly.
        async with factory() as session:
            await session.execute(
                update(TaskAttempt)
                .where(TaskAttempt.id == attempt.id)
                .values(lease_expires_at=utc_now() - timedelta(seconds=5))
            )
            await session.commit()

        first = await execute_fenced_attempt(
            database_url=DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=attempt.id,
            node_id="n1",
            worker_id="worker-b",
        )
        assert first["status"] == "committed"
        dup = await execute_fenced_attempt(
            database_url=DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=attempt.id,
            node_id="n1",
            worker_id="worker-c",
        )
        assert dup["status"] == "skipped_duplicate_or_leased"

        # Expired lease recovery reclaims abandoned running attempt.
        tid2, _u2, ex2 = await _seed_execution(factory, dag)
        async with factory() as session:
            t2 = (
                await session.execute(
                    select(TaskExecution).where(TaskExecution.execution_id == ex2)
                )
            ).scalar_one()
            t2.state = ExecutionState.READY.value
            t2.attempt_count = 1
            repo2 = SqlTaskAttemptRepository(session)
            a2 = await repo2.create_attempt(
                tenant_id=tid2,
                execution_id=ex2,
                task_execution_id=t2.id,
                node_id="n1",
                attempt_no=1,
                idempotency_key=f"{ex2}:n1:exp",
            )
            await repo2.acquire_lease(
                tenant_id=tid2, attempt_id=a2.id, worker_id="dead-worker", lease_seconds=5
            )
            a2.lease_expires_at = utc_now() - timedelta(seconds=10)
            await session.commit()

        reclaimed = await runtime.recover_expired_leases()
        assert reclaimed >= 1

        # Concurrent cancellation marks execution & pending tasks CANCELLED.
        tid3, _u3, ex3 = await _seed_execution(factory, dag)
        async with factory() as session:
            ex_row = await SqlExecutionRepository(session).get_execution(
                tenant_id=tid3, execution_id=ex3
            )
            assert ex_row is not None
            ex_row.cancel_requested = True
            await session.commit()

        cancelled_exec = await runtime.run_execution(
            tenant_id=tid3,
            execution_id=ex3,
            runner=lambda *_args: asyncio.sleep(0, result={}),  # type: ignore[arg-type,return-value]
        )
        assert cancelled_exec.status == ExecutionState.CANCELLED.value
    finally:
        await engine.dispose()
