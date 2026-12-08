"""
Liquidity Monitor
=================

Liquidation risk of held positions: a position that is large relative to the
security's average daily traded value cannot be exited in one day without moving
the market. We measure participation = position_value / daily_traded_value (an
approximate "days to liquidate") and flag positions that exceed the configured
fraction of a day's volume.

This is the tape-driven complement to settlement/counterparty risk (which needs
each trade's buyer and seller, so it is wired in the order-book path, not the
daily loop, which records no pairing).
"""

from __future__ import annotations

from typing import List

from .base import RiskContext
from ..signals import RiskSignal, Severity


class LiquidityMonitor:
    """Flag positions that are large relative to the security's daily volume."""

    name = "liquidity"

    def __init__(self, participation_warn: float = 0.10) -> None:
        # WARN at >= participation_warn of a day's value; SOFT at >= 5x that
        # (roughly a week-plus to unwind).
        self.participation_warn = participation_warn

    def evaluate(self, ctx: RiskContext) -> List[RiskSignal]:
        signals: List[RiskSignal] = []
        prices = ctx.prices
        volumes = ctx.volumes
        if not volumes:
            return signals
        for p in ctx.participants:
            for ticker, qty in p.account.holdings.items():
                px = prices.get(ticker, 0.0)
                vol = volumes.get(ticker, 0.0)
                if px <= 0 or vol <= 0 or qty == 0:
                    continue
                daily_value = px * vol
                position_value = abs(qty) * px
                participation = position_value / daily_value
                if participation < self.participation_warn:
                    continue
                severity = (
                    Severity.SOFT
                    if participation >= 5.0 * self.participation_warn
                    else Severity.WARN
                )
                signals.append(
                    RiskSignal(
                        monitor=self.name, kind="position_liquidity",
                        severity=severity, scope="participant",
                        participant_id=p.participant_id, ticker=ticker,
                        value=participation, threshold=self.participation_warn,
                        reason=f"{ticker} position is {participation:.2f}x daily "
                               f"value (illiquid to exit)",
                    )
                )
        return signals
