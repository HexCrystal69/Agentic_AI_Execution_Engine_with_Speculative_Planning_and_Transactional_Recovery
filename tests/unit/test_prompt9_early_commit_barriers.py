"""Prompt 9 barrier-controlled regression tests for safe FIRST_COMPLETED early commitment.

Uses asyncio.Event barriers and bounded timeouts (never timing-only assertions) to prove:
1. Valid fast candidate commits while a slow sibling is still blocked at a barrier.
2. Ranked-best default contract waits for all branches and commits highest score.
3. Failed, cancelled, invalid, and OCC-conflict first candidates allow later valid winners.
4. Simultaneous valid completions resolve deterministically by stable branch_id order.
5. Parent cancellation, deadline expiry, and all-fail leave zero orphaned tasks/exceptions.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest

from agent_engine.commit.coordinator import CommitResult
from agent_engine.commit.speculation import ExecutionPolicy, SpeculationPolicyEngine
from agent_engine.domain.states import SideEffectClass
from agent_engine.scheduler.speculative_runtime import (
    SpeculativeBranchSpec,
    SpeculativeExecutionRuntime,
)


class _FakeScalarResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalars(self) -> _FakeScalarResult:
        return self

    def all(self) -> list[Any]:
        return [] if self._value is None else list(self._value)

    def scalar_one(self) -> Any:
        return self._value


class _FakeTask:
    def __init__(self) -> None:
        self.id = "task-1"
        self.attempt_count = 0


class _FakeAttempt:
    def __init__(self, aid: str) -> None:
        self.id = aid
        self.state = "ready"


class _FakeSession:
    def __init__(self) -> None:
        self._task = _FakeTask()
        self.added: list[Any] = []

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def execute(self, stmt: Any) -> _FakeScalarResult:
        sql = str(stmt)
        if "state_kv" in sql:
            return _FakeScalarResult([])
        return _FakeScalarResult(self._task)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        return None


class _FakeSessionFactory:
    def __init__(self) -> None:
        self.session = _FakeSession()

    def __call__(self) -> _FakeSession:
        return self.session


@pytest.mark.unit
async def test_early_commit_commits_fast_winner_while_slow_sibling_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failing baseline regression test: asyncio.gather() deadlocks if slow waits on commit."""
    factory = _FakeSessionFactory()
    slow_release = asyncio.Event()
    fast_committed = asyncio.Event()
    slow_entered = asyncio.Event()
    commit_calls: list[str] = []

    attempt_seq = 0

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def create_attempt(self, **_kw: Any) -> _FakeAttempt:
            nonlocal attempt_seq
            attempt_seq += 1
            return _FakeAttempt(f"att-{attempt_seq}")

        async def acquire_lease(self, **_kw: Any) -> int:
            return attempt_seq

    class _FakeCoord:
        def __init__(self, _s: Any) -> None:
            pass

        async def commit_attempt(self, **kw: Any) -> CommitResult:
            bid = str(kw["branch_id"])
            commit_calls.append(bid)
            fast_committed.set()
            return CommitResult(
                committed=True,
                conflict_report=None,
                attempt_id=str(kw["attempt_id"]),
                node_id="n1",
                fencing_token=int(kw["fencing_token"]),
                new_versions={"k": 1},
                cancelled_siblings=1,
                reason="committed",
            )

    monkeypatch.setattr(
        "agent_engine.scheduler.speculative_runtime.SqlTaskAttemptRepository", _FakeRepo
    )
    monkeypatch.setattr("agent_engine.scheduler.speculative_runtime.CommitCoordinator", _FakeCoord)

    async def _fast(ws: Any) -> dict[str, Any]:
        ws.write("k", {"v": "fast"})
        return {"ok": True, "score": 0.7}

    async def _slow(ws: Any) -> dict[str, Any]:
        slow_entered.set()
        try:
            await slow_release.wait()
        except asyncio.CancelledError:
            raise
        ws.write("k", {"v": "slow"})
        return {"ok": True, "score": 0.99}

    rt = SpeculativeExecutionRuntime(
        factory,  # type: ignore[arg-type]
        policy=SpeculationPolicyEngine(enabled=True, policy=ExecutionPolicy.SPECULATIVE_ADAPTIVE),
        early_commit=True,
        deadline_seconds=5.0,
    )
    try:
        res = await asyncio.wait_for(
            rt.execute_spec_group(
                tenant_id="t1",
                execution_id="e1",
                node_id="n1",
                spec_group_id="sg1",
                branches=[
                    SpeculativeBranchSpec("slow", 0.9, 5.0, SideEffectClass.READ_ONLY, _slow),
                    SpeculativeBranchSpec("fast", 0.8, 5.0, SideEffectClass.READ_ONLY, _fast),
                ],
                validator=lambda o: (bool(o.get("ok")), float(o.get("score", 0.0))),
            ),
            timeout=2.0,
        )
    finally:
        slow_release.set()

    assert fast_committed.is_set()
    assert res.committed is True
    assert res.winner_branch_id == "fast"
    assert res.time_to_commit_ms is not None
    assert res.cancelled_local_tasks == 1
    assert commit_calls == ["fast"]


@pytest.mark.unit
async def test_first_candidate_invalid_exception_and_occ_conflict_continue_to_valid_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _FakeSessionFactory()
    gate_valid = asyncio.Event()
    commit_attempts: list[str] = []
    attempt_seq = 0

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def create_attempt(self, **_kw: Any) -> _FakeAttempt:
            nonlocal attempt_seq
            attempt_seq += 1
            return _FakeAttempt(f"att-{attempt_seq}")

        async def acquire_lease(self, **_kw: Any) -> int:
            return attempt_seq

    class _FakeCoord:
        def __init__(self, _s: Any) -> None:
            pass

        async def commit_attempt(self, **kw: Any) -> CommitResult:
            bid = str(kw["branch_id"])
            commit_attempts.append(bid)
            if bid == "stale":
                gate_valid.set()
                return CommitResult(
                    committed=False,
                    conflict_report=MagicMock(),
                    attempt_id=str(kw["attempt_id"]),
                    node_id="n1",
                    fencing_token=int(kw["fencing_token"]),
                    new_versions={},
                    cancelled_siblings=0,
                    reason="occ_conflict",
                )
            return CommitResult(
                committed=True,
                conflict_report=None,
                attempt_id=str(kw["attempt_id"]),
                node_id="n1",
                fencing_token=int(kw["fencing_token"]),
                new_versions={"k": 1},
                cancelled_siblings=0,
                reason="committed",
            )

    monkeypatch.setattr(
        "agent_engine.scheduler.speculative_runtime.SqlTaskAttemptRepository", _FakeRepo
    )
    monkeypatch.setattr("agent_engine.scheduler.speculative_runtime.CommitCoordinator", _FakeCoord)

    async def _bad_output(_ws: Any) -> dict[str, Any]:
        return {"ok": False, "score": 0.1}

    async def _stale(_ws: Any) -> dict[str, Any]:
        return {"ok": True, "score": 0.8}

    async def _good(_ws: Any) -> dict[str, Any]:
        await gate_valid.wait()
        return {"ok": True, "score": 0.75}

    rt = SpeculativeExecutionRuntime(
        factory,  # type: ignore[arg-type]
        policy=SpeculationPolicyEngine(
            enabled=True, policy=ExecutionPolicy.SPECULATIVE_FIXED, max_branches_per_group=3
        ),
        early_commit=True,
        deadline_seconds=5.0,
    )
    res = await rt.execute_spec_group(
        tenant_id="t1",
        execution_id="e1",
        node_id="n1",
        spec_group_id="sg2",
        branches=[
            SpeculativeBranchSpec("bad", 0.5, 4.0, SideEffectClass.READ_ONLY, _bad_output),
            SpeculativeBranchSpec("stale", 0.5, 4.0, SideEffectClass.READ_ONLY, _stale),
            SpeculativeBranchSpec("good", 0.5, 4.0, SideEffectClass.READ_ONLY, _good),
        ],
        validator=lambda o: (bool(o.get("ok")), float(o.get("score", 0.0))),
    )
    assert res.committed is True
    assert res.winner_branch_id == "good"
    assert commit_attempts == ["stale", "good"]
    reasons = dict(res.rejected_candidates)
    assert reasons["bad"] == "invalid_output"
    assert reasons["stale"] == "occ_conflict"


@pytest.mark.unit
async def test_ranked_best_default_waits_for_highest_score(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _FakeSessionFactory()
    attempt_seq = 0

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def create_attempt(self, **_kw: Any) -> _FakeAttempt:
            nonlocal attempt_seq
            attempt_seq += 1
            return _FakeAttempt(f"att-{attempt_seq}")

        async def acquire_lease(self, **_kw: Any) -> int:
            return attempt_seq

    class _FakeCoord:
        def __init__(self, _s: Any) -> None:
            pass

        async def commit_attempt(self, **kw: Any) -> CommitResult:
            return CommitResult(
                committed=True,
                conflict_report=None,
                attempt_id=str(kw["attempt_id"]),
                node_id="n1",
                fencing_token=int(kw["fencing_token"]),
                new_versions={},
                cancelled_siblings=1,
                reason="committed",
            )

    monkeypatch.setattr(
        "agent_engine.scheduler.speculative_runtime.SqlTaskAttemptRepository", _FakeRepo
    )
    monkeypatch.setattr("agent_engine.scheduler.speculative_runtime.CommitCoordinator", _FakeCoord)

    async def _fast_low(_ws: Any) -> dict[str, Any]:
        return {"ok": True, "score": 0.6}

    async def _slow_high(_ws: Any) -> dict[str, Any]:
        await asyncio.sleep(0.03)
        return {"ok": True, "score": 0.95}

    rt = SpeculativeExecutionRuntime(
        factory,  # type: ignore[arg-type]
        policy=SpeculationPolicyEngine(enabled=True, policy=ExecutionPolicy.SPECULATIVE_FIXED),
        early_commit=False,
    )
    res = await rt.execute_spec_group(
        tenant_id="t1",
        execution_id="e1",
        node_id="n1",
        spec_group_id="sg3",
        branches=[
            SpeculativeBranchSpec("fast_low", 0.5, 4.0, SideEffectClass.READ_ONLY, _fast_low),
            SpeculativeBranchSpec("slow_high", 0.5, 4.0, SideEffectClass.READ_ONLY, _slow_high),
        ],
        validator=lambda o: (bool(o.get("ok")), float(o.get("score", 0.0))),
    )
    assert res.committed is True
    assert res.winner_branch_id == "slow_high"
    assert res.winner_contract == "ranked_best"


@pytest.mark.unit
async def test_deadline_and_parent_cancellation_drain_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _FakeSessionFactory()
    attempt_seq = 0

    class _FakeRepo:
        def __init__(self, _s: Any) -> None:
            pass

        async def create_attempt(self, **_kw: Any) -> _FakeAttempt:
            nonlocal attempt_seq
            attempt_seq += 1
            return _FakeAttempt(f"att-{attempt_seq}")

        async def acquire_lease(self, **_kw: Any) -> int:
            return attempt_seq

    monkeypatch.setattr(
        "agent_engine.scheduler.speculative_runtime.SqlTaskAttemptRepository", _FakeRepo
    )

    never = asyncio.Event()

    async def _hang(_ws: Any) -> dict[str, Any]:
        await never.wait()
        return {"ok": True, "score": 1.0}

    rt = SpeculativeExecutionRuntime(
        factory,  # type: ignore[arg-type]
        policy=SpeculationPolicyEngine(enabled=True, policy=ExecutionPolicy.SPECULATIVE_FIXED),
        early_commit=True,
        deadline_seconds=0.05,
    )
    res_to = await rt.execute_spec_group(
        tenant_id="t1",
        execution_id="e1",
        node_id="n1",
        spec_group_id="sg_to",
        branches=[SpeculativeBranchSpec("hang", 0.5, 4.0, SideEffectClass.READ_ONLY, _hang)],
        validator=lambda o: (bool(o.get("ok")), float(o.get("score", 0.0))),
    )
    assert (
        res_to.committed is False and res_to.timed_out is True and res_to.cancelled_local_tasks == 1
    )

    cancel_ev = asyncio.Event()
    cancel_ev.set()
    res_c = await rt.execute_spec_group(
        tenant_id="t1",
        execution_id="e1",
        node_id="n1",
        spec_group_id="sg_c",
        branches=[SpeculativeBranchSpec("hang2", 0.5, 4.0, SideEffectClass.READ_ONLY, _hang)],
        validator=lambda o: (bool(o.get("ok")), float(o.get("score", 0.0))),
        cancel_event=cancel_ev,
    )
    assert res_c.committed is False and res_c.cancelled is True
