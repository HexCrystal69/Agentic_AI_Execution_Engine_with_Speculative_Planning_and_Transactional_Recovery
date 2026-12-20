"""Role-based access control (RBAC) permission matrix and checks."""

from __future__ import annotations

from enum import Enum


class RoleName(str, Enum):
    """Supported tenant-scoped roles."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    APPROVER = "approver"
    AUDITOR = "auditor"
    ADMIN = "admin"


class PermissionCode(str, Enum):
    """Fine-grained authorization permissions enforced server-side."""

    WORKFLOW_READ = "workflow:read"
    WORKFLOW_WRITE = "workflow:write"
    EXECUTION_READ = "execution:read"
    EXECUTION_START = "execution:start"
    EXECUTION_CANCEL = "execution:cancel"
    EXECUTION_RETRY = "execution:retry"
    EXECUTION_RECOVER = "execution:recover"
    APPROVAL_READ = "approval:read"
    APPROVAL_DECIDE = "approval:decide"
    AUDIT_READ = "audit:read"
    TENANT_ADMIN = "tenant:admin"


ROLE_PERMISSIONS: dict[RoleName, frozenset[PermissionCode]] = {
    RoleName.VIEWER: frozenset(
        {
            PermissionCode.WORKFLOW_READ,
            PermissionCode.EXECUTION_READ,
        }
    ),
    RoleName.OPERATOR: frozenset(
        {
            PermissionCode.WORKFLOW_READ,
            PermissionCode.WORKFLOW_WRITE,
            PermissionCode.EXECUTION_READ,
            PermissionCode.EXECUTION_START,
            PermissionCode.EXECUTION_CANCEL,
            PermissionCode.EXECUTION_RETRY,
            PermissionCode.APPROVAL_READ,
        }
    ),
    RoleName.APPROVER: frozenset(
        {
            PermissionCode.WORKFLOW_READ,
            PermissionCode.EXECUTION_READ,
            PermissionCode.APPROVAL_READ,
            PermissionCode.APPROVAL_DECIDE,
        }
    ),
    RoleName.AUDITOR: frozenset(
        {
            PermissionCode.WORKFLOW_READ,
            PermissionCode.EXECUTION_READ,
            PermissionCode.APPROVAL_READ,
            PermissionCode.AUDIT_READ,
        }
    ),
    RoleName.ADMIN: frozenset(PermissionCode),
}


def permissions_for_role(role_name: str) -> frozenset[PermissionCode]:
    """Return the exact server-enforced permission set for a role string (deny unknown)."""
    try:
        role = RoleName(role_name)
    except ValueError:
        return frozenset()
    return ROLE_PERMISSIONS[role]


def has_permission(role_name: str, required: PermissionCode) -> bool:
    """Return True iff `role_name` grants `required`."""
    return required in permissions_for_role(role_name)
