"""Quantitative behavior (fund manager): factor blend, active rebalancing."""

from __future__ import annotations

from typing import List

from .base import (
    Behavior,
    MarketView,
    approval_capped,
    buy,
    candidate_universe,
    liquidity_capped,
    personality,
    sell,
    target_buy_quantity,
    trailing_return,
)
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio
from ...infrastructure.exact_sum import exact_sum


class QuantitativeBehavior:
    """Score = short momentum minus a crude volatility proxy; long top, trim bottom."""

    name = "quantitative"

    @staticmethod
    def _vol_proxy(series) -> float:
        if series is None or len(series) < 6:
            return 0.0
        window = list(series[-6:])
        rets = [
            window[i] / window[i - 1] - 1.0
            for i in range(1, len(window))
            if window[i - 1]
        ]
        if not rets:
            return 0.0
        mean = exact_sum(rets) / len(rets)
        return (exact_sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5

    def _score(self, t: str, view: MarketView) -> float:
        return trailing_return(view.history.get(t, []), 5) - 0.5 * self._vol_proxy(
            view.history.get(t, [])
        )

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        pers = personality(account, archetype)
        if not pers.acts_today(view.day_index, account):
            return []
        intents: List[OrderIntent] = []
        prices = view.prices
        equity = account.equity(prices)
        per_name = approval_capped(
            equity * archetype.constraints.max_position_pct * 0.7 * pers.size_mult,
            archetype,
            pers,
        )

        universe = candidate_universe(view, archetype.tier_preference)
        ranked = sorted(universe, key=lambda t: self._score(t, view), reverse=True)
        top = set(ranked[: archetype.max_stocks])

        # Trim names that dropped out of the top factor cohort.
        # Not ``sellable_capped`` -- same reason as
        # ``momentum``: a partially-trimmed name keeps its ``max_stocks`` slot,
        # so throttling the trim throttles the whole strategy rather than just
        # the one order. See ``base.sellable_capped``.
        for ticker, qty in list(account.holdings.items()):
            if qty > 0 and ticker not in top:
                sellable = int(account.settled_holdings.get(ticker, 0))
                if sellable > 0:
                    intents.append(sell(ticker, sellable, prices[ticker]))

        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in ranked[: archetype.max_stocks]:
            if held >= archetype.max_stocks:
                break
            if account.holdings.get(ticker, 0) > 0 or self._score(ticker, view) <= 0:
                continue
            qty = target_buy_quantity(
                account, prices[ticker],
                liquidity_capped(per_name, ticker, view, pers),
                archetype.brokerage_rate,
            )
            if qty > 0:
                intents.append(buy(ticker, qty, prices[ticker]))
                held += 1
        return intents


behavior: Behavior = QuantitativeBehavior()
