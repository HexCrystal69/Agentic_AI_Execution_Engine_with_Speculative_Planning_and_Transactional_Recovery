# ADR-0004: Transactional Recovery, Worker Leases, and Compensation

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
In distributed worker systems, workers can crash, hang during GC/IO, lose network connectivity, or receive duplicate messages. Without lease fencing and compensation semantics, stale workers overwrite fresh state and partial multi-step failures leave inconsistent external state.

## Decision
1. **Worker Leases & Fencing Tokens:** Workers acquire time-bounded leases stored in PostgreSQL with a strictly monotonically increasing `fencing_token`. Every checkpoint, event, or commit write asserts `fencing_token` equality and unexpired lease inside the DB transaction.
2. **Transactional Outbox:** Dispatch messages are written to `outbox_events` in the same DB transaction as state updates, then relayed to Redis/Celery. This prevents lost-dispatch and phantom-dispatch bugs.
3. **Saga-Style Compensation:** Supported `REVERSIBLE_EXTERNAL` operations register compensating actions executed in reverse commit order on rollback, guarded by idempotency keys.
4. **Honest Uncertainty Handling:** If an external call or compensation times out with an ambiguous remote outcome, the node transitions to `uncertain` for automated idempotent reconciliation or authorized human review. The system explicitly **does not** claim universal exactly-once execution or universal rollback.

## Consequences
- Positive: Provably prevents stale-worker commits and lost internal dispatch under crash/retry faults.
- Negative: Requires periodic lease reaper and reconciliation loop; operators must resolve irreducible `uncertain` outcomes.
