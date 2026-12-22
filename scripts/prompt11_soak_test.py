"""Prompt 11 bounded sustained workflow + Celery + SSE load/soak test.

Runs against the deployed frontend proxy (`http://frontend:8080`) in a separate time window
from benchmarking. Separates request throughput from actual worker completion rate, records
created/completed/cancelled/failed counts, latency percentiles, and post-load readiness recovery.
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

import httpx

from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.state.database import build_async_engine, build_session_factory

OUT_PATH = Path("reports/prompt11_soak_results.json")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, round(p * (len(s) - 1)))], 2)


async def run_soak() -> dict[str, object]:
    db_url = os.environ["DATABASE_URL"]
    base_url = os.environ.get("SOAK_BASE_URL", "http://frontend:8080")
    total_requests = int(os.environ.get("SOAK_REQUESTS", "40"))
    concurrency = int(os.environ.get("SOAK_CONCURRENCY", "6"))

    email = f"soak-{uuid.uuid4().hex[:6]}@local.test"
    pw = f"Soak!{secrets.token_hex(10)}"
    engine = build_async_engine(db_url)
    try:
        async with build_session_factory(engine)() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            await AuthService(s, cfg).register_tenant_admin(
                tenant_name=f"soak-{uuid.uuid4().hex[:6]}",
                email=email,
                password=pw,
            )
            await s.commit()
    finally:
        await engine.dispose()

    create_ms: list[float] = []
    sse_ms: list[float] = []
    created = 0
    completed = 0
    cancelled = 0
    failed = 0
    errors = 0

    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        login = await client.post("/api/v1/auth/login", json={"email": email, "password": pw})
        login.raise_for_status()
        tok = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        wf_resp = await client.post(
            "/api/v1/workflows",
            headers=headers,
            json={
                "name": f"soak_wf_{uuid.uuid4().hex[:6]}",
                "description": "Bounded soak workflow using real Celery worker + Tool Gateway",
                "dag": {
                    "workflow_name": "soak_inspect",
                    "nodes": [
                        {
                            "node_id": "inspect_1",
                            "tool_name": "data.inspect_schema",
                            "side_effect_class": "read_only",
                            "dependencies": [],
                        }
                    ],
                },
            },
        )
        wf_resp.raise_for_status()
        wf_id = wf_resp.json()["id"]
        ver_id = wf_resp.json()["version_id"]

        sem = asyncio.Semaphore(concurrency)
        t_wall0 = time.perf_counter()

        async def _one(idx: int) -> None:
            nonlocal created, completed, cancelled, failed, errors
            async with sem:
                tc0 = time.perf_counter()
                r = await client.post(
                    "/api/v1/executions",
                    headers={**headers, "Idempotency-Key": f"soak-{wf_id[:8]}-{idx}"},
                    json={
                        "workflow_id": wf_id,
                        "workflow_version_id": ver_id,
                        "mode": "sequential",
                        "root_input": {
                            "dataset_name": f"soak_ds_{idx}",
                            "rows": [
                                {"id": "A", "amount": 10},
                                {"id": "B", "amount": None if idx % 2 == 0 else 0},
                                {"id": "C", "amount": 0},
                                {"id": "D", "amount": 0 if idx % 2 == 0 else None},
                            ],
                        },
                    },
                )
                create_ms.append((time.perf_counter() - tc0) * 1000.0)
                if r.status_code != 201:
                    errors += 1
                    return
                created += 1
                exec_id = r.json()["id"]

                # Poll SSE until terminal committed/failed/cancelled (up to 25s).
                ts0 = time.perf_counter()
                final_status = "running"
                for _ in range(50):
                    sr = await client.get(
                        f"/api/v1/executions/{exec_id}/stream",
                        headers={**headers, "Last-Event-ID": "0"},
                    )
                    if sr.status_code != 200:
                        errors += 1
                        break
                    if "execution.committed" in sr.text:
                        final_status = "committed"
                        break
                    if "worker.task_failed" in sr.text:
                        final_status = "failed"
                        break
                    if "worker.task_cancelled" in sr.text:
                        final_status = "cancelled"
                        break
                    await asyncio.sleep(0.25)
                sse_ms.append((time.perf_counter() - ts0) * 1000.0)
                if final_status == "committed":
                    completed += 1
                elif final_status == "cancelled":
                    cancelled += 1
                else:
                    failed += 1

        await asyncio.gather(*(_one(i) for i in range(total_requests)))
        wall_s = round(time.perf_counter() - t_wall0, 2)
        ready_after = await client.get("/health/ready")
        post_ready_ok = ready_after.status_code == 200 and ready_after.json().get("status") == "ok"

    return {
        "base_url": base_url,
        "requests": total_requests,
        "concurrency": concurrency,
        "wall_seconds": wall_s,
        "created": created,
        "completed": completed,
        "cancelled": cancelled,
        "failed": failed,
        "errors": errors,
        "request_throughput_per_s": round(created / max(wall_s, 0.01), 2),
        "completion_throughput_per_s": round(completed / max(wall_s, 0.01), 2),
        "exec_create_ms": {
            "mean": round(statistics.fmean(create_ms), 2) if create_ms else 0.0,
            "p50": _pct(create_ms, 0.50),
            "p95": _pct(create_ms, 0.95),
        },
        "time_to_terminal_sse_ms": {
            "mean": round(statistics.fmean(sse_ms), 2) if sse_ms else 0.0,
            "p50": _pct(sse_ms, 0.50),
            "p95": _pct(sse_ms, 0.95),
        },
        "post_load_readiness_ok": post_ready_ok,
        "passed": errors == 0 and completed == total_requests and post_ready_ok,
    }


def main() -> None:
    result = asyncio.run(run_soak())
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
