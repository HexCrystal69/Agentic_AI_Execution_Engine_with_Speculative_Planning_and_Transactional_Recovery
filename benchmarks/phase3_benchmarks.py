"""Deterministic Phase 3 benchmark suite (n=30 measured runs + separate warm-up)."""

from __future__ import annotations

import asyncio
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.planner.roles import deterministic_validate_plan
from agent_engine.security.ssrf import validate_outbound_url
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.gateway import GatewayContext, ZeroTrustToolGateway
from agent_engine.tools.registry import ZeroTrustToolRegistry


class _StaticResolver:
    def getaddrinfo(self, host: str, port: int, type: int = 0) -> list[Any]:
        _ = (host, type)
        return [(2, 1, 6, "", ("93.184.216.34", port))]


def _summarize(name: str, samples_ms: list[float], warmup: int) -> dict[str, Any]:
    s = sorted(samples_ms)
    n = len(s)
    mean = statistics.mean(s)
    stdev = statistics.stdev(s) if n > 1 else 0.0
    ci95 = 1.96 * stdev / math.sqrt(n) if n > 1 else 0.0
    p95_idx = min(n - 1, math.ceil(0.95 * n) - 1)
    return {
        "benchmark": name,
        "warmup_runs": warmup,
        "trials": n,
        "mean_ms": round(mean, 4),
        "median_ms": round(statistics.median(s), 4),
        "p95_ms": round(s[p95_idx], 4),
        "stdev_ms": round(stdev, 4),
        "ci95_half_width_ms": round(ci95, 4),
    }


async def run_phase3_benchmarks(*, warmup: int = 5, trials: int = 30) -> list[dict[str, Any]]:
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    gateway = ZeroTrustToolGateway(registry)
    dag = WorkflowDagSpec(
        workflow_name="bench-dag",
        nodes=[
            DagNodeSpec(node_id="n1", tool_name="data.inspect_schema"),
            DagNodeSpec(node_id="n2", tool_name="data.check_anomalies", dependencies=["n1"]),
            DagNodeSpec(node_id="n3", tool_name="research.local_corpus", dependencies=["n1"]),
            DagNodeSpec(node_id="n4", node_type="merge", dependencies=["n2", "n3"]),
        ],
    )
    rows: list[dict[str, Any]] = []

    # 1. Deterministic plan validation overhead.
    for _ in range(warmup):
        deterministic_validate_plan(dag, registry, tenant_id="t1")
    samples: list[float] = []
    for _ in range(trials):
        t0 = time.perf_counter()
        deterministic_validate_plan(dag, registry, tenant_id="t1")
        samples.append((time.perf_counter() - t0) * 1000.0)
    rows.append(_summarize("plan_validation_4node", samples, warmup))

    # 2. Zero-Trust Tool Gateway overhead (read-only local tool).
    ctx = GatewayContext(
        tenant_id="t1",
        actor_id="u1",
        actor_role="operator",
        execution_id="e1",
        attempt_id="a1",
        node_id="n1",
        state=ExecutionState.RUNNING,
    )
    args = {"source_id": "policy_docs", "query": "security"}
    for _ in range(warmup):
        await gateway.execute(ctx=ctx, tool_name="research.local_corpus", raw_arguments=args)
    samples = []
    for _ in range(trials):
        t0 = time.perf_counter()
        await gateway.execute(ctx=ctx, tool_name="research.local_corpus", raw_arguments=args)
        samples.append((time.perf_counter() - t0) * 1000.0)
    rows.append(_summarize("tool_gateway_readonly_overhead", samples, warmup))

    # 3. SSRF URL validation overhead.
    res = _StaticResolver()
    hosts = frozenset({"api.trusted.test"})
    for _ in range(warmup):
        validate_outbound_url("https://api.trusted.test/v1", allowed_hosts=hosts, resolver=res)
    samples = []
    for _ in range(trials):
        t0 = time.perf_counter()
        validate_outbound_url("https://api.trusted.test/v1", allowed_hosts=hosts, resolver=res)
        samples.append((time.perf_counter() - t0) * 1000.0)
    rows.append(_summarize("ssrf_url_validation", samples, warmup))

    return rows


def _write_results(rows: list[dict[str, Any]]) -> None:
    out = Path("benchmarks/raw/phase3_deterministic.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for r in rows:
            print(json.dumps(r))
            fh.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    _write_results(asyncio.run(run_phase3_benchmarks()))
