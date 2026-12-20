# ADR-0003: Speculative Execution and Side-Effect Isolation

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Speculative execution launches alternative or lookahead branches concurrently to reduce latency or improve quality, but discarded branches must never leak state mutations or trigger irreversible external actions (sending emails, modifying external databases, charging payments).

## Decision
1. Classify every registered tool with a mandatory `SideEffectClass`:
   - `READ_ONLY`
   - `SANDBOXED_SIMULATED`
   - `LOCAL_DB_MUTATION`
   - `REVERSIBLE_EXTERNAL`
   - `IRREVERSIBLE_EXTERNAL`
2. Speculative task attempts run under an isolated state namespace (`spec/<branch_id>`) reading from a pinned snapshot version vector (`read_set`).
3. The Tool Gateway programmatically denies `REVERSIBLE_EXTERNAL` and `IRREVERSIBLE_EXTERNAL` calls whenever `attempt.is_speculative == True` or `attempt.state == speculative`.
4. Only a single branch per `spec_group_id` may pass validation + OCC conflict check and commit; losing branches transition to `cancelled` and their scratchpad namespace is discarded.
5. Speculation admission is bounded by explicit confidence, branch-count, VRAM-slot, and cost/token budgets.

## Consequences
- Positive: Strong safety guarantee against ghost side effects; clean ablation knob (disable speculation -> exact non-speculative parallel baseline).
- Negative: Wasted read-only/LLM compute on losing branches; mitigated by budget-aware policy and early cancellation.
