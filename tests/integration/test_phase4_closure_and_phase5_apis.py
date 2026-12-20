"""Phase 4 closure (4 demos, 5 policies, adaptive utility) & Phase 5 API integration tests."""

from __future__ import annotations

import os
import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.service import AuthService
from agent_engine.commit.compensation_registry import (
    CompensationRegistry,
    SimulatedSagaServiceState,
    register_demo_compensation_handlers,
)
from agent_engine.commit.speculation import (
    AdaptiveAblationFlags,
    ExecutionPolicy,
    SpeculationAdmissionRequest,
    SpeculationPolicyEngine,
)
from agent_engine.core.config import Settings
from agent_engine.core.errors import PolicyViolationError
from agent_engine.demos.phase4_demos import (
    run_phase4_demo1_speculative_research,
    run_phase4_demo2_conflict_safe_transform,
    run_phase4_demo3_crash_recovery,
    run_phase4_demo4_saga_compensation,
)
from agent_engine.domain.states import SideEffectClass
from agent_engine.main import create_app
from agent_engine.state.database import build_async_engine, build_session_factory

DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
SECRET_KEY = "phase45-test-secret-key-must-be-at-least-32-chars-long-abc"
HMAC_KEY = "phase45-test-hmac-key-must-be-distinct-32-chars-long-xyz"
STRONG_PW = "Phase45!StrongPass9"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set"),
]


async def _seed_admin_and_operator(factory: Any) -> tuple[str, str, str, str]:
    cfg = Settings(
        app_env="test",
        secret_key=SECRET_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
    )
    suffix = uuid.uuid4().hex[:6]
    admin_email = f"adm45-{suffix}@t.local"
    op_email = f"op45-{suffix}@t.local"
    async with factory() as session:
        svc = AuthService(session, cfg)
        tenant, admin, _ = await svc.register_tenant_admin(
            tenant_name=f"p45-{suffix}",
            email=admin_email,
            password=STRONG_PW,
        )
        await svc.provision_member(
            tenant_id=tenant.id,
            actor_id=admin.id,
            actor_role="admin",
            email=op_email,
            password=STRONG_PW,
            role_name=RoleName.OPERATOR,
        )
        await session.commit()
        return tenant.id, admin.id, admin_email, op_email


@pytest.mark.unit
def test_all_five_policies_adaptive_utility_dedup_and_compensation_rbac() -> None:
    req = SpeculationAdmissionRequest(
        spec_group_id="g1",
        branch_id="b1",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.8,
        estimated_cost=5.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
        expected_latency_saving_ms=1500.0,
        signature="sig-1",
    )
    # Sequential / Parallel disable speculation.
    for p in (ExecutionPolicy.SEQUENTIAL, ExecutionPolicy.PARALLEL):
        assert not SpeculationPolicyEngine(policy=p).evaluate(req).allowed
    # Fixed / Confidence / Adaptive admit valid read-only branch.
    for p in (
        ExecutionPolicy.SPECULATIVE_FIXED,
        ExecutionPolicy.SPECULATIVE_CONFIDENCE,
        ExecutionPolicy.SPECULATIVE_ADAPTIVE,
    ):
        assert SpeculationPolicyEngine(policy=p).evaluate(req).allowed

    # Adaptive deduplication, Bayesian history calibration & early cancel.
    eng = SpeculationPolicyEngine(policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE)
    dup_req = SpeculationAdmissionRequest(
        spec_group_id="g1",
        branch_id="b2",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.9,
        estimated_cost=5.0,
        active_branches_in_group=1,
        remaining_budget=40.0,
        signature="sig-1",
        admitted_signatures=frozenset({"sig-1"}),
    )
    assert not eng.evaluate(dup_req).allowed
    for _ in range(6):
        eng.record_outcome("s1", succeeded=True, conflicted=False)
    assert eng.compute_utility(req, strategy_key="s1") > 0
    assert eng.should_early_cancel(winner_committed=True, elapsed_ms=10, timeout_budget_ms=100)
    assert not SpeculationPolicyEngine(
        ablation=AdaptiveAblationFlags(early_cancel=False)
    ).should_early_cancel(winner_committed=True, elapsed_ms=10, timeout_budget_ms=100)

    # Compensation registry enforces RBAC.
    reg = CompensationRegistry()
    register_demo_compensation_handlers(reg, SimulatedSagaServiceState())
    viewer_handlers = reg.build_authorized_handlers(actor_role="viewer")
    assert "sim.ledger.refund" in viewer_handlers
    assert len(reg.list_contracts()) == 3
    _ = PolicyViolationError


async def test_all_four_phase4_demos_and_phase5_apis() -> None:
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
        )
    )
    app.state.db_engine = engine
    app.state.session_factory = factory
    try:
        tid, admin_id, admin_email, op_email = await _seed_admin_and_operator(factory)

        # Execute ALL 4 Phase 4 demonstrations through the real PostgreSQL runtime.
        d1 = await run_phase4_demo1_speculative_research(factory, tenant_id=tid, user_id=admin_id)
        assert d1["committed"] is True and d1["winner"] == "focused"
        assert d1["cancelled_siblings"] == 1

        d2 = await run_phase4_demo2_conflict_safe_transform(
            factory, tenant_id=tid, user_id=admin_id
        )
        assert d2["tx_a_committed"] is True
        assert d2["tx_b_committed"] is False
        assert d2["tx_b_reason"] == "occ_conflict"

        d3 = await run_phase4_demo3_crash_recovery(factory, tenant_id=tid, user_id=admin_id)
        assert d3["stale_worker_blocked"] is True
        assert d3["corrupted_skipped"] == 1
        assert d3["preserved_nodes"] == ["load"]
        assert d3["rerun_nodes"] == ["analyze", "report"]

        d4 = await run_phase4_demo4_saga_compensation(factory, tenant_id=tid, user_id=admin_id)
        assert d4["compensated"] == ["stage", "reserve", "debit"]
        assert d4["restored_balance"] == pytest.approx(500.0)
        assert d4["restored_inventory"] == 0
        assert d4["shipment_staged"] is False

        # Verify ALL Phase 5 backend APIs (SSE, checkpoints, overview, metrics, benchmarks, etc.).
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_metrics = await ac.get("/metrics")
            assert r_metrics.status_code == 200
            assert "agent_engine_requests_total" in r_metrics.text

            adm_tok = (
                await ac.post(
                    "/api/v1/auth/login", json={"email": admin_email, "password": STRONG_PW}
                )
            ).json()["access_token"]
            op_tok = (
                await ac.post("/api/v1/auth/login", json={"email": op_email, "password": STRONG_PW})
            ).json()["access_token"]
            ah = {"Authorization": f"Bearer {adm_tok}"}
            oh = {"Authorization": f"Bearer {op_tok}"}

            r_ov = await ac.get("/api/v1/overview", headers=ah)
            assert r_ov.status_code == 200
            assert r_ov.json()["speculation"]["committed_branches"] >= 1

            r_sse = await ac.get(
                f"/api/v1/executions/{d1['execution_id']}/stream",
                headers={**ah, "Last-Event-ID": "0"},
            )
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers["content-type"]
            assert "execution_event" in r_sse.text

            r_cp = await ac.get(f"/api/v1/executions/{d3['execution_id']}/checkpoints", headers=ah)
            assert r_cp.status_code == 200
            flags = [item["integrity_valid"] for item in r_cp.json()["items"]]
            assert True in flags and False in flags  # corrupted checkpoint explicitly flagged!

            assert (await ac.get("/api/v1/recovery/summary", headers=ah)).status_code == 200
            assert (await ac.get("/api/v1/compensations/contracts", headers=ah)).status_code == 200
            assert (await ac.get("/api/v1/workers", headers=ah)).status_code == 200
            r_bm = await ac.get("/api/v1/benchmarks", headers=ah)
            assert r_bm.status_code == 200
            assert len(r_bm.json()["suites"]) >= 1

            # RBAC: operator denied /settings/runtime, admin allowed.
            assert (await ac.get("/api/v1/settings/runtime", headers=oh)).status_code == 403
            assert (await ac.get("/api/v1/settings/runtime", headers=ah)).status_code == 200
    finally:
        await engine.dispose()
