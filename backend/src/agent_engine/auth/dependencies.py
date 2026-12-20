"""FastAPI dependency guards for JWT authentication, RBAC, and DB sessions."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from typing import Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.permissions import PermissionCode, has_permission
from agent_engine.auth.security import (
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthorizationError,
    decode_access_token,
)
from agent_engine.core.config import Settings
from agent_engine.state.database import session_scope

_bearer = HTTPBearer(auto_error=False)


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """Yield a request-scoped AsyncSession from app state."""
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise RuntimeError("Database session factory is not configured.")
    async for session in session_scope(factory):
        yield session


def _get_signing_key(settings: Settings) -> str:
    if not settings.secret_key:
        raise AuthenticationError("Server signing key not configured.")
    return settings.secret_key


async def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedPrincipal:
    """Extract and cryptographically verify the caller's Bearer JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing or malformed Bearer authorization header.")
    settings: Settings = request.app.state.settings
    return decode_access_token(
        token=credentials.credentials,
        secret_key=_get_signing_key(settings),
    )


def require_permission(required: PermissionCode) -> Callable[..., Any]:
    """Build a FastAPI dependency enforcing server-side RBAC permission checks."""

    async def _guard(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
    ) -> AuthenticatedPrincipal:
        if not has_permission(principal.role, required):
            raise AuthorizationError(f"Missing required permission: {required.value}")
        return principal

    return _guard
