"""Isolated speculative branch state workspace with read-set version tracking.

Speculative branches operate strictly inside `spec/<branch_id>` namespaces and
never mutate authoritative committed state directly. Writes remain buffered
until `CommitCoordinator` validates fencing token, OCC read versions, and policy.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BranchSnapshot:
    """Immutable view of a speculative branch's read/write sets at commit time."""

    branch_id: str
    namespace: str
    read_versions: dict[str, int]
    write_set: dict[str, dict[str, Any]]
    write_keys: tuple[str, ...]


class SpeculativeBranchWorkspace:
    """In-memory copy-on-write state overlay for a single speculative attempt."""

    def __init__(
        self,
        *,
        branch_id: str,
        base_values: Mapping[str, Mapping[str, Any]] | None = None,
        base_versions: Mapping[str, int] | None = None,
    ) -> None:
        if not branch_id or "/" in branch_id or ".." in branch_id:
            raise ValueError(f"Invalid branch_id for speculative namespace: {branch_id!r}")
        self.branch_id = branch_id
        self.namespace = f"spec/{branch_id}"
        self._base_values: dict[str, dict[str, Any]] = {
            k: deepcopy(dict(v)) for k, v in (base_values or {}).items()
        }
        self._base_versions: dict[str, int] = dict(base_versions or {})
        self._read_versions: dict[str, int] = {}
        self._writes: dict[str, dict[str, Any]] = {}

    def read(self, key: str) -> dict[str, Any] | None:
        """Read from branch overlay first, otherwise capture base snapshot version."""
        if key in self._writes:
            return deepcopy(self._writes[key])
        # Version 0 explicitly marks a key observed as absent (phantom-read protection).
        if key not in self._read_versions:
            self._read_versions[key] = self._base_versions.get(key, 0)
        value = self._base_values.get(key)
        return deepcopy(value) if value is not None else None

    def write(self, key: str, value: Mapping[str, Any]) -> None:
        """Buffer a write strictly inside this branch's isolated overlay."""
        if not key or len(key) > 160:
            raise ValueError(f"Invalid state key: {key!r}")
        if key not in self._read_versions:
            self._read_versions[key] = self._base_versions.get(key, 0)
        self._writes[key] = deepcopy(dict(value))

    def snapshot(self) -> BranchSnapshot:
        """Return an immutable snapshot suitable for OCC verification and commit."""
        return BranchSnapshot(
            branch_id=self.branch_id,
            namespace=self.namespace,
            read_versions=dict(self._read_versions),
            write_set=deepcopy(self._writes),
            write_keys=tuple(sorted(self._writes.keys())),
        )


@dataclass
class SpeculativeStateStore:
    """Registry of isolated speculative workspaces keyed by (execution_id, branch_id)."""

    _workspaces: dict[tuple[str, str], SpeculativeBranchWorkspace] = field(default_factory=dict)

    def create(
        self,
        *,
        execution_id: str,
        branch_id: str,
        base_values: Mapping[str, Mapping[str, Any]] | None = None,
        base_versions: Mapping[str, int] | None = None,
    ) -> SpeculativeBranchWorkspace:
        ws = SpeculativeBranchWorkspace(
            branch_id=branch_id,
            base_values=base_values,
            base_versions=base_versions,
        )
        self._workspaces[(execution_id, branch_id)] = ws
        return ws

    def get(self, *, execution_id: str, branch_id: str) -> SpeculativeBranchWorkspace | None:
        return self._workspaces.get((execution_id, branch_id))

    def discard(self, *, execution_id: str, branch_id: str) -> bool:
        return self._workspaces.pop((execution_id, branch_id), None) is not None

    def discard_execution(self, execution_id: str) -> int:
        keys = [k for k in self._workspaces if k[0] == execution_id]
        for k in keys:
            del self._workspaces[k]
        return len(keys)
