"""Behavioral unit and real-PostgreSQL integration tests for workers/tasks.py."""

from __future__ import annotations

import os
import secrets
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.domain.schemas import WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.state.models import (
    ExecutionEvent,
    TaskAttempt,
    TaskExecution,
    TenantMembership,
    ToolExecutionRecord,
    Workflow,
    WorkflowExecution,
    WorkflowVersion,
)
from agent_engine.state.repositories import SqlTaskAttemptRepository, canonical_json_hash
from agent_engine.workers.tasks import (
    _build_tool_arguments,
    _resolve_actor_role,
    execute_fenced_attempt,
)

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "")


def test_build_tool_arguments_variants() -> None:
    # Explicit metadata arguments win over root_input derivation.
    assert _build_tool_arguments(
        tool_name="data.inspect_schema",
        root_input={"dataset_name": "ignored"},
        node_metadata={"arguments": {"dataset_name": "explicit", "rows": [{"id": "X"}]}},
    ) == {"dataset_name": "explicit", "rows": [{"id": "X"}]}

    rows = [{"id": "A", "amount": 10}, {"id": "B", "amount": None}, {"id": "C", "amount": 0}]
    assert _build_tool_arguments(
        tool_name="data.inspect_schema",
        root_input={"dataset_name": "ds1", "rows": rows},
        node_metadata={},
    ) == {"dataset_name": "ds1", "rows": rows}

    assert _build_tool_arguments(
        tool_name="data.check_anomalies",
        root_input={"column": "amount", "rows": rows},
        node_metadata={},
    ) == {"column": "amount", "values": [10.0, 0.0]}

    assert _build_tool_arguments(
        tool_name="data.check_anomalies",
        root_input={"column": "amount"},
        node_metadata={},
    ) == {"column": "amount", "values": [0.0]}

    assert _build_tool_arguments(
        tool_name="research.local_corpus",
        root_input={"source_id": "architecture_notes", "query": "OCC"},
        node_metadata={},
    ) == {"source_id": "architecture_notes", "query": "OCC"}

    assert _build_tool_arguments(
        tool_name="data.transform_dataset",
        root_input={"dataset_name": "ds1", "rows": rows, "operation": "fill_median"},
        node_metadata={},
    ) == {
        "dataset_name": "ds1",
        "operation": "fill_median",
        "target_column": "amount",
        "rows": rows,
    }

    assert _build_tool_arguments(
        tool_name="custom.tool",
        root_input={"k": "v"},
        node_metadata={},
    ) == {"k": "v"}


@pytest.mark.asyncio
@pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DATABASE_URL not set")
async def test_worker_tasks_gateway_downstream_cancel_and_failure() -> None:
    engine = build_async_engine(TEST_DB_URL)
    factory = build_session_factory(engine)
    try:
        async with factory() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=TEST_DB_URL,
            )
            suf = uuid.uuid4().hex[:6]
            tenant, admin, _ = await AuthService(s, cfg).register_tenant_admin(
                tenant_name=f"wtask-{suf}",
                email=f"wtask-{suf}@t.local",
                password=f"Wt!{secrets.token_hex(10)}",
            )
            assert await _resolve_actor_role(s, tenant_id=tenant.id, user_id=None) == "viewer"
            assert (
                await _resolve_actor_role(s, tenant_id=tenant.id, user_id="missing-user")
                == "viewer"
            )
            assert await _resolve_actor_role(s, tenant_id=tenant.id, user_id=admin.id) == "admin"

            wf = Workflow(tenant_id=tenant.id, name=f"wt_wf_{suf}", created_by=admin.id)
            s.add(wf)
            await s.flush()

            # 1) 2-node DAG: step_1 -> step_2 (tests real tool gateway + downstream dispatch!)
            dag2 = WorkflowDagSpec.model_validate(
                {
                    "workflow_name": "wt_two_step",
                    "nodes": [
                        {
                            "node_id": "step_1",
                            "tool_name": "data.inspect_schema",
                            "side_effect_class": "read_only",
                            "dependencies": [],
                        },
                        {
                            "node_id": "step_2",
                            "tool_name": "data.check_anomalies",
                            "side_effect_class": "read_only",
                            "dependencies": ["step_1"],
                        },
                    ],
                }
            )
            wv = WorkflowVersion(
                tenant_id=tenant.id,
                workflow_id=wf.id,
                version_number=1,
                dag_hash=canonical_json_hash(dag2.model_dump(mode="json")),
                dag_json=dag2.model_dump(mode="json"),
                created_by=admin.id,
            )
            s.add(wv)
            await s.flush()

            rows = [
                {"id": "A", "amount": 10},
                {"id": "B", "amount": None},
                {"id": "C", "amount": 0},
                {"id": "D", "amount": 25},
            ]
            ex = WorkflowExecution(
                tenant_id=tenant.id,
                workflow_id=wf.id,
                workflow_version_id=wv.id,
                mode="sequential",
                status="pending",
                root_input={"dataset_name": "fx_wt", "rows": rows},
                correlation_id="wt-corr-1",
                idempotency_key=f"wt-ex-{suf}",
                created_by=admin.id,
            )
            s.add(ex)
            await s.flush()
            tk1 = TaskExecution(
                tenant_id=tenant.id,
                execution_id=ex.id,
                node_id="step_1",
                state=ExecutionState.READY.value,
                attempt_count=1,
            )
            tk2 = TaskExecution(
                tenant_id=tenant.id,
                execution_id=ex.id,
                node_id="step_2",
                state=ExecutionState.PENDING.value,
                attempt_count=0,
            )
            s.add_all([tk1, tk2])
            await s.flush()
            att1 = await SqlTaskAttemptRepository(s).create_attempt(
                tenant_id=tenant.id,
                execution_id=ex.id,
                task_execution_id=tk1.id,
                node_id="step_1",
                attempt_no=1,
                idempotency_key=f"wt:{ex.id}:step_1:a1",
            )
            await s.commit()
            tid, uid, wv_id, ex_id, att1_id, wf_id = (
                tenant.id,
                admin.id,
                wv.id,
                ex.id,
                att1.id,
                wf.id,
            )

        res1 = await execute_fenced_attempt(
            database_url=TEST_DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=att1_id,
            node_id="step_1",
            worker_id="wt-worker-1",
            celery_task_id="ct-1",
            dispatch_downstream=True,
        )
        assert res1["status"] == "committed"
        assert res1["gateway_decision"] == "allow"

        # Duplicate redelivery MUST skip idempotently.
        dup = await execute_fenced_attempt(
            database_url=TEST_DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=att1_id,
            node_id="step_1",
            worker_id="wt-worker-dup",
            celery_task_id="ct-dup",
        )
        assert dup["status"] == "skipped_duplicate_or_leased"

        # Verify ToolExecutionRecord persisted and step_2 moved to READY with attempt 1.
        async with factory() as s:
            await _assert_step1_and_fetch_step2(s, tid=tid, ex_id=ex_id)
            att2 = (
                await s.execute(
                    select(TaskAttempt).where(
                        TaskAttempt.tenant_id == tid,
                        TaskAttempt.execution_id == ex_id,
                        TaskAttempt.node_id == "step_2",
                    )
                )
            ).scalar_one()
            att2_id = att2.id

        res2 = await execute_fenced_attempt(
            database_url=TEST_DB_URL,
            tenant_id=tid,
            execution_id=ex_id,
            attempt_id=att2_id,
            node_id="step_2",
            worker_id="wt-worker-2",
            celery_task_id="ct-2",
            dispatch_downstream=True,
        )
        assert res2["status"] == "committed"

        async with factory() as s:
            ex_row = await s.get(WorkflowExecution, ex_id)
            assert ex_row is not None and ex_row.status == "committed"
            evs = (
                (
                    await s.execute(
                        select(ExecutionEvent.event_type).where(
                            ExecutionEvent.tenant_id == tid,
                            ExecutionEvent.execution_id == ex_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert "worker.tool_executed" in evs
            assert "execution.committed" in evs

            # 2) Cancel-requested path: skips tool invocation and cancels cleanly.
            ex_c = WorkflowExecution(
                tenant_id=tid,
                workflow_id=wf_id,
                workflow_version_id=wv_id,
                mode="sequential",
                status="pending",
                cancel_requested=True,
                root_input={"dataset_name": "fx_c", "rows": rows},
                correlation_id="wt-cancel",
                idempotency_key=f"wt-c-{suf}",
                created_by=uid,
            )
            s.add(ex_c)
            await s.flush()
            tk_c = TaskExecution(
                tenant_id=tid,
                execution_id=ex_c.id,
                node_id="step_1",
                state=ExecutionState.READY.value,
                attempt_count=1,
            )
            s.add(tk_c)
            await s.flush()
            att_c = await SqlTaskAttemptRepository(s).create_attempt(
                tenant_id=tid,
                execution_id=ex_c.id,
                task_execution_id=tk_c.id,
                node_id="step_1",
                attempt_no=1,
                idempotency_key=f"wt:{ex_c.id}:step_1:a1",
            )
            await s.commit()
            ex_c_id, att_c_id = ex_c.id, att_c.id

        res_c = await execute_fenced_attempt(
            database_url=TEST_DB_URL,
            tenant_id=tid,
            execution_id=ex_c_id,
            attempt_id=att_c_id,
            node_id="step_1",
            worker_id="wt-worker-c",
            celery_task_id="ct-c",
        )
        assert res_c["status"] == "cancelled"

        # 3) Tool Gateway denial path: downgrade membership role to viewer -> PolicyViolationError!
        async with factory() as s:
            mem = (
                await s.execute(
                    select(TenantMembership).where(
                        TenantMembership.tenant_id == tid, TenantMembership.user_id == uid
                    )
                )
            ).scalar_one()
            mem.role_name = "viewer"
            ex_f = WorkflowExecution(
                tenant_id=tid,
                workflow_id=wf_id,
                workflow_version_id=wv_id,
                mode="sequential",
                status="pending",
                root_input={"dataset_name": "fx_f", "rows": rows},
                correlation_id="wt-fail",
                idempotency_key=f"wt-f-{suf}",
                created_by=uid,
            )
            s.add(ex_f)
            await s.flush()
            tk_f = TaskExecution(
                tenant_id=tid,
                execution_id=ex_f.id,
                node_id="step_1",
                state=ExecutionState.READY.value,
                attempt_count=1,
            )
            s.add(tk_f)
            await s.flush()
            att_f = await SqlTaskAttemptRepository(s).create_attempt(
                tenant_id=tid,
                execution_id=ex_f.id,
                task_execution_id=tk_f.id,
                node_id="step_1",
                attempt_no=1,
                idempotency_key=f"wt:{ex_f.id}:step_1:a1",
            )
            await s.commit()
            ex_f_id, att_f_id = ex_f.id, att_f.id

        res_f = await execute_fenced_attempt(
            database_url=TEST_DB_URL,
            tenant_id=tid,
            execution_id=ex_f_id,
            attempt_id=att_f_id,
            node_id="step_1",
            worker_id="wt-worker-f",
            celery_task_id="ct-f",
        )
        assert res_f["status"] == "failed"
        assert res_f["error"]["error_type"] == "PolicyViolationError"
    finally:
        await engine.dispose()


async def _assert_step1_and_fetch_step2(s: AsyncSession, *, tid: str, ex_id: str) -> None:
    recs = (
        (
            await s.execute(
                select(ToolExecutionRecord).where(
                    ToolExecutionRecord.tenant_id == tid,
                    ToolExecutionRecord.execution_id == ex_id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(recs) == 1
    assert recs[0].tool_name == "data.inspect_schema"
    assert recs[0].policy_decision == "allow"
    tk1 = (
        await s.execute(
            select(TaskExecution).where(
                TaskExecution.tenant_id == tid,
                TaskExecution.execution_id == ex_id,
                TaskExecution.node_id == "step_1",
            )
        )
    ).scalar_one()
    assert tk1.output_json is not None
    assert tk1.output_json["result"]["missing_by_column"]["amount"] == ["B"]
    tk2 = (
        await s.execute(
            select(TaskExecution).where(
                TaskExecution.tenant_id == tid,
                TaskExecution.execution_id == ex_id,
                TaskExecution.node_id == "step_2",
            )
        )
    ).scalar_one()
    assert tk2.state == ExecutionState.READY.value
