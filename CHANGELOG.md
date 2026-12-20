# Changelog

All notable changes to this project will be documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning.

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
