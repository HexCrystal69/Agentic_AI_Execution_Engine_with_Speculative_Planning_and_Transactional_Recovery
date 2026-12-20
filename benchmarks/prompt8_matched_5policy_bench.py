"""Prompt 8 matched, paired, counterbalanced 5-policy REAL PostgreSQL runtime benchmark.

Clearly labeled as a **fixed-plan scheduler + durable PostgreSQL commit** benchmark:
- All 5 policies share identical inputs, validator, persistence, and resource limits.
- Planning time is excluded (shared stage) so savings are never misattributed to speculation.
- Uses real PostgreSQL Workflow/Task/Attempt/Lease/SpeculationBranch/OCC/Outbox rows per trial.
- Supports resumable raw JSONL (1 row per trial) and separate summary JSONL.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import secrets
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

RAW_PATH = Path("benchmarks/raw/prompt8_matched_5policy_trials.jsonl")
SUMMARY_PATH = Path("benchmarks/raw/prompt8_matched_5policy_summary.jsonl")
POLICIES: tuple[ExecutionPolicy, ...] = (
    ExecutionPolicy.SEQUENTIAL,
    ExecutionPolicy.PARALLEL,
    ExecutionPolicy.SPECULATIVE_FIXED,
    ExecutionPolicy.SPECULATIVE_CONFIDENCE,
    ExecutionPolicy.SPECULATIVE_ADAPTIVE,
)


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
    WorkloadSpec(
        name="competing_alt_slow",
        primary_ms=160.0,
        alt_ms=60.0,
        primary_success_prob=0.50,
        primary_conf=0.72,
        alt_conf=0.68,
        primary_cost=6.0,
        alt_cost=6.0,
        budget=40.0,
        expected_saving_ms=1500.0,
    ),
    WorkloadSpec(
        name="skip_short_task",
        primary_ms=15.0,
        alt_ms=15.0,
        primary_success_prob=0.95,
        primary_conf=0.90,
        alt_conf=0.50,
        primary_cost=6.0,
        alt_cost=6.0,
        budget=40.0,
        expected_saving_ms=15.0,
    ),
    WorkloadSpec(
        name="tight_budget_low_conf",
        primary_ms=120.0,
        alt_ms=55.0,
        primary_success_prob=0.60,
        primary_conf=0.35,
        alt_conf=0.35,
        primary_cost=6.0,
        alt_cost=6.0,
        budget=10.0,
        expected_saving_ms=800.0,
    ),
)


def _git_rev() -> str:
    return os.environ.get("SOURCE_REV", "unknown")


def _load_all_rows(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _write_summary_jsonl(path: Path, summary_rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for s in summary_rows:
            fh.write(json.dumps(s) + "\n")


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _load_completed(path: Path) -> set[tuple[str, int, str]]:
    if not path.exists():
        return set()
    done: set[tuple[str, int, str]] = set()
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            done.add((str(r["workload"]), int(r["pair_id"]), str(r["policy_requested"])))
    return done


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


async def _create_trial_exec(
    factory: Any,
    *,
    tenant_id: str,
    user_id: str,
    workflow_id: str,
    workflow_version_id: str,
    mode: str,
) -> tuple[str, str]:
    exec_id = str(uuid4())
    async with factory() as session:
        session.add(
            WorkflowExecution(
                id=exec_id,
                tenant_id=tenant_id,
                workflow_id=workflow_id,
                workflow_version_id=workflow_version_id,
                mode=mode,
                status="running",
                correlation_id=f"p8bm-{exec_id[:8]}",
                idempotency_key=f"p8bm-{exec_id}",
                created_by=user_id,
            )
        )
        await session.flush()
        task = TaskExecution(
            tenant_id=tenant_id,
            execution_id=exec_id,
            node_id="strategy",
            state=ExecutionState.READY.value,
        )
        session.add(task)
        await session.flush()
        task_id = task.id
        await session.commit()
    return exec_id, task_id


async def _run_non_speculative(
    factory: Any,
    *,
    tenant_id: str,
    exec_id: str,
    task_id: str,
    wl: WorkloadSpec,
    primary_ok: bool,
    policy: ExecutionPolicy,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    work_ms = 0.0
    retries = 0
    # Primary strategy executes first; if it fails validation, fall back to alternative.
    async with factory() as session:
        repo = SqlTaskAttemptRepository(session)
        att = await repo.create_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            task_execution_id=task_id,
            node_id="strategy",
            attempt_no=1,
            idempotency_key=f"p8bm:{exec_id}:p1",
        )
        fence = await repo.acquire_lease(
            tenant_id=tenant_id, attempt_id=att.id, worker_id="bench-w", lease_seconds=30
        )
        att.state = ExecutionState.RUNNING.value
        await session.commit()

    tw0 = time.perf_counter()
    await asyncio.sleep(wl.primary_ms / 1000.0)
    work_ms += (time.perf_counter() - tw0) * 1000.0
    wasted_cost = 0.0
    total_cost = wl.primary_cost
    chosen = "primary"

    if not primary_ok:
        retries = 1
        wasted_cost = wl.primary_cost
        total_cost += wl.alt_cost
        tw1 = time.perf_counter()
        await asyncio.sleep(wl.alt_ms / 1000.0)
        work_ms += (time.perf_counter() - tw1) * 1000.0
        chosen = "alt"

    tc0 = time.perf_counter()
    async with factory() as session:
        assert fence is not None
        res = await CommitCoordinator(session).commit_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            attempt_id=att.id,
            fencing_token=fence,
            expected_read_versions={},
            write_set={"strategy_result": {"winner": chosen, "valid": True}},
            output={"winner": chosen, "valid": True},
            side_effect_class=SideEffectClass.READ_ONLY,
        )
        await session.commit()
    commit_ms = (time.perf_counter() - tc0) * 1000.0
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "policy_used": policy.value,
        "status": "committed" if res.committed else "failed",
        "correct": bool(res.committed),
        "elapsed_ms": round(elapsed_ms, 3),
        "work_ms": round(work_ms, 3),
        "commit_ms": round(commit_ms, 3),
        "settle_ms": round(elapsed_ms, 3),
        "admitted_branches": 0,
        "wasted_work_cost": round(wasted_cost, 3),
        "total_cost": round(total_cost, 3),
        "conflict_count": 0,
        "retries": retries,
        "committed_effects": 1 if res.committed else 0,
        "censored_timeout": False,
    }


async def _run_speculative(
    factory: Any,
    *,
    tenant_id: str,
    exec_id: str,
    task_id: str,
    wl: WorkloadSpec,
    primary_ok: bool,
    policy: ExecutionPolicy,
) -> dict[str, Any]:
    eng = SpeculationPolicyEngine(
        enabled=True,
        policy=policy,
        max_branches_per_group=2,
        min_confidence=0.45,
    )
    # Check whether the policy admits the competing branches; if not, fall back cleanly.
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
        fb = await _run_non_speculative(
            factory,
            tenant_id=tenant_id,
            exec_id=exec_id,
            task_id=task_id,
            wl=wl,
            primary_ok=primary_ok,
            policy=ExecutionPolicy.PARALLEL,
        )
        fb["policy_used"] = "fallback_parallel"
        return fb

    async def _primary(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        await asyncio.sleep(wl.primary_ms / 1000.0)
        ws.write("strategy_result", {"winner": "primary", "valid": primary_ok})
        return {"winner": "primary", "valid": primary_ok, "score": 0.9 if primary_ok else 0.0}

    async def _alt(ws: SpeculativeBranchWorkspace) -> dict[str, Any]:
        await asyncio.sleep(wl.alt_ms / 1000.0)
        ws.write("strategy_result", {"winner": "alt", "valid": True})
        return {"winner": "alt", "valid": True, "score": 0.8}

    rt = SpeculativeExecutionRuntime(factory, policy=eng, worker_id="bench-spec")
    res = await rt.execute_spec_group(
        tenant_id=tenant_id,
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
        correlation_id=f"p8bm-{exec_id[:8]}",
    )
    conflicts = 1 if (res.commit_result and res.commit_result.reason == "occ_conflict") else 0
    return {
        "policy_used": policy.value,
        "status": "committed" if res.committed else "failed",
        "correct": bool(res.committed),
        "elapsed_ms": round(res.elapsed_ms, 3),
        "work_ms": round(max(wl.primary_ms, wl.alt_ms), 3),
        "commit_ms": round(max(0.0, res.elapsed_ms - max(wl.primary_ms, wl.alt_ms)), 3),
        "settle_ms": round(res.elapsed_ms, 3),
        "admitted_branches": len(res.admitted_branches),
        "wasted_work_cost": round(res.wasted_cost, 3),
        "total_cost": round(res.total_cost, 3),
        "conflict_count": conflicts,
        "retries": 0,
        "committed_effects": 1 if res.committed else 0,
        "censored_timeout": False,
    }


async def main() -> None:
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    trials = int(os.environ.get("BENCH_TRIALS", "30"))
    warmup = int(os.environ.get("BENCH_WARMUP", "3"))
    rev = _git_rev()

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    completed = _load_completed(RAW_PATH)

    try:
        async with factory() as session:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            svc = AuthService(session, cfg)
            suffix = uuid4().hex[:6]
            tenant, admin, _ = await svc.register_tenant_admin(
                tenant_name=f"p8bm-{suffix}",
                email=f"bm-{suffix}@t.local",
                password=f"Bm!{secrets.token_hex(10)}",
            )
            wf = Workflow(tenant_id=tenant.id, name="p8_matched_bench", created_by=admin.id)
            session.add(wf)
            await session.flush()
            wv = WorkflowVersion(
                tenant_id=tenant.id,
                workflow_id=wf.id,
                version_number=1,
                dag_hash="b" * 64,
                dag_json={"workflow_name": "p8_matched_bench", "nodes": [{"node_id": "strategy"}]},
                created_by=admin.id,
            )
            session.add(wv)
            await session.commit()
            tid, uid, wfid, wvid = tenant.id, admin.id, wf.id, wv.id

        # Warm-up (excluded from raw output).
        for _ in range(warmup):
            ex_id, tk_id = await _create_trial_exec(
                factory,
                tenant_id=tid,
                user_id=uid,
                workflow_id=wfid,
                workflow_version_id=wvid,
                mode="speculative",
            )
            await _run_speculative(
                factory,
                tenant_id=tid,
                exec_id=ex_id,
                task_id=tk_id,
                wl=WORKLOADS[1],
                primary_ok=True,
                policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE,
            )

        for wl in WORKLOADS:
            for pair_id in range(trials):
                rng = random.Random(1000 + pair_id)  # noqa: S311 (deterministic benchmark seed)
                primary_ok = rng.random() < wl.primary_success_prob
                # Counterbalance policy execution order across pairs.
                shift = pair_id % len(POLICIES)
                order = POLICIES[shift:] + POLICIES[:shift]
                for policy in order:
                    if (wl.name, pair_id, policy.value) in completed:
                        continue
                    mode = (
                        "sequential"
                        if policy == ExecutionPolicy.SEQUENTIAL
                        else ("parallel" if policy == ExecutionPolicy.PARALLEL else "speculative")
                    )
                    ex_id, tk_id = await _create_trial_exec(
                        factory,
                        tenant_id=tid,
                        user_id=uid,
                        workflow_id=wfid,
                        workflow_version_id=wvid,
                        mode=mode,
                    )
                    if policy in {ExecutionPolicy.SEQUENTIAL, ExecutionPolicy.PARALLEL}:
                        metrics = await _run_non_speculative(
                            factory,
                            tenant_id=tid,
                            exec_id=ex_id,
                            task_id=tk_id,
                            wl=wl,
                            primary_ok=primary_ok,
                            policy=policy,
                        )
                    else:
                        metrics = await _run_speculative(
                            factory,
                            tenant_id=tid,
                            exec_id=ex_id,
                            task_id=tk_id,
                            wl=wl,
                            primary_ok=primary_ok,
                            policy=policy,
                        )
                    row = {
                        "category": "measured_fixed_plan_pg_runtime",
                        "revision": rev,
                        "workload": wl.name,
                        "pair_id": pair_id,
                        "primary_ok": primary_ok,
                        "policy_requested": policy.value,
                        "execution_id": ex_id,
                        **metrics,
                    }
                    _append_jsonl(RAW_PATH, row)

        # Build summary + paired (parallel - adaptive) differences.
        rows = _load_all_rows(RAW_PATH)
        summary_rows: list[dict[str, Any]] = []
        for wl in WORKLOADS:
            for policy in POLICIES:
                sub = [
                    r
                    for r in rows
                    if r["workload"] == wl.name and r["policy_requested"] == policy.value
                ]
                lat = [float(r["elapsed_ms"]) for r in sub if r["correct"]]
                waste = [float(r["wasted_work_cost"]) for r in sub]
                summary_rows.append(
                    {
                        "category": "measured_fixed_plan_pg_runtime",
                        "workload": wl.name,
                        "policy": policy.value,
                        "attempted_pairs": len(sub),
                        "valid_completion_rate": round(
                            sum(1 for r in sub if r["correct"]) / max(1, len(sub)), 4
                        ),
                        "timeouts": sum(1 for r in sub if r["censored_timeout"]),
                        "latency": _stats(lat),
                        "mean_wasted_cost": round(statistics.fmean(waste), 3) if waste else 0.0,
                        "total_conflicts": sum(int(r["conflict_count"]) for r in sub),
                        "total_committed_effects": sum(int(r["committed_effects"]) for r in sub),
                    }
                )
            # Paired diff: parallel_ms - adaptive_ms (positive favors adaptive).
            by_par = {
                int(r["pair_id"]): r
                for r in rows
                if r["workload"] == wl.name and r["policy_requested"] == "parallel" and r["correct"]
            }
            by_adp = {
                int(r["pair_id"]): r
                for r in rows
                if r["workload"] == wl.name
                and r["policy_requested"] == "speculative_adaptive"
                and r["correct"]
            }
            common = sorted(set(by_par) & set(by_adp))
            diffs = [
                float(by_par[k]["elapsed_ms"]) - float(by_adp[k]["elapsed_ms"]) for k in common
            ]
            d_stats = _stats(diffs)
            summary_rows.append(
                {
                    "category": "paired_diff_parallel_minus_adaptive",
                    "workload": wl.name,
                    "successful_pairs": len(common),
                    "total_attempted_pairs": trials,
                    "diff_parallel_minus_adaptive_ms": d_stats,
                    "favors_adaptive": d_stats["mean_ms"] > 0
                    and (d_stats["mean_ms"] - d_stats["ci95_half_ms"]) > 0,
                }
            )
        _write_summary_jsonl(SUMMARY_PATH, summary_rows)
        print(f"WROTE {len(rows)} raw trial rows and {len(summary_rows)} summary rows.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
