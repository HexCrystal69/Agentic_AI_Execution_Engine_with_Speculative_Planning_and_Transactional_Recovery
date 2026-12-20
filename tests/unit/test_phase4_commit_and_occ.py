"""Unit and Hypothesis property-based tests for Phase 4 OCC, speculation, and isolated state."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from agent_engine.commit.occ import BranchCandidate, detect_conflicts, select_winner
from agent_engine.commit.speculation import (
    SpeculationAdmissionRequest,
    SpeculationPolicyEngine,
)
from agent_engine.commit.speculative_state import (
    SpeculativeBranchWorkspace,
    SpeculativeStateStore,
)
from agent_engine.domain.states import SideEffectClass


@pytest.mark.unit
def test_speculative_workspace_isolates_reads_writes_and_prevents_traversal() -> None:
    with pytest.raises(ValueError):
        SpeculativeBranchWorkspace(branch_id="../escape")
    with pytest.raises(ValueError):
        SpeculativeBranchWorkspace(branch_id="a/b")

    store = SpeculativeStateStore()
    ws_a = store.create(
        execution_id="exec-1",
        branch_id="branch-a",
        base_values={"doc": {"v": 1}},
        base_versions={"doc": 3},
    )
    ws_b = store.create(
        execution_id="exec-1",
        branch_id="branch-b",
        base_values={"doc": {"v": 1}},
        base_versions={"doc": 3},
    )

    assert ws_a.namespace == "spec/branch-a"
    assert ws_a.read("doc") == {"v": 1}
    assert ws_a.read("missing") is None  # tracked as version 0 (phantom protection)
    ws_a.write("doc", {"v": 2})
    ws_a.write("out", {"branch": "a"})

    # Branch B never sees Branch A's uncommitted writes.
    assert ws_b.read("doc") == {"v": 1}
    assert ws_b.read("out") is None

    snap = ws_a.snapshot()
    assert snap.read_versions == {"doc": 3, "missing": 0, "out": 0}
    assert snap.write_keys == ("doc", "out")

    with pytest.raises(ValueError):
        ws_a.write("", {"bad": True})

    assert store.get(execution_id="exec-1", branch_id="branch-a") is ws_a
    assert store.discard(execution_id="exec-1", branch_id="branch-a") is True
    assert store.discard(execution_id="exec-1", branch_id="branch-a") is False
    assert store.discard_execution("exec-1") == 1


@pytest.mark.unit
def test_occ_detects_read_write_write_write_and_phantom_conflicts() -> None:
    # Clean snapshot
    clean = detect_conflicts(
        expected_read_versions={"k1": 2, "absent": 0},
        write_keys=["k2"],
        current_versions={"k1": 2},
    )
    assert not clean.has_conflict
    assert clean.conflicting_keys == ()

    # Read-write, write-write, and phantom insert conflicts
    dirty = detect_conflicts(
        expected_read_versions={"k1": 2, "absent": 0},
        write_keys=["k2"],
        current_versions={"k1": 3, "absent": 1, "k2": 1},
    )
    assert dirty.has_conflict
    assert dirty.conflicting_keys == ("absent", "k1", "k2")
    kinds = {c.key: c.kind for c in dirty.conflicts}
    assert kinds["k1"] == "read_write"
    assert kinds["absent"] == "read_write"
    assert kinds["k2"] == "write_write"


@pytest.mark.unit
def test_select_winner_is_deterministic() -> None:
    assert select_winner([]) is None
    c1 = BranchCandidate("b2", "a2", score=0.9, estimated_cost=10.0, latency_ms=20.0)
    c2 = BranchCandidate("b1", "a1", score=0.9, estimated_cost=10.0, latency_ms=20.0)
    c3 = BranchCandidate("b3", "a3", score=0.9, estimated_cost=5.0, latency_ms=50.0)
    c4 = BranchCandidate("b4", "a4", score=0.95, estimated_cost=20.0, latency_ms=100.0)
    assert select_winner([c1, c2, c3, c4]) == c4
    assert select_winner([c1, c2, c3]) == c3
    assert select_winner([c1, c2]) == c2


@pytest.mark.unit
@pytest.mark.security
def test_speculation_policy_enforces_inv02_and_resource_bounds() -> None:
    disabled = SpeculationPolicyEngine(enabled=False)
    assert not disabled.evaluate(
        SpeculationAdmissionRequest("g", "b1", SideEffectClass.READ_ONLY, 0.9, 1.0, 0, 100.0)
    ).allowed

    policy = SpeculationPolicyEngine(
        enabled=True, max_branches_per_group=2, min_confidence=0.3, max_branch_cost=25.0
    )
    for forbidden in (
        SideEffectClass.LOCAL_DB_MUTATION,
        SideEffectClass.REVERSIBLE_EXTERNAL,
        SideEffectClass.IRREVERSIBLE_EXTERNAL,
    ):
        dec = policy.evaluate(SpeculationAdmissionRequest("g", "b", forbidden, 0.9, 1.0, 0, 100.0))
        assert not dec.allowed
        assert "INV-02" in dec.reason

    assert not policy.evaluate(
        SpeculationAdmissionRequest("g", "b", SideEffectClass.READ_ONLY, 0.9, 1.0, 2, 100.0)
    ).allowed
    assert not policy.evaluate(
        SpeculationAdmissionRequest("g", "b", SideEffectClass.READ_ONLY, 0.1, 1.0, 0, 100.0)
    ).allowed
    assert not policy.evaluate(
        SpeculationAdmissionRequest("g", "b", SideEffectClass.READ_ONLY, 0.9, 30.0, 0, 100.0)
    ).allowed
    assert not policy.evaluate(
        SpeculationAdmissionRequest("g", "b", SideEffectClass.READ_ONLY, 0.9, 10.0, 0, 5.0)
    ).allowed
    assert not policy.evaluate(
        SpeculationAdmissionRequest(
            "g", "b", SideEffectClass.READ_ONLY, 0.9, 5.0, 0, 100.0, True, 0
        )
    ).allowed
    assert policy.evaluate(
        SpeculationAdmissionRequest(
            "g", "b", SideEffectClass.SANDBOXED_SIMULATED, 0.8, 5.0, 1, 100.0, True, 1
        )
    ).allowed


@pytest.mark.unit
@settings(max_examples=40)
@given(
    keys=st.lists(st.text(alphabet="abcde", min_size=1, max_size=3), max_size=6, unique=True),
    versions=st.lists(st.integers(min_value=0, max_value=5), min_size=6, max_size=6),
    deltas=st.lists(st.integers(min_value=0, max_value=2), min_size=6, max_size=6),
)
def test_occ_conflict_property(keys: list[str], versions: list[int], deltas: list[int]) -> None:
    expected = {k: versions[i] for i, k in enumerate(keys)}
    current = {k: versions[i] + deltas[i] for i, k in enumerate(keys)}
    report = detect_conflicts(
        expected_read_versions=expected,
        write_keys=keys,
        current_versions=current,
    )
    expect_conflict = any(deltas[i] != 0 for i in range(len(keys)))
    assert report.has_conflict == expect_conflict
    assert list(report.conflicting_keys) == sorted(k for i, k in enumerate(keys) if deltas[i] != 0)
