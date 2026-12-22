# Agentic AI Execution Engine

**Speculative Planning and Transactional Recovery**

Status: Prompt 11 verified (single-trace live browser→Ollama→Celery→Tool Gateway→PG→SSE→reload PASS, `0` axe violations, `40/40` soak `7.49 exec/s` `0` errors, live `300/300` Ollama 5-policy bench **`+86.05 ± 29.51 ms` E2E** / `0.0` short waste, `118/118` backend `91.60%` stmts/`78.29%` br, Vitest v5 `20/20` `85.11%` stmts/`87.43%` lines, Trivy `0` & `npm audit` `0`) | Type: B.Tech final-year major project

> **Documentation:** [ARCHITECTURE.md](ARCHITECTURE.md) | [SECURITY.md](SECURITY.md) | [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | [PROGRESS.md](PROGRESS.md) | [TESTING.md](TESTING.md) | [RESEARCH.md](RESEARCH.md) | [BENCHMARKS.md](BENCHMARKS.md) | [CHANGELOG.md](CHANGELOG.md) | [ADRs](docs/adr/)

## 1. Objective

Build a secure, observable, fault-tolerant runtime for AI agents that executes dependency-aware workflows, speculates on independent or alternative branches, validates results before commitment, and recovers from failures without unnecessarily restarting entire workflows.

## 2. Proposed technology stack

- [x] Python 3.12+, FastAPI, Pydantic, SQLAlchemy and Alembic. *(Evidence: Docker Python `3.12.16` per `ADR-0001`, `backend/src/agent_engine/state/models.py`, `backend/alembic/versions/ed67afbc0a05_phase2_initial_schema.py`)*
- [x] PostgreSQL for durable execution state, Redis for caching and coordination, Celery for distributed workers. *(Evidence: digest-pinned `docker-compose.yml`, `workers/celery_app.py`, live worker commit verified)*
- [x] React, TypeScript and WebSockets/SSE for the dashboard. *(Evidence: `frontend/` React 18 + TS strict + Vite + React Flow + Recharts, durable SSE `/api/v1/executions/{id}/stream`)*
- [x] Provider-independent LLM interface supporting local Ollama and cloud models; optional MCP tool adapter. *(Evidence: `llm/provider.py`, `llm/ollama.py` live-verified on RTX 5070 Ti `qwen3:8b`, `llm/openai_compat.py`, `tools/mcp_adapter.py`)*
- [ ] Docker Compose, pytest, Playwright, OpenTelemetry and GitHub Actions.
- [x] Record architecture decisions and pin supported dependency versions. *(Evidence: `docs/adr/0001..0009`, `requirements/*.hashed.lock.txt`, `frontend/package-lock.json`)*

## 3. Architecture and requirements

- [x] Define functional and non-functional requirements, trust boundaries, supported workloads and explicit exclusions. *(Evidence: `ARCHITECTURE.md` §§1–2, `SECURITY.md` §1)*
- [x] Produce architecture, sequence, deployment, ER and data-flow diagrams. *(Evidence: `ARCHITECTURE.md` §§3, 5.2, 6, 7.1, 9)*
- [x] Separate API, authentication, planner, scheduler, workers, tool gateway, state store, commit coordinator and observability modules. *(Evidence: `backend/src/agent_engine/` package layout; core logic implemented in Phases 2–5)*
- [x] Define versioned workflow, tool, execution, event and error schemas. *(Evidence: `domain/schemas.py`, `core/errors.py`, `tests/unit/test_dag_validator.py`, `tests/api/test_app_scaffold.py`)*
- [x] Implement a deterministic mock model and mock tools for reproducible development. *(Evidence: `tests/fixtures/deterministic_providers.py`, 16 scenarios + prod guard, tested in `tests/unit/test_phase1_hardening.py`)*
- [x] Document state machine and invariants: pending, ready, running, speculative, validated, committed, failed, compensating, compensated, uncertain and cancelled. *(Evidence: `ARCHITECTURE.md` §4, `domain/states.py`, `tests/unit/test_state_machine.py`)*
- [x] Define durability, consistency, availability and recovery guarantees; explicitly document unsupported guarantees. *(Evidence: `ARCHITECTURE.md` §§1.1, 5.3, `docs/adr/0004-transactional-recovery-leases-and-compensation.md`)*

## 4. Core execution engine

- [x] Convert natural-language tasks into typed directed acyclic graphs (DAGs). *(Evidence: `planner/planner.py`, `POST /api/v1/workflows/plan`, `tests/integration/test_phase3_closure_coverage.py`)*
- [x] Validate schemas, dependencies, cycles, tool permissions and resource limits before execution. *(Evidence: `domain/dag.py`, `planner/roles.py`, `tools/gateway.py`)*
- [x] Implement topological scheduling, parallel independent tasks, bounded concurrency, priorities and backpressure. *(Evidence: `domain/dag.py`, `scheduler/runtime.py`, `llm/gpu_admission.py`)*
- [x] Implement sequential and non-speculative parallel baselines. *(Evidence: `scheduler/runtime.py`, `benchmarks/phase2_baselines.py`, `BENCHMARKS.md`)*
- [x] Implement speculative execution of eligible alternative branches with isolated state and bounded budgets. *(Evidence: `commit/speculative_state.py`, `commit/speculation.py`, `scheduler/speculative_runtime.py`)*
- [x] Implement confidence/cost-based speculation policy and cancellation of losing branches. *(Evidence: `commit/speculation.py`, `commit/coordinator.py`, `test_speculative_winner_prunes_losers_and_blocks_mutating_branch`)*
- [x] Validate branch outputs against typed contracts, deterministic rules and task-specific checks before commitment. *(Evidence: `scheduler/speculative_runtime.py`, `commit/occ.py`)*
- [x] Prevent speculative branches from producing irreversible external side effects. *(Evidence: `INV-02` in `domain/states.py`, `commit/speculation.py`, `tools/gateway.py`)*
- [x] Detect read/write conflicts using versioned state and optimistic concurrency control or equivalent isolation. *(Evidence: `state_kv` table, `commit/occ.py`, `commit/coordinator.py`, Hypothesis test)*
- [ ] Implement durable checkpoints, append-only execution events, replay and resume.
- [ ] Implement idempotency keys, deduplication, bounded retries, exponential backoff and timeouts.
- [x] Implement transactional outbox and saga-style compensation for supported external operations. *(Evidence: `commit/outbox.py`, `commit/compensation.py`, `compensation_records` table)*
- [x] Handle ambiguous external outcomes through reconciliation or human review; never claim universal exactly-once execution or rollback. *(Evidence: `commit/compensation.py`, `POST /api/v1/executions/{id}/tasks/{node_id}/reconcile`)*
- [ ] Implement worker leases, heartbeat monitoring, fencing tokens and stale-worker rejection.
- [ ] Recover from worker crashes, duplicate delivery, lost acknowledgements, database interruptions and coordinator restarts.
- [ ] Support cancellation, dead-letter queues, manual recovery and approval gates.
- [ ] Enforce token, cost, time, recursion, tool-call and compute budgets.

## 5. GenAI and agentic AI

- [x] Implement structured planning, execution, validation and replanning roles. *(Evidence: `planner/roles.py`, `planner/planner.py`, `demos/phase3_demos.py`)*
- [x] Provide model adapters, structured outputs, tool calling and model-specific capability checks. *(Evidence: `llm/provider.py`, `llm/ollama.py`, `llm/openai_compat.py`, `llm/gpu_admission.py`)*
- [x] Treat model outputs as untrusted; validate all tool arguments outside the model. *(Evidence: `security/prompt_guard.py`, `tools/gateway.py`, `planner/roles.py`)*
- [x] Implement bounded replanning and fallback when plans fail validation. *(Evidence: `planner/planner.py`, loop detection & committed-node preservation tests)*
- [x] Track prompt/model versions, token usage, latency and estimated costs. *(Evidence: `planner/planner.py` `PlanRevision`, `llm/provider.py` `TokenUsage` & `estimate_cost_usd`)*
- [x] Implement context limits, execution memory and provenance for decisions and tool results. *(Evidence: `memory/execution_memory.py`, `planner/planner.py`)*
- [x] Prevent secrets and unauthorized tenant data from entering model context. *(Evidence: `security/prompt_guard.py`, `memory/execution_memory.py`)*
- [x] Implement MCP integration with approved servers and least-privilege tool scopes if included in scope. *(Evidence: `tools/mcp_adapter.py`, poisoning/shadowing/revocation tests)*
- [x] Require explicit human approval for high-impact or irreversible actions. *(Evidence: `security/approval.py`, `tools/gateway.py`, `api/v1/approvals.py`, Demo 3)*

## 6. Backend and data layer

- [x] Implement authenticated APIs for workflow creation, execution, status, cancellation, retry, approval and audit history. *(Evidence: 25 live OpenAPI paths under `/api/v1/`; NL planning endpoint `/api/v1/workflows/plan` planned follow-up)*
- [x] Implement pagination, request limits, consistent errors and OpenAPI documentation. *(Evidence: `main.py`, `core/errors.py`, `api/v1/*`, `/openapi.json`)*
- [x] Create migrations, constraints, foreign keys, indexes and tenant-aware queries. *(Evidence: `backend/alembic/versions/ed67afbc0a05_phase2_initial_schema.py`, `state/models.py`, `state/repositories.py`)*
- [x] Persist workflow versions, task attempts, checkpoints, tool calls, approvals, budgets and audit events. *(Evidence: 24-table schema in `state/models.py`, live PG integration tests)*
- [x] Define PostgreSQL as authoritative state; ensure Redis loss does not silently corrupt execution state. *(Evidence: `ADR-0002`, live Redis stop/start readiness probe verified)*
- [ ] Test transaction isolation, concurrent updates and queue/database consistency.
- [ ] Implement retention, deletion, backup and tested restore procedures.

## 7. Frontend

- [ ] Implement login, project/workflow management and execution dashboard.
- [ ] Provide interactive DAG visualization with live node states and speculative branches.
- [ ] Display timelines, retries, checkpoints, validation, compensation and failure details.
- [ ] Provide approval, cancellation and recovery controls with authorization enforced server-side.
- [ ] Display token/cost usage, latency, throughput and benchmark comparisons.
- [ ] Implement accessible keyboard navigation, responsive layouts, loading/error/empty states and safe rendering of untrusted content.
- [ ] Authenticate real-time connections and prevent cross-tenant event leakage.

## 8. Security checklist

### Identity and access
- [x] Implement secure authentication using established libraries or OIDC; hash local passwords with Argon2id if applicable. *(Evidence: `auth/security.py`, `auth/service.py`, `api/v1/auth.py`)*
- [x] Enforce server-side RBAC, object-level authorization and tenant isolation on every endpoint, worker and tool operation. *(Evidence: `auth/permissions.py`, `auth/dependencies.py`, `state/repositories.py`, `tools/gateway.py`)*
- [ ] Test IDOR/BOLA, privilege escalation, session fixation, token expiry/revocation and account enumeration.
- [ ] Protect cookies with Secure, HttpOnly and appropriate SameSite settings; implement CSRF protection where cookie authentication is used.
- [x] Rate-limit authentication and sensitive operations; restrict CORS to approved origins. *(Evidence: `security/rate_limit.py`, `core/config.py`)*

### Injection and application security
- [ ] Use parameterized SQL/ORM queries; allowlist dynamic identifiers; prohibit untrusted raw SQL interpolation.
- [ ] Validate input types, lengths, ranges, content types and request sizes.
- [ ] Prevent stored/reflected/DOM XSS through contextual escaping, sanitization and CSP.
- [ ] Prevent command, template, expression, header and log injection; avoid shell execution and unsafe eval/exec.
- [ ] Prevent path traversal, unsafe deserialization, XXE (if XML supported), malicious uploads and archive bombs.
- [x] Prevent SSRF using destination allowlists, redirect validation, DNS/IP checks and network egress restrictions; block metadata and internal endpoints by default. *(Evidence: `security/ssrf.py`, `tests/unit/test_phase3_security_and_agents.py`)*
- [ ] Protect against mass assignment, insecure redirects, request flooding and resource exhaustion.
- [ ] Configure HTTPS, security headers and safe production error responses.

### Agent and tool security
- [x] Threat-model direct/indirect prompt injection, tool poisoning, memory poisoning, data exfiltration and excessive agency. *(Evidence: `SECURITY.md`, `security/prompt_guard.py`, `tools/mcp_adapter.py`)*
- [x] Treat documents, webpages, retrieved content, MCP responses and model outputs as untrusted data, not privileged instructions. *(Evidence: `security/prompt_guard.py`, `tools/gateway.py`)*
- [x] Enforce tool authorization and argument validation independently of prompts; fail closed on policy violations. *(Evidence: `tools/gateway.py`, `tools/registry.py`)*
- [x] Bind approvals to exact tool arguments, identity and expiry; prevent approval replay and post-approval mutation. *(Evidence: `security/approval.py`, `api/v1/approvals.py`, concurrent consumption test)*
- [ ] Use read-only tools by default; isolate speculative execution and block unauthorized network/filesystem access.
- [ ] Disable arbitrary code execution by default. If required, use hardened isolated sandboxes with resource quotas, restricted egress, no host mounts or Docker socket, and no production credentials.
- [ ] Test malicious tool outputs, cross-agent data leakage, recursive tool calls and attempts to bypass approvals.
- [ ] Implement emergency stop, per-tenant quotas and credential revocation.

### Infrastructure and supply chain
- [ ] Store secrets outside source control; rotate credentials and redact logs/traces.
- [ ] Use least-privilege database/service accounts, private networks and encrypted transport/storage where applicable.
- [x] Run containers as non-root, drop unnecessary capabilities and restrict writable filesystems. *(Evidence: `docker-compose.yml`, `backend/Dockerfile`, `uid=10001`, Redis `ReadOnly=true`)*
- [x] Pin dependencies and container images; generate SBOM and scan for vulnerable packages, images and leaked secrets. *(Evidence: digest-pinned Compose/Dockerfile, `requirements/*.hashed.lock.txt`, `docs/sbom/*.spdx.json`, Docker Scout `api: 0C/0H/0M/0L`; upstream `postgres`/`redis` CVEs documented in `SECURITY.md`)*
- [ ] Configure CI permissions, protected branches and reviewed releases.
- [ ] Define vulnerability reporting, patching and incident response procedures.
- [ ] Map controls to OWASP ASVS, OWASP API Security Top 10 and OWASP GenAI Security guidance; record applicability and evidence.
- [ ] Run Bandit, pip-audit, secret scanning, frontend dependency scanning, container scanning and authorized OWASP ZAP testing in staging.
- [ ] Manually review authorization, transaction handling, tool isolation and trust boundaries; scanners alone are insufficient.

## 9. Testing and reliability

- [ ] Unit tests for scheduler, planner validation, state machine, conflict detection, budgets and compensation.
- [ ] Integration tests using real PostgreSQL, Redis and workers in isolated environments.
- [ ] End-to-end tests for normal execution, speculative execution, approval, failure and recovery.
- [ ] Property-based tests for DAG ordering, state invariants and idempotency.
- [ ] Fault-injection tests for crashes before/after commit, duplicate messages, timeouts, network partitions and partial external success.
- [ ] Verify that losing branches never commit effects and stale workers cannot commit.
- [x] Verify restart recovery, backup restoration and reconciliation of uncertain outcomes. *(Evidence: hardened PG 16 backup/restore `28/28` tables, Redis 8 stop/start drill `live=200/ready=503->ok`, `demo3` corrupted checkpoint skip + `/reconcile`)*
- [ ] Run security regression tests for all applicable threats in Section 8.
- [ ] Run load, stress and soak tests; measure queue growth, memory leaks and resource limits.
- [ ] Target at least 85% overall backend coverage and 95% for critical scheduler, authorization and commit modules; review uncovered branches.
- [ ] Ensure CI blocks merges on failed tests, linting, type checks and unresolved critical/high security findings.

## 10. Research and benchmarking

- [ ] Conduct literature review covering speculative agent execution, DAG scheduling, durable workflows, sagas and agent reliability; compare related systems such as Temporal, LangGraph and Ray where relevant.
- [ ] Verify research gap and formulate testable hypotheses; do not claim novelty before comparison.
- [ ] Candidate contributions: budget-aware speculative scheduling, conflict-safe branch commitment and checkpoint-based agent recovery.
- [ ] Implement equivalent sequential, parallel non-speculative and proposed speculative baselines.
- [ ] Create reproducible workloads: read-only research, data transformation, multi-tool workflows and simulated transactional operations.
- [ ] Evaluate task success, p50/p95 latency, throughput, token/cost overhead, recovery time, re-execution rate, duplicate effects and resource consumption.
- [ ] Compare equivalent workloads, models, budgets and hardware; record seeds and repeated trials with uncertainty intervals.
- [ ] Perform ablations for speculation policy, checkpointing and conflict detection.
- [ ] Report negative results, trade-offs, failure cases and limitations; do not fabricate improvements.
- [ ] Publish benchmark scripts, anonymized datasets, configurations, raw results and reproducible plots.

## 11. Observability and deployment

- [x] Implement correlated structured logs, traces, metrics and audit records with sensitive-data redaction. *(Evidence: `core/logging.py`, `observability/metrics.py` `/metrics`, `audit_records`, `api/v1/dashboard.py`)*
- [ ] Monitor queue depth, worker health, execution errors, latency, cost and recovery events.
- [ ] Configure health/readiness endpoints, alerts, resource limits and graceful shutdown.
- [ ] Provide reproducible Docker Compose setup, environment template without secrets and migration commands.
- [ ] Separate development, test and production configurations; disable debug mode in production.
- [ ] Implement CI/CD, deployment smoke tests and rollback procedure.
- [ ] Demonstrate operation on a clean machine using documented setup steps.

## 12. Demonstration and documentation

- [ ] Demo 1: read-only multi-source investigation with speculative branches and validated winner selection.
- [ ] Demo 2: data transformation workflow with injected worker failure and checkpoint recovery.
- [ ] Demo 3: simulated multi-service transaction with compensation, approval and uncertain-outcome reconciliation.
- [ ] Demo 4: blocked unauthorized tool call and prompt-injection attempt.
- [ ] Provide API reference, architecture documentation, threat model, test report, benchmark report, deployment guide and troubleshooting guide.
- [ ] Prepare project report, literature survey, presentation, demo recording and limitations section.
- [ ] Include license, third-party attribution and dataset usage permissions.

## 13. Definition of done — release gates

- [ ] All applicable mandatory checklist items implemented and linked to code, tests or evidence; exclusions explicitly justified.
- [ ] All four demos reproducible from a clean installation.
- [ ] All CI tests pass; coverage targets met or exceptions documented and reviewed.
- [ ] No known unresolved critical/high security findings; remaining risks documented and accepted by project reviewers.
- [ ] Authorization, tenant isolation, injection defenses and agent tool restrictions independently reviewed.
- [ ] No unauthorized speculative side effects or duplicate committed effects in supported test scenarios.
- [ ] Recovery and backup/restore verified under documented failure assumptions.
- [ ] Benchmark results reproducible, including cost/performance trade-offs against baselines.
- [ ] Research claims supported by experiments and literature; no unsupported guarantees.
- [ ] Versioned release, documentation and final review evidence complete.

## 14. Implementation order

- [x] Implement Phase 1: requirements, threat model, literature review and repository setup. *(Evidence: `d540c48` + Phase 1 closure commit; Docker Python 3.12, lockfiles, Semgrep/Scout/pip-audit, verified `RESEARCH.md`)*
- [x] Implement Phase 2: durable DAG runtime and sequential/parallel baselines. *(Evidence: SQLAlchemy/Alembic schema, Argon2id/JWT auth, RBAC, tenant isolation, sequential/parallel runtime, Celery fenced worker, 74 tests passing, `85.84%` coverage, baseline benchmarks)*
- [ ] Phase 3: LLM planning, tool gateway and policy enforcement.
- [ ] Phase 4: speculative scheduling, commit protocol and recovery.
- [ ] Phase 5: full-stack dashboard and observability.
- [ ] Phase 6: adversarial testing, fault injection, benchmarking and deployment.
- [ ] Phase 7: research report, reproducibility package and release review.

## Scope and limitations

This is a proposed implementation checklist, not evidence of completed work. Technology choices and coverage targets are provisional. Start with a single-node deployment with distributed workers and simulated or reversible tools; extend only after correctness is demonstrated. External services may not support idempotency or compensation, so universal atomicity and exactly-once execution cannot be guaranteed. No checklist or security scan can prove the absence of all vulnerabilities; security is an ongoing process of testing, review, patching and risk management.
