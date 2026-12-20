"""Reproducible Phase 2 baseline benchmark harness (sequential vs. parallel, real PostgreSQL)."""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

from agent_engine.auth.security import hash_password
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.scheduler.runtime import (
    DurableDagRuntime,
    NonRetryableTaskError,
    RetryableTaskError,
)
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.state.models import Tenant, User
from agent_engine.state.repositories import (
    SqlExecutionRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)


def _workloads() -> dict[str, tuple[WorkflowDagSpec, dict[str, float]]]:
    return {
        "linear_4": (
            WorkflowDagSpec(
                workflow_name="linear_4",
                nodes=[
                    DagNodeSpec(node_id=f"s{i}", dependencies=[f"s{i - 1}"] if i > 0 else [])
                    for i in range(4)
                ],
            ),
            {"s0": 0.04, "s1": 0.04, "s2": 0.04, "s3": 0.04},
        ),
        "independent_parallel_4": (
            WorkflowDagSpec(
                workflow_name="independent_parallel_4",
                nodes=[DagNodeSpec(node_id=f"p{i}") for i in range(4)],
            ),
            {"p0": 0.06, "p1": 0.06, "p2": 0.06, "p3": 0.06},
        ),
        "fan_out_fan_in_6": (
            WorkflowDagSpec(
                workflow_name="fan_out_fan_in_6",
                nodes=[
                    DagNodeSpec(node_id="root"),
                    DagNodeSpec(node_id="w1", dependencies=["root"]),
                    DagNodeSpec(node_id="w2", dependencies=["root"]),
                    DagNodeSpec(node_id="w3", dependencies=["root"]),
                    DagNodeSpec(node_id="w4", dependencies=["root"]),
                    DagNodeSpec(node_id="join", dependencies=["w1", "w2", "w3", "w4"]),
                ],
            ),
            {"root": 0.02, "w1": 0.06, "w2": 0.06, "w3": 0.06, "w4": 0.06, "join": 0.02},
        ),
        "mixed_duration": (
            WorkflowDagSpec(
                workflow_name="mixed_duration",
                nodes=[
                    DagNodeSpec(node_id="fast1"),
                    DagNodeSpec(node_id="slow1"),
                    DagNodeSpec(node_id="fast2"),
                    DagNodeSpec(node_id="merge", dependencies=["fast1", "slow1", "fast2"]),
                ],
            ),
            {"fast1": 0.01, "slow1": 0.10, "fast2": 0.02, "merge": 0.01},
        ),
        "retried_task": (
            WorkflowDagSpec(
                workflow_name="retried_task",
                nodes=[DagNodeSpec(node_id="flaky", max_retries=2)],
            ),
            {"flaky": 0.02},
        ),
        "failed_task": (
            WorkflowDagSpec(
                workflow_name="failed_task",
                nodes=[
                    DagNodeSpec(node_id="bad", max_retries=0),
                    DagNodeSpec(node_id="downstream", dependencies=["bad"]),
                ],
            ),
            {"bad": 0.01, "downstream": 0.01},
        ),
    }


async def run_benchmarks(
    *, trials: int = 3, output_path: Path | None = None
) -> list[dict[str, Any]]:
    db_url = os.environ["DATABASE_URL"]
    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    runtime = DurableDagRuntime(factory, max_concurrency=4, backoff_base_seconds=0.01)
    records: list[dict[str, Any]] = []
    try:
        async with factory() as session:
            tenant = Tenant(name=f"bench-{uuid.uuid4().hex[:8]}", status="active")
            user = User(
                email=f"bench-{uuid.uuid4().hex[:8]}@example.test",
                password_hash=hash_password("Bench-Strong!Pass9"),
            )
            session.add(tenant)
            session.add(user)
            await session.commit()
            tenant_id, user_id = tenant.id, user.id

        for name, (dag, durations) in _workloads().items():
            async with factory() as session:
                wf_repo = SqlWorkflowRepository(session)
                wf = await wf_repo.create_workflow(
                    tenant_id=tenant_id, name=f"bench-{name}", description="", created_by=user_id
                )
                wv = await wf_repo.create_version(
                    tenant_id=tenant_id,
                    workflow_id=wf.id,
                    dag=dag,
                    dag_hash=canonical_json_hash(dag.model_dump(mode="json")),
                    created_by=user_id,
                )
                await session.commit()
                wf_id, wv_id = wf.id, wv.id

            for mode in ("sequential", "parallel"):
                latencies_ms: list[float] = []
                statuses: list[str] = []
                for trial in range(trials):
                    async with factory() as session:
                        ex = await SqlExecutionRepository(session).create_execution(
                            tenant_id=tenant_id,
                            workflow_id=wf_id,
                            workflow_version_id=wv_id,
                            mode=mode,
                            root_input={},
                            budget_limit={},
                            correlation_id=f"bench-{name}-{mode}-{trial}",
                            created_by=user_id,
                            idempotency_key=f"bench-{uuid.uuid4().hex}",
                            dag=dag,
                        )
                        await session.commit()
                        ex_id = ex.id

                    async def _runner(
                        node: DagNodeSpec,
                        _up: dict[str, Any],
                        attempt: int,
                        _durations: dict[str, float] = durations,
                        _name: str = name,
                    ) -> dict[str, Any]:
                        await asyncio.sleep(_durations.get(node.node_id, 0.01))
                        if _name == "retried_task" and attempt == 1:
                            raise RetryableTaskError("injected transient")
                        if _name == "failed_task" and node.node_id == "bad":
                            raise NonRetryableTaskError("injected fatal")
                        return {"node": node.node_id}

                    t0 = time.perf_counter()
                    result = await runtime.run_execution(
                        tenant_id=tenant_id, execution_id=ex_id, runner=_runner
                    )
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                    statuses.append(result.status)

                rec = {
                    "workload": name,
                    "mode": mode,
                    "trials": trials,
                    "median_ms": round(statistics.median(latencies_ms), 2),
                    "min_ms": round(min(latencies_ms), 2),
                    "max_ms": round(max(latencies_ms), 2),
                    "final_statuses": statuses,
                    "committed_rate": round(
                        sum(1 for s in statuses if s == "committed") / trials, 2
                    ),
                }
                records.append(rec)
                print(json.dumps(rec))

        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with output_path.open("w", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec) + "\n")
    finally:
        await engine.dispose()
    return records


if __name__ == "__main__":
    out = Path(os.environ.get("BENCHMARK_OUTPUT", "benchmarks/raw/phase2_baselines.jsonl"))
    asyncio.run(
        run_benchmarks(trials=int(os.environ.get("BENCHMARK_TRIALS", "3")), output_path=out)
    )
