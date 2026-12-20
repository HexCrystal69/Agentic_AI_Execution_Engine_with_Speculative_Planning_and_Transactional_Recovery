# Prompt 8 — Close Phase 6 and Prepare Phase 7 Evidence

Persisted from user prompt at commit `e39540e` on `main`.

## 1. Establish a Trustworthy Baseline
- Record current source revision, dirty state, and image IDs; rebuild affected services.
- Rerun complete backend suite in Python 3.12 test environment with real isolated PostgreSQL and Redis:
  `python -m pytest --cov=agent_engine --cov-branch --cov-report=term-missing --cov-report=json:reports/coverage.json --cov-report=html:reports/htmlcov --cov-fail-under=85`
- Add tests for valid nested plans, malformed JSON, unknown tools, invalid tool arguments, circular dependencies, provider timeouts, and exhausted planning budgets. Ensure JSON fallback enforces full schema and tool policy before dispatch.
- Extract statement, branch, and combined coverage from the same JSON file (`covered_branches`/`num_branches`, partial branches separately, `N/A` where `num_branches==0`).
- Enforce 85% overall backend and 95% critical-module branch targets separately; print missing branches by critical module.
- Run frontend typecheck, production build, and Vitest with coverage on application source (incl. untested files); check 85% frontend / 95% critical targets.

## 2. Prove One Complete User Journey First
- Isolated five-service Compose deployment, test tenant, Nginx entry point, local Ollama `qwen3:8b` (`LLM_MAX_CONCURRENT_LOCAL=1`, never external).
- Browser flow: sign in → generate plan via authenticated `/api/v1/workflows/plan` → persist validated version (zero tool effects during planning) → inspect/edit DAG → save new version (original unchanged) → select policy + budget → execute.
- Trace API → Celery dispatch → separate worker → tool gateway → validation → PG commit → browser SSE stream.
- Verify fixture correctness, disconnect/reconnect convergence, no duplicate visible events.
- Label direct-runtime runs separately from browser + distributed-worker runs.

## 3. Verify Frontend & All Seven Demonstrations
- Playwright against local deployment: login, refresh/expiry, logout, role controls, tenant isolation, DAG import/edit, cycle rejection, undo/redo, 5 policy selections, SSE replay, cancel, approvals, recovery, compensation, benchmark filters, audit access.
- All 7 demos with synthetic data, invariants, execution IDs, test names, real screenshots (simulated external services clearly labeled).
- Axe checks + keyboard walkthrough + desktop/mobile screenshots (zero tokens/PII).

## 4. Verify Recovery & Security Boundaries
- Dedicated disposable Compose project/volumes where mutating/destructive drills run; preserve existing volumes/creds.
- Worker kill during speculation, coordinator restart around commit, Redis interrupt during dispatch, PG interrupt during write, duplicate delivery, concurrent winners, stale leases, late results, cancel during commit, outbox redelivery, corrupt checkpoint fallback, compensation retry, uncertain outcomes.
- Check DB + simulated ledgers (winners, duplicates, repeated work, leaked reservations, recovery time, reconciliation).
- Backup restore verified against row counts, relationships, committed outputs, and resumability of an interrupted run.
- Review AuthN, approval binding, tenant isolation, SSE authz, log redaction, `/metrics` exposure, no unrestricted Ollama access from generic workers/tools.
- Refresh quality, dependency, secret, image scans; compare Docker Scout vs Trivy on same image IDs; review local passive ZAP baseline if available.

## 5. Measure the Research Claim
- Correct the premature break-even claim immediately (`1,069.16 ms` planning latency != speculative speedup; planning is shared; `~120 ms` was from unlike workloads).
- Compare `sequential`, `parallel` (primary comparator), `speculative_fixed`, `speculative_confidence`, `speculative_adaptive` on identical objective, inputs, correctness, caps, tools, hardware, persistence, security.
- Genuine competing alternatives workload + skip-speculation workload + slow alternatives + constrained budgets.
- `>= 30` measured repetitions per workload/policy (excl. warm-ups), paired by input/seed, counterbalanced order, isolated state.
- Separate full live runs, fixed-plan scheduler-only runs, and simulations; raw row per trial; resumable; timeouts/censored trials explicit; parallel - adaptive paired diffs with CI.
- Label 7 ablations honestly as modeled vs measured; retain negative outcomes; bounded load & soak test separate from health probes.

## 6. Produce the Handoff
- Rerun affected checks after last code edits; record tested commit vs docs-only commit; clean-instance check; no push/publish/tag/paid API/large downloads/destructive ops.
- Update README, traceability, testing, security, benchmark, continuation, local evidence index, local commits.
- Concise matrix: one row per requirement (`PASS` / `FAIL` / `BLOCKED` / `NOT RUN`), tested commit, critical-module coverage, 7 demo outcomes, 5 policy results, recovery outcomes, remaining findings, next executable task.
- Prepare Phase 7 drafts where supported by evidence (B.Tech report, reproducibility guide, presentation, demo script, limitations, release checklist); label pending items honestly. Stop for review before publishing or declaring `v1.0.0`.
