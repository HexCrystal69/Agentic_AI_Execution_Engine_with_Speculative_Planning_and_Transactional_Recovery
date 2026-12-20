"""Atomic resource budget reservation and settlement (tokens, calls, replans, cost)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.core.errors import EngineError
from agent_engine.state.models import ResourceBudget


class BudgetExceededError(EngineError):
    """Raised when an operation would exceed an enforced execution/tenant budget."""

    code = "BUDGET_EXCEEDED"
    status_code = 429


class BudgetManager:
    """Row-locked atomic PostgreSQL budget enforcer preventing concurrent overruns."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def set_limit(
        self,
        *,
        tenant_id: str,
        execution_id: str | None,
        resource_type: str,
        limit_amount: float,
    ) -> ResourceBudget:
        stmt = select(ResourceBudget).where(
            ResourceBudget.tenant_id == tenant_id,
            ResourceBudget.execution_id == execution_id,
            ResourceBudget.resource_type == resource_type,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            existing.limit_amount = float(Decimal(str(limit_amount)))
            await self._session.flush()
            return existing

        row = ResourceBudget(
            tenant_id=tenant_id,
            execution_id=execution_id,
            resource_type=resource_type,
            limit_amount=float(Decimal(str(limit_amount))),
            used_amount=0.0,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def reserve(
        self,
        *,
        tenant_id: str,
        execution_id: str | None,
        resource_type: str,
        amount: float,
    ) -> float:
        """Atomically reserve `amount` using SELECT ... FOR UPDATE; fail if exhausted."""
        if amount < 0:
            raise ValueError("Budget reservation amount cannot be negative.")
        stmt = (
            select(ResourceBudget)
            .where(
                ResourceBudget.tenant_id == tenant_id,
                ResourceBudget.execution_id == execution_id,
                ResourceBudget.resource_type == resource_type,
            )
            .with_for_update()
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise BudgetExceededError(f"Budget '{resource_type}' is not configured.")

        new_used = Decimal(str(row.used_amount)) + Decimal(str(amount))
        limit = Decimal(str(row.limit_amount))
        if new_used > limit:
            raise BudgetExceededError(f"Budget '{resource_type}' exceeded ({new_used} > {limit}).")
        row.used_amount = float(new_used)
        await self._session.flush()
        return float(limit - new_used)

    async def get_usage(
        self,
        *,
        tenant_id: str,
        execution_id: str | None,
    ) -> list[dict[str, object]]:
        stmt = select(ResourceBudget).where(
            ResourceBudget.tenant_id == tenant_id,
            ResourceBudget.execution_id == execution_id,
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [
            {
                "resource_type": r.resource_type,
                "limit": float(r.limit_amount),
                "used": float(r.used_amount),
                "remaining": float(Decimal(str(r.limit_amount)) - Decimal(str(r.used_amount))),
            }
            for r in rows
        ]
