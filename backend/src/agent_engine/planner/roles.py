"""Clearly separated agent roles with explicit contracts, permissions, and deterministic checks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import DagValidationResult, WorkflowDagSpec
from agent_engine.tools.registry import ZeroTrustToolRegistry


class AgentRole(str, Enum):
    PLANNER = "planner"
    EXECUTOR = "executor"
    VALIDATOR = "validator"
    REPLANNER = "replanner"


@dataclass(frozen=True)
class RoleProfile:
    role: AgentRole
    can_invoke_tools: bool
    allowed_side_effects: frozenset[str]
    max_token_budget: int
    description: str


ROLE_PROFILES: dict[AgentRole, RoleProfile] = {
    AgentRole.PLANNER: RoleProfile(
        role=AgentRole.PLANNER,
        can_invoke_tools=False,
        allowed_side_effects=frozenset(),
        max_token_budget=4096,
        description="Converts untrusted natural-language objectives into typed candidate DAGs.",
    ),
    AgentRole.EXECUTOR: RoleProfile(
        role=AgentRole.EXECUTOR,
        can_invoke_tools=True,
        allowed_side_effects=frozenset({"read_only", "sandboxed_simulated", "local_db_mutation"}),
        max_token_budget=8192,
        description="Executes authorized nodes solely through the Zero-Trust Tool Gateway.",
    ),
    AgentRole.VALIDATOR: RoleProfile(
        role=AgentRole.VALIDATOR,
        can_invoke_tools=False,
        allowed_side_effects=frozenset(),
        max_token_budget=2048,
        description="Validates outputs and DAGs deterministically before commit.",
    ),
    AgentRole.REPLANNER: RoleProfile(
        role=AgentRole.REPLANNER,
        can_invoke_tools=False,
        allowed_side_effects=frozenset(),
        max_token_budget=4096,
        description="Produces bounded revised DAGs preserving already-committed tasks.",
    ),
}


def deterministic_validate_plan(
    dag: WorkflowDagSpec,
    registry: ZeroTrustToolRegistry,
    *,
    tenant_id: str,
    max_nodes: int = 50,
    max_edges: int = 150,
    max_depth: int = 20,
    max_spec_branches: int = 3,
) -> tuple[DagValidationResult, list[str]]:
    """Validator role: check DAG structure, bounds, and allowlisted tools deterministically."""
    result = validate_dag(
        dag,
        max_nodes=max_nodes,
        max_edges=max_edges,
        max_depth=max_depth,
        max_spec_branches=max_spec_branches,
    )
    errors: list[str] = []
    for node in dag.nodes:
        if node.tool_name is None:
            continue
        spec = registry.get(node.tool_name, tenant_id=tenant_id)
        if spec is None or not spec.enabled:
            errors.append(f"Node '{node.node_id}' references unavailable tool '{node.tool_name}'.")
            continue
        # Server policy overrides LLM-supplied side-effect metadata.
        if node.side_effect_class != spec.side_effect_class:
            errors.append(
                f"Node '{node.node_id}' side_effect_class '{node.side_effect_class.value}' "
                f"mismatches trusted tool class '{spec.side_effect_class.value}'."
            )
    return result, errors


def validate_task_output_contract(output: dict[str, Any], required_keys: list[str]) -> list[str]:
    """Deterministic output contract check."""
    return [f"Missing required output key '{k}'." for k in required_keys if k not in output]
