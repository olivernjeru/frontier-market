"""
Risk Signals
============

The identification half of the engine. A :class:`RiskMonitor` turns market/participant
state into a list of :class:`RiskSignal`. Signals are pure data (no side effects)
so the same monitor output is reproducible from the same state — a precondition
for deterministic replay.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, Optional


class Severity(IntEnum):
    """Ordered severity so the policy can ladder warn -> soft -> hard."""

    OK = 0
    WARN = 1   # advisory; approaching a soft limit
    SOFT = 2   # soft-limit breach; reduce exposure
    HARD = 3   # hard breach; stop / freeze / halt


@dataclass(frozen=True)
class RiskSignal:
    """One risk observation emitted by a monitor."""

    monitor: str                 # emitting monitor name
    kind: str                    # "daily_loss" | "drawdown" | "concentration" | "market_halt" | ...
    severity: Severity
    scope: str                   # "participant" | "market"
    participant_id: Optional[str] = None
    ticker: Optional[str] = None
    value: float = 0.0           # observed value (e.g. drawdown fraction)
    threshold: float = 0.0       # the limit it is measured against
    reason: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
