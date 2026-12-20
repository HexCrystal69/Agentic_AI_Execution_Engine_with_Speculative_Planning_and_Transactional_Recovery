# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | PASS |
| P4-B1 / P6-2 | All 5 deployment images `0C / 0H / 0M / 0L` (API, worker, PG `su-exec`, Redis 8, Chainguard Nginx `8.8 MB`) | Docker Scout `0C/0H/0M/0L` across deployed images + `docs/sbom/*.spdx.json` | PASS (Trivy NOT RUN) |
| P4-B2 / P6-3 | Live Ollama `qwen3:8b` planning → PG commit (`$defs`/`$ref` + JSON prompt shape fixes) | `scripts/live_ollama_e2e.py` *(labeled direct-runtime PG, NOT browser+Celery E2E)* | PASS (direct-runtime) |
| P4-B3..B10 / P8-3 | Approvals, 5 policies, adaptive utility, OCC advisory lock, `CompensationRegistry`, checkpoints, **7 demos** | `reports/prompt8_7_demos.json` (`7/7` PASS, direct-runtime PG / simulated external services) | PASS (direct-runtime) |
| P8-1 | Fresh post-fix backend coverage JSON/HTML + critical-module branch audit | `reports/coverage.json` (`109/109` PASS: **`91.14%` stmts, `75.25%` branches, `88.71%` combined**) + `scripts/analyze_coverage.py` | PARTIAL (`21` critical < `95%` br) |
| P8-4 | Real PG fault drills + `CommitCoordinator` concurrency fixes (fencing, deadlock, lost-sibling race) | `reports/prompt8_fault_drills.json` (`7/7` PASS), Semgrep `0`, Bandit `0`, Mypy `0`, Ruff `0` | PASS |
| P8-5 | Corrected break-even claim + matched paired 5-policy REAL PG benchmark (`n=30` × 3 workloads = `450` trials) | `benchmarks/raw/prompt8_matched_5policy_{trials,summary}.jsonl`, `BENCHMARKS.md` | PASS (honest inconclusive result!) |
| P6-4 | Interactive `DagEditor`, header-only SSE, honest modeled-suite label on `BenchmarksPage` | `frontend/src/components/DagEditor.tsx`, `lib/sse.ts`, `Pages.tsx`, Vitest `8/8`, build `3.98s` | PASS (unit/build) |
| P6-10 | Redis 8 stop/start (`live=200`, `ready=503` → `ok`) & hardened PG 16 backup/restore (`28/28` tables) | Verified live against 5-service stack | PASS (deep restore NOT RUN) |
| P6-11 | Live proxied `/health/ready` probe (`n=30`) | `p50=11.17ms`, `p95=12.52ms`, `p99=81.19ms` *(health check only — NOT workflow load/soak)* | PASS (health check only) |
| P8-2 / P8-3 / P8-4 | Playwright E2E, axe/WCAG, screenshots, browser→Ollama→Celery trace, Trivy, OWASP ZAP, `@vitest/coverage-v8`, remote CI | Tools not installed / deferred | NOT RUN |
| P8-6 | Evidence index + Phase 7 draft artifacts | `docs/evidence/PHASE_06_EVIDENCE_INDEX.md`, `docs/phase7/*.md` | PASS (drafts) |
