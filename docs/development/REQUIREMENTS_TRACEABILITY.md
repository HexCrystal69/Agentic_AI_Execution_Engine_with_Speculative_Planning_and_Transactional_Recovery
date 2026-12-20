# Requirements Traceability Matrix

| Req ID | Requirement | Implementation Path | Tests / Evidence | Status |
|---|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | `backend/src/agent_engine/{domain,auth,scheduler,tools,security,llm,planner}/` | Commits `d540c48`..`47018b2` | Verified |
| P4-B1 | Hardened Postgres `su-exec` & Redis 8 audit, SBOMs, ADR-0008 | `infra/{postgres,redis}/Dockerfile`, `docs/adr/0008-*`, `docs/sbom/*-hardened.spdx.json` | PG `PID 1`=`postgres`, `gosu` absent, Redis 8 `NOAUTH` + Celery `pong`, `0C/0H/0M/0L` | Verified (Trivy N/A) |
| P4-B2 | Ollama lifespan init, `/health/ready`, `POST /api/v1/workflows/plan` | `main.py`, `api/health.py`, `api/v1/workflows.py` | Stub-tested `503`/`200`; live container-to-Ollama run pending | Partial |
| P4-B3 | Approval cryptographic binding (HMAC, tamper, self-approval, cross-tenant, revoke) | `security/approval.py`, `api/v1/approvals.py` | `test_phase3_closure_coverage.py` | Verified (core) |
| P4-B4 | 5 execution policies (`sequential`, `parallel`, `speculative_fixed`, `speculative_confidence`, `speculative_adaptive`) | `commit/speculation.py` | `test_all_five_policies_adaptive_utility_dedup_and_compensation_rbac` | Verified |
| P4-B5 | Adaptive scheduling algorithm (ADR-0009 equation, Bayesian history, dedup, early cancel, fallback) | `commit/speculation.py`, `docs/adr/0009-*` | Unit test + `phase4_fair_policies.jsonl` | Verified |
| P4-B6 | OCC absent-key phantom lock (`pg_advisory_xact_lock`) & single winner invariant | `commit/coordinator.py`, `commit/occ.py` | `demo2` + `test_occ_conflict_stale_fence_duplicate_commit_and_inv08` | Verified |
| P4-B7 | Versioned RBAC `CompensationRegistry` + isolated demo handlers | `commit/compensation_registry.py`, `commit/compensation.py` | `demo4` restores balance `500`, inventory `0`, shipment unstaged | Verified |
| P4-B8 | Outbox relay (`SKIP LOCKED`, backoff, DLQ) | `commit/outbox.py` | `test_saga_reverse_order_uncertain_reconcile_outbox_and_phase4_apis` | Verified (core) |
| P4-B9 | Extended checkpoint SHA-256 integrity & corrupted-checkpoint skip | `commit/checkpoints.py` | `demo3` skips corrupted checkpoint, preserves `load`, reruns `analyze`/`report` | Verified |
| P4-B10 | 4 Phase 4 end-to-end demonstrations | `demos/phase4_demos.py` | `test_all_four_phase4_demos_and_phase5_apis` | Verified |
| P4-B11 | Fair 5-policy comparison (`n=30`) | `benchmarks/phase4_fair_and_ablations.py` | `benchmarks/raw/phase4_fair_policies.jsonl` (30 rows) | Verified (decision model; live Ollama pending) |
| P4-B12 | 7-variant ablation studies (`n=30`) | `benchmarks/phase4_fair_and_ablations.py` | `benchmarks/raw/phase4_ablations.jsonl` (7 rows) | Verified |
| P4-B13 | Statement + branch coverage | `pytest --cov-branch` | `104 passed`, `90.32%` stmts, `82.27%` branches, `87.89%` combined | Partial (`>=95%` critical gap) |
| P5 Core | 12-page React/TS/Vite/Tailwind/React Flow/Recharts dashboard + SSE + `/metrics` + Docker nginx | `frontend/`, `api/v1/dashboard.py`, `observability/metrics.py` | `tsc`, `vite build` (2.82s), `vitest` (2 passed), API tests passed | Partial (Playwright/ZAP/screenshots pending) |
