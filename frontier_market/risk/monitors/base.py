"""
Risk Monitor Base
=================

A :class:`RiskMonitor` is the identification unit: a pure function from a
:class:`RiskContext` (everything it may inspect) to a list of
:class:`~frontier_market.risk.signals.RiskSignal`. Monitors hold no driver
references and cause no side effects, so they work identically under both
drivers and replay deterministically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Protocol, Sequence

from ..signals import RiskSignal
from ..state import RiskState


@dataclass
class RiskContext:
    """Read-only snapshot a monitor may inspect on one assessment."""

    prices: Mapping[str, float]
    participants: Sequence[object]              # Participant instances (duck-typed)
    state: RiskState
    history: Mapping[str, Sequence[float]] = field(default_factory=dict)
    volumes: Mapping[str, float] = field(default_factory=dict)
    sector_map: Mapping[str, str] = field(default_factory=dict)
    tier_map: Mapping[str, str] = field(default_factory=dict)
    index_level: Optional[float] = None         # market index level this bar
    day_index: int = 0


class RiskMonitor(Protocol):
    """Turns context into risk signals (no side effects)."""

    name: str

    def evaluate(self, ctx: RiskContext) -> List[RiskSignal]:
        ...
