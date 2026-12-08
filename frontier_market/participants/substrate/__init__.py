"""
Participant Substrate
=====================

Shared, heavily-tested market plumbing that every participant composes:
ledger, portfolio views, constraints, and lifecycle/risk scaffolding.
Bespoke per-archetype behavior lives in ``participants/behaviors`` and
uses these — composition over inheritance.
"""

from .account import Account, PendingSettlement
from .portfolio import Portfolio
from .constraints import ConstraintSet, CheckResult
from .lifecycle import RiskLimits, LifecycleState
from .order_intent import OrderIntent

__all__ = [
    "Account",
    "PendingSettlement",
    "Portfolio",
    "ConstraintSet",
    "CheckResult",
    "RiskLimits",
    "LifecycleState",
    "OrderIntent",
]
