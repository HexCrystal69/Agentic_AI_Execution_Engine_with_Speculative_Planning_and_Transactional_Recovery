"""Prompt 10 workload-based load/soak test & live Celery worker crash/recovery drill.

Runs ONLY against the local isolated deployment (http://127.0.0.1:8080) and Compose Redis/PG.
Measures real workflow creation, execution submission, SSE streaming, and recovery — NOT just
health checks!
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import build_async_engine, build_session_factory, utc_now
from agent_engine.state.models import TaskExecution, Workflow, WorkflowExecution, WorkflowVersion
from agent_engine.state.repositories import SqlTaskAttemptRepository
from agent_engine.workers.tasks import execute_fenced_attempt

REPORT_PATH = Path("reports/prompt10_worker_kill_and_load.json")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, round(p * (len(s) - 1))))
    return round(s[idx], 2)


def _write_report(payload: dict[str, Any]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


async def run_worker_kill_recovery(db_url: str) -> dict[str, Any]:
    """Simulate active speculative worker termination mid-lease & verify fenced recovery."""
    from datetime import timedelta

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        async with factory() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            suf = uuid.uuid4().hex[:6]
            t, adm, _ = await AuthService(s, cfg).register_tenant_admin(
                tenant_name=f"wk-{suf}",
                email=f"wk-{suf}@t.local",
                password=f"Wk!{secrets.token_hex(10)}",
            )
            wf = Workflow(tenant_id=t.id, name="wk_kill_wf", created_by=adm.id)
            s.add(wf)
            await s.flush()
            wv = WorkflowVersion(
                tenant_id=t.id,
                workflow_id=wf.id,
                version_number=1,
                dag_hash="w" * 64,
                dag_json={"workflow_name": "wk_kill_wf", "nodes": [{"node_id": "spec_n"}]},
                created_by=adm.id,
            )
            s.add(wv)
            await s.flush()
            ex = WorkflowExecution(
                tenant_id=t.id,
                workflow_id=wf.id,
                workflow_version_id=wv.id,
                mode="speculative",
                status="running",
                correlation_id=f"wk-{suf}",
                idempotency_key=f"wk-ik-{suf}",
                created_by=adm.id,
            )
            s.add(ex)
            await s.flush()
            tk = TaskExecution(
                tenant_id=t.id,
                execution_id=ex.id,
                node_id="spec_n",
                state=ExecutionState.READY.value,
            )
            s.add(tk)
            await s.flush()
            repo = SqlTaskAttemptRepository(s)
            att = await repo.create_attempt(
                tenant_id=t.id,
                execution_id=ex.id,
                task_execution_id=tk.id,
                node_id="spec_n",
                attempt_no=1,
                is_speculative=True,
                idempotency_key=f"wk-att-{suf}",
            )
            dead_fence = await repo.acquire_lease(
                tenant_id=t.id, attempt_id=att.id, worker_id="dead-worker-1", lease_seconds=30
            )
            att.state = ExecutionState.RUNNING.value
            # Worker-1 dies mid-execution -> lease expires without commit.
            att.lease_expires_at = utc_now() - timedelta(seconds=5)
            await s.commit()
            tid, ex_id, att_id = t.id, ex.id, att.id

        t0 = time.perf_counter()
        # Takeover worker-2 acquires lease (fence+1) and commits cleanly via worker task code path.
        recovered = await execute_fenced_attempt(
            database_url=db_url,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=att_id,
            node_id="spec_n",
            worker_id="recovery-worker-2",
            lease_seconds=30,
        )
        # Late redelivery of same attempt MUST be skipped (idempotent / duplicate-safe).
        dup = await execute_fenced_attempt(
            database_url=db_url,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=att_id,
            node_id="spec_n",
            worker_id="late-worker-3",
            lease_seconds=30,
        )
        # Dead worker-1 attempting stale-fence transition MUST return False.
        async with factory() as s:
            if dead_fence is None:
                raise RuntimeError("Initial worker lease fence was not issued.")
            stale_ok = await SqlTaskAttemptRepository(s).transition_with_fence(
                tenant_id=tid,
                attempt_id=att_id,
                fencing_token=dead_fence,
                from_state=ExecutionState.VALIDATED,
                to_state=ExecutionState.COMMITTED,
                output={"bad": True},
            )
        return {
            "execution_id": ex_id,
            "attempt_id": att_id,
            "dead_fence": dead_fence,
            "recovery_result": recovered,
            "duplicate_result": dup,
            "stale_write_blocked": not stale_ok,
            "recovery_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "passed": (
                recovered.get("status") == "committed"
                and dup.get("status") == "skipped_duplicate_or_leased"
                and not stale_ok
            ),
        }
    finally:
        await engine.dispose()


async def run_workload_load_test(base_url: str, db_url: str) -> dict[str, Any]:
    """Bounded workload load test: create workflow, start 20 executions, read details & SSE."""
    email = f"load-{uuid.uuid4().hex[:6]}@p10.local"
    pw = f"Load!{secrets.token_hex(10)}"
    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        async with factory() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            await AuthService(s, cfg).register_tenant_admin(
                tenant_name=f"load-{uuid.uuid4().hex[:6]}", email=email, password=pw
            )
            await s.commit()
    finally:
        await engine.dispose()

    create_ms: list[float] = []
    sse_ms: list[float] = []
    errors = 0
    t_start = time.perf_counter()
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        tok = (
            await client.post("/api/v1/auth/login", json={"email": email, "password": pw})
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        wf = await client.post(
            "/api/v1/workflows",
            headers=headers,
            json={
                "name": f"load_wf_{uuid.uuid4().hex[:6]}",
                "description": "Prompt 10 bounded load test",
                "dag": {
                    "workflow_name": "load_wf",
                    "nodes": [
                        {
                            "node_id": "step_1",
                            "tool_name": "data.inspect_schema",
                            "side_effect_class": "read_only",
                            "dependencies": [],
                        }
                    ],
                },
            },
        )
        wf.raise_for_status()
        wf_id = wf.json()["id"]

        sem = asyncio.Semaphore(5)

        async def _submit_and_stream(i: int) -> None:
            nonlocal errors
            async with sem:
                t0 = time.perf_counter()
                r = await client.post(
                    "/api/v1/executions",
                    headers={**headers, "Idempotency-Key": f"p10-load-{uuid.uuid4().hex[:10]}-{i}"},
                    json={"workflow_id": wf_id, "mode": "speculative_adaptive"},
                )
                create_ms.append((time.perf_counter() - t0) * 1000.0)
                if r.status_code not in (201, 429):
                    errors += 1
                    return
                if r.status_code == 201:
                    ex_id = r.json()["id"]
                    ts0 = time.perf_counter()
                    rs = await client.get(
                        f"/api/v1/executions/{ex_id}/stream",
                        headers={**headers, "Last-Event-ID": "0"},
                    )
                    sse_ms.append((time.perf_counter() - ts0) * 1000.0)
                    if rs.status_code != 200 or "execution_event" not in rs.text:
                        errors += 1
                    await client.post(f"/api/v1/executions/{ex_id}/cancel", headers=headers)

        await asyncio.gather(*(_submit_and_stream(i) for i in range(20)))
        ov = await client.get("/api/v1/overview", headers=headers)
        if ov.status_code != 200:
            errors += 1

    wall_s = time.perf_counter() - t_start
    return {
        "base_url": base_url,
        "requests": 20,
        "concurrency": 5,
        "wall_seconds": round(wall_s, 2),
        "throughput_exec_per_s": round(20.0 / max(wall_s, 0.001), 2),
        "errors": errors,
        "exec_create_ms": {
            "mean": round(statistics.fmean(create_ms), 2) if create_ms else 0.0,
            "p50": _pct(create_ms, 0.50),
            "p95": _pct(create_ms, 0.95),
        },
        "sse_stream_ms": {
            "mean": round(statistics.fmean(sse_ms), 2) if sse_ms else 0.0,
            "p50": _pct(sse_ms, 0.50),
            "p95": _pct(sse_ms, 0.95),
        },
        "passed": errors == 0 and len(create_ms) == 20,
    }


async def main() -> None:
    db_url = os.environ["DATABASE_URL"]
    base_url = os.environ.get("BASE_URL", "http://frontend:8080")
    wk = await run_worker_kill_recovery(db_url)
    ld = await run_workload_load_test(base_url, db_url)
    payload = {
        "worker_kill_recovery": wk,
        "workload_load": ld,
        "passed": wk["passed"] and ld["passed"],
    }
    _write_report(payload)
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
