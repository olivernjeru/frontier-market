"""
FME Participants
================

Unified, mature participant model for the FME. Every participant — retail,
institutional, market maker, or an RL agent — is the same :class:`Participant`
composing a shared, tested substrate (ledger, portfolio, constraints,
lifecycle). What differs is the **bespoke behavior** selected from the
archetype's ``trading_style`` (see ``behaviors/``).

The 11 archetypes (incl. the market-neutral ``long_short_fund`` hedger) are
data-driven from ``frontier_market/config/investor_types_comprehensive.yaml``
and instantiated via the :class:`ParticipantRegistry` (individually, by
scenario, or by market composition).

Quick start::

    from frontier_market.participants import get_participant_registry
    reg = get_participant_registry()
    traders = reg.build_roster("full_ecosystem")
"""

from .substrate import (
    Account,
    Portfolio,
    ConstraintSet,
    CheckResult,
    RiskLimits,
    LifecycleState,
    OrderIntent,
)
from .archetype import InvestorArchetype
from .behaviors import MarketView, Behavior, get_behavior, BEHAVIORS
from .participant import Participant, build_participant
from .registry import ParticipantRegistry, get_participant_registry

__all__ = [
    # Substrate
    "Account",
    "Portfolio",
    "ConstraintSet",
    "CheckResult",
    "RiskLimits",
    "LifecycleState",
    "OrderIntent",
    # Archetype + behavior
    "InvestorArchetype",
    "MarketView",
    "Behavior",
    "get_behavior",
    "BEHAVIORS",
    # Participant + registry
    "Participant",
    "build_participant",
    "ParticipantRegistry",
    "get_participant_registry",
]
