"""Unit and security tests for Argon2id, password policy, JWT validation, and RBAC."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from agent_engine.auth.permissions import PermissionCode, RoleName, has_permission
from agent_engine.auth.security import (
    JWT_AUDIENCE,
    JWT_ISSUER,
    AuthenticationError,
    WeakPasswordError,
    create_access_token,
    decode_access_token,
    hash_password,
    validate_password_policy,
    verify_password,
)
from agent_engine.scheduler.runtime import compute_backoff_seconds

SIGNING_KEY = "x9K2mP7qR4tV8wZ1bN6cF3hJ5lM0yQ2sU4vW7xZ9aB1c"


@pytest.mark.unit
@pytest.mark.security
def test_argon2id_hash_and_verify() -> None:
    pw = "Strong-Passw0rd!2026"
    digest = hash_password(pw)
    assert digest.startswith("$argon2id$")
    assert verify_password(digest, pw) is True
    assert verify_password(digest, "Wrong-Passw0rd!2026") is False


@pytest.mark.unit
@pytest.mark.security
@pytest.mark.parametrize(
    "weak",
    [
        "short1!A",
        "alllowercase123!",
        "ALLUPPERCASE123!",
        "NoDigitsHere!Abc",
        "NoSpecialChars123A",
    ],
)
def test_password_policy_rejects_weak_passwords(weak: str) -> None:
    with pytest.raises(WeakPasswordError):
        validate_password_policy(weak)


@pytest.mark.unit
@pytest.mark.security
def test_jwt_valid_roundtrip_and_tamper_rejection() -> None:
    token, jti, _exp = create_access_token(
        secret_key=SIGNING_KEY,
        user_id="user-1",
        tenant_id="tenant-1",
        role="operator",
        ttl_seconds=300,
    )
    principal = decode_access_token(token=token, secret_key=SIGNING_KEY)
    assert principal.user_id == "user-1"
    assert principal.tenant_id == "tenant-1"
    assert principal.role == "operator"
    assert principal.token_id == jti

    # Wrong signing key.
    with pytest.raises(AuthenticationError):
        decode_access_token(token=token, secret_key="z" * 44)

    # Expired token.
    expired_token, _j, _e = create_access_token(
        secret_key=SIGNING_KEY,
        user_id="user-1",
        tenant_id="tenant-1",
        role="operator",
        ttl_seconds=-5,
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(token=expired_token, secret_key=SIGNING_KEY)

    # Wrong algorithm (HS384 / none).
    wrong_alg = jwt.encode(
        {
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "sub": "user-1",
            "tid": "tenant-1",
            "role": "admin",
            "typ": "access",
            "jti": "j1",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        SIGNING_KEY,
        algorithm="HS384",
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(token=wrong_alg, secret_key=SIGNING_KEY)

    # Wrong issuer / audience / token type.
    for overrides in (
        {"iss": "evil-issuer"},
        {"aud": "other-api"},
        {"typ": "refresh"},
    ):
        claims = {
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "sub": "u1",
            "tid": "t1",
            "role": "admin",
            "typ": "access",
            "jti": "j1",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        }
        claims.update(overrides)
        bad = jwt.encode(claims, SIGNING_KEY, algorithm="HS256")
        with pytest.raises(AuthenticationError):
            decode_access_token(token=bad, secret_key=SIGNING_KEY)


@pytest.mark.unit
@pytest.mark.security
def test_rbac_permission_matrix() -> None:
    assert has_permission(RoleName.VIEWER.value, PermissionCode.WORKFLOW_READ)
    assert not has_permission(RoleName.VIEWER.value, PermissionCode.WORKFLOW_WRITE)
    assert not has_permission(RoleName.VIEWER.value, PermissionCode.EXECUTION_START)
    assert not has_permission(RoleName.VIEWER.value, PermissionCode.TENANT_ADMIN)

    assert has_permission(RoleName.OPERATOR.value, PermissionCode.EXECUTION_START)
    assert has_permission(RoleName.OPERATOR.value, PermissionCode.EXECUTION_CANCEL)
    assert not has_permission(RoleName.OPERATOR.value, PermissionCode.APPROVAL_DECIDE)
    assert not has_permission(RoleName.OPERATOR.value, PermissionCode.TENANT_ADMIN)

    assert has_permission(RoleName.APPROVER.value, PermissionCode.APPROVAL_DECIDE)
    assert has_permission(RoleName.AUDITOR.value, PermissionCode.AUDIT_READ)
    assert not has_permission(RoleName.AUDITOR.value, PermissionCode.EXECUTION_CANCEL)

    assert has_permission(RoleName.ADMIN.value, PermissionCode.TENANT_ADMIN)
    assert not has_permission("superuser_spoofed", PermissionCode.WORKFLOW_READ)


@pytest.mark.unit
def test_backoff_bounds_and_determinism() -> None:
    b1 = compute_backoff_seconds(1, base_seconds=0.1, max_seconds=2.0, seed=7)
    b2 = compute_backoff_seconds(1, base_seconds=0.1, max_seconds=2.0, seed=7)
    assert b1 == b2
    assert 0.05 <= b1 <= 0.1
    b_cap = compute_backoff_seconds(20, base_seconds=0.1, max_seconds=2.0, seed=7)
    assert b_cap <= 2.0
