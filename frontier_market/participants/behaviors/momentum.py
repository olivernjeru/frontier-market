"""Momentum behavior (retail): chase recent winners, cut recent losers."""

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


class MomentumBehavior:
    """Buy the strongest 5-day performers; exit names that turned negative."""

    name = "momentum"
    _WINDOW = 5

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        pers = personality(account, archetype)
        if not pers.acts_today(view.day_index, account):
            return []
        intents: List[OrderIntent] = []
        prices = view.prices
        equity = account.equity(prices)
        per_name = approval_capped(
            equity * archetype.constraints.max_position_pct * 0.8 * pers.size_mult,
            archetype,
            pers,
        )

        # Exit holdings whose momentum has turned negative.
        for ticker, qty in list(account.holdings.items()):
            if qty > 0 and account.can_sell(ticker, 1):
                if trailing_return(view.history.get(ticker, []), self._WINDOW) < -0.02:
                    # Not ``sellable_capped``: a partially-exited name still
                    # occupies one of ``max_stocks`` slots, so a 10 %-of-ADV
                    # throttle holds the slot for ~10 bars and blocks every new
                    # entry behind it, which can stop the seat trading. See
                    # ``base.sellable_capped`` for the general rule.
                    sellable = int(account.settled_holdings.get(ticker, 0))
                    if sellable > 0:
                        intents.append(sell(ticker, sellable, prices[ticker]))

        # Enter top momentum names not already held.
        ranked = sorted(
            candidate_universe(view, archetype.tier_preference),
            key=lambda t: trailing_return(view.history.get(t, []), self._WINDOW),
            reverse=True,
        )
        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in ranked[: archetype.max_stocks]:
            if held >= archetype.max_stocks:
                break
            if account.holdings.get(ticker, 0) > 0:
                continue
            if trailing_return(view.history.get(ticker, []), self._WINDOW) <= 0.0:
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


behavior: Behavior = MomentumBehavior()
