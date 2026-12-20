# Benchmark Methodology & Results

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Last Updated:** 2026-12-20 (Phase 2 Sequential vs. Parallel Baselines Executed)

---

## 1. Phase 2 Actual Baseline Results (Real PostgreSQL 16)

- **Command:** `BENCHMARK_TRIALS=3 python benchmarks/phase2_baselines.py` (inside `agent-engine-dev:local` connected to `postgres:16-alpine` on Docker `internal` network)
- **Config:** `max_concurrency=4`, `backoff_base_seconds=0.01`, `trials=3` per workload/mode
- **Raw Output File:** `benchmarks/raw/phase2_baselines.jsonl`
- **Important Caveat:** Small pilot sample (`n=3`, simulated sleep durations `10–100 ms`). Statistical confidence intervals with `n >= 20` and LLM/tool workloads run in Phase 6.

| Workload | Mode | Trials | Median (ms) | Min (ms) | Max (ms) | Committed Rate | Notes |
|---|---|---:|---:|---:|---:|---:|---|
| `linear_4` | sequential | 3 | 804.07 | 781.42 | 924.92 | 1.00 | 4 sequential 40 ms tasks + PG tx overhead |
| `linear_4` | parallel | 3 | 781.55 | 773.94 | 862.39 | 1.00 | No parallelism available — matches sequential |
| `independent_parallel_4` | sequential | 3 | 1043.79 | 973.42 | 1101.83 | 1.00 | 4 × 60 ms tasks serialized |
| `independent_parallel_4` | parallel | 3 | **496.75** | 476.48 | 509.65 | 1.00 | **2.10× faster** than sequential |
| `fan_out_fan_in_6` | sequential | 3 | 1239.18 | 1217.14 | 1316.10 | 1.00 | root + 4 × 60 ms + join serialized |
| `fan_out_fan_in_6` | parallel | 3 | **1054.80** | 840.36 | 1124.84 | 1.00 | ~1.17× faster (DB tx contention dominates tiny 60 ms sleeps) |
| `mixed_duration` | sequential | 3 | 929.55 | 917.65 | 1053.52 | 1.00 | 10 + 100 + 20 + 10 ms serialized |
| `mixed_duration` | parallel | 3 | **669.70** | 591.20 | 701.95 | 1.00 | **1.39× faster** |
| `retried_task` | sequential | 3 | 471.71 | 461.72 | 476.69 | 1.00 | Attempt 1 fails retryably; attempt 2 commits |
| `retried_task` | parallel | 3 | 508.69 | 498.71 | 559.32 | 1.00 | Attempt 1 fails retryably; attempt 2 commits |
| `failed_task` | sequential | 3 | 362.09 | 361.98 | 383.95 | 0.00 | Non-retryable failure dead-lettered; downstream cancelled |
| `failed_task` | parallel | 3 | 562.55 | 398.85 | 629.16 | 0.00 | Non-retryable failure dead-lettered; downstream cancelled |

## 2. Planned Phase 6 Full Benchmark Suite
- Increase trials to `n >= 20` with bootstrap 95% CI, CPU/RAM/GPU/VRAM telemetry, and add **speculative planning**, **full-restart**, **no-tx-recovery**, and **LangGraph** baselines across Demos 1–4.
