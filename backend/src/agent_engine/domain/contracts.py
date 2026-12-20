"""Provider-independent contracts (Protocols) for Phase 2-4 runtime components.

These pure interfaces define transaction boundaries, tenant scoping, ownership,
failure semantics, and concurrency guarantees without coupling to SQLAlchemy,
Redis, Celery, or any specific LLM SDK.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from agent_engine.domain.schemas import (
    ApprovalEnvelope,
    ExecutionEventSchema,
    ToolSpec,
    WorkflowDagSpec,
)
from agent_engine.domain.states import ExecutionState, SideEffectClass


@runtime_checkable
class WorkflowRepository(Protocol):
    """Authoritative persistence contract for versioned workflow definitions.

    All operations MUST scope reads and writes by `tenant_id`.
    """

    async def create_workflow(
        self,
        *,
        tenant_id: str,
        name: str,
        description: str,
        created_by: str,
    ) -> dict[str, Any]: ...

    async def create_version(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        dag: WorkflowDagSpec,
        dag_hash: str,
    ) -> dict[str, Any]: ...

    async def get_workflow_version(
        self,
        *,
        tenant_id: str,
        workflow_version_id: str,
    ) -> dict[str, Any] | None: ...


@runtime_checkable
class ExecutionRepository(Protocol):
    """Authoritative persistence contract for workflow execution records."""

    async def create_execution(
        self,
        *,
        tenant_id: str,
        workflow_version_id: str,
        mode: str,
        root_input: Mapping[str, Any],
        budget_limit: Mapping[str, Any],
        correlation_id: str,
        created_by: str,
        idempotency_key: str,
    ) -> dict[str, Any]: ...

    async def get_execution(
        self,
        *,
        tenant_id: str,
        execution_id: str,
    ) -> dict[str, Any] | None: ...

    async def update_status(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        from_status: ExecutionState,
        to_status: ExecutionState,
    ) -> bool: ...


@runtime_checkable
class TaskAttemptRepository(Protocol):
    """Lease-fenced task attempt persistence contract (INV-04)."""

    async def create_attempt(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        attempt_no: int,
        is_speculative: bool,
        idempotency_key: str,
        spec_group_id: str | None = None,
        branch_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def acquire_lease(
        self,
        *,
        tenant_id: str,
        attempt_id: str,
        worker_id: str,
        lease_expires_at: datetime,
    ) -> int | None:
        """Atomically acquire/renew lease and return strictly increasing fencing_token."""
        ...

    async def transition_with_fence(
        self,
        *,
        tenant_id: str,
        attempt_id: str,
        fencing_token: int,
        from_state: ExecutionState,
        to_state: ExecutionState,
        output: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> bool:
        """Atomically transition state iff fencing_token matches current stored token."""
        ...


@runtime_checkable
class CheckpointRepository(Protocol):
    """Durable checkpoint persistence for crash recovery and selective replay."""

    async def save_checkpoint(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        attempt_id: str,
        state_snapshot_ref: str,
        checksum: str,
    ) -> str: ...

    async def get_latest_checkpoint(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
    ) -> dict[str, Any] | None: ...


@runtime_checkable
class ExecutionEventRepository(Protocol):
    """Append-only event log contract (INV-07; no UPDATE/DELETE operations)."""

    async def append(self, event: ExecutionEventSchema) -> int: ...

    async def list_events(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        after_seq: int = 0,
        limit: int = 100,
    ) -> Sequence[dict[str, Any]]: ...


@runtime_checkable
class SchedulerProtocol(Protocol):
    """Dependency-aware, resource-aware scheduler interface."""

    async def select_ready_nodes(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        max_dispatch: int,
    ) -> Sequence[dict[str, Any]]: ...

    async def cancel_branch_group(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        spec_group_id: str,
        exclude_attempt_id: str,
    ) -> int: ...


@runtime_checkable
class WorkerProtocol(Protocol):
    """Distributed leased worker execution contract."""

    async def execute_attempt(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        attempt_id: str,
        node_id: str,
        fencing_token: int,
        is_speculative: bool,
    ) -> dict[str, Any]: ...


@runtime_checkable
class ToolRegistryProtocol(Protocol):
    """Tool metadata registry and zero-trust execution lookup."""

    def register(self, spec: ToolSpec) -> None: ...

    def get_spec(self, tool_name: str) -> ToolSpec | None: ...

    def list_specs(self) -> Sequence[ToolSpec]: ...


@runtime_checkable
class LLMProviderProtocol(Protocol):
    """Provider-independent LLM adapter interface (ADR-0007)."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    @property
    def capabilities(self) -> Mapping[str, Any]: ...

    async def generate_structured(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
        seed: int | None = None,
        timeout_seconds: float = 30.0,
    ) -> dict[str, Any]: ...


@runtime_checkable
class TransactionCoordinatorProtocol(Protocol):
    """Authoritative OCC commit, branch winner selection, and saga compensation coordinator."""

    async def commit_attempt(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        attempt_id: str,
        fencing_token: int,
        expected_read_versions: Mapping[str, int],
        write_set: Mapping[str, Any],
        approval: ApprovalEnvelope | None = None,
    ) -> dict[str, Any]: ...

    async def compensate_execution(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        reason: str,
    ) -> dict[str, Any]: ...


@runtime_checkable
class AuthorizationPolicyProtocol(Protocol):
    """Programmatic RBAC, tenant, and tool side-effect authorization (never LLM-delegated)."""

    def authorize_tool_call(
        self,
        *,
        tenant_id: str,
        actor_role: str,
        state: ExecutionState,
        is_speculative: bool,
        tool_name: str,
        side_effect_class: SideEffectClass,
        canonical_args_sha256: str,
        approval: ApprovalEnvelope | None = None,
    ) -> None: ...


@runtime_checkable
class BudgetManagerProtocol(Protocol):
    """Enforces token, cost, latency, recursion, tool-call, and VRAM slot budgets."""

    async def check_and_reserve(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        resource_type: str,
        amount: float,
    ) -> bool: ...

    async def record_actual(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        attempt_id: str,
        resource_type: str,
        amount: float,
        metadata: Mapping[str, Any] | None = None,
    ) -> None: ...
