"""Prompt 9 before/after early-commit matched 5-policy REAL PostgreSQL benchmark.

Preserves Prompt 8 raw artifacts completely untouched. Evaluates:
1. Side-by-side ON/OFF early commitment (`first_eligible` vs `ranked_best`) on `competing_alt_slow`
   with identical candidate selection, seeds, persistence, and counterbalanced order.
2. Full 5-policy comparison across all 3 original workloads (`skip_short_task`,
   `competing_alt_slow`, `tight_budget_low_conf`), `n=30` matched pairs each.
3. Disaggregated cost accounting:
   - `speculation_waste_cost`: cost of non-winning admitted speculative sibling branches
   - `failed_work_cost`: ordinary failed primary work during non-speculative fallback
   - `unused_reservation_cost`: budget reserved above actual spend
4. Separate `time_to_commit_ms`, `cleanup_ms`, and `total_settle_ms` metrics.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_engine.auth.service import AuthService
from agent_engine.commit.coordinator import CommitCoordinator
from agent_engine.commit.speculation import (
    ExecutionPolicy,
    SpeculationAdmissionRequest,
    SpeculationPolicyEngine,
)
from agent_engine.commit.speculative_state import SpeculativeBranchWorkspace
from agent_engine.core.config import Settings
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.scheduler.speculative_runtime import (
    SpeculativeBranchSpec,
    SpeculativeExecutionRuntime,
)
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.state.models import TaskExecution, Workflow, WorkflowExecution, WorkflowVersion
from agent_engine.state.repositories import SqlTaskAttemptRepository

RAW_PATH = Path("benchmarks/raw/prompt9_early_commit_trials.jsonl")
SUMMARY_PATH = Path("benchmarks/raw/prompt9_early_commit_summary.jsonl")


@dataclass(frozen=True)
class WorkloadSpec:
    name: str
    primary_ms: float
    alt_ms: float
    primary_success_prob: float
    primary_conf: float
    alt_conf: float
    primary_cost: float
    alt_cost: float
    budget: float
    expected_saving_ms: float


WORKLOADS: tuple[WorkloadSpec, ...] = (
    WorkloadSpec("competing_alt_slow", 160.0, 60.0, 0.50, 0.72, 0.68, 6.0, 6.0, 40.0, 1500.0),
    WorkloadSpec("skip_short_task", 15.0, 15.0, 0.95, 0.90, 0.50, 6.0, 6.0, 40.0, 15.0),
    WorkloadSpec("tight_budget_low_conf", 120.0, 55.0, 0.60, 0.35, 0.35, 6.0, 6.0, 10.0, 800.0),
)


def _stats(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"mean_ms": 0.0, "median_ms": 0.0, "p95_ms": 0.0, "ci95_half_ms": 0.0}
    s = sorted(vals)
    mean = statistics.fmean(vals)
    stdev = statistics.stdev(vals) if len(vals) > 1 else 0.0
    ci = 1.96 * (stdev / math.sqrt(len(vals))) if len(vals) > 1 else 0.0
    return {
        "mean_ms": round(mean, 3),
        "median_ms": round(statistics.median(vals), 3),
        "p95_ms": round(s[min(len(s) - 1, round(0.95 * (len(s) - 1)))], 3),
        "ci95_half_ms": round(ci, 3),
    }


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _write_summary(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


async def _mk_trial(
    factory: Any, tid: str, uid: str, wfid: str, wvid: str, mode: str
) -> tuple[str, str]:
    exec_id = str(uuid4())
    async with factory() as s:
        s.add(
            WorkflowExecution(
                id=exec_id,
                tenant_id=tid,
                workflow_id=wfid,
                workflow_version_id=wvid,
                mode=mode,
                status="running",
                correlation_id=f"p9bm-{exec_id[:8]}",
                idempotency_key=f"p9bm-{exec_id}",
                created_by=uid,
            )
        )
        await s.flush()
        tk = TaskExecution(
            tenant_id=tid,
            execution_id=exec_id,
            node_id="strategy",
            state=ExecutionState.READY.value,
        )
        s.add(tk)
        await s.flush()
        tk_id = tk.id
        await s.commit()
    return exec_id, tk_id


async def _run_non_spec(
    factory: Any,
    tid: str,
    exec_id: str,
    task_id: str,
    wl: WorkloadSpec,
    primary_ok: bool,
    policy: str,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    async with factory() as s:
        repo = SqlTaskAttemptRepository(s)
        att = await repo.create_attempt(
            tenant_id=tid,
            execution_id=exec_id,
            task_execution_id=task_id,
            node_id="strategy",
            attempt_no=1,
            idempotency_key=f"p9bm:{exec_id}:p1",
        )
        fence = await repo.acquire_lease(
            tenant_id=tid, attempt_id=att.id, worker_id="bench-w", lease_seconds=30
        )
        att.state = ExecutionState.RUNNING.value
        await s.commit()

    await asyncio.sleep(wl.primary_ms / 1000.0)
    failed_work_cost = 0.0
    total_cost = wl.primary_cost
    chosen = "primary"
    if not primary_ok:
        failed_work_cost = wl.primary_cost
        total_cost += wl.alt_cost
        await asyncio.sleep(wl.alt_ms / 1000.0)
        chosen = "alt"

    async with factory() as s:
        assert fence is not None
        res = await CommitCoordinator(s).commit_attempt(
            tenant_id=tid,
            execution_id=exec_id,
            attempt_id=att.id,
            fencing_token=fence,
            expected_read_versions={},
            write_set={"strategy_result": {"winner": chosen, "valid": True}},
            output={"winner": chosen, "valid": True},
            side_effect_class=SideEffectClass.READ_ONLY,
        )
        await s.commit()
    elapsed = (time.perf_counter() - t0) * 1000.0
    return {
        "effective_policy": policy,
        "early_commit": False,
        "correct": bool(res.committed),
        "time_to_commit_ms": round(elapsed, 3),
        "cleanup_ms": 0.0,
        "total_settle_ms": round(elapsed, 3),
        "speculation_waste_cost": 0.0,
        "failed_work_cost": round(failed_work_cost, 3),
        "unused_reservation_cost": round(max(0.0, wl.budget - total_cost), 3),
        "admitted_branches": 0,
        "cancelled_local_tasks": 0,
        "conflicts": 0,
    }


async def _run_spec(
    factory: Any,
    tid: str,
    exec_id: str,
    task_id: str,
    wl: WorkloadSpec,
    primary_ok: bool,
    policy: ExecutionPolicy,
    early_commit: bool,
) -> dict[str, Any]:
    eng = SpeculationPolicyEngine(
        enabled=True, policy=policy, max_branches_per_group=2, min_confidence=0.45
    )
    d1 = eng.evaluate(
        SpeculationAdmissionRequest(
            spec_group_id="sg",
            branch_id="primary",
            side_effect_class=SideEffectClass.READ_ONLY,
            confidence=wl.primary_conf,
            estimated_cost=wl.primary_cost,
            active_branches_in_group=0,
            remaining_budget=wl.budget,
            expected_latency_saving_ms=wl.expected_saving_ms,
            signature="sig-primary",
        )
    )
    d2 = eng.evaluate(
        SpeculationAdmissionRequest(
            spec_group_id="sg",
            branch_id="alt",
            side_effect_class=SideEffectClass.READ_ONLY,
            confidence=wl.alt_conf,
            estimated_cost=wl.alt_cost,
            active_branches_in_group=1,
            remaining_budget=max(0.0, wl.budget - wl.primary_cost),
            expected_latency_saving_ms=wl.expected_saving_ms,
            signature="sig-alt",
            admitted_signatures=frozenset({"sig-primary"}),
        )
    )
    if not (d1.allowed and d2.allowed):
        fb = await _run_non_spec(
            factory, tid, exec_id, task_id, wl, primary_ok, "fallback_parallel"
        )
        fb["early_commit"] = early_commit
        return fb

    async def _primary(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        await asyncio.sleep(wl.primary_ms / 1000.0)
        ws.write("strategy_result", {"winner": "primary", "valid": primary_ok})
        return {"winner": "primary", "valid": primary_ok, "score": 0.9 if primary_ok else 0.0}

    async def _alt(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        await asyncio.sleep(wl.alt_ms / 1000.0)
        ws.write("strategy_result", {"winner": "alt", "valid": True})
        return {"winner": "alt", "valid": True, "score": 0.8}

    rt = SpeculativeExecutionRuntime(
        factory, policy=eng, worker_id="bench-p9", early_commit=early_commit, deadline_seconds=5.0
    )
    res = await rt.execute_spec_group(
        tenant_id=tid,
        execution_id=exec_id,
        node_id="strategy",
        spec_group_id=f"sg-{exec_id[:8]}",
        branches=[
            SpeculativeBranchSpec(
                "primary", wl.primary_conf, wl.primary_cost, SideEffectClass.READ_ONLY, _primary
            ),
            SpeculativeBranchSpec("alt", wl.alt_conf, wl.alt_cost, SideEffectClass.READ_ONLY, _alt),
        ],
        validator=lambda o: (bool(o.get("valid")), float(o.get("score", 0.0))),
        remaining_budget=wl.budget,
        correlation_id=f"p9bm-{exec_id[:8]}",
    )
    return {
        "effective_policy": policy.value,
        "early_commit": early_commit,
        "correct": bool(res.committed),
        "time_to_commit_ms": round(res.time_to_commit_ms or res.elapsed_ms, 3),
        "cleanup_ms": round(res.cleanup_ms, 3),
        "total_settle_ms": round(res.elapsed_ms, 3),
        "speculation_waste_cost": round(res.wasted_cost, 3),
        "failed_work_cost": 0.0,
        "unused_reservation_cost": round(max(0.0, wl.budget - res.total_cost), 3),
        "admitted_branches": len(res.admitted_branches),
        "cancelled_local_tasks": res.cancelled_local_tasks,
        "conflicts": 1 if (res.commit_result and res.commit_result.reason == "occ_conflict") else 0,
    }


async def main() -> None:
    import secrets

    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    trials = int(os.environ.get("BENCH_TRIALS", "30"))
    warmup = int(os.environ.get("BENCH_WARMUP", "3"))
    rev = os.environ.get("SOURCE_REV", "unknown")

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    rows: list[dict[str, Any]] = []
    try:
        async with factory() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            suf = uuid4().hex[:6]
            t, adm, _ = await AuthService(s, cfg).register_tenant_admin(
                tenant_name=f"p9bm-{suf}",
                email=f"p9-{suf}@t.local",
                password=f"P9!{secrets.token_hex(10)}",
            )
            wf = Workflow(tenant_id=t.id, name="p9_early_commit", created_by=adm.id)
            s.add(wf)
            await s.flush()
            wv = WorkflowVersion(
                tenant_id=t.id,
                workflow_id=wf.id,
                version_number=1,
                dag_hash="9" * 64,
                dag_json={"workflow_name": "p9_early_commit", "nodes": [{"node_id": "strategy"}]},
                created_by=adm.id,
            )
            s.add(wv)
            await s.commit()
            tid, uid, wfid, wvid = t.id, adm.id, wf.id, wv.id

        # Warm-up (excluded).
        for _ in range(warmup):
            ex, tk = await _mk_trial(factory, tid, uid, wfid, wvid, "speculative")
            await _run_spec(
                factory, tid, ex, tk, WORKLOADS[1], True, ExecutionPolicy.SPECULATIVE_ADAPTIVE, True
            )

        configs: list[tuple[str, ExecutionPolicy, bool]] = [
            ("sequential", ExecutionPolicy.SEQUENTIAL, False),
            ("parallel", ExecutionPolicy.PARALLEL, False),
            ("speculative_fixed_ranked", ExecutionPolicy.SPECULATIVE_FIXED, False),
            ("speculative_fixed_early", ExecutionPolicy.SPECULATIVE_FIXED, True),
            ("speculative_confidence_early", ExecutionPolicy.SPECULATIVE_CONFIDENCE, True),
            ("speculative_adaptive_ranked", ExecutionPolicy.SPECULATIVE_ADAPTIVE, False),
            ("speculative_adaptive_early", ExecutionPolicy.SPECULATIVE_ADAPTIVE, True),
        ]
        for wl in WORKLOADS:
            for pair_id in range(trials):
                rng = random.Random(2000 + pair_id)  # noqa: S311 (deterministic benchmark seed)
                primary_ok = rng.random() < wl.primary_success_prob
                shift = pair_id % len(configs)
                order = configs[shift:] + configs[:shift]
                for label, pol, early in order:
                    mode = (
                        "sequential"
                        if pol == ExecutionPolicy.SEQUENTIAL
                        else ("parallel" if pol == ExecutionPolicy.PARALLEL else "speculative")
                    )
                    ex, tk = await _mk_trial(factory, tid, uid, wfid, wvid, mode)
                    if pol in {ExecutionPolicy.SEQUENTIAL, ExecutionPolicy.PARALLEL}:
                        m = await _run_non_spec(factory, tid, ex, tk, wl, primary_ok, pol.value)
                    else:
                        m = await _run_spec(factory, tid, ex, tk, wl, primary_ok, pol, early)
                    row = {
                        "category": "measured_p9_early_commit_pg_runtime",
                        "revision": rev,
                        "workload": wl.name,
                        "pair_id": pair_id,
                        "primary_ok": primary_ok,
                        "label": label,
                        "execution_id": ex,
                        **m,
                    }
                    rows.append(row)
                    _append_jsonl(RAW_PATH, row)

        summary: list[dict[str, Any]] = []
        for wl in WORKLOADS:
            for label, _pol, _early in configs:
                sub = [r for r in rows if r["workload"] == wl.name and r["label"] == label]
                ttc = [float(r["time_to_commit_ms"]) for r in sub if r["correct"]]
                tot = [float(r["total_settle_ms"]) for r in sub if r["correct"]]
                sw = [float(r["speculation_waste_cost"]) for r in sub]
                fw = [float(r["failed_work_cost"]) for r in sub]
                summary.append(
                    {
                        "workload": wl.name,
                        "label": label,
                        "n": len(sub),
                        "valid_rate": round(
                            sum(1 for r in sub if r["correct"]) / max(1, len(sub)), 4
                        ),
                        "time_to_commit": _stats(ttc),
                        "total_settle": _stats(tot),
                        "mean_speculation_waste": round(statistics.fmean(sw), 3),
                        "mean_failed_work_cost": round(statistics.fmean(fw), 3),
                    }
                )
            par = {
                int(r["pair_id"]): r
                for r in rows
                if r["workload"] == wl.name and r["label"] == "parallel" and r["correct"]
            }
            for cmp_label in ("speculative_adaptive_ranked", "speculative_adaptive_early"):
                adp = {
                    int(r["pair_id"]): r
                    for r in rows
                    if r["workload"] == wl.name and r["label"] == cmp_label and r["correct"]
                }
                common = sorted(set(par) & set(adp))
                diffs = [
                    float(par[k]["time_to_commit_ms"]) - float(adp[k]["time_to_commit_ms"])
                    for k in common
                ]
                d = _stats(diffs)
                summary.append(
                    {
                        "category": f"paired_parallel_minus_{cmp_label}",
                        "workload": wl.name,
                        "pairs": len(common),
                        "diff_ms": d,
                        "favors_adaptive": (d["mean_ms"] - d["ci95_half_ms"]) > 0,
                    }
                )
        _write_summary(SUMMARY_PATH, summary)
        print(f"WROTE {len(rows)} rows and {len(summary)} summaries.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
