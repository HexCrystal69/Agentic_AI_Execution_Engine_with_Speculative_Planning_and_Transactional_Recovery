"""Standardized error hierarchy and versioned API error envelopes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_engine import SCHEMA_VERSION


class ErrorEnvelope(BaseModel):
    """RFC 7807-inspired safe API error response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=512)
    correlation_id: str | None = None
    details: list[dict[str, Any]] = Field(default_factory=list)


class EngineError(Exception):
    """Base domain exception with machine-readable code and HTTP status."""

    code: str = "ENGINE_ERROR"
    status_code: int = 500

    def __init__(self, message: str, *, details: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []


class InvalidStateTransitionError(EngineError):
    """Raised when a task or branch attempts an illegal state machine transition."""

    code = "INVALID_STATE_TRANSITION"
    status_code = 409


class DagValidationError(EngineError):
    """Raised when a workflow DAG violates structural, cycle, or resource constraints."""

    code = "DAG_VALIDATION_ERROR"
    status_code = 422


class PolicyViolationError(EngineError):
    """Raised when an operation violates a programmatic security or side-effect policy."""

    code = "POLICY_VIOLATION"
    status_code = 403


class ConflictError(EngineError):
    """Raised on OCC version mismatch, stale fencing token, or concurrent state conflict."""

    code = "CONFLICT"
    status_code = 409
