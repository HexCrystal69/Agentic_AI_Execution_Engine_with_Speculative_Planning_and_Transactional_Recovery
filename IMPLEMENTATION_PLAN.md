# Implementation Plan

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Alignment:** Mapped directly to `README.md` Section 14 (Phases 1–7) plus Phase 0 Initialization.

---

## Phase Overview & Dependencies

```mermaid
flowchart LR
    P0["Phase 0: Initialization & Verified Scaffold"]
    P1["Phase 1: Requirements, Env Parity, Auth & Lit Survey"]
    P2["Phase 2: Durable DAG Runtime & Baselines"]
    P3["Phase 3: LLM Planning, Tool Gateway & Security Policy"]
    P4["Phase 4: Speculative Scheduler, Commit Protocol & Recovery"]
    P5["Phase 5: Full-Stack Dashboard & Observability"]
    P6["Phase 6: Adversarial Testing, Fault Injection & Benchmarks"]
    P7["Phase 7: Research Report, Reproducibility & Release"]

    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 --> P7
```

---

## Phase 0 — Project Initialization (Current Phase)
- **Deliverables:** Repository audit, environment audit, `ARCHITECTURE.md`, `SECURITY.md`, `IMPLEMENTATION_PLAN.md`, `PROGRESS.md`, `TESTING.md`, `RESEARCH.md`, `BENCHMARKS.md`, `CHANGELOG.md`, `.env.example`, 7 ADRs, `.gitignore`, `.dockerignore`, `pyproject.toml`, `.github/workflows/ci.yml`, `docker-compose.yml`, `backend/Dockerfile`, minimal FastAPI + domain state machine + strict schemas + DAG validator scaffold, and verified initial pytest suite.
- **Exit Criteria:** Scaffold imports cleanly, FastAPI test client probes pass, state machine invariants and DAG validator tests pass, `README.md` updated with strictly verified evidence.

## Phase 1 — Environment Parity, Requirements Lock & Literature Review
- **Dependencies:** Phase 0 complete; internet/package installation enabled or Docker Python 3.12 runtime active.
- **Deliverables:**
  - Upgrade local dev runtime to **Python 3.12+** (or configure WSL2/Docker devcontainer).
  - Install and lock dependencies (`alembic`, `celery`, `argon2-cffi`, `asyncpg`/`psycopg`, `ruff`, `mypy`, `bandit`, `pip-audit`, `hypothesis`, `opentelemetry-*`, `structlog`).
  - Complete systematic literature review in `RESEARCH.md` with verified citations (DOI/arXiv/URLs) covering speculative agent execution, DAG scheduling, Temporal/LangGraph/Ray, Saga compensation, and prompt-injection defenses.
  - Lock functional/non-functional specs and formal state transition table review.
  - Deterministic mock LLM & simulated tools module under `tests/fixtures/` (and opt-in dev/benchmark registry).
- **Exit Criteria:** `ruff`, `mypy`, `bandit`, `pip-audit`, and `pytest` execute cleanly in Python 3.12; lockfile committed; literature survey verified.

## Phase 2 — Durable DAG Runtime & Non-Speculative Baselines
- **Dependencies:** Phase 1; PostgreSQL 16 + Redis 7 running (via Docker Compose or local service).
- **Deliverables:**
  - SQLAlchemy 2.0 models + Alembic migrations (all tables in `ARCHITECTURE.md` Section 7).
  - Least-privilege PostgreSQL roles (app role cannot `UPDATE`/`DELETE` `execution_events` or `audit_logs`).
  - AuthN/AuthZ foundation (`argon2-cffi`, JWT/session rotation, RBAC, tenant-scoped repository base class, CSRF for cookies).
  - Authenticated workflow & execution APIs (`/api/v1/workflows`, `/api/v1/executions`, pagination, idempotency keys).
  - Sequential execution baseline & non-speculative parallel topological scheduler (bounded concurrency, priorities, backpressure).
  - Append-only event log, basic checkpoints, worker heartbeats, and Redis-loss recovery check.
- **Exit Criteria:** Integration tests against real PostgreSQL + Redis pass; sequential & parallel baselines execute deterministically on fixture DAGs; IDOR/BOLA negative tests pass.

## Phase 3 — LLM Planning, Zero-Trust Tool Gateway & Policy Enforcement
- **Dependencies:** Phase 2.
- **Deliverables:**
  - `LLMProvider` adapter interface, Local Ollama adapter (GPU VRAM semaphore for RTX 5070 Ti), optional disabled-by-default cloud adapter, capability checks, token/cost tracking.
  - Structured planner, executor, validator, and bounded replanner roles (max recursion/replan limits).
  - Zero-Trust Tool Gateway: schema validation, `SideEffectClass` enforcement, SSRF guard (allowlist + DNS/IP check + redirect check), prompt-injection data framing, secret/tenant scrubbing before LLM context, output redaction.
  - Cryptographic approval binding service (HMAC-SHA256 + single-use DB consumption + expiry).
  - Optional allowlisted MCP tool adapter with least-privilege scopes.
  - Budget & quota enforcer (tokens, cost, wall-clock time, tool calls, recursion depth).
- **Exit Criteria:** Prompt-injection, tool-poisoning, SSRF, approval-tampering, and approval-replay security tests pass; Ollama smoke test verified (when running).

## Phase 4 — Speculative Scheduling, Commit Protocol & Transactional Recovery
- **Dependencies:** Phase 3.
- **Deliverables:**
  - Speculation policy engine (confidence/cost/VRAM admission, branch cap, early pruning/cancellation).
  - Isolated branch state namespaces (`spec/<branch_id>`) and snapshot read-set tracking.
  - Commit coordinator: monotonic `fencing_token` verification, lease renewal/reaping, OCC read-set conflict detection, atomic winner selection + sibling cancellation.
  - Transactional outbox relay to Redis/Celery.
  - Saga compensation engine (reverse commit order, idempotency keys) and `uncertain` outcome reconciliation workflow (automated + human review).
  - Cancellation, DLQ, manual recovery, and emergency stop controls.
- **Exit Criteria:** Fault-injection tests prove zero stale-worker commits, zero duplicate committed effects in supported scenarios, zero irreversible side effects on speculative branches, and deterministic crash-recovery resumption.

## Phase 5 — Full-Stack Dashboard & Observability
- **Dependencies:** Phase 4 (API/event streams stable).
- **Deliverables:**
  - React + TypeScript (Vite) dashboard under `frontend/`.
  - Auth UI, project/workflow manager, interactive DAG visualization with live node & speculative branch states (WebSocket/SSE authenticated & tenant-scoped).
  - Execution timeline, retries, checkpoints, validation outcomes, compensation/reconciliation inspector, and bound approval modal.
  - Token/cost/latency/VRAM metrics and baseline comparison views.
  - Safe untrusted-content rendering (strict CSP, zero `dangerouslySetInnerHTML`), WCAG-aligned keyboard navigation & responsive states.
  - OpenTelemetry tracing, Prometheus metrics, alerts, and correlation-ID propagation across API -> worker -> tool.
- **Exit Criteria:** Frontend build, lint, typecheck, and Playwright E2E/a11y tests pass; cross-tenant WebSocket leakage tests pass.

## Phase 6 — Adversarial Testing, Fault Injection, Benchmarking & Deployment Hardening
- **Dependencies:** Phase 5.
- **Deliverables:**
  - Full test pyramid: unit, integration, E2E, property-based (Hypothesis), concurrency/race tests, crash recovery, fault injection, load/stress/soak & memory leak checks.
  - Security verification: Bandit, pip-audit, Semgrep, npm audit, secret scanning, container image scanning, authorized OWASP ZAP scan against local staging.
  - Coverage verification (>= 85% overall backend, >= 95% critical scheduler/auth/commit modules).
  - Reproducible benchmark harness comparing sequential, parallel non-speculative, full restart, no-tx recovery, and optional LangGraph baseline across 4 canonical workloads with repeated trials, seeds, and uncertainty intervals; ablation studies.
  - Backup/restore drill (PostgreSQL) and clean-machine Docker Compose smoke test.
  - Implement and verify all 4 README demos (Demo 1–4).
- **Exit Criteria:** All release-gate security scans show zero unresolved Critical/High findings; benchmarks reproducible with raw artifacts and plots.

## Phase 7 — Research Report, Reproducibility Package & Final Release
- **Dependencies:** Phase 6.
- **Deliverables:**
  - Final `RESEARCH.md` & `BENCHMARKS.md` with actual verified results, negative findings, trade-offs, limitations.
  - B.Tech project report, literature survey, presentation deck, demo recording, troubleshooting guide, license & third-party attributions.
  - Versioned release tag (`v1.0.0`) after manual review of all README Section 13 release gates.
- **Exit Criteria:** Clean-install reproducibility confirmed; all mandatory checklist items traceable to code, tests, or documented exclusions.
