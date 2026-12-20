"""Unit tests for fail-closed application configuration."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_engine.core.config import Settings

STRONG_KEY_A = "x9K2mP7qR4tV8wZ1bN6cF3hJ5lM0yQ2sU4vW7xZ9aB1c"
STRONG_KEY_B = "p4L8nR2vX6zB0dF3hJ7kM1qS5uW9yA3cE7gI1kM5oQ9s"


@pytest.mark.unit
def test_prod_rejects_debug_true() -> None:
    with pytest.raises(ValidationError, match="DEBUG must be false"):
        Settings(
            app_env="prod",
            debug=True,
            secret_key=STRONG_KEY_A,
            approval_hmac_key=STRONG_KEY_B,
            cors_allowed_origins="https://app.internal",
        )


@pytest.mark.unit
def test_prod_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(
            app_env="prod",
            debug=False,
            secret_key=STRONG_KEY_A,
            approval_hmac_key=STRONG_KEY_B,
            cors_allowed_origins="*",
        )


@pytest.mark.unit
def test_prod_rejects_short_or_placeholder_secrets() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(
            app_env="prod",
            debug=False,
            secret_key="too-short",
            approval_hmac_key=STRONG_KEY_B,
            cors_allowed_origins="https://app.internal",
        )

    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(
            app_env="prod",
            debug=False,
            secret_key="CHANGE_ME_12345678901234567890123456789012",
            approval_hmac_key=STRONG_KEY_B,
            cors_allowed_origins="https://app.internal",
        )


@pytest.mark.unit
def test_prod_rejects_code_execution_sandbox() -> None:
    with pytest.raises(ValidationError, match="ENABLE_CODE_EXECUTION_SANDBOX"):
        Settings(
            app_env="prod",
            debug=False,
            secret_key=STRONG_KEY_A,
            approval_hmac_key=STRONG_KEY_B,
            cors_allowed_origins="https://app.internal",
            enable_code_execution_sandbox=True,
        )


@pytest.mark.unit
def test_prod_accepts_hardened_settings() -> None:
    cfg = Settings(
        app_env="prod",
        debug=False,
        secret_key=STRONG_KEY_A,
        approval_hmac_key=STRONG_KEY_B,
        cors_allowed_origins="https://app.internal",
    )
    assert cfg.app_env == "prod"
    assert cfg.cors_origins_list == ["https://app.internal"]
    assert cfg.speculation_enabled is False
    assert cfg.enable_code_execution_sandbox is False


@pytest.mark.unit
def test_invalid_cors_scheme_rejected() -> None:
    with pytest.raises(ValidationError, match="Invalid CORS origin scheme"):
        Settings(cors_allowed_origins="javascript:alert(1)")
