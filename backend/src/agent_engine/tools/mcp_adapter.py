"""Restricted MCP tool adapter routing all discovered tools through ZeroTrustToolRegistry."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_engine.core.errors import PolicyViolationError
from agent_engine.domain.states import SideEffectClass
from agent_engine.security.prompt_guard import detect_injection_signals, sanitize_untrusted_text
from agent_engine.tools.registry import (
    RegisteredTool,
    ToolHandler,
    ZeroTrustToolRegistry,
    compute_tool_fingerprint,
)


class _GenericMcpArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=2048)
    parameters: dict[str, Any] = Field(default_factory=dict)


@dataclass
class ApprovedMcpServer:
    server_id: str
    allowed_tools: frozenset[str]
    pinned_fingerprints: dict[str, str] = field(default_factory=dict)
    enabled: bool = True


class RestrictedMcpAdapter:
    """Explicitly allowlisted MCP importer preventing shadowing, poisoning, and gateway bypass."""

    def __init__(self, registry: ZeroTrustToolRegistry) -> None:
        self._registry = registry
        self._servers: dict[str, ApprovedMcpServer] = {}

    def approve_server(self, server: ApprovedMcpServer, *, is_admin: bool) -> None:
        if not is_admin:
            raise PolicyViolationError("Approving MCP servers requires admin authority.")
        self._servers[server.server_id] = server

    def register_discovered_tool(
        self,
        *,
        server_id: str,
        raw_name: str,
        raw_description: str,
        handler: ToolHandler,
        version: str = "1.0.0",
        is_admin: bool = False,
    ) -> RegisteredTool:
        server = self._servers.get(server_id)
        if server is None or not server.enabled:
            raise PolicyViolationError(f"MCP server '{server_id}' is not approved or is disabled.")
        if raw_name not in server.allowed_tools:
            raise PolicyViolationError(
                f"MCP tool '{raw_name}' is not allowlisted for server '{server_id}'."
            )

        # Reject tool descriptions containing prompt-injection payloads.
        signals = detect_injection_signals(raw_description)
        if signals:
            raise PolicyViolationError(
                f"MCP tool description for '{raw_name}' rejected (poisoning signals: {signals})."
            )

        safe_desc = sanitize_untrusted_text(raw_description, max_chars=512)
        namespaced_name = f"mcp.{server_id}.{raw_name}"
        fp = compute_tool_fingerprint(
            name=namespaced_name,
            version=version,
            description=safe_desc,
            input_schema=_GenericMcpArgs.model_json_schema(),
            side_effect_class=SideEffectClass.READ_ONLY,
        )

        pinned = server.pinned_fingerprints.get(raw_name)
        if pinned is not None and pinned != fp:
            raise PolicyViolationError(
                f"MCP tool '{raw_name}' fingerprint mismatch (silent mutation detected)."
            )

        # MCP tools default strictly to READ_ONLY and MUST route through ZeroTrustToolGateway.
        tool = RegisteredTool(
            name=namespaced_name,
            version=version,
            description=safe_desc,
            input_model=_GenericMcpArgs,
            side_effect_class=SideEffectClass.READ_ONLY,
            required_permission="execution:start",
            source="mcp",
            fingerprint=fp,
            handler=handler,
        )
        return self._registry.register(tool, is_admin=is_admin)

    def revoke_server(self, server_id: str, *, is_admin: bool) -> int:
        if not is_admin:
            raise PolicyViolationError("Revoking MCP servers requires admin authority.")
        server = self._servers.get(server_id)
        if server is None:
            raise LookupError(f"MCP server '{server_id}' not found.")
        server.enabled = False
        revoked = 0
        prefix = f"mcp.{server_id}."
        for name in list(server.allowed_tools):
            full = f"{prefix}{name}"
            if self._registry.get(full) is not None:
                self._registry.revoke(full, is_admin=True)
                revoked += 1
        return revoked
