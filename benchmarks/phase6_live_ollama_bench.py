"""Real live Ollama qwen3:8b planning benchmark (1 warm-up + n measured trials)."""

from __future__ import annotations

import asyncio
import json
import math
import os
import statistics
import time
from pathlib import Path

from agent_engine.llm.ollama import OllamaProvider
from agent_engine.planner.planner import StructuredDagPlanner
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.registry import ZeroTrustToolRegistry

OUT = Path("benchmarks/raw/phase6_live_ollama_plan.jsonl")


def _write_out(summary: dict[str, object], rows: list[dict[str, object]]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(summary) + "\n")
        for r in rows:
            fh.write(json.dumps(r) + "\n")


async def main() -> None:
    trials = int(os.environ.get("LIVE_TRIALS", "10"))
    provider = OllamaProvider(
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
        model=os.environ.get("OLLAMA_DEFAULT_MODEL", "qwen3:8b"),
    )
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    planner = StructuredDagPlanner(provider=provider, registry=registry, max_replans=1)

    objective = (
        "Create a two-node DAG: 'inspect_1' using 'data.inspect_schema', "
        "then 'check_2' depending on 'inspect_1' using 'data.check_anomalies'. Both read_only."
    )
    # 1 warm-up run (excluded from measured statistics)
    await planner.plan(tenant_id="bench", objective=objective, seed=42)

    latencies: list[float] = []
    tokens: list[int] = []
    accepted = 0
    rows: list[dict[str, object]] = []
    for i in range(trials):
        t0 = time.perf_counter()
        out = await planner.plan(tenant_id="bench", objective=objective, seed=42 + i)
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies.append(ms)
        tokens.append(out.total_tokens)
        if out.accepted:
            accepted += 1
        rows.append(
            {
                "trial": i + 1,
                "model": "qwen3:8b",
                "accepted": out.accepted,
                "revisions": len(out.revisions),
                "latency_ms": ms,
                "total_tokens": out.total_tokens,
            }
        )

    s = sorted(latencies)
    mean = statistics.fmean(latencies)
    stdev = statistics.stdev(latencies) if len(latencies) > 1 else 0.0
    ci95 = 1.96 * (stdev / math.sqrt(len(latencies))) if len(latencies) > 1 else 0.0
    summary = {
        "benchmark": "live_ollama_qwen3_8b_2node_plan",
        "warmup_runs": 1,
        "trials": trials,
        "valid_plan_rate": round(accepted / trials, 4),
        "mean_ms": round(mean, 2),
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(s[min(len(s) - 1, round(0.95 * (len(s) - 1)))], 2),
        "ci95_half_width_ms": round(ci95, 2),
        "mean_tokens": round(statistics.fmean(tokens), 1),
        "estimated_cost_usd": 0.0,
    }
    _write_out(summary, rows)
    print(json.dumps(summary))


if __name__ == "__main__":
    asyncio.run(main())
