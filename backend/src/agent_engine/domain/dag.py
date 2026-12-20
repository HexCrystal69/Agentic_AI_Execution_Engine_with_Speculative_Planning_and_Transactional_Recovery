"""Deterministic structural DAG validator using Kahn's topological sort algorithm.

Computational complexity:
  Time:  O(V log V + E) due to sorted wave ordering for deterministic output.
  Space: O(V + E).
"""

from __future__ import annotations

from collections import defaultdict

from agent_engine.core.errors import DagValidationError
from agent_engine.domain.schemas import DagValidationResult, WorkflowDagSpec
from agent_engine.domain.states import SPECULATIVE_ALLOWED_SIDE_EFFECTS


def validate_dag(
    dag: WorkflowDagSpec,
    *,
    max_nodes: int = 200,
    max_edges: int = 500,
    max_depth: int = 50,
    max_spec_branches: int = 16,
) -> DagValidationResult:
    """Validate uniqueness, dependencies, cycles, resource bounds, and speculation safety.

    Returns a deterministic topological order and parallel execution waves.
    Raises DagValidationError on any structural or safety bound violation.
    """
    if len(dag.nodes) > max_nodes:
        raise DagValidationError(
            f"DAG exceeds max_nodes limit ({len(dag.nodes)} > {max_nodes}).",
            details=[{"limit": "max_nodes", "actual": len(dag.nodes), "max": max_nodes}],
        )

    nodes_by_id: dict[str, int] = {}
    spec_group_by_node: dict[str, str] = {}
    duplicates: list[str] = []
    for idx, node in enumerate(dag.nodes):
        if node.node_id in nodes_by_id:
            duplicates.append(node.node_id)
        else:
            nodes_by_id[node.node_id] = idx
            if node.spec_group_id:
                spec_group_by_node[node.node_id] = node.spec_group_id

    if duplicates:
        raise DagValidationError(
            "DAG contains duplicate node IDs.",
            details=[{"duplicates": sorted(set(duplicates))}],
        )

    in_degree: dict[str, int] = {node.node_id: 0 for node in dag.nodes}
    dependents: dict[str, list[str]] = defaultdict(list)
    edge_count = 0
    missing_refs: list[dict[str, str]] = []
    self_loops: list[str] = []
    intra_group_deps: list[dict[str, str]] = []
    warnings: list[str] = []
    speculation_groups: dict[str, list[str]] = defaultdict(list)

    for node in sorted(dag.nodes, key=lambda n: n.node_id):
        seen_deps: set[str] = set()
        for dep in node.dependencies:
            if dep in seen_deps:
                warnings.append(f"Duplicate dependency '{dep}' on node '{node.node_id}' ignored.")
                continue
            seen_deps.add(dep)

            if dep == node.node_id:
                self_loops.append(node.node_id)
                continue
            if dep not in nodes_by_id:
                missing_refs.append({"node_id": node.node_id, "missing_dependency": dep})
                continue

            if node.spec_group_id and spec_group_by_node.get(dep) == node.spec_group_id:
                intra_group_deps.append(
                    {
                        "node_id": node.node_id,
                        "dependency": dep,
                        "spec_group_id": node.spec_group_id,
                    }
                )
                continue

            dependents[dep].append(node.node_id)
            in_degree[node.node_id] += 1
            edge_count += 1

        if node.spec_group_id:
            speculation_groups[node.spec_group_id].append(node.node_id)
            if node.side_effect_class not in SPECULATIVE_ALLOWED_SIDE_EFFECTS:
                raise DagValidationError(
                    f"Node '{node.node_id}' in speculation group '{node.spec_group_id}' "
                    f"declares disallowed side-effect class '{node.side_effect_class.value}'.",
                    details=[
                        {
                            "node_id": node.node_id,
                            "spec_group_id": node.spec_group_id,
                            "side_effect_class": node.side_effect_class.value,
                        }
                    ],
                )

    if self_loops:
        raise DagValidationError(
            "DAG contains self-loop dependencies.",
            details=[{"self_loops": sorted(self_loops)}],
        )

    if missing_refs:
        raise DagValidationError(
            "DAG references unknown dependency node IDs.",
            details=sorted(missing_refs, key=lambda r: (r["node_id"], r["missing_dependency"])),
        )

    if intra_group_deps:
        raise DagValidationError(
            "Speculative branches within the same speculation group cannot depend on each other.",
            details=intra_group_deps,
        )

    for group_id, members in sorted(speculation_groups.items()):
        if len(members) > max_spec_branches:
            raise DagValidationError(
                f"Speculation group '{group_id}' exceeds max_spec_branches "
                f"({len(members)} > {max_spec_branches}).",
                details=[
                    {
                        "spec_group_id": group_id,
                        "actual": len(members),
                        "max": max_spec_branches,
                    }
                ],
            )

    if edge_count > max_edges:
        raise DagValidationError(
            f"DAG exceeds max_edges limit ({edge_count} > {max_edges}).",
            details=[{"limit": "max_edges", "actual": edge_count, "max": max_edges}],
        )

    # Deterministic wave-by-wave Kahn's algorithm (sorted node IDs for stable ordering).
    current_wave = sorted(nid for nid, deg in in_degree.items() if deg == 0)
    topological_order: list[str] = []
    execution_waves: list[list[str]] = []

    while current_wave:
        execution_waves.append(current_wave)
        topological_order.extend(current_wave)
        next_ready: list[str] = []
        for nid in current_wave:
            for child in dependents[nid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    next_ready.append(child)
        current_wave = sorted(next_ready)

    if len(topological_order) != len(dag.nodes):
        cyclic_nodes = sorted(nid for nid, deg in in_degree.items() if deg > 0)
        raise DagValidationError(
            "DAG contains a dependency cycle.",
            details=[{"cyclic_nodes": cyclic_nodes}],
        )

    depth = len(execution_waves)
    if depth > max_depth:
        raise DagValidationError(
            f"DAG exceeds max_depth limit ({depth} > {max_depth}).",
            details=[{"limit": "max_depth", "actual": depth, "max": max_depth}],
        )

    return DagValidationResult(
        valid=True,
        node_count=len(dag.nodes),
        edge_count=edge_count,
        max_depth=depth,
        topological_order=topological_order,
        execution_waves=execution_waves,
        speculation_groups={k: sorted(v) for k, v in sorted(speculation_groups.items())},
        warnings=sorted(warnings),
    )
