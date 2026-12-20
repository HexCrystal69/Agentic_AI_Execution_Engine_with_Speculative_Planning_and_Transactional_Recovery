"""Five execution policies and adaptive utility-based speculation admission engine.

Implements ADR-0009:
- ExecutionPolicy: sequential | parallel | speculative_fixed | speculative_confidence
  | speculative_adaptive
- Utility objective balancing expected latency saving, history-calibrated success
  probability (uncalibrated LLM confidence shrunk conservatively), conflict probability,
  validation/queue overhead, budget-scaled cost, and expected wasted compute.
- Branch signature deduplication, critical-path awareness, early cancellation, and
  conventional non-speculative fallback.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from agent_engine.domain.states import SPECULATIVE_ALLOWED_SIDE_EFFECTS, SideEffectClass


class ExecutionPolicy(str, Enum):
    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"
    SPECULATIVE_FIXED = "speculative_fixed"
    SPECULATIVE_CONFIDENCE = "speculative_confidence"
    SPECULATIVE_ADAPTIVE = "speculative_adaptive"


@dataclass
class BranchOutcomeHistory:
    """Rolling historical outcomes for calibrated branch success & conflict estimates."""

    successes: int = 0
    failures: int = 0
    conflicts: int = 0

    @property
    def total(self) -> int:
        return self.successes + self.failures

    def record(self, *, succeeded: bool, conflicted: bool = False) -> None:
        if succeeded:
            self.successes += 1
        else:
            self.failures += 1
        if conflicted:
            self.conflicts += 1

    def calibrated_success_prob(self, raw_confidence: float) -> float:
        """Shrink uncalibrated LLM confidence; blend with Beta(2,2) posterior when n>=5."""
        shrunk = 0.5 * max(0.0, min(1.0, raw_confidence)) + 0.25
        if self.total < 5:
            return shrunk
        empirical = (self.successes + 2.0) / (self.total + 4.0)
        return 0.7 * empirical + 0.3 * shrunk

    def conflict_prob(self, default_prob: float = 0.05) -> float:
        if self.total < 5:
            return max(0.0, min(1.0, default_prob))
        return (self.conflicts + 0.5) / (self.total + 2.0)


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
    expected_latency_saving_ms: float = 500.0
    validation_overhead_ms: float = 20.0
    queue_delay_ms: float = 5.0
    conflict_probability: float = 0.05
    on_critical_path: bool = True
    signature: str = ""
    admitted_signatures: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class SpeculationDecision:
    allowed: bool
    reason: str
    utility_score: float = 0.0
    fallback_mode: str | None = None


@dataclass(frozen=True)
class AdaptiveAblationFlags:
    """Feature flags solely for Phase 4 ablation studies (never disables security/INV-02)."""

    adaptive_width: bool = True
    use_confidence: bool = True
    cost_aware: bool = True
    conflict_aware: bool = True
    early_cancel: bool = True
    deduplicate: bool = True


class SpeculationPolicyEngine:
    """Fail-closed admission controller supporting all 5 policies + adaptive utility."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        policy: ExecutionPolicy = ExecutionPolicy.SPECULATIVE_CONFIDENCE,
        max_branches_per_group: int = 3,
        min_confidence: float = 0.25,
        max_branch_cost: float = 100.0,
        cost_weight: float = 40.0,
        waste_weight: float = 5.0,
        ablation: AdaptiveAblationFlags | None = None,
    ) -> None:
        self._enabled = enabled
        self._policy = policy
        self._max_branches = max(1, max_branches_per_group)
        self._min_confidence = min_confidence
        self._max_branch_cost = max_branch_cost
        self._cost_weight = cost_weight
        self._waste_weight = waste_weight
        self._ablation = ablation or AdaptiveAblationFlags()
        self._history: dict[str, BranchOutcomeHistory] = {}

    @property
    def policy(self) -> ExecutionPolicy:
        return self._policy

    def record_outcome(
        self, strategy_key: str, *, succeeded: bool, conflicted: bool = False
    ) -> None:
        hist = self._history.setdefault(strategy_key, BranchOutcomeHistory())
        hist.record(succeeded=succeeded, conflicted=conflicted)

    def compute_utility(self, req: SpeculationAdmissionRequest, *, strategy_key: str = "") -> float:
        """Evaluate ADR-0009 utility equation U(b) in latency-equivalent units."""
        hist = self._history.get(strategy_key)
        raw_conf = req.confidence if self._ablation.use_confidence else 0.5
        p_success = (
            hist.calibrated_success_prob(raw_conf)
            if hist is not None and self._ablation.use_confidence
            else (0.5 * max(0.0, min(1.0, raw_conf)) + 0.25)
        )
        p_conflict = (
            (hist.conflict_prob(req.conflict_probability) if hist else req.conflict_probability)
            if self._ablation.conflict_aware
            else 0.0
        )
        crit_mult = 1.0 if req.on_critical_path else 0.25
        expected_saving = (
            p_success * (1.0 - p_conflict) * req.expected_latency_saving_ms * crit_mult
        )
        overhead = req.validation_overhead_ms + req.queue_delay_ms
        cost_term = (
            self._cost_weight * (req.estimated_cost / max(req.remaining_budget, 1.0))
            if self._ablation.cost_aware
            else 0.0
        )
        waste_term = (
            (1.0 - p_success) * self._waste_weight * req.estimated_cost
            if self._ablation.cost_aware
            else 0.0
        )
        return expected_saving - overhead - cost_term - waste_term

    def should_early_cancel(
        self,
        *,
        winner_committed: bool,
        elapsed_ms: float,
        timeout_budget_ms: float,
    ) -> bool:
        if not self._ablation.early_cancel:
            return False
        return winner_committed or elapsed_ms >= timeout_budget_ms

    def evaluate(
        self,
        req: SpeculationAdmissionRequest,
        *,
        strategy_key: str = "",
    ) -> SpeculationDecision:
        if not self._enabled or self._policy in {
            ExecutionPolicy.SEQUENTIAL,
            ExecutionPolicy.PARALLEL,
        }:
            return SpeculationDecision(
                allowed=False,
                reason="Speculation is disabled by policy.",
                fallback_mode=self._policy.value if not self._enabled else "parallel",
            )

        # INV-02 (ALWAYS enforced regardless of policy or ablation flags).
        if req.side_effect_class not in SPECULATIVE_ALLOWED_SIDE_EFFECTS:
            return SpeculationDecision(
                allowed=False,
                reason=(
                    f"INV-02 violation: side_effect_class '{req.side_effect_class.value}' "
                    "is prohibited in speculative execution."
                ),
            )

        effective_cap = (
            self._max_branches
            if (
                self._policy != ExecutionPolicy.SPECULATIVE_ADAPTIVE
                or not self._ablation.adaptive_width
            )
            else max(1, min(self._max_branches, 3 if req.remaining_budget >= 25.0 else 2))
        )
        if req.active_branches_in_group >= effective_cap:
            return SpeculationDecision(
                allowed=False,
                reason=f"Branch cap reached ({req.active_branches_in_group}/{effective_cap}).",
            )
        if not (0.0 <= req.confidence <= 1.0):
            return SpeculationDecision(
                allowed=False,
                reason=f"Confidence {req.confidence:.2f} outside [0, 1].",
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
                fallback_mode="parallel",
            )
        if req.requires_gpu and req.available_gpu_slots <= 0:
            return SpeculationDecision(
                allowed=False,
                reason="No free local GPU inference slot available for speculative branch.",
                fallback_mode="sequential",
            )

        # Policy-specific admission gates.
        if self._policy == ExecutionPolicy.SPECULATIVE_FIXED:
            return SpeculationDecision(
                allowed=True,
                reason="Admitted under speculative_fixed policy.",
                utility_score=0.0,
            )

        if self._policy == ExecutionPolicy.SPECULATIVE_CONFIDENCE:
            if req.confidence < self._min_confidence:
                return SpeculationDecision(
                    allowed=False,
                    reason=(
                        f"Confidence {req.confidence:.2f} below minimum threshold "
                        f"{self._min_confidence:.2f}."
                    ),
                    fallback_mode="parallel",
                )
            return SpeculationDecision(
                allowed=True,
                reason="Admitted for isolated speculation.",
                utility_score=req.confidence,
            )

        # SPECULATIVE_ADAPTIVE: deduplication + ADR-0009 utility maximization.
        if (
            self._ablation.deduplicate
            and req.signature
            and req.signature in req.admitted_signatures
        ):
            return SpeculationDecision(
                allowed=False,
                reason=f"Redundant speculative branch signature '{req.signature}' skipped.",
            )

        utility = self.compute_utility(req, strategy_key=strategy_key or req.branch_id)
        if utility <= 0.0:
            return SpeculationDecision(
                allowed=False,
                reason=f"Adaptive utility {utility:.2f} <= 0; falling back to non-speculative.",
                utility_score=utility,
                fallback_mode="parallel",
            )
        return SpeculationDecision(
            allowed=True,
            reason=f"Admitted by speculative_adaptive (utility={utility:.2f}).",
            utility_score=utility,
        )
