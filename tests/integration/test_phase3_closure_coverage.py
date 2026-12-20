"""Phase 3 closure tests: /api/v1/workflows/plan, approval security, budgets & edge paths."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.service import AuthService
from agent_engine.budgets.manager import BudgetExceededError, BudgetManager
from agent_engine.core.config import Settings
from agent_engine.core.errors import PolicyViolationError
from agent_engine.llm.provider import (
    InferenceResult,
    LLMProvider,
    ModelCapabilities,
    TokenUsage,
)
from agent_engine.main import create_app
from agent_engine.security.approval import ApprovalService
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import (
    ApprovalRequest,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)

DB_URL = os.environ.get("TEST_DATABASE_URL", "")
HMAC_KEY = "test-hmac-key-for-phase3-closure-verification-only-123456"
SECRET_KEY = "test-secret-key-for-phase3-closure-verification-only-654321"

pytestmark = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")


class _PlannerStub(LLMProvider):
    provider_name = "stub"
    model_name = "stub-planner-1"

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self._caps = ModelCapabilities(
            provider="stub",
            model="stub-planner-1",
            structured_output=True,
            tool_calling=True,
            is_local=True,
        )

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._caps

    async def check_available(self) -> bool:
        return True

    async def generate_with_tools(
        self,
        *,
        prompt: str,
        tools: list[dict[str, Any]],
        system_prompt: str = "",
        seed: int | None = None,
        max_output_tokens: int = 2048,
        timeout_seconds: float = 30.0,
    ) -> InferenceResult:
        return InferenceResult(
            provider=self.provider_name,
            model=self.model_name,
            content="{}",
            parsed_json=self._payload,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, latency_ms=1.0),
        )

    async def generate_structured(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
        system_prompt: str = "",
        seed: int | None = None,
        max_output_tokens: int = 2048,
        timeout_seconds: float = 30.0,
    ) -> InferenceResult:
        return InferenceResult(
            provider=self.provider_name,
            model=self.model_name,
            content="{}",
            parsed_json=self._payload,
            usage=TokenUsage(prompt_tokens=40, completion_tokens=60, latency_ms=12.5),
        )


def _settings(llm_provider: str = "disabled") -> Settings:
    return Settings(
        app_env="test",
        secret_key=SECRET_KEY,
        approval_hmac_key=HMAC_KEY,
        database_url=DB_URL,
        redis_url="",
        allow_test_providers=True,
        llm_provider=llm_provider,  # type: ignore[arg-type]
    )


async def _seed_tenant_users(
    factory: Any,
) -> tuple[str, str, str, str, str, str]:
    suffix = uuid4().hex[:8]
    op_email = f"op-{suffix}@test.local"
    app_email = f"app-{suffix}@test.local"
    pw = "StrongTest!Pass123"
    cfg = _settings("disabled")
    async with factory() as session:
        svc = AuthService(session, cfg)
        tenant, admin, _ = await svc.register_tenant_admin(
            tenant_name=f"Tenant {suffix}",
            email=f"adm-{suffix}@test.local",
            password=pw,
        )
        op_user, _ = await svc.provision_member(
            tenant_id=tenant.id,
            actor_id=admin.id,
            actor_role="admin",
            email=op_email,
            password=pw,
            role_name=RoleName.OPERATOR,
        )
        app_user, _ = await svc.provision_member(
            tenant_id=tenant.id,
            actor_id=admin.id,
            actor_role="admin",
            email=app_email,
            password=pw,
            role_name=RoleName.APPROVER,
        )
        await session.commit()
    return tenant.id, op_email, app_email, pw, op_user.id, app_user.id


@pytest.mark.integration
@pytest.mark.security
async def test_workflows_plan_endpoint_fail_closed_and_provenance() -> None:
    app = create_app(_settings("disabled"))
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    app.state.db_engine = engine
    app.state.session_factory = factory
    try:
        _tid, op_email, _, pw, _, _ = await _seed_tenant_users(factory)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": op_email, "password": pw},
                )
            ).json()["access_token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            # Fail closed with 503 when LLM provider is disabled.
            r503 = await ac.post(
                "/api/v1/workflows/plan",
                json={"objective": "Inspect sample dataset anomalies"},
                headers=hdr,
            )
            assert r503.status_code == 503

            # Wire stub provider and verify accepted plan with provenance metadata.
            app.state.llm_provider = _PlannerStub(
                {
                    "workflow_name": "planned_dq",
                    "nodes": [
                        {
                            "node_id": "inspect_1",
                            "tool_name": "data.inspect_schema",
                            "side_effect_class": "read_only",
                            "dependencies": [],
                        }
                    ],
                }
            )
            r200 = await ac.post(
                "/api/v1/workflows/plan",
                json={"objective": "Inspect schema of authorized dataset"},
                headers=hdr,
            )
            assert r200.status_code == 200
            body = r200.json()
            assert body["accepted"] is True
            assert body["dag_hash"] is not None
            assert body["total_tokens"] == 100
            assert body["revisions"][0]["provider"] == "stub"
            assert body["revisions"][0]["prompt_version"] == "planner-v1.0.0"
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.security
async def test_approval_tamper_self_approval_revoke_and_budget_lifecycle() -> None:
    engine = build_async_engine(DB_URL)
    factory = build_session_factory(engine)
    suffix = uuid4().hex[:8]
    exec_id = str(uuid4())
    try:
        tid, _, _, _, u1_id, u2_id = await _seed_tenant_users(factory)
        tid_other, _, _, _, _, _ = await _seed_tenant_users(factory)
        async with factory() as session:
            wf = Workflow(tenant_id=tid, name=f"wf-{suffix}", created_by=u1_id)
            session.add(wf)
            await session.flush()
            wv = WorkflowVersion(
                tenant_id=tid,
                workflow_id=wf.id,
                version_number=1,
                dag_hash="h" * 64,
                dag_json={"workflow_name": "w", "nodes": [{"node_id": "n1"}]},
                created_by=u1_id,
            )
            session.add(wv)
            await session.flush()
            session.add(
                WorkflowExecution(
                    id=exec_id,
                    tenant_id=tid,
                    workflow_id=wf.id,
                    workflow_version_id=wv.id,
                    mode="parallel",
                    status="running",
                    correlation_id=f"cid-{suffix}",
                    idempotency_key=f"ik-{suffix}",
                    created_by=u1_id,
                )
            )
            await session.commit()

        # 1. Self-approval rejected; approver role required.
        async with factory() as session:
            svc = ApprovalService(session, hmac_key=HMAC_KEY)
            req = await svc.request_approval(
                tenant_id=tid,
                execution_id=exec_id,
                node_id="n1",
                tool_name="data.transform_dataset",
                arguments={"target": "orders"},
                requested_by=u1_id,
            )
            await session.commit()
            req_id = req.id

        async with factory() as session:
            svc = ApprovalService(session, hmac_key=HMAC_KEY)
            with pytest.raises(PolicyViolationError, match="Self-approval"):
                await svc.decide(
                    tenant_id=tid,
                    approval_id=req_id,
                    approver_id=u1_id,
                    approver_role="approver",
                    approve=True,
                )
            with pytest.raises(LookupError):
                await svc.decide(
                    tenant_id=tid_other,
                    approval_id=req_id,
                    approver_id=u2_id,
                    approver_role="approver",
                    approve=True,
                )
            # Approve legitimately, then tamper HMAC in DB and assert verify_and_consume blocks it.
            await svc.decide(
                tenant_id=tid,
                approval_id=req_id,
                approver_id=u2_id,
                approver_role="approver",
                approve=True,
            )
            await session.commit()

        async with factory() as session:
            await session.execute(
                update(ApprovalRequest)
                .where(ApprovalRequest.id == req_id)
                .values(hmac_binding="0" * 64)
            )
            await session.commit()

        async with factory() as session:
            with pytest.raises(PolicyViolationError, match="HMAC"):
                await ApprovalService(session, hmac_key=HMAC_KEY).verify_and_consume(
                    tenant_id=tid,
                    approval_id=req_id,
                    execution_id=exec_id,
                    node_id="n1",
                    tool_name="data.transform_dataset",
                    arguments={"target": "orders"},
                )

        # 2. Revocation prevents consumption.
        async with factory() as session:
            svc = ApprovalService(session, hmac_key=HMAC_KEY)
            r2 = await svc.request_approval(
                tenant_id=tid,
                execution_id=exec_id,
                node_id="n1",
                tool_name="data.transform_dataset",
                arguments={"target": "invoices"},
                requested_by=u1_id,
            )
            await svc.decide(
                tenant_id=tid,
                approval_id=r2.id,
                approver_id=u2_id,
                approver_role="approver",
                approve=True,
            )
            await svc.revoke(tenant_id=tid, approval_id=r2.id, actor_id=u2_id)
            await session.commit()
            r2_id = r2.id

        async with factory() as session:
            with pytest.raises(PolicyViolationError):
                await ApprovalService(session, hmac_key=HMAC_KEY).verify_and_consume(
                    tenant_id=tid,
                    approval_id=r2_id,
                    execution_id=exec_id,
                    node_id="n1",
                    tool_name="data.transform_dataset",
                    arguments={"target": "invoices"},
                )

        # 3. BudgetManager update/reserve/get_usage lifecycle + non-existent budget error.
        async with factory() as session:
            bm = BudgetManager(session)
            await bm.set_limit(
                tenant_id=tid, execution_id=exec_id, resource_type="cost_usd", limit_amount=50.0
            )
            await bm.set_limit(
                tenant_id=tid, execution_id=exec_id, resource_type="cost_usd", limit_amount=20.0
            )
            rem = await bm.reserve(
                tenant_id=tid, execution_id=exec_id, resource_type="cost_usd", amount=15.0
            )
            assert rem == pytest.approx(5.0)
            usage = await bm.get_usage(tenant_id=tid, execution_id=exec_id)
            assert usage[0]["used"] == pytest.approx(15.0)
            with pytest.raises(BudgetExceededError):
                await bm.reserve(
                    tenant_id=tid, execution_id=exec_id, resource_type="cost_usd", amount=10.0
                )
            with pytest.raises(BudgetExceededError):
                await bm.reserve(
                    tenant_id=tid, execution_id=exec_id, resource_type="unknown", amount=1.0
                )
            await session.commit()
        _ = utc_now()
    finally:
        await engine.dispose()
