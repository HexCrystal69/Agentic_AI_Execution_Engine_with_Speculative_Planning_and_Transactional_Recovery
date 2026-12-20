"""Versioned Saga compensation-handler registry & isolated simulated service handlers.

Routes compensation through explicit metadata contracts, RBAC checks, idempotency,
and timeouts — never acting as an unrestricted tool-execution bypass or claiming
universal rollback of irreversible external effects.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from agent_engine.auth.permissions import PermissionCode, has_permission
from agent_engine.core.errors import PolicyViolationError
from agent_engine.state.models import CompensationRecord

CompCallback = Callable[[CompensationRecord], Awaitable[Literal["ok", "uncertain"]]]


@dataclass(frozen=True)
class CompensationContract:
    """Explicit contract describing a versioned compensating operation."""

    action_name: str
    version: str
    forward_operation: str
    description: str
    required_permission: PermissionCode
    idempotent: bool = True
    timeout_seconds: float = 15.0
    max_retries: int = 2
    preconditions: tuple[str, ...] = ()
    postconditions: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    reconciliation_procedure: str = "Verify target state manually and call /reconcile."


class CompensationRegistry:
    """Centralized, permission-checked registry for saga compensation handlers."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[CompensationContract, CompCallback]] = {}

    def register(self, contract: CompensationContract, handler: CompCallback) -> None:
        self._entries[contract.action_name] = (contract, handler)

    def get_contract(self, action_name: str) -> CompensationContract | None:
        entry = self._entries.get(action_name)
        return entry[0] if entry else None

    def list_contracts(self) -> list[CompensationContract]:
        return [c for c, _ in sorted(self._entries.values(), key=lambda x: x[0].action_name)]

    def build_authorized_handlers(self, *, actor_role: str) -> dict[str, CompCallback]:
        """Return only handlers the caller's role is authorized to invoke."""
        out: dict[str, CompCallback] = {}
        for action, (contract, fn) in self._entries.items():
            if not has_permission(actor_role, contract.required_permission):

                async def _deny(
                    _rec: CompensationRecord,
                    _act: str = action,
                    _perm: str = contract.required_permission.value,
                ) -> Literal["ok", "uncertain"]:
                    raise PolicyViolationError(
                        f"Role lacks permission '{_perm}' for compensation '{_act}'."
                    )

                out[action] = _deny
            else:
                out[action] = fn
        return out


@dataclass
class SimulatedSagaServiceState:
    """Isolated in-memory simulated multi-service state for Demo 4 and integration tests."""

    ledger_balance: dict[str, float] = field(default_factory=dict)
    reserved_inventory: dict[str, int] = field(default_factory=dict)
    staged_shipments: set[str] = field(default_factory=set)
    applied_idempotency_keys: set[str] = field(default_factory=set)
    compensated_actions: list[str] = field(default_factory=list)


def register_demo_compensation_handlers(
    registry: CompensationRegistry,
    sim: SimulatedSagaServiceState,
    *,
    fail_shipment_uncertain: bool = False,
) -> None:
    """Register idempotent compensation handlers for isolated simulated Demo 4 services."""

    async def _undo_ledger_debit(rec: CompensationRecord) -> Literal["ok", "uncertain"]:
        if rec.idempotency_key in sim.applied_idempotency_keys:
            return "ok"
        sim.ledger_balance[rec.execution_id] = sim.ledger_balance.get(rec.execution_id, 0.0) + 100.0
        sim.applied_idempotency_keys.add(rec.idempotency_key)
        sim.compensated_actions.append(f"ledger:{rec.node_id}")
        return "ok"

    async def _undo_inventory_reserve(rec: CompensationRecord) -> Literal["ok", "uncertain"]:
        if rec.idempotency_key in sim.applied_idempotency_keys:
            return "ok"
        sim.reserved_inventory[rec.execution_id] = max(
            0, sim.reserved_inventory.get(rec.execution_id, 0) - 1
        )
        sim.applied_idempotency_keys.add(rec.idempotency_key)
        sim.compensated_actions.append(f"inventory:{rec.node_id}")
        return "ok"

    async def _undo_shipment_stage(rec: CompensationRecord) -> Literal["ok", "uncertain"]:
        if fail_shipment_uncertain:
            return "uncertain"
        if rec.idempotency_key in sim.applied_idempotency_keys:
            return "ok"
        sim.staged_shipments.discard(rec.execution_id)
        sim.applied_idempotency_keys.add(rec.idempotency_key)
        sim.compensated_actions.append(f"shipment:{rec.node_id}")
        return "ok"

    registry.register(
        CompensationContract(
            action_name="sim.ledger.refund",
            version="1.0.0",
            forward_operation="sim.ledger.debit",
            description="Refund simulated ledger debit idempotently.",
            required_permission=PermissionCode.EXECUTION_CANCEL,
            preconditions=("debit_committed",),
            postconditions=("balance_restored",),
        ),
        _undo_ledger_debit,
    )
    registry.register(
        CompensationContract(
            action_name="sim.inventory.release",
            version="1.0.0",
            forward_operation="sim.inventory.reserve",
            description="Release simulated inventory hold idempotently.",
            required_permission=PermissionCode.EXECUTION_CANCEL,
            preconditions=("hold_active",),
            postconditions=("stock_released",),
        ),
        _undo_inventory_reserve,
    )
    registry.register(
        CompensationContract(
            action_name="sim.shipment.cancel_stage",
            version="1.0.0",
            forward_operation="sim.shipment.stage",
            description="Cancel simulated staged shipment (may yield UNCERTAIN on timeout).",
            required_permission=PermissionCode.EXECUTION_CANCEL,
            preconditions=("shipment_staged",),
            postconditions=("shipment_cancelled_or_uncertain",),
            reconciliation_procedure="Inspect carrier stub log and invoke /reconcile.",
        ),
        _undo_shipment_stage,
    )


def get_metadata_snapshot(registry: CompensationRegistry) -> list[dict[str, Any]]:
    return [
        {
            "action_name": c.action_name,
            "version": c.version,
            "forward_operation": c.forward_operation,
            "required_permission": c.required_permission.value,
            "idempotent": c.idempotent,
            "timeout_seconds": c.timeout_seconds,
            "max_retries": c.max_retries,
            "reconciliation_procedure": c.reconciliation_procedure,
        }
        for c in registry.list_contracts()
    ]
