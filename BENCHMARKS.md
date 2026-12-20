# Benchmark Methodology & Results

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Status:** Not yet executed — Phase 0 baseline specification only. **Zero benchmark results exist yet.**

---

## 1. Evaluation Principles

- Compare all baselines on **identical workloads, models, budgets, random seeds, and hardware**.
- Report **repeated trials** (target `n >= 20` per workload/configuration) with **median, p50, p95, IQR, and bootstrap 95% confidence intervals**.
- Report **negative results, wasted speculative compute, rollback overhead, and failure modes** honestly.
- Store raw JSONL/CSV outputs, config snapshots, git commit hashes, and plotting scripts in version control under `benchmarks/` (to be created in Phase 2/6).

## 2. Baselines

1. **Sequential:** Single-threaded topological execution, no speculation.
2. **Conventional Parallel (Non-Speculative):** Parallel execution of independent DAG nodes, no speculative alternatives.
3. **Full Workflow Restart:** Parallel execution that restarts from scratch on injected worker crash.
4. **No Transactional Recovery (Isolated Test Harness Only):** Measures state inconsistency/duplicate effects without OCC/fencing/compensation.
5. **External Framework Baseline (e.g., LangGraph):** Equivalent read-only/tool DAG workload implemented with matching model and timeout settings (optional Phase 6 comparison).
6. **Proposed Engine:** Full budget-aware speculative scheduler + OCC commit coordinator + checkpoint recovery + saga compensation.

## 3. Canonical Workloads (Aligned with README Demos 1–4)

- **W1 — Multi-Source Investigation (Read-Only):** Ambiguous query with alternative search/synthesis branches, validation rubric, winner selection (Demo 1).
- **W2 — Data Transformation Pipeline (Fault Injection):** Multi-stage DAG with injected worker crashes at 25%/50%/75% progress to measure checkpoint recovery (Demo 2).
- **W3 — Simulated Multi-Service Transaction:** Reserve -> validate -> authorize -> commit flow with injected partial failure, compensation, human approval, and ambiguous timeout reconciliation (Demo 3).
- **W4 — Adversarial Security Suite:** Direct/indirect prompt injection, poisoned tool output, unauthorized tool call, approval arg tampering, and SSRF attempts (Demo 4).

## 4. Metrics

| Category | Metrics |
|---|---|
| Latency & Throughput | End-to-end latency (p50/p95), scheduling overhead, workflow throughput (runs/min) |
| Speculation Efficiency | Speculation hit rate, wasted speculative compute (ms & tokens), early cancellation savings |
| Recovery & Consistency | Recovery time after injected crash, re-execution ratio, rollback/compensation overhead, stale-worker rejection rate, duplicate committed effects, state consistency violations |
| Cost & Resources | Prompt/completion tokens, estimated cost, CPU %, GPU util %, RAM MB, VRAM MB (RTX 5070 Ti) |
| Reliability & Security | Task completion rate, tool execution reliability, unauthorized action block rate, false-positive block rate |

## 5. Results Log

| Run ID | Date | Git SHA | Workload | Baseline | Trials | p50 Latency | p95 Latency | Success Rate | Notes |
|---|---|---|---|---|---:|---:|---:|---:|---|
| *Pending Phase 2/6* | — | — | — | — | — | — | — | — | No benchmarks executed in Phase 0 |
