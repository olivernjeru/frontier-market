"""
frontier_market.risk
====================

A driver-agnostic market-risk engine: it identifies risk (monitors), decides
mitigations (mode, decision channel and per-participant enforcement policy),
and mitigates it.

Opt-in: with no ``RiskEngine`` attached, the tape-driven ``MarketSimulation``
and the order-book ``Simulator`` run without a risk layer.

Modes (``RiskMode``): ``AUTONOMOUS`` (auto-mitigate, deterministic, default),
``SUPERVISED`` (route discretionary mitigations to a terminal/script/agent
``DecisionChannel``), ``OFF`` (no-op).

Enforcement (``EnforcementPolicy``): ``ENFORCE`` (the participant gets
autonomous mitigation) vs ``OBSERVE`` (the participant gets the signal only,
never a forced action). The hard per-intent regulatory gate
(``ConstraintSet``) always applies independently of all of this.
"""

from __future__ import annotations

from .actions import (
    AppliedMitigation,
    Decision,
    Mitigation,
    MitigationKind,
    Verdict,
)
from .config import EnforcementPolicy, RiskConfig, RiskMode
from .control import (
    AgentChannel,
    AutonomousChannel,
    CallbackChannel,
    ChannelResponse,
    DecisionChannel,
    Outcome,
    RecordedChannel,
    TerminalChannel,
)
from .engine import RiskEngine
from .monitors.settlement import SettlementMonitor
from .policy import RiskPolicy
from .signals import RiskSignal, Severity
from .state import RiskState

__all__ = [
    "RiskEngine",
    "RiskConfig",
    "RiskMode",
    "EnforcementPolicy",
    "RiskPolicy",
    "SettlementMonitor",
    "RiskState",
    "RiskSignal",
    "Severity",
    "Decision",
    "Verdict",
    "Mitigation",
    "MitigationKind",
    "AppliedMitigation",
    "DecisionChannel",
    "AutonomousChannel",
    "CallbackChannel",
    "AgentChannel",
    "TerminalChannel",
    "RecordedChannel",
    "ChannelResponse",
    "Outcome",
]
