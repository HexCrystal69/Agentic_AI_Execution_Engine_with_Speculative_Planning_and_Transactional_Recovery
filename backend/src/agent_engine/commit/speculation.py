"""Speculation admission policy enforcing INV-02, confidence, cost, and branch caps."""

from __future__ import annotations

from dataclasses import dataclass

from agent_engine.domain.states import SPECULATIVE_ALLOWED_SIDE_EFFECTS, SideEffectClass


@dataclass(frozen=True)
class SpeculationAdmissionRequest:
    spec_group_id: str
    branch_id: str
    side_effect_class: SideEffectClass
    confidence: float
    estimated_cost: float
    active_branches_in_group: int
    remaining_budget: float
    requires_gpu: bool = False
    available_gpu_slots: int = 1


@dataclass(frozen=True)
class SpeculationDecision:
    allowed: bool
    reason: str


class SpeculationPolicyEngine:
    """Fail-closed admission controller for speculative branch execution."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        max_branches_per_group: int = 3,
        min_confidence: float = 0.25,
        max_branch_cost: float = 100.0,
    ) -> None:
        self._enabled = enabled
        self._max_branches = max(1, max_branches_per_group)
        self._min_confidence = min_confidence
        self._max_branch_cost = max_branch_cost

    def evaluate(self, req: SpeculationAdmissionRequest) -> SpeculationDecision:
        if not self._enabled:
            return SpeculationDecision(allowed=False, reason="Speculation is disabled by policy.")
        # INV-02: speculative branches may NEVER invoke mutating or external side effects.
        if req.side_effect_class not in SPECULATIVE_ALLOWED_SIDE_EFFECTS:
            return SpeculationDecision(
                allowed=False,
                reason=(
                    f"INV-02 violation: side_effect_class '{req.side_effect_class.value}' "
                    "is prohibited in speculative execution."
                ),
            )
        if req.active_branches_in_group >= self._max_branches:
            return SpeculationDecision(
                allowed=False,
                reason=f"Branch cap reached ({req.active_branches_in_group}/{self._max_branches}).",
            )
        if not (0.0 <= req.confidence <= 1.0) or req.confidence < self._min_confidence:
            return SpeculationDecision(
                allowed=False,
                reason=(
                    f"Confidence {req.confidence:.2f} below minimum threshold "
                    f"{self._min_confidence:.2f}."
                ),
            )
        if req.estimated_cost < 0.0 or req.estimated_cost > self._max_branch_cost:
            return SpeculationDecision(
                allowed=False,
                reason=(
                    f"Estimated cost {req.estimated_cost:.2f} exceeds per-branch limit "
                    f"{self._max_branch_cost:.2f}."
                ),
            )
        if req.estimated_cost > req.remaining_budget:
            return SpeculationDecision(
                allowed=False,
                reason=(
                    f"Insufficient remaining budget ({req.remaining_budget:.2f} < "
                    f"{req.estimated_cost:.2f})."
                ),
            )
        if req.requires_gpu and req.available_gpu_slots <= 0:
            return SpeculationDecision(
                allowed=False,
                reason="No free local GPU inference slot available for speculative branch.",
            )
        return SpeculationDecision(allowed=True, reason="Admitted for isolated speculation.")
