"""Cryptographically bound, single-use, tenant-isolated human approval service (INV-08)."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.core.errors import PolicyViolationError
from agent_engine.state.database import utc_now
from agent_engine.state.models import ApprovalRequest
from agent_engine.state.repositories import SqlAuditRepository


def canonical_args_sha256(arguments: dict[str, Any]) -> str:
    """Compute SHA-256 digest of strictly canonicalized tool arguments."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def compute_approval_hmac(
    *,
    hmac_key: str,
    tenant_id: str,
    execution_id: str,
    node_id: str,
    tool_name: str,
    args_sha256: str,
    requested_by: str,
    expires_at_iso: str,
    nonce: str,
    policy_version: str = "1.0.0",
) -> str:
    """Compute HMAC-SHA256 binding every security-relevant approval field."""
    if not hmac_key:
        raise PolicyViolationError("Approval HMAC key is not configured.")
    message = "|".join(
        [
            policy_version,
            tenant_id,
            execution_id,
            node_id,
            tool_name,
            args_sha256,
            requested_by,
            expires_at_iso,
            nonce,
        ]
    )
    return hmac.new(hmac_key.encode(), message.encode(), hashlib.sha256).hexdigest()


class ApprovalService:
    """Persistent approval lifecycle with atomic consumption & separation of duties."""

    def __init__(self, session: AsyncSession, *, hmac_key: str) -> None:
        self._session = session
        self._hmac_key = hmac_key
        self._audit = SqlAuditRepository(session)

    async def request_approval(
        self,
        *,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        requested_by: str,
        ttl_seconds: int = 900,
    ) -> ApprovalRequest:
        args_hash = canonical_args_sha256(arguments)
        expires_at = utc_now() + timedelta(seconds=max(60, min(ttl_seconds, 86_400)))
        nonce = secrets.token_hex(16)
        binding = compute_approval_hmac(
            hmac_key=self._hmac_key,
            tenant_id=tenant_id,
            execution_id=execution_id,
            node_id=node_id,
            tool_name=tool_name,
            args_sha256=args_hash,
            requested_by=requested_by,
            expires_at_iso=expires_at.isoformat(),
            nonce=nonce,
        )
        req = ApprovalRequest(
            tenant_id=tenant_id,
            execution_id=execution_id,
            node_id=node_id,
            tool_name=tool_name,
            args_sha256=args_hash,
            canonical_args={
                "arguments": dict(arguments),
                "nonce": nonce,
                "expires_at_iso": expires_at.isoformat(),
            },
            requested_by=requested_by,
            status="pending",
            hmac_binding=binding,
            expires_at=expires_at,
        )
        self._session.add(req)
        await self._session.flush()
        await self._audit.record(
            tenant_id=tenant_id,
            actor_id=requested_by,
            action="approval.requested",
            resource_type="approval",
            resource_id=req.id,
            decision="allow",
            details={"tool_name": tool_name, "args_sha256": args_hash},
        )
        return req

    async def decide(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        approver_id: str,
        approver_role: str,
        approve: bool,
        allow_self_approval: bool = False,
    ) -> ApprovalRequest:
        req = (
            await self._session.execute(
                select(ApprovalRequest)
                .where(
                    ApprovalRequest.id == approval_id,
                    ApprovalRequest.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if req is None:
            raise LookupError("Approval request not found.")
        if req.status != "pending":
            raise PolicyViolationError(f"Approval request is already '{req.status}'.")
        if req.expires_at <= utc_now():
            req.status = "expired"
            await self._session.flush()
            raise PolicyViolationError("Approval request has expired.")
        if approve and not allow_self_approval and req.requested_by == approver_id:
            raise PolicyViolationError("Self-approval is prohibited (separation of duties).")

        req.decided_by = approver_id
        req.status = "approved" if approve else "rejected"
        await self._session.flush()
        await self._audit.record(
            tenant_id=tenant_id,
            actor_id=approver_id,
            actor_role=approver_role,
            action="approval.approved" if approve else "approval.rejected",
            resource_type="approval",
            resource_id=req.id,
            decision="allow",
        )
        return req

    async def revoke(self, *, tenant_id: str, approval_id: str, actor_id: str) -> ApprovalRequest:
        req = (
            await self._session.execute(
                select(ApprovalRequest)
                .where(
                    ApprovalRequest.id == approval_id,
                    ApprovalRequest.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if req is None:
            raise LookupError("Approval request not found.")
        if req.status == "consumed":
            raise PolicyViolationError("Cannot revoke an already consumed approval.")
        req.status = "rejected"
        await self._session.flush()
        await self._audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="approval.revoked",
            resource_type="approval",
            resource_id=req.id,
            decision="allow",
        )
        return req

    async def verify_and_consume(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        execution_id: str,
        node_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Atomically verify HMAC binding, expiry, tenant, exact args, and mark single-use."""
        current = now or utc_now()
        args_hash = canonical_args_sha256(arguments)

        req = (
            await self._session.execute(
                select(ApprovalRequest)
                .where(
                    ApprovalRequest.id == approval_id,
                    ApprovalRequest.tenant_id == tenant_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if req is None:
            raise PolicyViolationError("Approval record not found for tenant.")
        if req.status != "approved":
            raise PolicyViolationError(f"Approval cannot be consumed in status '{req.status}'.")
        if req.expires_at <= current:
            req.status = "expired"
            await self._session.flush()
            raise PolicyViolationError("Approval has expired.")
        if req.execution_id != execution_id or req.node_id != node_id or req.tool_name != tool_name:
            raise PolicyViolationError("Approval binding mismatch (execution/node/tool).")
        if not hmac.compare_digest(req.args_sha256, args_hash):
            raise PolicyViolationError("Approval arguments were modified after approval.")

        meta = req.canonical_args
        expected_hmac = compute_approval_hmac(
            hmac_key=self._hmac_key,
            tenant_id=req.tenant_id,
            execution_id=req.execution_id,
            node_id=req.node_id,
            tool_name=req.tool_name,
            args_sha256=args_hash,
            requested_by=req.requested_by,
            expires_at_iso=str(meta.get("expires_at_iso", "")),
            nonce=str(meta.get("nonce", "")),
        )
        if not hmac.compare_digest(req.hmac_binding, expected_hmac):
            raise PolicyViolationError("Approval cryptographic HMAC verification failed.")

        # Atomic conditional update guarantees single-use even under concurrent races.
        res = await self._session.execute(
            update(ApprovalRequest)
            .where(
                ApprovalRequest.id == req.id,
                ApprovalRequest.tenant_id == tenant_id,
                ApprovalRequest.status == "approved",
            )
            .values(status="consumed", consumed_at=current)
        )
        if (res.rowcount or 0) != 1:  # type: ignore[attr-defined]
            raise PolicyViolationError("Approval was already consumed concurrently.")

        req.status = "consumed"
        req.consumed_at = current
        await self._session.flush()
        return req
