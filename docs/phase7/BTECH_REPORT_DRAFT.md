# Phase 7 Draft — B.Tech Major Project Report Outline

> **Draft Status:** Working draft populated strictly with verified local evidence as of Prompt 8. Items marked `[PENDING]` require final Phase 6/7 execution before publication or defense.

## 1. Title
**Agentic AI Execution Engine with Speculative Planning and Transactional Recovery**

## 2. Problem Statement & Core Contributions
Conventional agentic orchestration frameworks execute tool calls sequentially or via naive parallelism without durable speculative branch isolation, optimistic concurrency control, cryptographic action approvals, or saga-based compensation. This project implements its own core execution engine in Python `3.12` backed by PostgreSQL `16`, Redis `8`, Celery workers, local Ollama `qwen3:8b`, and a React/TypeScript control plane:
1. Formal execution state machine & deterministic bounded DAG validator.
2. Zero-trust Tool Gateway with server-enforced side-effect gating (`INV-02`, `INV-08`), SSRF/DNS-rebinding defenses, prompt-injection data framing, and HMAC-bound single-use human approvals.
3. Speculative branch execution in isolated namespaces (`spec/<branch_id>`) with `CommitCoordinator`, advisory-locked OCC phantom protection, hierarchical deadlock-free locking (`TaskExecution -> TaskAttempt`), and at-most-one committed winner per speculation group.
4. Transactional outbox (`SKIP LOCKED`), SHA-256 verified selective checkpoint recovery, and versioned RBAC saga compensation handlers.
5. Zero-CVE container stack across all 5 deployment services (Docker Scout `0C/0H/0M/0L`).

## 3. Empirical Evaluation (Verified Evidence Only)
- **Live local planning (`qwen3:8b`, RTX 5070 Ti, `n=10`, +1 warm-up):** `10/10` valid DAGs, `1,069.16 ms` mean latency (`CI95=±9.94 ms`), `370` mean tokens, `$0.00` external API cost. *(Planning latency only — NOT a speculative speedup claim.)*
- **Matched paired 5-policy real PostgreSQL benchmark (`n=30` pairs × `3` workloads = `450` trials, fixed-plan scheduler comparison):**
  - `skip_short_task` (`15 ms`): `speculative_adaptive` automatically skipped speculation (`106.60 ms` mean, **`0.0` wasted cost** vs `6.0` for fixed/confidence; `+3.13 ± 4.39 ms` vs `parallel`).
  - `competing_alt_slow` (`160 ms` primary / `60 ms` alt, `50%` primary success): `parallel - adaptive = +1.37 ± 18.65 ms` (CI crosses zero → **inconclusive** without early winner cancellation prior to `asyncio.gather` completion).
  - `tight_budget_low_conf` (`budget=10`, `conf=0.35`): All speculative policies fell back cleanly to `parallel` (`-6.17 ± 51.01 ms`, `wasted_cost = 1.4`).
- **Real PostgreSQL fault-injection suite (`7/7` PASS):** Caught and fixed 3 genuine concurrency bugs (`CommitCoordinator` sibling fence rejection, lock-inversion deadlock, and cancelled-sibling state transition race).
- **All 7 Demonstrations:** `7/7` PASS (`reports/prompt8_7_demos.json`).

## 4. Pending Before Final Submission
- `[PENDING]` Full browser + Celery worker + Ollama end-to-end trace & Playwright/axe screenshots.
- `[PENDING]` OWASP ZAP DAST & independent Trivy container scan.
- `[PENDING]` Raising backend critical-module branch coverage to `>=95%` & frontend coverage to `>=85%`.
- `[PENDING]` Implementing `FIRST_COMPLETED` early branch cancellation and re-running `competing_alt_slow` (`n=30` pairs) to test actual latency reduction.
- `[PENDING]` Remote GitHub Actions CI & final advisor review.
