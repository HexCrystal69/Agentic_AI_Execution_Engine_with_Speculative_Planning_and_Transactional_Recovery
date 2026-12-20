# Benchmark Methodology & Results

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Last Updated:** 2026-12-20 (Phase 2 Baselines + Phase 3 `n=30` Deterministic + Phase 4 Speculative Real-PG Benchmarks)

---

## 1. Phase 6 Live Measured Ollama `qwen3:8b` Planning Benchmark (RTX 5070 Ti)

- **Command:** `LIVE_TRIALS=10 python benchmarks/phase6_live_ollama_bench.py` (real `qwen3:8b` over `http://host.docker.internal:11434`, `1` warm-up excluded)
- **Raw Output:** `benchmarks/raw/phase6_live_ollama_plan.jsonl`
- **Category:** **MEASURED LIVE LLM INFERENCE** (separate from modeled & deterministic suites)

| Benchmark | Warm-up | Trials | Valid Plan Rate | Mean (ms) | Median (ms) | p95 (ms) | 95% CI (± ms) | Mean Tokens | Est. Cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `live_ollama_qwen3_8b_2node_plan` | 1 | 10 | **1.00 (10/10)** | 1069.16 | 1066.87 | 1095.34 | ±9.94 | 370.0 | `$0.00` |

**Live Break-Even Insight:** Real `qwen3:8b` planning latency (`~1,069 ms`) is **~9× larger** than the measured durable PostgreSQL commit overhead (`~120 ms` in Section 3), confirming that speculative execution clears the break-even threshold for real LLM-backed steps.

### Live Proxied API Load Probe (`n=30`, Chainguard Nginx → FastAPI → PG 16 + Redis 8)
- `GET http://127.0.0.1:8080/health/ready`: **`p50=11.17 ms`**, **`p95=12.52 ms`**, **`p99=81.19 ms`**, `max=81.19 ms`.

---

## 2. Phase 4 Fair 5-Policy Comparison & 7-Variant Ablations (`n=30` Each)

- **Category:** **MEASURED SCHEDULING OVERHEAD (`n=30`) + MODELED E2E LATENCY** *(NOT claimed as live runtime E2E execution — explicitly labeled per Phase 6 audit).*

- **Command:** `python benchmarks/phase4_fair_and_ablations.py`
- **Raw Output:** `benchmarks/raw/phase4_fair_policies.jsonl` (`30` rows), `benchmarks/raw/phase4_ablations.jsonl` (`7` rows)
- **Methodology Note:** All 5 policies evaluated with identical `120 ms` control-plane commit overhead and identical candidates (`b1`, duplicate `b2_dup`, alternative `b3_alt`). Modeled E2E reflects scheduling decisions with measured `n=30` scheduling overhead (`5` warm-up runs excluded).

| Policy | Tier (ms) | Conflict | Budget | Conf | Admitted | Wasted Cost | Modeled E2E (ms) | Beneficial |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `sequential` / `parallel` | 50 | 0.05 | 50 | 0.80 | 0.0 | 0.0 | 200.0 | baseline |
| `speculative_fixed` | 50 | 0.05 | 50 | 0.80 | 3.0 | 14.0 | 173.9 | true |
| `speculative_adaptive` | 50 | 0.05 | 50 | 0.80 | **0.0** | **0.0** | 200.0 | false (auto-skip) |
| `speculative_fixed` | 1500 | 0.05 | 50 | 0.80 | 3.0 | 14.0 | 1737.0 | true |
| `speculative_adaptive` | 1500 | 0.05 | 50 | 0.80 | **2.0** | **8.0** | 1782.6 | true (-43% waste) |
| `speculative_confidence` | 1500 | 0.05 | 10 | 0.35 | 0.0 | 0.0 | 2520.0 | false |
| `speculative_adaptive` | 1500 | 0.05 | 10 | 0.35 | **1.0** | **0.0** | **1987.8** | true |

**Ablation Key Finding (`1500 ms`, conflict `0.15`, budget `30.0`, conf `0.75`, `n=30`):** `full_adaptive` admits `2.0` branches (`wasted_cost=8.0`), while **`no_deduplication`** admits `3.0` branches (`wasted_cost=14.0`, **+75% wasted computation**).

---

## 2. Phase 4 Real-PostgreSQL Speculative Execution & OCC Benchmarks

- **Command:** `BENCHMARK_TRIALS=10 python benchmarks/phase4_benchmarks.py` (inside `agent-engine-dev:local` connected to `agent-engine-postgres:16-hardened`)
- **Raw Output File:** `benchmarks/raw/phase4_speculative.jsonl`

| Benchmark | Trials | Mean (ms) | Median (ms) | p95 (ms) | Extra Metrics |
|---|---:|---:|---:|---:|---|
| `occ_conflict_check_4key` | 50 | 0.0022 | 0.0021 | 0.0031 | Pure Python OCC check |
| `sequential_fallback_40_plus_60ms` | 10 | 100.5131 | 100.4963 | 100.6923 | Non-speculative sleep baseline (no DB tx) |
| `speculative_parallel_pg_commit` | 10 | 224.2775 | 185.6073 | 442.3782 | `speculation_success_rate=1.0`, `mean_wasted_cost=4.0` (includes full PG attempt/lease/branch/OCC/outbox commit!) |

> **Honest Trade-Off Finding:** For very short `40–60 ms` simulated tasks, durable PostgreSQL lease/branch/OCC commit transaction overhead (~120 ms) **exceeds** the `40 ms` saved by executing branches in parallel. Speculative execution produces net latency wins when branch execution latency significantly exceeds control-plane commit overhead (e.g., `1–5 s` local LLM inference or slow external APIs).

---

## 2. Phase 3 Deterministic Benchmarks (`n=30`, 5 Warm-Up Runs)

- **Command:** `python benchmarks/phase3_benchmarks.py` (inside `agent-engine-dev:local`, Python `3.12.16`)
- **Raw Output File:** `benchmarks/raw/phase3_deterministic.jsonl`
- **Separation Note:** Deterministic control-plane overhead benchmarks below are strictly separated from live LLM inference timings.

| Benchmark | Warm-up | Trials | Mean (ms) | Median (ms) | p95 (ms) | Stdev (ms) | 95% CI (± ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `plan_validation_4node` | 5 | 30 | 0.0076 | 0.0076 | 0.0087 | 0.0003 | ±0.0001 |
| `tool_gateway_readonly_overhead` | 5 | 30 | 0.0522 | 0.0448 | 0.1067 | 0.0250 | ±0.0089 |
| `ssrf_url_validation` | 5 | 30 | 0.0060 | 0.0060 | 0.0067 | 0.0003 | ±0.0001 |

### Live Ollama Smoke Test (Single Trial — Separate from Deterministic Suite)
- **Hardware:** NVIDIA GeForce RTX 5070 Ti (16 GB VRAM), Ollama `0.24.0`, model `qwen3:8b` (`Q4_K_M`, 100% GPU offload).
- **Result:** `available=True`, structured JSON `parsed={'status': 'ok', 'model': 'qwen3:8b'}`, `latency_ms=2769.41`, `vram_gb=10.68`, `estimated_cost_usd=0.0`.
- **Caveat:** Single smoke measurement (`n=1`); multi-trial live LLM latency/token/valid-plan-rate benchmarks run alongside Phase 4/6 evaluation.

---

## 2. Phase 2 Actual Baseline Results (Real PostgreSQL 16)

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
