"""Versioned zero-trust tool registry with fingerprinting, tenant scoping, and revocation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from agent_engine.core.errors import PolicyViolationError
from agent_engine.domain.states import SideEffectClass

ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class RegisteredTool:
    """Trusted metadata binding a tool name/version to policy and execution handler."""

    name: str
    version: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel] | None = None
    side_effect_class: SideEffectClass = SideEffectClass.READ_ONLY
    required_permission: str = "execution:start"
    tenant_id: str | None = None  # None = globally approved read-only/platform tool
    timeout_seconds: float = 15.0
    max_input_bytes: int = 65_536
    max_output_bytes: int = 131_072
    supports_idempotency: bool = True
    retry_safe: bool = True
    compensation_tool: str | None = None
    requires_approval: bool = False
    is_privileged: bool = False
    allowed_hosts: frozenset[str] = frozenset()
    enabled: bool = True
    source: str = "builtin"  # "builtin" | "admin_registered" | "mcp"
    fingerprint: str = ""
    handler: ToolHandler | None = None


def compute_tool_fingerprint(
    *,
    name: str,
    version: str,
    description: str,
    input_schema: dict[str, Any],
    side_effect_class: SideEffectClass,
) -> str:
    """SHA-256 fingerprint detecting silent tool metadata/schema tampering."""
    payload = {
        "name": name,
        "version": version,
        "description": description,
        "input_schema": input_schema,
        "side_effect_class": side_effect_class.value,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class ZeroTrustToolRegistry:
    """In-memory policy registry with explicit admin gate for privileged tools and revocation."""

    _tools: dict[str, RegisteredTool] = field(default_factory=dict)

    def register(
        self,
        tool: RegisteredTool,
        *,
        is_admin: bool = False,
    ) -> RegisteredTool:
        if (
            tool.is_privileged
            or tool.side_effect_class
            in {
                SideEffectClass.REVERSIBLE_EXTERNAL,
                SideEffectClass.IRREVERSIBLE_EXTERNAL,
            }
        ) and not is_admin:
            raise PolicyViolationError(
                f"Registering privileged or external tool '{tool.name}' requires admin authority."
            )
        schema = tool.input_model.model_json_schema()
        fp = tool.fingerprint or compute_tool_fingerprint(
            name=tool.name,
            version=tool.version,
            description=tool.description,
            input_schema=schema,
            side_effect_class=tool.side_effect_class,
        )
        existing = self._tools.get(tool.name)
        if existing is not None and existing.source == "builtin" and tool.source != "builtin":
            raise PolicyViolationError(f"Tool shadowing rejected for builtin tool '{tool.name}'.")
        pinned = RegisteredTool(**{**tool.__dict__, "fingerprint": fp})
        self._tools[tool.name] = pinned
        return pinned

    def get(self, tool_name: str, *, tenant_id: str | None = None) -> RegisteredTool | None:
        tool = self._tools.get(tool_name)
        if tool is None:
            return None
        if tool.tenant_id is not None and tool.tenant_id != tenant_id:
            return None
        return tool

    def revoke(self, tool_name: str, *, is_admin: bool = False) -> RegisteredTool:
        if not is_admin:
            raise PolicyViolationError("Revoking tools requires admin authority.")
        tool = self._tools.get(tool_name)
        if tool is None:
            raise LookupError(f"Tool '{tool_name}' not found.")
        disabled = RegisteredTool(**{**tool.__dict__, "enabled": False})
        self._tools[tool_name] = disabled
        return disabled

    def list_for_tenant(
        self, tenant_id: str, *, include_disabled: bool = False
    ) -> list[RegisteredTool]:
        return [
            t
            for t in sorted(self._tools.values(), key=lambda x: x.name)
            if (t.tenant_id is None or t.tenant_id == tenant_id) and (include_disabled or t.enabled)
        ]
