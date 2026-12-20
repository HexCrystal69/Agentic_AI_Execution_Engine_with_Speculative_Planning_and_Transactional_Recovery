# ADR-0005: Zero-Trust Security Model and Cryptographic Approval Binding

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
LLM agents process untrusted user prompts, retrieved documents, web pages, and MCP tool outputs. Relying on system prompts to prevent unauthorized actions or prompt injection is fundamentally insecure (confused deputy problem).

## Decision
1. Enforce all authorization, tenant isolation, RBAC, SSRF checks, argument schemas, budgets, and tool permissions **programmatically** outside the LLM.
2. Treat all LLM outputs, tool outputs, and retrieved documents as untrusted data.
3. Require explicit human approval for `IRREVERSIBLE_EXTERNAL` (and policy-flagged high-impact) operations. Bind every approval via HMAC-SHA256 + DB unique consumption to the exact canonicalized `(tenant_id, execution_id, node_id, tool_name, args_sha256, requester_id, expires_at)`. Any post-approval argument mutation or replay fails closed.
4. Disable arbitrary code execution by default. Any future sandboxed code runner must use strict isolation (no host mounts, no Docker socket, restricted egress, CPU/RAM/time quotas, no prod secrets).

## Consequences
- Positive: Strong defense against prompt injection, TOCTOU approval tampering, and excessive agency.
- Negative: Higher UX friction for irreversible actions; mitigated by clear approval UI showing exact bound arguments.
