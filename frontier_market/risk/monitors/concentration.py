"""
Concentration Monitor
=====================

Post-trade single-name and sector exposure relative to the participant's
archetype ``ConstraintSet`` limits. The per-intent ``ConstraintSet`` gate already
*blocks* hard pre-trade breaches; this monitor adds the soft ladder the gate
lacks (positions can drift past a limit after a fill purely from price moves) and
aggregate visibility.

Exposure is read straight from ``Account``, the source of truth, with the
archetype's ``ConstraintSet`` limits as the thresholds: the same numbers and no
parallel position ledger that could diverge across the two drivers.
``ConstraintSet`` and this monitor are the whole position-limit model.
"""

from __future__ import annotations

from collections import defaultdict
from typing import List

from .base import RiskContext
from ..signals import RiskSignal, Severity


class ConcentrationMonitor:
    """Warn/flag when single-name or sector exposure nears or exceeds its limit."""

    name = "concentration"

    def __init__(self, warn_ratio: float = 0.80) -> None:
        self.warn_ratio = warn_ratio

    def _severity(self, ratio: float, limit: float) -> Severity:
        if limit <= 0 or limit >= 1.0:
            return Severity.OK
        if ratio >= limit:
            return Severity.SOFT
        if ratio >= self.warn_ratio * limit:
            return Severity.WARN
        return Severity.OK

    def evaluate(self, ctx: RiskContext) -> List[RiskSignal]:
        signals: List[RiskSignal] = []
        prices = ctx.prices
        for p in ctx.participants:
            account = p.account
            equity = account.equity(prices)
            if equity <= 0:
                continue
            constraints = p.archetype.constraints
            # Hedged (long/short) books are measured NET: offsetting legs in a
            # sector cancel, so a balanced market-neutral book is not flagged as
            # over-concentrated. Gross (the default) keeps every other
            # participant's signals byte-for-byte unchanged.
            net = bool(getattr(constraints, "market_neutral", False))
            sector_value: dict = defaultdict(float)

            # Single-name exposure (a single name is inherently net = |qty|*px).
            for ticker, qty in account.holdings.items():
                px = prices.get(ticker, 0.0)
                if px <= 0 or qty == 0:
                    continue
                pos_value = abs(qty) * px
                ratio = pos_value / equity
                sev = self._severity(ratio, constraints.max_position_pct)
                if sev > Severity.OK:
                    signals.append(
                        RiskSignal(
                            monitor=self.name, kind="position_concentration",
                            severity=sev, scope="participant",
                            participant_id=p.participant_id, ticker=ticker,
                            value=ratio, threshold=constraints.max_position_pct,
                            reason=f"{ticker} weight {ratio:.2f} vs limit "
                                   f"{constraints.max_position_pct:.2f}",
                        )
                    )
                sector = ctx.sector_map.get(ticker)
                if sector is not None:
                    # Signed for net (long/short cancel), gross otherwise.
                    sector_value[sector] += (qty * px) if net else pos_value

            # Sector exposure (abs() is a no-op for the gross, always-positive case).
            for sector, value in sector_value.items():
                ratio = abs(value) / equity
                sev = self._severity(ratio, constraints.max_sector_pct)
                if sev > Severity.OK:
                    signals.append(
                        RiskSignal(
                            monitor=self.name, kind="sector_concentration",
                            severity=sev, scope="participant",
                            participant_id=p.participant_id,
                            value=ratio, threshold=constraints.max_sector_pct,
                            reason=f"sector {sector} weight {ratio:.2f} vs limit "
                                   f"{constraints.max_sector_pct:.2f}",
                            detail={"sector": sector},
                        )
                    )
        return signals
