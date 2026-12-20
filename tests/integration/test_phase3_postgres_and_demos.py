"""Real PostgreSQL 16 integration tests for Phase 3 approvals, budgets, APIs, and all 3 demos."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.service import AuthService
from agent_engine.budgets.manager import BudgetExceededError, BudgetManager
from agent_engine.core.config import Settings
from agent_engine.core.errors import PolicyViolationError
from agent_engine.demos.phase3_demos import (
    run_demo1_data_quality,
    run_demo2_research_with_replan,
    run_demo3_approval_gated_transform,
)
from agent_engine.main import create_app
from agent_engine.security.approval import ApprovalService
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import ApprovalRequest

DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="DATABASE_URL / TEST_DATABASE_URL not configured"),
]

STRONG_PW = "Phase3-Strong!Pass9"
SIGNING_KEY = "k9M2pQ7sV4xZ8bN1dF6hJ3lM5qT0yW2sU4vX7zB9aC1e"
HMAC_KEY = "r4T8wZ2bN6dF0hJ5lM9qS3uW7yA1cE5gI9kM3oQ7sU1v"


async def _seed_tenant_users(factory: Any) -> tuple[str, str, str]:
    cfg = Settings(
        app_env="test",
        secret_key=SIGNING_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
    )
    async with factory() as session:
        svc = AuthService(session, cfg)
        t, admin, _m = await svc.register_tenant_admin(
            tenant_name=f"p3-{uuid.uuid4().hex[:6]}",
            email=f"adm-{uuid.uuid4().hex[:6]}@example.test",
            password=STRONG_PW,
        )
        approver, _m2 = await svc.provision_member(
            tenant_id=t.id,
            actor_id=admin.id,
            actor_role="admin",
            email=f"app-{uuid.uuid4().hex[:6]}@example.test",
            password=STRONG_PW,
            role_name=RoleName.APPROVER,
        )
        await session.commit()
        return t.id, admin.id, approver.id


@pytest.mark.security
async def test_all_three_phase3_demonstration_workflows() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    try:
        tid, admin_id, approver_id = await _seed_tenant_users(factory)

        d1 = await run_demo1_data_quality(factory, tenant_id=tid, user_id=admin_id)
        assert d1["status"] == "committed"

        d2 = await run_demo2_research_with_replan(factory, tenant_id=tid, user_id=admin_id)
        assert d2["status"] == "committed"
        assert d2["replanned"] is True

        d3 = await run_demo3_approval_gated_transform(
            factory,
            tenant_id=tid,
            requester_id=admin_id,
            approver_id=approver_id,
            hmac_key=HMAC_KEY,
        )
        assert d3["tampered_blocked"] is True
        assert d3["output_rows"] == 2
        assert d3["replay_blocked"] is True
    finally:
        await engine.dispose()


@pytest.mark.security
async def test_concurrent_approval_consumption_and_budget_reservation() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    try:
        tid, admin_id, approver_id = await _seed_tenant_users(factory)

        # Seed a real execution so FK constraint holds.
        d1 = await run_demo1_data_quality(factory, tenant_id=tid, user_id=admin_id)
        exec_id = d1["execution_id"]

        # Create & approve one approval record, verify self-approval blocked & race allows only 1!
        args = {"k": "v"}
        async with factory() as session:
            svc = ApprovalService(session, hmac_key=HMAC_KEY)
            req = await svc.request_approval(
                tenant_id=tid,
                execution_id=exec_id,
                node_id="n1",
                tool_name="data.transform_dataset",
                arguments=args,
                requested_by=admin_id,
            )
            with pytest.raises(PolicyViolationError, match="Self-approval"):
                await svc.decide(
                    tenant_id=tid,
                    approval_id=req.id,
                    approver_id=admin_id,
                    approver_role="admin",
                    approve=True,
                )
            await svc.decide(
                tenant_id=tid,
                approval_id=req.id,
                approver_id=approver_id,
                approver_role="approver",
                approve=True,
            )
            app_id = req.id
            await session.commit()

        async def _try_consume() -> bool:
            async with factory() as s:
                try:
                    await ApprovalService(s, hmac_key=HMAC_KEY).verify_and_consume(
                        tenant_id=tid,
                        approval_id=app_id,
                        execution_id=exec_id,
                        node_id="n1",
                        tool_name="data.transform_dataset",
                        arguments=args,
                    )
                    await s.commit()
                    return True
                except PolicyViolationError:
                    await s.rollback()
                    return False

        outcomes = await asyncio.gather(*(_try_consume() for _ in range(5)))
        assert outcomes.count(True) == 1
        assert outcomes.count(False) == 4

        # Expired approval rejected.
        async with factory() as session:
            svc = ApprovalService(session, hmac_key=HMAC_KEY)
            exp_req = await svc.request_approval(
                tenant_id=tid,
                execution_id=exec_id,
                node_id="n2",
                tool_name="data.transform_dataset",
                arguments=args,
                requested_by=admin_id,
            )
            await svc.decide(
                tenant_id=tid,
                approval_id=exp_req.id,
                approver_id=approver_id,
                approver_role="approver",
                approve=True,
            )
            await session.execute(
                update(ApprovalRequest)
                .where(ApprovalRequest.id == exp_req.id)
                .values(expires_at=utc_now() - timedelta(minutes=1))
            )
            await session.commit()
            exp_id = exp_req.id

        async with factory() as session:
            with pytest.raises(PolicyViolationError, match="expired"):
                await ApprovalService(session, hmac_key=HMAC_KEY).verify_and_consume(
                    tenant_id=tid,
                    approval_id=exp_id,
                    execution_id=exec_id,
                    node_id="n2",
                    tool_name="data.transform_dataset",
                    arguments=args,
                )

        # Atomic concurrent budget reservation: limit=100, 5x30 concurrent -> 3 succeed.
        async with factory() as session:
            bm = BudgetManager(session)
            await bm.set_limit(
                tenant_id=tid, execution_id=exec_id, resource_type="tokens", limit_amount=100.0
            )
            await session.commit()

        async def _try_reserve() -> bool:
            async with factory() as s:
                try:
                    await BudgetManager(s).reserve(
                        tenant_id=tid,
                        execution_id=exec_id,
                        resource_type="tokens",
                        amount=30.0,
                    )
                    await s.commit()
                    return True
                except BudgetExceededError:
                    await s.rollback()
                    return False

        b_outcomes = await asyncio.gather(*(_try_reserve() for _ in range(5)))
        assert b_outcomes.count(True) == 3
        assert b_outcomes.count(False) == 2
        async with factory() as session:
            usage = await BudgetManager(session).get_usage(tenant_id=tid, execution_id=exec_id)
            assert usage[0]["used"] == 90.0
            assert usage[0]["remaining"] == 10.0
    finally:
        await engine.dispose()


@pytest.mark.api
@pytest.mark.security
async def test_phase3_api_tools_models_approvals_and_audit() -> None:
    cfg = Settings(
        app_env="test",
        secret_key=SIGNING_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
        auth_rate_limit_per_ip_per_minute=200,
    )
    app = create_app(settings=cfg)
    engine = build_async_engine(DB_URL)
    app.state.db_engine = engine
    app.state.session_factory = build_session_factory(engine)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    try:
        email = f"p3api-{uuid.uuid4().hex[:6]}@example.test"
        await client.post(
            "/api/v1/auth/register",
            json={
                "tenant_name": f"p3api-{uuid.uuid4().hex[:6]}",
                "email": email,
                "password": STRONG_PW,
            },
        )
        tok = (
            await client.post("/api/v1/auth/login", json={"email": email, "password": STRONG_PW})
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        tools = await client.get("/api/v1/tools", headers=headers)
        assert tools.status_code == 200 and len(tools.json()["items"]) == 4

        models = await client.get("/api/v1/models", headers=headers)
        assert models.status_code == 200 and any(
            m["model"] == "qwen3:8b" for m in models.json()["items"]
        )

        audit = await client.get("/api/v1/audit", headers=headers)
        assert audit.status_code == 200 and audit.json()["total"] >= 1

        # Create/list/revoke approval & tool revocation.
        app_list = await client.get("/api/v1/approvals", headers=headers)
        assert app_list.status_code == 200
        rev = await client.post("/api/v1/tools/research.local_corpus/revoke", headers=headers)
        assert rev.status_code == 200 and rev.json()["enabled"] is False
    finally:
        await client.aclose()
        await engine.dispose()
