# ADR-0006: PostgreSQL as Authoritative State and Redis as Non-Authoritative Coordination

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Dual-storing execution truth in both Redis and PostgreSQL causes silent split-brain corruption if Redis restarts, evicts keys, or crashes before persistence.

## Decision
- **PostgreSQL 16** is the sole authoritative source of truth for workflow versions, executions, task attempts, leases, fencing tokens, OCC state versions, checkpoints, outbox, approvals, budgets, execution events, and audit logs.
- **Redis 7** is used strictly for **non-authoritative** caching, rate-limit counters (with fail-closed or degraded fallback policy), pub/sub notifications to WebSocket/SSE streams, and transient Celery/task dispatch queues.
- If Redis is flushed or restarted, a PostgreSQL-backed reconciler reconstructs pending dispatches from `outbox_events` and `ready` tasks without losing committed state.

## Consequences
- Positive: Simplifies crash reasoning and backup/restore (backing up PostgreSQL captures complete execution truth).
- Negative: Slightly higher write load on PostgreSQL; well within i7-12700K + NVMe capacity for local/research scale.
