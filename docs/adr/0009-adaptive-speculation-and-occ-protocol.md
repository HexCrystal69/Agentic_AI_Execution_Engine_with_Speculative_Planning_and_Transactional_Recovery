# ADR-0009: Five Execution Policies, Adaptive Speculation Utility & OCC Linearization

- **Status:** Accepted (Phase 4 Closure)

## 1. Execution Policies (All Equivalent Persistence, Validation & Security)
1. `sequential` — deterministic topological order, concurrency `1`.
2. `parallel` — dependency-aware parallel waves, bounded concurrency, non-speculative.
3. `speculative_fixed` — fixed branch width `k` (up to `max_branches_per_group`).
4. `speculative_confidence` — admits branches exceeding static confidence threshold `tau`.
5. `speculative_adaptive` — utility-maximizing dynamic branch admission, width, deduplication, early cancellation, and fallback to `parallel`/`sequential`.

## 2. Adaptive Speculation Utility Function
For candidate alternative branch `b` competing inside speculation group `g` with critical-path latency saving `Delta_L(b)`, validation overhead `L_val`, queue delay `Q`, estimated branch execution latency `L_b`, branch success probability `p_b` (history-calibrated Bayesian mean when `n >= 5`, otherwise conservatively shrunk uncalibrated LLM confidence `0.5 * c_b + 0.25`), conflict probability `p_conflict`, inference + tool cost `C_b`, and remaining budget `B_rem` (cost weight `lambda`):

\[
U(b) = \underbrace{p_b \cdot (1 - p_{\text{conflict}}) \cdot \Delta L(b)}_{\text{expected saved latency}} - \underbrace{(L_{\text{val}} + Q)}_{\text{overhead}} - \underbrace{\lambda \cdot \frac{C_b}{\max(B_{\text{rem}}, \epsilon)}}_{\text{budget-scaled cost}} - \underbrace{(1 - p_b) \cdot \gamma \cdot C_b}_{\text{expected wasted compute}}
\]

Admit `b` **iff**:
1. Hard safety gate `INV-02`: `side_effect_class in {read_only, sandboxed_simulated}`.
2. Available compute/GPU slot (`gpu_slots > 0` if `requires_gpu`).
3. Remaining budget `B_rem >= C_b`.
4. Non-redundant signature (`signature_hash(b)` not already admitted in group `g`).
5. `U(b) > 0` (otherwise fall back to conventional non-speculative execution).

**Complexity:** `O(B log B)` per speculation group (`B <= max_branches_per_group`, typically `<= 8`), negligible relative to I/O/LLM latency (`< 0.05 ms`).

**Limitations:** LLM self-reported confidence values are **uncalibrated**; empirical shrinkage prevents reckless over-speculation until sufficient historical outcomes accumulate.

## 3. OCC Absent-Key Protection & Linearization Point
- **Gap identified:** `SELECT ... FOR UPDATE` on a non-existent `state_kv` row acquires **zero row locks**, so two concurrent commits inserting the same absent key can pass the read check simultaneously until one hits `UNIQUE(execution_id, key)`.
- **Fix:** `CommitCoordinator.commit_attempt` acquires a transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock(hashtext(execution_id || ':' || key))`) in **deterministic sorted key order** before reading/locking `state_kv` rows.
- **Linearization point:** Commit of the single PostgreSQL transaction holding (a) `TaskAttempt` row lock (`fencing_token` match), (b) sorted per-key advisory locks, (c) `state_kv` version check + bump, (d) `SpeculationBranch` winner mark + sibling cancellation, and (e) `OutboxEvent` insert.
- **Unsupported guarantees:** Universal exactly-once delivery to external APIs lacking idempotency keys; universal rollback of `IRREVERSIBLE_EXTERNAL` effects.
