"""Version 1 human approval endpoints (/api/v1/approvals)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import get_db_session, require_permission
from agent_engine.auth.permissions import PermissionCode
from agent_engine.auth.security import AuthenticatedPrincipal
from agent_engine.core.config import Settings
from agent_engine.domain.schemas import StrictModel
from agent_engine.security.approval import ApprovalService
from agent_engine.state.models import ApprovalRequest

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


class CreateApprovalRequest(StrictModel):
    execution_id: str = Field(min_length=1, max_length=36)
    node_id: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    ttl_seconds: int = Field(default=900, ge=60, le=86_400)


class ApprovalDecisionRequest(StrictModel):
    approve: bool


@router.post("", status_code=201)
async def create_approval(
    payload: CreateApprovalRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.EXECUTION_START)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    svc = ApprovalService(session, hmac_key=settings.approval_hmac_key)
    req = await svc.request_approval(
        tenant_id=principal.tenant_id,
        execution_id=payload.execution_id,
        node_id=payload.node_id,
        tool_name=payload.tool_name,
        arguments=payload.arguments,
        requested_by=principal.user_id,
        ttl_seconds=payload.ttl_seconds,
    )
    await session.commit()
    return {
        "id": req.id,
        "status": req.status,
        "tool_name": req.tool_name,
        "args_sha256": req.args_sha256,
        "expires_at": req.expires_at.isoformat(),
    }


@router.get("")
async def list_approvals(
    status: str | None = Query(default=None, max_length=32, pattern=r"^[a-z_]+$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.APPROVAL_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    base = select(ApprovalRequest).where(ApprovalRequest.tenant_id == principal.tenant_id)
    if status:
        base = base.where(ApprovalRequest.status == status)
    total = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                base.order_by(ApprovalRequest.created_at.desc()).offset(offset).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "total": int(total),
        "items": [
            {
                "id": r.id,
                "execution_id": r.execution_id,
                "node_id": r.node_id,
                "tool_name": r.tool_name,
                "args_sha256": r.args_sha256,
                "status": r.status,
                "requested_by": r.requested_by,
                "decided_by": r.decided_by,
                "expires_at": r.expires_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.post("/{approval_id}/decision")
async def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.APPROVAL_DECIDE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    svc = ApprovalService(session, hmac_key=settings.approval_hmac_key)
    try:
        req = await svc.decide(
            tenant_id=principal.tenant_id,
            approval_id=approval_id,
            approver_id=principal.user_id,
            approver_role=principal.role,
            approve=payload.approve,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Approval request not found.") from exc
    await session.commit()
    return {"id": req.id, "status": req.status, "decided_by": req.decided_by}


@router.post("/{approval_id}/revoke")
async def revoke_approval(
    approval_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.APPROVAL_DECIDE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    svc = ApprovalService(session, hmac_key=settings.approval_hmac_key)
    try:
        req = await svc.revoke(
            tenant_id=principal.tenant_id,
            approval_id=approval_id,
            actor_id=principal.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Approval request not found.") from exc
    await session.commit()
    return {"id": req.id, "status": req.status}
