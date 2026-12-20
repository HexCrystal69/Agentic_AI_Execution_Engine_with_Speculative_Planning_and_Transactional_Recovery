"""Canonical execution state machine, side-effect classes, and formal invariants.

All lifecycle transitions across scheduler, workers, commit coordinator, and API
MUST conform to ALLOWED_TRANSITIONS defined here.
"""

from __future__ import annotations

from enum import Enum

from agent_engine.core.errors import InvalidStateTransitionError, PolicyViolationError


class ExecutionState(str, Enum):
    """Canonical 11 states defined in README.md and ARCHITECTURE.md."""

    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SPECULATIVE = "speculative"
    VALIDATED = "validated"
    COMMITTED = "committed"
    FAILED = "failed"
    COMPENSATING = "compensating"
    COMPENSATED = "compensated"
    UNCERTAIN = "uncertain"
    CANCELLED = "cancelled"


class SideEffectClass(str, Enum):
    """Mandatory classification for every tool registered in the Tool Gateway."""

    READ_ONLY = "read_only"
    SANDBOXED_SIMULATED = "sandboxed_simulated"
    LOCAL_DB_MUTATION = "local_db_mutation"
    REVERSIBLE_EXTERNAL = "reversible_external"
    IRREVERSIBLE_EXTERNAL = "irreversible_external"


ALLOWED_TRANSITIONS: dict[ExecutionState, frozenset[ExecutionState]] = {
    ExecutionState.PENDING: frozenset({ExecutionState.READY, ExecutionState.CANCELLED}),
    ExecutionState.READY: frozenset(
        {
            ExecutionState.RUNNING,
            ExecutionState.SPECULATIVE,
            ExecutionState.CANCELLED,
        }
    ),
    ExecutionState.RUNNING: frozenset(
        {
            ExecutionState.VALIDATED,
            ExecutionState.FAILED,
            ExecutionState.UNCERTAIN,
            ExecutionState.CANCELLED,
        }
    ),
    ExecutionState.SPECULATIVE: frozenset(
        {
            ExecutionState.VALIDATED,
            ExecutionState.FAILED,
            ExecutionState.CANCELLED,
        }
    ),
    ExecutionState.VALIDATED: frozenset(
        {
            ExecutionState.COMMITTED,
            ExecutionState.FAILED,
            ExecutionState.COMPENSATING,
            ExecutionState.CANCELLED,
        }
    ),
    # Committed may only leave via an explicit authorized saga rollback.
    ExecutionState.COMMITTED: frozenset({ExecutionState.COMPENSATING}),
    ExecutionState.FAILED: frozenset(
        {
            ExecutionState.READY,
            ExecutionState.COMPENSATING,
        }
    ),
    ExecutionState.COMPENSATING: frozenset(
        {
            ExecutionState.COMPENSATED,
            ExecutionState.UNCERTAIN,
        }
    ),
    ExecutionState.UNCERTAIN: frozenset(
        {
            ExecutionState.COMMITTED,
            ExecutionState.COMPENSATED,
            ExecutionState.FAILED,
            ExecutionState.COMPENSATING,
        }
    ),
    ExecutionState.COMPENSATED: frozenset(),
    ExecutionState.CANCELLED: frozenset(),
}

STRICT_TERMINAL_STATES: frozenset[ExecutionState] = frozenset(
    {
        ExecutionState.COMPENSATED,
        ExecutionState.CANCELLED,
    }
)

SPECULATIVE_ALLOWED_SIDE_EFFECTS: frozenset[SideEffectClass] = frozenset(
    {
        SideEffectClass.READ_ONLY,
        SideEffectClass.SANDBOXED_SIMULATED,
    }
)

EXTERNAL_SIDE_EFFECT_STATES: frozenset[ExecutionState] = frozenset(
    {
        ExecutionState.RUNNING,
        ExecutionState.VALIDATED,
        ExecutionState.COMPENSATING,
    }
)


def can_transition(from_state: ExecutionState, to_state: ExecutionState) -> bool:
    """Return True if transitioning from `from_state` to `to_state` is valid."""
    return to_state in ALLOWED_TRANSITIONS[from_state]


def assert_transition(from_state: ExecutionState, to_state: ExecutionState) -> None:
    """Validate a state transition or raise InvalidStateTransitionError."""
    if not can_transition(from_state, to_state):
        raise InvalidStateTransitionError(
            f"Illegal state transition: {from_state.value} -> {to_state.value}",
            details=[{"from_state": from_state.value, "to_state": to_state.value}],
        )


def assert_tool_side_effect_allowed(
    state: ExecutionState,
    side_effect_class: SideEffectClass,
    *,
    is_speculative: bool,
    has_valid_approval: bool = False,
) -> None:
    """Enforce INV-02/08: block unsafe side effects in speculation or unapproved runs."""
    if (is_speculative or state == ExecutionState.SPECULATIVE) and (
        side_effect_class not in SPECULATIVE_ALLOWED_SIDE_EFFECTS
    ):
        raise PolicyViolationError(
            f"Speculative execution prohibits tool side-effect class '{side_effect_class.value}'.",
            details=[
                {
                    "state": state.value,
                    "is_speculative": is_speculative,
                    "side_effect_class": side_effect_class.value,
                }
            ],
        )

    if (
        side_effect_class
        in {
            SideEffectClass.LOCAL_DB_MUTATION,
            SideEffectClass.REVERSIBLE_EXTERNAL,
            SideEffectClass.IRREVERSIBLE_EXTERNAL,
        }
        and state not in EXTERNAL_SIDE_EFFECT_STATES
    ):
        raise PolicyViolationError(
            f"Side-effect class '{side_effect_class.value}' not permitted in state "
            f"'{state.value}'.",
            details=[{"state": state.value, "side_effect_class": side_effect_class.value}],
        )

    if side_effect_class == SideEffectClass.IRREVERSIBLE_EXTERNAL and not has_valid_approval:
        raise PolicyViolationError(
            "Irreversible external side effects require a valid bound human approval.",
            details=[{"side_effect_class": side_effect_class.value}],
        )


def state_machine_snapshot() -> dict[str, object]:
    """Return a JSON-serializable view of the canonical state machine."""
    return {
        "states": [state.value for state in ExecutionState],
        "strict_terminal_states": sorted(state.value for state in STRICT_TERMINAL_STATES),
        "speculative_allowed_side_effects": sorted(
            cls.value for cls in SPECULATIVE_ALLOWED_SIDE_EFFECTS
        ),
        "transitions": {
            src.value: sorted(dst.value for dst in dsts)
            for src, dsts in ALLOWED_TRANSITIONS.items()
        },
    }
