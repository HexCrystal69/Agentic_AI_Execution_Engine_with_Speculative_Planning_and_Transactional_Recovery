# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | PASS |
| P4-B1 / P6-2 | All 5 deployment images `0C/0H/0M/0L` (Docker Scout) + `0` vulns (Trivy `v0.77`) | `backend/Dockerfile`, `infra/postgres/Dockerfile`, `reports/trivy_{api_patched,postgres_patched,frontend,redis}.json`, Scout `task-1724` | PASS |
| P9-1 / P9-2 | Safe opt-in `FIRST_COMPLETED` early commitment + `CommitCoordinator` cancel check + 5 policies in API/UI | `speculative_runtime.py`, `coordinator.py`, `api/v1/executions.py`, `Pages.tsx` | PASS |
| P9-3 / P9-4 | Early-commit barrier tests + `630`-trial ON/OFF benchmark (`+120.63 ± 18.35 ms` `favors_adaptive`) | `test_prompt9_early_commit_barriers.py`, `benchmarks/raw/prompt9_early_commit_{trials,summary}.jsonl` | PASS |
| P9-6 | Backend coverage (`118/118` PASS, greenlet fix) | `reports/coverage.json`: **`93.68%` stmts, `82.10%` br, `91.86%` combined** | PARTIAL (`19` critical < `95%` br) |
| P9-7 / P8-4 | Deep quiescent restore (`13/13` tables, `0` orphans), `7/7` PG fault drills, `7/7` demos | `reports/prompt9_deep_restore.json`, `reports/prompt8_{fault_drills,7_demos}.json` | PASS |
| P10-1 | Remediate all `9` `npm audit` findings | `vitest@5.1.2`, `@vitest/coverage-v8@5.1.2`, `jsdom@31.3.0`; `reports/npm_audit_after.json` (**`0` vulns**) | PASS |
| P10-2 / P10-3 / P10-5 | Project-local Playwright + axe-core + Chromium, E2E suite (`2/2`), `6` real PNG screenshots | `frontend/e2e/app.spec.ts`, `reports/playwright_results.json`, `reports/axe_*.json`, `reports/screenshots/01..06*.png` | PASS (`0` crit axe; serious/mod logged) |
| P10-4 | Browser-to-Ollama-to-Celery-to-PG full single-trace verification | UI verified via Playwright; Ollama→PG verified via `live_ollama_e2e.py` & live 5-policy bench; Celery verified via ping & worker-kill drill | PARTIAL (single-trace browser correlation pending) |
| P10-6 | Worker failure during active speculative execution | `scripts/prompt10_worker_kill_and_load.py` (`223.42 ms` takeover, `stale_write_blocked: true`) | PASS |
| P10-7 | Independent security verification (Trivy + OWASP ZAP) | Trivy `0` vulns all 4 images; ZAP baseline `FAIL-NEW: 0` on API (`PASS: 65`) & hardened frontend (`PASS: 64`) | PASS (baseline; active auth DAST not run) |
| P10-8 | Workload-based load test (`20` exec + SSE + cancels, concurrency `5`) | `reports/prompt10_worker_kill_and_load.json` (`errors=0`, `6.92 exec/s`, `p50=295.89/p95=552.69 ms`) | PASS |
| P10-9 | Critical-module branch coverage & Vitest v5 coverage | Backend `82.10%` br (`19` critical < `95%`); Vitest v5 `16/16` PASS (`81.52%` stmts / `76.17%` br) | PARTIAL |
| P10-10 / P10-11 | Live Ollama `qwen3:8b` 5-policy benchmark & correctness equivalence | `benchmarks/raw/prompt10_live_ollama_5policy_{trials,summary}.jsonl` (`50/50`, `1.0` valid & equiv.) | PASS |
| P10-12 | Sanitized verification evidence archive | `reports/phase6_evidence_bundle.zip` (excludes `.env`, secrets, DB dumps, `htmlcov`; SHA-256 in evidence index) | PASS |
