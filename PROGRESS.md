# Progress Tracker

**Last Updated:** 2026-12-20  
**Phase 1 Status:** **CLOSED** (Docker Python `3.12.16` approved as primary runtime, digest-pinned base images, runtime & dev lockfiles audited CVE-free, Semgrep 0 findings, `setuptools` CVE remediated, `RESEARCH.md` independently verified).  
**Phase 2 Status:** **IMPLEMENTED & VERIFIED** (22-table SQLAlchemy 2.x schema + Alembic roundtrip migration, Argon2id/JWT auth with refresh rotation/reuse-detection/lockout, RBAC & tenant isolation, workflow & execution REST APIs, durable sequential/parallel DAG engine, Celery leased/fenced worker verified live, 74/74 tests passing at `85.84%` coverage, baseline benchmarks recorded).

---

## 1. Key Defects Caught & Fixed During Phase 1 Closure / Phase 2
1. **CRITICAL (Auth Security) — Transaction rollback wiped refresh-reuse revocation & login lockouts:** In `api/v1/auth.py`, raising `AuthenticationError` rolled back the SQLAlchemy session before committing family-wide refresh revocation and failed-login lockout counters! **Fixed:** explicit `await session.commit()` on `AuthenticationError` in `/login` and `/refresh`, verified by real PostgreSQL integration tests.
2. **HIGH (Container CVE) — `setuptools 70.3.0` (`CVE-2025-47273`):** Remediated by uninstalling build-time `setuptools`, `wheel`, and `pip` from `/opt/venv` in `backend/Dockerfile`. Confirmed eliminated by Docker Scout (`2C/2H` → `2C/1H` upstream-only Debian `perl`).
3. **HIGH (Runtime) — Missing `greenlet` for SQLAlchemy asyncio:** Fixed `pyproject.toml` (`SQLAlchemy[asyncio]>=2.0,<3.0`) and regenerated both lockfiles (`pip-audit`: 0 CVEs).
4. **MEDIUM (DevOps) — Inline `#` comments in `.env`/`.env.example`:** Broke Docker `--env-file` parsing. Moved all comments onto dedicated lines.
5. **MEDIUM (Security) — `database_url` / `redis_url` missing `repr=False`:** Added `repr=False` in `core/config.py` so DSNs never leak in `repr(settings)`.
6. **MEDIUM (Celery) — Unregistered task:** Added `include=["agent_engine.workers.tasks"]` in `celery_app.py`; verified live `agent_engine.execute_attempt` execution committing to PostgreSQL.

## 2. Verified Environment & Stack
- **Primary Runtime:** Docker Python `3.12.16` (`python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`). Windows Python `3.10.0` untouched (`ADR-0001`).
- **Digest-pinned infra:** `postgres:16-alpine@sha256:e7642ac3...` (healthy, `internal` net only), `redis:7-alpine@sha256:7f7d30b7...` (healthy, `internal` net only, `ReadOnly=true`), `api` (`uid=10001`, `127.0.0.1:8000->8000`, `healthy`), `worker` (`celery@ ready`, `internal` net only).
- **Dev/test image:** `agent-engine-dev:local` built from `backend/Dockerfile.dev` + `requirements/dev.lock.txt`.
- **Ollama:** `0.24.0`, `qwen3:8b` (`10.68 GiB` VRAM, cold `51.6s`, warm `0.44s`, structured output & tool calling verified).

## 3. Known Gaps & Residual Risks (Carried into Phase 3)
1. **Critical-module branch coverage gap:** Overall backend coverage is **`85.84%`** (passes 85% gate), while `auth/service.py` (`51%`), `api/v1/executions.py` (`53%`), `workers/tasks.py` (`75%`), and `scheduler/runtime.py` (`84%`) remain below the 95% stretch target — add targeted branch tests in Phase 3 hardening.
2. **Hash-pinned pip lockfiles:** Exact versions are locked in `requirements/runtime.lock.txt` and `requirements/dev.lock.txt` and audited with `pip-audit --strict` (0 CVEs); SHA-256 `--hash=` pinning is still pending.
3. **Upstream Debian `perl` CVEs:** 2C/1H in `perl 5.40.1-6+deb13u1` (no upstream fix in Debian Trixie; Python runtime does not execute Perl). Monitor base image updates / evaluate distroless in Phase 6.
4. **Remote GitHub Actions CI:** Not executed remotely yet (no remote repo configured).
5. **Approval & audit REST endpoints + rate limiting on `/auth/login`:** Account lockout is implemented; per-IP HTTP rate limiting (`slowapi`) and approval/audit APIs land in Phases 3–4.
