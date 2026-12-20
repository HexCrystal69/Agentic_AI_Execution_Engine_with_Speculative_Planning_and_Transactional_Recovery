"""Transactional outbox relay ensuring at-least-once delivery across broker outages."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.state.database import utc_now
from agent_engine.state.models import OutboxEvent

OutboxPublisher = Callable[[OutboxEvent], Awaitable[None]]


@dataclass(frozen=True)
class RelayStats:
    published: int
    retried: int
    dead_lettered: int


class TransactionalOutboxRelay:
    """Polls pending outbox events with SKIP LOCKED and publishes with bounded backoff."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        max_attempts: int = 5,
        base_backoff_seconds: float = 1.0,
    ) -> None:
        self._session = session
        self._max_attempts = max(1, max_attempts)
        self._base_backoff_seconds = max(0.05, base_backoff_seconds)

    async def relay_batch(
        self,
        publisher: OutboxPublisher,
        *,
        batch_size: int = 50,
    ) -> RelayStats:
        now = utc_now()
        events = (
            (
                await self._session.execute(
                    select(OutboxEvent)
                    .where(
                        OutboxEvent.status == "pending",
                        OutboxEvent.available_at <= now,
                    )
                    .order_by(OutboxEvent.created_at.asc())
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        published = 0
        retried = 0
        dead_lettered = 0

        for ev in events:
            ev.attempts += 1
            try:
                await publisher(ev)
            except Exception:
                if ev.attempts >= self._max_attempts:
                    ev.status = "dead_letter"
                    dead_lettered += 1
                else:
                    delay = self._base_backoff_seconds * (2 ** (ev.attempts - 1))
                    ev.available_at = utc_now() + timedelta(seconds=min(delay, 300.0))
                    retried += 1
            else:
                ev.status = "published"
                ev.published_at = utc_now()
                published += 1

        return RelayStats(published=published, retried=retried, dead_lettered=dead_lettered)
