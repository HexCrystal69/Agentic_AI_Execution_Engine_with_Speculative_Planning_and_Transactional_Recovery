# Security Architecture & Threat Model

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Security Posture:** Zero-Trust, Secure-by-Design, Fail-Closed  
**Status:** Phase 0 Baseline (controls tracked as `Planned`, `Scaffolded`, `Implemented`, or `Verified`)

> **Important:** Automated scanners and passing tests do **not** prove the absence of vulnerabilities. Every authorization boundary, transaction path, and tool sandbox requires manual review and adversarial testing.

---

## 1. Security Objectives & Trust Boundaries

### Core Objectives
1. **Confidentiality:** No cross-tenant leakage, no secret exposure to LLM contexts or logs, encrypted transport in non-local environments.
2. **Integrity:** No unauthorized state transitions, no stale-worker overwrites, no tampered or replayed approvals, no untrusted LLM output bypassing validation.
3. **Availability:** Bounded concurrency, token/cost/time/recursion budgets, rate limits, request size limits, backpressure, emergency stop switch.
4. **Accountability:** Immutable append-only audit logs and execution events with correlated actor identity and redacted payloads.

### Trust Boundaries
| Boundary | Untrusted Side | Trusted Side | Enforcement Mechanism |
|---|---|---|---|
| TB-1: Edge | Browser / API client | FastAPI API | HTTPS, CORS allowlist, CSRF (for cookies), AuthN, schema validation, size/rate limits, security headers |
| TB-2: Tenant | Authenticated User A | Tenant B data | Mandatory `tenant_id` scoping on every SQL query, cache key, event stream, and worker job |
| TB-3: LLM | Prompts, retrieved docs, LLM outputs | Control plane & tool runner | Delimited data framing, strict JSON schema validation, independent policy checks, output sanitization |
| TB-4: Tool / MCP | External APIs, MCP responses, web content | Worker & state store | Zero-trust Tool Gateway, SSRF guard, arg validation, side-effect gating, timeout/size caps, response redaction |
| TB-5: Speculation | Speculative branch | Authoritative committed state | Isolated `spec/<branch_id>` state namespace, `READ_ONLY`/`SANDBOXED_SIMULATED` gate, OCC commit coordinator |
| TB-6: Worker | Worker process | Authoritative PostgreSQL | Expiring leases, monotonic `fencing_token`, least-privilege DB role (no DELETE/UPDATE on audit/events) |
| TB-7: Approval | Human/UI request | Irreversible action executor | Cryptographic binding to `(tenant_id, execution_id, node_id, tool_name, canonical_args_sha256, expiry)` |

---

## 2. STRIDE Threat Model (High-Risk Threats)

| ID | Threat Category | Scenario | Impact | Planned / Active Mitigation | Status |
|---|---|---|---|---|---|
| T-01 | Spoofing | Forged JWT or session hijacking | Account takeover, unauthorized execution | Established auth lib, short-lived access tokens, rotating refresh tokens, Argon2id, `HttpOnly`/`Secure`/`SameSite` cookies | Planned (P2) |
| T-02 | Spoofing | Replayed approval request or modified args post-approval | Unauthorized irreversible action | Single-use DB approval + HMAC-SHA256 bound to canonicalized `args_hash`, actor, expiry, tenant | Schema Ready (P0), Full (P3/4) |
| T-03 | Tampering | Stale/partitioned worker commits after lease expired | State corruption, split-brain writes | Monotonic `fencing_token` checked atomically in commit tx | Design (P0), Impl (P4) |
| T-04 | Tampering | SQL/Command/Header/Log injection | RCE, data exfiltration, forged logs | Parameterized ORM only, no `shell=True`/`eval`/`exec`, strict header regex, JSON structured logging | Scaffolded (P0: headers/logs/schemas) |
| T-05 | Tampering | Indirect prompt injection via retrieved doc or MCP response | Hijacked agent invokes privileged tool | Treat all retrieved/model outputs as untrusted data; programmatic RBAC + Tool Gateway policy independent of prompts | Planned (P3) |
| T-06 | Tampering | Tool poisoning / malicious MCP metadata | Model tricked into exfiltrating secrets | Allowlisted MCP servers, pinned tool schemas, tool-description integrity hash, least-privilege scopes | Planned (P3) |
| T-07 | Tampering | Agent memory poisoning | Persistent poisoned instructions across runs | Provenance tagging, tenant/execution memory scoping, read-only validated memory promotion | Planned (P3) |
| T-08 | Repudiation | Actor denies triggering irreversible action or rollback | Unauditable incident | Append-only `audit_logs` and `execution_events` with app DB role lacking UPDATE/DELETE | Design (P0), Impl (P2) |
| T-09 | Info Disclosure | Cross-tenant IDOR/BOLA on API or WebSocket | Tenant data leak | Every lookup filters `(id, tenant_id)` server-side; negative IDOR/BOLA tests required | Planned (P2/5) |
| T-10 | Info Disclosure | Secret leakage into LLM prompt, logs, or stack traces | Credential compromise | Secret redaction filter in logger, context sanitizer before LLM, safe prod error masking | Scaffolded (P0: logging/errors) |
| T-11 | Info Disclosure | SSRF via tool URL targeting `169.254.169.254`, `127.0.0.1`, RFC1918 | Internal network / cloud metadata theft | Destination allowlist, DNS resolution + IP blocklist before connect, redirect re-validation, egress limits | Planned (P3) |
| T-12 | Info Disclosure | XSS via rendered LLM/tool output in React dashboard | Session theft, UI spoofing | Safe React rendering (no `dangerouslySetInnerHTML`), strict CSP, contextual sanitization | Planned (P5) |
| T-13 | DoS | Infinite tool recursion, DAG bomb, huge payload, VRAM exhaustion | Service outage, cost spike | Max DAG nodes/depth, max payload size, recursion cap, token/cost/time budgets, rate limits, VRAM semaphore | Partial (P0: DAG bounds), Full (P2–4) |
| T-14 | Elevation | Speculative branch performs irreversible external action | Real-world side effects from discarded branch | Hard Tool Gateway side-effect gate: `speculative` allows only `READ_ONLY` / `SANDBOXED_SIMULATED` | Domain Rule (P0), Gateway (P3/4) |
| T-15 | Elevation | Container escape / arbitrary code execution | Host compromise | Arbitrary code exec disabled by default; non-root, `cap_drop: [ALL]`, read-only rootfs, no Docker socket | Compose Template (P0) |
| T-16 | Supply Chain | Vulnerable dependency or poisoned image | Compromised runtime | Pinned dependencies, lockfiles, `pip-audit`, Bandit, Semgrep, npm audit, Trivy/image digest pinning, SBOM | CI Template (P0) |

---

## 3. OWASP Standards Mapping

### 3.1 OWASP ASVS (Target: Level 2 Baseline)
- **V1 Architecture:** Trust boundaries, ADRs, threat model (`ARCHITECTURE.md`, `SECURITY.md`).
- **V2 Authentication:** Argon2id password hashing (replacing unmaintained `passlib` for new code via `argon2-cffi`), account lockout/rate limiting, enumeration-safe error messages. (Phase 2)
- **V3 Session Management:** Short-lived tokens, revocation list / rotation, `HttpOnly`/`Secure`/`SameSite=Lax|Strict`, CSRF token for cookie flows. (Phase 2)
- **V4 Access Control:** Deny-by-default RBAC (`viewer`, `operator`, `approver`, `admin`, `auditor`), object-level tenant checks. (Phase 2)
- **V5 Validation & Sanitization:** Strict Pydantic v2 `extra="forbid"`, max lengths, content-type enforcement, parameterized SQLAlchemy, no `eval`/`exec`/`shell=True`, safe YAML/JSON only (`yaml.safe_load`, no `pickle`). (Started P0)
- **V6 Cryptography:** CSPRNG (`secrets`), HMAC-SHA256 for approval binding, SHA-256 for payload/checkpoint integrity; no custom crypto. (Phase 2–4)
- **V7 Error Handling & Logging:** Correlation IDs, redacted structured JSON logs, no stack traces in production responses. (Scaffolded P0)
- **V10 Malicious Code & Supply Chain:** Lockfiles, SCA, SAST, non-root containers. (CI scaffolded P0)
- **V13/V14 API & Config:** Security headers, CORS allowlist, fail-closed prod config validation (`debug=False`, strong `SECRET_KEY`). (Implemented P0)

### 3.2 OWASP API Security Top 10 (2023)
- **API1 BOLA:** Tenant + owner scoping on every endpoint. (Phase 2)
- **API2 Broken Auth:** Established auth + rate limiting + revocation. (Phase 2)
- **API3 BOPLA (Mass Assignment):** Explicit request/response Pydantic DTOs with `extra="forbid"`. (Started P0)
- **API4 Unrestricted Resource Consumption:** Payload caps, pagination caps, per-tenant quotas, budgets, rate limits. (Started P0)
- **API5 BFLA:** Role checks on admin, approval, cancel, reconcile, and audit routes. (Phase 2)
- **API6 Sensitive Business Flows:** Approval binding + idempotency keys + emergency stop. (Phase 3–4)
- **API7 SSRF:** Strict egress validator for all outbound HTTP tools and MCP endpoints. (Phase 3)
- **API8 Security Misconfiguration:** Fail-closed config, security headers, disabled debug/docs options in prod. (Implemented P0)
- **API9 Improper Inventory:** Versioned `/api/v1` prefix, OpenAPI schema contract checks. (Started P0)
- **API10 Unsafe Consumption of APIs:** All external API/MCP responses validated, size-capped, and treated as untrusted data. (Phase 3)

### 3.3 OWASP Top 10 for LLM & Agentic Applications
- **LLM01 Prompt Injection (Direct & Indirect):** Structural separation of system policy vs. untrusted data; programmatic enforcement outside the LLM.
- **LLM02 Sensitive Information Disclosure:** Pre-LLM context allowlist + secret/PII scrubber; tenant-scoped retrieval.
- **LLM03 Supply Chain:** Pinned model identifiers/hashes where supported, vetted MCP servers.
- **LLM04 Data & Model Poisoning:** Provenance tracking on memory and retrieved records.
- **LLM05 Improper Output Handling:** Schema validation, contextual escaping, zero direct HTML/SQL/shell execution of model output.
- **LLM06 Excessive Agency:** Least-privilege tool grants, read-only default, bound human approval for irreversible actions, budget/recursion limits.
- **LLM07 System Prompt Leakage:** No secrets or authorization rules hidden only in system prompts.
- **LLM08 Vector/Embedding Weaknesses (if RAG added):** Tenant-isolated namespaces, metadata verification, content sanitization.
- **LLM10 Unbounded Consumption:** Token, cost, latency, VRAM, concurrency, and retry caps.

---

## 4. Phase 0–1 Implemented & Verified Security Baseline

Only items below are currently implemented in code and tested locally:
- Fail-closed `Settings` validation (`prod` rejects `debug=True`, wildcard CORS, non-HTTPS non-loopback CORS origins, short/low-entropy/placeholder/reused `SECRET_KEY` & `APPROVAL_HMAC_KEY`, `ALLOW_TEST_PROVIDERS=True`, and `ENABLE_CODE_EXECUTION_SANDBOX=True`).
- Pure-ASGI `ZeroTrustRequestGuardMiddleware`: strict HTTP security headers (plus HSTS in `prod`) on every response including errors, CRLF/injection-safe `X-Correlation-ID` sanitization, negative/invalid `Content-Length` rejection (`400`), and **streaming byte-counted body limit (`413`) blocking chunked/headerless bypasses**.
- Structured JSON log formatter with cycle-safe recursive secret/credential redaction (`Bearer`, `Basic`, `sk-`, `ghp_`/`github_pat_`, `AKIA`, Postgres/Redis DSNs, URL query secrets, inline `password=`/`token=`/`secret=`/`api_key=`, sets/mappings, and exception tracebacks).
- Safe error envelope masking unexpected exception details in non-debug mode.
- Strict Pydantic v2 DTOs (`extra="forbid"`, bounded strings/collections, side-effect classification enum).
- Hardened DAG structural validator enforcing `max_nodes`, `max_edges`, `max_depth`, `max_spec_branches`, deterministic ordering, no intra-spec-group dependencies, and no mutating/external side effects inside speculation groups.
- State-machine enforcement blocking `LOCAL_DB_MUTATION`, `REVERSIBLE_EXTERNAL`, and `IRREVERSIBLE_EXTERNAL` outside active states and requiring bound approval for irreversible external actions.
- Production guard `ensure_test_fixtures_allowed()` preventing deterministic test providers/tools from executing when `APP_ENV=prod` or `ALLOW_TEST_PROVIDERS=false`.
- Non-root, `cap_drop: [ALL]`, `no-new-privileges`, `pids` and memory/CPU-bounded container & Compose baseline (DB/Redis isolated to `internal: true` network).

---

## 5. Secrets Management & Incident Response Policy

### Secrets
- Never commit `.env`, API keys, private keys, or DB credentials to Git.
- Local dev uses `.env` copied from `.env.example` (git-ignored).
- Production uses Docker secrets / vault-injected environment variables with rotation schedule.
- Any leaked credential is treated as compromised: revoke immediately, rotate, purge from git history if needed, and audit affected logs.

### Vulnerability Reporting & Patching
- Record suspected vulnerabilities privately (do not open public issues with exploit payloads against live deployments).
- Severity triage: Critical/High block releases and merges; remediate immediately or apply documented compensating control with owner acceptance.
- Dependency updates reviewed via `pip-audit` and `npm audit` on every CI run and before each release gate.

### Phase 2 Closure & Phase 3 Implemented Security Controls (Verified 2026-12-20)
- **Container remediation (`api` & `worker`):** Migrated `backend/Dockerfile` to `python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc` (`63 MB`, `127 packages`) and uninstalled `setuptools`/`wheel`/`pip` from `/opt/venv` — eliminating both `CVE-2025-47273` (`setuptools`) and the Debian Trixie Perl CVEs (`2C/1H`). Docker Scout reports **`0C / 0H / 0M / 0L`** on the Alpine runtime image.
- **SBOMs generated:** `docs/sbom/api.spdx.json` (127 pkgs), `docs/sbom/postgres.spdx.json` (66 pkgs), `docs/sbom/redis.spdx.json` (26 pkgs).
- **Hash-pinned lockfiles:** `requirements/runtime.hashed.lock.txt` (`1,378` SHA-256 hashes) and `requirements/dev.hashed.lock.txt` (`2,220` SHA-256 hashes).
- **Auth & API hardening (`security/rate_limit.py`, `api/v1/executions.py`):** Per-IP and per-account distributed rate limiting (Redis with safe local fallback), trusted-proxy CIDR resolution resisting spoofed `X-Forwarded-For`, token revocation store, `Idempotency-Key` SHA-256 payload binding (`409` on mismatch), and live bounded PostgreSQL + Redis readiness checks.
- **Tool Gateway & Zero-Trust Registry (`tools/registry.py`, `tools/gateway.py`):** Centralized policy gate enforcing recursion cap, RBAC, tenant isolation, input/output size caps & schema validation, side-effect restrictions (`INV-02`/`INV-08`), idempotency cache, timeout, output secret redaction, prompt-injection signal detection, admin gate for privileged/external tools, shadowing prevention, SHA-256 schema/metadata fingerprint pinning, and revocation.
- **SSRF & DNS Rebinding Guard (`security/ssrf.py`):** Destination allowlists, scheme/port checks, IPv4/IPv6/mapped loopback/private/link-local/cloud-metadata blocking, DNS-rebinding pinned IP validation, and redirect re-validation.
- **Prompt Injection Framing (`security/prompt_guard.py`):** Control-character stripping, secret scrubbing, injection signal detection, and `<untrusted_data>` framing with tag-breakout neutralization. Security invariants remain enforced programmatically outside the LLM.
- **Cryptographic Bound Human Approvals (`security/approval.py`, `api/v1/approvals.py`):** HMAC-SHA256 binding over `(tenant_id, execution_id, node_id, tool_name, canonical_args_sha256, expiry, nonce)`, separation of duties, expiry, revocation, and atomic single-use conditional consumption.
- **Restricted MCP Adapter (`tools/mcp_adapter.py`):** Allowlisted servers only, rejects poisoned tool descriptions, fingerprint pinning, defaults `READ_ONLY`, server-level revocation; all MCP calls route through the central gateway.
- **Atomic Budgets & Isolated Memory (`budgets/manager.py`, `memory/execution_memory.py`):** `SELECT ... FOR UPDATE` atomic budget reservation/settlement; tenant/execution-isolated expiring redacted memory prohibiting hidden `chain_of_thought`.
- **Static & SAST Scans:** `bandit` (`exit=0`, 0 findings) and `semgrep` (`p/python`, `p/security-audit`, `p/owasp-top-ten`, `exit=0`, 0 findings) across all Phase 3 backend code.

### Residual Risks & Phase 4 Container Remediation (Updated 2026-12-20)
- **PostgreSQL & Redis CVEs — REMEDIATED (`0C / 0H / 0M / 0L` on ALL 4 images):**
  - `agent-engine-postgres:16-hardened` (`infra/postgres/Dockerfile`): replaced Go `gosu` (and `/usr/local/bin/su-exec` symlink to `gosu`) with Alpine's native C `su-exec 0.3-r0` and flattened into `FROM scratch` so `gosu` is absent from every layer. Docker Scout: **`0C / 0H / 0M / 0L`** (`63` pkgs, `118 MB`, down from `4C / 33H`).
  - `agent-engine-redis:8-hardened` (`infra/redis/Dockerfile`): upgraded from `redis:7-alpine` (`1C / 11H`) to digest-pinned `redis:8-alpine@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2` with upgraded Alpine `3.23` `busybox`. Docker Scout: **`0C / 0H / 0M / 0L`** (`31` pkgs, `46 MB`).
  - `api` & `worker` (`backend/Dockerfile`): **`0C / 0H / 0M / 0L`** (`127` pkgs, `63 MB`).
  - `frontend` (`frontend/Dockerfile`, `cgr.dev/chainguard/nginx@sha256:d3a7b97eb956c84b4818456e886afa019629f66b0dee9265ce5fd78c8fbec714`): distroless non-root `uid=65532`, read-only rootfs, `/tmp` tmpfs, `cap_drop: [ALL]`, loopback `127.0.0.1:8080`, strict CSP. Remediated from `1.27-alpine` (`18C/69H`) → `stable-alpine-slim` (`5C/4H`) → **`0C / 0H / 0M / 0L`** (`49` pkgs, `8.8 MB`). SBOM: `docs/sbom/frontend.spdx.json`.
  - **All 5 deployment images (`api`, `worker`, `postgres`, `redis`, `frontend`) report `0C / 0H / 0M / 0L` in Docker Scout.**
  - **Live fault-injection verified:** Redis 8 stop/start (`live=200`, `ready=503` → `ok`), hardened PG 16 backup/restore (`28/28` tables).
  - **Network isolation verified:** Compose `internal: true` blocks container access to host Ollama unless explicitly bridged.
- **Exact Coverage.py report (`reports/coverage.json`):** `90.32%` statements (`4,070/4,506`), **`74.38%` branches (`604/812`)**, **`87.89%` combined** (`104/104` passed).
- **Frontend `npm audit` — REMEDIATED (Prompt 10, 2026-12-22):** Upgraded `vitest@5.1.2`, `@vitest/coverage-v8@5.1.2`, and `jsdom@31.3.0` (`reports/npm_audit_before.json` → `reports/npm_audit_after.json`): **`9` vulnerabilities (`5M / 2H / 2C`) → `0 vulnerabilities`**. Verified post-install of `@playwright/test` and `@axe-core/playwright` (`0 vulnerabilities`).
- **Independent Trivy `v0.77` Container Scan — REMEDIATED (`0 HIGH / 0 CRITICAL` across ALL 4 distinct images):**
  - Pre-patch Trivy flagged Alpine OS packages missed by Docker Scout: `api` (`4H / 6M / 3L / 1U`: `sqlite-libs`, `busybox*`) and `postgres` (`3H / 6M / 3L / 1U`: `busybox*`). `frontend` and `redis` had `0` findings.
  - Added `apk upgrade --no-cache` to `backend/Dockerfile` and `infra/postgres/Dockerfile` and rebuilt/restarted all 5 services.
  - Post-patch Trivy JSON (`reports/trivy_api_patched.json`, `reports/trivy_postgres_patched.json`, `reports/trivy_frontend.json`, `reports/trivy_redis.json`): **`0` vulnerabilities on ALL 4 distinct images**.
  - Post-rebuild Docker Scout (`task-1724`): `api:latest` (`7df42a30e5f0`) **`0C / 0H / 0M / 0L`** (127 pkgs, Health B 78%); `agent-engine-postgres:16-hardened` (`16b4d2d8d344`) **`0C / 0H / 0M / 0L`** (63 pkgs, Health B 72%; entrypoint drops root via `su-exec postgres`). Policy notices for missing SLSA attestations and copyleft packages remain documented.
- **OWASP ZAP Baseline (`ghcr.io/zaproxy/zaproxy:stable`, passive unauthenticated baseline only):**
  - `http://api:8000/openapi.json` (`59` URLs): **`FAIL-NEW: 0 | PASS: 65 | WARN-NEW: 3`** (`Non-Storable Content`, `Auth Request Identified`, `CORP`).
  - `http://frontend:8080` (`9` URLs): initial `FAIL-NEW: 0 | PASS: 63 | WARN-NEW: 5`; after adding `Permissions-Policy`, `Cross-Origin-Resource-Policy: same-origin`, `base-uri 'self'; form-action 'self'` to `frontend/nginx.conf`, re-scan improved to **`FAIL-NEW: 0 | PASS: 64 | WARN-NEW: 4`**.
- **Prompt 11 Image Mapping & Re-Scan (2026-12-22):**
  - Rebuilt `api` (`80bce7b67a61`), `worker` (`03ef0da16402`, identical Dockerfile/deps), and `frontend` (`0bf9e7765337`). `postgres` (`16b4d2d8d344`) and `redis` (`ff30ce5c6092`) unchanged.
  - Trivy re-scan: `reports/trivy_api_p11.json` (**`0` vulnerabilities**), `reports/trivy_frontend_p11.json` (**`0` vulnerabilities**). `npm audit` post-P11 (`reports/npm_audit_prompt11.json`): **`0` vulnerabilities**.
  - Passive ZAP warnings disposition (7 total across API `3` + frontend `4`): non-blocking informational/hardening notices (`Non-Storable Content`, `Auth Request Identified`, `Cross-Origin-Resource-Policy`, CSP directives); no `FAIL-NEW` findings.
  - **Active Authenticated OWASP ZAP DAST (`reports/zap_active_auth_summary.json`, 2026-12-23):** Scanned **`133` URLs** (`56` OpenAPI endpoints) with ephemeral synthetic JWT (`ZAP_AUTH_HEADER`): **`FAIL-NEW: 0 | PASS: 118 | WARN-NEW: 3`** (all SQLi/XSS/CMDi/SSRF/PathTraversal/SSTI/XXE/Log4Shell/Spring4Shell/CRLF/React2Shell rules **PASS**!). Remediated all 3 warnings: strict `Query(pattern=...)` blocking `%00` (`422` instead of `500`) in `approvals.py` & `executions.py`, and `Cross-Origin-Resource-Policy: same-origin` in `main.py` (`tests/api/test_zap_dast_regressions.py` PASS).
  - Diagnostic report `reports/prompt11_diagnostic_before_fix.json` had its ephemeral test JWT redacted prior to commit/archival.
- **Public `/metrics` Finding (Prompt 8 Audit):** `/metrics` is currently unauthenticated for local Prometheus scraping (`127.0.0.1:8080/metrics`). Restrict to internal monitoring network or bearer auth before any internet-facing deployment.
- **Remaining open security/QA items:** Active authenticated OWASP ZAP DAST, non-critical axe contrast/landmark polish (`0` critical), remote GitHub Actions CI, and lifting remaining `19` backend critical modules toward `95%` branch coverage (and Vitest v5's stricter v8 branch counter from `76.17%` toward `85%`).
