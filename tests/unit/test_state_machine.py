"""Unit and security tests for the formal 11-state execution state machine."""

from __future__ import annotations

import pytest

from agent_engine.core.errors import InvalidStateTransitionError, PolicyViolationError
from agent_engine.domain.states import (
    ALLOWED_TRANSITIONS,
    STRICT_TERMINAL_STATES,
    ExecutionState,
    SideEffectClass,
    assert_tool_side_effect_allowed,
    assert_transition,
    can_transition,
    state_machine_snapshot,
)


@pytest.mark.unit
def test_all_eleven_canonical_states_present() -> None:
    expected = {
        "pending",
        "ready",
        "running",
        "speculative",
        "validated",
        "committed",
        "failed",
        "compensating",
        "compensated",
        "uncertain",
        "cancelled",
    }
    actual = {state.value for state in ExecutionState}
    assert actual == expected
    assert set(ALLOWED_TRANSITIONS.keys()) == set(ExecutionState)


@pytest.mark.unit
def test_strict_terminal_states_have_no_outgoing_transitions() -> None:
    for terminal in STRICT_TERMINAL_STATES:
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()
        for target in ExecutionState:
            assert not can_transition(terminal, target)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (ExecutionState.PENDING, ExecutionState.READY),
        (ExecutionState.READY, ExecutionState.RUNNING),
        (ExecutionState.READY, ExecutionState.SPECULATIVE),
        (ExecutionState.SPECULATIVE, ExecutionState.VALIDATED),
        (ExecutionState.SPECULATIVE, ExecutionState.CANCELLED),
        (ExecutionState.VALIDATED, ExecutionState.COMMITTED),
        (ExecutionState.COMMITTED, ExecutionState.COMPENSATING),
        (ExecutionState.COMPENSATING, ExecutionState.COMPENSATED),
        (ExecutionState.COMPENSATING, ExecutionState.UNCERTAIN),
        (ExecutionState.UNCERTAIN, ExecutionState.COMMITTED),
        (ExecutionState.UNCERTAIN, ExecutionState.COMPENSATED),
    ],
)
def test_valid_transitions_allowed(src: ExecutionState, dst: ExecutionState) -> None:
    assert_transition(src, dst)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (ExecutionState.PENDING, ExecutionState.COMMITTED),
        (ExecutionState.READY, ExecutionState.COMMITTED),
        (ExecutionState.RUNNING, ExecutionState.COMMITTED),
        (ExecutionState.SPECULATIVE, ExecutionState.COMMITTED),
        (ExecutionState.SPECULATIVE, ExecutionState.UNCERTAIN),
        (ExecutionState.COMMITTED, ExecutionState.RUNNING),
        (ExecutionState.CANCELLED, ExecutionState.READY),
        (ExecutionState.COMPENSATED, ExecutionState.COMMITTED),
    ],
)
def test_illegal_transitions_rejected(src: ExecutionState, dst: ExecutionState) -> None:
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(src, dst)


@pytest.mark.unit
@pytest.mark.security
@pytest.mark.parametrize(
    "forbidden_class",
    [
        SideEffectClass.LOCAL_DB_MUTATION,
        SideEffectClass.REVERSIBLE_EXTERNAL,
        SideEffectClass.IRREVERSIBLE_EXTERNAL,
    ],
)
def test_speculative_state_blocks_side_effects(forbidden_class: SideEffectClass) -> None:
    with pytest.raises(PolicyViolationError):
        assert_tool_side_effect_allowed(
            ExecutionState.SPECULATIVE,
            forbidden_class,
            is_speculative=True,
            has_valid_approval=True,
        )


@pytest.mark.unit
@pytest.mark.security
def test_speculative_allows_read_only_and_simulated() -> None:
    assert_tool_side_effect_allowed(
        ExecutionState.SPECULATIVE, SideEffectClass.READ_ONLY, is_speculative=True
    )
    assert_tool_side_effect_allowed(
        ExecutionState.SPECULATIVE, SideEffectClass.SANDBOXED_SIMULATED, is_speculative=True
    )


@pytest.mark.unit
@pytest.mark.security
def test_irreversible_external_requires_approval() -> None:
    with pytest.raises(PolicyViolationError, match="human approval"):
        assert_tool_side_effect_allowed(
            ExecutionState.RUNNING,
            SideEffectClass.IRREVERSIBLE_EXTERNAL,
            is_speculative=False,
            has_valid_approval=False,
        )

    assert_tool_side_effect_allowed(
        ExecutionState.RUNNING,
        SideEffectClass.IRREVERSIBLE_EXTERNAL,
        is_speculative=False,
        has_valid_approval=True,
    )


@pytest.mark.unit
def test_state_machine_snapshot_is_complete() -> None:
    snap = state_machine_snapshot()
    assert len(snap["states"]) == 11  # type: ignore[arg-type]
    assert "committed" in snap["transitions"]  # type: ignore[operator]
