"""Authentication service: provisioning, login, refresh rotation, reuse detection, logout."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.security import (
    AuthenticationError,
    create_access_token,
    generate_refresh_token,
    hash_opaque_token,
    hash_password,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from agent_engine.core.config import Settings
from agent_engine.core.errors import EngineError
from agent_engine.state.database import utc_now
from agent_engine.state.models import RefreshSession, Tenant, TenantMembership, User
from agent_engine.state.repositories import SqlAuditRepository


class ConflictError(EngineError):
    """Raised when a unique resource constraint would be violated."""

    code = "CONFLICT"
    status_code = 409


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    user_id: str
    tenant_id: str
    role: str


class AuthService:
    """Secure authentication & session lifecycle backed by PostgreSQL."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._audit = SqlAuditRepository(session)

    async def register_tenant_admin(
        self,
        *,
        tenant_name: str,
        email: str,
        password: str,
        full_name: str = "",
        correlation_id: str | None = None,
    ) -> tuple[Tenant, User, TenantMembership]:
        """Provision a brand-new isolated tenant and its initial admin user."""
        validate_password_policy(password)
        normalized_email = email.strip().lower()
        existing_user = (
            await self._session.execute(select(User).where(User.email == normalized_email))
        ).scalar_one_or_none()
        if existing_user is not None:
            # Generic conflict error to minimize enumeration metadata.
            raise ConflictError("Unable to register account with supplied details.")

        existing_tenant = (
            await self._session.execute(select(Tenant).where(Tenant.name == tenant_name.strip()))
        ).scalar_one_or_none()
        if existing_tenant is not None:
            raise ConflictError("Unable to register account with supplied details.")

        tenant = Tenant(name=tenant_name.strip(), status="active")
        user = User(
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=full_name.strip(),
            is_active=True,
        )
        self._session.add(tenant)
        self._session.add(user)
        await self._session.flush()

        membership = TenantMembership(
            tenant_id=tenant.id,
            user_id=user.id,
            role_name=RoleName.ADMIN.value,
            is_active=True,
        )
        self._session.add(membership)
        await self._session.flush()

        await self._audit.record(
            tenant_id=tenant.id,
            actor_id=user.id,
            actor_role=RoleName.ADMIN.value,
            action="auth.register_tenant_admin",
            resource_type="tenant",
            resource_id=tenant.id,
            decision="allow",
            correlation_id=correlation_id,
        )
        return tenant, user, membership

    async def provision_member(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        actor_role: str,
        email: str,
        password: str,
        role_name: RoleName,
        full_name: str = "",
        correlation_id: str | None = None,
    ) -> tuple[User, TenantMembership]:
        """Provision a user inside an existing tenant (admin-controlled)."""
        validate_password_policy(password)
        normalized_email = email.strip().lower()
        existing = (
            await self._session.execute(select(User).where(User.email == normalized_email))
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("User already exists.")

        user = User(
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=full_name.strip(),
            is_active=True,
        )
        self._session.add(user)
        await self._session.flush()

        membership = TenantMembership(
            tenant_id=tenant_id,
            user_id=user.id,
            role_name=role_name.value,
            is_active=True,
        )
        self._session.add(membership)
        await self._session.flush()

        await self._audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_role=actor_role,
            action="auth.provision_member",
            resource_type="user",
            resource_id=user.id,
            decision="allow",
            correlation_id=correlation_id,
            details={"assigned_role": role_name.value},
        )
        return user, membership

    async def login(
        self,
        *,
        email: str,
        password: str,
        correlation_id: str | None = None,
    ) -> TokenPair:
        """Authenticate with Argon2id verification, lockout guard, and generic errors."""
        now = utc_now()
        normalized_email = email.strip().lower()
        user = (
            await self._session.execute(
                select(User).where(User.email == normalized_email).with_for_update()
            )
        ).scalar_one_or_none()

        if user is None or not user.is_active:
            verify_dummy_password(password)
            await self._audit.record(
                action="auth.login",
                resource_type="user",
                decision="deny",
                correlation_id=correlation_id,
                details={"reason": "invalid_credentials"},
            )
            raise AuthenticationError("Invalid email or password.")

        if user.locked_until is not None and user.locked_until > now:
            await self._audit.record(
                actor_id=user.id,
                action="auth.login",
                resource_type="user",
                resource_id=user.id,
                decision="deny",
                correlation_id=correlation_id,
                details={"reason": "account_locked"},
            )
            raise AuthenticationError("Invalid email or password.")

        if not verify_password(user.password_hash, password):
            user.failed_login_count += 1
            if user.failed_login_count >= self._settings.max_login_failures:
                user.locked_until = now + timedelta(seconds=self._settings.login_lockout_seconds)
            await self._audit.record(
                actor_id=user.id,
                action="auth.login",
                resource_type="user",
                resource_id=user.id,
                decision="deny",
                correlation_id=correlation_id,
                details={"reason": "bad_password"},
            )
            await self._session.flush()
            raise AuthenticationError("Invalid email or password.")

        membership = (
            await self._session.execute(
                select(TenantMembership)
                .where(
                    TenantMembership.user_id == user.id,
                    TenantMembership.is_active.is_(True),
                )
                .order_by(TenantMembership.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if membership is None:
            raise AuthenticationError("Invalid email or password.")

        user.failed_login_count = 0
        user.locked_until = None
        pair = await self._issue_tokens(
            user_id=user.id,
            tenant_id=membership.tenant_id,
            role_name=membership.role_name,
            family_id=str(uuid.uuid4()),
        )
        await self._audit.record(
            tenant_id=membership.tenant_id,
            actor_id=user.id,
            actor_role=membership.role_name,
            action="auth.login",
            resource_type="session",
            decision="allow",
            correlation_id=correlation_id,
        )
        return pair

    async def refresh(
        self,
        *,
        raw_refresh_token: str,
        correlation_id: str | None = None,
    ) -> TokenPair:
        """Rotate refresh token; detect reuse and revoke entire token family."""
        now = utc_now()
        token_hash = hash_opaque_token(raw_refresh_token)
        session_row = (
            await self._session.execute(
                select(RefreshSession)
                .where(RefreshSession.token_hash == token_hash)
                .with_for_update()
            )
        ).scalar_one_or_none()

        if session_row is None:
            raise AuthenticationError("Invalid refresh token.")

        if session_row.revoked_at is not None:
            # Refresh token reuse detected! Revoke entire family immediately.
            await self._revoke_family(
                family_id=session_row.family_id,
                reason="refresh_token_reuse_detected",
            )
            await self._audit.record(
                tenant_id=session_row.tenant_id,
                actor_id=session_row.user_id,
                action="auth.refresh_reuse_detected",
                resource_type="session_family",
                resource_id=session_row.family_id,
                decision="deny",
                correlation_id=correlation_id,
            )
            raise AuthenticationError("Refresh token revoked due to reuse detection.")

        if session_row.expires_at <= now:
            session_row.revoked_at = now
            session_row.revocation_reason = "expired"
            await self._session.flush()
            raise AuthenticationError("Refresh token expired.")

        membership = (
            await self._session.execute(
                select(TenantMembership).where(
                    TenantMembership.user_id == session_row.user_id,
                    TenantMembership.tenant_id == session_row.tenant_id,
                    TenantMembership.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if membership is None:
            await self._revoke_family(family_id=session_row.family_id, reason="membership_inactive")
            raise AuthenticationError("Account membership is inactive.")

        new_pair = await self._issue_tokens(
            user_id=session_row.user_id,
            tenant_id=membership.tenant_id,
            role_name=membership.role_name,
            family_id=session_row.family_id,
        )
        new_hash = hash_opaque_token(new_pair.refresh_token)
        new_row = (
            await self._session.execute(
                select(RefreshSession).where(RefreshSession.token_hash == new_hash)
            )
        ).scalar_one()

        session_row.revoked_at = now
        session_row.revocation_reason = "rotated"
        session_row.replaced_by_id = new_row.id
        await self._session.flush()
        return new_pair

    async def logout(
        self,
        *,
        raw_refresh_token: str,
        actor_id: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        """Revoke the entire session family for the supplied refresh token."""
        token_hash = hash_opaque_token(raw_refresh_token)
        session_row = (
            await self._session.execute(
                select(RefreshSession).where(RefreshSession.token_hash == token_hash)
            )
        ).scalar_one_or_none()
        if session_row is None:
            return
        await self._revoke_family(family_id=session_row.family_id, reason="logout")
        await self._audit.record(
            tenant_id=session_row.tenant_id,
            actor_id=actor_id or session_row.user_id,
            action="auth.logout",
            resource_type="session_family",
            resource_id=session_row.family_id,
            decision="allow",
            correlation_id=correlation_id,
        )

    async def _revoke_family(self, *, family_id: str, reason: str) -> None:
        stmt = (
            update(RefreshSession)
            .where(
                RefreshSession.family_id == family_id,
                RefreshSession.revoked_at.is_(None),
            )
            .values(revoked_at=utc_now(), revocation_reason=reason)
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def _issue_tokens(
        self,
        *,
        user_id: str,
        tenant_id: str,
        role_name: str,
        family_id: str,
    ) -> TokenPair:
        if not self._settings.secret_key:
            raise AuthenticationError("Server signing key not configured.")
        access_token, _jti, _exp = create_access_token(
            secret_key=self._settings.secret_key,
            user_id=user_id,
            tenant_id=tenant_id,
            role=role_name,
            ttl_seconds=self._settings.jwt_access_ttl_seconds,
        )
        raw_refresh = generate_refresh_token()
        refresh_row = RefreshSession(
            family_id=family_id,
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash=hash_opaque_token(raw_refresh),
            expires_at=utc_now() + timedelta(seconds=self._settings.jwt_refresh_ttl_seconds),
        )
        self._session.add(refresh_row)
        await self._session.flush()
        return TokenPair(
            access_token=access_token,
            refresh_token=raw_refresh,
            token_type="bearer",  # noqa: S106  # nosec B106 - OAuth2 token scheme
            expires_in=self._settings.jwt_access_ttl_seconds,
            user_id=user_id,
            tenant_id=tenant_id,
            role=role_name,
        )
