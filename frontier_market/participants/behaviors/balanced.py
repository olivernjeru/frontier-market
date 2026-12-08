"""Balanced behavior (HNWI): blend long-term trend with a recent pullback."""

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


class BalancedBehavior:
    """Buy names in a long-term uptrend that have pulled back recently; exit on
    maturity.

    Positions age out via :func:`matured_exits` against
    ``avg_holding_period_days`` (90 for hnwi), and the seat may scale into a
    name it already holds up to its per-name ceiling. Without an exit, a seat
    that only buys names it does not hold would go permanently inert once it
    held ``max_stocks`` names.
    """

    name = "balanced"

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        pers = personality(account, archetype)
        if not pers.acts_today(view.day_index, account):
            return []
        intents: List[OrderIntent] = []
        prices = view.prices
        equity = account.equity(prices)
        per_name = approval_capped(
            equity * archetype.constraints.max_position_pct * 0.6 * pers.size_mult,
            archetype,
            pers,
        )

        def score(t: str) -> float:
            long_trend = trailing_return(view.history.get(t, []), 63)
            recent = trailing_return(view.history.get(t, []), 3)
            return long_trend - recent  # uptrend + recent dip

        # Exit first: a matured position frees both the name slot and the cash
        # the entry pass below may redeploy.
        intents.extend(matured_exits(archetype, account, view, pers))
        exiting = {i.ticker for i in intents}

        ranked = sorted(candidate_universe(view, archetype.tier_preference), key=score, reverse=True)
        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in ranked[: archetype.max_stocks]:
            if ticker in exiting:
                continue  # never bid for a name being sold on the same bar
            existing = account.holdings.get(ticker, 0)
            if existing <= 0 and held >= archetype.max_stocks:
                break  # no room for a NEW name; top-ups below still allowed
            if trailing_return(view.history.get(ticker, []), 63) <= 0.0:
                continue
            # Scale into an existing position only up to the per-name ceiling,
            # so a top-up cannot breach the limit a fresh entry respects.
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


behavior: Behavior = BalancedBehavior()
