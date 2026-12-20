"""Argon2id password hashing, password policy, and strict JWT token utilities."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from agent_engine.core.errors import EngineError

JWT_ALLOWED_ALGORITHM = "HS256"
JWT_ISSUER = "agent-execution-engine"
JWT_AUDIENCE = "agent-execution-engine-api"

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

# Pre-computed dummy hash for constant-work login checks when user does not exist.
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("Dummy-Constant-Time-Guard-Value-!9")

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"[0-9]")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9]")


class AuthenticationError(EngineError):
    """Raised when credentials or tokens are invalid, expired, or revoked."""

    code = "AUTHENTICATION_FAILED"
    status_code = 401


class AuthorizationError(EngineError):
    """Raised when an authenticated principal lacks required permission or tenant scope."""

    code = "FORBIDDEN"
    status_code = 403


class WeakPasswordError(EngineError):
    """Raised when a password fails policy checks."""

    code = "WEAK_PASSWORD"
    status_code = 422


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Verified server-derived identity context (never sourced from client headers/body)."""

    user_id: str
    tenant_id: str
    role: str
    token_id: str
    email: str = ""


def validate_password_policy(password: str) -> None:
    """Enforce strong password complexity and length bounds."""
    if len(password) < 12 or len(password) > 128:
        raise WeakPasswordError("Password must be between 12 and 128 characters long.")
    if not (
        _UPPER_RE.search(password)
        and _LOWER_RE.search(password)
        and _DIGIT_RE.search(password)
        and _SPECIAL_RE.search(password)
    ):
        raise WeakPasswordError(
            "Password must include uppercase, lowercase, digit, and special characters."
        )


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a password against an Argon2id hash without raising on mismatch."""
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """Perform Argon2id work when a login email is unknown to resist user enumeration timing."""
    verify_password(_DUMMY_PASSWORD_HASH, password)


def hash_opaque_token(raw_token: str) -> str:
    """Hash a high-entropy refresh/session token with SHA-256 for storage."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


def generate_refresh_token() -> str:
    """Generate a cryptographically strong opaque refresh token."""
    return secrets.token_urlsafe(48)


def create_access_token(
    *,
    secret_key: str,
    user_id: str,
    tenant_id: str,
    role: str,
    ttl_seconds: int = 900,
) -> tuple[str, str, datetime]:
    """Mint a short-lived signed JWT access token with strict claims."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    jti = str(uuid.uuid4())
    payload: dict[str, Any] = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": user_id,
        "tid": tenant_id,
        "role": role,
        "typ": "access",
        "jti": jti,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    encoded = jwt.encode(payload, secret_key, algorithm=JWT_ALLOWED_ALGORITHM)
    return encoded, jti, expires_at


def decode_access_token(*, token: str, secret_key: str) -> AuthenticatedPrincipal:
    """Validate JWT signature, algorithm allowlist, issuer, audience, expiry, and claim types."""
    try:
        claims = jwt.decode(
            token,
            secret_key,
            algorithms=[JWT_ALLOWED_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["iss", "aud", "sub", "tid", "role", "typ", "jti", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc

    if claims.get("typ") != "access":
        raise AuthenticationError("Invalid token type.")

    sub = claims.get("sub")
    tid = claims.get("tid")
    role = claims.get("role")
    jti = claims.get("jti")
    if not all(isinstance(v, str) and v for v in (sub, tid, role, jti)):
        raise AuthenticationError("Malformed token claims.")

    return AuthenticatedPrincipal(
        user_id=str(sub), tenant_id=str(tid), role=str(role), token_id=str(jti)
    )
