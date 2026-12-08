"""Parameterized momentum behavior — the worked example for the strategy registry.

Same shape as :mod:`.momentum` (the retail archetype's fixed 5-day chaser) but
with the knobs exposed, so one registered name covers a whole family:

    build_behavior("param_momentum", lookback=10, top_k=5)

Deterministic: draws no randomness at all (the registry's contract has a
stochastic behavior draw only from ``view.rng``, its participant's own stream).
"""

from __future__ import annotations

from typing import List

from .base import (
    Behavior,
    MarketView,
    approval_capped,
    personality,
    buy,
    candidate_universe,
    liquidity_capped,
    sell,
    target_buy_quantity,
    trailing_return,
)
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio


class ParamMomentum:
    """Buy the top ``top_k`` ``lookback``-day performers; exit below ``exit_threshold``."""

    name = "param_momentum"

    def __init__(
        self,
        lookback: int = 10,
        top_k: int = 5,
        exit_threshold: float = -0.02,
        position_scale: float = 0.8,
    ) -> None:
        if lookback < 1:
            raise ValueError(f"lookback must be >= 1, got {lookback}")
        if top_k < 1:
            raise ValueError(f"top_k must be >= 1, got {top_k}")
        if not 0.0 < position_scale <= 1.0:
            raise ValueError(f"position_scale must be in (0, 1], got {position_scale}")
        self.lookback = lookback
        self.top_k = top_k
        self.exit_threshold = exit_threshold
        self.position_scale = position_scale

    def decide(
        self, archetype, account: Account, portfolio: Portfolio, view: MarketView
    ) -> List[OrderIntent]:
        intents: List[OrderIntent] = []
        prices = view.prices
        # Consumed no personality at all: every seat sized and exited
        # identically. ``size_mult`` tilts the position and ``conviction`` the
        # exit threshold, so two seats running the same parameters still hold
        # different books.
        pers = personality(account, archetype)
        equity = account.equity(prices)
        per_name = approval_capped(
            equity
            * archetype.constraints.max_position_pct
            * self.position_scale
            * pers.size_mult,
            archetype,
            pers,
        )
        exit_threshold = self.exit_threshold * pers.conviction

        # Exit holdings whose momentum has fallen below the threshold.
        for ticker, qty in list(account.holdings.items()):
            if qty > 0 and account.can_sell(ticker, 1):
                if trailing_return(view.history.get(ticker, []), self.lookback) < exit_threshold:
                    sellable = int(account.settled_holdings.get(ticker, 0))
                    if sellable > 0:
                        intents.append(sell(ticker, sellable, prices[ticker]))

        # Enter the strongest names not already held.
        ranked = sorted(
            candidate_universe(view, archetype.tier_preference),
            key=lambda t: trailing_return(view.history.get(t, []), self.lookback),
            reverse=True,
        )
        held = sum(1 for q in account.holdings.values() if q > 0)
        cap = min(self.top_k, archetype.max_stocks)
        for ticker in ranked[:cap]:
            if held >= cap:
                break
            if account.holdings.get(ticker, 0) > 0:
                continue
            if trailing_return(view.history.get(ticker, []), self.lookback) <= 0.0:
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


__all__ = ["ParamMomentum"]
