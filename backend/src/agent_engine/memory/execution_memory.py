"""Workflow-scoped, tenant-isolated execution memory (no hidden chain-of-thought stored)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from agent_engine.core.logging import redact_value
from agent_engine.security.prompt_guard import frame_untrusted_data
from agent_engine.state.database import utc_now


@dataclass(frozen=True)
class MemoryEntry:
    tenant_id: str
    execution_id: str
    source_node_id: str
    kind: str  # "plan" | "tool_output" | "validation" | "decision_summary"
    content: dict[str, Any]
    provenance: str
    created_at: datetime
    expires_at: datetime


@dataclass
class ExecutionMemoryStore:
    """Bounded, expiring, redacted memory isolated by (tenant_id, execution_id)."""

    max_entries_per_execution: int = 100
    ttl_seconds: int = 86_400
    _entries: dict[tuple[str, str], list[MemoryEntry]] = field(default_factory=dict)

    def record(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        source_node_id: str,
        kind: str,
        content: dict[str, Any],
        provenance: str,
    ) -> MemoryEntry:
        if kind not in {"plan", "tool_output", "validation", "decision_summary"}:
            raise ValueError(f"Disallowed memory kind '{kind}' (hidden reasoning is prohibited).")
        now = utc_now()
        sanitized = redact_value(content)
        entry = MemoryEntry(
            tenant_id=tenant_id,
            execution_id=execution_id,
            source_node_id=source_node_id,
            kind=kind,
            content=sanitized if isinstance(sanitized, dict) else {"value": sanitized},
            provenance=provenance[:256],
            created_at=now,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
        )
        key = (tenant_id, execution_id)
        bucket = self._entries.setdefault(key, [])
        bucket[:] = [e for e in bucket if e.expires_at > now]
        bucket.append(entry)
        if len(bucket) > self.max_entries_per_execution:
            del bucket[: len(bucket) - self.max_entries_per_execution]
        return entry

    def get_scoped(self, *, tenant_id: str, execution_id: str) -> list[MemoryEntry]:
        now = utc_now()
        bucket = self._entries.get((tenant_id, execution_id), [])
        return [e for e in bucket if e.expires_at > now]

    def build_bounded_context(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        max_chars: int = 4096,
    ) -> str:
        """Render tenant-isolated context wrapped inside untrusted-data delimiters."""
        entries = self.get_scoped(tenant_id=tenant_id, execution_id=execution_id)
        chunks: list[str] = []
        used = 0
        for entry in reversed(entries):
            snippet = frame_untrusted_data(
                f"{entry.kind}:{entry.source_node_id}",
                str(entry.content),
                max_chars=1024,
            )
            if used + len(snippet) > max_chars:
                break
            chunks.append(snippet)
            used += len(snippet)
        return "\n".join(reversed(chunks))

    def snapshot_for_checkpoint(self, *, tenant_id: str, execution_id: str) -> list[dict[str, Any]]:
        return [
            {
                "source_node_id": e.source_node_id,
                "kind": e.kind,
                "content": e.content,
                "provenance": e.provenance,
            }
            for e in self.get_scoped(tenant_id=tenant_id, execution_id=execution_id)
        ]
