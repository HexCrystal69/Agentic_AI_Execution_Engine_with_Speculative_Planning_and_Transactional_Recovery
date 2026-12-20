"""Phase 0 read-only metadata and stateless DAG validation endpoints (/api/v1)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from agent_engine import SCHEMA_VERSION, __version__
from agent_engine.core.config import Settings
from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import DagValidationResult, WorkflowDagSpec
from agent_engine.domain.states import state_machine_snapshot

router = APIRouter(prefix="/api/v1", tags=["v1"])


@router.get("/meta")
async def get_meta(request: Request) -> dict[str, object]:
    """Return API version, schema version, limits, and formal state machine definition."""
    settings: Settings = request.app.state.settings
    return {
        "app_name": settings.app_name,
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "app_env": settings.app_env,
        "limits": {
            "dag_max_nodes": settings.dag_max_nodes,
            "dag_max_edges": settings.dag_max_edges,
            "dag_max_depth": settings.dag_max_depth,
            "max_request_body_bytes": settings.max_request_body_bytes,
            "speculation_max_branches": settings.speculation_max_branches,
        },
        "state_machine": state_machine_snapshot(),
    }


@router.post("/workflows/validate", response_model=DagValidationResult)
async def validate_workflow_dag(
    payload: WorkflowDagSpec,
    request: Request,
) -> DagValidationResult:
    """Statelessly validate DAG structure, cycles, speculation side effects, and bounds."""
    settings: Settings = request.app.state.settings
    return validate_dag(
        payload,
        max_nodes=settings.dag_max_nodes,
        max_edges=settings.dag_max_edges,
        max_depth=settings.dag_max_depth,
        max_spec_branches=settings.speculation_max_branches,
    )
