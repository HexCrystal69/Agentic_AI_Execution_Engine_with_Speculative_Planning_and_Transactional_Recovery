# Progress Tracker

**Last Updated:** 2026-12-20  
**Current Phase:** Phase 1 — **PARTIALLY COMPLETE** (Core foundations, Docker Python 3.12.16, PostgreSQL/Redis, Ollama GPU, QA/SAST/SCA, deterministic fixtures, Phase 2 contracts, and verified literature review all green; host Windows Python 3.12 venv, dev lockfile, Semgrep, and container CVE scan pending.)

---

## 1. Verified Environment Audit (2026-12-20)

| Component | Detected Value | Status | Notes |
|---|---|---|---|
| CPU | 12 physical / 20 logical cores | Verified | Matches i7-12700K target |
| RAM | 34.06 GB (~32 GiB DDR5) | Verified | Sufficient |
| GPU | NVIDIA GeForce RTX 5070 Ti (16,303 MiB VRAM, Driver 621.47, CUDA UMD 13.5) | Verified | `nvidia-smi` + PyTorch CUDA `2.11.0+cu128` + Ollama GPU offload |
| Docker Desktop | `29.5.3` (Compose `v5.1.4`, WSL2 kernel `6.18.33.1`, 20 CPUs, 15.48 GiB RAM, `nvidia` runtime) | **Verified** | Full stack built & running healthy |
| WSL2 | `docker-desktop` Running (WSL2) | Partial | No Ubuntu user distro installed yet |
| Python (Container) | **`3.12.16`** (`python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`) | **Verified** | Digest-pinned; all QA/tests passed |
| Python (Windows Host) | `3.10.0` (`Python.Python.3.12` = `3.12.10` available via `winget`) | **GAP** | Host venv awaits user approval to install Python 3.12.10 via `winget --scope user` |
| Ollama | `0.24.0` daemon running | **Verified** | `qwen3:8b` GPU-offloaded (`10.68 GiB` VRAM), cold `51.6s`, warm `0.44s`, structured output & tool calling verified |
| Git | `2.55.0.windows.3` | **Initialized** | Local repo on `main`; `.env` verified ignored |
| Node.js / npm | `v24.16.0` / `npm.cmd 11.13.0` | Verified | `npm.ps1` blocked by PS policy; use `npm.cmd` in Phase 5 |

---

## 2. Phase 1 Completed Work & Evidence

### Independent Phase 0 Audit & Defects Resolved
1. **HIGH — Chunked / headerless body-size bypass (`main.py`):** Replaced `BaseHTTPMiddleware` + `Content-Length`-only check with pure-ASGI `ZeroTrustRequestGuardMiddleware` that stream-counts received bytes and intercepts FastAPI's body-parse `400` catch to always return `413 PAYLOAD_TOO_LARGE` with security headers. Added negative `Content-Length` rejection (`400`) and `prod` HSTS header.
2. **MEDIUM — Redaction gaps (`core/logging.py`):** Added declarative scrubbing rules for `Basic`, `ghp_`/`github_pat_`, AWS `AKIA`, URL query secrets, and inline `password=`/`token=`/`secret=`/`api_key=`, plus cycle-safe `Mapping`/`set`/`frozenset` handling.
3. **MEDIUM — Production config gaps (`core/config.py`):** Enforced distinct `SECRET_KEY` and `APPROVAL_HMAC_KEY`, minimum entropy (`>= 12` distinct chars), HTTPS for non-loopback CORS origins, and `ALLOW_TEST_PROVIDERS=false` in `prod`.
4. **MEDIUM — State machine & DAG gaps (`domain/states.py`, `domain/dag.py`):** Blocked `LOCAL_DB_MUTATION` outside active states; blocked intra-speculation-group dependencies; enforced `max_spec_branches`; sorted warnings/errors for input-order independence.
5. **HIGH (Build) — `.dockerignore` bug:** Excluded root `README.md` needed by `pyproject.toml`/`Dockerfile` (fixed to `!README.md`).
6. **MEDIUM (Infra) — Compose `pids_limit` conflict:** Compose v5 rejected separate `pids_limit` and `deploy.resources.limits`; consolidated into `deploy.resources.limits.pids`.
7. **LOW — Import/lint/test-config hygiene:** Added `pythonpath = ["backend/src", "."]` and `asyncio_default_fixture_loop_scope = "function"` in `pyproject.toml`; fixed all 10 Ruff findings and 5 format diffs; documented upstream `StarletteDeprecationWarning` (`httpx` with `starlette.testclient`, present even in FastAPI 0.168.3 / Starlette 1.11.2).

### Infrastructure, Lockfile & Local LLM
- **Digest-pinned `backend/Dockerfile`:** `python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` installing from `requirements/runtime.lock.txt`.
- **Verified Compose stack:** `api` (`uid=10001`, `ReadOnly=true`, `CapDrop=[ALL]`, `127.0.0.1:8000->8000`), `postgres:16-alpine` (`internal` net only, `5432` unexposed, `CapDrop=[ALL]` + 5 minimal init caps, persistent volume verified across restart), `redis:7-alpine` (`internal` net only, `6379` unexposed, `ReadOnly=true`, `CapDrop=[ALL]`, auth required).
- **Verified Ollama models:** `qwen3:8b` (`completion`, `tools`, `thinking`, 10.68 GiB VRAM), `qwen3:14b` (`completion`, `tools`, `thinking`), `deepseek-r1:14b` (`completion`, `thinking`, no `tools`), `qwen2.5-coder:1.5b-base` (`completion`, `insert`).

### Engineering Foundations & Research
- **Deterministic fixtures:** `tests/fixtures/deterministic_providers.py` (16 normal/fault/adversarial scenarios, seeded reproducibility, `ensure_test_fixtures_allowed()` production guard).
- **Phase 2–4 contracts:** `backend/src/agent_engine/domain/contracts.py` (12 runtime-checkable `Protocol` interfaces).
- **Literature review:** `RESEARCH.md` populated with verified DOIs/arXiv IDs/URLs (Garcia-Molina & Salem 1987, Kung & Robinson 1981, Helland 2012, Moritz et al. 2018, Kim et al. 2024, Greshake et al. 2023, Kleppmann 2016, OWASP LLM 2025, plus 6 recent speculative-agent arXiv preprints).
- **Quality & Security (Python 3.12.16):** `ruff check` exit 0, `ruff format --check` exit 0, `mypy` (strict) exit 0 (25 files), `bandit` exit 0 (0 issues), `pip-audit --strict -r requirements/runtime.lock.txt` exit 0 (0 CVEs), `pytest --cov` **62 passed, 93.55% coverage**.
- **Secret scan:** 60 files scanned (excl. `.env`/`.git`); **0 real secrets** (8 synthetic dummy regex strings inside redaction unit tests).

---

## 3. Remaining Blockers (Why Phase 1 = PARTIALLY COMPLETE)

1. **Host Windows Python 3.12 venv:** System PATH only has Python `3.10.0`. Installing `Python.Python.3.12` (`3.12.10`) via `winget install --id Python.Python.3.12 --scope user` requires explicit user approval.
2. **Dev/test lockfile (`requirements/dev.lock.txt`):** Runtime dependencies are locked in `requirements/runtime.lock.txt`; dev/test packages should also be locked with hashes once finalized.
3. **Additional security scanners:** `semgrep` and container CVE scanning (`docker scout cves` / `trivy`) have not yet been executed.
4. **Remote CI:** `.github/workflows/ci.yml` mirrors locally verified Docker checks but has not run on GitHub Actions (no remote repository configured).
5. **Local Ollama note:** `qwen3:8b` uses ~10.68 GiB of 16 GiB VRAM with default context length — enforce `LLM_MAX_CONCURRENT_LOCAL=1` in Phase 3 scheduler/adapter.
