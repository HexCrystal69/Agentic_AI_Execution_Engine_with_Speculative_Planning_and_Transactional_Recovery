# ADR-0007: Provider-Independent LLM Interface and Deterministic Testing

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Tightly coupling the execution engine to a single LLM SDK or paid cloud API violates portability, increases cost risk, prevents fair academic benchmarking, and breaks deterministic CI testing.

## Decision
1. Define a minimal `LLMProvider` protocol in `agent_engine.llm` covering structured JSON output generation, capability flags (structured output, tool calling, context window), token/cost accounting, and timeout/error normalization.
2. Provide production adapters for:
   - **Local Ollama** (primary zero-cost GPU inference on RTX 5070 Ti).
   - **Optional cloud adapters** (disabled unless explicitly configured by operator).
3. Keep **deterministic mock LLM providers and simulated tools** strictly separated under test/dev/benchmark modules — never silently substituted inside production execution paths.
4. Track `provider`, `model`, `model_version`, `prompt_version`, `seed`, `tokens_in`, `tokens_out`, `latency_ms`, and `estimated_cost` on every call.

## Verified Local Models (RTX 5070 Ti 16 GB VRAM — Ollama 0.24.0)
| Model | Size / Quant | Capabilities | Recommended Role |
|---|---|---|---|
| `qwen3:8b` | 8.2B `Q4_K_M` (5.2 GB) | `completion`, `tools`, `thinking` | Default fast planner / tool caller / speculative branch |
| `qwen3:14b` | 14.8B `Q4_K_M` (9.3 GB) | `completion`, `tools`, `thinking` | Higher-quality validator / verifier |
| `deepseek-r1:14b` | 14.8B `Q4_K_M` (9.0 GB) | `completion`, `thinking` (no `tools`) | Reasoning-only tasks (gated by capability check) |
| `qwen2.5-coder:1.5b-base` | 1.5B `Q4_K_M` (986 MB) | `completion`, `insert` (no `tools`/`thinking`) | Fast completion baseline only |

*(Cloud-tagged entries visible in `ollama list` — `nemotron-3-super:cloud`, `minimax-m3:cloud` — are excluded from default usage to avoid unapproved external/paid calls.)*

## Consequences
- Positive: Reproducible tests/benchmarks, zero mandatory paid API usage, clean apples-to-apples comparisons.
- Negative: Must maintain lowest-common-denominator contract + explicit capability checks for model differences.
