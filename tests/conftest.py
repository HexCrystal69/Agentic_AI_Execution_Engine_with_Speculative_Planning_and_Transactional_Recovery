"""Shared pytest fixtures for Phase 0 verification."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent_engine.core.config import Settings
from agent_engine.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        debug=False,
        cors_allowed_origins="http://localhost:5173",
        max_request_body_bytes=16_384,
        dag_max_nodes=50,
        dag_max_edges=100,
        dag_max_depth=20,
    )


@pytest.fixture
def client(test_settings: Settings) -> TestClient:
    app = create_app(settings=test_settings)
    return TestClient(app, raise_server_exceptions=False)
