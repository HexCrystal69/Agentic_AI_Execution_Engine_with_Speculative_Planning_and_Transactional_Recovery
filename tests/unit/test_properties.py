"""Property-based tests for DAG ordering, determinism, and state invariants."""

from __future__ import annotations

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from agent_engine.domain.dag import validate_dag  # noqa: E402
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec  # noqa: E402
from agent_engine.domain.states import (  # noqa: E402
    STRICT_TERMINAL_STATES,
    ExecutionState,
    can_transition,
)


@pytest.mark.unit
@given(
    n=st.integers(min_value=1, max_value=15),
    edge_bits=st.lists(st.tuples(st.integers(0, 14), st.integers(0, 14)), max_size=30),
    seed=st.integers(min_value=0, max_value=10_000),
)
@settings(max_examples=75, deadline=None)
def test_random_acyclic_dag_respects_topological_invariants(
    n: int,
    edge_bits: list[tuple[int, int]],
    seed: int,
) -> None:
    """Any strictly forward-indexed DAG validates deterministically and respects all edges."""
    deps_by_idx: dict[int, set[int]] = {i: set() for i in range(n)}
    for u, v in edge_bits:
        a, b = u % n, v % n
        if a < b:
            deps_by_idx[b].add(a)

    nodes = [
        DagNodeSpec(node_id=f"n{i:02d}", dependencies=sorted(f"n{d:02d}" for d in deps_by_idx[i]))
        for i in range(n)
    ]
    res1 = validate_dag(WorkflowDagSpec(workflow_name=f"pbt-{seed}", nodes=nodes))
    res2 = validate_dag(WorkflowDagSpec(workflow_name=f"pbt-{seed}", nodes=list(reversed(nodes))))

    assert res1.topological_order == res2.topological_order
    assert res1.execution_waves == res2.execution_waves
    pos = {nid: idx for idx, nid in enumerate(res1.topological_order)}
    for i in range(n):
        for d in deps_by_idx[i]:
            assert pos[f"n{d:02d}"] < pos[f"n{i:02d}"]


@pytest.mark.unit
@given(
    src=st.sampled_from(list(ExecutionState)),
    dst=st.sampled_from(list(ExecutionState)),
)
@settings(max_examples=121, deadline=None)
def test_terminal_states_never_transition_out(src: ExecutionState, dst: ExecutionState) -> None:
    if src in STRICT_TERMINAL_STATES:
        assert not can_transition(src, dst)
