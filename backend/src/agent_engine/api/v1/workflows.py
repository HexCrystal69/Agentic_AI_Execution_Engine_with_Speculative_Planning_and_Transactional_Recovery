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
from agent_engine.llm.ollama import OllamaProvider
from agent_engine.llm.provider import LLMProvider
from agent_engine.planner.planner import StructuredDagPlanner
from agent_engine.state.repositories import (
    SqlAuditRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)
from agent_engine.tools.registry import ZeroTrustToolRegistry

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


class CreateWorkflowRequest(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2048)
    dag: WorkflowDagSpec


class CreateWorkflowVersionRequest(StrictModel):
    dag: WorkflowDagSpec


class PlanWorkflowRequest(StrictModel):
    objective: str = Field(min_length=1, max_length=4096)
    max_replans: int = Field(default=2, ge=0, le=5)
    max_planning_tokens: int = Field(default=8000, ge=256, le=32_000)
    committed_nodes: list[str] = Field(default_factory=list, max_length=200)
    seed: int | None = 42


def _resolve_llm_provider(request: Request, settings: Settings) -> LLMProvider:
    injected: LLMProvider | None = getattr(request.app.state, "llm_provider", None)
    if injected is not None:
        return injected
    if settings.llm_provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_default_model,
        )
    raise HTTPException(
        status_code=503,
        detail="LLM provider is disabled; configure LLM_PROVIDER=ollama to enable planning.",
    )


@router.post("/plan")
async def plan_workflow(
    payload: PlanWorkflowRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.WORKFLOW_WRITE)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Generate and deterministically validate a DAG plan from a natural-language objective."""
    settings: Settings = request.app.state.settings
    provider = _resolve_llm_provider(request, settings)
    registry: ZeroTrustToolRegistry = request.app.state.tool_registry
    planner = StructuredDagPlanner(
        provider=provider,
        registry=registry,
        max_replans=payload.max_replans,
        max_planning_tokens=payload.max_planning_tokens,
    )
    outcome = await planner.plan(
        tenant_id=principal.tenant_id,
        objective=payload.objective,
        committed_nodes=frozenset(payload.committed_nodes),
        seed=payload.seed,
    )
    dag_dict = outcome.dag.model_dump(mode="json") if outcome.dag is not None else None
    dag_hash = canonical_json_hash(dag_dict) if dag_dict is not None else None
    validation = (
        validate_dag(
            outcome.dag,
            max_nodes=settings.dag_max_nodes,
            max_edges=settings.dag_max_edges,
            max_depth=settings.dag_max_depth,
            max_spec_branches=settings.speculation_max_branches,
        ).model_dump()
        if outcome.dag is not None
        else None
    )
    await SqlAuditRepository(session).record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="workflow.plan",
        resource_type="workflow_plan",
        resource_id=dag_hash,
        decision="allow" if outcome.accepted else "deny",
        correlation_id=correlation_id_ctx.get(),
        details={
            "accepted": outcome.accepted,
            "total_tokens": outcome.total_tokens,
            "revisions": len(outcome.revisions),
            "escalated_to_human": outcome.escalated_to_human,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "injection_signals": list(outcome.revisions[-1].injection_signals)
            if outcome.revisions
            else [],
        },
    )
    await session.commit()
    return {
        "accepted": outcome.accepted,
        "request_id": correlation_id_ctx.get(),
        "provider": provider.provider_name,
        "model": provider.model_name,
        "dag": dag_dict,
        "dag_hash": dag_hash,
        "validation": validation,
        "total_tokens": outcome.total_tokens,
        "escalated_to_human": outcome.escalated_to_human,
        "failure_reason": outcome.failure_reason,
        "revisions": [
            {
                "revision": rev.revision,
                "dag_hash": rev.dag_hash,
                "model": rev.model,
                "provider": rev.provider,
                "prompt_version": rev.prompt_version,
                "prompt_tokens": rev.prompt_tokens,
                "completion_tokens": rev.completion_tokens,
                "latency_ms": rev.latency_ms,
                "validation_errors": list(rev.validation_errors),
                "injection_signals": list(rev.injection_signals),
                "preserved_committed_nodes": list(rev.preserved_committed_nodes),
            }
            for rev in outcome.revisions
        ],
    }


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
