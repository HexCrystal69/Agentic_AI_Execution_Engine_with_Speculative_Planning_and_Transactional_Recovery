"""Prompt 8 integration tests covering critical API, approval, dashboard, and saga branches."""

from __future__ import annotations

import os
import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.service import AuthService
from agent_engine.commit.compensation import SagaCompensationEngine
from agent_engine.commit.coordinator import CommitCoordinator
from agent_engine.core.config import Settings
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.main import create_app
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.state.models import (
    SpeculationBranch,
    TaskExecution,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import SqlTaskAttemptRepository

DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
SECRET_KEY = "prompt8-test-secret-key-must-be-at-least-32-chars-long-abc"
HMAC_KEY = "prompt8-test-hmac-key-must-be-distinct-32-chars-long-xyz"
STRONG_PW = "Prompt8!StrongPass9"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set"),
]


async def _seed_two_tenants(factory: Any) -> dict[str, str]:
    cfg = Settings(
        app_env="test", secret_key=SECRET_KEY, approval_hmac_key=HMAC_KEY, database_url=DB_URL
    )
    s = uuid.uuid4().hex[:6]
    async with factory() as session:
        svc = AuthService(session, cfg)
        ta, adm_a, _ = await svc.register_tenant_admin(
            tenant_name=f"p8a-{s}", email=f"adma-{s}@t.local", password=STRONG_PW
        )
        appr_a, _ = await svc.provision_member(
            tenant_id=ta.id,
            actor_id=adm_a.id,
            actor_role="admin",
            email=f"appra-{s}@t.local",
            password=STRONG_PW,
            role_name=RoleName.APPROVER,
        )
        tb, _adm_b, _ = await svc.register_tenant_admin(
            tenant_name=f"p8b-{s}", email=f"admb-{s}@t.local", password=STRONG_PW
        )
        await session.commit()
        return {
            "ta": ta.id,
            "tb": tb.id,
            "adm_a_email": f"adma-{s}@t.local",
            "appr_a_email": f"appra-{s}@t.local",
            "adm_b_email": f"admb-{s}@t.local",
            "adm_a_id": adm_a.id,
            "appr_a_id": appr_a.id,
        }


async def test_executions_approvals_dashboard_and_compensation_branches() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    app = create_app(
        Settings(
            app_env="test",
            secret_key=SECRET_KEY,
            approval_hmac_key=HMAC_KEY,
            database_url=DB_URL,
            redis_url="",
            llm_provider="disabled",
            max_concurrent_executions_per_tenant=50,
        )
    )
    app.state.db_engine = engine
    app.state.session_factory = factory
    try:
        info = await _seed_two_tenants(factory)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok_a = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": info["adm_a_email"], "password": STRONG_PW},
                )
            ).json()["access_token"]
            tok_appr = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": info["appr_a_email"], "password": STRONG_PW},
                )
            ).json()["access_token"]
            tok_b = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": info["adm_b_email"], "password": STRONG_PW},
                )
            ).json()["access_token"]
            ha = {"Authorization": f"Bearer {tok_a}"}
            hap = {"Authorization": f"Bearer {tok_appr}"}
            hb = {"Authorization": f"Bearer {tok_b}"}

            # Create workflow + immutable version.
            wf_res = await ac.post(
                "/api/v1/workflows",
                headers=ha,
                json={
                    "name": "p8_exec_wf",
                    "description": "branch test",
                    "dag": {
                        "workflow_name": "p8_exec_wf",
                        "nodes": [
                            {
                                "node_id": "step_1",
                                "tool_name": "data.inspect_schema",
                                "side_effect_class": "read_only",
                                "dependencies": [],
                            }
                        ],
                    },
                },
            )
            assert wf_res.status_code == 201
            wf_id = wf_res.json()["id"]
            wv_id = wf_res.json()["version_id"]

            # Missing workflow version -> 404.
            r404 = await ac.post(
                "/api/v1/executions",
                headers={**ha, "Idempotency-Key": f"ik-miss-{uuid.uuid4().hex[:8]}"},
                json={"workflow_id": wf_id, "workflow_version_id": str(uuid.uuid4())},
            )
            assert r404.status_code == 404

            # Start execution with explicit version + idempotent replay + 409 mismatch.
            ik = f"ik-p8-{uuid.uuid4().hex[:10]}"
            start_body = {
                "workflow_id": wf_id,
                "workflow_version_id": wv_id,
                "mode": "parallel",
            }
            r1 = await ac.post(
                "/api/v1/executions", headers={**ha, "Idempotency-Key": ik}, json=start_body
            )
            assert r1.status_code == 201
            ex_id = r1.json()["id"]

            r_replay = await ac.post(
                "/api/v1/executions", headers={**ha, "Idempotency-Key": ik}, json=start_body
            )
            assert r_replay.status_code == 201 and r_replay.json()["idempotent_replay"] is True

            r_conflict = await ac.post(
                "/api/v1/executions",
                headers={**ha, "Idempotency-Key": ik},
                json={**start_body, "mode": "sequential"},
            )
            assert r_conflict.status_code == 409

            # List/get/events/branches/compensations + cross-tenant 404 checks.
            assert (
                await ac.get("/api/v1/executions?status=pending", headers=ha)
            ).status_code == 200
            assert (await ac.get(f"/api/v1/executions/{ex_id}", headers=ha)).status_code == 200
            assert (await ac.get(f"/api/v1/executions/{ex_id}", headers=hb)).status_code == 404
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/events", headers=ha)
            ).status_code == 200
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/events", headers=hb)
            ).status_code == 404
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/branches", headers=ha)
            ).status_code == 200
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/branches", headers=hb)
            ).status_code == 404
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/compensations", headers=ha)
            ).status_code == 200
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/compensations", headers=hb)
            ).status_code == 404

            # SSE & checkpoints cross-tenant + non-numeric Last-Event-ID.
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/stream", headers=hb)
            ).status_code == 404
            assert (
                await ac.get(
                    f"/api/v1/executions/{ex_id}/stream",
                    headers={**ha, "Last-Event-ID": "invalid"},
                )
            ).status_code == 200
            assert (
                await ac.get(f"/api/v1/executions/{ex_id}/checkpoints", headers=hb)
            ).status_code == 404

            # Cancel pending execution -> cancelled; cancelling again -> 409; missing -> 404.
            assert (
                await ac.post(f"/api/v1/executions/{ex_id}/cancel", headers=hb)
            ).status_code == 404
            rc = await ac.post(f"/api/v1/executions/{ex_id}/cancel", headers=ha)
            assert rc.status_code == 200 and rc.json()["status"] == "cancelled"
            assert (
                await ac.post(f"/api/v1/executions/{ex_id}/cancel", headers=ha)
            ).status_code == 409

            # Retry missing task -> 404; retry non-failed task -> 409; mark failed -> retry ok.
            assert (
                await ac.post(f"/api/v1/executions/{ex_id}/tasks/missing/retry", headers=ha)
            ).status_code == 404
            assert (
                await ac.post(f"/api/v1/executions/{ex_id}/tasks/step_1/retry", headers=ha)
            ).status_code == 409

            async with factory() as session:
                wf = await session.get(Workflow, wf_id)
                wv = await session.get(WorkflowVersion, wv_id)
                assert wf is not None and wv is not None
                ex_row = await session.get(WorkflowExecution, ex_id)
                assert ex_row is not None
                ex_row.status = ExecutionState.RUNNING.value
                # Active speculative branch for emergency stop branch coverage.
                t = TaskExecution(
                    tenant_id=info["ta"],
                    execution_id=ex_id,
                    node_id="spec_n",
                    state=ExecutionState.FAILED.value,
                )
                session.add(t)
                await session.flush()
                att_repo = SqlTaskAttemptRepository(session)
                att = await att_repo.create_attempt(
                    tenant_id=info["ta"],
                    execution_id=ex_id,
                    task_execution_id=t.id,
                    node_id="spec_n",
                    attempt_no=1,
                    is_speculative=True,
                    idempotency_key=f"ik-spec-{ex_id}",
                )
                att.state = ExecutionState.SPECULATIVE.value
                session.add(
                    SpeculationBranch(
                        tenant_id=info["ta"],
                        execution_id=ex_id,
                        spec_group_id="g1",
                        branch_id="b1",
                        node_id="spec_n",
                        attempt_id=att.id,
                        confidence=0.8,
                        estimated_cost=2.0,
                        state=ExecutionState.SPECULATIVE.value,
                        outcome="active",
                    )
                )
                await session.commit()

            rr = await ac.post(f"/api/v1/executions/{ex_id}/tasks/spec_n/retry", headers=ha)
            assert rr.status_code == 200 and rr.json()["state"] == "ready"

            # Emergency stop cancels active execution + active speculative branch.
            es = await ac.post("/api/v1/executions/emergency-stop", headers=ha)
            assert es.status_code == 200
            assert es.json()["cancelled_executions"] >= 1
            assert es.json()["cancelled_speculative_branches"] >= 1

            # Approvals API branches: create, list with filter, approve, cross-tenant 404, revoke.
            ap = await ac.post(
                "/api/v1/approvals",
                headers=ha,
                json={
                    "execution_id": ex_id,
                    "node_id": "step_1",
                    "tool_name": "data.transform_dataset",
                    "arguments": {"op": "deduplicate"},
                },
            )
            assert ap.status_code == 201
            ap_id = ap.json()["id"]
            assert (await ac.get("/api/v1/approvals?status=pending", headers=ha)).status_code == 200
            assert (
                await ac.post(
                    f"/api/v1/approvals/{ap_id}/decision", headers=hb, json={"approve": True}
                )
            ).status_code == 404
            assert (
                await ac.post(
                    f"/api/v1/approvals/{ap_id}/decision", headers=hap, json={"approve": True}
                )
            ).status_code == 200
            assert (
                await ac.post(f"/api/v1/approvals/{ap_id}/revoke", headers=hb)
            ).status_code == 404
            assert (
                await ac.post(f"/api/v1/approvals/{ap_id}/revoke", headers=hap)
            ).status_code == 200

            # Compensate missing -> 404; trigger w/o handlers -> UNCERTAIN; reconcile -> 404.
            assert (
                await ac.post(
                    f"/api/v1/executions/{uuid.uuid4()}/compensate",
                    headers=ha,
                    json={"reason": "test"},
                )
            ).status_code == 404
            assert (
                await ac.post(
                    f"/api/v1/executions/{ex_id}/tasks/nope/reconcile",
                    headers=hap,
                    json={"resolution": "failed", "note": "missing"},
                )
            ).status_code == 404

            # Direct SagaCompensationEngine handler failure on a fresh non-cancelled execution.
            async with factory() as session:
                ex_row2 = WorkflowExecution(
                    id=str(uuid.uuid4()),
                    tenant_id=info["ta"],
                    workflow_id=wf_id,
                    workflow_version_id=wv_id,
                    mode="parallel",
                    status=ExecutionState.RUNNING.value,
                    cancel_requested=False,
                    correlation_id=f"cf-{uuid.uuid4().hex[:8]}",
                    idempotency_key=f"ik-cf-ex-{uuid.uuid4().hex[:8]}",
                    created_by=info["adm_a_id"],
                )
                session.add(ex_row2)
                await session.flush()
                t2 = TaskExecution(
                    tenant_id=info["ta"],
                    execution_id=ex_row2.id,
                    node_id="comp_fail_n",
                    state=ExecutionState.READY.value,
                )
                session.add(t2)
                await session.flush()
                att_repo = SqlTaskAttemptRepository(session)
                a2 = await att_repo.create_attempt(
                    tenant_id=info["ta"],
                    execution_id=ex_row2.id,
                    task_execution_id=t2.id,
                    node_id="comp_fail_n",
                    attempt_no=1,
                    idempotency_key=f"ik-cf-{ex_row2.id}",
                )
                f2 = await att_repo.acquire_lease(
                    tenant_id=info["ta"], attempt_id=a2.id, worker_id="wcf", lease_seconds=30
                )
                a2.state = ExecutionState.RUNNING.value
                await session.flush()
                assert f2 is not None
                await CommitCoordinator(session).commit_attempt(
                    tenant_id=info["ta"],
                    execution_id=ex_row2.id,
                    attempt_id=a2.id,
                    fencing_token=f2,
                    expected_read_versions={},
                    write_set={"k_cf": {"v": 1}},
                    side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
                    compensation_action="sim.fail_once",
                )

                async def _boom(_payload: dict[str, Any]) -> None:
                    raise RuntimeError("simulated outage")

                comp_eng = SagaCompensationEngine(session)
                s_fail = await comp_eng.compensate_execution(
                    tenant_id=info["ta"],
                    execution_id=ex_row2.id,
                    handlers={"sim.fail_once": _boom},
                    reason="test_fail",
                    actor_id=info["adm_a_id"],
                    actor_role="admin",
                )
                assert "comp_fail_n" in s_fail.uncertain
                await session.commit()
    finally:
        await engine.dispose()
