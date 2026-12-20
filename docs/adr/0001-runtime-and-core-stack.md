# ADR-0001: Runtime and Core Technology Stack

- **Status:** Accepted (with noted local Python 3.10 -> 3.12 gap)
- **Date:** 2026-12-20

## Context
We need a local-first, Docker-compatible, modular stack optimized for an Intel Core i7-12700K, RTX 5070 Ti (16 GB VRAM), and 32 GB DDR5 RAM, supporting async concurrency, strict typing, ACID durability, distributed workers, and modern full-stack observability.

The inspected Windows host currently has Python `3.10.0` on `PATH`, Node.js `v24.16.0`, Docker `29.5.3`, and Ollama client `0.24.0`. `README.md` specifies Python `3.12+`.

## Decision
1. **Backend:** Python with **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.0**, **Alembic**, **PostgreSQL 16**, **Redis 7**, and **Celery** (or clean leased async worker adapter backing onto Redis + PostgreSQL outbox).
2. **Compatibility bridge:** Target `python:3.12-slim` in Docker and GitHub Actions CI. Write source code using `from __future__ import annotations` and avoid 3.12-only syntax during Phase 0 so the scaffold runs and verifies cleanly on the installed Python 3.10 host until local Python 3.12 / WSL2 is configured.
3. **Password hashing:** Use **`argon2-cffi`** directly instead of unmaintained `passlib` 1.7.4 (which is present globally on the host but has known maintenance/compatibility issues).
4. **Frontend:** **React + TypeScript** (Vite) with WebSockets/SSE (scaffolded in Phase 5).
5. **LLM:** Provider-independent adapter supporting local Ollama (CUDA on RTX 5070 Ti), optional cloud providers, and a deterministic test adapter (test/dev/benchmark only).
6. **Observability:** Structured JSON logging (stdlib/structlog) + OpenTelemetry + Prometheus metrics.

## Consequences
- Positive: Fast local execution, strong type safety, battle-tested ACID & async ecosystem, zero vendor lock-in.
- Negative / Action Required: Local host must install Python 3.12+ (or develop inside Docker/WSL2 Python 3.12) before closing the README stack checklist item.
