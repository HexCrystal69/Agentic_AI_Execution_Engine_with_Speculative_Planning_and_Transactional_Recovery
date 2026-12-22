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
- **Prompt 9 Early-Commit ON/OFF Real PostgreSQL Benchmark (`n=30` pairs × 3 workloads × 7 configs = `630` trials, fixed-plan scheduler comparison):**
  - `competing_alt_slow` (`160 ms` primary / `60 ms` alt, `50%` primary success): **`parallel - speculative_adaptive_early = +120.63 ± 18.35 ms`** (`median +116.15 ms`, **`favors_adaptive: true`**, **1.64× faster mean / 1.76× faster median**, cleanup overhead `0.05 ms`). Turning safe `FIRST_COMPLETED` early commit ON reduced `speculative_adaptive` mean latency from **`287.59 ms` → `187.94 ms` (`~100 ms` saved directly!)** at the trade-off of `6.0` units of discarded sibling speculation cost vs `3.0` ordinary failed-work cost on `parallel`.
  - `skip_short_task` (`15 ms`): `speculative_adaptive` automatically skipped speculation (`117.37–122.90 ms`, **`0.0` speculation waste** vs `6.0` for fixed/confidence).
  - `tight_budget_low_conf` (`budget=10`, `conf=0.35`): All speculative policies fell back cleanly to `parallel` (`0.0` speculation waste, `1.6` ordinary failed-work cost).
- **Deep Backup-Restore Verification (`13/13` tables, quiescent):** `counts_match: true`, `0` FK orphans across all 4 checks, `sample_state_kv_match: true`.
- **Backend & Frontend Test Suites:** Backend **`118/118` PASS (`93.68%` stmts, `82.10%` br, `91.86%` combined)**; Frontend **`16/16` PASS (`92.11%` stmts, `85.11%` br)**.
- **Real PostgreSQL fault-injection suite (`7/7` PASS):** Caught and fixed 3 genuine concurrency bugs (`CommitCoordinator` sibling fence rejection, lock-inversion deadlock, and cancelled-sibling state transition race).
- **All 7 Demonstrations:** `7/7` PASS (`reports/prompt8_7_demos.json`).

## 4. Pending Before Final Submission
- `[PENDING]` Full browser + Celery worker + Ollama end-to-end trace & Playwright/axe screenshots.
- `[PENDING]` OWASP ZAP DAST & independent Trivy container scan.
- `[PENDING]` Raising backend critical-module branch coverage to `>=95%` & frontend coverage to `>=85%`.
- `[PENDING]` Implementing `FIRST_COMPLETED` early branch cancellation and re-running `competing_alt_slow` (`n=30` pairs) to test actual latency reduction.
- `[PENDING]` Remote GitHub Actions CI & final advisor review.
