"""Targeted Phase 2 closure tests raising critical module coverage to >= 95%."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.security import AuthenticationError, hash_opaque_token
from agent_engine.auth.service import AuthService, ConflictError
from agent_engine.core.config import Settings
from agent_engine.domain.schemas import DagNodeSpec, ExecutionEventSchema, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.main import create_app
from agent_engine.scheduler.runtime import DurableDagRuntime
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import (
    RefreshSession,
    TaskExecution,
    TenantMembership,
    User,
    WorkflowExecution,
)
from agent_engine.state.repositories import (
    SqlExecutionEventRepository,
    SqlExecutionRepository,
    SqlOutboxRepository,
    SqlTaskAttemptRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)
from agent_engine.workers.tasks import execute_attempt_task, execute_fenced_attempt

DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="DATABASE_URL / TEST_DATABASE_URL not configured"),
]

STRONG_PW = "Closure-Strong!Pass9"
SIGNING_KEY = "k9M2pQ7sV4xZ8bN1dF6hJ3lM5qT0yW2sU4vX7zB9aC1e"
HMAC_KEY = "r4T8wZ2bN6dF0hJ5lM9qS3uW7yA1cE5gI9kM3oQ7sU1v"


async def _make_app(
    max_execs: int = 20, secret: str = SIGNING_KEY
) -> tuple[Any, httpx.AsyncClient]:
    cfg = Settings(
        app_env="test",
        secret_key=secret,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
        redis_url=os.environ.get("REDIS_URL", ""),
        max_concurrent_executions_per_tenant=max_execs,
        auth_rate_limit_per_ip_per_minute=500,
        auth_rate_limit_per_account_per_minute=200,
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


async def _close(app: Any, client: httpx.AsyncClient) -> None:
    await client.aclose()
    if app.state.db_engine is not None:
        await app.state.db_engine.dispose()


async def test_auth_service_error_paths_and_dependencies() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    cfg = Settings(
        app_env="test",
        secret_key=SIGNING_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
    )
    try:
        t_name = f"authcov-{uuid.uuid4().hex[:6]}"
        email = f"adm-{uuid.uuid4().hex[:6]}@example.test"
        async with factory() as session:
            svc = AuthService(session, cfg)
            t, u, _m = await svc.register_tenant_admin(
                tenant_name=t_name, email=email, password=STRONG_PW
            )
            await session.commit()
            tid, uid = t.id, u.id

        # Duplicate email and duplicate tenant name rejected.
        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(ConflictError):
                await svc.register_tenant_admin(
                    tenant_name=f"other-{uuid.uuid4().hex[:6]}", email=email, password=STRONG_PW
                )
            with pytest.raises(ConflictError):
                await svc.register_tenant_admin(
                    tenant_name=t_name,
                    email=f"fresh-{uuid.uuid4().hex[:6]}@example.test",
                    password=STRONG_PW,
                )
            with pytest.raises(ConflictError):
                await svc.provision_member(
                    tenant_id=tid,
                    actor_id=uid,
                    actor_role="admin",
                    email=email,
                    password=STRONG_PW,
                    role_name=RoleName.VIEWER,
                )

        # Unknown refresh token & logout unknown token (no-op).
        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(AuthenticationError):
                await svc.refresh(raw_refresh_token="nonexistent-token-1234567890")
            await svc.logout(raw_refresh_token="nonexistent-token-1234567890")

        # Expired refresh token rejected.
        async with factory() as session:
            svc = AuthService(session, cfg)
            pair = await svc.login(email=email, password=STRONG_PW)
            r_hash = hash_opaque_token(pair.refresh_token)
            await session.execute(
                update(RefreshSession)
                .where(RefreshSession.token_hash == r_hash)
                .values(expires_at=utc_now() - timedelta(minutes=1))
            )
            await session.commit()

        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(AuthenticationError, match="expired"):
                await svc.refresh(raw_refresh_token=pair.refresh_token)
            await session.commit()

        # Inactive membership blocks refresh and login.
        async with factory() as session:
            svc = AuthService(session, cfg)
            pair2 = await svc.login(email=email, password=STRONG_PW)
            await session.execute(
                update(TenantMembership)
                .where(TenantMembership.user_id == uid)
                .values(is_active=False)
            )
            await session.commit()

        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(AuthenticationError, match="inactive"):
                await svc.refresh(raw_refresh_token=pair2.refresh_token)
            await session.commit()

        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(AuthenticationError):
                await svc.login(email=email, password=STRONG_PW)

        # Inactive user blocks login.
        async with factory() as session:
            await session.execute(
                update(TenantMembership)
                .where(TenantMembership.user_id == uid)
                .values(is_active=True)
            )
            await session.execute(update(User).where(User.id == uid).values(is_active=False))
            await session.commit()

        async with factory() as session:
            svc = AuthService(session, cfg)
            with pytest.raises(AuthenticationError):
                await svc.login(email=email, password=STRONG_PW)

        # Empty signing key fails closed.
        empty_key_cfg = Settings(
            app_env="test", secret_key="", approval_hmac_key=HMAC_KEY, database_url=DB_URL
        )
        async with factory() as session:
            await session.execute(update(User).where(User.id == uid).values(is_active=True))
            await session.commit()
        async with factory() as session:
            svc = AuthService(session, empty_key_cfg)
            with pytest.raises(AuthenticationError, match="signing key"):
                await svc.login(email=email, password=STRONG_PW)
    finally:
        await engine.dispose()


async def test_api_workflows_and_executions_error_and_idempotency_paths() -> None:
    app, client = await _make_app(max_execs=1)
    try:
        # Missing bearer header -> 401.
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        email = f"api-{uuid.uuid4().hex[:6]}@example.test"
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "tenant_name": f"apicov-{uuid.uuid4().hex[:6]}",
                "email": email,
                "password": STRONG_PW,
            },
        )
        assert reg.status_code == 201
        login = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": STRONG_PW}
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        wf_name = f"wf-dup-{uuid.uuid4().hex[:6]}"
        body = {
            "name": wf_name,
            "dag": {"workflow_name": "d", "nodes": [{"node_id": "a"}]},
        }
        w1 = await client.post("/api/v1/workflows", headers=headers, json=body)
        assert w1.status_code == 201
        wf_id = w1.json()["id"]
        ver_id = w1.json()["version_id"]

        # Duplicate workflow name -> 409.
        assert (
            await client.post("/api/v1/workflows", headers=headers, json=body)
        ).status_code == 409
        # Missing workflow / version -> 404.
        assert (
            await client.get("/api/v1/workflows/missing-id", headers=headers)
        ).status_code == 404
        assert (
            await client.post(
                "/api/v1/workflows/missing-id/versions",
                headers=headers,
                json={"dag": {"workflow_name": "d", "nodes": [{"node_id": "a"}]}},
            )
        ).status_code == 404

        # Start with explicit version_id + idempotency key payload mismatch -> 409.
        idem = f"bind-{uuid.uuid4().hex}"
        ex_headers = {**headers, "Idempotency-Key": idem}
        ex = await client.post(
            "/api/v1/executions",
            headers=ex_headers,
            json={"workflow_id": wf_id, "workflow_version_id": ver_id, "mode": "sequential"},
        )
        assert ex.status_code == 201
        ex_id = ex.json()["id"]

        replay_same = await client.post(
            "/api/v1/executions",
            headers=ex_headers,
            json={"workflow_id": wf_id, "workflow_version_id": ver_id, "mode": "sequential"},
        )
        assert replay_same.status_code == 201 and replay_same.json()["idempotent_replay"] is True

        replay_diff = await client.post(
            "/api/v1/executions",
            headers=ex_headers,
            json={"workflow_id": wf_id, "workflow_version_id": ver_id, "mode": "parallel"},
        )
        assert replay_diff.status_code == 409

        # Concurrent execution quota hit -> 429.
        quota = await client.post(
            "/api/v1/executions",
            headers={**headers, "Idempotency-Key": f"q-{uuid.uuid4().hex}"},
            json={"workflow_id": wf_id, "mode": "parallel"},
        )
        assert quota.status_code == 429

        # Missing execution / task -> 404.
        assert (await client.get("/api/v1/executions/missing", headers=headers)).status_code == 404
        assert (
            await client.get("/api/v1/executions/missing/events", headers=headers)
        ).status_code == 404
        assert (
            await client.post("/api/v1/executions/missing/cancel", headers=headers)
        ).status_code == 404
        assert (
            await client.post(f"/api/v1/executions/{ex_id}/tasks/nope/retry", headers=headers)
        ).status_code == 404

        # Cancel pending execution -> status cancelled immediately; retry missing workflow -> 404.
        c = await client.post(f"/api/v1/executions/{ex_id}/cancel", headers=headers)
        assert c.status_code == 200 and c.json()["status"] == "cancelled"
        miss_wf = await client.post(
            "/api/v1/executions",
            headers={**headers, "Idempotency-Key": f"mw-{uuid.uuid4().hex}"},
            json={"workflow_id": "missing-wf", "mode": "parallel"},
        )
        assert miss_wf.status_code == 404
    finally:
        await _close(app, client)


async def test_runtime_timeout_outbox_repositories_and_worker_edge_cases() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    runtime = DurableDagRuntime(factory, backoff_base_seconds=0.01, max_stored_output_bytes=64)
    try:
        # Missing execution raises LookupError.
        with pytest.raises(LookupError):
            await runtime.run_execution(
                tenant_id="missing",
                execution_id="missing",
                runner=lambda *_a: asyncio.sleep(0, result={}),  # type: ignore[arg-type,return-value]
            )

        # Create tenant, user, workflow, execution for timeout + oversize output + lease exhaustion.
        from agent_engine.auth.security import hash_password
        from agent_engine.state.models import Tenant

        async with factory() as session:
            t = Tenant(name=f"cov-{uuid.uuid4().hex[:6]}")
            u = User(
                email=f"cov-{uuid.uuid4().hex[:6]}@example.test",
                password_hash=hash_password(STRONG_PW),
            )
            session.add(t)
            session.add(u)
            await session.flush()
            dag = WorkflowDagSpec(
                workflow_name="timeout-cov",
                nodes=[DagNodeSpec(node_id="t1", timeout_seconds=1, max_retries=0)],
            )
            wf_repo = SqlWorkflowRepository(session)
            wf = await wf_repo.create_workflow(
                tenant_id=t.id, name=f"wcov-{uuid.uuid4().hex[:6]}", description="", created_by=u.id
            )
            wv = await wf_repo.create_version(
                tenant_id=t.id,
                workflow_id=wf.id,
                dag=dag,
                dag_hash=canonical_json_hash(dag.model_dump(mode="json")),
                created_by=u.id,
            )
            ex_repo = SqlExecutionRepository(session)
            ex = await ex_repo.create_execution(
                tenant_id=t.id,
                workflow_id=wf.id,
                workflow_version_id=wv.id,
                mode="sequential",
                root_input={},
                budget_limit={},
                correlation_id="cid-cov",
                created_by=u.id,
                idempotency_key=f"excov-{uuid.uuid4().hex}",
                dag=dag,
            )
            # Also exercise Outbox, Event, and OCC repo helpers.
            await SqlOutboxRepository(session).enqueue(
                tenant_id=t.id, aggregate_id=ex.id, topic="test.topic", payload={"a": 1}
            )
            pending_ob = await SqlOutboxRepository(session).list_pending()
            assert len(pending_ob) >= 1
            await SqlExecutionEventRepository(session).append(
                ExecutionEventSchema(
                    event_type="test.event",
                    execution_id=ex.id,
                    tenant_id=t.id,
                    timestamp=utc_now(),
                )
            )
            evs = await SqlExecutionEventRepository(session).list_events(
                tenant_id=t.id, execution_id=ex.id
            )
            assert len(evs) == 1
            ok_occ = await ex_repo.update_execution_status_occ(
                tenant_id=t.id,
                execution_id=ex.id,
                expected_version=ex.version,
                to_status=ExecutionState.PENDING,
                finished=True,
            )
            assert ok_occ is True
            bad_occ = await ex_repo.update_execution_status_occ(
                tenant_id=t.id,
                execution_id=ex.id,
                expected_version=999,
                to_status=ExecutionState.RUNNING,
            )
            assert bad_occ is False
            await session.commit()
            tid, ex_id = t.id, ex.id

        # Oversized task output fails non-retryably.
        async def big_runner(_n: DagNodeSpec, _u: dict[str, Any], _a: int) -> dict[str, Any]:
            return {"data": "x" * 200}

        res_big = await runtime.run_execution(tenant_id=tid, execution_id=ex_id, runner=big_runner)
        assert res_big.status == ExecutionState.FAILED.value

        # Timeout test (task sleeps past 1s timeout; preserve monotonic attempt_count).
        async with factory() as session:
            t_row = (
                await session.execute(
                    select(TaskExecution).where(TaskExecution.execution_id == ex_id)
                )
            ).scalar_one()
            t_row.state = ExecutionState.READY.value
            await session.execute(
                update(WorkflowExecution)
                .where(WorkflowExecution.id == ex_id)
                .values(status=ExecutionState.RUNNING.value)
            )
            await session.commit()

        async def slow_runner(_n: DagNodeSpec, _u: dict[str, Any], _a: int) -> dict[str, Any]:
            await asyncio.sleep(2.0)
            return {}

        res_to = await runtime.run_execution(tenant_id=tid, execution_id=ex_id, runner=slow_runner)
        assert res_to.status == ExecutionState.FAILED.value

        # Expired lease past max_retries dead-letters task.
        async with factory() as session:
            t_row = (
                await session.execute(
                    select(TaskExecution).where(TaskExecution.execution_id == ex_id)
                )
            ).scalar_one()
            t_row.attempt_count = 5
            t_row.max_retries = 1
            att = await SqlTaskAttemptRepository(session).create_attempt(
                tenant_id=tid,
                execution_id=ex_id,
                task_execution_id=t_row.id,
                node_id="t1",
                attempt_no=9,
                idempotency_key=f"dl-{uuid.uuid4().hex}",
            )
            await SqlTaskAttemptRepository(session).acquire_lease(
                tenant_id=tid, attempt_id=att.id, worker_id="dead-w", lease_seconds=5
            )
            att.lease_expires_at = utc_now() - timedelta(seconds=10)
            await session.commit()

        reclaimed = await runtime.recover_expired_leases()
        assert reclaimed >= 1

        # Missing attempt returns None / skipped; worker missing DATABASE_URL fails closed.
        async with factory() as session:
            assert (
                await SqlTaskAttemptRepository(session).acquire_lease(
                    tenant_id=tid, attempt_id="missing", worker_id="w"
                )
                is None
            )
            assert (
                await SqlTaskAttemptRepository(session).transition_with_fence(
                    tenant_id=tid,
                    attempt_id="missing",
                    fencing_token=1,
                    from_state=ExecutionState.RUNNING,
                    to_state=ExecutionState.VALIDATED,
                )
                is False
            )

        skipped = await execute_fenced_attempt(
            database_url=DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id="missing-attempt",
            node_id="t1",
            worker_id="w-skip",
        )
        assert skipped["status"] == "skipped_duplicate_or_leased"

        prev_url = os.environ.pop("DATABASE_URL", None)
        try:
            with pytest.raises(RuntimeError, match="DATABASE_URL"):
                execute_attempt_task(tid, ex_id, "a", "t1")
        finally:
            if prev_url is not None:
                os.environ["DATABASE_URL"] = prev_url
    finally:
        await engine.dispose()
