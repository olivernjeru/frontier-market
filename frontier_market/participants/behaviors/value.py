"""Value behavior (institutional): buy beaten-down names, hold long-term."""

from __future__ import annotations

from typing import List

from .base import (
    Behavior,
    MarketView,
    approval_capped,
    buy,
    candidate_universe,
    liquidity_capped,
    matured_exits,
    personality,
    target_buy_quantity,
    trailing_return,
)
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio


class ValueBehavior:
    """Accumulate the cheapest (worst 21-day) liquid names; exit on maturity.

    Positions age out via :func:`matured_exits` against the archetype's
    declared ``avg_holding_period_days`` (180 for institutional), and the seat
    may scale into a name it already holds up to its per-name ceiling. Without
    an exit, a seat that only buys names it does not hold would go permanently
    inert once it held ``max_stocks`` names.
    """

    name = "value"
    _WINDOW = 21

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

        # Exit first: a matured position frees both the name slot and the cash
        # that the entry pass below may then redeploy.
        intents.extend(matured_exits(archetype, account, view, pers))
        exiting = {i.ticker for i in intents}

        ranked = sorted(
            candidate_universe(view, archetype.tier_preference),
            key=lambda t: trailing_return(view.history.get(t, []), self._WINDOW),
        )
        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in ranked[: archetype.max_stocks]:
            if ticker in exiting:
                continue  # never bid for a name being sold on the same bar
            existing = account.holdings.get(ticker, 0)
            if existing <= 0 and held >= archetype.max_stocks:
                break  # no room for a NEW name; top-ups below are still allowed
            # Only buy genuine pullbacks.
            if trailing_return(view.history.get(ticker, []), self._WINDOW) >= 0.0:
                continue
            # Scale into an existing thesis only up to the per-name ceiling, so
            # topping up can never breach the position limit a fresh entry
            # respects.
            headroom = per_name - existing * prices.get(ticker, 0.0)
            if headroom <= 0:
                continue
            qty = target_buy_quantity(
                account, prices[ticker],
                liquidity_capped(headroom, ticker, view, pers),
                archetype.brokerage_rate,
            )
            if qty > 0:
                intents.append(buy(ticker, qty, prices[ticker]))
                if existing <= 0:
                    held += 1
        return intents


behavior: Behavior = ValueBehavior()
