# Phase 7 Draft — B.Tech Major Project Report Outline

> **Draft Status:** Updated with verified Prompt 11 evidence (`fb9d232`, `E:\phase6_prompt11_evidence.zip`). Items marked `[PENDING]` remain open before final publication or defense.

## 1. Title
**Agentic AI Execution Engine with Speculative Planning and Transactional Recovery**

## 2. Problem Statement & Core Contributions
Conventional agentic orchestration frameworks execute tool calls sequentially or via naive parallelism without durable speculative branch isolation, optimistic concurrency control, cryptographic action approvals, or saga-based compensation. This project implements its own core execution engine in Python `3.12` backed by PostgreSQL `16`, Redis `8`, Celery workers, local Ollama `qwen3:8b`, and a React/TypeScript control plane:
1. Formal execution state machine & deterministic bounded DAG validator.
2. Zero-trust Tool Gateway with server-enforced side-effect gating (`INV-02`, `INV-08`), SSRF/DNS-rebinding defenses, prompt-injection data framing, and HMAC-bound single-use human approvals.
3. Speculative branch execution in isolated namespaces (`spec/<branch_id>`) with `CommitCoordinator`, advisory-locked OCC phantom protection, hierarchical deadlock-free locking (`TaskExecution -> TaskAttempt`), opt-in safe `FIRST_COMPLETED` early commitment, and at-most-one committed winner per speculation group.
4. Transactional outbox (`SKIP LOCKED`), SHA-256 verified selective checkpoint recovery, and versioned RBAC saga compensation handlers.
5. Hardened 5-service Docker topology with `0` Trivy vulnerabilities, `0C/0H/0M/0L` Docker Scout, `0` `npm audit` findings, and `0` axe WCAG violations on login and overview.

## 3. Empirical Evaluation (Verified Evidence Only)
- **Single-Trace Live Browser Acceptance (`frontend/e2e/live-workflow.spec.ts`, `3/3` PASS):** Clean Chromium → AI Planner (`qwen3:8b` live) → immutable `WorkflowVersion` → `POST /api/v1/executions` → Redis Celery broker (`task_always_eager: false`) → isolated `worker` → `ZeroTrustToolGateway` (`data.inspect_schema`, `allow`) → PG commit → authenticated SSE (`6` unique seqs) → rendered output → browser reload verified. Changed fixture (`B=0, D=null`) changed output from `["B"]` to `["D"]`; second isolated tenant received HTTP `404` on SSE stream.
- **Live 300-Trial Ollama `qwen3:8b` Benchmark (`benchmarks/raw/prompt11_live_300_*.json*`, `n=30`/policy/workload, real local inference per full objective-to-result trial, `100%` completion & correctness):**

| Workload | Policy | Trials | Spec% | Wasted Cost | Plan Mean (ms) | Exec Mean (ms) | E2E Mean (ms) | E2E Med (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `short_control` | `sequential` | 30 | 0% | 0.0 | 691.29 | 73.43 | 818.27 | 812.56 |
| `short_control` | `parallel` | 30 | 0% | 0.0 | 693.19 | 72.93 | 820.32 | 808.59 |
| `short_control` | `speculative_fixed` | 30 | 100% | 6.0 | 699.29 | 127.27 | 887.14 | 881.46 |
| `short_control` | `speculative_confidence` | 30 | 100% | 6.0 | 689.92 | 136.71 | 880.09 | 876.53 |
| `short_control` | **`speculative_adaptive`** | 30 | **0%** | **0.0** | 691.89 | **69.85** | **812.58** | **804.19** |
| `competing_alt_strategies` | `sequential` | 30 | 0% | 3.2 | 718.53 | 252.04 | 1019.05 | 1025.74 |
| `competing_alt_strategies` | `parallel` | 30 | 0% | 3.2 | 717.46 | 252.23 | 1025.76 | 1016.51 |
| `competing_alt_strategies` | `speculative_fixed` | 30 | 100% | 6.0 | 720.04 | 173.85 | 946.19 | 925.84 |
| `competing_alt_strategies` | `speculative_confidence` | 30 | 100% | 6.0 | 715.36 | 176.40 | 938.73 | 938.59 |
| `competing_alt_strategies` | **`speculative_adaptive`** | 30 | **100%** | 6.0 | 710.42 | **177.34** | **939.71** | **928.67** |

  - **Paired `parallel - speculative_adaptive` (`n=30` pairs):**
    - `competing_alt_strategies`: **`+74.88 ± 22.73 ms` exec** (`median +78.33 ms`, `p95 +148.21 ms`), **`+86.05 ± 29.51 ms` full E2E** (`median +85.44 ms`, `p95 +215.48 ms`).
    - `short_control`: `+3.09 ± 11.19 ms` exec / `+7.73 ± 18.29 ms` E2E (statistically neutral vs `parallel`, **`0.0` wasted speculation cost** vs `6.0` for fixed/confidence!).
- **Separate Fixed-Plan Prompt 9 Early-Commit ON/OFF Benchmark (`630` real PG trials):** `parallel - speculative_adaptive_early = +120.63 ± 18.35 ms` (`1.64×` mean / `1.76×` median speedup, cleanup `0.05 ms`).
- **Sustained Soak Test (`scripts/prompt11_soak_test.py`):** `40/40` real workflow+Celery+SSE executions completed (`concurrency=6`, `wall=5.34s`, `7.49 req/s` & `7.49 complete/s`, `errors=0`, `post_load_readiness_ok=true`).
- **Worker-Kill & Deep Restore:** Takeover recovery `200.21 ms`, `stale_write_blocked=true`; quiescent restore `13/13` tables matched, `0` FK orphans.
- **Fault Injection & Demos:** `7/7` PG fault drills PASS (fixed 3 `CommitCoordinator` concurrency bugs); `7/7` demonstrations PASS.

## 4. Pending Before Final Defense / v1.0.0 Tag
- `[PENDING]` Raising remaining critical-module branch coverage toward `>=95%` (tracked honestly in `REQUIREMENTS_TRACEABILITY.md`).
- `[PENDING]` Restricting `/metrics` for non-local deployments.
- `[PENDING]` Remote GitHub Actions CI & final advisor sign-off.
