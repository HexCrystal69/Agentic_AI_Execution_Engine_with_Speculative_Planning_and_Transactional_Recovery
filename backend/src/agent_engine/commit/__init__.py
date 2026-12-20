"""Phase 4 commit coordinator, OCC, speculation policy, saga compensation & outbox relay."""

from agent_engine.commit.compensation import (
    CompensationHandler,
    CompensationSummary,
    SagaCompensationEngine,
)
from agent_engine.commit.coordinator import CommitCoordinator, CommitResult, StaleWorkerCommitError
from agent_engine.commit.occ import (
    BranchCandidate,
    ConflictDetail,
    ConflictReport,
    detect_conflicts,
    select_winner,
)
from agent_engine.commit.outbox import OutboxPublisher, RelayStats, TransactionalOutboxRelay
from agent_engine.commit.speculation import (
    SpeculationAdmissionRequest,
    SpeculationDecision,
    SpeculationPolicyEngine,
)
from agent_engine.commit.speculative_state import (
    BranchSnapshot,
    SpeculativeBranchWorkspace,
    SpeculativeStateStore,
)

__all__ = [
    "BranchCandidate",
    "BranchSnapshot",
    "CommitCoordinator",
    "CommitResult",
    "CompensationHandler",
    "CompensationSummary",
    "ConflictDetail",
    "ConflictReport",
    "OutboxPublisher",
    "RelayStats",
    "SagaCompensationEngine",
    "SpeculationAdmissionRequest",
    "SpeculationDecision",
    "SpeculationPolicyEngine",
    "SpeculativeBranchWorkspace",
    "SpeculativeStateStore",
    "StaleWorkerCommitError",
    "TransactionalOutboxRelay",
    "detect_conflicts",
    "select_winner",
]
