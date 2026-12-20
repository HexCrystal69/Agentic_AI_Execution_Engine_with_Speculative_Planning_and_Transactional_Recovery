"""Version 1 authenticated workflow CRUD and immutable versioning endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import get_db_session, require_permission
from agent_engine.auth.permissions import PermissionCode
from agent_engine.auth.security import AuthenticatedPrincipal
from agent_engine.core.config import Settings
from agent_engine.core.logging import correlation_id_ctx
from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import StrictModel, WorkflowDagSpec
from agent_engine.state.repositories import (
    SqlAuditRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


class CreateWorkflowRequest(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2048)
    dag: WorkflowDagSpec


class CreateWorkflowVersionRequest(StrictModel):
    dag: WorkflowDagSpec


@router.post("", status_code=201)
async def create_workflow(
    payload: CreateWorkflowRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_WRITE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    validation = validate_dag(
        payload.dag,
        max_nodes=settings.dag_max_nodes,
        max_edges=settings.dag_max_edges,
        max_depth=settings.dag_max_depth,
        max_spec_branches=settings.speculation_max_branches,
    )
    repo = SqlWorkflowRepository(session)
    try:
        wf = await repo.create_workflow(
            tenant_id=principal.tenant_id,
            name=payload.name,
            description=payload.description,
            created_by=principal.user_id,
        )
        wv = await repo.create_version(
            tenant_id=principal.tenant_id,
            workflow_id=wf.id,
            dag=payload.dag,
            dag_hash=canonical_json_hash(payload.dag.model_dump(mode="json")),
            created_by=principal.user_id,
        )
        await SqlAuditRepository(session).record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            actor_role=principal.role,
            action="workflow.create",
            resource_type="workflow",
            resource_id=wf.id,
            decision="allow",
            correlation_id=correlation_id_ctx.get(),
            details={"version_id": wv.id, "version_number": wv.version_number},
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Workflow name already exists.") from exc

    return {
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "latest_version": wv.version_number,
        "version_id": wv.id,
        "dag_hash": wv.dag_hash,
        "validation": validation.model_dump(),
    }


@router.get("")
async def list_workflows(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    repo = SqlWorkflowRepository(session)
    items, total = await repo.list_workflows(
        tenant_id=principal.tenant_id, offset=offset, limit=limit
    )
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": [
            {
                "id": wf.id,
                "name": wf.name,
                "description": wf.description,
                "latest_version": wf.latest_version,
                "created_at": wf.created_at.isoformat(),
            }
            for wf in items
        ],
    }


@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_READ)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    repo = SqlWorkflowRepository(session)
    wf = await repo.get_workflow(tenant_id=principal.tenant_id, workflow_id=workflow_id)
    if wf is None:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    latest = await repo.get_latest_version(tenant_id=principal.tenant_id, workflow_id=wf.id)
    return {
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "latest_version": wf.latest_version,
        "latest_version_id": latest.id if latest else None,
        "dag_hash": latest.dag_hash if latest else None,
        "dag": latest.dag_json if latest else None,
        "created_at": wf.created_at.isoformat(),
    }


@router.post("/{workflow_id}/versions", status_code=201)
async def create_workflow_version(
    workflow_id: str,
    payload: CreateWorkflowVersionRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_WRITE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    validate_dag(
        payload.dag,
        max_nodes=settings.dag_max_nodes,
        max_edges=settings.dag_max_edges,
        max_depth=settings.dag_max_depth,
        max_spec_branches=settings.speculation_max_branches,
    )
    repo = SqlWorkflowRepository(session)
    try:
        wv = await repo.create_version(
            tenant_id=principal.tenant_id,
            workflow_id=workflow_id,
            dag=payload.dag,
            dag_hash=canonical_json_hash(payload.dag.model_dump(mode="json")),
            created_by=principal.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Workflow not found.") from exc

    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="workflow.version_create",
        resource_type="workflow",
        resource_id=workflow_id,
        decision="allow",
        correlation_id=correlation_id_ctx.get(),
        details={"version_id": wv.id, "version_number": wv.version_number},
    )
    await session.commit()
    return {
        "workflow_id": workflow_id,
        "version_id": wv.id,
        "version_number": wv.version_number,
        "dag_hash": wv.dag_hash,
    }
