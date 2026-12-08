"""
Market-Wide Monitor
===================

Market-wide circuit breaker: a session index drop beyond the threshold halts
trading (after R2025 Rule 9.4.1(ii): the INDEX-20 falls more than 5 % within a
session). A session is one
daily tape bar: the current index against the prior bar's index, which the
engine tracks in ``RiskState.prev_index``.
"""

from __future__ import annotations

from typing import List

from .base import RiskContext
from ..signals import RiskSignal, Severity


class MarketWideMonitor:
    """Emit a HARD market_halt signal on a session index drop beyond the limit.

    The halt fires when the drop from the prior bar's index is strictly greater
    than ``halt_pct`` (``RiskConfig.market_index_halt_pct``, 5 % by default).
    A drop within one percentage point below the limit emits a WARN advisory
    instead.
    """

    name = "market_wide"

    def __init__(self, halt_pct: float = 0.05) -> None:
        self.halt_pct = halt_pct

    def evaluate(self, ctx: RiskContext) -> List[RiskSignal]:
        index = ctx.index_level
        prev = ctx.state.prev_index
        if index is None or prev <= 0:
            return []

        drop = (prev - index) / prev
        if drop > self.halt_pct:
            return [
                RiskSignal(
                    monitor=self.name, kind="market_halt", severity=Severity.HARD,
                    scope="market", value=drop, threshold=self.halt_pct,
                    reason=f"market index dropped {drop:.3f} (>{self.halt_pct:.3f})",
                )
            ]
        # Approaching the halt threshold (within 1 percentage point): advisory.
        if drop >= self.halt_pct - 0.01:
            return [
                RiskSignal(
                    monitor=self.name, kind="market_drop", severity=Severity.WARN,
                    scope="market", value=drop, threshold=self.halt_pct,
                    reason=f"market index down {drop:.3f}, approaching halt",
                )
            ]
        return []
