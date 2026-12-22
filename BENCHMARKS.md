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

**Corrected Research Note (Prompt 8 Audit):** The `~1,069 ms` average above measures **local Ollama `qwen3:8b` plan generation only** (`10/10` valid plans). It does **NOT** establish a speculative execution speedup or break-even threshold: (1) planning may be a shared stage across all five execution policies, and (2) the earlier `~120 ms` commit-overhead estimate came from unlike workloads. Actual matched, paired, live 5-policy runtime comparisons are required before claiming any break-even point or speedup.

### Live Proxied API Health-Check Probe (`n=30`, Chainguard Nginx → FastAPI → PG 16 + Redis 8)
- `GET http://127.0.0.1:8080/health/ready`: **`p50=11.17 ms`**, **`p95=12.52 ms`**, **`p99=81.19 ms`**, `max=81.19 ms` *(health check probe only — NOT a workflow load/soak test)*.

---

## 0. Prompt 11 Full Live Ollama `qwen3:8b` 5-Policy x 2-Workload x 30-Trial Experiment (`300/300` Trials)

- **Command:** `P11_TRIALS=30 SOURCE_REV=23569a5+p11 python benchmarks/prompt11_live_300_bench.py` (resumable ledger; real local `qwen3:8b` inference on RTX 5070 Ti for **every full objective-to-result trial**; `1` warm-up excluded; unmodified production thresholds; cyclic counterbalancing).
- **Raw Output:** `benchmarks/raw/prompt11_live_300_trials.jsonl` (`300` rows), `prompt11_live_300_summary.jsonl` (`10` cells), `prompt11_live_300_meta.json`.
- **Category:** **MEASURED LIVE `qwen3:8b` PLANNING + REAL POSTGRESQL EXECUTION** (all 5 policies invoke distinct implementations with explicit `requested_policy`, `effective_policy`, `fallback_reason`, `actually_speculated`, stage timings, and cancelled-branch cost).

| Workload | Policy | Trials | Complete% | Correct% | Spec% | Wasted Cost | Plan Mean (ms) | Exec Mean (ms) | Commit Mean (ms) | Cleanup (ms) | E2E Mean (ms) | E2E Med (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `short_control` | `sequential` | 30 | 100% | 100% | 0% | 0.0 | 691.29 | 73.43 | 58.23 | 0.00 | 818.27 | 812.56 |
| `short_control` | `parallel` | 30 | 100% | 100% | 0% | 0.0 | 693.19 | 72.93 | 57.74 | 0.00 | 820.32 | 808.59 |
| `short_control` | `speculative_fixed` | 30 | 100% | 100% | 100% | 6.0 | 699.29 | 127.27 | 127.28 | 0.00 | 887.14 | 881.46 |
| `short_control` | `speculative_confidence` | 30 | 100% | 100% | 100% | 6.0 | 689.92 | 136.71 | 136.72 | 0.00 | 880.09 | 876.53 |
| `short_control` | **`speculative_adaptive`** | 30 | 100% | 100% | **0%** | **0.0** | 691.89 | **69.85** | **54.65** | 0.00 | **812.58** | **804.19** |
| `competing_alt_strategies` | `sequential` | 30 | 100% | 100% | 0% | 3.2 | 718.53 | 252.04 | 59.56 | 0.00 | 1019.05 | 1025.74 |
| `competing_alt_strategies` | `parallel` | 30 | 100% | 100% | 0% | 3.2 | 717.46 | 252.23 | 59.64 | 0.00 | 1025.76 | 1016.51 |
| `competing_alt_strategies` | `speculative_fixed` | 30 | 100% | 100% | 100% | 6.0 | 720.04 | 173.85 | 173.86 | 0.05 | 946.19 | 925.84 |
| `competing_alt_strategies` | `speculative_confidence` | 30 | 100% | 100% | 100% | 6.0 | 715.36 | 176.40 | 176.41 | 0.05 | 938.73 | 938.59 |
| `competing_alt_strategies` | **`speculative_adaptive`** | 30 | 100% | 100% | **100%** | 6.0 | 710.42 | **177.34** | 177.35 | 0.05 | **939.71** | **928.67** |

**Paired Differences (`parallel - speculative_adaptive`, `n=30` pairs each):**
- **`competing_alt_strategies` (exec):** **`+74.88 ± 22.73 ms`** (`median +78.33 ms`, `p95 +148.21 ms`, strictly positive CI95).
- **`competing_alt_strategies` (full E2E incl. live `qwen3:8b`!):** **`+86.05 ± 29.51 ms`** (`median +85.44 ms`, `p95 +215.48 ms`, strictly positive CI95).
- **`short_control` (exec / E2E):** `+3.09 ± 11.19 ms` / `+7.73 ± 18.29 ms` (statistically neutral vs `parallel`, while **auto-skipping speculation with `0.0` wasted cost** vs `6.0` for `speculative_fixed`/`speculative_confidence`!).
- **Honest Interpretation:** On `competing_alt_strategies`, all three speculative policies win latency equally (~`939–946 ms` vs `1,026 ms` `parallel`). What distinguishes `speculative_adaptive` is **both** winning latency on competing slow alternatives **and** eliminating wasted speculation cost on short tasks.

*(Note on Prompt 10 `prompt10_live_ollama_5policy_bench.py`: the 50 old rows are preserved separately as an instant-stub overhead pilot — `speculative_adaptive` actually speculated with 2x DB branch writes vs 1x non-speculative write on an instant tool, explaining `202.60 ms` vs `56.34 ms`.)*

---

## 1.0 Prompt 10 Live Ollama `qwen3:8b` 5-Policy Benchmark & Correctness Equivalence (`50/50` Trials)

- **Command:** `python benchmarks/prompt10_live_ollama_5policy_bench.py` (warmed `qwen3:8b` with `keep_alive: "10m"` over RTX 5070 Ti; `1` warm-up excluded; `10` live-generated plans × `5` counterbalanced execution policies = **`50` trials**).
- **Raw Output:** `benchmarks/raw/prompt10_live_ollama_5policy_trials.jsonl` & `benchmarks/raw/prompt10_live_ollama_5policy_summary.jsonl`.
- **Category:** **MEASURED LIVE `qwen3:8b` PLANNING + REAL POSTGRESQL 5-POLICY EXECUTION** *(planning stage shared across all 5 policies; execution uses an identical deterministic `read_only` contract across policies).*

| Policy | Trials | Valid Rate | Correctness Equiv. | Shared Plan Mean ± CI95 (ms) | Exec Mean (ms) | Exec Median (ms) | Exec p95 (ms) | End-to-End Mean (ms) | End-to-End Median (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential` | 10 | **1.00** | **1.00** | 1088.85 ± 26.82 | 172.82 | 53.27 | 1078.34 | 1261.67 | 1124.28 |
| `parallel` | 10 | **1.00** | **1.00** | 1088.85 ± 26.82 | 102.81 | 56.34 | 269.22 | 1191.65 | 1190.99 |
| `speculative_fixed` | 10 | **1.00** | **1.00** | 1088.85 ± 26.82 | 178.99 | 130.06 | 418.15 | 1267.83 | 1226.82 |
| `speculative_confidence` | 10 | **1.00** | **1.00** | 1088.85 ± 26.82 | 164.32 | 124.72 | 406.40 | 1253.17 | 1229.71 |
| `speculative_adaptive` | 10 | **1.00** | **1.00** | 1088.85 ± 26.82 | 226.30 | 202.60 | 532.77 | 1315.15 | 1302.18 |

**Key Findings:**
- **Correctness Equivalence:** `50/50` (`100%`) across all five policies produced identical validated committed outputs.
- **Honest Performance Interpretation:** For an **instant** deterministic `read_only` stub, speculative DB branch coordination overhead (`124–203 ms` med) exceeds the non-speculative path (`53–56 ms` med). Speculation delivers its statistically significant speedup when **slow competing alternatives** dominate branch latency, as demonstrated in the Prompt 9 `competing_alt_slow` suite (`+120.63 ± 18.35 ms`, `favors_adaptive: true`).
- **Cold-start Note:** Ollama `qwen3:8b` unloads after ~5 min idle TTL, causing cold reload > `60s` (`LLMTimeoutError` enforced cleanly); pre-warming with `keep_alive: "10m"` yields `1,072.64 ms` median planning latency.

---

## 1A. Prompt 9 Safe `FIRST_COMPLETED` Early-Commit ON/OFF Benchmark (`n=30` Pairs × 3 Workloads × 7 Configs = 630 Real PostgreSQL Trials)

- **Command:** `SOURCE_REV=6b39fbd python benchmarks/prompt9_early_commit_bench.py` (Prompt 8 raw `450` trials preserved completely untouched).
- **Raw Output:** `benchmarks/raw/prompt9_early_commit_trials.jsonl` (`630` rows) & `prompt9_early_commit_summary.jsonl` (`27` rows).
- **Category:** **MEASURED FIXED-PLAN SCHEDULER + REAL POSTGRESQL DURABLE COMMIT** (`early_commit=False` `ranked_best` vs `early_commit=True` `first_eligible`; disaggregated `speculation_waste_cost` vs `failed_work_cost`!).

| Workload | Config | Pairs | Valid% | Mean Commit (ms) | Median (ms) | p95 (ms) | 95% CI (± ms) | Spec Waste | Failed Work Cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `competing_alt_slow` (160/60 ms) | `sequential` | 30 | 100% | 312.15 | 307.80 | 406.93 | ±17.16 | 0.0 | 3.0 |
| `competing_alt_slow` (160/60 ms) | `parallel` (primary) | 30 | 100% | 308.57 | 307.73 | 373.50 | ±16.92 | 0.0 | 3.0 |
| `competing_alt_slow` (160/60 ms) | `speculative_fixed_ranked` | 30 | 100% | 291.35 | 268.83 | 402.42 | ±28.30 | 6.0 | 0.0 |
| `competing_alt_slow` (160/60 ms) | `speculative_fixed_early` | 30 | 100% | **186.06** | **170.57** | **261.34** | **±13.00** | 6.0 | 0.0 |
| `competing_alt_slow` (160/60 ms) | `speculative_confidence_early` | 30 | 100% | 198.04 | 179.19 | 365.12 | ±22.46 | 6.0 | 0.0 |
| `competing_alt_slow` (160/60 ms) | `speculative_adaptive_ranked` | 30 | 100% | 287.59 | 278.65 | 329.23 | ±12.58 | 6.0 | 0.0 |
| `competing_alt_slow` (160/60 ms) | **`speculative_adaptive_early`** | 30 | 100% | **187.94** | **175.05** | **263.68** | **±14.19** | 6.0 | 0.0 |
| `skip_short_task` (15/15 ms) | `parallel` | 30 | 100% | 129.30 | 119.64 | 190.37 | ±12.32 | 0.0 | 0.0 |
| `skip_short_task` (15/15 ms) | `speculative_fixed_early` | 30 | 100% | 138.67 | 119.74 | 185.88 | ±25.11 | 6.0 | 0.0 |
| `skip_short_task` (15/15 ms) | **`speculative_adaptive_ranked`** | 30 | 100% | **117.37** | **108.67** | **160.20** | **±7.14** | **0.0** | 0.0 |
| `skip_short_task` (15/15 ms) | `speculative_adaptive_early` | 30 | 100% | 122.90 | 108.85 | 185.95 | ±17.70 | **0.0** | 0.0 |
| `tight_budget_low_conf` | ALL 7 configs | 30 | 100% | 290–306 | 261–279 | 405–511 | ±26–36 | **0.0** | **1.6** |

**Key Paired Differences (`parallel - adaptive`, `n=30/30` pairs, `0` timeouts):**
- **`competing_alt_slow` (`first_eligible` early commit ON):** **`+120.63 ± 18.35 ms`** (`median +116.15 ms`, `p95 +190.25 ms`, **`favors_adaptive: true`** — **1.64× faster mean / 1.76× faster median!** Cleanup drain overhead = `0.05 ms`).
- **`competing_alt_slow` (`ranked_best` early commit OFF):** **`+20.98 ± 15.76 ms`** (`median +14.41 ms`, **`favors_adaptive: true`**). Turning early commit ON saved **`~100 ms` (`287.59 → 187.94 ms`)** directly via safe `FIRST_COMPLETED` commitment!
- **`skip_short_task`:** `speculative_adaptive` automatically skipped speculation (**`0.0` speculation waste** vs `6.0` for fixed/confidence); `parallel - adaptive_ranked = +11.93 ± 10.14 ms` (`favors_adaptive: true`), `parallel - adaptive_early = +6.40 ± 12.56 ms` (neutral).
- **`tight_budget_low_conf`:** All speculative policies fell back cleanly to `parallel` (**`0.0` speculation waste**, `1.6` ordinary failed work cost — confirming Prompt 8's `1.4` units were ordinary fallback failures, NOT speculation waste!).

---

## 1B. Prompt 8 Matched, Paired, Counterbalanced 5-Policy REAL PostgreSQL Benchmark (`n=30` Pairs × 3 Workloads = 450 Trials)

- **Command:** `python benchmarks/prompt8_matched_5policy_bench.py` (real isolated PostgreSQL `Workflow`/`Task`/`Attempt`/`Lease`/`SpeculationBranch`/`OCC`/`Outbox` rows per trial; `3` warm-ups excluded; cyclic policy counterbalancing; resumable JSONL).
- **Raw Output:** `benchmarks/raw/prompt8_matched_5policy_trials.jsonl` (`450` rows) & `benchmarks/raw/prompt8_matched_5policy_summary.jsonl` (`18` rows).
- **Category:** **MEASURED FIXED-PLAN SCHEDULER + REAL POSTGRESQL DURABLE COMMIT** *(excludes shared planning time so savings are never misattributed to speculation).*
- **Primary Comparator:** `parallel` (`paired_diff = parallel_ms - adaptive_ms`; positive favors `speculative_adaptive`).

| Workload | Policy | Pairs | Valid% | Mean (ms) | Median (ms) | p95 (ms) | 95% CI (± ms) | Mean Wasted Cost | Conflicts |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `competing_alt_slow` (160/60 ms) | `sequential` | 30 | 100% | 282.00 | 275.66 | 335.93 | ±11.10 | 2.2 | 0 |
| `competing_alt_slow` (160/60 ms) | `parallel` | 30 | 100% | 282.70 | 266.71 | 333.94 | ±10.93 | 2.2 | 0 |
| `competing_alt_slow` (160/60 ms) | `speculative_fixed` | 30 | 100% | 282.89 | 273.52 | 407.16 | ±15.75 | 6.0 | 0 |
| `competing_alt_slow` (160/60 ms) | `speculative_confidence` | 30 | 100% | 279.83 | 263.37 | 329.37 | ±19.89 | 6.0 | 0 |
| `competing_alt_slow` (160/60 ms) | `speculative_adaptive` | 30 | 100% | 281.33 | 267.38 | 425.08 | ±15.55 | 6.0 | 0 |
| `skip_short_task` (15/15 ms) | `sequential` | 30 | 100% | 122.45 | 109.78 | 241.21 | ±14.25 | 0.0 | 0 |
| `skip_short_task` (15/15 ms) | `parallel` | 30 | 100% | 109.73 | 108.70 | 123.90 | ±3.83 | 0.0 | 0 |
| `skip_short_task` (15/15 ms) | `speculative_fixed` | 30 | 100% | 123.88 | 117.11 | 212.78 | ±11.67 | 6.0 | 0 |
| `skip_short_task` (15/15 ms) | `speculative_confidence` | 30 | 100% | 126.94 | 119.05 | 263.28 | ±15.19 | 6.0 | 0 |
| `skip_short_task` (15/15 ms) | `speculative_adaptive` | 30 | 100% | **106.60** | **108.05** | 130.64 | ±5.31 | **0.0** | 0 |
| `tight_budget_low_conf` (120/55 ms) | `parallel` | 30 | 100% | 297.93 | 260.63 | 641.57 | ±46.03 | 1.4 | 0 |
| `tight_budget_low_conf` (120/55 ms) | `speculative_fixed` | 30 | 100% | 318.94 | 263.42 | 678.54 | ±52.63 | 1.4 | 0 |
| `tight_budget_low_conf` (120/55 ms) | `speculative_confidence` | 30 | 100% | 299.76 | 255.45 | 617.45 | ±43.29 | 1.4 | 0 |
| `tight_budget_low_conf` (120/55 ms) | `speculative_adaptive` | 30 | 100% | 304.10 | 286.70 | 512.92 | ±39.36 | 1.4 | 0 |

**Paired Differences (`parallel - adaptive`, `n=30/30` pairs, `0` timeouts):**
- **`competing_alt_slow`:** mean **`+1.37 ± 18.65 ms`** (`median -0.50 ms`, `p95 +70.45 ms`) → **INCONCLUSIVE** (`favors_adaptive: false`). Current `SpeculativeExecutionRuntime` uses `asyncio.gather()`, waiting for the slow `160 ms` primary branch even after the `60 ms` alternative completes; early winner cancellation (`FIRST_COMPLETED`) is required to capture latency wins here.
- **`skip_short_task`:** mean **`+3.13 ± 4.39 ms`** (`median +0.77 ms`) → **Neutral vs `parallel`, WIN vs naive speculation**: `speculative_adaptive` automatically skipped unnecessary speculation, eliminating **100% of wasted cost (`6.0 → 0.0`)** and saving `~17–20 ms` vs `speculative_fixed`/`speculative_confidence`.
- **`tight_budget_low_conf`:** mean **`-6.17 ± 51.01 ms`** (`median +2.07 ms`) → **Equivalent fallback** (`wasted_cost = 1.4` across all policies).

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
