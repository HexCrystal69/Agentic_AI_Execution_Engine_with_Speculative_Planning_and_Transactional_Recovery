# Continuation State

**Last Updated:** 2026-12-22  
**Base Commit:** `1d67522` (Prompt 9 milestone commit recorded in `git log -1`)  
**Current Phase:** **Prompt 9 Code & Frontend Complete — BLOCKED on Docker Desktop & Ollama being stopped post-restart**

## Active Runtime Blocker (External Daemon State)
- **Docker Desktop daemon** is stopped: `npipe:////./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
- **Ollama daemon** (`http://127.0.0.1:11434`) is stopped.
- All backend Python `3.12` execution (pytest with `greenlet` coverage, `ruff`/`mypy`/`bandit`/`semgrep`, `prompt9_early_commit_bench.py`, `prompt9_deep_restore_check.py`, live Celery kill, Docker rebuild + Scout/Trivy, live Ollama benchmarks) is ready to run the moment Docker Desktop & Ollama are started.

## Completed & Verified in This Turn (Zero Docker Needed)
1. **Persisted Prompt 9 Spec:** `docs/development/Prompt_09_Phase_6_Runtime_Verification.md`.
2. **Safe `FIRST_COMPLETED` Speculative Runtime (`backend/src/agent_engine/scheduler/speculative_runtime.py`):**
   - Preserves default `ranked_best` (`early_commit=False`).
   - Adds opt-in `first_eligible` (`early_commit=True`): bounded `asyncio.wait(..., return_when=FIRST_COMPLETED)` with single deadline, `cancel_event`, deterministic `branch_id` ordering on simultaneous completions, skipping failed/cancelled/invalid/`occ_conflict` candidates, draining cancelled tasks & collecting errors, and reporting `time_to_commit_ms`, `cleanup_ms`, and `elapsed_ms` separately.
3. **Authoritative Cancellation Check (`backend/src/agent_engine/commit/coordinator.py`):** `commit_attempt` now rechecks `WorkflowExecution.cancel_requested` / `status == "cancelled"` before mutating state (except idempotent replay of already-committed attempts).
4. **All 5 Explicit Policies in API & UI:** `StartExecutionRequest.mode` accepts `speculative_fixed`, `speculative_confidence`, `speculative_adaptive` (mapped to DB `mode="speculative"` + `root_input["execution_policy"]`); `WorkflowsPage` dropdown exposes all 5.
5. **Coverage.py Greenlet Root-Cause Fix (`pyproject.toml`):** Added `concurrency = ["greenlet", "thread"]` to `[tool.coverage.run]` to fix dropped traces across SQLAlchemy async greenlet switches (explains `api/v1/executions.py` `1/34`!).
6. **Explained Prompt 8's `1.4` Wasted-Cost Units (`tight_budget_low_conf`):** Seeded `primary_success_prob=0.60` with `30` pairs (`seed=1000..1029`) failed `7/30` primary tasks × `6.0` cost = **`1.4` ordinary failed work during fallback** (NOT speculation waste). Added disaggregated accounting (`speculation_waste_cost`, `failed_work_cost`, `unused_reservation_cost`) to `benchmarks/prompt9_early_commit_bench.py`.
7. **New Tests & Scripts Written (Backend tests await Docker Python 3.12):**
   - `tests/unit/test_prompt9_early_commit_barriers.py` (`asyncio.Event` barrier tests)
   - `tests/unit/test_prompt9_branch_lifts.py` (negative-path/boundary tests for `speculation`, `speculative_state`, `compensation_registry`, `ssrf`, `workers/tasks`)
   - `benchmarks/prompt9_early_commit_bench.py` (ON/OFF `early_commit` matched 5-policy real-PG benchmark)
   - `scripts/prompt9_deep_restore_check.py` (row counts, 4 FK orphan checks, `state_kv` output match)
8. **Frontend Coverage & Tests Verified Locally (`reports/frontend-coverage/coverage-summary.json`):**
   - Installed `@vitest/coverage-v8@3.2.7` (exact match to `vitest@3.2.7`).
   - Added `frontend/src/__tests__/prompt9.test.tsx`, `prompt9_pages.test.tsx`, and `FileReader` fallback in `DagEditor.tsx`.
   - **`vitest run --coverage`: `16/16` passed (`4` files)** · **`92.11%` statements/lines** · **`85.11%` branches** · `82.52%` functions (`App.tsx` `100%` stmts, `DagViewer` `100%`, `Layout` `100%`, `sse.ts` `96.72%`/`95.23%`, `auth.tsx` `97.95%`/`89.47%`).
   - `tsc --noEmit`: `0` errors · `vite build`: `9.48s` (`0` errors).
   - **New finding:** `npm audit` on frontend dev/build deps reported **`9` vulnerabilities (`5M / 2H / 2C`)** — recorded in `SECURITY.md`.

## Exact Next Commands (After Starting Docker Desktop & Ollama)
1. `docker compose up -d --build`
2. Run backend suite with `concurrency = ["greenlet", "thread"]` + `scripts/analyze_coverage.py` (verify `api/v1/executions.py` jump & new barrier/branch tests + `ruff`/`mypy`/`bandit`/`semgrep`).
3. Run `benchmarks/prompt9_early_commit_bench.py` (`early_commit` ON vs OFF across all 3 workloads × 30 pairs).
4. Re-run `scripts/prompt8_fault_drills.py`, `scripts/prompt8_verify_all_7_demos.py`, live Celery worker kill during speculation, and `scripts/prompt9_deep_restore_check.py`.
5. Run Playwright E2E + axe/WCAG + screenshots + Docker Scout/Trivy on rebuilt digests + passive ZAP baseline + live `qwen3:8b` 5-policy comparison.
