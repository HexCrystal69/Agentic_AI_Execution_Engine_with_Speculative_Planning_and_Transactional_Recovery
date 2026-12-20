"""API contract, security header, correlation ID, and validation tests for Phase 0."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.mark.api
def test_health_live_and_ready(client: TestClient) -> None:
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["phase"] == "1-foundations"
    assert body["dependencies"]["postgres"] == "not_configured_in_phase_1"


@pytest.mark.api
@pytest.mark.security
def test_security_headers_and_correlation_id_sanitization(client: TestClient) -> None:
    resp = client.get("/health/live", headers={"X-Correlation-ID": "trace-abc-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Correlation-ID"] == "trace-abc-123"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert resp.headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in resp.headers["Content-Security-Policy"]

    # Reject invalid/injection-like correlation IDs and replace with UUID4.
    bad_resp = client.get("/health/live", headers={"X-Correlation-ID": "bad id; <script>"})
    assert bad_resp.status_code == 200
    assert bad_resp.headers["X-Correlation-ID"] != "bad id; <script>"
    assert len(bad_resp.headers["X-Correlation-ID"]) == 36


@pytest.mark.api
def test_meta_returns_eleven_state_machine(client: TestClient) -> None:
    resp = client.get("/api/v1/meta")
    assert resp.status_code == 200
    body = resp.json()
    assert body["schema_version"] == "1.0.0"
    assert len(body["state_machine"]["states"]) == 11


@pytest.mark.api
def test_validate_workflow_endpoint_accepts_valid_and_rejects_cyclic_dag(
    client: TestClient,
) -> None:
    valid_payload = {
        "workflow_name": "smoke-workflow",
        "nodes": [
            {"node_id": "start", "node_type": "tool"},
            {"node_id": "end", "node_type": "merge", "dependencies": ["start"]},
        ],
    }
    ok = client.post("/api/v1/workflows/validate", json=valid_payload)
    assert ok.status_code == 200
    assert ok.json()["valid"] is True
    assert ok.json()["execution_waves"] == [["start"], ["end"]]

    cyclic_payload = {
        "workflow_name": "cycle-workflow",
        "nodes": [
            {"node_id": "a", "dependencies": ["b"]},
            {"node_id": "b", "dependencies": ["a"]},
        ],
    }
    err = client.post("/api/v1/workflows/validate", json=cyclic_payload)
    assert err.status_code == 422
    assert err.json()["code"] == "DAG_VALIDATION_ERROR"


@pytest.mark.api
@pytest.mark.security
def test_validate_endpoint_rejects_unknown_fields_and_oversized_content_length(
    client: TestClient,
) -> None:
    unknown_field = client.post(
        "/api/v1/workflows/validate",
        json={"workflow_name": "x", "nodes": [{"node_id": "a"}], "injected": True},
    )
    assert unknown_field.status_code == 422
    assert unknown_field.json()["code"] == "REQUEST_VALIDATION_ERROR"

    oversized = client.post(
        "/api/v1/workflows/validate",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "99999999"},
    )
    assert oversized.status_code == 413
    assert oversized.json()["code"] == "PAYLOAD_TOO_LARGE"
