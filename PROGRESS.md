# Progress Tracker

**Last Updated:** 2026-12-20  
**Phase 1 Status:** **CLOSED** (`d540c48` / `bf59251`)  
**Phase 2 Status:** **CLOSED** (`397009e` + hardened DB/cache images below — **all 4 containers now `0C / 0H / 0M / 0L`**)  
**Phase 3 Status:** **CLOSED WITH DOCUMENTED COVERAGE GAPS** (`57efc00` + `POST /api/v1/workflows/plan`, approval tamper/self-approval/revoke tests, `budgets/manager.py` raised to `96%`, `security/approval.py` raised to `86%`)  
**Phase 4 Status:** **IMPLEMENTED & VERIFIED (Paused before Phase 5)** — 28-table PostgreSQL schema (`p4a000000001`), `CommitCoordinator`, `OCC`, `SpeculationPolicyEngine`, `SpeculativeStateStore`, `SagaCompensationEngine`, `TransactionalOutboxRelay`, `SpeculativeExecutionRuntime`, 5 new REST endpoints (`31` total live OpenAPI routes), `102/102` tests passing (`88.25%` coverage), Semgrep/Bandit/mypy/Ruff clean, real-PostgreSQL Phase 4 benchmarks recorded.

---

## 1. Post-`57efc00` Completed Work
1. **Zero-CVE PostgreSQL & Redis Remediation (Docker Scout `0C / 0H / 0M / 0L` on ALL 4 containers):**
   - `infra/postgres/Dockerfile` (`agent-engine-postgres:16-hardened`): discovered `/usr/local/bin/su-exec` was a symlink to Go `gosu`; removed `gosu` + symlink, installed Alpine's native C `su-exec 0.3-r0`, updated `docker-entrypoint.sh`, and flattened into `FROM scratch` (`63 pkgs`, `118 MB`, **`0C/0H/0M/0L`** — down from `4C/33H`).
   - `infra/redis/Dockerfile` (`agent-engine-redis:8-hardened`): upgraded from `redis:7-alpine` (`1C/11H`) to digest-pinned `redis:8-alpine@sha256:7c001f90...` + upgraded Alpine `3.23` `busybox` (`31 pkgs`, `46 MB`, **`0C/0H/0M/0L`**).
   - Wired both into `docker-compose.yml`; live stack up & healthy preserving persistent `postgres_data`.
2. **Phase 3 Closure:**
   - Implemented `POST /api/v1/workflows/plan` (RBAC `WORKFLOW_WRITE`, fails closed `503` when `LLM_PROVIDER=disabled`, `PlanRevision` provenance + `AuditRecord`).
   - Added approval tamper (corrupted HMAC), self-approval rejection, cross-tenant decision rejection, revocation, and `BudgetManager` lifecycle integration tests (`tests/integration/test_phase3_closure_coverage.py`).
   - Lifted `budgets/manager.py` `63% → 96%`, `security/approval.py` `75% → 86%`, `api/v1/workflows.py` `80% → 84%`.
3. **Phase 4 Speculative Execution, Conflict-Safe Commitment & Transactional Recovery:**
   - Added `ConflictError` (`409`) in `core/errors.py`.
   - Added `StateKV`, `SpeculationBranch`, `CompensationRecord` models and expanded `workflow_executions.mode` CHECK to include `'speculative'` (`state/models.py`).
   - Added Alembic migration `backend/alembic/versions/p4a000000001_phase4_speculation_and_saga.py` — roundtrip verified (`upgrade -> downgrade -1 -> upgrade`, **`28` tables**, `p4a000000001 (head)`).
   - Added optional `spec_group_id` / `branch_id` to `SqlTaskAttemptRepository.create_attempt`.
   - Implemented `backend/src/agent_engine/commit/`: `speculative_state.py`, `occ.py`, `speculation.py`, `coordinator.py`, `compensation.py`, `outbox.py`.
   - Implemented `backend/src/agent_engine/scheduler/speculative_runtime.py`.
   - Added Phase 4 REST endpoints (`api/v1/executions.py`): `POST /emergency-stop`, `GET /{id}/branches`, `GET /{id}/compensations`, `POST /{id}/compensate`, `POST /{id}/tasks/{node_id}/reconcile`.
   - Added tests: `tests/unit/test_phase4_commit_and_occ.py` (incl. Hypothesis property test) & `tests/integration/test_phase4_speculation_saga_and_api.py`.
   - Added & ran `benchmarks/phase4_benchmarks.py` -> `benchmarks/raw/phase4_speculative.jsonl`.
   - Full verification: `ruff check` exit `0`, `ruff format --check` (`92` files), `mypy` strict (`67` files), `bandit` (`0` findings), `semgrep` (`0` findings on Phase 4 modules), **`pytest --cov`: `102 passed, 0 failed, 88.25%` coverage**.

## 2. Live Runtime Status
- `api` (`python:3.12-alpine`): healthy (`127.0.0.1:8000->8000`), `0C/0H/0M/0L`, **31 live OpenAPI paths**, `/health/ready` reports `{"postgres":"ok","redis":"ok"}`.
- `worker` (`python:3.12-alpine`): up (`celery` worker), `0C/0H/0M/0L`.
- `postgres` (`agent-engine-postgres:16-hardened`): healthy (`internal` net, unexposed), `0C/0H/0M/0L`.
- `redis` (`agent-engine-redis:8-hardened`): healthy (`internal` net, `ReadOnly=true`, unexposed), `0C/0H/0M/0L`.

## 3. Remaining Known Gaps (Before Phase 5 / Final Release)
1. **Critical-module 95% branch-coverage target:** Overall is `88.25%` (above 85% gate). Modules >=95% include `commit/occ.py` (`100%`), `commit/speculation.py` (`100%`), `commit/speculative_state.py` (`95%`), `budgets/manager.py` (`96%`), `domain/*` (`96-100%`), `state/models.py` (`100%`), `auth/permissions.py` (`100%`), `auth/security.py` (`98%`), `security/prompt_guard.py` (`100%`), `planner/roles.py` (`95%`), `tools/builtin_tools.py` (`98%`), `demos/phase3_demos.py` (`98%`). Below 95% remain: `api/v1/executions.py` (`52%`), `api/v1/approvals.py` (`59%`), `commit/compensation.py` (`67%`), `api/health.py` (`69%`), `llm/ollama.py` (`75%`), `llm/openai_compat.py` (`78%`), `main.py` (`79%`), `tools/mcp_adapter.py` (`83%`), `workers/tasks.py` (`83%`), `api/v1/workflows.py` (`84%`), `security/approval.py` (`86%`), `tools/gateway.py` (`86%`), `commit/coordinator.py` (`88%`), `scheduler/runtime.py` (`88%`), `auth/service.py` (`89%`), `security/rate_limit.py` (`89%`), `security/ssrf.py` (`89%`), `scheduler/speculative_runtime.py` (`90%`), `commit/outbox.py` (`93%`), `state/repositories.py` (`93%`).
2. **External compensation handler registry for `POST /api/v1/executions/{id}/compensate`:** Endpoint safely transitions non-irreversible pending records to `UNCERTAIN` when no external handler is wired; wiring domain-specific reversible handlers happens with Phase 5/6 Demo 3.
3. **Phase 5 Frontend Dashboard (`frontend/`):** Not started (paused after Phase 4 for review).
4. **Live multi-trial Ollama (`n>=30`) speculative benchmarks, remote GitHub Actions CI & OWASP ZAP DAST:** Pending Phases 5–6.
