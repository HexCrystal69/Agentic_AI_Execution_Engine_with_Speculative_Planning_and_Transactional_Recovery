# Changelog

All notable changes to this project will be documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning.

## [0.7.1] - 2026-12-23 — Active Authenticated ZAP DAST Fixes, Worker/DagEditor Coverage Lift & Phase 7 Drafts

### Security & Fixes
- Ran active authenticated OWASP ZAP API scan (`133` URLs, `56` OpenAPI routes, `PASS: 118`, `FAIL-NEW: 0`, `WARN-NEW: 3`).
- Remediated all 3 active ZAP warnings: added strict `Query(pattern=...)` on `status`/`workflow_id` in `approvals.py` and `executions.py` (NUL byte `%00` returns `422` instead of `500`), and added `Cross-Origin-Resource-Policy: same-origin` to `_BASE_SECURITY_HEADERS` in `main.py` (`tests/api/test_zap_dast_regressions.py` PASS).

### Tests & Documentation
- Added `tests/integration/test_worker_tasks_full.py` (`workers/tasks.py` `50.29%/29.63% → 94.15%/81.48%`); backend suite **`120/120` PASS (`93.20%` stmts / `81.43%` br / `91.30%` combined)**.
- Added `frontend/src/__tests__/dageditor_coverage.test.tsx` (`DagEditor.tsx` `69.04%/54.54% → 90.47%/72.72%`); Vitest v5 **`23/23` PASS (`91.11%` stmts / `92.85%` lines / `82.27%` br)**.
- Updated `docs/phase7/{BTECH_REPORT_DRAFT,LIMITATIONS,RELEASE_CHECKLIST}.md` with verified Prompt 11 data and saved `reports/zap_active_auth_summary.json`.

## [0.7.0] - 2026-12-22 — Prompt 11 Single-Trace Browser-to-Worker Acceptance, 0 Axe Violations, 40/40 Soak & Live 300-Trial Bench

### Fixed & Wired (Minimal Production Integration)
- Wired `api` service in `docker-compose.yml` to local host Ollama (`LLM_PROVIDER=ollama`, `host.docker.internal:host-gateway`) while keeping `worker` strictly isolated on `internal: true`.
- Enhanced `data.inspect_schema` (`builtin_tools.py`) to return `missing_by_column` (treating `0` as present).
- Replaced stub worker body in `workers/tasks.py` with full lease-fenced `ZeroTrustToolGateway` execution, `ToolExecutionRecord` + `AuditRecord` persistence, checkpointing, downstream DAG dispatch, cancel handling, and terminal `execution.committed` events.
- Wired `POST /api/v1/executions` (`api/v1/executions.py`) to commit DB rows first and dispatch root attempts across the Redis Celery broker (`task_always_eager=False`), returning `dispatched_tasks` (`node_id`, `attempt_id`, `celery_task_id`); fixed `retry_task` `attempt_unique_no` collision using `func.max(TaskAttempt.attempt_no)`.
- Wired `PlannerPage` (fixture selector, save plan as immutable `WorkflowVersion`, start exact saved version with `root_input`) and `ExecutionsPage` (`?selected=` reload persistence, task output JSON, 1.5s SSE polling).
- Fixed ALL 15 serious + 4 moderate axe violations (`LoginPage` `<main>` landmark, matching theme toggle `aria-label`, dark-mode WCAG AA contrast across `Layout.tsx` & `Pages.tsx`).

### Verified
- Single-trace Playwright acceptance (`live-workflow.spec.ts`): **`3/3` PASS (`25.2s`)** — Fixture B → reload → changed Fixture D → cross-tenant SSE `404`; `reports/axe_{login,overview}.json` **`0` violations**.
- Sustained workflow+Celery+SSE soak (`prompt11_soak_test.py`): **`40/40` completed**, `7.49 req/s` / `7.49 complete/s`, `0` errors.
- Live 300-trial Ollama `qwen3:8b` benchmark (`prompt11_live_300_bench.py`): **`300/300` rows, `100%` completion & correctness**, **`+86.05 ± 29.51 ms` E2E speedup** on `competing_alt_strategies`, **`0.0` waste** on `short_control`.
- Fresh backend suite: **`118/118` PASS (`91.60%` stmts / `78.29%` br / `89.46%` combined)**; Vitest v5: **`20/20` PASS (`85.11%` stmts / `87.43%` lines / `78.48%` br)**; Trivy re-scan `0` vulns on rebuilt `api` & `frontend`; `npm audit` `0` vulns.

## [0.6.3] - 2026-12-22 — Prompt 10 Zero-Vuln Remediation, Playwright E2E, Trivy/ZAP, Worker-Kill, Load & Live 5-Policy Ollama Bench

### Fixed / Hardened
- Upgraded `frontend/` devDeps to `vitest@5.1.2`, `@vitest/coverage-v8@5.1.2`, and `jsdom@31.3.0`: eliminated all **`9` `npm audit` findings (`0 vulnerabilities`)** while keeping `16/16` tests passing.
- Added `apk upgrade --no-cache` to `backend/Dockerfile` and `infra/postgres/Dockerfile` after independent Trivy `v0.77` caught Alpine OS CVEs (`sqlite-libs`, `busybox*`): post-patch Trivy reports **`0` vulnerabilities on all 4 distinct images**; post-rebuild Docker Scout confirms `0C / 0H / 0M / 0L` on `api` (`7df42a30e5f0`) and `postgres` (`16b4d2d8d344`).
- Hardened `frontend/nginx.conf` with `Permissions-Policy`, `Cross-Origin-Resource-Policy: same-origin`, and `base-uri 'self'; form-action 'self'` (OWASP ZAP baseline `FAIL-NEW: 0 | PASS: 64 | WARN-NEW: 4`).
- Fixed Ruff `B023` closure captures and Bandit `B101` asserts in Prompt 10 scripts (`ruff`/`mypy`/`bandit` clean).

### Added & Verified
- Installed `@playwright/test`, `@axe-core/playwright`, and Chromium `v1260` (`npm audit` still `0` vulns); created `frontend/playwright.config.ts`, `frontend/e2e/app.spec.ts`, and `scripts/prompt10_seed_e2e.py`.
- Playwright E2E (`2/2` PASS, `2.80s`), `6` real PNG screenshots (`reports/screenshots/`), and axe-core reports (`0` critical violations; non-critical findings recorded in `TESTING.md`).
- Live worker-kill mid-speculation recovery drill (`223.42 ms` takeover, stale fence blocked) + 20-request concurrent execution/SSE load test (`6.92 exec/s`, `0` errors).
- Live Ollama `qwen3:8b` 5-policy benchmark (`50/50` trials, `100%` valid & correctness-equivalent across all 5 policies).
- Persisted `docs/development/Prompt_10_Phase_6_Integration.md` and built sanitized evidence archive `reports/phase6_evidence_bundle.zip`.

## [0.6.2] - 2026-12-22 — Prompt 9 Safe FIRST_COMPLETED Runtime, 92.11% Frontend Coverage & Greenlet Fix

### Added & Changed
- Safe opt-in `FIRST_COMPLETED` early winner commitment in `scheduler/speculative_runtime.py` (`early_commit=True` / `first_eligible`; preserves default `ranked_best`), single deadline, `cancel_event`, deterministic `branch_id` ordering, task draining & error collection, and separate `time_to_commit_ms` / `cleanup_ms` / `elapsed_ms`.
- Authoritative `WorkflowExecution.cancel_requested` / `cancelled` check inside `CommitCoordinator.commit_attempt`.
- All 5 explicit execution policy names accepted in `POST /api/v1/executions` and selectable in `WorkflowsPage`.
- Added `concurrency = ["greenlet", "thread"]` to `pyproject.toml` `[tool.coverage.run]` (root-cause fix for dropped Coverage.py traces across SQLAlchemy async greenlet switches).
- Added `tests/unit/test_prompt9_early_commit_barriers.py`, `tests/unit/test_prompt9_branch_lifts.py`, `benchmarks/prompt9_early_commit_bench.py`, and `scripts/prompt9_deep_restore_check.py`.
- Installed `@vitest/coverage-v8@3.2.7` in `frontend/`, added `FileReader` fallback in `DagEditor.tsx`, expanded tests (`prompt9.test.tsx`, `prompt9_pages.test.tsx`): **`16/16` PASS**, **`92.11%` stmts/lines**, **`85.11%` branches** (`npm audit`: `9` dev/build vulns noted in `SECURITY.md`).
- Persisted `docs/development/Prompt_09_Phase_6_Runtime_Verification.md` and explained Prompt 8's `1.4` wasted-cost units (`7/30` failed primary tasks × `6.0` cost during fallback).
- *(Backend Python 3.12 test/benchmark/fault/Docker/Ollama steps blocked awaiting Docker Desktop & Ollama startup post-restart.)*

## [0.6.1] - 2026-12-21 — Prompt 8 Verification, Deadlock Fix, 7/7 Fault Drills & 450-Trial Matched Benchmark

### Fixed
- `CommitCoordinator` concurrent speculative fencing bug (sibling attempt lease token blocked legitimate lower-token winner).
- `CommitCoordinator` lock-inversion deadlock (`TaskAttempt -> TaskExecution -> sibling`) resolved via strict hierarchical lock order (`TaskExecution -> TaskAttempt`).
- Speculative sibling lost-race handling now returns `CommitResult(committed=False, reason="spec_group_already_won")` cleanly instead of raising `InvalidStateTransitionError`.
- Corrected premature speculative break-even claim in `BENCHMARKS.md` and `CONTINUATION.md`; updated `BenchmarksPage` subtitle to explicitly label modeled vs measured suites.

### Added
- `tests/unit/test_prompt8_planner_and_ollama.py`, `tests/integration/test_prompt8_critical_branches.py` (`109/109` passing; `91.14%` stmts, `75.25%` branches, `88.71%` combined).
- `scripts/analyze_coverage.py`, `scripts/prompt8_fault_drills.py` (`7/7` PASS), `scripts/prompt8_verify_all_7_demos.py` (`7/7` PASS).
- `benchmarks/prompt8_matched_5policy_bench.py` (`450` paired real-PG trials across 5 policies × 3 workloads).
- `docs/development/Prompt_08_Phase_6_Closure.md`, `docs/evidence/PHASE_06_EVIDENCE_INDEX.md`, and Phase 7 drafts under `docs/phase7/`.

## [0.6.0] - 2026-12-21 — Phase 6 Integration, Zero-CVE Chainguard Frontend, Live Ollama E2E & Fault Drills

### Fixed / Hardened
- Replaced `nginx-unprivileged:stable-alpine-slim` (`5C/4H`) with immutable digest-pinned **`cgr.dev/chainguard/nginx@sha256:d3a7b97e...`** (`8.8 MB`, `uid=65532`, read-only) — **all 5 deployment containers now report `0C / 0H / 0M / 0L`** in Docker Scout; saved `docs/sbom/frontend.spdx.json`.
- Fixed real Ollama HTTP 500 on nested Pydantic `$defs`/`$ref` schemas (`llm/ollama.py` uses strict `format: "json"` + external Pydantic validation) and added exact JSON output contract in `planner/planner.py`.
- Resolved exact statement/branch coverage discrepancy from `reports/coverage.json` (`90.32%` stmts, `74.38%` branches, `87.89%` combined).

### Added & Verified
- Live Ollama `qwen3:8b` end-to-end script (`scripts/live_ollama_e2e.py`): real NL objective → validated DAG (`1,108.43 ms`, `377` tokens, rev 1) → PG → `DurableDagRuntime` → `committed`.
- Live `n=10` `qwen3:8b` planning benchmark (`benchmarks/phase6_live_ollama_bench.py` → `phase6_live_ollama_plan.jsonl`): `100%` valid plans, `1,066.87 ms` median (`±9.94 ms` CI95), `$0.00`.
- Interactive React Flow `DagEditor.tsx` (add/delete, cycle detect, undo/redo, backend validate, immutable save, safe import/export), header-only authenticated `lib/sse.ts`, Cancel button & live SSE stream panel in `ExecutionsPage`, and expanded Vitest suite (`8/8` passed).
- Live Redis 8 stop/start drill (`live=200`, `ready=503` → `ok`), hardened PG 16 backup/restore (`28/28` tables), and proxied `/health/ready` load probe (`p50=11.17ms`, `p95=12.52ms`, `p99=81.19ms`).
- Persisted `docs/development/PHASE_06_REQUIREMENTS.md`.

## [0.5.0] - 2026-12-20 — Persistent Spec, Phase 4 Closure & Phase 5 Full-Stack Core

### Added
- Persistent session instructions & traceability: `AGENTS.md`, `docs/development/{PHASE_04_REQUIREMENTS,PHASE_05_REQUIREMENTS,REQUIREMENTS_TRACEABILITY,CONTINUATION}.md`.
- ADRs: `docs/adr/0008-hardened-postgres-and-redis8-upgrade.md` and `docs/adr/0009-adaptive-speculation-and-occ-protocol.md`.
- Hardened SBOMs: `docs/sbom/postgres-hardened.spdx.json` (63 pkgs), `docs/sbom/redis-hardened.spdx.json` (31 pkgs).
- Phase 4 closure: 5 execution policies & adaptive utility scheduler (`commit/speculation.py`), OCC absent-key `pg_advisory_xact_lock` serialization & single-winner guard (`commit/coordinator.py`), versioned RBAC `CompensationRegistry` (`commit/compensation_registry.py`), SHA-256 verified selective checkpointing (`commit/checkpoints.py`), 4 live PG demos (`demos/phase4_demos.py`), fair 5-policy & 7-variant ablation benchmarks (`benchmarks/phase4_fair_and_ablations.py`), Ollama lifespan init & `/health/ready` probe.
- Phase 5 backend APIs & observability: `observability/metrics.py` (`/metrics`), `api/v1/dashboard.py` (`/overview`, SSE `/stream`, `/checkpoints`, `/recovery/summary`, `/compensations/contracts`, `/workers`, `/benchmarks`, `/settings/runtime`).
- Phase 5 frontend (`frontend/`): React 18 + strict TS + Vite + Tailwind + React Flow + TanStack Query + Recharts + Lucide + Vitest + multi-stage `nginx-unprivileged` Docker image with CSP & same-origin API proxy wired into `docker-compose.yml` (`127.0.0.1:8080`).

## [0.4.0] - 2026-12-20 — Zero-CVE Data Stack, Phase 3 Closure & Phase 4 Speculative Execution / Transactional Recovery

### Security & Container Remediation
- `infra/postgres/Dockerfile` (`agent-engine-postgres:16-hardened`): replaced Go `gosu` (and symlink) with native C `su-exec 0.3-r0` and flattened into `FROM scratch` — **`0C / 0H / 0M / 0L`** (down from `4C / 33H`).
- `infra/redis/Dockerfile` (`agent-engine-redis:8-hardened`): migrated to digest-pinned `redis:8-alpine` + Alpine `3.23` `busybox` upgrade — **`0C / 0H / 0M / 0L`** (down from `1C / 11H`).
- Updated `docker-compose.yml` to build hardened Postgres & Redis images; all 4 runtime containers now report zero CVEs and are healthy.

### Phase 3 Closure
- Implemented `POST /api/v1/workflows/plan` (RBAC `WORKFLOW_WRITE`, `503` fail-closed when LLM disabled, `PlanRevision` provenance + audit logging).
- Added approval HMAC-tamper, self-approval, cross-tenant, revocation, and `BudgetManager` lifecycle integration tests (`budgets/manager.py` `96%`, `security/approval.py` `86%`).

### Phase 4 Added
- Added `ConflictError` (`409`) in `core/errors.py`, plus `StateKV`, `SpeculationBranch`, and `CompensationRecord` models + `exec_mode_phase2` `'speculative'` CHECK (`state/models.py`).
- Added and roundtrip-verified Alembic migration `p4a000000001_phase4_speculation_and_saga.py` (`28` tables).
- Implemented `commit/` package (`speculative_state.py`, `occ.py`, `speculation.py`, `coordinator.py`, `compensation.py`, `outbox.py`) and `scheduler/speculative_runtime.py`.
- Added REST endpoints: `POST /api/v1/executions/emergency-stop`, `GET /branches`, `GET /compensations`, `POST /compensate`, `POST /tasks/{node_id}/reconcile` (`31` live OpenAPI routes).
- Added unit, Hypothesis property-based, concurrency, and PostgreSQL integration tests (`102 passed`, `88.25%` coverage, Semgrep/Bandit/mypy/Ruff clean) and Phase 4 real-PostgreSQL benchmarks (`benchmarks/phase4_benchmarks.py`, `benchmarks/raw/phase4_speculative.jsonl`).

## [0.3.0] - 2026-12-20 — Phase 2 Closure & Phase 3 Agentic Intelligence and Zero-Trust Tool Gateway

### Phase 2 Closure
- Migrated `backend/Dockerfile` (`api` & `worker`) to `python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc` (`63 MB`, `0C/0H/0M/0L` Docker Scout).
- Generated SPDX SBOMs (`docs/sbom/api.spdx.json`, `postgres.spdx.json`, `redis.spdx.json`) and SHA-256 hash-pinned lockfiles (`requirements/runtime.hashed.lock.txt`, `requirements/dev.hashed.lock.txt`).
- Added `security/rate_limit.py` (per-IP/per-account Redis/local limiter, trusted-proxy CIDR resolution, token revocation store) and `Idempotency-Key` SHA-256 payload binding (`409` on mismatch) in `api/v1/executions.py`.
- Fixed oversized-output assignment bug in `scheduler/runtime.py` and restricted `acquire_lease` to `READY`/`RUNNING` in `state/repositories.py`.
- Verified live PostgreSQL backup/restore (`25/25` tables) and Redis stop/start readiness probe (`postgres: ok, redis: ok` after rebuild).

### Phase 3 Added
- Provider-independent LLM layer (`llm/provider.py`, `llm/ollama.py`, `llm/openai_compat.py`, `llm/gpu_admission.py`) with RTX 5070 Ti `qwen3:8b` live GPU smoke test (`2769.41 ms`, `10.68 GiB` VRAM, `$0.00`).
- Structured DAG planner & bounded replanner with loop detection, committed-node preservation, provenance, and 4 role profiles (`planner/planner.py`, `planner/roles.py`).
- Zero-trust tool registry, centralized gateway, restricted MCP adapter, and 4 builtin demo tools (`tools/registry.py`, `tools/gateway.py`, `tools/mcp_adapter.py`, `tools/builtin_tools.py`).
- SSRF/DNS-rebinding guard (`security/ssrf.py`), prompt-injection framing & secret scrubber (`security/prompt_guard.py`), and HMAC-SHA256 bound atomic approval service (`security/approval.py`).
- Atomic row-locked `BudgetManager` (`budgets/manager.py`) and tenant/execution-isolated `ExecutionMemoryStore` (`memory/execution_memory.py`).
- REST APIs wired into `main.py`: `/api/v1/approvals*`, `/api/v1/tools*`, `/api/v1/models`, `/api/v1/audit` (25 live OpenAPI paths).
- 3 live PostgreSQL-backed demonstration workflows (`demos/phase3_demos.py`) and `n=30` deterministic benchmarks (`benchmarks/phase3_benchmarks.py`, `benchmarks/raw/phase3_deterministic.jsonl`).
- Fixed syntax/lint issues in `planner.py`, `provider.py`, `execution_memory.py`, and Phase 3 test files; verified `ruff`, `mypy` strict (60 files), `bandit`, `semgrep` (0 findings), and `pytest --cov` (`92 passed`, `87.90%` coverage).

## [0.2.0] - 2026-12-20 — Phase 1 Closure & Phase 2 Durable Execution Runtime

### Phase 1 Closure
- Approved Docker Python `3.12.16` as primary dev/CI/prod runtime (`ADR-0001`).
- Pinned `postgres:16-alpine` and `redis:7-alpine` by SHA256 digests in `docker-compose.yml`.
- Generated `requirements/dev.lock.txt` and added `backend/Dockerfile.dev` (`agent-engine-dev:local`).
- Remediated `CVE-2025-47273` (`setuptools 70.3.0`) in runtime Docker image by uninstalling build-time `setuptools`/`wheel`/`pip` from `/opt/venv`.
- Executed Semgrep (`p/python`, `p/security-audit`, `p/owasp-top-ten`) with 0 findings.
- Independently verified all arXiv IDs, exact authors, and titles in `RESEARCH.md`.

### Phase 2 Added
- Async SQLAlchemy 2.x engine/session (`state/database.py`) and 22-table authoritative schema (`state/models.py`) covering tenants, users, RBAC, refresh sessions, immutable workflow versions/nodes/deps, executions, tasks, attempts, events, checkpoints, tools, idempotency, budgets, worker leases, approvals, outbox, and audit.
- Alembic async environment with PostgreSQL advisory-lock protection and verified initial migration `ed67afbc0a05_phase2_initial_schema.py` (`upgrade -> downgrade -> upgrade`).
- Argon2id authentication, strict JWT validation, RBAC permission matrix, tenant-isolated repositories, refresh rotation with family-wide reuse detection, and account lockout (`auth/`).
- Fixed critical transactional bug where `AuthenticationError` rolled back refresh-reuse revocation and failed-login lockout counters.
- Versioned REST APIs: `/api/v1/auth/*`, `/api/v1/workflows/*`, `/api/v1/executions/*` with idempotent start, pagination, cancellation, and manual retry.
- Durable non-speculative DAG runtime (`scheduler/runtime.py`) supporting sequential and parallel baselines, priorities, timeouts, jittered exponential backoff, failure/cancellation propagation, dead-lettering, checkpoints, and expired lease recovery.
- Celery worker (`workers/celery_app.py`, `workers/tasks.py`) verified live dispatching `agent_engine.execute_attempt` through Redis and committing fenced state to PostgreSQL.
- Reproducible baseline benchmark suite (`benchmarks/phase2_baselines.py`) and raw results (`benchmarks/raw/phase2_baselines.jsonl`).
- Integration, AuthN/RBAC, IDOR/BOLA, SQLi, fencing, duplicate delivery, and checkpoint recovery tests (`74 passed`, `85.84%` coverage).

## [0.1.1] - 2026-12-20 — Phase 1: Environment Stabilization & Engineering Foundations (Partially Complete)

### Added
- `requirements/runtime.lock.txt`: Verified Python `3.12.16` lockfile for `.[runtime,llm,observability]`.
- `backend/src/agent_engine/domain/contracts.py`: 12 runtime-checkable Phase 2-4 `Protocol` interfaces.
- `tests/fixtures/deterministic_providers.py`: Seeded deterministic LLM/tool fixtures covering 16 normal, fault, and adversarial scenarios with `ensure_test_fixtures_allowed()` production guard.
- `tests/unit/test_phase1_hardening.py` and `tests/unit/test_properties.py` (Hypothesis property-based tests).
- Verified literature bibliography in `RESEARCH.md` with real DOIs, arXiv IDs, and URLs.

### Fixed / Hardened
- Replaced `BaseHTTPMiddleware` with pure-ASGI `ZeroTrustRequestGuardMiddleware` enforcing streaming byte-counted request-body caps (`413` even for chunked/headerless requests), negative `Content-Length` rejection (`400`), HSTS in `prod`, and security headers on all HTTP responses.
- Expanded `core/logging.py` credential redaction (`Basic`, `ghp_`/`github_pat_`, `AKIA`, query params, inline key-value pairs, cycle-safe `Mapping`/`set`).
- Hardened `core/config.py` prod checks (distinct keys, min entropy, HTTPS non-loopback CORS, `ALLOW_TEST_PROVIDERS=false`).
- Hardened `domain/states.py` (`LOCAL_DB_MUTATION` gated to active states) and `domain/dag.py` (no intra-spec-group dependencies, `max_spec_branches`, sorted deterministic warnings).
- Fixed `.dockerignore` (keep root `README.md`), pinned `backend/Dockerfile` base image by SHA256 digest, resolved Compose v5 `pids_limit` conflict, and updated CI to install/audit `requirements/runtime.lock.txt`.

### Verified
- Docker stack healthy (`api` non-root `uid=10001`, `postgres:16-alpine`, `redis:7-alpine`, DB persistence & Redis non-authoritative restart recovery).
- Ollama `0.24.0` `qwen3:8b` GPU offload (`10.68 GiB` VRAM), structured JSON output & tool calling verified.
- Python `3.12.16` CI checks green: `ruff check`, `ruff format --check`, `mypy` strict, `bandit`, `pip-audit` (0 CVEs), `pytest --cov` (62 passed, 93.55% coverage).

## [0.1.0] - 2026-12-20 — Phase 0: Project Initialization

### Added
- Master documentation baseline: `ARCHITECTURE.md`, `SECURITY.md`, `IMPLEMENTATION_PLAN.md`, `PROGRESS.md`, `TESTING.md`, `RESEARCH.md`, `BENCHMARKS.md`, `.env.example`, and 7 ADRs in `docs/adr/`.
- Repository, container, and CI foundations: `.gitignore`, `.dockerignore`, `pyproject.toml`, `.github/workflows/ci.yml`, `docker-compose.yml`, `backend/Dockerfile`, `frontend/README.md`.
- Minimal backend scaffold under `backend/src/agent_engine/`:
  - Fail-closed typed configuration (`core/config.py`).
  - Structured JSON logging with recursive secret redaction (`core/logging.py`).
  - Standardized error envelope and safe exception handling (`core/errors.py`).
  - Formal 11-state execution state machine and invariants (`domain/states.py`).
  - Versioned strict Pydantic v2 workflow/DAG/tool/event/approval schemas (`domain/schemas.py`).
  - Deterministic DAG validator with cycle, missing dependency, duplicate ID, node-count, and depth-limit checks (`domain/dag.py`).
  - FastAPI application factory with security headers, correlation-ID sanitization, CORS allowlist, `/health/live`, `/health/ready`, `/api/v1/meta`, and stateless `/api/v1/workflows/validate`.
  - Clean architectural module packages with responsibility docstrings (`auth`, `security`, `llm`, `planner`, `scheduler`, `state`, `commit`, `tools`, `workers`, `observability`).
- Phase 0 pytest verification suite (`tests/unit/` and `tests/api/`).

### Notes
- Local host Python is `3.10.0` (README targets `3.12+`). Code is compatible with both `3.10` and `3.12+`; Docker and CI target Python `3.12`.
- No database, Redis, auth, LLM, or speculative executor runtime logic is claimed complete in this release.
