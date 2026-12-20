"""Versioned strict Pydantic v2 contracts for workflows, tools, executions, and approvals."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_engine import SCHEMA_VERSION
from agent_engine.domain.states import ExecutionState, SideEffectClass

Identifier = str


class StrictModel(BaseModel):
    """Base DTO rejecting unknown fields (anti mass-assignment / BOPLA)."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ToolSpec(StrictModel):
    """Declared tool metadata and safety classification."""

    schema_version: str = SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=1024)
    side_effect_class: SideEffectClass = SideEffectClass.READ_ONLY
    supports_idempotency: bool = False
    compensation_tool: str | None = Field(default=None, max_length=128)
    requires_approval: bool = False


class DagNodeSpec(StrictModel):
    """Typed node inside a workflow DAG definition."""

    node_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")
    node_type: Literal["llm", "tool", "validation", "approval_gate", "transform", "merge"] = "tool"
    tool_name: str | None = Field(default=None, max_length=128)
    side_effect_class: SideEffectClass = SideEffectClass.READ_ONLY
    dependencies: list[str] = Field(default_factory=list, max_length=64)
    spec_group_id: str | None = Field(default=None, max_length=128)
    priority: int = Field(default=0, ge=-100, le=100)
    timeout_seconds: int = Field(default=30, ge=1, le=3600)
    max_retries: int = Field(default=2, ge=0, le=10)
    read_keys: list[str] = Field(default_factory=list, max_length=64)
    write_keys: list[str] = Field(default_factory=list, max_length=64)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowDagSpec(StrictModel):
    """Versioned workflow DAG definition submitted for validation or execution."""

    schema_version: str = SCHEMA_VERSION
    workflow_name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2048)
    nodes: list[DagNodeSpec] = Field(min_length=1, max_length=5000)


class DagValidationResult(StrictModel):
    """Result returned by deterministic DAG validation."""

    schema_version: str = SCHEMA_VERSION
    valid: bool
    node_count: int = Field(ge=0)
    edge_count: int = Field(ge=0)
    max_depth: int = Field(ge=0)
    topological_order: list[str]
    execution_waves: list[list[str]]
    speculation_groups: dict[str, list[str]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ExecutionEventSchema(StrictModel):
    """Versioned append-only event record contract."""

    schema_version: str = SCHEMA_VERSION
    event_type: str = Field(min_length=1, max_length=96)
    execution_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    node_id: str | None = Field(default=None, max_length=128)
    attempt_id: str | None = Field(default=None, max_length=128)
    from_state: ExecutionState | None = None
    to_state: ExecutionState | None = None
    correlation_id: str | None = Field(default=None, max_length=128)
    timestamp: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class ApprovalEnvelope(StrictModel):
    """Immutable approval binding contract (INV-08)."""

    schema_version: str = SCHEMA_VERSION
    approval_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    execution_id: str = Field(min_length=1, max_length=128)
    node_id: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=128)
    args_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    requested_by: str = Field(min_length=1, max_length=128)
    expires_at: datetime
    hmac_binding: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
