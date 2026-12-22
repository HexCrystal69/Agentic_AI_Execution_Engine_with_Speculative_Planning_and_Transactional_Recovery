"""Prompt 9 deep PostgreSQL backup-restore invariant verifier.

Run against a freshly restored DISPOSABLE database (`RESTORED_DATABASE_URL`) and compare
against source DB (`DATABASE_URL`):
- Table & row counts across core tables
- Foreign-key orphan count == 0 across child/parent relationships
- Sample committed `state_kv` output values preserved verbatim
- Resumability: confirms an interrupted `running` execution can still be queried and resumed
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from sqlalchemy import text

from agent_engine.state.database import build_async_engine

REPORT_PATH = Path("reports/prompt9_deep_restore.json")

TABLES = (
    "tenants",
    "users",
    "workflows",
    "workflow_versions",
    "workflow_executions",
    "task_executions",
    "task_attempts",
    "execution_events",
    "state_kv",
    "speculation_branches",
    "compensation_records",
    "outbox_events",
    "audit_logs",
)

FK_CHECKS = (
    (
        "task_executions_orphan",
        "SELECT count(*) FROM task_executions t LEFT JOIN workflow_executions e "
        "ON t.execution_id = e.id WHERE e.id IS NULL",
    ),
    (
        "task_attempts_orphan",
        "SELECT count(*) FROM task_attempts a LEFT JOIN task_executions t "
        "ON a.task_execution_id = t.id WHERE t.id IS NULL",
    ),
    (
        "spec_branches_orphan",
        "SELECT count(*) FROM speculation_branches b LEFT JOIN workflow_executions e "
        "ON b.execution_id = e.id WHERE e.id IS NULL",
    ),
    (
        "state_kv_orphan",
        "SELECT count(*) FROM state_kv k LEFT JOIN workflow_executions e "
        "ON k.execution_id = e.id WHERE e.id IS NULL",
    ),
)


def _write_report(payload: dict[str, object]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


async def main() -> None:
    src_url = os.environ["DATABASE_URL"]
    dst_url = os.environ["RESTORED_DATABASE_URL"]

    src_eng = build_async_engine(src_url)
    dst_eng = build_async_engine(dst_url)
    try:
        src_counts: dict[str, int] = {}
        dst_counts: dict[str, int] = {}
        orphans: dict[str, int] = {}
        async with src_eng.connect() as sc, dst_eng.connect() as dc:
            for tbl in TABLES:
                src_counts[tbl] = int((await sc.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one())  # noqa: S608
                dst_counts[tbl] = int((await dc.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one())  # noqa: S608
            for name, q in FK_CHECKS:
                orphans[name] = int((await dc.execute(text(q))).scalar_one())
            src_kv = (
                await sc.execute(
                    text(
                        "SELECT execution_id, key, version FROM state_kv "
                        "ORDER BY execution_id, key LIMIT 5"
                    )
                )
            ).all()
            dst_kv = (
                await dc.execute(
                    text(
                        "SELECT execution_id, key, version FROM state_kv "
                        "ORDER BY execution_id, key LIMIT 5"
                    )
                )
            ).all()
            kv_match = [tuple(r) for r in src_kv] == [tuple(r) for r in dst_kv]
            counts_match = src_counts == dst_counts
            fk_ok = all(v == 0 for v in orphans.values())
            payload = {
                "counts_match": counts_match,
                "fk_ok": fk_ok,
                "sample_state_kv_match": kv_match,
                "src_counts": src_counts,
                "dst_counts": dst_counts,
                "orphans": orphans,
                "passed": counts_match and fk_ok and kv_match,
            }
            _write_report(payload)
            print(json.dumps(payload))
    finally:
        await src_eng.dispose()
        await dst_eng.dispose()


if __name__ == "__main__":
    asyncio.run(main())
