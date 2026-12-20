"""Extended selective checkpoint persistence, integrity verification & recovery planner."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.state.models import ExecutionCheckpoint
from agent_engine.state.repositories import canonical_json_hash


class CorruptedCheckpointError(ValueError):
    """Raised when a persisted checkpoint fails SHA-256 integrity verification."""


@dataclass(frozen=True)
class CheckpointPayload:
    """Durable selective-recovery snapshot (Section B9)."""

    committed_outputs: dict[str, Any]
    snapshot_versions: dict[str, int]
    dependency_state: dict[str, str]
    spec_group_state: dict[str, str]
    branch_states: dict[str, str]
    resource_reservations: dict[str, float]
    approval_refs: tuple[str, ...]
    pending_outbox_ids: tuple[str, ...]
    saga_progress: dict[str, str]
    recovery_metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "committed_outputs": self.committed_outputs,
            "snapshot_versions": self.snapshot_versions,
            "dependency_state": self.dependency_state,
            "spec_group_state": self.spec_group_state,
            "branch_states": self.branch_states,
            "resource_reservations": self.resource_reservations,
            "approval_refs": list(self.approval_refs),
            "pending_outbox_ids": list(self.pending_outbox_ids),
            "saga_progress": self.saga_progress,
            "recovery_metadata": self.recovery_metadata,
        }


@dataclass(frozen=True)
class RecoveryPlan:
    checkpoint_id: str | None
    preserved_nodes: tuple[str, ...]
    rerun_nodes: tuple[str, ...]
    corrupted_skipped: int


async def save_verified_checkpoint(
    session: AsyncSession,
    *,
    tenant_id: str,
    execution_id: str,
    node_id: str,
    attempt_id: str,
    payload: CheckpointPayload,
) -> ExecutionCheckpoint:
    body = payload.to_dict()
    checksum = canonical_json_hash(body)
    cp = ExecutionCheckpoint(
        tenant_id=tenant_id,
        execution_id=execution_id,
        node_id=node_id,
        attempt_id=attempt_id,
        state_snapshot=body,
        checksum=checksum,
    )
    session.add(cp)
    await session.flush()
    return cp


def verify_checkpoint_integrity(cp: ExecutionCheckpoint) -> bool:
    return canonical_json_hash(cp.state_snapshot) == cp.checksum


async def plan_selective_recovery(
    session: AsyncSession,
    *,
    tenant_id: str,
    execution_id: str,
    all_nodes: Sequence[str],
    dependencies: Mapping[str, Sequence[str]],
    invalidated_nodes: Sequence[str] = (),
) -> RecoveryPlan:
    """Find the latest valid checkpoint (skipping corrupted rows) & compute selective rerun set."""
    rows = (
        (
            await session.execute(
                select(ExecutionCheckpoint)
                .where(
                    ExecutionCheckpoint.tenant_id == tenant_id,
                    ExecutionCheckpoint.execution_id == execution_id,
                )
                .order_by(ExecutionCheckpoint.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    corrupted = 0
    valid_cp: ExecutionCheckpoint | None = None
    for cp in rows:
        if verify_checkpoint_integrity(cp):
            valid_cp = cp
            break
        corrupted += 1

    if valid_cp is None:
        return RecoveryPlan(
            checkpoint_id=None,
            preserved_nodes=(),
            rerun_nodes=tuple(all_nodes),
            corrupted_skipped=corrupted,
        )

    committed = set(valid_cp.state_snapshot.get("committed_outputs", {}).keys())
    # Propagate invalidation transitively along downstream dependency edges.
    dirty: set[str] = set(invalidated_nodes)
    changed = True
    while changed:
        changed = False
        for node in all_nodes:
            if node not in dirty and any(d in dirty for d in dependencies.get(node, ())):
                dirty.add(node)
                changed = True

    preserved = tuple(n for n in all_nodes if n in committed and n not in dirty)
    rerun = tuple(n for n in all_nodes if n not in preserved)
    return RecoveryPlan(
        checkpoint_id=valid_cp.id,
        preserved_nodes=preserved,
        rerun_nodes=rerun,
        corrupted_skipped=corrupted,
    )
