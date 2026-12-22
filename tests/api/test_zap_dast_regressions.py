"""Regression tests for findings discovered by active authenticated OWASP ZAP DAST."""

from __future__ import annotations

import secrets

from collections.abc import AsyncIterator

from fastapi.testclient import TestClient

from agent_engine.auth.dependencies import get_db_session
from agent_engine.auth.security import create_access_token
from agent_engine.core.config import Settings
from agent_engine.main import create_app


async def _dummy_session() -> AsyncIterator[None]:
    yield None


def _make_client() -> tuple[TestClient, str]:
    cfg = Settings(
        app_env="test",
        secret_key=secrets.token_hex(32),
        approval_hmac_key=secrets.token_hex(32),
    )
    app = create_app(cfg)
    app.dependency_overrides[get_db_session] = _dummy_session
    tok, _, _ = create_access_token(
        user_id="zap-u",
        tenant_id="zap-t",
        role="admin",
        secret_key=cfg.secret_key,
        ttl_seconds=300,
    )
    return TestClient(app), tok


def test_corp_header_and_nul_query_param_rejection() -> None:
    client, tok = _make_client()
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.headers.get("cross-origin-resource-policy") == "same-origin"

    headers = {"Authorization": f"Bearer {tok}"}
    for path in (
        "/api/v1/approvals?status=%00",
        "/api/v1/executions?status=%00",
        "/api/v1/executions?workflow_id=%00",
    ):
        resp = client.get(path, headers=headers)
        assert resp.status_code == 422, f"{path} returned {resp.status_code}: {resp.text}"
        assert resp.headers.get("cross-origin-resource-policy") == "same-origin"
