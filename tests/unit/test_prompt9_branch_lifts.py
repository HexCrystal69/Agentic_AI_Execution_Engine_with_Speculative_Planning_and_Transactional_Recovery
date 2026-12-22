"""Prompt 9 targeted negative-path & boundary unit tests lifting critical-module branches."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from agent_engine.auth.permissions import PermissionCode
from agent_engine.commit.compensation_registry import (
    CompensationContract,
    CompensationRegistry,
    SimulatedSagaServiceState,
    get_metadata_snapshot,
    register_demo_compensation_handlers,
)
from agent_engine.commit.speculation import (
    AdaptiveAblationFlags,
    ExecutionPolicy,
    SpeculationAdmissionRequest,
    SpeculationPolicyEngine,
)
from agent_engine.commit.speculative_state import SpeculativeBranchWorkspace, SpeculativeStateStore
from agent_engine.core.errors import PolicyViolationError
from agent_engine.domain.states import SideEffectClass
from agent_engine.security.ssrf import validate_outbound_url
from agent_engine.workers.tasks import execute_attempt_task


@dataclass
class _DummyCompRec:
    execution_id: str = "e1"
    node_id: str = "n1"
    idempotency_key: str = "ik-1"


@pytest.mark.unit
def test_speculation_policy_boundary_rejections_and_ablations() -> None:
    eng = SpeculationPolicyEngine(
        enabled=True,
        policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE,
        max_branches_per_group=3,
        max_branch_cost=20.0,
    )
    # Invalid confidence outside [0, 1]
    bad_conf = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b1",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=1.5,
        estimated_cost=5.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
    )
    assert not eng.evaluate(bad_conf).allowed

    # Cost above per-branch limit
    high_cost = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b2",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.8,
        estimated_cost=25.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
    )
    assert not eng.evaluate(high_cost).allowed

    # Insufficient remaining budget
    no_budget = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b3",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.8,
        estimated_cost=10.0,
        active_branches_in_group=0,
        remaining_budget=5.0,
    )
    dec = eng.evaluate(no_budget)
    assert not dec.allowed and dec.fallback_mode == "parallel"

    # No GPU slots available
    no_gpu = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b4",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.8,
        estimated_cost=5.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
        requires_gpu=True,
        available_gpu_slots=0,
    )
    dec_g = eng.evaluate(no_gpu)
    assert not dec_g.allowed and dec_g.fallback_mode == "sequential"

    # Branch cap reached
    capped = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b5",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.8,
        estimated_cost=5.0,
        active_branches_in_group=2,
        remaining_budget=15.0,
    )
    assert not eng.evaluate(capped).allowed

    # Ablation flags: cost_aware=False and conflict_aware=False, plus history >= 5
    eng_abl = SpeculationPolicyEngine(
        enabled=True,
        policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE,
        ablation=AdaptiveAblationFlags(cost_aware=False, conflict_aware=False),
    )
    for i in range(6):
        eng_abl.record_outcome("s1", succeeded=(i % 2 == 0), conflicted=(i == 0))
    ok_req = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b6",
        side_effect_class=SideEffectClass.READ_ONLY,
        confidence=0.7,
        estimated_cost=5.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
        on_critical_path=False,
    )
    assert eng_abl.compute_utility(ok_req, strategy_key="s1") > 0

    # Disabled speculation returns fallback_mode
    eng_off = SpeculationPolicyEngine(enabled=False, policy=ExecutionPolicy.PARALLEL)
    assert not eng_off.evaluate(ok_req).allowed

    # Confidence policy below min_confidence rejected
    eng_conf = SpeculationPolicyEngine(
        enabled=True, policy=ExecutionPolicy.SPECULATIVE_CONFIDENCE, min_confidence=0.9
    )
    assert not eng_conf.evaluate(ok_req).allowed

    # INV-02 blocks mutating side effects regardless of policy
    mut_req = SpeculationAdmissionRequest(
        spec_group_id="g",
        branch_id="b7",
        side_effect_class=SideEffectClass.IRREVERSIBLE_EXTERNAL,
        confidence=1.0,
        estimated_cost=1.0,
        active_branches_in_group=0,
        remaining_budget=50.0,
    )
    assert "INV-02" in eng.evaluate(mut_req).reason


@pytest.mark.unit
def test_speculative_workspace_validation_and_discard() -> None:
    with pytest.raises(ValueError, match="Invalid branch_id"):
        SpeculativeBranchWorkspace(branch_id="../escape")
    ws = SpeculativeBranchWorkspace(
        branch_id="b1", base_values={"a": {"x": 1}}, base_versions={"a": 2}
    )
    assert ws.read("a") == {"x": 1}
    assert ws.read("absent") is None
    ws.write("a", {"x": 2})
    assert ws.read("a") == {"x": 2}
    with pytest.raises(ValueError, match="Invalid state key"):
        ws.write("", {"x": 1})

    store = SpeculativeStateStore()
    store.create(execution_id="e1", branch_id="b1")
    assert store.get(execution_id="e1", branch_id="b1") is not None
    assert store.discard(execution_id="e1", branch_id="b1") is True
    assert store.discard(execution_id="e1", branch_id="b1") is False
    store.create(execution_id="e2", branch_id="x")
    store.create(execution_id="e2", branch_id="y")
    assert store.discard_execution("e2") == 2


@pytest.mark.unit
async def test_compensation_registry_idempotency_rbac_and_uncertain() -> None:
    sim = SimulatedSagaServiceState()
    sim.ledger_balance["e1"] = 100.0
    sim.reserved_inventory["e1"] = 2
    sim.staged_shipments.add("e1")
    reg = CompensationRegistry()
    register_demo_compensation_handlers(reg, sim)
    assert reg.get_contract("missing") is None
    assert len(get_metadata_snapshot(reg)) == 3

    handlers = reg.build_authorized_handlers(actor_role="operator")
    # Run twice each with distinct per-handler idempotency keys.
    rec_l = _DummyCompRec(idempotency_key="ik-ledger")
    rec_i = _DummyCompRec(idempotency_key="ik-inv")
    rec_s = _DummyCompRec(idempotency_key="ik-ship")
    assert await handlers["sim.ledger.refund"](rec_l) == "ok"  # type: ignore[arg-type]
    assert await handlers["sim.ledger.refund"](rec_l) == "ok"  # type: ignore[arg-type]
    assert await handlers["sim.inventory.release"](rec_i) == "ok"  # type: ignore[arg-type]
    assert await handlers["sim.inventory.release"](rec_i) == "ok"  # type: ignore[arg-type]
    assert await handlers["sim.shipment.cancel_stage"](rec_s) == "ok"  # type: ignore[arg-type]
    assert await handlers["sim.shipment.cancel_stage"](rec_s) == "ok"  # type: ignore[arg-type]
    rec = rec_s
    assert sim.ledger_balance["e1"] == 200.0
    assert sim.reserved_inventory["e1"] == 1
    assert "e1" not in sim.staged_shipments

    # Uncertain mode branch
    reg_u = CompensationRegistry()
    register_demo_compensation_handlers(reg_u, sim, fail_shipment_uncertain=True)
    hu = reg_u.build_authorized_handlers(actor_role="operator")
    assert await hu["sim.shipment.cancel_stage"](rec) == "uncertain"  # type: ignore[arg-type]

    # RBAC denial branch using admin-only compensation contract
    reg_admin = CompensationRegistry()

    async def _noop(_r: Any) -> Any:
        return "ok"

    reg_admin.register(
        CompensationContract(
            action_name="admin.only",
            version="1.0.0",
            forward_operation="admin.op",
            description="Admin-only undo",
            required_permission=PermissionCode.TENANT_ADMIN,
        ),
        _noop,
    )
    h_op = reg_admin.build_authorized_handlers(actor_role="operator")
    with pytest.raises(PolicyViolationError, match="lacks permission"):
        await h_op["admin.only"](rec)  # type: ignore[arg-type]


@pytest.mark.unit
def test_ssrf_edge_branches() -> None:
    with pytest.raises(PolicyViolationError, match="empty"):
        validate_outbound_url("", allowed_hosts=frozenset({"example.com"}))
    with pytest.raises(PolicyViolationError, match="credentials"):
        validate_outbound_url(
            "https://user:pass@example.com/", allowed_hosts=frozenset({"example.com"})
        )
    with pytest.raises(PolicyViolationError, match="hostname"):
        validate_outbound_url("https:///path", allowed_hosts=frozenset({"example.com"}))
    with pytest.raises(PolicyViolationError, match="metadata"):
        validate_outbound_url(
            "https://169.254.169.254/latest", allowed_hosts=frozenset({"169.254.169.254"})
        )
    with pytest.raises(PolicyViolationError, match="port"):
        validate_outbound_url("https://example.com:8443/", allowed_hosts=frozenset({"example.com"}))

    class _EmptyResolver:
        def getaddrinfo(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

    with pytest.raises(PolicyViolationError, match="no addresses"):
        validate_outbound_url(
            "https://example.com/",
            allowed_hosts=frozenset({"example.com"}),
            resolver=_EmptyResolver(),
        )

    class _FailResolver:
        def getaddrinfo(self, *_a: Any, **_kw: Any) -> list[Any]:
            raise OSError("dns down")

    with pytest.raises(PolicyViolationError, match="Failed to resolve"):
        validate_outbound_url(
            "https://example.com/",
            allowed_hosts=frozenset({"example.com"}),
            resolver=_FailResolver(),
        )


@pytest.mark.unit
def test_celery_task_requires_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        execute_attempt_task("t1", "e1", "a1", "n1")
