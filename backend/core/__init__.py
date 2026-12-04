"""Núcleo de governança e política financeira da AI Automaton Corp."""

from backend.core.cfo_engine import (
    GROUNDING,
    PHASE_SPLIT,
    DistributionResult,
    PaymentProvider,
    Phase,
    PhaseSplit,
    ProviderProfile,
    WithdrawalPlan,
    distribute_revenue,
    plan_withdrawal,
    resolve_phase,
)
from backend.core.governance import (
    BiometricGateClosedError,
    GovernanceError,
    GovernanceState,
    KillSwitchActiveError,
)

__all__ = [
    "GROUNDING",
    "PHASE_SPLIT",
    "DistributionResult",
    "PaymentProvider",
    "Phase",
    "PhaseSplit",
    "ProviderProfile",
    "WithdrawalPlan",
    "distribute_revenue",
    "plan_withdrawal",
    "resolve_phase",
    "BiometricGateClosedError",
    "GovernanceError",
    "GovernanceState",
    "KillSwitchActiveError",
]
