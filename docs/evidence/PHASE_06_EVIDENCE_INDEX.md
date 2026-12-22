# Phase 6 Local Evidence Index

**Tested Source Baseline:** `e39540e` + Prompt 8 fixes (`CommitCoordinator` concurrent speculative fencing, deadlock-free lock ordering, sibling-lost race handling, regression tests, honest benchmark labeling)  
**Policy:** No secrets, tokens, or `.env` values are referenced or stored in Git.

| Category | Artifact Path | What It Proves |
|---|---|---|
| Backend Coverage (JSON) | `reports/coverage.json` | Exact statement, branch, partial-branch, and combined coverage from Python `3.12.16` + PG 16 + Redis 8 |
| Backend Coverage (HTML) | `reports/htmlcov/` *(gitignored)* | Line-by-line & branch-by-branch interactive HTML report |
| Critical-Module Branch Audit | `scripts/analyze_coverage.py` | Prints exact `covered_branches/num_branches`, partial, and missing branches per critical module |
| All 7 Demonstrations | `reports/prompt8_7_demos.json` | `7/7` PASS across Phase 3 (3) & Phase 4 (4) direct-runtime PG demos with execution IDs & invariants |
| Real PG Fault Injection | `reports/prompt8_fault_drills.json` | `7/7` PASS: concurrent winners (0 deadlocks, 1 winner), stale fence rejection, duplicate commit idempotency, outbox crash/redelivery, corrupt checkpoint fallback, compensation uncertain/reconcile-once, coordinator restart durability |
| Live Ollama `qwen3:8b` E2E | `scripts/live_ollama_e2e.py` | Direct-runtime live `qwen3:8b` planning → PG `WorkflowVersion` → `DurableDagRuntime` commit (clearly labeled direct-runtime, NOT browser+Celery E2E) |
| Live Ollama Planning Bench | `benchmarks/raw/phase6_live_ollama_plan.jsonl` | `n=10` (+1 warm-up) live `qwen3:8b` planning latency (`1,069.16 ms` mean, `10/10` valid plans; NOT a speedup claim) |
| Fair Matched 5-Policy Bench | `benchmarks/raw/prompt8_matched_5policy_trials.jsonl` & `prompt8_matched_5policy_summary.jsonl` | `450` real PostgreSQL trials (`30` pairs × `3` workloads × `5` policies), counterbalanced, paired `parallel - adaptive` CI |
| Modeled Scheduling/Ablation | `benchmarks/raw/phase4_fair_policies.jsonl` & `phase4_ablations.jsonl` | Measured scheduling overhead (`n=30`) + **modeled** E2E latency (explicitly NOT live runtime E2E) |
| Container SBOMs | `docs/sbom/{api,postgres-hardened,redis-hardened,frontend}.spdx.json` | SPDX package manifests across hardened Alpine/Chainguard/scratch images |
| Prompt 9 Early-Commit ON/OFF Bench | `benchmarks/raw/prompt9_early_commit_{trials,summary}.jsonl` | `630` real-PG trials (`competing_alt_slow`: **`+120.63 ± 18.35 ms`**, `favors_adaptive: true`; disaggregated costs!) |
| Deep Backup-Restore Check | `reports/prompt9_deep_restore.json` | Quiescent restore: `13/13` table row counts match, `0` FK orphans, `state_kv` match |
| Frontend Coverage (v8 JSON) | `reports/frontend-coverage/coverage-summary.json` | **`16/16` PASS** (`vitest@5.1.2`): **`81.52%` stmts, `76.17%` br, `84.10%` lines** (`0` npm vulns) |
| `npm audit` Before/After | `reports/npm_audit_{before,after}.json` | `9` vulns (`5M/2H/2C`) → **`0 vulnerabilities`** |
| Playwright E2E + Axe WCAG | `reports/playwright_results.json`, `reports/axe_{login,overview}.json` | **`2/2` PASS (`2.80s`)**; **`0` critical** axe violations (`color-contrast`/`landmark`/`region` serious/mod logged) |
| Real App Screenshots | `reports/screenshots/01..06*.png` | 6 real PNGs: login desktop/mobile, overview, workflows/DagEditor, benchmarks, executions |
| Trivy `v0.77` Container Scans | `reports/trivy_{api_patched,postgres_patched,frontend,redis}.json` | **`0` vulnerabilities on ALL 4 distinct images** post `apk upgrade --no-cache` |
| Worker-Kill & Load Test | `reports/prompt10_worker_kill_and_load.json` | Takeover **`223.42 ms`**, stale fence blocked; `20` exec+SSE+cancel load **`6.92 exec/s`**, `0` errors |
| Live Ollama `qwen3:8b` 5-Policy Bench | `benchmarks/raw/prompt10_live_ollama_5policy_{trials,summary}.jsonl` | **`50/50` trials (`100%` valid & correctness-equivalent)**; shared plan `1,088.85 ± 26.82 ms` |
| Sanitized Evidence Archive | `reports/phase6_evidence_bundle.zip` *(gitignored)* | `43` files, `734,940` bytes, SHA-256 `5bcb2eb9293c21c9be20da07b6339da739bccda022d131bc6968bf73514beaf2` |
| Prompt 11 Single-Trace Live E2E | `reports/prompt11_browser_correlation.json`, `reports/prompt11_diagnostic_before_fix.json` | **`3/3` Playwright PASS** (`missing_b` → `["B"]`, reload, `missing_d` → `["D"]`, cross-tenant `404`, `task_always_eager: false`) + redacted pre-fix `503` diagnostic |
| Prompt 11 Axe & Screenshots | `reports/axe_{login,overview}.json`, `reports/screenshots/p11_*.png` | **`0` violations** total (15 serious + 4 moderate fixed!) + 9 real PNG screenshots |
| Prompt 11 Sustained Soak | `reports/prompt11_soak_results.json` | **`40/40` completed**, `7.49 req/s` / `7.49 complete/s`, `0` errors, `post_load_readiness_ok=true` |
| Prompt 11 Live 300-Trial Bench | `benchmarks/raw/prompt11_live_300_{trials,summary}.jsonl`, `prompt11_live_300_meta.json` | **`300/300` rows, `100%` completion & correctness**, **`+86.05 ± 29.51 ms` E2E** / `0.0` short waste |
| Prompt 11 Post-Rebuild Trivy & npm | `reports/trivy_{api_p11,frontend_p11}.json`, `reports/npm_audit_prompt11.json` | **`0` vulnerabilities** on rebuilt `api`, `frontend`, and `npm audit` |
| Prompt 11 External Evidence Archive | `E:\phase6_prompt11_evidence.zip` *(outside repo; Prompt 10 zip preserved)* | `36` files, `489,038` bytes, SHA-256 `6a95735732ab8ebbc3ab5a708d1ac369e5ea82d2ced7fbc8c511653718f905a8` |
| Prompt 11 Spec | `docs/development/Prompt_11_End_to_End_Verification.md` | Persisted Prompt 11 specification |
| Prompt 10 Spec | `docs/development/Prompt_10_Phase_6_Integration.md` | Persisted Prompt 10 12-priority specification |
| Prompt 9 Spec | `docs/development/Prompt_09_Phase_6_Runtime_Verification.md` | Persisted Prompt 9 requirements |
| Prompt 8 Spec | `docs/development/Prompt_08_Phase_6_Closure.md` | Persisted continuation & verification requirements |

## Reproducible Commands
- Backend suite & coverage: `docker run --rm --env-file .env --network <internal> -v "$PWD:/workspace" -w /workspace -e PYTHONPATH=/workspace/backend/src agent-engine-dev:local sh -c 'export TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}"; export DATABASE_URL="${TEST_DATABASE_URL}"; export REDIS_URL="redis://:${REDIS_PASSWORD}@redis:6379/0"; python -m pytest --cov=agent_engine --cov-branch --cov-report=json:reports/coverage.json --cov-report=html:reports/htmlcov --cov-fail-under=85 && python scripts/analyze_coverage.py'`
- Fault drills: `python scripts/prompt8_fault_drills.py`
- All 7 demos: `python scripts/prompt8_verify_all_7_demos.py`
- Matched 5-policy PG benchmark: `python benchmarks/prompt8_matched_5policy_bench.py`
- Frontend: `npm.cmd --prefix frontend run typecheck; npm.cmd --prefix frontend run test; npm.cmd --prefix frontend run build`
