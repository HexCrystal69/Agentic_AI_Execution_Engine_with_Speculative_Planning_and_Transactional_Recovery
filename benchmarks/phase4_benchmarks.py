"""Phase 4 comparative benchmarks: sequential vs parallel vs speculative vs OCC conflict."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import statistics
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_engine.commit.occ import detect_conflicts
from agent_engine.commit.speculative_state import SpeculativeBranchWorkspace
from agent_engine.domain.states import SideEffectClass
from agent_engine.scheduler.speculative_runtime import (
    SpeculativeBranchSpec,
    SpeculativeExecutionRuntime,
)
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.state.models import (
    TaskExecution,
    Tenant,
    User,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)

OUT_PATH = Path("benchmarks/raw/phase4_speculative.jsonl")


def _write_results(rows: list[dict[str, Any]]) -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def _stats(name: str, samples: list[float], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    s_sorted = sorted(samples)
    p95 = s_sorted[min(len(s_sorted) - 1, round(0.95 * (len(s_sorted) - 1)))]
    row: dict[str, Any] = {
        "benchmark": name,
        "trials": len(samples),
        "mean_ms": round(statistics.fmean(samples), 4),
        "median_ms": round(statistics.median(samples), 4),
        "p95_ms": round(p95, 4),
    }
    if extra:
        row.update(extra)
    return row


async def main() -> None:
    db_url = os.environ["DATABASE_URL"]
    trials = int(os.environ.get("BENCHMARK_TRIALS", "10"))
    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    rows: list[dict[str, Any]] = []

    try:
        # 1. Pure OCC conflict detection overhead (n=50).
        occ_samples: list[float] = []
        for _ in range(5):
            detect_conflicts(
                expected_read_versions={"a": 1, "b": 2, "c": 3},
                write_keys=["a", "d"],
                current_versions={"a": 1, "b": 2, "c": 4},
            )
        for _ in range(50):
            t0 = time.perf_counter()
            detect_conflicts(
                expected_read_versions={"a": 1, "b": 2, "c": 3},
                write_keys=["a", "d"],
                current_versions={"a": 1, "b": 2, "c": 4},
            )
            occ_samples.append((time.perf_counter() - t0) * 1000.0)
        rows.append(_stats("occ_conflict_check_4key", occ_samples))

        # 2. Sequential fallback (fast bad branch 40ms -> slow good branch 60ms = 100ms)
        #    vs Speculative parallel (both start together = ~60ms + DB commit overhead).
        seq_samples: list[float] = []
        spec_samples: list[float] = []
        wasted_costs: list[float] = []
        successes = 0

        for i in range(trials):
            # Sequential retry baseline (non-speculative)
            t0 = time.perf_counter()
            await asyncio.sleep(0.04)  # branch 1 fails validation
            await asyncio.sleep(0.06)  # branch 2 succeeds
            seq_samples.append((time.perf_counter() - t0) * 1000.0)

            # Seed real PostgreSQL execution for speculative run
            suffix = uuid4().hex[:8]
            tid = f"bt-{suffix}"
            exec_id = str(uuid4())
            async with factory() as session:
                session.add(Tenant(id=tid, name=f"B {suffix}"))
                u = User(
                    email=f"b-{suffix}@bench.local",
                    password_hash=f"bench-{secrets.token_hex(16)}",
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                wf = Workflow(tenant_id=tid, name=f"bw-{suffix}", created_by=u.id)
                session.add(wf)
                await session.flush()
                wv = WorkflowVersion(
                    tenant_id=tid,
                    workflow_id=wf.id,
                    version_number=1,
                    dag_hash="b" * 64,
                    dag_json={"workflow_name": "bench", "nodes": [{"node_id": "spec_n"}]},
                    created_by=u.id,
                )
                session.add(wv)
                await session.flush()
                session.add(
                    WorkflowExecution(
                        id=exec_id,
                        tenant_id=tid,
                        workflow_id=wf.id,
                        workflow_version_id=wv.id,
                        mode="speculative",
                        status="running",
                        correlation_id=f"bc-{i}",
                        idempotency_key=f"bik-{suffix}",
                        created_by=u.id,
                    )
                )
                await session.flush()
                session.add(
                    TaskExecution(
                        tenant_id=tid,
                        execution_id=exec_id,
                        node_id="spec_n",
                        state="ready",
                    )
                )
                await session.commit()

            async def _bad(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
                ws.read("k")
                await asyncio.sleep(0.04)
                return {"ok": False, "score": 0.1}

            async def _good(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
                ws.read("k")
                await asyncio.sleep(0.06)
                ws.write("result", {"winner": "good"})
                return {"ok": True, "score": 0.9}

            runtime = SpeculativeExecutionRuntime(factory)
            res = await runtime.execute_spec_group(
                tenant_id=tid,
                execution_id=exec_id,
                node_id="spec_n",
                spec_group_id=f"grp-{i}",
                branches=[
                    SpeculativeBranchSpec("fast_fail", 0.5, 4.0, SideEffectClass.READ_ONLY, _bad),
                    SpeculativeBranchSpec("good", 0.8, 6.0, SideEffectClass.READ_ONLY, _good),
                ],
                validator=lambda out: (bool(out.get("ok")), float(out.get("score", 0.0))),
                base_keys=("k",),
            )
            spec_samples.append(res.elapsed_ms)
            wasted_costs.append(res.wasted_cost)
            if res.committed:
                successes += 1

        rows.append(_stats("sequential_fallback_40_plus_60ms", seq_samples))
        rows.append(
            _stats(
                "speculative_parallel_pg_commit",
                spec_samples,
                extra={
                    "speculation_success_rate": round(successes / trials, 4),
                    "mean_wasted_cost": round(statistics.fmean(wasted_costs), 4),
                },
            )
        )
    finally:
        await engine.dispose()

    _write_results(rows)
    for row in rows:
        print(json.dumps(row))


if __name__ == "__main__":
    asyncio.run(main())
