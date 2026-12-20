# Architecture Specification

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Version:** 0.3.0 (Phase 3 Implemented)  
**Status:** Phases 0–3 Implemented & Verified — Speculative Execution (Phase 4) Pending Review

---

## 1. System Overview

This system is a **secure, observable, fault-tolerant execution runtime** for dependency-aware AI agent workflows. Rather than delegating core orchestration to an external agent framework, the engine implements its own:

1. Typed DAG planner and static validator.
2. Dependency-aware, resource-aware parallel scheduler with bounded concurrency and backpressure.
3. Speculative branch executor with isolated state namespaces and strict side-effect gating.
4. Versioned-state conflict detector using Optimistic Concurrency Control (OCC).
5. Transactional commit coordinator with worker leases, fencing tokens, transactional outbox, and saga-style compensation.
6. Append-only execution event log, durable checkpoints, replay/resume, and uncertainty reconciliation.
7. Zero-trust Tool Gateway with independent policy enforcement, argument validation, and bound human approvals.

### 1.1 Supported Workloads vs. Explicit Exclusions

**Supported workloads (v1 target):**
- Read-only multi-source investigation and synthesis with speculative alternative strategies.
- Deterministic or LLM-assisted data transformation pipelines with checkpoint recovery.
- Simulated or idempotent/compensatable multi-service workflows with approval gates.
- Policy-gated tool orchestration where untrusted inputs must not escalate privileges.

**Explicit exclusions (not claimed in v1):**
- Universal exactly-once execution across arbitrary external APIs lacking idempotency keys.
- Universal rollback of irreversible external side effects (e.g., sent emails, bank wires, external deletions).
- Unrestricted arbitrary code execution on the host or inside privileged containers.
- Multi-region active-active distributed consensus (Raft/Paxos) — v1 targets a single-node authoritative PostgreSQL deployment with multiple isolated distributed worker processes.
- Autonomous production deployment without human approval for irreversible/high-impact actions.

### 1.2 Hardware Target & Local-First Optimization

Verified target environment (see [PROGRESS.md](PROGRESS.md) for sandbox inspection notes):
- **CPU:** Intel Core i7-12700K (12 physical cores / 20 logical threads) — ideal for parallel async I/O, CPU-bound validation, PostgreSQL + Redis + workers, and isolated test runners.
- **GPU:** NVIDIA GeForce RTX 5070 Ti (16,303 MiB VRAM, CUDA UMD 13.5, PyTorch 2.11+cu128) — sufficient for quantized 7B–14B local LLM inference via Ollama (single concurrent heavy model or bounded slot semaphore to prevent VRAM thrashing).
- **RAM:** ~32 GiB DDR5 (34.06 GB reported) — configure bounded container memory limits (PostgreSQL, Redis, API, workers, dashboard) so local GPU inference has headroom.
- **Storage:** ~1 TB free on `E:` for PostgreSQL WAL, checkpoints, event logs, benchmark artifacts, and model weights.

**Resource-aware scheduling implication:** The scheduler treats **LLM VRAM/inference slots**, **external API rate buckets**, **CPU/IO worker pools**, and **token/cost budgets** as separate bounded resource classes rather than spawning unbounded speculative branches.

---

## 2. Functional and Non-Functional Requirements

### 2.1 Functional Requirements
| ID | Requirement | Target Phase |
|---|---|---|
| FR-01 | Convert natural-language tasks into typed, versioned DAGs via provider-independent LLM adapters. | Phase 3 |
| FR-02 | Validate DAG schema, cycles, missing dependencies, tool permissions, and budgets before execution. | Phase 0 (structural) / Phase 2–3 |
| FR-03 | Execute independent nodes in parallel with priorities, bounded concurrency, and backpressure. | Phase 2 |
| FR-04 | Execute sequential and non-speculative parallel baselines on identical workloads. | Phase 2 |
| FR-05 | Speculatively execute eligible alternative branches in isolated state namespaces with confidence/cost budgets. | Phase 4 |
| FR-06 | Block irreversible external side effects on speculative branches until validated, authorized, and committed. | Phase 4 |
| FR-07 | Detect read/write state conflicts via versioned keys and OCC prior to commit. | Phase 4 |
| FR-08 | Persist durable checkpoints, append-only events, idempotency keys, leases, and fencing tokens in PostgreSQL. | Phase 2 / 4 |
| FR-09 | Recover from worker crashes, duplicate delivery, lost ACKs, DB interruptions, and coordinator restarts. | Phase 4 |
| FR-10 | Compensate supported reversible effects in reverse commit order; route ambiguous outcomes to `uncertain` reconciliation or human review. | Phase 4 |
| FR-11 | Enforce bound human approval gates for sensitive/irreversible operations. | Phase 3 / 4 |
| FR-12 | Expose authenticated REST + WebSocket/SSE APIs and interactive React/TS DAG dashboard. | Phase 2 / 5 |
| FR-13 | Export correlated structured logs, OpenTelemetry traces, Prometheus-compatible metrics, and redacted audit events. | Phase 5 |
| FR-14 | Provide deterministic mock LLM/tools for reproducible tests and CI. | Phase 1 / 2 |

### 2.2 Non-Functional Requirements
- **Correctness & Consistency:** PostgreSQL is the sole authoritative state store (`SERIALIZABLE` or `READ COMMITTED` + explicit `SELECT ... FOR UPDATE` + monotonic `version`/`fencing_token`). Redis loss must never silently corrupt committed execution state.
- **Security:** Zero-trust boundaries; RBAC + object-level authorization + tenant isolation on API, workers, tools, and real-time streams; fail-closed policy decisions.
- **Observability:** Every request, workflow run, task attempt, tool call, and LLM invocation carries `correlation_id`, `tenant_id`, `execution_id`, `node_id`, and `attempt_id`.
- **Reliability:** Bounded retries with jittered exponential backoff, per-task timeouts, DLQ for poisoned messages, graceful shutdown on `SIGTERM`.
- **Testability:** Target >= 85% overall backend coverage and >= 95% on scheduler, authorization, and commit modules.
- **Performance (provisional engineering targets, to be measured in Phase 6):** Control-plane scheduling overhead < 50 ms p95 per wave (excluding LLM/tool latency); API validation endpoints < 25 ms p95.

---

## 3. Component Architecture and Trust Boundaries

```mermaid
flowchart TB
    subgraph ClientZone["Untrusted Client Zone"]
        UI["React + TypeScript Dashboard"]
        APIClient["CLI / Benchmark Harness"]
    end

    subgraph EdgeZone["API & Auth Boundary"]
        API["FastAPI Service (/api/v1)"]
        Auth["AuthN / RBAC / Tenant Guard"]
        RT["WebSocket / SSE Broadcaster"]
    end

    subgraph ControlPlane["Trusted Control Plane"]
        Planner["DAG Planner & Validator"]
        Scheduler["Resource-Aware Scheduler"]
        SpecMgr["Speculation Policy Engine"]
        CommitCoord["Commit & Recovery Coordinator"]
        ApprovalSvc["Approval Binding Service"]
        BudgetMgr["Budget & Quota Enforcer"]
    end

    subgraph DataZone["Authoritative Data & Coordination"]
        PG[("PostgreSQL 16 (Authoritative State, Events, Outbox)")]
        Redis[("Redis 7 (Cache, Queues, Pub/Sub - Non-Authoritative)")]
    end

    subgraph WorkerZone["Isolated Worker Zone"]
        Worker["Distributed Task Workers (Leased + Fenced)"]
        Gateway["Zero-Trust Tool Gateway"]
        LLMAdapter["Provider-Independent LLM Adapter"]
    end

    subgraph ExternalZone["Untrusted External / Model Zone"]
        Ollama["Local Ollama (RTX 5070 Ti)"]
        CloudLLM["Optional Cloud LLM APIs"]
        MCP["Allowlisted MCP Servers"]
        ExtTools["External APIs / Simulated Services"]
    end

    UI -->|"HTTPS / WSS"| API
    APIClient -->|"HTTPS"| API
    API --> Auth
    Auth --> Planner
    Auth --> Scheduler
    Auth --> ApprovalSvc
    Auth --> RT
    Planner --> BudgetMgr
    Planner --> LLMAdapter
    Scheduler --> SpecMgr
    Scheduler --> BudgetMgr
    Scheduler --> PG
    Scheduler --> Redis
    CommitCoord --> PG
    ApprovalSvc --> PG
    Redis --> Worker
    Worker --> PG
    Worker --> Gateway
    Worker --> LLMAdapter
    Gateway -->|"Policy + SSRF + Schema Check"| MCP
    Gateway -->|"Policy + SSRF + Schema Check"| ExtTools
    LLMAdapter --> Ollama
    LLMAdapter --> CloudLLM
    PG -.->|"Outbox Relay"| Redis
    Redis -.->|"Tenant-Scoped Events"| RT
```

- **Pure-ASGI Request Guard (`main.py`):** Sanitizes `X-Correlation-ID`, rejects malformed/negative `Content-Length`, stream-counts actual received body bytes to block chunked/headerless oversized payloads (`413`), and injects security headers (plus HSTS in `prod`) on all HTTP responses including errors.
- **Phase 2–4 Runtime Contracts (`domain/contracts.py`):** Runtime-checkable `Protocol` interfaces for `WorkflowRepository`, `ExecutionRepository`, `TaskAttemptRepository`, `CheckpointRepository`, `ExecutionEventRepository`, `SchedulerProtocol`, `WorkerProtocol`, `ToolRegistryProtocol`, `LLMProviderProtocol`, `TransactionCoordinatorProtocol`, `AuthorizationPolicyProtocol`, and `BudgetManagerProtocol`.

### 3.1 Strict Module Boundaries (Backend)

All backend code lives under `backend/src/agent_engine/`:

| Module | Responsibility | Forbidden Dependencies |
|---|---|---|
| `core/` | Config, structured logging, redaction, error envelope, correlation context. | No DB, no HTTP handlers, no LLM calls. |
| `domain/` | Pure state machine, versioned Pydantic schemas, DAG structural validator, invariants. | No I/O, no FastAPI, no SQLAlchemy, no Redis. |
| `auth/` | Password hashing (Argon2id), JWT/session verification, RBAC, tenant scoping, CSRF helpers. | No LLM calls, no direct tool execution. |
| `security/` | SSRF guard, input/output sanitization, prompt-injection framing, secret redaction, approval HMAC binding, policy engine. | Never delegates decisions to an LLM. |
| `llm/` | Abstract `LLMProvider` interface, capability checks, token/cost accounting, Ollama/cloud adapters. | Cannot call tools directly or mutate execution state. |
| `planner/` | Natural-language task -> typed DAG candidate -> validation -> bounded replanning. | Cannot execute side effects. |
| `scheduler/` | Topological wave builder, priority queue, concurrency/VRAM/budget admission, speculation policy, cancellation. | Does not invoke external tools directly. |
| `state/` | SQLAlchemy models, Alembic migrations, repositories (tenant-scoped), checkpoints, append-only event log, OCC version store. | No HTTP logic, no LLM calls. |
| `commit/` | Leases, heartbeats, fencing tokens, conflict detection, branch commit/abort, saga compensation, outbox relay, uncertainty reconciliation. | Single authoritative writer for committed state transitions. |
| `tools/` | Tool registry, side-effect classification, schema validator, Zero-Trust Tool Gateway, idempotency ledger, optional MCP client adapter. | No unvalidated shell/eval; fails closed. |
| `workers/` | Worker loop / Celery tasks, heartbeat emitter, lease renewal, isolated speculative scratchpad adapter, DLQ handling. | Must present valid `fencing_token` to commit. |
| `observability/` | OpenTelemetry instrumentation, Prometheus metrics, health/readiness probes. | Must redact secrets/PII before emission. |
| `api/` | FastAPI routers, dependency injection, rate limiting, security headers, WebSocket/SSE streams. | No business logic or raw SQL. |

---

## 4. Formal Execution State Machine & Invariants

### 4.1 Canonical States (11 States)

Every task/branch execution node occupies exactly one of the 11 canonical states specified in `README.md`:

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> ready: deps_satisfied & budget_ok
    pending --> cancelled: workflow_cancelled / ancestor_failed

    ready --> running: lease_acquired (standard)
    ready --> speculative: lease_acquired (speculative)
    ready --> cancelled: cancelled_before_start

    running --> validated: output_contract_passed
    running --> failed: error_or_timeout_exhausted
    running --> uncertain: ambiguous_external_outcome
    running --> cancelled: preempted_or_cancelled

    speculative --> validated: output_contract_passed
    speculative --> failed: error_or_timeout
    speculative --> cancelled: branch_lost_or_pruned

    validated --> committed: occ_clean & fence_valid & approved
    validated --> failed: occ_conflict_or_policy_reject
    validated --> compensating: workflow_rollback_triggered
    validated --> cancelled: superseded_by_winner

    committed --> compensating: saga_rollback_triggered

    failed --> compensating: partial_effects_exist
    failed --> ready: retry_allowed_or_replan

    compensating --> compensated: all_compensations_succeeded
    compensating --> uncertain: compensation_ambiguous_or_failed

    uncertain --> committed: reconciled_as_succeeded
    uncertain --> compensated: reconciled_as_rolled_back
    uncertain --> failed: reconciled_as_failed
    uncertain --> compensating: reconciled_needs_compensation

    committed --> [*]
    compensated --> [*]
    cancelled --> [*]
```

### 4.2 Terminal vs. Non-Terminal States

- **Terminal states:** `committed` (note: saga rollback can explicitly transition `committed -> compensating` *only* under an authorized workflow rollback transaction, modeled as a distinct transition with audit event), `compensated`, `cancelled`.
- **Non-terminal / intervention states:** `uncertain` (requires automated reconciliation worker or authorized human resolution), `failed` (may retry to `ready` if bounded retry/replan budget remains, or trigger `compensating`, or settle as final failure).

### 4.3 Formal Invariants

These invariants are enforced programmatically in `domain/states.py` (Phase 0) and backed by database constraints + OCC checks (Phases 2–4):

1. **INV-01 (Single Valid Transition):** Every state transition `(from_state, to_state)` must exist in `ALLOWED_TRANSITIONS`; invalid transitions raise `InvalidStateTransitionError` and emit an audit event.
2. **INV-02 (No Irreversible Side Effects During Speculation):** A task in `speculative` state may ONLY invoke tools classified as `READ_ONLY` or `SANDBOXED_SIMULATED`. Any attempt to invoke `REVERSIBLE_EXTERNAL` or `IRREVERSIBLE_EXTERNAL` fails closed at the Tool Gateway.
3. **INV-03 (Strict Commit Gate):** Transition to `committed` is only permitted from `validated` (or `uncertain` via authorized reconciliation), never directly from `pending`, `ready`, `running`, or `speculative`.
4. **INV-04 (Monotonic Fencing Token):** Every worker write or commit carries `(lease_id, fencing_token)`. The database atomically rejects writes where `incoming_fencing_token < stored_fencing_token` or lease is expired.
5. **INV-05 (At-Most-One Winning Branch):** Within a speculation group `spec_group_id`, at most one branch may transition to `committed`; all sibling branches are deterministically transitioned to `cancelled`.
6. **INV-06 (OCC Conflict Safety):** Committing a node checks that every key in `read_set` still matches its `read_version` in the authoritative versioned state store. On mismatch, the commit aborts (`validated -> failed` with `CONFLICT` reason) and is eligible for bounded re-execution/replanning.
7. **INV-07 (Append-Only Event Integrity):** Every state transition appends an immutable row to `execution_events` in the same PostgreSQL transaction as the state update (strict atomic dual-write within a single DB tx).
8. **INV-08 (Approval Immutability):** An `IRREVERSIBLE_EXTERNAL` tool call cannot commit unless a matching, unexpired, unused approval record exists whose SHA-256 digest matches the exact canonicalized `(tenant_id, execution_id, node_id, tool_name, canonical_args)`.

---

## 5. Speculative Execution & Transactional Recovery Semantics

### 5.1 Tool Side-Effect Classification

| Class | Speculative Allowed? | Approval Required? | Compensation Strategy | Examples |
|---|---|---|---|---|
| `READ_ONLY` | Yes | No (policy/RBAC still enforced) | None needed | Search, DB SELECT, read doc |
| `SANDBOXED_SIMULATED` | Yes (isolated branch keyspace) | No | Drop branch scratchpad | Mock tool, pure transform, draft |
| `LOCAL_DB_MUTATION` | Staged only (write-set buffer) | Policy-dependent | DB rollback / discard buffer | Workflow artifact update |
| `REVERSIBLE_EXTERNAL` | **No** (commit phase only) | Policy-dependent | Idempotency key + Saga compensator | Reserve inventory, create draft ticket |
| `IRREVERSIBLE_EXTERNAL` | **No** (commit phase only) | **Mandatory bound approval** | Cannot roll back; reconcile only | Send email, payment capture, delete |

### 5.2 Speculative Execution Sequence

```mermaid
sequenceDiagram
    participant Sched as Scheduler
    participant Pol as Speculation Policy
    participant WA as Worker A (Branch 1)
    participant WB as Worker B (Branch 2)
    participant GW as Tool Gateway
    participant Coord as Commit Coordinator
    participant PG as PostgreSQL

    Sched->>Pol: Evaluate eligible alternatives + remaining budget
    Pol-->>Sched: Launch B1 & B2 (cap=2, cost<=budget, READ_ONLY/SIM only)
    par Isolated Speculation
        Sched->>WA: Dispatch B1 (ns=spec/b1, fence=101, read_snapshot=v5)
        WA->>GW: Call READ_ONLY tool
        GW-->>WA: Result + provenance
        WA->>PG: Record checkpoint + staged write_set (state=validated)
    and
        Sched->>WB: Dispatch B2 (ns=spec/b2, fence=102, read_snapshot=v5)
        WB->>GW: Call READ_ONLY tool
        GW-->>WB: Result + provenance
        WB->>PG: Record checkpoint + staged write_set (state=validated)
    end
    Coord->>PG: BEGIN TX: verify fence, OCC read_set == v5, winner score
    Coord->>PG: Commit B1 (state=committed, merge write_set -> v6)
    Coord->>PG: Cancel B2 (state=cancelled, discard spec/b2)
    Coord->>PG: Append execution_events + outbox_events; COMMIT
    Coord-->>WB: Signal cooperative cancellation
```

### 5.3 Durability, Consistency, Availability & Recovery Guarantees

| Property | Guarantee | Mechanism | Explicit Limitation |
|---|---|---|---|
| **Durability** | Committed state & events survive process/Redis crash. | PostgreSQL WAL + synchronous commit + append-only `execution_events`. | Single-node disk failure requires backup restore (no multi-AZ replication in local v1). |
| **Consistency** | Single authoritative view of state transitions & OCC versions. | PostgreSQL ACID tx + `SELECT ... FOR UPDATE` + monotonic `fencing_token`. | External SaaS APIs lie outside PostgreSQL ACID scope. |
| **Duplicate Delivery** | Internal commits and ledgered tools are deduplicated. | Unique `idempotency_key` constraint + outbox relay. | Non-idempotent external endpoints can duplicate if timeout occurs after remote commit (routed to `uncertain`). |
| **Stale Worker Isolation** | Partitioned/slow workers cannot overwrite committed state. | Expiring leases + strictly increasing `fencing_token`. | In-flight external HTTP request already sent before lease expiry may still finish remotely (reconciliation required). |
| **Redis Loss** | State remains intact; scheduling pauses and rebuilds queues. | Periodic reconciliation scanner rebuilds Redis queues from PostgreSQL `ready`/`outbox`. | Brief availability interruption while Redis recovers. |
| **Crash Recovery** | Workflow resumes from last durable checkpoint. | Unexpired lease reclaimed after TTL; completed `committed` nodes are not re-run. | In-flight non-checkpointed LLM tokens are lost and re-executed. |

---

## 6. Data Flow & Privacy Boundaries

```mermaid
flowchart LR
    UserInput["User Task Prompt"] -->|"Sanitize + Size Cap"| API["FastAPI"]
    API -->|"Store Raw + Audit"| PG[("PostgreSQL")]
    PG -->|"Scoped Context (No Secrets, Tenant-Isolated)"| ContextBuilder["Context Builder"]
    ContextBuilder -->|"Delimit Untrusted Data"| LLM["LLM Adapter"]
    LLM -->|"Untrusted Candidate JSON"| SchemaVal["Strict Schema & Policy Validator"]
    SchemaVal -->|"Rejected"| Audit["Audit Log + Replan/Fail"]
    SchemaVal -->|"Approved DAG"| Sched["Scheduler"]
    ToolResp["External Tool / MCP Output"] -->|"Treat as Untrusted Data + Redact"| SchemaVal
```

---

## 7. Logical Database Schema (Authoritative PostgreSQL)

Phase 2 will implement these tables via SQLAlchemy 2.0 + Alembic migrations. Every tenant-owned table includes `tenant_id NOT NULL`, composite indexes leading with `tenant_id`, and strict foreign keys.

### 7.1 Entity-Relationship Diagram

```mermaid
erDiagram
    TENANTS ||--o{ USERS : owns
    TENANTS ||--o{ WORKFLOWS : scopes
    WORKFLOWS ||--o{ WORKFLOW_VERSIONS : versions
    WORKFLOW_VERSIONS ||--o{ EXECUTIONS : instantiates
    EXECUTIONS ||--o{ TASK_ATTEMPTS : runs
    EXECUTIONS ||--o{ SPECULATION_GROUPS : groups
    SPECULATION_GROUPS ||--o{ TASK_ATTEMPTS : contains
    EXECUTIONS ||--o{ EXECUTION_EVENTS : logs
    EXECUTIONS ||--o{ CHECKPOINTS : snapshots
    EXECUTIONS ||--o{ STATE_ENTRIES : mutates
    EXECUTIONS ||--o{ APPROVAL_REQUESTS : gates
    EXECUTIONS ||--o{ OUTBOX_EVENTS : emits
    TASK_ATTEMPTS ||--o{ TOOL_CALLS : invokes
    EXECUTIONS ||--o{ BUDGET_LEDGER : tracks
    TENANTS ||--o{ AUDIT_LOGS : records
```

### 7.2 Key Table Contracts
- `tenants(id UUID PK, name, status, quota_config JSONB, created_at)`
- `users(id UUID PK, tenant_id FK, email UNIQUE, password_hash, role, is_active, created_at)`
- `workflows(id UUID PK, tenant_id FK, name, description, created_by FK, created_at, deleted_at)`
- `workflow_versions(id UUID PK, tenant_id FK, workflow_id FK, version INT, dag_schema_version, dag_json JSONB, dag_hash CHAR(64), UNIQUE(workflow_id, version))`
- `executions(id UUID PK, tenant_id FK, workflow_version_id FK, mode, status, root_input JSONB, budget_limit JSONB, budget_used JSONB, started_at, finished_at, correlation_id, created_by FK)`
- `speculation_groups(id UUID PK, tenant_id FK, execution_id FK, logical_node_id, policy_json JSONB, winner_attempt_id NULL, status, created_at)`
- `task_attempts(id UUID PK, tenant_id FK, execution_id FK, node_id, attempt_no INT, spec_group_id FK NULL, branch_id NULL, state, is_speculative BOOL, worker_id, lease_expires_at, fencing_token BIGINT NOT NULL, idempotency_key UNIQUE, read_set JSONB, write_set JSONB, output JSONB, error_json JSONB, checkpoint_id FK NULL, started_at, finished_at)`
- `state_entries(execution_id FK, namespace, state_key, version BIGINT NOT NULL, value_json JSONB, updated_by_attempt_id FK, updated_at, PRIMARY KEY(execution_id, namespace, state_key))` — supports isolated `spec/<branch_id>` namespaces and `committed` main namespace with OCC version numbers.
- `checkpoints(id UUID PK, tenant_id FK, execution_id FK, node_id, attempt_id FK, state_snapshot_ref, checksum CHAR(64), created_at)`
- `execution_events(seq BIGSERIAL PK, tenant_id FK, execution_id FK, node_id, attempt_id, event_type, from_state, to_state, payload JSONB, correlation_id, created_at)` — append-only (UPDATE/DELETE revoked from app DB role).
- `tool_calls(id UUID PK, tenant_id FK, execution_id FK, attempt_id FK, tool_name, side_effect_class, args_hash CHAR(64), sanitized_args JSONB, idempotency_key UNIQUE, policy_decision, approval_id FK NULL, status, result_hash, latency_ms, created_at)`
- `approval_requests(id UUID PK, tenant_id FK, execution_id FK, node_id, tool_name, args_hash CHAR(64), canonical_args JSONB, requested_by, status, decided_by FK NULL, decision_reason, hmac_binding CHAR(64), expires_at, consumed_at, created_at)`
- `outbox_events(id UUID PK, tenant_id FK, aggregate_id, topic, payload JSONB, status, attempts INT, available_at, published_at, created_at)` — guarantees atomic DB commit + async dispatch.
- `budget_ledger(id BIGSERIAL PK, tenant_id FK, execution_id FK, attempt_id FK, resource_type, amount NUMERIC, model_name, prompt_version, created_at)`
- `audit_logs(id BIGSERIAL PK, tenant_id FK, actor_id, actor_role, action, resource_type, resource_id, decision, ip_hash, user_agent, correlation_id, details JSONB, created_at)` — immutable audit trail.

---

## 8. Versioned API Contract Design (`/api/v1`)

All endpoints use JSON, `schema_version`, strict Pydantic validation (`extra="forbid"`), bounded pagination (`limit <= 100`), correlation ID header (`X-Correlation-ID`), and RFC 7807-inspired error envelopes.

### Phase 0 (Implemented Now — Read-Only / Utility)
- `GET /health/live` — Liveness probe (process alive, no external dependency check).
- `GET /health/ready` — Readiness probe (reports configured runtime mode and Phase 0 dependency status honestly).
- `GET /api/v1/meta` — Runtime metadata, API version, schema version, and canonical state machine summary.
- `POST /api/v1/workflows/validate` — Stateless, size-bounded DAG schema & cycle validation endpoint (no DB writes, no tool execution).

### Planned Endpoints (Phases 2–5 — Require Authentication + RBAC + Tenant Scoping)
- `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `POST /api/v1/auth/refresh`, `GET /api/v1/auth/me`
- `POST /api/v1/workflows`, `GET /api/v1/workflows`, `GET /api/v1/workflows/{id}`, `POST /api/v1/workflows/{id}/versions`
- `POST /api/v1/executions` (with `Idempotency-Key` header), `GET /api/v1/executions`, `GET /api/v1/executions/{id}`
- `POST /api/v1/executions/{id}/cancel`, `POST /api/v1/executions/{id}/retry`, `POST /api/v1/executions/{id}/reconcile`
- `GET /api/v1/executions/{id}/events`, `GET /api/v1/executions/{id}/checkpoints`, `GET /api/v1/executions/{id}/dag`
- `GET /api/v1/approvals`, `POST /api/v1/approvals/{id}/decision` (bound to `args_hash` + expiry + identity)
- `GET /api/v1/audit` (admin/auditor RBAC)
- `GET /api/v1/metrics/summary`, `WS /api/v1/executions/{id}/stream` (authenticated, tenant-scoped)

---

## 9. Deployment Architecture

```mermaid
flowchart TB
    subgraph DockerNet["Private Docker Bridge Network (no external ingress to DB/Redis)"]
        ReverseProxy["Reverse Proxy / TLS (Production)"]
        API["api (non-root, cap_drop ALL, read-only rootfs)"]
        Worker["worker (non-root, cap_drop ALL, bounded CPU/RAM)"]
        PG[("postgres:16 (volume, private network, least-priv user)")]
        Redis[("redis:7 (requirepass, private network, ephemeral)")]
    end
    HostOllama["Host Ollama (RTX 5070 Ti CUDA, opt-in via explicit allowlist)"]
    User["Local Browser / Client"] -->|"HTTPS / localhost"| ReverseProxy
    ReverseProxy --> API
    API --> PG
    API --> Redis
    Worker --> PG
    Worker --> Redis
    Worker -.->|"Explicitly allowlisted endpoint"| HostOllama
```

---

## 10. Key Architecture Decision Records

See [`docs/adr/`](docs/adr/):
- [ADR-0001](docs/adr/0001-runtime-and-core-stack.md): Runtime and Core Stack (incl. Python 3.10 vs 3.12+ gap)
- [ADR-0002](docs/adr/0002-formal-state-machine-and-invariants.md): Formal State Machine and Invariants
- [ADR-0003](docs/adr/0003-speculative-execution-and-side-effect-isolation.md): Speculative Execution and Side-Effect Isolation
- [ADR-0004](docs/adr/0004-transactional-recovery-leases-and-compensation.md): Transactional Recovery, Worker Leases, and Compensation
- [ADR-0005](docs/adr/0005-zero-trust-security-and-approval-binding.md): Zero-Trust Security Model and Approval Binding
- [ADR-0006](docs/adr/0006-postgresql-authoritative-state-and-redis-coordination.md): PostgreSQL as Authoritative State and Redis as Non-Authoritative Coordination
- [ADR-0007](docs/adr/0007-provider-independent-llm-and-deterministic-testing.md): Provider-Independent LLM Interface and Deterministic Testing
