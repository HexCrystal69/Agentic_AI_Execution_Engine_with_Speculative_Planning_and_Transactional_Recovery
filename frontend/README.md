# Frontend Dashboard (Planned — Phase 5)

The React + TypeScript dashboard will be initialized here in **Phase 5** once the authenticated backend APIs, execution event log, and WebSocket/SSE streams are stable.

## Planned Stack & Security Controls
- React + TypeScript + Vite (use `npm.cmd` on Windows hosts where `npm.ps1` is blocked by execution policy).
- Interactive DAG visualization with live node states and speculative branches.
- Approval, cancellation, retry, and reconciliation controls (server-side RBAC enforced).
- Strict safe rendering of untrusted LLM/tool outputs (no `dangerouslySetInnerHTML`, strict CSP).
- Accessible keyboard navigation, responsive states, loading/error/empty states.
- Playwright E2E and accessibility tests.
