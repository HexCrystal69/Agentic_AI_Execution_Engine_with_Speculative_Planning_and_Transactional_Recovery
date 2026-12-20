# ADR-0002: Formal Execution State Machine and Invariants

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Ad-hoc string status updates across API, scheduler, and workers create race conditions, illegal transitions (e.g. committing an unvalidated speculative node), and inconsistent audit logs.

## Decision
Define a single canonical `ExecutionState` enum with the 11 states from `README.md`:
`pending`, `ready`, `running`, `speculative`, `validated`, `committed`, `failed`, `compensating`, `compensated`, `uncertain`, `cancelled`.

Enforce an explicit `ALLOWED_TRANSITIONS` mapping in `agent_engine.domain.states` with helper functions that:
- Reject any unlisted transition with `InvalidStateTransitionError`.
- Explicitly classify terminal states (`compensated`, `cancelled`, and `committed` barring an authorized saga rollback).
- Explicitly define `SIDE_EFFECT_ALLOWED_STATES` excluding `speculative`, `pending`, `ready`, and `cancelled`.
- Mirror invariants with PostgreSQL `CHECK` constraints and transactional `execution_events` append in Phase 2+.

## Consequences
- Positive: Deterministic, unit-testable, formally auditable lifecycle shared across all modules and UI.
- Negative: Slightly more ceremony when introducing new lifecycle events; justified by safety guarantees.
