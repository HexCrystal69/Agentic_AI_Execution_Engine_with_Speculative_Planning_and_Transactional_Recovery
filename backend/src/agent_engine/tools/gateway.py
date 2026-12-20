"""Centralized Zero-Trust Tool Gateway enforcing policy independently of LLM prompts."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.permissions import PermissionCode, has_permission
from agent_engine.core.errors import EngineError, PolicyViolationError
from agent_engine.core.logging import redact_value
from agent_engine.domain.states import (
    ExecutionState,
    SideEffectClass,
    assert_tool_side_effect_allowed,
)
from agent_engine.security.approval import ApprovalService, canonical_args_sha256
from agent_engine.security.prompt_guard import detect_injection_signals
from agent_engine.state.models import ToolExecutionRecord
from agent_engine.state.repositories import SqlAuditRepository, canonical_json_hash
from agent_engine.tools.registry import ZeroTrustToolRegistry


class ToolExecutionError(EngineError):
    """Sanitized error returned when a tool invocation fails or times out."""

    code = "TOOL_EXECUTION_ERROR"
    status_code = 502


@dataclass(frozen=True)
class GatewayContext:
    tenant_id: str
    actor_id: str
    actor_role: str
    execution_id: str
    attempt_id: str
    node_id: str
    state: ExecutionState
    is_speculative: bool = False
    approval_id: str | None = None
    idempotency_key: str = ""
    recursion_depth: int = 0
    max_recursion_depth: int = 10


@dataclass(frozen=True)
class GatewayResult:
    tool_name: str
    tool_version: str
    side_effect_class: SideEffectClass
    output: dict[str, Any]
    latency_ms: float
    args_sha256: str
    injection_signals: tuple[str, ...] = ()
    deduplicated: bool = False


class ZeroTrustToolGateway:
    """Single mandatory enforcement point for every tool and MCP call."""

    def __init__(
        self,
        registry: ZeroTrustToolRegistry,
        *,
        approval_hmac_key: str = "",
        max_concurrent_calls: int = 8,
    ) -> None:
        self._registry = registry
        self._approval_hmac_key = approval_hmac_key
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent_calls))
        self._idempotency_cache: dict[tuple[str, str], GatewayResult] = {}

    async def execute(
        self,
        *,
        ctx: GatewayContext,
        tool_name: str,
        raw_arguments: dict[str, Any],
        session: AsyncSession | None = None,
    ) -> GatewayResult:
        if ctx.recursion_depth > ctx.max_recursion_depth:
            raise PolicyViolationError("Tool recursion depth limit exceeded.")

        tool = self._registry.get(tool_name, tenant_id=ctx.tenant_id)
        if tool is None or not tool.enabled:
            raise PolicyViolationError(f"Tool '{tool_name}' is not allowlisted or is revoked.")

        # Server-side RBAC check (never trusted from LLM output).
        try:
            perm = PermissionCode(tool.required_permission)
        except ValueError as exc:
            raise PolicyViolationError("Tool declares invalid required permission.") from exc
        if not has_permission(ctx.actor_role, perm):
            raise PolicyViolationError(
                f"Role '{ctx.actor_role}' lacks permission '{perm.value}' for '{tool_name}'."
            )

        # Size-limit raw arguments before validation.
        encoded_args = json.dumps(raw_arguments, default=str).encode()
        if len(encoded_args) > tool.max_input_bytes:
            raise PolicyViolationError(f"Arguments for '{tool_name}' exceed max_input_bytes.")

        # Strict schema validation outside the model.
        try:
            validated_model = tool.input_model.model_validate(raw_arguments)
        except ValidationError as exc:
            raise PolicyViolationError(
                f"Tool arguments for '{tool_name}' failed schema validation."
            ) from exc
        normalized_args = validated_model.model_dump(mode="json")
        args_hash = canonical_args_sha256(normalized_args)

        # Enforce side-effect policy & speculative isolation (INV-02 / INV-08).
        needs_approval = (
            tool.requires_approval
            or tool.side_effect_class == SideEffectClass.IRREVERSIBLE_EXTERNAL
        )
        assert_tool_side_effect_allowed(
            ctx.state,
            tool.side_effect_class,
            is_speculative=ctx.is_speculative,
            has_valid_approval=(not needs_approval or ctx.approval_id is not None),
        )

        # Idempotent replay check before running handler or consuming approval again.
        if ctx.idempotency_key:
            cached = self._idempotency_cache.get((ctx.tenant_id, ctx.idempotency_key))
            if cached is not None:
                return GatewayResult(**{**cached.__dict__, "deduplicated": True})

        # Verify and atomically consume bound human approval when required.
        if needs_approval:
            if session is None or not ctx.approval_id:
                raise PolicyViolationError(
                    f"Tool '{tool_name}' requires a verified bound approval record."
                )
            approval_svc = ApprovalService(session, hmac_key=self._approval_hmac_key)
            await approval_svc.verify_and_consume(
                tenant_id=ctx.tenant_id,
                approval_id=ctx.approval_id,
                execution_id=ctx.execution_id,
                node_id=ctx.node_id,
                tool_name=tool.name,
                arguments=normalized_args,
            )

        if tool.handler is None:
            raise ToolExecutionError(f"Tool '{tool_name}' has no executable handler.")

        async with self._semaphore:
            t0 = time.perf_counter()
            try:
                raw_output = await asyncio.wait_for(
                    tool.handler(normalized_args),
                    timeout=tool.timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise ToolExecutionError(
                    f"Tool '{tool_name}' timed out after {tool.timeout_seconds}s."
                ) from exc
            except asyncio.CancelledError:
                raise
            except EngineError:
                raise
            except Exception as exc:
                raise ToolExecutionError(
                    f"Tool '{tool_name}' failed: {type(exc).__name__}"
                ) from exc
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        encoded_out = json.dumps(raw_output, default=str).encode()
        if len(encoded_out) > tool.max_output_bytes:
            raise PolicyViolationError(f"Tool '{tool_name}' output exceeded max_output_bytes.")

        if tool.output_model is not None:
            try:
                raw_output = tool.output_model.model_validate(raw_output).model_dump(mode="json")
            except ValidationError as exc:
                raise ToolExecutionError(
                    f"Tool '{tool_name}' output failed contract validation."
                ) from exc

        # Redact secret patterns and inspect untrusted tool output for prompt-injection signals.
        redacted_output = redact_value(raw_output)
        out_dict = (
            redacted_output if isinstance(redacted_output, dict) else {"value": redacted_output}
        )
        signals = tuple(detect_injection_signals(json.dumps(out_dict, default=str)))

        if session is not None:
            session.add(
                ToolExecutionRecord(
                    tenant_id=ctx.tenant_id,
                    execution_id=ctx.execution_id,
                    attempt_id=ctx.attempt_id,
                    tool_name=tool.name,
                    side_effect_class=tool.side_effect_class.value,
                    args_hash=args_hash,
                    idempotency_key=ctx.idempotency_key
                    or f"{ctx.attempt_id}:{tool.name}:{args_hash[:12]}",
                    policy_decision="allow",
                    status="succeeded",
                    result_hash=canonical_json_hash(out_dict),
                    latency_ms=latency_ms,
                )
            )
            await SqlAuditRepository(session).record(
                tenant_id=ctx.tenant_id,
                actor_id=ctx.actor_id,
                actor_role=ctx.actor_role,
                action="tool.execute",
                resource_type="tool",
                resource_id=tool.name,
                decision="allow",
                details={
                    "side_effect_class": tool.side_effect_class.value,
                    "latency_ms": latency_ms,
                    "injection_signals": list(signals),
                },
            )
            await session.flush()

        result = GatewayResult(
            tool_name=tool.name,
            tool_version=tool.version,
            side_effect_class=tool.side_effect_class,
            output=out_dict,
            latency_ms=latency_ms,
            args_sha256=args_hash,
            injection_signals=signals,
        )
        if ctx.idempotency_key:
            self._idempotency_cache[(ctx.tenant_id, ctx.idempotency_key)] = result
        return result
