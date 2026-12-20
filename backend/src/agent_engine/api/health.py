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
    """Readiness probe reporting honest Phase 2 dependency wiring status."""
    settings: Settings = request.app.state.settings
    db_status = (
        "configured" if getattr(request.app.state, "session_factory", None) else "not_configured"
    )
    redis_status = "configured" if settings.redis_url else "not_configured"
    return {
        "status": "ok",
        "phase": "2-durable-runtime",
        "app_env": settings.app_env,
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "dependencies": {
            "postgres": db_status,
            "redis": redis_status,
            "llm_provider": settings.llm_provider,
        },
    }
