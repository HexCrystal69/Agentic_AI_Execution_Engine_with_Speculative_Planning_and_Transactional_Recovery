"""Version 1 tool discovery, admin revocation, model catalog, and audit APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import get_db_session, require_permission
from agent_engine.auth.permissions import PermissionCode
from agent_engine.auth.security import AuthenticatedPrincipal
from agent_engine.llm.gpu_admission import LOCAL_MODEL_CATALOG
from agent_engine.state.models import AuditRecord
from agent_engine.tools.registry import ZeroTrustToolRegistry

router = APIRouter(prefix="/api/v1", tags=["tools-models-audit"])


@router.get("/tools")
async def list_tools(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_READ)),
) -> dict[str, object]:
    registry: ZeroTrustToolRegistry = request.app.state.tool_registry
    tools = registry.list_for_tenant(principal.tenant_id)
    return {
        "items": [
            {
                "name": t.name,
                "version": t.version,
                "description": t.description,
                "side_effect_class": t.side_effect_class.value,
                "requires_approval": t.requires_approval,
                "enabled": t.enabled,
                "source": t.source,
                "fingerprint": t.fingerprint,
            }
            for t in tools
        ]
    }


@router.post("/tools/{tool_name}/revoke")
async def revoke_tool(
    tool_name: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.TENANT_ADMIN)),
) -> dict[str, object]:
    registry: ZeroTrustToolRegistry = request.app.state.tool_registry
    try:
        t = registry.revoke(tool_name, is_admin=(principal.role == "admin"))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Tool not found.") from exc
    return {"name": t.name, "enabled": t.enabled}


@router.get("/models")
async def list_models(
    _principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_READ)),
) -> dict[str, object]:
    return {
        "items": [
            {
                "provider": c.provider,
                "model": c.model,
                "structured_output": c.structured_output,
                "tool_calling": c.tool_calling,
                "thinking": c.thinking,
                "context_window": c.context_window,
                "estimated_vram_gb": c.estimated_vram_gb,
                "is_local": c.is_local,
            }
            for c in LOCAL_MODEL_CATALOG.values()
        ]
    }


@router.get("/audit")
async def list_audit_records(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.AUDIT_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    base = select(AuditRecord).where(AuditRecord.tenant_id == principal.tenant_id)
    total = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (await session.execute(base.order_by(AuditRecord.id.desc()).offset(offset).limit(limit)))
        .scalars()
        .all()
    )
    return {
        "total": int(total),
        "items": [
            {
                "id": r.id,
                "actor_id": r.actor_id,
                "actor_role": r.actor_role,
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "decision": r.decision,
                "details": r.details,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }
