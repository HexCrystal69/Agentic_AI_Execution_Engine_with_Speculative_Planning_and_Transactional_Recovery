# AGENTS.md — Persistent Engineering Instructions

This repository is the **Agentic AI Execution Engine with Speculative Planning and Transactional Recovery** (final-year B.Tech Computer Science major project).

## Mandatory Context Recovery (Before Modifying Anything)
Every coding session **MUST** read these files before planning or editing code:
1. `docs/development/CONTINUATION.md` — Exact latest commit, current phase, completed/pending items, blockers, and next executable task.
2. `docs/development/PHASE_04_REQUIREMENTS.md` and `docs/development/PHASE_05_REQUIREMENTS.md` — Persistent mandatory deliverables.
3. `docs/development/REQUIREMENTS_TRACEABILITY.md` — Mapping of every requirement to code, tests, and evidence.
4. `README.md`, `ARCHITECTURE.md`, `SECURITY.md`, `TESTING.md`, `PROGRESS.md`, `BENCHMARKS.md`, and `docs/adr/`.

Do **not** rely on conversation history as the sole source of project requirements.

## Hardware & Runtime Decisions (Approved)
- **Host:** Intel Core i7-12700K, NVIDIA RTX 5070 Ti (16 GB VRAM), 32 GB DDR5 RAM, Windows + WSL2/Docker.
- **Primary Python Runtime:** Docker Python `3.12.16` (`python:3.12-alpine` runtime, `agent-engine-dev:local` dev/QA). Do **not** modify Windows system Python `3.10.0`.
- **Database & Broker:** Hardened `agent-engine-postgres:16-hardened` (`infra/postgres/Dockerfile`) and `agent-engine-redis:8-hardened` (`infra/redis/Dockerfile`). Preserve persistent volumes.
- **Local LLM:** Ollama `0.24.0` with `qwen3:8b` default (`LLM_MAX_CONCURRENT_LOCAL=1`, ~10.68 GiB VRAM). Do **not** download additional large models or use paid external APIs without explicit approval.

## Non-Negotiable Rules
- Never weaken, bypass, or disable security controls to make tests or scans pass.
- Never fabricate test results, coverage numbers, benchmark metrics, screenshots, or research citations.
- Never store secrets, tokens, or `.env` values in Git or frontend bundles.
- Never push to remote repositories or perform destructive system/volume operations without explicit approval.
- Always run programmatic quality gates (`ruff`, `mypy` strict, `bandit`, `semgrep`, `pytest --cov --cov-branch`) inside `agent-engine-dev:local` connected to the Compose `internal` network using `.env` variables (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `REDIS_PASSWORD`).
- Always report statement and branch coverage separately where requested.
- Update `docs/development/CONTINUATION.md`, `docs/development/REQUIREMENTS_TRACEABILITY.md`, `PROGRESS.md`, `TESTING.md`, `SECURITY.md`, `BENCHMARKS.md`, `CHANGELOG.md`, and `README.md` after every verified milestone and create a local Git commit.
- Never silently mark an incomplete mandatory requirement as complete.
