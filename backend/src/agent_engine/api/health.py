"""Liveness (process-only) and bounded live readiness probe endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from agent_engine import SCHEMA_VERSION, __version__
from agent_engine.core.config import Settings

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def liveness() -> dict[str, str]:
    """Process liveness probe (strictly independent of downstream dependencies)."""
    return {"status": "ok", "version": __version__}


@router.get("/ready")
async def readiness(request: Request) -> JSONResponse:
    """Bounded live readiness probe verifying configured PostgreSQL and Redis connectivity."""
    settings: Settings = request.app.state.settings
    timeout = settings.readiness_check_timeout_seconds
    deps: dict[str, str] = {"llm_provider": settings.llm_provider}
    healthy = True

    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        deps["postgres"] = "not_configured"
    else:
        try:

            async def _ping_pg() -> None:
                async with session_factory() as session:
                    await session.execute(text("SELECT 1"))

            await asyncio.wait_for(_ping_pg(), timeout=timeout)
            deps["postgres"] = "ok"
        except Exception:
            deps["postgres"] = "unavailable"
            healthy = False

    redis_client = getattr(request.app.state, "redis_client", None)
    if redis_client is None:
        deps["redis"] = "configured" if settings.redis_url else "not_configured"
    else:
        try:
            pong = await asyncio.wait_for(redis_client.ping(), timeout=timeout)
            deps["redis"] = "ok" if pong else "unavailable"
            if not pong:
                healthy = False
        except Exception:
            deps["redis"] = "unavailable"
            healthy = False

    llm_provider = getattr(request.app.state, "llm_provider", None)
    if settings.llm_provider == "ollama" and llm_provider is not None:
        try:
            ok = await asyncio.wait_for(llm_provider.check_available(), timeout=timeout)
            deps["ollama"] = "ok" if ok else "unavailable"
        except Exception:
            deps["ollama"] = "unavailable"
    else:
        deps["ollama"] = "disabled"

    status_code = 200 if healthy else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ok" if healthy else "degraded",
            "phase": "4-5",
            "app_env": settings.app_env,
            "version": __version__,
            "schema_version": SCHEMA_VERSION,
            "dependencies": deps,
        },
    )
