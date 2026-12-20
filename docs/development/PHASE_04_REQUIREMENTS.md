# Phase 4 Mandatory Requirements (Closure Specification)

Persisted from user prompt at commit `47018b2` so future sessions never lose scope.

## B1. Container Security & Compatibility Audit
- **PostgreSQL (`agent-engine-postgres:16-hardened`):** Verify `gosu` → native C `su-exec` replacement, entrypoint correctness, privilege drop, init & existing DB startup, filesystem ownership/permissions, signal propagation & graceful shutdown, backup/restore, package metadata preservation, SBOM completeness, scanner visibility after flattening, reproducible builds & provenance.
- **Redis (`agent-engine-redis:8-hardened`):** Review Redis 7 → 8 major-version upgrade, Celery broker compatibility, `redis-py` client compatibility, persistence/recovery, auth/ACL config, rate limiting, queue/coordination semantics, licensing obligations, ADR (`docs/adr/0008`).
- Run independent container scanner where practical. Never treat missing package metadata as CVE remediation. Preserve existing data & volumes.

## B2. Actual LLM Planning Integration
- Application lifecycle initialization of configured LLM provider (`ollama`).
- Secure container-to-Ollama connectivity (`host.docker.internal` / allowlisted host).
- Provider readiness check (`/health/ready`).
- Actual `qwen3:8b` structured DAG plan generation via `POST /api/v1/workflows/plan`.
- Durable plan revision persistence (`plan_revisions` table).
- Planning budgets, cancellation, inference timeouts, cross-process GPU admission control, safe shutdown, explicit disabled-provider `503`.
- End-to-end execution of a real NL-generated DAG through scheduler, workers, and tool gateway.

## B3. Complete Approval Security
- Cryptographic HMAC-SHA256 binding to: tenant, requesting user, approving user, workflow execution, task & attempt, tool identifier, tool version & metadata fingerprint, canonical tool arguments, side-effect classification, policy version, expiration, nonce.
- Immutable record binding for fields outside HMAC payload.
- Test concurrent consumption, replay, revocation, changed arguments, changed tool versions, changed policies, and cross-tenant access.

## B4. Complete Speculative Execution Modes
All five distinguishable, independently selectable, reproducible execution policies sharing identical tools, security, validation, persistence, budgets, and result contracts:
1. `sequential`
2. `parallel`
3. `speculative_fixed`
4. `speculative_confidence`
5. `speculative_adaptive`

## B5. Adaptive Scheduling Algorithm
Measurable objective balancing expected completion latency, branch success probability, validation latency, inference cost, tool cost, conflict probability, queue delay, available resources, remaining budget, and expected wasted computation. Support no-speculation decisions, adaptive branch width, early cancellation, branch similarity/deduplication, critical-path awareness, budget-aware scheduling, conflict-aware scheduling, fallback to conventional execution, history-informed estimates, and uncalibrated confidence disclaimer. Document equations, pseudocode, complexity, assumptions, limitations.

## B6. Commit Protocol & OCC Audit
Verify tenant-scoped branch state, durable read/write-set tracking, atomic version checks, write-write & read-write conflict detection, **absent-key concurrent insertion protection** (e.g., advisory lock / `INSERT ... ON CONFLICT` — never rely solely on `SELECT FOR UPDATE` on a missing row), predicate/write-skew notes, deterministic lock ordering, stale-worker rejection, dependency output integrity, approval/policy revalidation, concurrent cancellation, atomic resource settlement, exactly one committed winner per speculation group, idempotent duplicate commit. Document commit linearization point and unsupported guarantees.

## B7. Complete Saga Compensation
Versioned `CompensationRegistry` with forward op, compensation op, input/output schemas, required permissions, idempotency, timeout, retry policy, preconditions, postconditions, dependencies, reconciliation procedure. Actual handlers for isolated demo services supporting partial forward execution, automatic compensation, dependency-safe ordering, retry, failure, duplicate delivery, resume after restart, uncertain reconciliation, authorized manual intervention. Route through trusted authorization/policy boundaries. Never describe as universal rollback.

## B8. Transactional Outbox Verification
Verify atomic write with committed state; test crash before commit, crash after commit before publish, crash after publish before ack, duplicate delivery, multiple relay workers, expired leases, stale relay workers, retry exhaustion, dead-letter recovery, consumer idempotency. No long DB locks during network calls. No exactly-once claim.

## B9. Selective Checkpoint Recovery
Extend checkpointing to include speculation group state, branch state, committed task outputs, dependency state, snapshot versions, resource reservations, approval references, pending outbox records, saga progress, recovery metadata. Integrity checksum validation, corrupted-checkpoint rejection, recovery from latest valid checkpoint, dependency-aware invalidation, selective re-execution, preservation of valid committed outputs, interrupted speculation-group recovery, abandoned reservation reconciliation. Verify worker/coordinator restarts.

## B10. Four Phase 4 End-to-End Demonstrations
Executed through the real runtime (no bypass scripts):
1. Speculative Research Strategy Selection.
2. Conflict-Safe Data Transformation.
3. Crash Recovery During Speculation.
4. Saga Compensation.

## B11. Fair Comparative Benchmark Methodology
Benchmark all 5 policies with **identical** workloads, persistence, security, tools, validation, resource limits, hardware, model settings, failure conditions across `40–60ms`, `100–500ms`, `1–2s`, `3–5s` (or justified ranges), low/high conflict, high/low confidence, resource-constrained, worker failure, recovery, and compensation. Target `n>=30` measured repetitions per deterministic workload/policy (warm-up excluded). Separate live Ollama experiments. Report mean, median, p95, CI, throughput, completion, speculation success, conflict rate, wasted computation, tokens, CPU/RAM/VRAM, recovery time, re-execution, duplicate effects, scheduling overhead, negative findings, break-even point.

## B12. Ablation Studies
Compare adaptive policy with variants disabling: adaptive branch width, confidence estimation, cost-aware scheduling, conflict-aware scheduling, early cancellation, branch deduplication, selective checkpoint recovery. Keep security/correctness controls enabled.

## B13. Critical Module Coverage
Enable **branch coverage** (`--cov-branch`). Report statement and branch coverage separately. Maintain `>=85%` overall backend and `>=95%` on critical auth, transaction, scheduler, approval, budget, tool gateway, commit, and recovery modules.
