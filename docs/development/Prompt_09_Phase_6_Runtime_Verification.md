# Prompt 9 — Verify Speculative Commitment and Finish Phase 6

Persisted from user prompt at commit `1d67522` on `main`.

## 1. Establish What Runs Today
- Record tested source revision, uncommitted changes, image digests, benchmark revision, config, and seed schedule; preserve Prompt 8 raw data.
- Trace scheduler, commit coordinator, Celery entry point, and benchmark. Confirm whether production path waits for all alternatives before commit or only cleanup.
- Reproduce `competing_alt_slow` on unchanged baseline before optimizing.
- Confirm winner contract (eligible same-acceptance alternatives vs ranked best-result vs ordinary fan-in).

## 2. Commit Safely When an Eligible Result Is Available
- Bounded `asyncio.wait(..., return_when=asyncio.FIRST_COMPLETED)` loop for eligible local alternatives (opt-in / explicit setting if changing ranked winner contract); stable order for simultaneous completions; one overall deadline; empty-set handling.
- Reject cancelled, failed, invalid, stale candidates; continue with remaining alternatives. Respect workflow cancellation, revocation, deadlines, exhausted budgets. Never commit on completion order alone.
- Re-validate tenant, permissions, tool/policy versions, approvals, fencing, snapshot versions, cancellation, reservations at authoritative commit boundary. Keep single-winner invariant in PG.
- Atomic commit of authorized result, staged writes, durable winner, sibling invalidation, outbox. Retain lock order (`TaskExecution -> TaskAttempt`). No network/model calls inside DB transaction.
- After durable decision: cancel unnecessary local tasks, drain & collect exceptions, account for real costs/prevent double settlement, track `time_to_commit_ms` vs `total_settle_ms` separately.
- No valid candidate -> documented failure/fallback/bounded replan; fail-closed for sensitive ops.

## 3. Prove Behavior Before Timing (Barrier-Controlled Tests)
- Valid fast candidate + slow sibling held at barrier -> winner durable while sibling still blocked (release barrier in cleanup).
- First candidate fails/cancelled/contract-violation/stale-snapshot -> subsequent eligible candidate still wins; no invalid state commits.
- Simultaneous valid completions + competing coordinators -> 1 winner, 1 effect, tie handling, no deadlock.
- Ranked result or ordinary fan-in preserves required comparisons & dependencies.
- All fail / parent cancelled / deadline expires -> explicit terminal/recovery state, no orphaned reservations or lost exceptions.
- Late/redelivered loser, same-attempt lease takeover -> no dup effect, no stale write.
- Coordinator dies after commit before cleanup -> restart preserves winner, reconciles losers/costs/outbox.
- Re-run fault drills on same revision + kill actual isolated Celery worker during speculation + deep backup restore (FKs, outputs, ledger invariants, resume).

## 4. Reproduce the Experiment Fairly
- 5 policies × 3 original workloads × 30 measured matched trials (450 fixed-plan trials per comparison), counterbalanced, matched inputs/outcomes, failures/timeouts retained.
- On/off comparison of early commitment (`early_commit=True` vs `False`) on `competing_alt_slow`; parallel baseline unchanged.
- Investigate reported `1.4` wasted-cost units during parallel fallback (separate actual speculation overhead, ordinary failed work, unused reservations).
- Separate fixed-plan PG timings from live Ollama `qwen3:8b` (`n=30` where feasible; report shortfall honestly).
- Paired diffs `parallel - adaptive` in ms with sample counts, uncertainty method, CI, completion/correctness rates, `time_to_commit_ms` vs `cleanup_ms`.

## 5. Missing Browser & Deployment Evidence
- Check project-local binaries/package manifests; use compatible dev deps or isolated containers.
- Playwright/browser E2E through frontend → auth plan → Ollama → persisted DAG → Celery worker → tool gateway → PG commit → SSE (correlate one execution ID).
- Verify all 7 demos in UI, tenant isolation, SSE replay/dedup, sanitized screenshots, axe, keyboard checks.
- Bounded workflow load & soak test (submission → workers → SSE).
- Rebuild after code edits, resolve image digests, Docker Scout + Trivy (if available), refresh SBOMs, review passive ZAP baseline, restrict `/metrics` monitoring boundary.

## 6. Close Coverage Gaps Using Real Behavior
- Diagnose `api/v1/executions.py` `1/34` branch coverage first!
- Backend `--cov-branch` + frontend Vitest coverage; preserve `85%` overall and `95%` critical targets; report separately.

## 7. Reviewable Handoff
- Final quality checks & tests after last edits; distinguish tested revision vs docs commit.
- Update evidence index, traceability, continuation, benchmarks, Phase 7 drafts.
- Concise matrix (`PASS`/`FAIL`/`BLOCKED`/`NOT RUN`), before/after timings, full trace, worker kill & restore results, per-module coverage, rebuilt image checks, remaining risks.
- Stop for review before release; no push/publish/tag/paid API/large downloads/destructive ops.
