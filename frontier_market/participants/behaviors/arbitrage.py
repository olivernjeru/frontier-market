"""Arbitrage behavior (proprietary): short-horizon mean reversion, high turnover."""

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


class ArbitrageBehavior:
    """Buy oversold (sharp 3-day drop), sell overbought settled holdings."""

    name = "arbitrage"
    _WINDOW = 3
    _BAND = 0.03  # 3% deviation trigger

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

        # Take profit / revert overbought settled holdings.
        for ticker, qty in list(account.holdings.items()):
            if qty > 0 and trailing_return(view.history.get(ticker, []), self._WINDOW) > self._BAND:
                sellable = int(account.settled_holdings.get(ticker, 0))
                if sellable > 0:
                    intents.append(sell(ticker, sellable, prices[ticker]))

        # Buy oversold names.
        oversold = [
            t
            for t in candidate_universe(view, archetype.tier_preference)
            if trailing_return(view.history.get(t, []), self._WINDOW) < -self._BAND
            and account.holdings.get(t, 0) == 0
        ]
        oversold.sort(key=lambda t: trailing_return(view.history.get(t, []), self._WINDOW))
        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in oversold[: archetype.max_stocks]:
            if held >= archetype.max_stocks:
                break
            qty = target_buy_quantity(
                account, prices[ticker],
                liquidity_capped(per_name, ticker, view, pers),
                archetype.brokerage_rate,
            )
            if qty > 0:
                intents.append(buy(ticker, qty, prices[ticker]))
                held += 1
        return intents


behavior: Behavior = ArbitrageBehavior()
