"""Typed, fail-closed application configuration via Pydantic Settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["dev", "test", "prod"]
LogFormat = Literal["json", "console"]

_INSECURE_PLACEHOLDER_MARKERS = ("change_me", "changeme", "default", "secret", "example")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: AppEnv = "dev"
    app_name: str = "Agentic AI Execution Engine"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: LogFormat = "json"

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    secret_key: str = Field(default="", repr=False)
    approval_hmac_key: str = Field(default="", repr=False)
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024, le=10_485_760)

    # Authoritative state & coordination (Phase 2+)
    database_url: str = Field(default="", repr=False)
    redis_url: str = Field(default="", repr=False)
    jwt_access_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    jwt_refresh_ttl_seconds: int = Field(default=604_800, ge=300, le=2_592_000)
    max_login_failures: int = Field(default=5, ge=3, le=20)
    login_lockout_seconds: int = Field(default=300, ge=30, le=3600)
    auth_rate_limit_per_ip_per_minute: int = Field(default=30, ge=5, le=1000)
    auth_rate_limit_per_account_per_minute: int = Field(default=10, ge=3, le=200)
    # Comma-separated CIDRs allowed to supply X-Forwarded-For (empty = ignore forwarding headers).
    trusted_proxy_cidrs: str = ""
    readiness_check_timeout_seconds: float = Field(default=2.0, ge=0.2, le=10.0)

    # DAG & execution safety bounds
    dag_max_nodes: int = Field(default=200, ge=1, le=5000)
    dag_max_edges: int = Field(default=500, ge=0, le=20_000)
    dag_max_depth: int = Field(default=50, ge=1, le=500)
    max_concurrent_executions_per_tenant: int = Field(default=10, ge=1, le=200)
    max_concurrent_tasks: int = Field(default=8, ge=1, le=128)
    max_task_attempts: int = Field(default=5, ge=1, le=20)
    max_execution_duration_seconds: int = Field(default=600, ge=10, le=86_400)
    max_queue_depth: int = Field(default=1000, ge=10, le=100_000)
    max_stored_output_bytes: int = Field(default=262_144, ge=1024, le=10_485_760)
    default_lease_seconds: int = Field(default=30, ge=5, le=600)

    # Feature flags (safe defaults: disabled until respective phase is implemented)
    speculation_enabled: bool = False
    speculation_max_branches: int = Field(default=3, ge=1, le=16)
    enable_code_execution_sandbox: bool = False
    allow_test_providers: bool = False
    llm_provider: Literal["disabled", "ollama"] = "disabled"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_default_model: str = "qwen3:8b"
    llm_max_concurrent_local: int = Field(default=1, ge=1, le=8)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _validate_origins_format(cls, value: str) -> str:
        origins = [item.strip() for item in value.split(",") if item.strip()]
        for origin in origins:
            if origin != "*" and not (
                origin.startswith("http://") or origin.startswith("https://")
            ):
                raise ValueError(f"Invalid CORS origin scheme: {origin!r}")
        return ",".join(origins)

    @property
    def cors_origins_list(self) -> list[str]:
        if not self.cors_allowed_origins:
            return []
        return [item.strip() for item in self.cors_allowed_origins.split(",") if item.strip()]

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> Settings:
        if self.app_env == "prod":
            if self.debug:
                raise ValueError("DEBUG must be false when APP_ENV=prod.")
            if "*" in self.cors_origins_list:
                raise ValueError("Wildcard CORS origins are prohibited when APP_ENV=prod.")
            for origin in self.cors_origins_list:
                parsed = urlparse(origin)
                if parsed.scheme != "https" and (parsed.hostname or "") not in _LOOPBACK_HOSTS:
                    raise ValueError(f"Non-loopback CORS origin must use HTTPS in prod: {origin!r}")
            if not _is_strong_secret(self.secret_key):
                raise ValueError(
                    "SECRET_KEY must be a strong non-placeholder value "
                    "(>= 32 chars, >= 12 distinct chars) in prod."
                )
            if not _is_strong_secret(self.approval_hmac_key):
                raise ValueError(
                    "APPROVAL_HMAC_KEY must be a strong non-placeholder value "
                    "(>= 32 chars, >= 12 distinct chars) in prod."
                )
            if self.secret_key == self.approval_hmac_key:
                raise ValueError("SECRET_KEY and APPROVAL_HMAC_KEY must be distinct in prod.")
            if self.allow_test_providers:
                raise ValueError("ALLOW_TEST_PROVIDERS must be false when APP_ENV=prod.")
            if self.enable_code_execution_sandbox:
                raise ValueError(
                    "ENABLE_CODE_EXECUTION_SANDBOX cannot be enabled before Phase 3/4 hardening."
                )
        return self


def _looks_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _INSECURE_PLACEHOLDER_MARKERS)


def _is_strong_secret(value: str) -> bool:
    return len(value) >= 32 and len(set(value)) >= 12 and not _looks_placeholder(value)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings instance."""
    return Settings()
