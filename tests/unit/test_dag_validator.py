"""Unit tests for deterministic DAG validation and strict schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_engine.core.errors import DagValidationError
from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.domain.states import SideEffectClass


@pytest.mark.unit
def test_valid_diamond_dag_waves_and_spec_groups() -> None:
    dag = WorkflowDagSpec(
        workflow_name="diamond-research",
        nodes=[
            DagNodeSpec(node_id="fetch", node_type="tool"),
            DagNodeSpec(
                node_id="branch_b",
                dependencies=["fetch"],
                spec_group_id="synth",
                side_effect_class=SideEffectClass.READ_ONLY,
            ),
            DagNodeSpec(
                node_id="branch_a",
                dependencies=["fetch"],
                spec_group_id="synth",
                side_effect_class=SideEffectClass.SANDBOXED_SIMULATED,
            ),
            DagNodeSpec(node_id="merge", node_type="merge", dependencies=["branch_a", "branch_b"]),
        ],
    )
    result = validate_dag(dag)
    assert result.valid is True
    assert result.node_count == 4
    assert result.edge_count == 4
    assert result.max_depth == 3
    assert result.execution_waves == [["fetch"], ["branch_a", "branch_b"], ["merge"]]
    assert result.topological_order == ["fetch", "branch_a", "branch_b", "merge"]
    assert result.speculation_groups == {"synth": ["branch_a", "branch_b"]}


@pytest.mark.unit
def test_cycle_detection() -> None:
    dag = WorkflowDagSpec(
        workflow_name="cyclic",
        nodes=[
            DagNodeSpec(node_id="a", dependencies=["c"]),
            DagNodeSpec(node_id="b", dependencies=["a"]),
            DagNodeSpec(node_id="c", dependencies=["b"]),
        ],
    )
    with pytest.raises(DagValidationError, match="cycle"):
        validate_dag(dag)


@pytest.mark.unit
def test_self_loop_rejected() -> None:
    dag = WorkflowDagSpec(
        workflow_name="self-loop",
        nodes=[DagNodeSpec(node_id="a", dependencies=["a"])],
    )
    with pytest.raises(DagValidationError, match="self-loop"):
        validate_dag(dag)


@pytest.mark.unit
def test_missing_dependency_rejected() -> None:
    dag = WorkflowDagSpec(
        workflow_name="missing-dep",
        nodes=[DagNodeSpec(node_id="a", dependencies=["does_not_exist"])],
    )
    with pytest.raises(DagValidationError, match="unknown dependency"):
        validate_dag(dag)


@pytest.mark.unit
def test_duplicate_node_ids_rejected() -> None:
    dag = WorkflowDagSpec(
        workflow_name="dup",
        nodes=[DagNodeSpec(node_id="a"), DagNodeSpec(node_id="a")],
    )
    with pytest.raises(DagValidationError, match="duplicate node IDs"):
        validate_dag(dag)


@pytest.mark.unit
@pytest.mark.security
def test_speculation_group_rejects_external_side_effects() -> None:
    dag = WorkflowDagSpec(
        workflow_name="unsafe-spec",
        nodes=[
            DagNodeSpec(
                node_id="email_branch",
                spec_group_id="notify",
                side_effect_class=SideEffectClass.IRREVERSIBLE_EXTERNAL,
            )
        ],
    )
    with pytest.raises(DagValidationError, match="disallowed side-effect class"):
        validate_dag(dag)


@pytest.mark.unit
@pytest.mark.security
def test_dag_resource_bounds_enforced() -> None:
    nodes = [
        DagNodeSpec(node_id=f"n{i}", dependencies=[f"n{i - 1}"] if i > 0 else []) for i in range(6)
    ]
    dag = WorkflowDagSpec(workflow_name="chain", nodes=nodes)

    with pytest.raises(DagValidationError, match="max_nodes"):
        validate_dag(dag, max_nodes=5)

    with pytest.raises(DagValidationError, match="max_depth"):
        validate_dag(dag, max_nodes=10, max_depth=4)


@pytest.mark.unit
@pytest.mark.security
def test_schema_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        WorkflowDagSpec(
            workflow_name="mass-assign",
            nodes=[DagNodeSpec(node_id="a")],
            is_admin=True,  # type: ignore[call-arg]
        )
