# Phase 5 Mandatory Requirements — Full-Stack Dashboard, Control & Observability

Persisted from user prompt at commit `47018b2`.

## Stack & Design (C1–C3)
- React, TypeScript (strict), Vite, Tailwind CSS, accessible UI components, React Flow (DAG), TanStack Query, TanStack Table, React Hook Form + Zod, Recharts, Lucide icons, Vitest, React Testing Library, Playwright.
- Pin dependencies & commit lockfile; OpenAPI-aligned TS types.
- Technical, minimalist, high-density enterprise AI infra dashboard; dark & light themes; IBM Plex Mono + clean sans-serif; no fake charts, hardcoded metrics, emoji nav, or excessive gradients.
- Primary navigation (12 pages, permission-aware): Overview, Workflows, AI Planner, Executions, Speculation, Approvals, Recovery, Tool Registry, Benchmarks, Observability, Audit Logs, Settings.

## Auth & Session (C4)
- Login, registration/provisioning, logout, session restore/expiry, refresh-token rotation, protected routes, role-aware nav, tenant display, rate-limit feedback, concurrent refresh handling.
- Never store refresh tokens/secrets in `localStorage` or expose backend secrets in Vite env/bundle. Use HttpOnly cookies + CSRF where compatible or in-memory access token with cookie refresh.

## Core Pages & Features (C5–C17)
- **Overview (C5):** Live operational metrics from real backend; explicit "unavailable" states rather than invented metrics.
- **AI Planner (C6):** Objective entry, model/tool/budget/mode/speculation config, generate via real LLM, review DAG/args/validation/approvals, revise, save immutable version, explicit execute action (no auto-exec, no hidden CoT).
- **Workflow Builder (C7):** React Flow DAG editor with drag/drop, edges, config, auto-layout, zoom/pan, minimap, search, import/export, undo/redo, versions, duplicate; authoritative backend validation; no arbitrary code/SQL/shell expressions.
- **Live Execution Monitor (C8):** DAG + 11 distinct accessible states (labels + icons + color), attempts, timeline, tool records, checkpoints, errors, cancel/retry/recover/emergency-stop with confirmation.
- **Real-Time Streaming (C9):** Authenticated tenant-scoped SSE (`GET /api/v1/executions/{id}/stream`) backed by durable PostgreSQL `execution_events`, `Last-Event-ID` replay, heartbeats, reconnection, bounded client buffer, polling fallback.
- **Speculation Inspector (C10):** Candidate branches, lifecycle, confidence, est vs measured latency/cost, read/write sets, versions, conflicts, winner/losers, cancellation, wasted compute, concise decision summary (no hidden CoT).
- **Approvals Centre (C11):** Queue, history, exact tool/version/args/side-effect/expiry/policy, approve/reject/revoke with confirmation; backend owns HMAC & single-use enforcement.
- **Recovery & Compensation Centre (C12):** Interrupted workflows, checkpoints & integrity, committed vs re-exec tasks, saga progress, uncertain outcomes, resume/retry/compensate/reconcile.
- **Tool Registry (C13):** Tool metadata/fingerprints/schemas/permissions/side effects/MCP approval/revocation (no arbitrary code upload).
- **Benchmarks Dashboard (C14):** Compare all 5 policies + ablations using real JSONL/DB benchmark results, latency distributions, CI, provenance, CSV/JSON export, negative results shown prominently.
- **Observability (C15):** OpenTelemetry traces + Prometheus `/metrics` endpoint, DB/Redis/queue/worker/LLM/GPU/speculation/recovery/security metrics, correlation IDs, optional lightweight local stack, no sensitive high-cardinality labels.
- **Audit Logs (C16):** Searchable paginated tenant-scoped audit trail with secret redaction & permission-controlled export.
- **Settings/Admin (C17):** Server-validated budgets, quotas, policies, models, users/roles with audit logging; no raw secrets.

## Security, A11y, Perf, Docker, Testing & DAST (C18–C26)
- XSS/CSRF/CSP/open-redirect/IDOR/CSV-formula-injection/event-stream-injection defenses; zero `dangerouslySetInnerHTML`.
- WCAG 2.2 AA target: keyboard nav, focus rings, ARIA labels, reduced motion, color-independent statuses, textual DAG alternative, responsive desktop/mobile.
- Code splitting, lazy-loaded heavy views, pagination, bounded buffers, real bundle/load measurements.
- Multi-stage non-root frontend Docker container in `docker-compose.yml` with same-origin API proxy, health check, resource limits, CVE scan.
- Vitest + RTL component/hook/auth tests (`>=85%` coverage target, `>=95%` critical auth/state) + Playwright E2E + axe/a11y checks + OWASP ZAP baseline scan against local isolated deployment.
- Real application screenshots (no mockups).
