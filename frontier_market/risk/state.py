"""
Risk State
==========

The engine's mutable ledger: which participants are frozen, breach counters, and
the market-wide halt + index markers. It is snapshot/restore-safe so a paused or
branched :class:`~frontier_market.simulation.loop.MarketSimulation` keeps a
consistent risk view (mirrors how accounts / injection state are snapshotted).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class RiskState:
    """Mutable per-engine risk ledger."""

    frozen: Dict[str, str] = field(default_factory=dict)   # participant_id -> reason
    breach_counts: Dict[str, int] = field(default_factory=dict)  # signal kind -> count
    # Transient: set when a market-wide halt is enacted and cleared by
    # ``RiskEngine.start_day`` on the next bar, because an exchange halt
    # lasts a session, not forever. Read it only within the bar that set it.
    market_halted: bool = False
    # Durable counterpart: ``start_day`` resets ``market_halted`` on the next
    # bar, so on its own a fired breaker would leave no trace after the run.
    # Never reset, so "did a breaker ever fire?" is answerable after the fact.
    market_halt_count: int = 0
    # Market index markers for the circuit-breaker monitor (session vs prior).
    prev_index: float = 0.0
    start_index: float = 0.0

    # ------------------------------------------------------------- freezing
    def freeze(self, participant_id: str, reason: str) -> bool:
        """Freeze a participant. Returns True if newly frozen."""
        if participant_id in self.frozen:
            return False
        self.frozen[participant_id] = reason
        return True

    def unfreeze(self, participant_id: str) -> bool:
        """Unfreeze a participant. Returns True if it was frozen."""
        return self.frozen.pop(participant_id, None) is not None

    def is_frozen(self, participant_id: str) -> bool:
        return participant_id in self.frozen

    def record_breach(self, kind: str) -> None:
        self.breach_counts[kind] = self.breach_counts.get(kind, 0) + 1

    # ------------------------------------------------------------- snapshot
    def snapshot(self) -> Dict[str, Any]:
        return {
            "frozen": dict(self.frozen),
            "breach_counts": dict(self.breach_counts),
            "market_halted": self.market_halted,
            "market_halt_count": self.market_halt_count,
            "prev_index": self.prev_index,
            "start_index": self.start_index,
        }

    def restore(self, snap: Dict[str, Any]) -> None:
        self.frozen = dict(snap.get("frozen", {}))
        self.breach_counts = dict(snap.get("breach_counts", {}))
        self.market_halted = bool(snap.get("market_halted", False))
        # Absent from older snapshots: default 0 rather than fail.
        self.market_halt_count = int(snap.get("market_halt_count", 0))
        self.prev_index = float(snap.get("prev_index", 0.0))
        self.start_index = float(snap.get("start_index", 0.0))

    @classmethod
    def from_snapshot(cls, snap: Dict[str, Any]) -> "RiskState":
        s = cls()
        s.restore(snap)
        return s
