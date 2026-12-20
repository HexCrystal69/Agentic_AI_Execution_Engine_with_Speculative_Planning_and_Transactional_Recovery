# Requirements Traceability Matrix

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| P0–P3 Core | State machine, DAG validator, Auth/RBAC, durable runtime, tool gateway, SSRF, prompt guard, MCP | Commits `d540c48`..`57efc00` | Verified |
| P4-B1 / P6-2 | **ALL 5 containers `0C / 0H / 0M / 0L`** (API, worker, PG `su-exec`, Redis 8, Chainguard distroless Nginx `8.8 MB`) | Docker Scout `0C/0H/0M/0L` across all 5 + `docs/sbom/*.spdx.json` | **Verified** (Trivy N/A) |
| P4-B2 / P6-3 | **Live Ollama `qwen3:8b` end-to-end** (HTTP 500 schema bug + prompt shape bug fixed!) | `scripts/live_ollama_e2e.py`: `accepted=true`, `1108.43ms`, `status="committed"` | **Verified** |
| P4-B3..B10 | Approvals, 5 policies, adaptive utility, OCC advisory lock, `CompensationRegistry`, checkpoints, 4 PG demos | `test_phase4_closure_and_phase5_apis.py` + `test_phase4_speculation_saga_and_api.py` | **Verified** |
| P4-B11..B12 / P6-12 | Measured vs modeled benchmarks audited; live `n=10` Ollama `qwen3:8b` benchmark added | `phase6_live_ollama_plan.jsonl` (`100%` valid, `1066.87ms` median, `±9.94ms` CI95) | **Verified** (clearly labeled) |
| P6-4 | Interactive `DagEditor` (cycle detect, undo/redo, import/export, validate, save) & header-only authenticated SSE | `frontend/src/components/DagEditor.tsx`, `frontend/src/lib/sse.ts`, `Pages.tsx` | **Verified** (Vitest `8/8`) |
| P6-6 | Exact Coverage.py JSON & HTML report resolving statement/branch discrepancy | `reports/coverage.json`: **`90.32%` stmts, `74.38%` branches, `87.89%` combined** (`104/104` passed) | **Verified** (critical `95%` gap open) |
| P6-10 | Real Redis 8 stop/start (`live=200`, `ready=503` → `ok`) & hardened PG 16 backup/restore (`28/28` tables) | Verified live against running 5-service stack | **Verified** |
| P6-11 | Live proxied API load probe (`n=30`) | `p50=11.17ms`, `p95=12.52ms`, `p99=81.19ms` via Chainguard Nginx | **Verified** (pilot) |
| P6-7 / P6-9 | Playwright E2E, axe/WCAG automation, OWASP ZAP DAST, browser screenshots | Pending Phase 7 / dedicated tool install | Pending |
