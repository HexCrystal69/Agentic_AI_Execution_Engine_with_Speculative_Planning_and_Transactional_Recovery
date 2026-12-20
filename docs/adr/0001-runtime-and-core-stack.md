# ADR-0001: Runtime and Core Technology Stack

- **Status:** Accepted (Updated 2026-12-20 — Docker Python 3.12 approved as primary runtime)
- **Date:** 2026-12-20

## Context
We need a local-first, Docker-compatible, modular stack optimized for an Intel Core i7-12700K, RTX 5070 Ti (16 GB VRAM), and 32 GB DDR5 RAM, supporting async concurrency, strict typing, ACID durability, distributed workers, and modern full-stack observability.

The inspected Windows host has Python `3.10.0` on `PATH`, Node.js `v24.16.0`, Docker Desktop `29.5.3` (Compose `v5.1.4`, WSL2), and Ollama `0.24.0`. `README.md` specifies Python `3.12+`.

## Decision
1. **Primary Runtime (Approved Phase 1 Closure):** **Docker Python `3.12.16`** (`python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`) is the authoritative development, testing, migration, and deployment runtime. Windows system Python `3.10.0` is left untouched.
2. **Backend:** Python 3.12 with **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.x** (async + psycopg3), **Alembic**, **PostgreSQL 16** (`sha256:e7642ac3...`), **Redis 7** (`sha256:7f7d30b7...`), and **Celery** (leased workers + Redis transport + PostgreSQL authoritative state).
3. **Password hashing:** Use **`argon2-cffi`** directly (never deprecated `passlib`).
4. **Frontend:** **React + TypeScript** (Vite) with WebSockets/SSE (Phase 5).
5. **LLM:** Provider-independent adapter supporting local Ollama (CUDA on RTX 5070 Ti), optional cloud providers (disabled by default), and deterministic test fixtures strictly separated from production paths.
6. **Observability:** Structured JSON logging / `structlog` + OpenTelemetry + Prometheus metrics.

## Consequences
- Positive: 100% reproducible dev/CI/prod Python 3.12 parity; zero pollution of host OS Python; digest-pinned base images.
- Trade-off: Developers execute backend tests, migrations, and linters inside Docker containers (documented in `README.md` and `TESTING.md`).
