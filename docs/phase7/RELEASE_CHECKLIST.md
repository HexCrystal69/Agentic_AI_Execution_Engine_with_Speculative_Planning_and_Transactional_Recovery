# Phase 7 Draft — Reproducibility Guide, Demo Script, Presentation & Release Checklist

## Reproducibility Guide
1. Copy `.env.example` to `.env` and populate strong random secrets (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `SECRET_KEY`, `APPROVAL_HMAC_KEY`).
2. Start hardened 5-service stack: `docker compose up -d --build` (binds UI to `127.0.0.1:8080`, API to `127.0.0.1:8000`; Postgres/Redis/worker isolated on `internal: true`; only `api` bridges `host.docker.internal:11434` for local Ollama).
3. Run Alembic migrations: `docker compose exec api alembic upgrade head`.
4. Run full verification suite inside `agent-engine-dev:local` (see [PHASE_06_EVIDENCE_INDEX.md](../evidence/PHASE_06_EVIDENCE_INDEX.md)).
5. Hardware baseline: Intel Core i7-12700K, RTX 5070 Ti (16 GB VRAM), 32 GB DDR5, Ollama `0.24.0` (`qwen3:8b`), Docker `29.10.2`, Node `24`.

## Presentation Outline (12 Slides)
1. Title & Motivation (failure modes of naive LLM agents)
2. Architecture Overview (5-service zero-trust topology)
3. Formal State Machine & Bounded DAG Validator
4. Speculative Branch Isolation, Early Commit & `CommitCoordinator` (incl. deadlock fix)
5. Zero-Trust Tool Gateway, SSRF Guard & HMAC Approvals
6. Saga Compensation & Selective SHA-256 Checkpointing
7. React/TypeScript Control Plane & Interactive DAG Editor
8. Security Engineering (`0` Trivy, `0C/0H` Scout, `0` npm vulns, ZAP)
9. Empirical Results — Single-Trace Live E2E + `300`-Trial Live `qwen3:8b` Benchmark
10. Fault-Injection & Soak Results (`40/40`, `7.49 exec/s`, worker-kill `200.21 ms`)
11. Honest Limitations & Threats to Validity
12. Future Work & Live Demo

## Release Checklist (`v1.0.0` — DO NOT TAG YET)
- [x] All 5 deployment images `0C/0H/0M/0L` (Docker Scout) & `0` Trivy vulnerabilities
- [x] `npm audit` `0` vulnerabilities
- [x] Single-trace live browser→Ollama→Celery→Tool Gateway→PG→SSE→reload PASS (Fixture B & D + cross-tenant `404`)
- [x] Axe WCAG `0` violations on login & overview + 9 real PNG screenshots
- [x] Sustained `40/40` workflow+Celery+SSE soak test (`7.49 req/s`, `0` errors)
- [x] Live `300/300` Ollama `qwen3:8b` 5-policy x 2-workload benchmark (`+86.05 ± 29.51 ms` E2E, `0.0` short waste)
- [x] `7/7` real PG fault drills, `7/7` demos, worker-kill `200.21 ms`, deep restore `13/13` tables
- [ ] Backend critical-module `>=95%` branch coverage & Vitest v5 `>=85%` branch coverage
- [ ] Restrict `/metrics` for non-local deployment
- [ ] Remote GitHub Actions CI & final advisor sign-off
