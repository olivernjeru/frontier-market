"""Buy-and-hold behavior (crowdfunding): invest once, then hold."""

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
    target_buy_quantity,
)
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio


class BuyHoldBehavior:
    """Build a small concentrated basket once; thereafter do nothing."""

    name = "buy_hold"

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        # Already invested -> hold.
        if any(q > 0 for q in account.holdings.values()):
            return []

        prices = view.prices
        universe = candidate_universe(view, archetype.tier_preference)
        if not universe:
            return []

        n = min(archetype.max_stocks, len(universe))
        equity = account.equity(prices)
        pers = personality(account, archetype)
        per_name = approval_capped(
            equity * min(archetype.constraints.max_position_pct, 1.0 / max(n, 1))
            * 0.9 * pers.size_mult,
            archetype,
            pers,
        )

        intents: List[OrderIntent] = []
        for ticker in universe[:n]:
            price = prices.get(ticker, 0.0)
            qty = target_buy_quantity(
                account, price,
                liquidity_capped(per_name, ticker, view, pers),
                archetype.brokerage_rate,
            )
            if qty > 0:
                intents.append(buy(ticker, qty, price))
        return intents


behavior: Behavior = BuyHoldBehavior()
