"""Unit and security tests for structured JSON logging and secret redaction."""

from __future__ import annotations

import json
import logging

import pytest

from agent_engine.core.logging import (
    REDACTED,
    StructuredJsonFormatter,
    correlation_id_ctx,
    redact_string,
    redact_value,
)


@pytest.mark.unit
@pytest.mark.security
def test_redact_value_scrubs_sensitive_keys_recursively() -> None:
    payload = {
        "user": "alice",
        "password": "super-secret-password",
        "nested": {
            "Authorization": "Bearer abc123def456ghi789",
            "api_key": "sk-1234567890abcdef1234",
            "note": "safe-value",
        },
        "items": [{"session_token": "tok_xyz"}],
    }
    redacted = redact_value(payload)
    assert redacted["user"] == "alice"
    assert redacted["password"] == REDACTED
    assert redacted["nested"]["Authorization"] == REDACTED
    assert redacted["nested"]["api_key"] == REDACTED
    assert redacted["nested"]["note"] == "safe-value"
    assert redacted["items"][0]["session_token"] == REDACTED


@pytest.mark.unit
@pytest.mark.security
def test_redact_string_scrubs_bearer_and_dsn_secrets() -> None:
    raw = (
        "header Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig "
        "db=postgresql+psycopg://app:MyDbPass99@localhost:5432/engine "
        "redis=redis://:MyRedisPass88@redis:6379/0 "
        "key=sk-proj_1234567890abcdef"
    )
    cleaned = redact_string(raw)
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "MyDbPass99" not in cleaned
    assert "MyRedisPass88" not in cleaned
    assert "sk-proj_1234567890abcdef" not in cleaned
    assert REDACTED in cleaned


@pytest.mark.unit
def test_json_formatter_includes_correlation_id_and_redacts_extras() -> None:
    formatter = StructuredJsonFormatter()
    token = correlation_id_ctx.set("req-12345")
    try:
        record = logging.LogRecord(
            name="agent_engine.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Tool invoked with Bearer supersecretvalue123",
            args=(),
            exc_info=None,
        )
        record.api_secret = "never-log-me"
        record.node_id = "node_a"
        parsed = json.loads(formatter.format(record))
    finally:
        correlation_id_ctx.reset(token)

    assert parsed["correlation_id"] == "req-12345"
    assert "supersecretvalue123" not in parsed["message"]
    assert parsed["context"]["api_secret"] == REDACTED
    assert parsed["context"]["node_id"] == "node_a"
