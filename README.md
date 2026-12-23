# Agentic AI Execution Engine

**with Speculative Planning and Transactional Recovery**

A secure Agentic AI execution engine combining local LLM DAG planning, speculative branching, optimistic concurrency control, transactional recovery, authorized tool execution, and live workflow observability.

> **Project Type:** Final-Year B.Tech Computer Science Major Project  
> **Latest Verified Local Commit:** `7758ab0` (`main`, parent `fb9d232`)  
> **Primary Runtime:** Docker Python `3.12.16` (`python:3.12-alpine`) · PostgreSQL `16` (hardened) · Redis `8` (hardened) · Celery · React `18` / TypeScript · Ollama `0.24.0` (`qwen3:8b`, RTX 5070 Ti 16 GB)

> **Documentation Hub:** [ARCHITECTURE.md](ARCHITECTURE.md) · [SECURITY.md](SECURITY.md) · [TESTING.md](TESTING.md) · [BENCHMARKS.md](BENCHMARKS.md) · [RESEARCH.md](RESEARCH.md) · [PROGRESS.md](PROGRESS.md) · [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) · [CHANGELOG.md](CHANGELOG.md) · [ADRs](docs/adr/) · [Evidence Index](docs/evidence/PHASE_06_EVIDENCE_INDEX.md) · [Phase 7 Report Draft](docs/phase7/BTECH_REPORT_DRAFT.md)

---

## Table of Contents

1. [What This Project Does](#1-what-this-project-does)
2. [Current Verification Snapshot](#2-current-verification-snapshot)
3. [Architecture Diagrams (Mermaid)](#3-architecture-diagrams-mermaid)
4. [How It Works — Core Subsystems](#4-how-it-works--core-subsystems)
5. [Execution Modes & Empirical Results](#5-execution-modes--empirical-results)
6. [Security Architecture & Scan Results](#6-security-architecture--scan-results)
7. [API & Frontend Control Plane Overview](#7-api--frontend-control-plane-overview)
8. [Repository Structure](#8-repository-structure)
9. [Quick Start & Local Verification Commands](#9-quick-start--local-verification-commands)
10. [Hardware Baseline & Runtime Decisions](#10-hardware-baseline--runtime-decisions)
11. [Honest Limitations & Remaining Release Items](#11-honest-limitations--remaining-release-items)
12. [Original Project Checklist (Preserved)](#12-original-project-checklist-preserved)

---

## 1. What This Project Does

Conventional LLM agent frameworks execute tool calls sequentially or with naive parallelism—and rely heavily on prompts for safety. When an LLM generates an invalid plan, a tool fails midway, a worker crashes, or two parallel branches race on shared state, those frameworks often corrupt state, repeat side effects, or force a full workflow restart.

This project implements its **own durable, zero-trust execution engine** from first principles rather than wrapping an existing agent orchestration framework. Given a natural-language objective and optional dataset/input fixture, the engine:

1. **Plans safely** — Uses a local LLM (`qwen3:8b` via Ollama, or configurable OpenAI-compatible adapters) behind bounded replanning and strict Pydantic schema validation to emit an immutable, versioned Directed Acyclic Graph (`WorkflowDagSpec`).
2. **Validates deterministically** — Checks cycles, node/edge/depth limits, speculation-group rules, tool allowlists, permissions, and side-effect classes outside the LLM.
3. **Executes durably & speculatively** — Supports five selectable execution policies (`sequential`, `parallel`, `speculative_fixed`, `speculative_confidence`, and `speculative_adaptive`), dispatching ready tasks across a Redis-backed Celery broker to lease-fenced isolated workers.
4. **Protects state transactionally** — Runs speculative branches inside isolated `spec/<branch_id>` workspaces, detects read/write and phantom conflicts via optimistic concurrency control (OCC) + PostgreSQL advisory locks, commits at most one validated winner atomically (`FIRST_COMPLETED` early commit or `ranked_best`), and cancels losing siblings.
5. **Enforces zero-trust security programmatically** — Every tool and MCP call flows through a centralized `ZeroTrustToolGateway` with RBAC, tenant isolation, SSRF/DNS-rebinding guards, prompt-injection data framing, single-use HMAC-bound human approvals for sensitive/irreversible actions, and immutable audit logging.
6. **Recovers without full restarts** — Uses PostgreSQL as the authoritative state store, SHA-256 verified execution checkpoints, a transactional outbox, fencing tokens to reject stale workers, best-effort saga compensation for supported reversible actions, and explicit human reconciliation for uncertain external outcomes.
7. **Streams live observability** — Presents a 12-route React/TypeScript control plane with interactive DAG editing, header-only authenticated SSE event streaming (`Last-Event-ID` replay), approval management, speculation inspection, recovery views, audit logs, and benchmark charts.

---

## 2. Current Verification Snapshot

| Area | Status | Verified Result (`7758ab0`) |
|---|---|---|
| Single-trace live E2E | **PASS** | Unmocked Chromium → Ollama `qwen3:8b` → immutable `WorkflowVersion` → Redis Celery (`task_always_eager: false`) → isolated `worker` → `ZeroTrustToolGateway` (`allow`) → PG commit → SSE → UI → reload (`["B"]` and changed fixture `["D"]`, cross-tenant SSE `404`) |
| Backend tests & coverage | **PASS** *(br partial)* | **`120/120` passed** (`37.62s`, greenlet-aware Coverage.py): **`93.20%` stmts** (`4,496/4,824`), **`81.43%` br** (`754/926`), **`91.30%` combined** (`5,250/5,750`). `workers/tasks.py`: `94.15%` stmts / `81.48%` br |
| Frontend tests & coverage | **PASS** *(br partial)* | **`23/23` Vitest v5 passed**: **`91.11%` stmts**, **`92.85%` lines**, **`82.27%` br** (`Layout`, `DagViewer`, `StatusBadge` `100%`; `api.ts` `100%` stmts/lines; `sse.ts` `97.43%/95.23%` br) |
| Accessibility (axe-core WCAG) | **PASS** | **`0` violations** on both Login (`[]`) and Overview (`[]`); 9 desktop/mobile PNG screenshots retained |
| Live 300-trial `qwen3:8b` bench | **PASS** | **`300/300` trials**, `100%` completion & correctness across all 5 policies. `competing_alt_strategies` (`parallel - adaptive`): **`+86.05 ± 29.51 ms` E2E** / **`+74.88 ± 22.73 ms` exec**. `short_control`: **`0.0` speculation waste** |
| Sustained soak & recovery | **PASS** | **`40/40`** real workflow+Celery+SSE executions completed (`7.49 req/s` / `7.49 complete/s`, `0` errors); worker-kill takeover **`200.21 ms`** (`stale_write_blocked: true`); deep restore **`13/13` tables** (`0` FK orphans) |
| Container & dependency scans | **PASS** | Trivy `v0.77`: **`0` vulns** across all 4 distinct images · Docker Scout: **`0C/0H/0M/0L`** · `npm audit`: **`0` vulns** |
| Active authenticated ZAP DAST | **PASS** | Scanned **`133` URLs** (`56` OpenAPI routes): **`PASS: 118` · `FAIL-NEW: 0` · `3 WARN` fixed live** (`%00` → `422`, `CORP: same-origin` header) |
| Static analysis & typing | **PASS** | `ruff format --check`, `ruff check`, strict `mypy`, `bandit` (`0` High/Med), `semgrep` (`0` findings) |
| Fault drills & demos | **PASS** | **`7/7`** real PostgreSQL fault-injection drills · **`7/7`** Phase 3 & 4 demonstration workflows |

---

## 3. Architecture Diagrams (Mermaid)

### 3.1 System Architecture & Zero-Trust Network Topology

Only `frontend` and `api` attach to the `edge` bridge network (bound strictly to loopback `127.0.0.1`). PostgreSQL, Redis, and Celery workers are isolated on the `internal: true` network with no outbound internet access. Only `api` bridges `host.docker.internal:11434` to reach the local host Ollama server.

```mermaid
flowchart LR
    User["Browser User (127.0.0.1:8080)"]

    subgraph EdgeNet["Docker Network: edge (loopback only)"]
        FE["frontend (Chainguard Nginx, uid 65532, read-only)"]
        API["api (FastAPI, Python 3.12-alpine, uid 10001, read-only)"]
    end

    subgraph HostGPU["Local Host GPU (RTX 5070 Ti, 16 GB VRAM)"]
        Ollama["Ollama 0.24.0 (qwen3:8b, max_concurrent=1)"]
    end

    subgraph InternalNet["Docker Network: internal (internal: true)"]
        PG["postgres (PostgreSQL 16 hardened, 28 tables, authoritative)"]
        RD["redis (Redis 8 hardened, non-authoritative broker & cache)"]
        WK["worker (Celery, acks_late=true, eager=false, read-only)"]
    end

    User -->|"HTTPS/HTTP + CSP + Bearer"| FE
    FE -->|"Proxy /api, /health, SSE"| API
    API -->|"LLM_PROVIDER=ollama (host-gateway)"| Ollama
    API -->|"Parameterized SQL (asyncpg/psycopg)"| PG
    API -->|"Dispatch / Rate limit / Revocation"| RD
    WK -->|"Consume tasks (at-least-once)"| RD
    WK -->|"Fenced commits, Tool Gateway, Audit"| PG
```

### 3.2 End-to-End Request Lifecycle (Verified Single-Trace Journey)

```mermaid
sequenceDiagram
    autonumber
    actor U as User (Chromium)
    participant FE as Frontend (React/Nginx)
    participant API as FastAPI API
    participant LLM as Ollama (qwen3:8b)
    participant DB as PostgreSQL 16
    participant MQ as Redis Broker
    participant W as Celery Worker
    participant GW as ZeroTrustToolGateway

    U->>FE: Sign in (Argon2id / in-memory JWT)
    FE->>API: POST /api/v1/workflows/plan (NL objective)
    API->>LLM: Structured JSON plan request
    LLM-->>API: Candidate DAG JSON
    API->>API: Strict Pydantic + DAG Validator + Role Check
    API->>DB: Record AuditRecord (no tool effects)
    API-->>FE: Validated plan (request_id, model, dag_hash)

    U->>FE: Click "Save Plan as Workflow"
    FE->>API: POST /api/v1/workflows
    API->>DB: Persist immutable WorkflowVersion
    API-->>FE: workflow_id + version_id

    U->>FE: Click "Start Saved Version"
    FE->>API: POST /api/v1/executions (exact version_id + root_input)
    API->>DB: Commit Execution + Tasks + Attempt + Outbox
    API->>MQ: execute_attempt_task.delay(...) (eager=false)
    API-->>FE: 201 (execution_id, attempt_id, celery_task_id)

    MQ-->>W: Deliver task (acks_late=true)
    W->>DB: Acquire lease & mint monotonic fencing_token
    W->>GW: Execute tool (RBAC, schema, side-effect, SSRF)
    GW->>DB: Persist ToolExecutionRecord + AuditRecord
    W->>DB: Save SHA-256 checkpoint + commit + dispatch downstream
    W->>DB: Append execution.committed event

    FE->>API: GET /api/v1/executions/{id}/stream (Bearer header + Last-Event-ID)
    API->>DB: Read ordered execution_events
    API-->>FE: SSE events (deduplicated by seq)
    FE-->>U: Render committed JSON output (persists across reload)
```

### 3.3 Speculative Early-Commit & Recovery Decision Flow

```mermaid
flowchart TD
    A["Admit eligible read-only / simulated branches (INV-02)"] --> B["Launch branches in isolated spec/<branch_id> workspaces"]
    B --> C["Wait via asyncio.wait (FIRST_COMPLETED) or ranked_best"]
    C --> D{"Valid output?"}
    D -->|"No"| E{"Alternatives remaining?"}
    E -->|"Yes"| C
    E -->|"No"| F["Fallback to parallel or bounded replan"]
    D -->|"Yes"| G{"CommitCoordinator: OCC + fence + cancel + approval check"}
    G -->|"Conflict / stale / cancelled"| E
    G -->|"Winner committed atomically"| H["Mark sibling branches pruned/cancelled & drain local tasks"]
    H --> I["Settle budget, write checkpoint, outbox & audit log"]
    I --> J{"Partial failure later?"}
    J -->|"Reversible"| K["SagaCompensationEngine (reverse commit_seq)"]
    J -->|"Ambiguous / external"| L["Mark UNCERTAIN -> Human /reconcile"]
```

---

## 4. How It Works — Core Subsystems

| Module (`backend/src/agent_engine/`) | Responsibility & Key Guarantees |
|---|---|
| `domain/states.py`, `domain/dag.py`, `domain/schemas.py` | Formal 11-state execution machine (`pending`, `ready`, `running`, `speculative`, `validated`, `committed`, `failed`, `compensating`, `compensated`, `uncertain`, `cancelled`). Hard invariants: `INV-02` blocks mutating/external side effects inside speculative branches; `INV-08` enforces bound human approvals for irreversible actions. Bounded deterministic DAG validator enforces `max_nodes`, `max_edges`, `max_depth`, cycle detection, topological ordering, and execution waves. |
| `llm/provider.py`, `llm/ollama.py`, `llm/openai_compat.py`, `llm/gpu_admission.py` | Provider-independent LLM abstraction with timeouts, retries, circuit breaker, token/cost accounting, and local GPU VRAM admission control (`LLM_MAX_CONCURRENT_LOCAL=1`). External paid providers are disabled by default with no silent fallback. |
| `planner/planner.py`, `planner/roles.py` | `StructuredDagPlanner` wraps untrusted objectives in `<untrusted_data>` framing, calls the configured provider, validates JSON strictly against `WorkflowDagSpec`, detects replanning loops via canonical `dag_hash`, preserves already-committed nodes on replan, and tracks `PlanRevision` provenance. |
| `commit/speculation.py` | `SpeculationPolicyEngine` implementing all 5 policies and the ADR-0009 adaptive utility score balancing calibrated success probability (Beta(2,2) shrinkage over observed history), conflict probability, critical-path multiplier, latency savings, validation/queue overhead, budget-scaled cost, and wasted compute. |
| `commit/speculative_state.py`, `commit/occ.py`, `commit/coordinator.py` | Isolated per-branch `spec/<branch_id>` workspaces, read-set/write-set version tracking, advisory-locked absent-key phantom protection, hierarchical deadlock-free locking (`TaskExecution -> TaskAttempt`), authoritative `cancel_requested` check, atomic settlement, and at-most-one committed winner per speculation group. |
| `scheduler/runtime.py`, `scheduler/speculative_runtime.py` | Durable sequential/parallel DAG runtime and `SpeculativeExecutionRuntime` supporting both `ranked_best` (default) and opt-in safe `FIRST_COMPLETED` (`early_commit=True`) with deterministic simultaneous-completion tie-breaking, single deadline, `cancel_event`, task draining, and separated `time_to_commit_ms` / `cleanup_ms`. |
| `workers/celery_app.py`, `workers/tasks.py` | Hardened Celery worker (`task_serializer="json"`, `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, `task_always_eager=False`). Acquires expiring leases, mints strictly monotonic `fencing_token`s, rejects duplicate/stale redeliveries, invokes `ZeroTrustToolGateway`, saves SHA-256 checkpoints, dispatches newly-ready downstream nodes, and commits terminal `execution.committed` events. |
| `tools/registry.py`, `tools/gateway.py`, `tools/builtin_tools.py`, `tools/mcp_adapter.py` | Deny-by-default tool registry with shadowing prevention, metadata SHA-256 fingerprint pinning, and revocation. Central `ZeroTrustToolGateway` enforces recursion caps, RBAC, input/output byte caps, strict Pydantic validation, side-effect checks, idempotency, timeouts, secret redaction, prompt-injection detection, and atomic approval consumption. |
| `security/approval.py`, `security/ssrf.py`, `security/prompt_guard.py`, `security/rate_limit.py` | HMAC-SHA256 single-use approval binding (separation of duties, expiry, revocation, canonical args hash); SSRF/DNS-rebinding IP blocklist (loopback, RFC1918, link-local, cloud metadata); prompt-injection framing & control-char scrubbing; distributed Redis-backed per-IP/per-account rate limiting with trusted-proxy CIDR checks. |
| `commit/checkpoints.py`, `commit/outbox.py`, `commit/compensation.py`, `commit/compensation_registry.py` | SHA-256 integrity-verified checkpoints (corrupt checkpoints fall back safely), `SKIP LOCKED` transactional outbox relay, reverse `commit_seq` saga compensation engine with RBAC-scoped handler registry, and explicit `UNCERTAIN` → `/reconcile` workflow. |
| `auth/security.py`, `auth/service.py`, `auth/permissions.py`, `auth/dependencies.py` | Argon2id password hashing, short-lived JWT access tokens + rotating refresh tokens with reuse detection and revocation, strict deny-by-default RBAC (`viewer`, `operator`, `approver`, `auditor`, `admin`), and mandatory `tenant_id` scoping on every query. |
| `state/models.py`, `state/repositories.py`, `backend/alembic/` | 28-table PostgreSQL schema with foreign keys, unique/check constraints, UTC timestamps, optimistic concurrency versions, append-only `execution_events` and `audit_records`, and parameterized SQLAlchemy async repositories. |
| `core/config.py`, `core/logging.py`, `observability/metrics.py`, `main.py` | Fail-closed Pydantic Settings (`prod` rejects weak/reused secrets, wildcard CORS, `debug=True`, test providers), pure-ASGI `ZeroTrustRequestGuardMiddleware` (streaming byte-counted body limits, CRLF-safe correlation IDs, strict security headers incl. `CORP: same-origin`), recursive secret-redacting JSON logs, and Prometheus `/metrics`. |

---

## 5. Execution Modes & Empirical Results

All five policies share equivalent tool implementations, validation rules, persistence semantics, and security gates:

1. **`sequential`** — Executes ready nodes in deterministic topological order (baseline).
2. **`parallel`** — Runs independent ready nodes concurrently without speculation (primary comparator).
3. **`speculative_fixed`** — Always admits up to the configured branch cap for eligible read-only/simulated alternatives.
4. **`speculative_confidence`** — Admits branches whose raw confidence meets `min_confidence`.
5. **`speculative_adaptive`** — Combines branch signature deduplication, adaptive width, history-calibrated success/conflict probabilities, and the ADR-0009 utility objective; automatically skips speculation when expected utility is non-positive.

### Live 300-Trial Ollama `qwen3:8b` Benchmark (`benchmarks/raw/prompt11_live_300_*`)

Every single trial performs **real local `qwen3:8b` planning** on RTX 5070 Ti followed by real PostgreSQL durable execution (`5` policies × `2` workloads × `30` trials = **`300` measured trials**, `1` warm-up excluded, cyclic counterbalancing, unmodified production thresholds):

| Workload | Policy | Trials | Complete% | Correct% | Spec% | Wasted Cost | Plan Mean (ms) | Exec Mean (ms) | E2E Mean (ms) | E2E Med (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `short_control` | `sequential` | 30 | 100% | 100% | 0% | 0.0 | 691.29 | 73.43 | 818.27 | 812.56 |
| `short_control` | `parallel` | 30 | 100% | 100% | 0% | 0.0 | 693.19 | 72.93 | 820.32 | 808.59 |
| `short_control` | `speculative_fixed` | 30 | 100% | 100% | 100% | 6.0 | 699.29 | 127.27 | 887.14 | 881.46 |
| `short_control` | `speculative_confidence` | 30 | 100% | 100% | 100% | 6.0 | 689.92 | 136.71 | 880.09 | 876.53 |
| `short_control` | **`speculative_adaptive`** | 30 | 100% | 100% | **0%** | **0.0** | 691.89 | **69.85** | **812.58** | **804.19** |
| `competing_alt_strategies` | `sequential` | 30 | 100% | 100% | 0% | 3.2 | 718.53 | 252.04 | 1019.05 | 1025.74 |
| `competing_alt_strategies` | `parallel` | 30 | 100% | 100% | 0% | 3.2 | 717.46 | 252.23 | 1025.76 | 1016.51 |
| `competing_alt_strategies` | `speculative_fixed` | 30 | 100% | 100% | 100% | 6.0 | 720.04 | 173.85 | 946.19 | 925.84 |
| `competing_alt_strategies` | `speculative_confidence` | 30 | 100% | 100% | 100% | 6.0 | 715.36 | 176.40 | 938.73 | 938.59 |
| `competing_alt_strategies` | **`speculative_adaptive`** | 30 | 100% | 100% | **100%** | 6.0 | 710.42 | **177.34** | **939.71** | **928.67** |

- **Paired `parallel - speculative_adaptive` (`competing_alt_strategies`, `n=30` pairs):** **`+74.88 ± 22.73 ms` exec** (`median +78.33 ms`, `p95 +148.21 ms`) · **`+86.05 ± 29.51 ms` full E2E** (`median +85.44 ms`, `p95 +215.48 ms`).
- **Paired `short_control`:** Statistically neutral vs `parallel` (`+3.09 ± 11.19 ms` exec), while **auto-skipping speculation with `0.0` wasted cost** (vs `6.0` for `speculative_fixed` and `speculative_confidence`).
- **Separate fixed-plan Prompt 9 ON/OFF benchmark (`630` trials):** Safe `FIRST_COMPLETED` early commitment saved **`~100 ms`** (`287.59 → 187.94 ms`), yielding **`+120.63 ± 18.35 ms`** (`1.64×` mean / `1.76×` median speedup) vs `parallel` with `0.05 ms` cleanup drain. See [BENCHMARKS.md](BENCHMARKS.md) for all datasets including modeled ablations (strictly separated).

---

## 6. Security Architecture & Scan Results

- **Zero-Trust Controls:** Argon2id, short-lived JWT + rotating refresh tokens, deny-by-default RBAC, strict `tenant_id` scoping on every SQL query/stream, pure-ASGI streaming body cap (`413`), strict query `pattern=` validation (`%00` → `422`), `Cross-Origin-Resource-Policy: same-origin`, CSP, `X-Frame-Options: DENY`, `nosniff`, `Permissions-Policy`, HSTS in `prod`, recursive secret redaction, formula-safe CSV exports, and **in-memory-only frontend tokens** (`localStorage.length === 0`).
- **Container Hardening:**
  - `api` & `worker` (`backend/Dockerfile`): `python:3.12-alpine`, `uid=10001`, read-only rootfs, `cap_drop: [ALL]`, `pip`/`setuptools`/`wheel` removed, `apk upgrade --no-cache`.
  - `postgres` (`infra/postgres/Dockerfile`): `agent-engine-postgres:16-hardened`, Go `gosu` replaced with native C `su-exec`, flattened `FROM scratch`, `internal: true` network only.
  - `redis` (`infra/redis/Dockerfile`): `agent-engine-redis:8-hardened` (digest-pinned Redis 8 Alpine), read-only rootfs, `cap_drop: [ALL]`, password-protected, `internal: true` network only.
  - `frontend` (`frontend/Dockerfile`): digest-pinned `cgr.dev/chainguard/nginx`, `uid=65532`, read-only rootfs, `cap_drop: [ALL]`, strict CSP, no SSE buffering.
- **Independent Scan Evidence:**
  - **Trivy `v0.77`:** **`0` vulnerabilities** across all 4 distinct images (`reports/trivy_{api_p11,frontend_p11,postgres_patched,redis}.json`).
  - **Docker Scout:** **`0C / 0H / 0M / 0L`** on all 5 deployment services (SBOMs in `docs/sbom/*.spdx.json`).
  - **npm audit:** **`0` vulnerabilities** (`reports/npm_audit_prompt11.json`, upgraded `vitest@5.1.2`, `@vitest/coverage-v8@5.1.2`, `jsdom@31.3.0`).
  - **Active Authenticated OWASP ZAP DAST (`reports/zap_active_auth_summary.json`):** `133` URLs (`56` OpenAPI routes, ephemeral synthetic JWT) — **`PASS: 118` · `FAIL-NEW: 0` · `3 WARN` fixed live** (`%00` → `422`, `CORP: same-origin`).
  - **Static / SAST:** `ruff`, strict `mypy`, `bandit`, `semgrep` (`p/python`, `p/security-audit`, `p/owasp-top-ten`), and hash-pinned Python lockfiles (`requirements/*.hashed.lock.txt`).

---

## 7. API & Frontend Control Plane Overview

### Core Backend Routes (FastAPI `/api/v1/*`)
- **Health & Observability:** `GET /health/live`, `GET /health/ready` (bounded live PG/Redis/Ollama checks), `GET /metrics` (Prometheus text format).
- **Auth & RBAC:** `POST /api/v1/auth/register`, `login`, `refresh`, `logout`, `GET /api/v1/auth/me`.
- **Workflows & Planning:** `POST /api/v1/workflows/plan` (live Ollama `qwen3:8b`), `POST /api/v1/workflows`, `GET /api/v1/workflows`, `GET /api/v1/workflows/{id}`, `POST /api/v1/workflows/{id}/versions`, `POST /api/v1/workflows/validate`.
- **Executions, Speculation & Recovery:** `POST /api/v1/executions` (`Idempotency-Key` payload-bound, dispatches to Celery), `GET /api/v1/executions`, `GET /api/v1/executions/{id}`, `GET /api/v1/executions/{id}/events`, `GET /api/v1/executions/{id}/stream` (header-only Bearer SSE + `Last-Event-ID`), `POST /api/v1/executions/{id}/cancel`, `POST /api/v1/executions/{id}/tasks/{node_id}/retry`, `POST /api/v1/executions/emergency-stop`, `GET /{id}/branches`, `GET /{id}/compensations`, `POST /{id}/compensate`, `POST /{id}/tasks/{node_id}/reconcile`, `GET /{id}/checkpoints`.
- **Approvals & Dashboard:** `POST/GET /api/v1/approvals`, `POST /api/v1/approvals/{id}/decision`, `POST /api/v1/approvals/{id}/revoke`, `GET /api/v1/overview`, `GET /api/v1/recovery/summary`, `GET /api/v1/tools`, `GET /api/v1/models`, `GET /api/v1/workers`, `GET /api/v1/benchmarks`, `GET /api/v1/audit`, `GET /api/v1/settings/runtime`.

### Frontend Dashboard (`frontend/`, React 18 + TypeScript + Vite + Tailwind + React Flow + Recharts)
12 operational routes: **Login**, **Overview**, **Workflows** (all 5 execution policies + interactive React Flow **DAG Editor** with cycle detection, undo/redo, backend validation, immutable save, safe JSON import/export), **AI Planner** (fixture selector, live `qwen3:8b` plan generation, save exact version, start execution), **Executions** (header-only SSE live stream, `?selected=` reload persistence, task output JSON, cancel & emergency stop), **Speculation Inspector**, **Approval Centre**, **Recovery & Compensation**, **Tool Registry & Models**, **Benchmarks & Research** (real JSONL charts + formula-safe CSV export), **Observability**, **Audit Logs** (RBAC-gated), and **Settings & Administration** (RBAC-gated).

---

## 8. Repository Structure

```text
.
├── backend/
│   ├── alembic/                  # Database migrations (28-table PostgreSQL schema)
│   ├── Dockerfile                # Hardened non-root Python 3.12-alpine runtime image
│   ├── Dockerfile.dev            # Development & QA container (ruff, mypy, bandit, semgrep, pytest)
│   └── src/agent_engine/
│       ├── api/                  # FastAPI health & versioned /api/v1/* routers
│       ├── auth/                 # Argon2id, JWT rotation/revocation, RBAC, tenant dependencies
│       ├── budgets/              # Atomic SELECT FOR UPDATE budget reservation & settlement
│       ├── commit/               # OCC, speculative workspaces, policy engine, coordinator, outbox, saga
│       ├── core/                 # Fail-closed Settings, error envelopes, secret-redacting JSON logs
│       ├── demos/                # Phase 3 & 4 demonstration scenarios
│       ├── domain/               # Formal state machine, DAG validator, strict Pydantic schemas
│       ├── llm/                  # Provider interface, Ollama, OpenAI-compat, GPU admission control
│       ├── memory/               # Tenant/execution-isolated redacted execution memory
│       ├── observability/        # Prometheus metrics registry
│       ├── planner/              # Structured NL-to-DAG planner & bounded replanner
│       ├── scheduler/            # Durable DAG runtime & FIRST_COMPLETED speculative runtime
│       ├── security/             # HMAC approvals, SSRF guard, prompt guard, rate limiter
│       ├── state/                # SQLAlchemy async models & tenant-scoped repositories
│       ├── tools/                # Zero-trust registry, gateway, built-in tools, MCP adapter
│       └── workers/              # Hardened Celery app & lease-fenced tool-executing worker tasks
├── frontend/                     # React 18 + TS control plane, Chainguard Nginx, Vitest & Playwright
├── infra/                        # Hardened PostgreSQL 16 (scratch + su-exec) & Redis 8 Dockerfiles
├── benchmarks/                   # Phase 2–11 reproducible benchmark harnesses & raw JSONL data
├── scripts/                      # Fault drills, demos, deep restore, soak test, coverage analyzer
├── tests/                        # Unit, API, property-based (Hypothesis), integration & regression suites
├── docs/                         # ADRs (0001–0009), SBOMs, Phase 4–11 specs, evidence index, Phase 7 drafts
├── reports/                      # Coverage JSON, Trivy, ZAP, npm audit, axe, Playwright, screenshots
├── requirements/                 # Runtime & dev SHA-256 hash-pinned lockfiles
├── docker-compose.yml            # 5-service hardened local-first topology
├── AGENTS.md                     # Persistent engineering rules for AI coding sessions
└── pyproject.toml                # Ruff, mypy strict, pytest, and greenlet-aware coverage config
```

---

## 9. Quick Start & Local Verification Commands

### 9.1 Start the 5-Service Stack

```powershell
# 1. Copy template and fill strong random secrets (never commit .env)
Copy-Item .env.example .env

# 2. Build and start postgres, redis, api, worker, and frontend
docker compose up -d --build

# 3. Apply database migrations
docker compose exec api alembic upgrade head

# 4. Verify live readiness (expect postgres: ok, redis: ok, ollama: ok)
curl.exe -s http://127.0.0.1:8080/health/ready
```

Open **http://127.0.0.1:8080** in your browser. Local Ollama (`qwen3:8b`) should be running on the host (`http://127.0.0.1:11434`).

### 9.2 Run Backend Tests, Coverage & QA (Inside Docker Python 3.12)

Do **not** modify Windows system Python `3.10.0`. Run Python QA inside `agent-engine-dev:local` connected to the Compose `internal` network:

```powershell
docker run --rm --env-file .env `
  --network agentic_ai_execution_engine_with_speculative_planning_and_transactional_recovery_internal `
  -v "${PWD}:/workspace" -w /workspace -e PYTHONPATH=/workspace/backend/src `
  agent-engine-dev:local sh -c '
    export TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}"
    export DATABASE_URL="${TEST_DATABASE_URL}"
    export REDIS_URL="redis://:${REDIS_PASSWORD}@redis:6379/0"
    python -m pytest --cov=agent_engine --cov-branch --cov-report=json:reports/coverage.json --cov-report=html:reports/htmlcov --cov-fail-under=85
    python scripts/analyze_coverage.py
  '
```

### 9.3 Run Frontend Checks, Vitest v5 & Playwright E2E

```powershell
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run test -- --coverage
npm.cmd --prefix frontend run build

# Live browser E2E (against running 5-service stack with synthetic E2E_EMAIL / E2E_PASSWORD env vars)
npx.cmd --prefix frontend playwright test -c frontend/playwright.config.ts e2e/app.spec.ts e2e/live-workflow.spec.ts
```

### 9.4 Evidence Archives & Reproducible Reports
- Prompt 11 external sanitized archive: `E:\phase6_prompt11_evidence.zip` (`36` files, `489,038` bytes, SHA-256 `6a95735732ab8ebbc3ab5a708d1ac369e5ea82d2ced7fbc8c511653718f905a8`).
- Prompt 10 local archive (preserved, gitignored): `reports/phase6_evidence_bundle.zip` (`43` files, `734,940` bytes, SHA-256 `5bcb2eb9293c21c9be20da07b6339da739bccda022d131bc6968bf73514beaf2`).

---

## 10. Hardware Baseline & Runtime Decisions

- **Host:** Intel Core i7-12700K · NVIDIA RTX 5070 Ti (16 GB VRAM) · 32 GB DDR5 6000 MHz · Windows + WSL2/Docker `29.10.2`.
- **Primary Python Runtime:** Docker Python `3.12.16` (`ADR-0001`). Windows system Python `3.10.0` is untouched.
- **Database & Broker:** Hardened PostgreSQL `16` + Redis `8` (`ADR-0008`). Persistent volume `postgres_data` preserved.
- **Local LLM:** Ollama `0.24.0` with `qwen3:8b` default (`LLM_MAX_CONCURRENT_LOCAL=1`, ~10.68 GiB VRAM). No paid external APIs are required.

---

## 11. Honest Limitations & Remaining Release Items

- **Branch Coverage Bar:** Overall statement coverage exceeds `85%` on both backend (`93.20%`) and frontend (`91.11%`). Overall branch coverage is `81.43%` (backend) and `82.27%` (frontend), with `19` backend critical modules still below the strict `95%` critical-module branch bar.
- **`/metrics` Endpoint Exposure:** Unauthenticated on loopback `127.0.0.1:8080/metrics` for local Prometheus scraping; restrict to an internal monitoring network or bearer auth before any internet-facing deployment.
- **Workload Regime Trade-Offs:** Speculation wins latency on workflows with slow/flaky competing alternatives (`+86.05 ± 29.51 ms` E2E in live 300-trial runs). On instant tasks without slow alternatives, speculative coordination adds overhead—which `speculative_adaptive` avoids by auto-skipping (`0.0` waste).
- **External Side Effects:** Saga compensation provides best-effort semantic reversal for registered reversible handlers—**not** universal rollback or exactly-once external execution. Irreversible actions require single-use HMAC-bound human approval and are blocked from speculation.
- **Cold LLM Load:** Ollama `qwen3:8b` unloads after ~5 min idle TTL; cold VRAM reload exceeds `60s` (`LLMTimeoutError` fails closed). Pre-warm with `keep_alive` before latency-sensitive runs.
- **Pending Before `v1.0.0` Tag:** Remote GitHub Actions CI (deferred until remote publication is authorized), restricting `/metrics` for non-local use, and final advisor sign-off.

---

## 12. Original Project Checklist (Preserved)

<details>
<summary>Expand original initialization requirements & checklist</summary>

- **Architecture & Foundations:** Formal state machine, deterministic bounded DAG validator, versioned schemas, deterministic test fixtures, ADRs (`0001..0009`), hash-pinned lockfiles, Docker-first Python `3.12`.
- **Core Execution Engine:** NL-to-DAG planning, topological/parallel scheduling, 5 execution policies (`sequential`, `parallel`, `speculative_fixed`, `speculative_confidence`, `speculative_adaptive`), isolated speculative namespaces, `FIRST_COMPLETED` early commitment, OCC + advisory locking, checkpoints, transactional outbox, saga compensation, reconciliation, lease/fencing workers, budgets, cancellation, emergency stop.
- **GenAI & Agentic AI:** Provider-independent LLM adapters, local Ollama `qwen3:8b`, bounded replanning with loop detection & provenance, execution memory, prompt-injection framing, MCP adapter with poisoning/shadowing defenses, HMAC-bound human approvals.
- **Full-Stack Control Plane:** 12-route React/TS dashboard, interactive React Flow DAG editor, header-only authenticated SSE (`Last-Event-ID` replay), approval/recovery/audit/benchmark/observability views, `0` axe violations on login & overview.
- **Security, Testing & Research:** Non-root read-only containers, `0` Trivy / `0C/0H` Scout / `0` npm audit vulns, active authenticated ZAP DAST (`PASS: 118`, `FAIL-NEW: 0`), `120/120` backend tests, `23/23` Vitest v5 tests, `3/3` Playwright E2E tests, `40/40` soak test, `7/7` fault drills, `7/7` demos, live `300/300` Ollama benchmark, and Phase 7 drafts under `docs/phase7/`.
- **Explicit Release Boundary:** Remote CI publication, non-local `/metrics` restriction, remaining critical-module `95%` branch polish, and `v1.0.0` tagging remain intentionally open pending final review.

</details>
