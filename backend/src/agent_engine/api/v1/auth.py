"""Version 1 authentication & user provisioning endpoints (/api/v1/auth)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.dependencies import (
    get_current_principal,
    get_db_session,
    require_permission,
)
from agent_engine.auth.permissions import PermissionCode, RoleName, permissions_for_role
from agent_engine.auth.security import AuthenticatedPrincipal, AuthenticationError
from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.core.logging import correlation_id_ctx
from agent_engine.domain.schemas import StrictModel
from agent_engine.security.rate_limit import (
    SlidingWindowRateLimiter,
    parse_trusted_proxies,
    resolve_client_ip,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
auth_rate_limiter = SlidingWindowRateLimiter(window_seconds=60)


class RegisterTenantRequest(StrictModel):
    tenant_name: str = Field(min_length=2, max_length=160)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=12, max_length=128)
    full_name: str = Field(default="", max_length=160)


class ProvisionMemberRequest(StrictModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=12, max_length=128)
    role_name: RoleName
    full_name: str = Field(default="", max_length=160)


class LoginRequest(StrictModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(StrictModel):
    refresh_token: str = Field(min_length=20, max_length=256)


class TokenResponse(StrictModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token scheme, not a credential
    expires_in: int
    user_id: str
    tenant_id: str
    role: str


async def _enforce_ip_limit(request: Request, settings: Settings, bucket: str) -> None:
    redis_client = getattr(request.app.state, "redis_client", None)
    client_ip = resolve_client_ip(request, parse_trusted_proxies(settings.trusted_proxy_cidrs))
    await auth_rate_limiter.check(
        key=f"rl:auth:{bucket}:ip:{client_ip}",
        limit=settings.auth_rate_limit_per_ip_per_minute,
        redis_client=redis_client,
    )


@router.post("/register", status_code=201)
async def register_tenant(
    payload: RegisterTenantRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    settings: Settings = request.app.state.settings
    await _enforce_ip_limit(request, settings, "register")
    service = AuthService(session, settings)
    tenant, user, membership = await service.register_tenant_admin(
        tenant_name=payload.tenant_name,
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
        correlation_id=correlation_id_ctx.get(),
    )
    await session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "role": membership.role_name,
    }


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> TokenResponse:
    settings: Settings = request.app.state.settings
    redis_client = getattr(request.app.state, "redis_client", None)
    await _enforce_ip_limit(request, settings, "login")
    await auth_rate_limiter.check(
        key=f"rl:auth:login:acct:{payload.email.strip().lower()}",
        limit=settings.auth_rate_limit_per_account_per_minute,
        redis_client=redis_client,
    )
    service = AuthService(session, settings)
    try:
        pair = await service.login(
            email=payload.email,
            password=payload.password,
            correlation_id=correlation_id_ctx.get(),
        )
    except AuthenticationError:
        # Persist failed-attempt counters, lockout timestamps, and audit records.
        await session.commit()
        raise
    await session.commit()
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        expires_in=pair.expires_in,
        user_id=pair.user_id,
        tenant_id=pair.tenant_id,
        role=pair.role,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(
    payload: RefreshRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> TokenResponse:
    settings: Settings = request.app.state.settings
    await _enforce_ip_limit(request, settings, "refresh")
    service = AuthService(session, settings)
    try:
        pair = await service.refresh(
            raw_refresh_token=payload.refresh_token,
            correlation_id=correlation_id_ctx.get(),
        )
    except AuthenticationError:
        # Persist refresh-family revocation and reuse-detection audit logs.
        await session.commit()
        raise
    await session.commit()
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        expires_in=pair.expires_in,
        user_id=pair.user_id,
        tenant_id=pair.tenant_id,
        role=pair.role,
    )


@router.post("/logout", status_code=204)
async def logout(
    payload: RefreshRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    settings: Settings = request.app.state.settings
    service = AuthService(session, settings)
    await service.logout(
        raw_refresh_token=payload.refresh_token,
        correlation_id=correlation_id_ctx.get(),
    )
    await session.commit()
    return Response(status_code=204)


@router.get("/me")
async def me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, object]:
    return {
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "role": principal.role,
        "permissions": sorted(p.value for p in permissions_for_role(principal.role)),
    }


@router.post("/members", status_code=201)
async def provision_member(
    payload: ProvisionMemberRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(PermissionCode.TENANT_ADMIN)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    settings: Settings = request.app.state.settings
    service = AuthService(session, settings)
    user, membership = await service.provision_member(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role,
        email=payload.email,
        password=payload.password,
        role_name=payload.role_name,
        full_name=payload.full_name,
        correlation_id=correlation_id_ctx.get(),
    )
    await session.commit()
    return {
        "user_id": user.id,
        "tenant_id": principal.tenant_id,
        "role": membership.role_name,
    }
