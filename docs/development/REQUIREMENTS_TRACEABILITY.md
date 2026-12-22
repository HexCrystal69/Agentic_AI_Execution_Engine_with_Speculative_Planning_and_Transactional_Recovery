# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | PASS |
| P4-B1 / P6-2 | All 5 deployment images `0C / 0H / 0M / 0L` (pre-Prompt-9 Docker Scout) | `docs/sbom/*.spdx.json` (re-scan pending Docker restart & rebuild) | PASS (pre-rebuild) |
| P9-1 / P9-2 | Safe opt-in `FIRST_COMPLETED` early commitment + `CommitCoordinator` cancel check + 5 policies in API/UI | `speculative_runtime.py`, `coordinator.py`, `api/v1/executions.py`, `Pages.tsx` | IMPLEMENTED (awaiting Docker pytest) |
| P9-3 | Barrier-controlled early-commit tests & branch-lift unit tests | `test_prompt9_early_commit_barriers.py`, `test_prompt9_branch_lifts.py` | BLOCKED (Docker stopped) |
| P9-4 | Early-commit ON/OFF benchmark + disaggregated cost accounting (`1.4` units explained) | `benchmarks/prompt9_early_commit_bench.py` + Prompt 8 `450` trials preserved | BLOCKED (Docker stopped) |
| P9-5 | Frontend `>=85%` coverage, 5-policy UI, `DagEditor` `FileReader` fallback | `reports/frontend-coverage/coverage-summary.json` (`16/16` PASS: **`92.11%` stmts, `85.11%` br**), build `9.48s` | PASS |
| P9-6 | Backend coverage greenlet fix (`api/v1/executions.py` `1/34` diagnosis) | `pyproject.toml` (`concurrency = ["greenlet", "thread"]`) | BLOCKED (Docker stopped for re-run) |
| P9-7 | Deep backup-restore verifier script | `scripts/prompt9_deep_restore_check.py` | BLOCKED (Docker stopped) |
| P9-8 | `npm audit` dev/build dependency scan | **`9` vulnerabilities (`5M / 2H / 2C`)** reported during `@vitest/coverage-v8` install | OPEN (review in `SECURITY.md`) |
| P9-9 | Live Ollama `qwen3:8b` 5-policy benchmark, Playwright/axe/screenshots, Celery kill, Trivy, ZAP, remote CI | Docker Desktop & Ollama stopped post-restart; Trivy/ZAP/Playwright not run | BLOCKED / NOT RUN |
| P8-4 / P8-5 | Prompt 8 `7/7` PG fault drills, `7/7` demos (direct-runtime), `450`-trial matched PG bench | `reports/prompt8_{fault_drills,7_demos}.json`, `benchmarks/raw/prompt8_matched_5policy_*.jsonl` (at `1d67522`) | PASS (historical baseline) |
