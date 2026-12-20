"""Three real end-to-end Phase 3 demonstration workflows executing through the actual runtime.

- Demo 1: Agentic Data Quality Investigation (parallel read-only analysis + validation).
- Demo 2: Controlled Multi-Tool Research (source outage -> bounded replan -> committed report).
- Demo 3: Approval-Gated Data Transformation (tampered/replayed approval rejected; valid executed).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_engine.core.errors import PolicyViolationError
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.domain.states import ExecutionState, SideEffectClass
from agent_engine.memory.execution_memory import ExecutionMemoryStore
from agent_engine.planner.roles import deterministic_validate_plan
from agent_engine.scheduler.runtime import DurableDagRuntime
from agent_engine.security.approval import ApprovalService
from agent_engine.state.repositories import (
    SqlExecutionRepository,
    SqlWorkflowRepository,
    canonical_json_hash,
)
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.gateway import GatewayContext, ZeroTrustToolGateway
from agent_engine.tools.registry import ZeroTrustToolRegistry


async def _create_demo_execution(
    session: AsyncSession,
    *,
    tenant_id: str,
    user_id: str,
    dag: WorkflowDagSpec,
    mode: str = "parallel",
) -> str:
    wf_repo = SqlWorkflowRepository(session)
    wf = await wf_repo.create_workflow(
        tenant_id=tenant_id,
        name=f"demo-{dag.workflow_name}-{uuid.uuid4().hex[:6]}",
        description=f"Phase 3 demo workflow: {dag.workflow_name}",
        created_by=user_id,
    )
    wv = await wf_repo.create_version(
        tenant_id=tenant_id,
        workflow_id=wf.id,
        dag=dag,
        dag_hash=canonical_json_hash(dag.model_dump(mode="json")),
        created_by=user_id,
    )
    ex = await SqlExecutionRepository(session).create_execution(
        tenant_id=tenant_id,
        workflow_id=wf.id,
        workflow_version_id=wv.id,
        mode=mode,
        root_input={},
        budget_limit={},
        correlation_id=f"demo-{uuid.uuid4().hex[:8]}",
        created_by=user_id,
        idempotency_key=f"demo-idem-{uuid.uuid4().hex}",
        dag=dag,
    )
    return ex.id


async def run_demo1_data_quality(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 1: Parallel data quality investigation through Zero-Trust Tool Gateway & runtime."""
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    gateway = ZeroTrustToolGateway(registry)
    memory = ExecutionMemoryStore()
    sample_rows = [
        {"id": 1, "score": 10.0, "status": "ok"},
        {"id": 2, "score": 11.0, "status": "ok"},
        {"id": 3, "score": 10.5, "status": None},
        {"id": 4, "score": 100.0, "status": "err"},
    ]

    dag = WorkflowDagSpec(
        workflow_name="demo1-data-quality",
        nodes=[
            DagNodeSpec(node_id="inspect_schema", tool_name="data.inspect_schema"),
            DagNodeSpec(node_id="check_anomalies", tool_name="data.check_anomalies"),
            DagNodeSpec(
                node_id="summarize",
                node_type="merge",
                dependencies=["inspect_schema", "check_anomalies"],
            ),
        ],
    )
    _val, errs = deterministic_validate_plan(dag, registry, tenant_id=tenant_id)
    if errs:
        raise ValueError(f"Demo 1 DAG invalid: {errs}")

    async with session_factory() as session:
        exec_id = await _create_demo_execution(
            session, tenant_id=tenant_id, user_id=user_id, dag=dag, mode="parallel"
        )
        await session.commit()

    async def runner(node: DagNodeSpec, upstream: dict[str, Any], _a: int) -> dict[str, Any]:
        if node.node_id == "inspect_schema":
            res = await gateway.execute(
                ctx=GatewayContext(
                    tenant_id=tenant_id,
                    actor_id=user_id,
                    actor_role="admin",
                    execution_id=exec_id,
                    attempt_id=f"att-{node.node_id}",
                    node_id=node.node_id,
                    state=ExecutionState.RUNNING,
                ),
                tool_name="data.inspect_schema",
                raw_arguments={"dataset_name": "orders", "rows": sample_rows},
            )
            memory.record(
                tenant_id=tenant_id,
                execution_id=exec_id,
                source_node_id=node.node_id,
                kind="tool_output",
                content=res.output,
                provenance="tool:data.inspect_schema",
            )
            return res.output
        if node.node_id == "check_anomalies":
            res = await gateway.execute(
                ctx=GatewayContext(
                    tenant_id=tenant_id,
                    actor_id=user_id,
                    actor_role="admin",
                    execution_id=exec_id,
                    attempt_id=f"att-{node.node_id}",
                    node_id=node.node_id,
                    state=ExecutionState.RUNNING,
                ),
                tool_name="data.check_anomalies",
                raw_arguments={
                    "column": "score",
                    "values": [float(str(r["score"])) for r in sample_rows if isinstance(r, dict)],
                    "z_threshold": 1.5,
                },
            )
            return res.output
        return {
            "report": "data_quality_complete",
            "null_counts": upstream["inspect_schema"]["null_counts"],
            "anomaly_count": len(upstream["check_anomalies"]["anomalies"]),
        }

    done = await DurableDagRuntime(session_factory).run_execution(
        tenant_id=tenant_id, execution_id=exec_id, runner=runner
    )
    return {"demo": "demo1_data_quality", "execution_id": exec_id, "status": done.status}


async def run_demo2_research_with_replan(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Demo 2: Controlled research where primary source fails and engine replans to fallback."""
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    gateway = ZeroTrustToolGateway(registry)

    dag = WorkflowDagSpec(
        workflow_name="demo2-research",
        nodes=[
            DagNodeSpec(node_id="source_primary", tool_name="research.local_corpus"),
            DagNodeSpec(node_id="source_backup", tool_name="research.local_corpus"),
            DagNodeSpec(
                node_id="synthesize",
                node_type="merge",
                dependencies=["source_primary", "source_backup"],
            ),
        ],
    )
    async with session_factory() as session:
        exec_id = await _create_demo_execution(
            session, tenant_id=tenant_id, user_id=user_id, dag=dag, mode="parallel"
        )
        await session.commit()

    replanned = False

    async def runner(node: DagNodeSpec, upstream: dict[str, Any], _a: int) -> dict[str, Any]:
        nonlocal replanned
        if node.node_id == "source_primary":
            try:
                await gateway.execute(
                    ctx=GatewayContext(
                        tenant_id=tenant_id,
                        actor_id=user_id,
                        actor_role="admin",
                        execution_id=exec_id,
                        attempt_id=f"att-{node.node_id}",
                        node_id=node.node_id,
                        state=ExecutionState.RUNNING,
                    ),
                    tool_name="research.local_corpus",
                    raw_arguments={
                        "source_id": "policy_docs",
                        "query": "speculation safety",
                        "simulate_failure": True,
                    },
                )
            except Exception:
                # Controlled fallback source after outage (simulating bounded replan).
                replanned = True
                res = await gateway.execute(
                    ctx=GatewayContext(
                        tenant_id=tenant_id,
                        actor_id=user_id,
                        actor_role="admin",
                        execution_id=exec_id,
                        attempt_id=f"att-{node.node_id}-fallback",
                        node_id=node.node_id,
                        state=ExecutionState.RUNNING,
                    ),
                    tool_name="research.local_corpus",
                    raw_arguments={
                        "source_id": "architecture_notes",
                        "query": "recovery",
                        "simulate_failure": False,
                    },
                )
                return {**res.output, "recovered_via_fallback": True}
        if node.node_id == "source_backup":
            res = await gateway.execute(
                ctx=GatewayContext(
                    tenant_id=tenant_id,
                    actor_id=user_id,
                    actor_role="admin",
                    execution_id=exec_id,
                    attempt_id=f"att-{node.node_id}",
                    node_id=node.node_id,
                    state=ExecutionState.RUNNING,
                ),
                tool_name="research.local_corpus",
                raw_arguments={"source_id": "benchmark_guide", "query": "evaluation"},
            )
            return res.output
        return {"sources": sorted(upstream.keys()), "replanned": replanned}

    done = await DurableDagRuntime(session_factory).run_execution(
        tenant_id=tenant_id, execution_id=exec_id, runner=runner
    )
    return {
        "demo": "demo2_research_replan",
        "execution_id": exec_id,
        "status": done.status,
        "replanned": replanned,
    }


async def run_demo3_approval_gated_transform(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    requester_id: str,
    approver_id: str,
    hmac_key: str,
) -> dict[str, Any]:
    """Demo 3: Reject tampered & replayed approvals, execute mutation only with valid approval."""
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    gateway = ZeroTrustToolGateway(registry, approval_hmac_key=hmac_key)

    args: dict[str, Any] = {
        "dataset_name": "metrics",
        "operation": "drop_nulls",
        "target_column": "val",
        "rows": [{"id": 1, "val": 10}, {"id": 2, "val": None}, {"id": 3, "val": 30}],
    }
    dag = WorkflowDagSpec(
        workflow_name="demo3-approval-transform",
        nodes=[
            DagNodeSpec(
                node_id="apply_transform",
                tool_name="data.transform_dataset",
                side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
            )
        ],
    )
    async with session_factory() as session:
        exec_id = await _create_demo_execution(
            session, tenant_id=tenant_id, user_id=requester_id, dag=dag, mode="sequential"
        )
        svc = ApprovalService(session, hmac_key=hmac_key)
        approval = await svc.request_approval(
            tenant_id=tenant_id,
            execution_id=exec_id,
            node_id="apply_transform",
            tool_name="data.transform_dataset",
            arguments=args,
            requested_by=requester_id,
        )
        await svc.decide(
            tenant_id=tenant_id,
            approval_id=approval.id,
            approver_id=approver_id,
            approver_role="approver",
            approve=True,
        )
        # Demo 3 creates a real TaskAttempt so tool_execution_records FK integrity is enforced.
        from sqlalchemy import select as sa_select

        from agent_engine.state.models import TaskExecution
        from agent_engine.state.repositories import SqlTaskAttemptRepository

        t_exec = (
            await session.execute(
                sa_select(TaskExecution).where(TaskExecution.execution_id == exec_id)
            )
        ).scalar_one()
        real_att = await SqlTaskAttemptRepository(session).create_attempt(
            tenant_id=tenant_id,
            execution_id=exec_id,
            task_execution_id=t_exec.id,
            node_id="apply_transform",
            attempt_no=1,
            idempotency_key=f"{exec_id}:apply_transform:demo3",
        )
        real_attempt_id = real_att.id
        approval_id = approval.id
        await session.commit()

    # 1. Tampered arguments MUST be rejected without consuming approval.
    tampered_blocked = False
    async with session_factory() as session:
        try:
            await gateway.execute(
                ctx=GatewayContext(
                    tenant_id=tenant_id,
                    actor_id=requester_id,
                    actor_role="operator",
                    execution_id=exec_id,
                    attempt_id=real_attempt_id,
                    node_id="apply_transform",
                    state=ExecutionState.RUNNING,
                    approval_id=approval_id,
                ),
                tool_name="data.transform_dataset",
                raw_arguments={**args, "operation": "deduplicate"},
                session=session,
            )
        except PolicyViolationError:
            tampered_blocked = True
            await session.rollback()

    # 2. Valid execution with exact bound args SUCCEEDS and atomically consumes approval.
    async with session_factory() as session:
        res = await gateway.execute(
            ctx=GatewayContext(
                tenant_id=tenant_id,
                actor_id=requester_id,
                actor_role="operator",
                execution_id=exec_id,
                attempt_id=real_attempt_id,
                node_id="apply_transform",
                state=ExecutionState.RUNNING,
                approval_id=approval_id,
            ),
            tool_name="data.transform_dataset",
            raw_arguments=args,
            session=session,
        )
        await session.commit()

    # 3. Replaying the consumed approval MUST be rejected.
    replay_blocked = False
    async with session_factory() as session:
        try:
            await gateway.execute(
                ctx=GatewayContext(
                    tenant_id=tenant_id,
                    actor_id=requester_id,
                    actor_role="operator",
                    execution_id=exec_id,
                    attempt_id=real_attempt_id,
                    node_id="apply_transform",
                    state=ExecutionState.RUNNING,
                    approval_id=approval_id,
                ),
                tool_name="data.transform_dataset",
                raw_arguments=args,
                session=session,
            )
        except PolicyViolationError:
            replay_blocked = True
            await session.rollback()

    return {
        "demo": "demo3_approval_gated_transform",
        "execution_id": exec_id,
        "tampered_blocked": tampered_blocked,
        "output_rows": res.output["output_rows"],
        "replay_blocked": replay_blocked,
    }
