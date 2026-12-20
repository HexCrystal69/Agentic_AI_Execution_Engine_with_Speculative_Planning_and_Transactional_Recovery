"""Optimistic Concurrency Control (OCC) conflict detection and winner selection."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class ConflictDetail:
    """One detected version conflict on a versioned state key."""

    key: str
    expected_version: int
    actual_version: int
    kind: str  # "read_write" | "write_write"


@dataclass(frozen=True)
class ConflictReport:
    """Result of validating a branch's read/write set against authoritative versions."""

    has_conflict: bool
    conflicts: tuple[ConflictDetail, ...]

    @property
    def conflicting_keys(self) -> tuple[str, ...]:
        return tuple(c.key for c in self.conflicts)


def detect_conflicts(
    *,
    expected_read_versions: Mapping[str, int],
    write_keys: Sequence[str],
    current_versions: Mapping[str, int],
) -> ConflictReport:
    """Detect read-write and write-write version mismatches against committed state.

    Keys absent from `current_versions` are treated as version `0`, so phantom
    inserts against a previously observed empty key are reliably detected.
    """
    write_set = set(write_keys)
    conflicts: list[ConflictDetail] = []
    for key in sorted(set(expected_read_versions.keys()) | write_set):
        actual = current_versions.get(key, 0)
        expected = expected_read_versions.get(key, actual if key not in write_set else 0)
        if actual != expected:
            kind = "write_write" if key in write_set else "read_write"
            conflicts.append(
                ConflictDetail(
                    key=key,
                    expected_version=expected,
                    actual_version=actual,
                    kind=kind,
                )
            )
    return ConflictReport(has_conflict=bool(conflicts), conflicts=tuple(conflicts))


@dataclass(frozen=True)
class BranchCandidate:
    """Validated speculative branch competing inside a speculation group."""

    branch_id: str
    attempt_id: str
    score: float
    estimated_cost: float
    latency_ms: float


def select_winner(candidates: Sequence[BranchCandidate]) -> BranchCandidate | None:
    """Deterministically select the winning branch from validated candidates.

    Order: highest validation score, then lowest cost, then lowest latency,
    then lexicographical branch_id tie-break for strict reproducibility.
    """
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda c: (-c.score, c.estimated_cost, c.latency_ms, c.branch_id),
    )
