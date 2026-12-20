"""Liveness and readiness probe endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from agent_engine import SCHEMA_VERSION, __version__
from agent_engine.core.config import Settings

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def liveness() -> dict[str, str]:
    """Process liveness probe (no external dependency checks)."""
    return {"status": "ok", "version": __version__}


@router.get("/ready")
async def readiness(request: Request) -> dict[str, object]:
    """Readiness probe reporting honest Phase 0 dependency wiring status."""
    settings: Settings = request.app.state.settings
    return {
        "status": "ok",
        "phase": "1-foundations",
        "app_env": settings.app_env,
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "dependencies": {
            "postgres": "not_configured_in_phase_1",
            "redis": "not_configured_in_phase_1",
            "llm_provider": settings.llm_provider,
        },
    }
