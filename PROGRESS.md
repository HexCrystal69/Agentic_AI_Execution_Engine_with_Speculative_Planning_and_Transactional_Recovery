# Progress Tracker

**Last Updated:** 2026-12-20  
**Phase 1 Status:** **CLOSED** (Docker Python `3.12.16` approved as primary runtime, digest-pinned base images, SHA-256 hash-pinned lockfiles, Semgrep 0 findings, `RESEARCH.md` independently verified).  
**Phase 2 Status:** **CLOSED WITH DOCUMENTED EXCEPTIONS** (24-table SQLAlchemy 2.x schema + Alembic roundtrip migration, Argon2id/JWT auth, RBAC & tenant isolation, distributed per-IP/per-account rate limiting + trusted proxy resolution, `Idempotency-Key` payload binding, live backup/restore drill `25/25` tables, live Redis stop/start readiness probe, `api`/`worker` migrated to `python:3.12-alpine` with `0C/0H/0M/0L`, SPDX SBOMs generated; *exceptions:* upstream `postgres:16-alpine` `4C/33H` & `redis:7-alpine` `1C/11H` CVEs awaiting explicit risk acceptance, and several critical modules remain below the 95% stretch branch target).  
**Phase 3 Status:** **IMPLEMENTED & VERIFIED** (Provider-independent LLM abstraction, RTX 5070 Ti `qwen3:8b` live GPU-verified, GPU admission controller, structured DAG planner & bounded replanner, 4 agent role profiles, zero-trust tool registry & gateway, SSRF/DNS-rebinding guard, prompt-injection framing, HMAC-bound atomic single-use approval service & API, restricted MCP adapter, atomic `SELECT ... FOR UPDATE` budget manager, isolated execution memory, 3 live end-to-end demo workflows, `92/92` tests passing at `87.90%` coverage, `n=30` deterministic benchmarks).

---

## 1. Key Defects Caught & Fixed (Phase 2 Closure & Phase 3)
1. **CRITICAL (Auth Security) — Transaction rollback wiped refresh-reuse revocation & login lockouts:** Fixed via explicit `await session.commit()` on `AuthenticationError` in `api/v1/auth.py` (`/login`, `/refresh`).
2. **CRITICAL/HIGH (Container CVEs) — Debian Trixie Perl CVEs (`2C/1H`) & `setuptools 70.3.0` (`CVE-2025-47273`):** Remediated by migrating `backend/Dockerfile` to `python:3.12-alpine` digest and uninstalling `setuptools`, `wheel`, and `pip` from `/opt/venv`.
3. **HIGH (Runtime Bug) — Oversized task output left assigned before raising:** In `scheduler/runtime.py`, moved `output = candidate` to execute strictly after size validation.
4. **MEDIUM (Defense-in-Depth) — `acquire_lease` accepted terminal/failed attempts:** Restricted `repositories.py` `acquire_lease` strictly to `READY`/`RUNNING` attempts.
5. **MEDIUM (Data Integrity) — Demo 3 FK violation on synthetic `attempt_id`:** Fixed `demos/phase3_demos.py` to create a real `TaskAttempt` row in PostgreSQL.
6. **MEDIUM (Syntax/Lint) — Indentation & lint cleanup in `planner.py`, `provider.py`, `execution_memory.py`, and Phase 3 test files:** Resolved cleanly; `ruff check`, `ruff format --check` (79 files), strict `mypy` (60 source files), `bandit`, and `semgrep` all pass (`exit=0`).
7. **LOW (Test DB Driver/User) — Integration tests require `postgresql+psycopg://` with `POSTGRES_USER`/`POSTGRES_DB` from `.env` (`agent_engine_app`).** Confirmed live DB connectivity and 92/92 passing tests.

## 2. Verified Live Stack
- **Primary Runtime:** Docker Python `3.12.16` (`python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc`). Windows system Python `3.10.0` untouched (`ADR-0001`).
- **Running Services:**
  - `postgres:16-alpine@sha256:e7642ac3...` (healthy, `internal` net only, port `5432` not exposed)
  - `redis:7-alpine@sha256:7f7d30b7...` (healthy, `internal` net only, `ReadOnly=true`, port `6379` not exposed)
  - `api` (rebuilt Alpine image, `uid=10001`, `127.0.0.1:8000->8000`, healthy, `/health/ready` reports `postgres: ok, redis: ok`, 25 OpenAPI paths live)
  - `worker` (rebuilt Alpine image, Celery worker on `internal` net only)
- **Dev/QA Image:** `agent-engine-dev:local` (Python `3.12.16`, `requirements/dev.lock.txt`).
- **Local GPU / Ollama:** NVIDIA RTX 5070 Ti (16 GB VRAM), Ollama `0.24.0`, `qwen3:8b` (`10.68 GiB` VRAM, 100% GPU offload, live `OllamaProvider` structured call: `2769.41 ms`, `$0.00`).
- **Lockfiles:** `requirements/runtime.hashed.lock.txt` (`1,378` SHA-256 hashes), `requirements/dev.hashed.lock.txt` (`2,220` SHA-256 hashes).
- **SBOMs:** `docs/sbom/api.spdx.json` (127 pkgs), `docs/sbom/postgres.spdx.json` (66 pkgs), `docs/sbom/redis.spdx.json` (26 pkgs).

## 3. Known Gaps & Residual Risks (Do Not Proceed to Phase 4 Without Review)
1. **Upstream DB/cache container CVEs (unresolved in official digests):**
   - `postgres:16-alpine`: `4C / 33H` in bundled `gosu` Go `stdlib 1.24.6` (internal network only, port unexposed).
   - `redis:7-alpine`: `1C / 11H` in Alpine 3.22 `zlib 1.3.2-r1`, `openssl 3.5.9-r0`, `busybox 1.37.0-r20` (internal network only, `ReadOnly=true`, port unexposed).
   - Requires explicit project risk acceptance or newer upstream patched digests.
2. **Critical-module 95% branch coverage target:** Overall backend coverage is **`87.90%`** (passes 85% gate). Modules below 95% include `api/v1/executions.py` (`51%`), `api/v1/approvals.py` (`59%`), `budgets/manager.py` (`63%`), `api/health.py` (`69%`), `security/approval.py` (`75%`), `llm/ollama.py` (`75%`), `llm/openai_compat.py` (`78%`), `main.py` (`79%`), `api/v1/workflows.py` (`80%`), `workers/tasks.py` (`83%`), `tools/mcp_adapter.py` (`83%`), `tools/gateway.py` (`86%`), `scheduler/runtime.py` (`88%`), `security/ssrf.py` (`89%`), `security/rate_limit.py` (`89%`), `auth/service.py` (`89%`), `llm/provider.py` (`89%`), `auth/dependencies.py` (`90%`), `state/repositories.py` (`94%`).
3. **Natural-language planning REST endpoint:** `StructuredDagPlanner` is implemented and tested; exposing an authenticated `/api/v1/workflows/plan` route wired to live Ollama / configured provider remains for follow-up.
4. **Live Phase 3 Ollama benchmark trials (`n>=30`):** Only deterministic benchmarks (`n=30`) and a single live `qwen3:8b` smoke test have been recorded so far.
5. **Remote GitHub Actions CI & DAST (OWASP ZAP):** Pending remote publication / Phase 5–6 staging.
6. **Phase 4 Speculative Execution:** **NOT STARTED** (explicitly paused pending review of Phase 3).
