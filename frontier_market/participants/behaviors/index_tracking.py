"""Index-tracking behavior (passive): hold an equal-weight liquid basket."""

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
)
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio


class IndexTrackingBehavior:
    """Rebalance toward an equal-weight basket of preferred (index) names."""

    name = "index_tracking"

    # Swedroe "5/25" rebalancing bands: rebalance when a holding deviates from
    # target by the lesser of an absolute 5 percentage points or a relative 25%
    # of its target weight. The absolute leg binds for large targets (>= 20%,
    # i.e. a basket of <= 5 names); the relative leg binds for everything
    # smaller. See ``README.md`` for the source.
    #
    # Only the absolute leg was implemented. That is fine for a 5-name basket
    # and broken for a real index: at the shipped ``max_stocks: 25`` the target
    # weight is 1/25 = 4%, so ``target_w - 0.05`` is negative and the top-up
    # test ``weight < target_w - drift`` can never be true. Measured over 400
    # sessions: the top-up branch fired ZERO times, the tracker bought each
    # name once through the ``unheld`` path below and sat at 3.5% invested with
    # a -54pp tracking error against the engine's own Index-20.
    _DRIFT_ABS = 0.05   # 5 percentage points
    _DRIFT_REL = 0.25   # 25% of the target weight

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        prices = view.prices
        universe = candidate_universe(view, archetype.tier_preference)[: archetype.max_stocks]
        if not universe:
            return []

        # Without a personality every passive seat of the same archetype
        # would be identical by construction, cap or no cap. ``conviction``
        # tilts the target weight per seat, which is the passive analogue of
        # a size tilt.
        #
        # Note the cadence gate is applied per branch below, not here. Gating
        # the whole behavior would throttle entry, and a tracker that may only
        # invest one day in ~30 never completes its basket: the drift band and
        # the approval/liquidity caps each limit how much a single acting day
        # can buy, so the residual would sit in cash while the index
        # compounds. Real index funds invest inflows
        # continuously and rebalance weights on review dates — which is what
        # the trim branch models.
        pers = personality(account, archetype)
        rebalancing_today = pers.acts_today(view.day_index, account)

        target_w = (1.0 / len(universe)) * pers.conviction
        drift = min(self._DRIFT_ABS, self._DRIFT_REL * target_w)
        equity = account.equity(prices)
        weights = portfolio.weights(prices)
        intents: List[OrderIntent] = []

        for ticker in universe:
            price = prices.get(ticker, 0.0)
            if price <= 0:
                continue
            w = weights.get(ticker, 0.0)
            # The drift band applies to established positions; an unheld index
            # name is always bought toward target. Gating entry on the band
            # deadlocks whenever target_w <= _DRIFT (universe >= 20 names):
            # w=0 never satisfies w < target_w - _DRIFT and the tracker never
            # builds its initial basket.
            unheld = account.holdings.get(ticker, 0.0) <= 0
            if unheld or w < target_w - drift:
                # Underweight -> buy toward target.
                gap_value = approval_capped(
                    (target_w - w) * equity, archetype, pers
                )
                qty = target_buy_quantity(
                    account, price,
                    liquidity_capped(gap_value, ticker, view, pers),
                    archetype.brokerage_rate,
                )
                if qty > 0:
                    intents.append(buy(ticker, qty, price))
            elif rebalancing_today and w > target_w + drift:
                # Overweight -> trim settled shares toward target.
                gap_value = (w - target_w) * equity
                sellable = int(account.settled_holdings.get(ticker, 0))
                qty = min(sellable, int(gap_value / price))
                if qty > 0:
                    intents.append(sell(ticker, qty, price))
        return intents


behavior: Behavior = IndexTrackingBehavior()
