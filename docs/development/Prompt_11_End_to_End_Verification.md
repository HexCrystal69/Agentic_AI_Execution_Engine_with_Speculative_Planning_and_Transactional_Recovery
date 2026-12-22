# Prompt 11 — End-to-End Browser-to-Worker Trace, A11y/Coverage Closure & Live 300-Trial Benchmark

Continue the Agentic AI Execution Engine from the current local working tree. The latest reported commit is `23569a5`, following `e077f13`. Read `AGENTS.md`, the continuation notes, Prompt 10, the evidence index and the relevant architecture decisions. Preserve later work. Save these instructions under `docs/development/` once.

The first deliverable is a passing Playwright test of one browser request across the actual deployed system. The previous report combined separate tests for components. The acceptance test below must join them with real identifiers. Start by writing and running this test against the current application. Only then make the minimal fixes it exposes. Keep diagnostic failures in the verification record.

Use an isolated local Compose project, synthetic users and disposable test data. Inspect resolved volumes, queues, ports and project names before starting. Keep user data, unrelated services, local Git changes and existing volumes intact. Preserve the private worker network, the existing local `qwen3:8b` model and the single inference slot. Do not publish, push, tag, spend money, install software globally or download additional models.

## 1. Prove the complete journey
Review the existing Playwright spec, UI submission handlers, planning and execution endpoints, Celery task entry point, tool gateway, commit coordinator and event stream. Reuse existing infrastructure. Use a dedicated test such as `frontend/e2e/live-workflow.spec.ts` and an isolated account. Use separate test fixtures to set up data and sign-in privileges only.
1. Prepare a tiny dataset with identifiers A, B, C, D and amounts 10, null, 0 and 25. Use a fresh dataset identifier per run. An independent assertion must expect four rows, one missing amount and B as the only missing ID. Zero counts as present.
2. Use a clean Chromium context, sign in through the deployed frontend, select the fixture and submit a natural-language request to identify missing amounts. Capture the real response to the authenticated planning request. Correlate it with an actual Ollama request, model name, validated plan revision and durable workflow version. Verify planning alone creates no tool effects.
3. Inspect the generated DAG and explicitly start the saved version from the UI. Verify the execution references that exact version. Capture the execution ID from the API response triggered by the browser.
4. Establish actual dispatch across the broker. Capture the Celery task ID from dispatch and the same task ID at the separate worker. Verify eager execution is disabled. Link the worker identity and attempt to the execution, authorized gateway call, durable result and final PostgreSQL commit. A ping establishes availability only.
5. Observe the authenticated SSE event in the UI for that same execution. Assert the rendered result and the persisted result independently against the fixture. Reload the browser and verify the same result without a new execution.
6. Repeat with a changed fixture, moving the missing amount to D and setting B to zero. The output must change to D. This guards against cached or hardcoded answers.
7. Exercise reconnect and event replay on a controlled longer run. Check duplicate events do not duplicate visible results and a second test tenant cannot access the stream. Verify cancellation and retry behavior using authorized test accounts.

No mocked network responses, fake providers, precomputed results, browser-side test shortcuts, synchronous worker fallbacks or direct database writes to manufacture execution state. Read-only database evidence is allowed. If a UI control bypasses the intended backend, trace it and fix the production integration. Preserve normal authentication, authorization and approval boundaries.

## Evidence to retain
For each fixture, export a small sanitized JSON record with fields across Browser/planner, Dispatch, Worker/tool, Persistence, Client, and Provenance. Save a screenshot of the generated plan and the final result. Exclude credentials, session state, headers, cookies and raw browser traces from the review archive.

## 2. Finish the existing test and accessibility work
- Re-run the full backend suite with greenlet-aware coverage (`>=85%` overall, `>=95%` critical).
- Measure Vitest v5 coverage across application code including untested files (`>=85%` targets: `346/406` stmts, `311/365` lines, `236/277` branches — recalculate if code changes).
- Address the reported 15 serious axe findings and 4 moderate findings on login and overview; re-run axe and keyboard nav, capture updated desktop/mobile screenshots.
- Reconcile the 7 previous demonstrations with browser evidence.

## 3. Resolve evidence and research gaps
1. Determine which code produced the 50 trial rows in `prompt10_live_ollama_5policy_bench.py`; test that every recorded policy invokes its own implementation; record requested/effective policy and fallback reason; re-run affected measurements from the corrected harness preserving old rows separately.
2. Report the shared-plan, instant-tool pilot as execution overhead; investigate `202.60 ms` adaptive median vs `56.34 ms` parallel; avoid tuning thresholds on the evaluation dataset.
3. Complete the original live experiment: 5 policies × 2 workloads × 30 measured trials = 300 measured trials excluding warm-ups; real local inference per full objective-to-result trial; resumable trial ledger.
4. Measure request-to-result, planning, queue, execution, commit, cleanup separately; preserve cancelled-branch costs; retain Prompt 9 slow-alternative result as a separate fixed-plan experiment.
5. Run a bounded sustained load/soak test using actual workflow and SSE path; separate request throughput from successful completions; keep load testing and benchmarking in separate time windows.

## 4. Verify the tested build and return evidence
- Review the 7 passive ZAP warnings by rule, affected surface and disposition; keep `/metrics` restricted to intended monitoring boundary.
- Verify all 5 deployed services map to scanned image IDs; recheck changed images, frontend lockfile, npm audit.
- Re-run affected recovery scripts after edits; verify worker termination during speculative attempt and resume from disposable restored DB.
- Record source revision, clean/dirty state, commands, exit codes, timestamps, evidence paths; create verified local commits.
- Update evidence index & traceability matrix; store sanitized `phase6_prompt11_evidence.zip` outside the source tree; preserve Prompt 10 archive.
- Keep Phase 7 academic drafts current; remote CI deferred; stop for review before publishing, tagging or declaring a release.
