# Testing & Verification Strategy

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Policy:** Every module ships with automated verification. No security control is disabled to pass tests. No results are fabricated.

---

## 1. Testing Pyramid & Planned Tool Matrix

| Layer | Purpose | Tool(s) | Target Phase | Status |
|---|---|---|---|---|
| Unit | Pure state machine, DAG validation, config, redaction, scheduler, OCC, budgets, compensation | `pytest`, `pytest-asyncio` | P0–P4 | **Active (P0)** |
| API Contract | Request/response schemas, error envelopes, headers, CORS, OpenAPI consistency | `pytest` + `httpx` / `TestClient` | P0–P5 | **Active (P0)** |
| Property-Based | DAG topological invariants, state-machine safety, idempotency, conflict symmetry | `Hypothesis` | P1–P4 | Planned (not installed locally yet) |
| Integration | Real PostgreSQL 16, Redis 7, migrations, outbox, leases, worker heartbeats | `pytest` + Docker Compose test profile | P2–P4 | Planned |
| Concurrency & Race | Parallel OCC conflicts, duplicate delivery, stale fencing tokens, double approval | `pytest-asyncio` + real PG | P2–P4 | Planned |
| Security Regression | IDOR/BOLA, RBAC, prompt injection, tool poisoning, SSRF, XSS, CSRF, replay, approval tamper | `pytest` adversarial suite | P2–P6 | Partial (P0 headers/CRLF/redaction/bounds) |
| Fault Injection & Crash | Worker kill before/after commit, lost ACKs, Redis flush, timeout/ambiguous external outcome | `pytest` + chaos hooks | P4–P6 | Planned |
| E2E & Accessibility | Login, DAG live view, speculation winner, approval flow, recovery, keyboard nav | `Playwright` | P5–P6 | Planned |
| Load, Stress & Soak | Queue depth growth, latency under load, VRAM/RAM stability, memory leaks | `locust` / `k6` / `tracemalloc` | P6 | Planned |
| Static Analysis & Types | Lint, format, strict typing | `ruff`, `mypy` | P1+ | Configured in `pyproject.toml`; pending install |
| Security Scanning | SAST, SCA, secret scanning, container scan, DAST | `bandit`, `pip-audit`, `semgrep`, `gitleaks`, `trivy`, OWASP ZAP (local staging) | P1–P6 | CI configured; pending install |

## 2. Coverage Targets (Provisional per README)

- **Overall backend:** >= 85% line/branch coverage.
- **Critical modules (`scheduler/`, `auth/`, `security/`, `commit/`, `domain/states.py`):** >= 95% coverage with manual branch review.
- Coverage measurement requires `pytest-cov` (planned for installation in Phase 1).

## 3. Running Phase 0 Verification Locally

```powershell
$env:PYTHONPATH = "backend/src"
python -m pytest -v
```

*(Note: Once `pip install -e ".[dev]"` runs in Phase 1, `PYTHONPATH` is no longer needed and `ruff`, `mypy`, `bandit`, `pip-audit`, and `--cov` gates activate.)*

## 4. Verified Test, Quality & Security Results

### Prompt 11 Follow-Up — Worker/DagEditor Coverage Lift, Phase 7 Drafts & Active Authenticated ZAP DAST (2026-12-23)
- **Backend (`tests/integration/test_worker_tasks_full.py` + `tests/api/test_zap_dast_regressions.py`):** **`120/120` PASS** (`+` `test_zap_dast_regressions.py` `1/1` PASS) — **`93.20%` stmts (`4,496/4,824`)**, **`81.43%` br (`754/926`)**, **`91.30%` combined (`5,250/5,750`)**. `workers/tasks.py` jumped `50.29%/29.63% → 94.15%/81.48%`!
- **Frontend Vitest v5 (`dageditor_coverage.test.tsx`):** **`23/23` PASS** — **`91.11%` stmts**, **`92.85%` lines**, **`82.27%` branches** (`DagEditor.tsx` jumped `69.04%/54.54% → 90.47%/72.72%`; `StatusBadge`/`Layout`/`DagViewer` `100%`; `api.ts` `100%` stmts/lines; `sse.ts` `97.43%/95.23%` br; `auth.tsx` `96.29%/100%` lines).
- **Active Authenticated OWASP ZAP DAST (`reports/zap_active_auth_summary.json`):** `133` URLs (`56` OpenAPI routes), **`PASS: 118 | FAIL-NEW: 0 | WARN-NEW: 3`**. All 3 warnings remediated (`%00` → `422`, `CORP: same-origin` header) with regression tests passing.
- **Phase 7 Drafts Updated:** `docs/phase7/{BTECH_REPORT_DRAFT,LIMITATIONS,RELEASE_CHECKLIST}.md` updated strictly with verified `300/300` live Ollama benchmark, single-trace E2E, `40/40` soak, and security results.

### Prompt 11 — Single-Trace Live Browser-to-Worker Acceptance, `0` Axe Violations, Soak `40/40`, Vitest `85.11%` & Live 300-Trial Bench (2026-12-22)
- **Single-Trace Live Browser Acceptance (`frontend/e2e/live-workflow.spec.ts` → `reports/prompt11_browser_correlation.json`):** **`3/3` Playwright PASS (`25.2s`)** — sign-in → AI Planner (`qwen3:8b` live) → Save immutable `WorkflowVersion` → Start exact version (`POST /api/v1/executions`) → Redis Celery dispatch (`task_always_eager: false`) → separate isolated worker (`557666ff5aab`) → `ZeroTrustToolGateway` (`data.inspect_schema`, `gateway_decision="allow"`) → PG commit → authenticated SSE (`6` unique seqs, `execution.dispatched`, `worker.task_committed`, `execution.committed`) → UI output → browser reload (same task ID & output) → changed Fixture D (`B=0` present, `D=null` missing!) → cross-tenant SSE `404`.
  - Pre-fix diagnostic preserved (JWT redacted): `reports/prompt11_diagnostic_before_fix.json` (HTTP `503 LLM provider is disabled`).
- **Axe-core WCAG (`reports/axe_login.json`, `reports/axe_overview.json`):** **`0` violations total** on both login & overview (all 15 serious + 4 moderate findings fixed!).
- **Sustained Workflow + Celery + SSE Soak (`scripts/prompt11_soak_test.py` → `reports/prompt11_soak_results.json`):** `40/40` created & completed (`concurrency=6`, `wall=5.34s`), **`7.49 req/s` / `7.49 complete/s`**, `errors=0`, `exec_create p50=183.08 / p95=417.88 ms`, `time_to_terminal_sse p50=536.68 / p95=892.03 ms`, `post_load_readiness_ok=true`.
- **Re-verified Worker-Kill Drill (`reports/prompt10_worker_kill_and_load.json`):** `recovery_ms=200.21`, `stale_write_blocked=true`, `duplicate_result=skipped_duplicate_or_leased`, `9.1 exec/s`, `errors=0`.
- **Fresh Backend Greenlet Coverage (`reports/coverage.json`):** **`118/118` PASS (`33.10s`)** — **`91.60%` stmts (`4,419/4,824`)**, **`78.29%` br (`725/926`)**, **`89.46%` combined (`5,144/5,750`)** (fixed `retry_task` `attempt_unique_no` bug using `func.max(TaskAttempt.attempt_no)`!).
- **Vitest v5 Coverage (`reports/frontend-coverage/coverage-summary.json`):** **`20/20` PASS** — **`85.11%` stmts**, **`87.43%` lines**, **`78.48%` branches** (`StatusBadge`/`Layout`/`DagViewer` `100%`, `api.ts` `100%` stmts/lines, `sse.ts` `97.43%`/`95.23%` br, `auth.tsx` `96.29%`/`100%` lines).
- **Live 300-Trial Ollama `qwen3:8b` Benchmark (`benchmarks/raw/prompt11_live_300_*.json*`):** `300/300` rows, `100%` completion & correctness across all 5 policies; **`+86.05 ± 29.51 ms` E2E speedup** (`+74.88 ± 22.73 ms` exec) on `competing_alt_strategies`, **`0.0` waste** on `short_control`.

### Prompt 10 — Integration, Playwright E2E, Axe, Trivy, ZAP, Worker-Kill, Load & Live 5-Policy Ollama Bench (2026-12-22)
- **Playwright E2E (`frontend/e2e/app.spec.ts` → `reports/playwright_results.json`):** **`2/2` PASS in `2.80s`** (Chromium `v1260` against live 5-service stack on `http://127.0.0.1:8080`): login desktop/mobile, Overview, Tab focus, Workflows (all 5 policies), DagEditor, Benchmarks, Executions, AI Planner, Audit Logs, Settings, Logout (`localStorage.length === 0`).
- **Real Application Screenshots (`reports/screenshots/`):** `01_login_desktop.png`, `02_login_mobile.png`, `03_overview_desktop.png`, `04_workflows_dag_editor.png`, `05_benchmarks.png`, `06_executions.png`.
- **Axe-core WCAG Audit (`reports/axe_login.json`, `reports/axe_overview.json`):** **`0` critical violations** on both pages. Non-critical findings recorded honestly: login (`1` serious `color-contrast`, `1` moderate `landmark-one-main`, `3` moderate `region` nodes); overview (`13` serious `color-contrast`, `1` serious `label-content-name-mismatch`).
- **Frontend `vitest` v5.1.2 + `@vitest/coverage-v8@5.1.2` (`reports/frontend-coverage/coverage-summary.json`):** **`16/16` PASS**, `0` npm audit vulnerabilities (Vitest v5 stricter v8 counter: **`81.52%` stmts**, **`76.17%` branches**, **`84.10%` lines**, `78.62%` functions; vs Vitest 3's `92.11%`/`85.11%`).
- **Worker-Kill Recovery & Workload Load Test (`scripts/prompt10_worker_kill_and_load.py` → `reports/prompt10_worker_kill_and_load.json`):** **`passed: true`**.
  - Worker-kill mid-speculation: `dead_fence=1` → takeover worker committed `fencing_token=2` in **`223.42 ms`** → late redelivery `skipped_duplicate_or_leased` → `stale_write_blocked: true`.
  - Load test (`http://frontend:8080`, `20` executions + SSE + cancels, concurrency `5`): **`errors=0`**, `wall=2.89s`, **`6.92 exec/s`**, `exec_create_ms`: `p50=295.89 / p95=552.69 ms`, `sse_stream_ms`: `p50=17.20 / p95=57.27 ms`.
- **Live Ollama `qwen3:8b` 5-Policy Benchmark (`benchmarks/prompt10_live_ollama_5policy_bench.py`):** **`50/50` trials (`100%` valid & correctness-equivalent across all 5 policies)**; shared plan `1,088.85 ± 26.82 ms`.
- **Still OPEN / NOT RUN:** Active authenticated OWASP ZAP DAST, browser-initiated single-trace Ollama+Celery correlation test, lifting remaining `19` backend critical modules toward `95%` branch coverage, fixing non-critical axe contrast/landmark findings, and remote GitHub Actions CI.

### Prompt 9 — Live Verification Complete: Greenlet Coverage (`91.86%`), `118/118` Backend, `16/16` Frontend (`92.11%`), `630`-Trial Early-Commit Benchmark & Deep Restore (2026-12-22)
- **Backend (`agent-engine-dev:local`, Python `3.12.16`, `concurrency = ["greenlet", "thread"]`):**
  - **`118 passed, 0 failed, 2 upstream warnings in 45.34s`**
  - **Statements:** `4,356 / 4,650` (**`93.68%`**, `missing=294`, `excluded=257`)
  - **Branches:** `711 / 866` (**`82.10%`**, `partial=137`, `missing=155`)
  - **Combined:** `5,067 / 5,516` (**`91.86%`**)
  - Critical highlights: `api/v1/approvals.py` `100%`, `auth/service.py` `100%`, `commit/compensation_registry.py` `100%`, `commit/occ.py` `100%`, `planner/planner.py` `100%`, `security/ssrf.py` `95.83%` br (`100%` stmts), `api/v1/executions.py` **`96.47%` stmts / `88.89%` br** *(jumped from `2.94%` after greenlet fix!)*, `api/v1/dashboard.py` **`99.00%` stmts / `83.33%` br**.
- **QA Gates:** `ruff format --check` (`109 files already formatted`), `ruff check` (`All checks passed!`), strict `mypy backend/src` (`72 source files`), `bandit` (`0` findings), `semgrep` on `speculative_runtime.py`/`coordinator.py`/`executions.py` (`0` findings).
- **Real PG Fault Drills (`prompt8_fault_drills.py`):** **`7/7` PASS** · **All 7 Demos (`prompt8_verify_all_7_demos.py`):** **`7/7` PASS**.
- **Deep Backup-Restore (`prompt9_deep_restore_check.py`, quiescent):** **`passed: true`** (`13/13` table row counts matched verbatim, `0` FK orphans across all 4 checks, `sample_state_kv_match: true`).
- **Live Ollama `qwen3:8b` (`scripts/live_ollama_e2e.py`, warm GPU):** `available=true`, `plan_ms=1136.4`, `tokens=377`, `revisions=1`, **`status="committed"`** (cold VRAM load verified `60.0s` `LLMTimeoutError` cleanly!).
- **Celery Worker Ping:** `celery@6d8e948b8ccd: OK pong` (`1 node online`).
- **Matched Early-Commit ON/OFF PG Benchmark (`630` trials):** `competing_alt_slow` `parallel - speculative_adaptive_early` = **`+120.63 ± 18.35 ms`** (`favors_adaptive: true`, **1.64× faster mean / 1.76× faster median!**).
- **Frontend Vitest + v8 Coverage (`reports/frontend-coverage/coverage-summary.json`):** **`16/16` PASS**, **`92.11%` stmts/lines**, **`85.11%` branches**, build `9.48s`.
- **Still NOT RUN:** Playwright E2E, axe/WCAG, Trivy, OWASP ZAP DAST, live Celery kill-mid-speculation, remote GitHub Actions CI.

### Prompt 9 — Frontend Coverage (`92.11%`), Safe `FIRST_COMPLETED` Refactor & Greenlet Diagnosis (2026-12-22)
- **Frontend Vitest + v8 Coverage (`reports/frontend-coverage/coverage-summary.json`):**
  - **`16 passed, 0 failed`** (`4` test files: `App.test.tsx`, `phase6.test.tsx`, `prompt9.test.tsx`, `prompt9_pages.test.tsx`)
  - **All files:** **`92.11%` statements/lines**, **`85.11%` branches**, `82.52%` functions (*both overall `85%` statement & branch targets met!*)
  - Key modules: `App.tsx` `100%` stmts, `DagViewer.tsx` `100%`, `Layout.tsx` `100%`, `src/lib/sse.ts` `96.72%` stmts / `95.23%` branches, `src/lib/auth.tsx` `97.95%` stmts / `89.47%` branches, `src/pages/Pages.tsx` `93.03%` stmts / `86.92%` branches, `src/components/DagEditor.tsx` `86.98%` stmts / `75.43%` branches.
  - `tsc --noEmit`: `0` errors | `vite build`: `9.48s` (`0` errors).
- **Backend tests written (NOT YET EXECUTED — Docker Desktop daemon stopped after server restart):**
  - `tests/unit/test_prompt9_early_commit_barriers.py`, `tests/unit/test_prompt9_branch_lifts.py`, `pyproject.toml` (`concurrency = ["greenlet", "thread"]`).

### Prompt 8 — Closure Verification, Concurrency Bug Fixes, 7/7 Demos, 7/7 Fault Drills & 450-Trial Matched Benchmark (2026-12-21)
- **Fresh post-fix Coverage.py (`reports/coverage.json`, `reports/htmlcov/`, `scripts/analyze_coverage.py`):**
  - **`109 passed, 0 failed, 2 upstream warnings in 51.47s`**
  - **Statements:** `4,114 / 4,514` (**`91.14%`**, `missing=400`, `excluded=257`)
  - **Branches:** `614 / 816` (**`75.25%`**, `partial=140`, `missing=202`)
  - **Combined:** `4,728 / 5,330` (**`88.71%`**)
  - `100%` branch coverage: `api/v1/approvals.py`, `commit/outbox.py`, `commit/occ.py`, `planner/planner.py`, `planner/roles.py`. `auth/permissions.py`: `N/A` (`0/0` branches). `21` critical modules remain below the `95%` branch target (tracked honestly in `CONTINUATION.md`).
- **QA Gates:** `ruff format --check` (`105 files already formatted`), `ruff check` (`All checks passed!`), strict `mypy backend/src` (`72 source files`), `bandit` (`0` findings), `semgrep` on updated `coordinator.py` (`0` findings).
- **Fault Injection (`scripts/prompt8_fault_drills.py` → `reports/prompt8_fault_drills.json`):** **`7/7` PASS** (caught & fixed 3 real production concurrency bugs in `CommitCoordinator`).
- **Demonstrations (`scripts/prompt8_verify_all_7_demos.py` → `reports/prompt8_7_demos.json`):** **`7/7` PASS** (direct-runtime PG + simulated external services).
- **Matched 5-policy benchmark (`benchmarks/prompt8_matched_5policy_bench.py`):** `450` raw real-PG trials + `18` summary rows (see [BENCHMARKS.md](BENCHMARKS.md)).
- **Frontend:** `tsc --noEmit` (`0` errors), `vitest run` (`8/8` PASS), `vite build` (`3.98s`).
- **Still NOT RUN:** Playwright E2E, axe/WCAG, Trivy, OWASP ZAP DAST, `@vitest/coverage-v8`, remote GitHub Actions CI.

### Phase 6 — Zero-CVE 5-Service Stack, Live Ollama E2E, Coverage JSON/HTML & Fault Drills (2026-12-21)
- **All 5 containers `0C / 0H / 0M / 0L` (Docker Scout):** `api`, `worker`, `agent-engine-postgres:16-hardened`, `agent-engine-redis:8-hardened`, and `cgr.dev/chainguard/nginx` `frontend` (`8.8 MB`, `uid=65532`, read-only).
- **Live Ollama `qwen3:8b` E2E (`scripts/live_ollama_e2e.py`):** `ollama_ready=true` → `live_plan: accepted=true, 1108.43ms, 377 tokens, rev 1` → PostgreSQL `WorkflowVersion` → `DurableDagRuntime` → **`status="committed"`**. (Caught & fixed 2 real bugs: `$defs`/`$ref` HTTP 500 in `ollama.py`, exact JSON shape in `planner.py`.)
- **Exact Coverage.py report (`reports/coverage.json`, `reports/htmlcov/`):**
  - **`104 passed, 0 failed, 2 upstream warnings`**
  - **Statements:** `4,070 / 4,506` (**`90.32%`**)
  - **Branches:** `604 / 812` (**`74.38%`**) — *corrected earlier `BrPart` subtraction mistake*
  - **Combined:** `4,674 / 5,318` (**`87.89%`**)
- **QA Gates:** `ruff check` exit `0`, `mypy backend/src` strict exit `0` (`72` files), `bandit` exit `0` (`0` findings).
- **Frontend (`frontend/`):** `tsc --noEmit` (`0` errors), `vite build` (`4.30s`), **`vitest run`: `8 passed` (`2` files: `App.test.tsx`, `phase6.test.tsx`)**.
- **Fault Injection & Load Probes:**
  - Redis 8 stop/start: outage `live=200`, `ready=503` → recovery `status=ok, pg=ok, redis=ok`.
  - Hardened PostgreSQL 16 backup/restore: **`BACKUP_RESTORE_HARDENED_PG_OK orig=28 restored=28`**.
  - Proxied `/health/ready` (`n=30`): **`p50=11.17ms`, `p95=12.52ms`, `p99=81.19ms`**.

### Phase 4 Closure & Phase 5 Core Full-Stack (2026-12-20)
- **Backend static & SAST (`agent-engine-dev:local`, Python `3.12.16`):**
  - `ruff format --check`: **`97 files already formatted`** | `ruff check`: exit `0` | `mypy backend/src` (strict): **`Success: no issues found in 72 source files`** | `bandit`: exit `0` (`0` findings).
- **Backend tests with explicit branch coverage (`--cov-branch`):**
  - **`104 passed, 0 failed, 2 upstream warnings in 28.73s`**
  - **Statement coverage:** **`90.32%`** (`4,070 / 4,506`) | **Branch coverage:** **`82.27%`** (`668 / 812`) | **Combined:** **`87.89%`**.
  - Verified all 4 Phase 4 demos (`demos/phase4_demos.py`), all 5 execution policies, adaptive utility/dedup/history/early-cancel, RBAC compensation registry, SHA-256 checkpoint integrity + corruption skipping, Prometheus `/metrics`, durable SSE `/stream` with `Last-Event-ID`, `/overview`, `/checkpoints`, `/recovery/summary`, `/workers`, `/benchmarks`, `/settings/runtime` (`403` for operator).
- **Hardened container audit:** PG `PID 1` = `postgres:postgres`, `gosu` absent, `2,988` apk db lines; Redis `8.12.2` `NOAUTH` enforced, `2,066` apk db lines, Celery `inspect ping` = `OK pong`; refreshed SBOMs (`docs/sbom/postgres-hardened.spdx.json`, `redis-hardened.spdx.json`).
- **Frontend (`frontend/`, Node `v24.16.0`):**
  - `tsc --noEmit`: `0` errors | `vite build`: `2.82s` (`index` `23.12 kB` gz, `dag` `56.06 kB` gz, `react` `59.82 kB` gz, `charts` `109.62 kB` gz) | `vitest run`: **`2 passed`** (`App.test.tsx`).
- **Not yet run:** Playwright E2E, axe/WCAG automation, OWASP ZAP baseline DAST, Trivy, live container-to-Ollama smoke run, real app screenshots.

### Phase 4 — Speculative Execution, OCC, Saga Compensation & Zero-CVE Stack (2026-12-20)
- **Runtime:** `agent-engine-dev:local` (Python `3.12.16`) on Docker `internal` network with **`agent-engine-postgres:16-hardened`** (`0C/0H/0M/0L`) & **`agent-engine-redis:8-hardened`** (`0C/0H/0M/0L`).
- **Alembic migration `p4a000000001`:** `upgrade head -> downgrade -1 -> upgrade head` passed (`28 tables`, `p4a000000001 (head)`).
- **`ruff check`:** exit `0` | **`ruff format --check`:** `92 files already formatted` | **`mypy backend/src` (strict):** exit `0` (`67` source files).
- **`bandit -q -c pyproject.toml -r backend/src`:** exit `0` (`0` findings).
- **`semgrep` (`p/python`, `p/security-audit`, `p/owasp-top-ten` on `commit/`, `speculative_runtime.py`, `workflows.py`, `executions.py`):** exit `0` (`0` findings).
- **`pytest -v --cov=agent_engine --cov-report=term-missing --cov-fail-under=85`:** **102 passed, 0 failed, 2 upstream warnings in 49.90s — Total coverage: `88.25%`**
  - **Phase 4 module coverage:** `commit/__init__.py` **100%**, `commit/occ.py` **100%**, `commit/speculation.py` **100%**, `commit/speculative_state.py` **95%**, `commit/outbox.py` **93%**, `scheduler/speculative_runtime.py` **90%**, `commit/coordinator.py` **88%**, `commit/compensation.py` **67%**.
  - **Phase 3 closure lifts:** `budgets/manager.py` **63% → 96%**, `security/approval.py` **75% → 86%**, `api/v1/workflows.py` **80% → 84%**.
  - **Verified scenarios:** Isolated `spec/<branch_id>` workspace & traversal rejection, Hypothesis OCC conflict property test, `INV-02` mutating branch rejection, deterministic winner selection + atomic losing sibling pruning in DB, `INV-04` stale fencing rejection, idempotent duplicate commit delivery, `INV-08` irreversible commit gate, OCC read-write/write-write conflict abort, strict reverse-order saga compensation, ambiguous timeout → `UNCERTAIN` → REST reconciliation (`409` on replay), `SKIP LOCKED` transactional outbox surviving simulated broker outage, `POST /api/v1/workflows/plan` (`503` fail-closed + provenance when configured), approval self-approval/cross-tenant/HMAC-tamper/revoke rejections, `POST /api/v1/executions/emergency-stop`.
- **Docker Scout (all 4 runtime images):** `api:latest` **`0C/0H/0M/0L`**, `worker:latest` **`0C/0H/0M/0L`**, `agent-engine-postgres:16-hardened` **`0C/0H/0M/0L`**, `agent-engine-redis:8-hardened` **`0C/0H/0M/0L`**.
- **Live OpenAPI:** 31 paths live, `/health/ready` reports `{"postgres":"ok","redis":"ok"}`.

### Phase 3 — Agentic Intelligence, Zero-Trust Tool Gateway & Live Demos (2026-12-20)
- **Runtime:** `agent-engine-dev:local` (Python `3.12.16`) on Docker `internal` network with live `postgres:16-alpine` & `redis:7-alpine` (`agent_engine_app`).
- **`ruff check --no-cache backend/src tests benchmarks`:** `All checks passed!` (`exit=0`).
- **`ruff format --no-cache --check backend/src tests benchmarks`:** `79 files already formatted` (`exit=0`).
- **`mypy backend/src` (strict):** `Success: no issues found in 60 source files` (`exit=0`).
- **`bandit -q -c pyproject.toml -r backend/src`:** `exit=0` (0 findings).
- **`semgrep --config p/python --config p/security-audit --config p/owasp-top-ten`:** `exit=0` (0 findings).
- **`pytest -v --cov=agent_engine --cov-report=term-missing --cov-fail-under=85`:** **92 passed, 0 failed, 2 upstream warnings in 20.47s — Total coverage: `87.90%`**
  - Warnings (both expected/upstream): `StarletteDeprecationWarning` (`httpx` with `starlette.testclient`), `PyJWT InsecureKeyLengthWarning` (negative test using 44-byte HS384 key).
  - **Modules >= 95%:** `domain/states.py` **100%**, `domain/schemas.py` **100%**, `domain/contracts.py` **100%**, `domain/dag.py` **96%**, `auth/permissions.py` **100%**, `auth/security.py` **98%**, `state/models.py` **100%**, `core/config.py` **96%**, `core/errors.py` **100%**, `security/prompt_guard.py` **100%**, `planner/roles.py` **95%**, `tools/builtin_tools.py` **98%**, `demos/phase3_demos.py` **98%**, `api/v1/routes.py` **100%**, `workers/celery_app.py` **100%**.
  - **Modules 85%–94%:** `state/repositories.py` **94%**, `tools/registry.py` **93%**, `core/logging.py` **92%**, `memory/execution_memory.py` **92%**, `planner/planner.py` **91%**, `llm/gpu_admission.py` **91%**, `state/database.py` **91%**, `api/v1/tools.py` **91%**, `auth/dependencies.py` **90%**, `api/v1/auth.py` **90%**, `auth/service.py` **89%**, `security/rate_limit.py` **89%**, `security/ssrf.py` **89%**, `llm/provider.py` **89%**, `scheduler/runtime.py` **88%**, `tools/gateway.py` **86%**.
  - **Modules < 85% (remaining coverage gap):** `tools/mcp_adapter.py` **83%**, `workers/tasks.py` **83%**, `api/v1/workflows.py` **80%**, `main.py` **79%**, `llm/openai_compat.py` **78%**, `llm/ollama.py` **75%**, `security/approval.py` **75%**, `api/health.py` **69%**, `budgets/manager.py` **63%**, `api/v1/approvals.py` **59%**, `api/v1/executions.py` **51%**.
- **Verified Phase 3 scenarios:** All 3 live PostgreSQL-backed demonstrations (`data quality`, `controlled research with replan`, `approval-gated transform`), concurrent atomic approval consumption & budget reservation (`5x30` against limit `100` -> exactly `3` succeed), expired/tampered/replayed approval rejection, SSRF/DNS-rebinding/IPv6/redirect guards, prompt-injection framing & secret scrubbing, MCP poisoning/shadowing/revocation, GPU VRAM/concurrency/queue admission control, and live Ollama `qwen3:8b` structured output smoke test (`2769.41 ms`, `10.68 GiB` VRAM).
- **Live Phase 2 closure drills:** PostgreSQL backup/restore drill (`orig_tables=25 restored_tables=25`), live Redis stop/start readiness probe (`/health/live` stayed `200`, rebuilt `/health/ready` reports `{"postgres":"ok","redis":"ok"}`).

### Phase 2 — Full Python 3.12.16 + Live PostgreSQL 16 + Redis 7 + Celery Verification (2026-12-20)
- **Runtime:** `agent-engine-dev:local` (Python `3.12.16`, built from `requirements/dev.lock.txt`) on Docker `internal` network with live `postgres:16-alpine` & `redis:7-alpine`.
- **`alembic revision --autogenerate` + `upgrade head` -> `downgrade base` -> `upgrade head`:** **`ALEMBIC_ROUNDTRIP_OK`** (`ed67afbc0a05_phase2_initial_schema.py`, all tables, FKs, CHECKs, and indexes).
- **`ruff check --no-cache backend/src tests benchmarks`:** `All checks passed!` (`exit=0`).
- **`ruff format --no-cache --check backend/src tests benchmarks`:** `51 files already formatted` (`exit=0`).
- **`mypy backend/src` (strict):** `Success: no issues found in 38 source files` (`exit=0`).
- **`bandit -q -c pyproject.toml -r backend/src`:** `exit=0` (0 findings).
- **`semgrep --config p/python --config p/security-audit --config p/owasp-top-ten --error --quiet /src/backend/src`:** `exit=0` (0 findings).
- **`pip-audit --strict -r requirements/runtime.lock.txt`:** `No known vulnerabilities found` (`exit=0`).
- **`docker scout cves --only-severity critical,high` (rebuilt `api` image):** `setuptools 70.3.0` (`CVE-2025-47273` HIGH) **eliminated**; 0 Python CVEs remain; 3 upstream Debian Trixie `perl 5.40.1-6+deb13u1` CVEs (`CVE-2026-151128`, `CVE-2026-151129`, `CVE-2026-148636`, `not fixed` upstream).
- **Live Celery worker dispatch (`agent_engine.execute_attempt` via Redis to `worker-1`):** `celery_result: ('committed', '5841c395ecc1:celery@5841c395ecc1', 1)`.
- **`pytest -v --cov=agent_engine --cov-report=term-missing --cov-fail-under=85`:** **74 passed, 0 failed, 2 warnings in 14.46s — Total coverage: `85.84%`**
  - Critical highlights: `domain/states.py` **100%**, `domain/schemas.py` **100%**, `domain/contracts.py` **100%**, `domain/dag.py` **96%**, `auth/permissions.py` **100%**, `auth/security.py` **98%**, `state/models.py` **100%**, `state/database.py` **91%**, `state/repositories.py` **85%**, `scheduler/runtime.py` **84%**, `api/v1/auth.py` **90%**, `api/v1/workflows.py` **80%**, `api/v1/executions.py` **53%**, `auth/service.py` **51%**, `workers/tasks.py` **75%**.
  - *(Gap noted honestly: stretch 95% target on `auth/service.py`, `scheduler/runtime.py`, and `workers/tasks.py` carries into Phase 3.)*
- **Baseline benchmarks:** See [BENCHMARKS.md](BENCHMARKS.md) (`independent_parallel_4`: `2.10×` faster than sequential; `mixed_duration`: `1.39×` faster).

### Phase 1 — Python 3.12.16 Container Verification (2026-12-20)
- **Runtime:** `python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (Python `3.12.16`)
- **`ruff check backend/src tests`:** `All checks passed!` (`exit=0`)
- **`ruff format --check backend/src tests`:** `35 files already formatted` (`exit=0`)
- **`mypy backend/src` (strict):** `Success: no issues found in 25 source files` (`exit=0`)
- **`bandit -q -c pyproject.toml -r backend/src`:** 0 issues (`exit=0`)
- **`pip-audit --strict -r requirements/runtime.lock.txt`:** `No known vulnerabilities found` (`exit=0`)
- **`pytest -v --cov=agent_engine --cov-report=term-missing --cov-fail-under=85`:** **62 passed, 0 failed, 1 upstream warning (`StarletteDeprecationWarning`) in 2.04s — Total coverage: 93.55%**
  - `domain/states.py`: **100%** (39 stmts, 8 branches)
  - `domain/schemas.py`: **100%** (69 stmts)
  - `domain/contracts.py`: **100%** (32 stmts)
  - `domain/dag.py`: **96%** (81 stmts, 50 branches)
  - `core/config.py`: **95%** (77 stmts, 26 branches)
  - `core/logging.py`: **92%** (61 stmts, 22 branches)
  - `core/errors.py`: **100%** (27 stmts)
  - `main.py`: **89%** (130 stmts, 30 branches)
  - `api/*`: **100%**
  - *(Note: unimplemented boundary `__init__.py` files show 0% until Phases 2–5.)*
- **Hypothesis property-based tests:** 2 tests included in the 62 passed (`test_properties.py`: random acyclic DAG ordering/determinism invariants + terminal-state invariants).
- **Secret scan (local Python regex scanner):** 60 files scanned (excl. `.env`, `.git`); **0 real secrets** (8 synthetic dummy pattern literals exclusively inside redaction unit tests).
- **Host Windows Python 3.10.0 check:** 60 passed, 0 failed, 1 warning (2 Hypothesis tests skipped automatically when Hypothesis is absent).
- **Not yet run:** `semgrep`, container image CVE scan (`trivy`/`docker scout`), remote GitHub Actions CI, PostgreSQL/Redis app-level integration tests (Phase 2), Playwright (Phase 5), OWASP ZAP (Phase 6).

### Phase 0 — Initial Baseline (2026-12-20)
- `python -m pytest -v` (Python `3.10.0`): **49 passed, 0 failed, 1 warning in 0.14s**.
