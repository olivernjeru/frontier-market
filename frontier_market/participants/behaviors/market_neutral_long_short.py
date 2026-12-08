"""Market-neutral long/short behavior (the hedging strategy).

A cross-sectional, dollar-neutral overlay: rank the candidate universe by
trailing return, go long the top names and short the bottom names in equal
notional so the book carries little net market beta and harvests the
winners-minus-losers spread. This is a genuine hedge (systematic-risk
neutralization).

Algorithm + data structures
----------------------------
Each rebalance (gated by the participant's :class:`Personality` cadence):

1. Rank the tradeable universe by ``trailing_return`` over ``lookback`` days
   (a single linear sort — O(n log n) — over the per-ticker close series).
2. Take the top ``k`` and bottom ``k`` (``k = min(top_k, n // 2)``).
3. Build a *target* signed position per name: ``+per_name_value`` for longs,
   ``-per_name_value`` for shorts, ``0`` for everything currently held but no
   longer selected (so dropped names are flattened). ``per_name_value`` divides
   ``gross_exposure/2`` of equity across the ``k`` names, capped by the
   archetype's single-name limit.
4. Emit buy/sell intents for the delta to target. Longs are cash-bounded via
   ``target_buy_quantity``; sells beyond settled holdings open covered shorts.

Era / availability is free: the short leg only materializes when the archetype
permits shorting and the SLB market is present and the date is on/after
short-selling's effective date (the SLB layer enforces the 2017 gate). Before
then — or with no SLB market — the short legs are dropped at fill and the book
is naturally long-only. The behavior need not know the calendar date.

Determinism: reads only ``view`` + its own account; no ``view.rng`` draw beyond
the deterministic :class:`Personality`. Replay- and counterfactual-safe.
"""

from __future__ import annotations

from typing import Dict, List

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


class MarketNeutralLongShort:
    """Dollar-neutral long-top / short-bottom cross-sectional momentum book."""

    name = "long_short"

    def __init__(
        self,
        lookback: int = 21,
        top_k: int = 3,
        gross_exposure: float = 0.6,
    ) -> None:
        if lookback < 1:
            raise ValueError("lookback must be >= 1")
        if top_k < 1:
            raise ValueError("top_k must be >= 1")
        if not 0.0 < gross_exposure <= 2.0:
            raise ValueError("gross_exposure must be in (0, 2]")
        self.lookback = lookback
        self.top_k = top_k
        self.gross_exposure = gross_exposure

    def decide(
        self, archetype, account: Account, portfolio: Portfolio, view: MarketView
    ) -> List[OrderIntent]:
        prices = view.prices
        universe = candidate_universe(view, archetype.tier_preference)
        if len(universe) < 2:
            return []

        pers = personality(account, archetype)
        if not pers.acts_today(view.day_index, account):
            return []

        equity = account.equity(prices)
        if equity <= 0:
            return []

        ranked = sorted(
            universe,
            key=lambda t: trailing_return(view.history.get(t, []), self.lookback),
            reverse=True,
        )
        k = min(self.top_k, len(ranked) // 2)
        if k < 1:
            return []

        can_short = bool(archetype.constraints.can_short_sell)
        leg_fraction = self.gross_exposure / 2.0
        per_name_value = approval_capped(
            equity
            * min(archetype.constraints.max_position_pct, leg_fraction / k)
            * pers.size_mult,
            archetype,
            pers,
        )

        # Signed target value per name: long top-k, short bottom-k (when allowed).
        targets: Dict[str, float] = {t: per_name_value for t in ranked[:k]}
        if can_short:
            for t in ranked[-k:]:
                targets[t] = -per_name_value

        # Flatten names held but no longer selected.
        names = set(targets) | {t for t, q in account.holdings.items() if abs(q) > 0}
        intents: List[OrderIntent] = []
        for ticker in sorted(names):
            px = prices.get(ticker, 0.0)
            if px <= 0:
                continue
            target_qty = int(targets.get(ticker, 0.0) / px)
            cur_qty = int(round(account.holdings.get(ticker, 0.0)))
            delta = target_qty - cur_qty
            if delta == 0:
                continue
            if delta > 0:
                # Buy to build a long / cover a short — cash-bounded.
                qty = target_buy_quantity(
                    account, px,
                    liquidity_capped(delta * px, ticker, view, pers),
                    archetype.brokerage_rate,
                )
                if qty > 0:
                    intents.append(buy(ticker, qty, px))
            else:
                sell_qty = -delta
                # Long-only fallback: cannot short, so cap sells at settled longs.
                if not can_short:
                    sell_qty = min(sell_qty, int(account.settled_holdings.get(ticker, 0.0)))
                # Liquidity cap applies to the short-opening portion only: a
                # sell that flattens an existing long is an exit, and throttling
                # exits would trap a participant in a position it has decided to
                # leave. Opening a short is position-building and is bounded
                # like a buy. No-op unless the loop sets max_participation.
                if sell_qty > 0 and px > 0:
                    flatten_qty = max(0, min(sell_qty, cur_qty))
                    short_qty = sell_qty - flatten_qty
                    if short_qty > 0:
                        capped = liquidity_capped(short_qty * px, ticker, view, pers)
                        short_qty = min(short_qty, int(capped / px))
                    sell_qty = flatten_qty + short_qty
                if sell_qty > 0:
                    intents.append(sell(ticker, sell_qty, px))
        return intents


behavior: Behavior = MarketNeutralLongShort()
