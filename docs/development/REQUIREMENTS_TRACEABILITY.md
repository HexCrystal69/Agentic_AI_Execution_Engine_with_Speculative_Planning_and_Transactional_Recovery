# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | PASS |
| P4-B1 / P6-2 / P11-4 | All 5 images mapped & scanned (`0` Trivy vulns incl. rebuilt `api`/`frontend`; Scout `0C/0H`) | `reports/trivy_{api_p11,frontend_p11,postgres_patched,redis}.json`, `SECURITY.md` | PASS |
| P10-1 / P11-4 | `npm audit` `0` vulnerabilities (post-P11 recheck) | `reports/npm_audit_prompt11.json` (`total: 0`) | PASS |
| P11-1 | Single-trace live browser→Ollama→Version→Celery→Worker→Tool Gateway→PG→SSE→reload + Fixture D + cross-tenant `404` | `frontend/e2e/live-workflow.spec.ts`, `reports/prompt11_browser_correlation.json`, `p11_01..03*.png` | PASS |
| P11-2a | Fresh greenlet backend suite (`>=85%` overall, `>=95%` critical) | `reports/coverage.json`: **`120/120` PASS + `test_zap_dast_regressions.py` (`93.20%` stmts, `81.43%` br, `91.30%` combined; `workers/tasks.py` `94.15%/81.48%`)** | PARTIAL (`19` critical < `95%` br) |
| P11-2b | Vitest v5 coverage (`>=85%` stmts/lines/branches) | `reports/frontend-coverage/coverage-summary.json`: **`23/23` PASS (`91.11%` stmts, `92.85%` lines, `82.27%` br; `DagEditor` `90.47%/72.72%`)** | PARTIAL (br `<85%`) |
| P11-2c | Fix 15 serious + 4 moderate axe violations | `reports/axe_{login,overview}.json`: **`[]` (`0` violations!)** | PASS |
| P11-3 | Live `300/300` Ollama `qwen3:8b` 5-policy x 2-workload benchmark (resumable, policy fidelity, stage breakdown) | `benchmarks/raw/prompt11_live_300_*.json*`: **`+86.05 ± 29.51 ms` E2E**, **`0.0` short waste** | PASS |
| P11-3e | Sustained workflow + Celery + SSE soak test | `reports/prompt11_soak_results.json`: **`40/40` completed (`7.49 exec/s`, `0` errors)** | PASS |
| P11-4 | Worker-kill recovery re-run post edits | `reports/prompt10_worker_kill_and_load.json`: **`200.21 ms` takeover, `stale_write_blocked=true`** | PASS |
| P11-4 | Active authenticated ZAP DAST, warning disposition & external sanitized archive | `reports/zap_active_auth_summary.json` (**`133` URLs, `PASS: 118, FAIL-NEW: 0, 3 WARN` fixed live**), `SECURITY.md`, `e:\phase6_prompt11_evidence.zip` | PASS |
