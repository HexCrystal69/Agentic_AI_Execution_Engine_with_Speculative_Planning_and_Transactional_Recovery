"""Run all 7 Phase 3 & Phase 4 demonstrations against real PostgreSQL and record invariants."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import uuid
from pathlib import Path

from agent_engine.auth.permissions import RoleName
from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.demos.phase3_demos import (
    run_demo1_data_quality,
    run_demo2_research_with_replan,
    run_demo3_approval_gated_transform,
)
from agent_engine.demos.phase4_demos import (
    run_phase4_demo1_speculative_research,
    run_phase4_demo2_conflict_safe_transform,
    run_phase4_demo3_crash_recovery,
    run_phase4_demo4_saga_compensation,
)
from agent_engine.state.database import build_async_engine, build_session_factory

REPORT_PATH = Path("reports/prompt8_7_demos.json")


def _write_demos_report(items: list[dict[str, object]]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps({"demos": items, "all_passed": all(x["passed"] for x in items)}, indent=2),
        encoding="utf-8",
    )


async def main() -> None:
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    hmac_key = secrets.token_hex(24)
    cfg = Settings(
        app_env="test",
        secret_key=secrets.token_hex(24),
        approval_hmac_key=hmac_key,
        database_url=db_url,
    )
    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        s = uuid.uuid4().hex[:6]
        async with factory() as session:
            svc = AuthService(session, cfg)
            t, admin, _ = await svc.register_tenant_admin(
                tenant_name=f"p8demo-{s}",
                email=f"adm-{s}@demo.local",
                password=f"Demo!{secrets.token_hex(10)}",
            )
            op, _ = await svc.provision_member(
                tenant_id=t.id,
                actor_id=admin.id,
                actor_role="admin",
                email=f"op-{s}@demo.local",
                password=f"Demo!{secrets.token_hex(10)}",
                role_name=RoleName.OPERATOR,
            )
            appr, _ = await svc.provision_member(
                tenant_id=t.id,
                actor_id=admin.id,
                actor_role="admin",
                email=f"appr-{s}@demo.local",
                password=f"Demo!{secrets.token_hex(10)}",
                role_name=RoleName.APPROVER,
            )
            await session.commit()
            tid, aid, oid, apid = t.id, admin.id, op.id, appr.id

        d1 = await run_demo1_data_quality(factory, tenant_id=tid, user_id=aid)
        d2 = await run_demo2_research_with_replan(factory, tenant_id=tid, user_id=aid)
        d3 = await run_demo3_approval_gated_transform(
            factory, tenant_id=tid, requester_id=oid, approver_id=apid, hmac_key=hmac_key
        )
        d4 = await run_phase4_demo1_speculative_research(factory, tenant_id=tid, user_id=aid)
        d5 = await run_phase4_demo2_conflict_safe_transform(factory, tenant_id=tid, user_id=aid)
        d6 = await run_phase4_demo3_crash_recovery(factory, tenant_id=tid, user_id=aid)
        d7 = await run_phase4_demo4_saga_compensation(factory, tenant_id=tid, user_id=aid)

        items = [
            {
                **d1,
                "execution_path": "direct_runtime_pg_gateway",
                "expected_invariant": "parallel read-only analysis + merge committed",
                "passed": d1["status"] == "committed",
            },
            {
                **d2,
                "execution_path": "direct_runtime_pg_gateway_simulated_outage",
                "expected_invariant": "source outage falls back cleanly and commits",
                "passed": d2["status"] == "committed" and d2["replanned"] is True,
            },
            {
                **d3,
                "execution_path": "direct_runtime_pg_gateway_hmac_approval",
                "expected_invariant": "tampered & replayed approvals blocked; valid executes once",
                "passed": d3["tampered_blocked"]
                and d3["replay_blocked"]
                and d3["output_rows"] == 2,
            },
            {
                **d4,
                "execution_path": "direct_speculative_runtime_pg",
                "expected_invariant": "winner committed & losing sibling pruned atomically",
                "passed": d4["committed"]
                and d4["winner"] == "focused"
                and d4["cancelled_siblings"] == 1,
            },
            {
                **d5,
                "execution_path": "direct_commit_coordinator_pg_occ",
                "expected_invariant": "first writer commits; concurrent second aborts occ_conflict",
                "passed": d5["tx_a_committed"]
                and not d5["tx_b_committed"]
                and d5["tx_b_reason"] == "occ_conflict",
            },
            {
                **d6,
                "execution_path": "direct_checkpoint_recovery_pg",
                "expected_invariant": "stale worker blocked, corrupt cp skipped, load preserved",
                "passed": d6["stale_worker_blocked"]
                and d6["corrupted_skipped"] == 1
                and d6["preserved_nodes"] == ["load"],
            },
            {
                **d7,
                "execution_path": "direct_saga_registry_simulated_services_pg",
                "expected_invariant": (
                    "reverse compensation restores balance=500, inventory=0, staged=False"
                ),
                "passed": d7["compensated"] == ["stage", "reserve", "debit"]
                and d7["restored_balance"] == 500.0
                and d7["restored_inventory"] == 0
                and not d7["shipment_staged"],
            },
        ]
        _write_demos_report(items)
        print(json.dumps({"all_passed": all(x["passed"] for x in items), "count": len(items)}))
        for it in items:
            tag = "PASS" if it["passed"] else "FAIL"
            eid = str(it["execution_id"])[:12]
            print(f"  [{tag}] {it['demo']} exec={eid}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
