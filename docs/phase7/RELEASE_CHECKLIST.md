# Phase 7 Draft — Reproducibility Guide, Demo Script, Presentation & Release Checklist

## Reproducibility Guide
1. Copy `.env.example` to `.env` and populate strong random secrets (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `SECRET_KEY`, `APPROVAL_HMAC_KEY`).
2. Start hardened 5-service stack: `docker compose up -d --build` (binds UI to `127.0.0.1:8080`, API to `127.0.0.1:8000`; Postgres/Redis isolated on `internal: true` network; worker has NO `edge` network access to host Ollama).
3. Run Alembic migrations: `docker compose exec api alembic upgrade head`.
4. Verify tests & scans inside `agent-engine-dev:local` (see [PHASE_06_EVIDENCE_INDEX.md](../evidence/PHASE_06_EVIDENCE_INDEX.md)).
5. Hardware baseline: Intel Core i7-12700K, RTX 5070 Ti (16 GB VRAM), 32 GB DDR5, Ollama `0.24.0` (`qwen3:8b`), Docker Engine, Node `24`.

## Presentation Outline (12 Slides)
1. Title & Motivation (failure modes of naive LLM agents)
2. Architecture Overview (5-service zero-trust topology)
3. Formal State Machine & Bounded DAG Validator
4. Speculative Branch Isolation & `CommitCoordinator` (incl. deadlock fix!)
5. Zero-Trust Tool Gateway, SSRF Guard & HMAC Approvals
6. Saga Compensation & Selective SHA-256 Checkpointing
7. React/TypeScript Control Plane & Interactive DAG Editor
8. Security Engineering (`0C/0H/0M/0L` across all 5 images)
9. Empirical Results — Live `qwen3:8b` Planning + Matched 5-Policy Benchmark
10. Real Fault-Injection Outcomes (3 bugs discovered & fixed!)
11. Honest Limitations & Threats to Validity
12. Future Work & Demo

## Release Checklist (`v1.0.0` — DO NOT TAG YET)
- [x] All 5 deployment images `0C/0H/0M/0L` (Docker Scout)
- [x] Live Ollama `qwen3:8b` planning verified (`10/10` valid)
- [x] Matched `n=30` paired 5-policy PG benchmark executed & honestly reported
- [x] `7/7` real PG fault drills PASS (`CommitCoordinator` deadlock fixed)
- [x] `7/7` Phase 3 & 4 demos PASS on real PG
- [ ] Full Playwright E2E + axe/WCAG + desktop/mobile screenshots
- [ ] Trivy independent container scan & OWASP ZAP DAST
- [ ] Backend critical-module `>=95%` branch coverage & frontend `>=85%` coverage
- [ ] Restrict `/metrics` for non-local deployment
- [ ] Remote GitHub Actions CI & final advisor sign-off
