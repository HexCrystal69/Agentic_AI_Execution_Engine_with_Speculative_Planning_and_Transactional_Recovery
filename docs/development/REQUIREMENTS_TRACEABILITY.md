# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | PASS |
| P4-B1 / P6-2 | All 5 deployment images `0C / 0H / 0M / 0L` (Docker Scout) | Pre-rebuild verified; post-rebuild scan running/recorded in `SECURITY.md` | PASS (Trivy NOT RUN) |
| P9-1 / P9-2 | Safe opt-in `FIRST_COMPLETED` early commitment + `CommitCoordinator` cancel check + 5 policies in API/UI | `speculative_runtime.py`, `coordinator.py`, `api/v1/executions.py`, `Pages.tsx` | PASS |
| P9-3 | Barrier-controlled early-commit tests & branch-lift unit tests | `test_prompt9_early_commit_barriers.py` (`4/4`), `test_prompt9_branch_lifts.py` (`5/5`) | PASS |
| P9-4 | Early-commit ON/OFF benchmark (`630` trials) + disaggregated cost accounting | `benchmarks/raw/prompt9_early_commit_{trials,summary}.jsonl`: **`+120.63 ± 18.35 ms`** (`favors_adaptive: true`) | PASS |
| P9-5 | Frontend `>=85%` coverage, 5-policy UI, `DagEditor` `FileReader` fallback | `reports/frontend-coverage/coverage-summary.json` (`16/16` PASS: **`92.11%` stmts, `85.11%` br**) | PASS |
| P9-6 | Backend greenlet coverage fix (`api/v1/executions.py` `2.94% → 88.89%` br!) | `reports/coverage.json` (**`118/118` PASS: `93.68%` stmts, `82.10%` br, `91.86%` combined**) | PARTIAL (`19` critical < `95%` br) |
| P9-7 | Deep quiescent backup-restore verification (`13/13` tables, 4 FK checks, `state_kv` match) | `reports/prompt9_deep_restore.json` (`passed: true`, `0` FK orphans) | PASS |
| P9-8 | `npm audit` dev/build dependency scan | **`9` vulnerabilities (`5M / 2H / 2C`)** flagged in `SECURITY.md` | OPEN |
| P8-4 / P8-5 | `7/7` PG fault drills, `7/7` demos (direct-runtime), live Ollama `qwen3:8b` (`1136.4 ms`), Celery `pong` | `reports/prompt8_{fault_drills,7_demos}.json`, `scripts/live_ollama_e2e.py` | PASS (direct-runtime) |
| P9-9 | Playwright E2E/axe/screenshots, live browser→Ollama→Celery trace, live Celery kill, load/soak, Trivy, ZAP, remote CI | Pending follow-up | NOT RUN |
