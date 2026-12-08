"""Macro behavior (foreign investor): large-cap tilt, trade on broad trend,
FX-aware — returns are evaluated in the investor's home currency (USD).

Without an FX series on the :class:`MarketView` (``fx_history`` empty) the
behavior is exactly the pre-FX one: local-currency trend gate, no
repatriation leg.
"""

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


class MacroBehavior:
    """Allocate to a few preferred (TIER_1) names when the broad trend is up
    in home-currency terms; exit everything under repatriation pressure."""

    name = "macro"

    _TREND_WINDOW = 21
    # 21-day FMU depreciation beyond this triggers full risk-off
    # (repatriation): local gains are being eaten by the currency.
    _REPATRIATION_THRESHOLD = 0.03

    def decide(self, archetype, account: Account, portfolio: Portfolio, view: MarketView) -> List[OrderIntent]:
        prices = view.prices
        universe = candidate_universe(view, archetype.tier_preference)
        if not universe:
            return []

        # FMU depreciation over the trend window in the investor's home currency
        # (its pair's rate rising = FMU weakening vs home). 0.0 when no FX series
        # is supplied. With full currency accounting, ``account.is_foreign`` and
        # the loop injects this participant's home-currency series.
        is_foreign = getattr(account, "is_foreign", False)
        fx_dep = trailing_return(view.fx_history, self._TREND_WINDOW)

        # Repatriation risk-off: heavy depreciation -> exit settled positions,
        # largest first, regardless of the equity trend. For a home-currency
        # account, also flag repatriation so the loop converts the freed FMU cash
        # back to the home currency at end of day (realizing the currency loss).
        if fx_dep > self._REPATRIATION_THRESHOLD:
            if is_foreign:
                account.repatriating = True
            exits: List[OrderIntent] = []
            held = sorted(
                (
                    (t, q) for t, q in account.settled_holdings.items()
                    if q >= 1 and prices.get(t, 0.0) > 0
                ),
                key=lambda tq: tq[1] * prices[tq[0]],
                reverse=True,
            )
            for ticker, qty in held:
                exits.append(sell(ticker, int(qty), prices[ticker]))
            return exits

        # Risk-on: no longer fleeing.
        if is_foreign:
            account.repatriating = False

        # Broad-market trend = average 21-day return across the universe,
        # measured in USD terms (local trend minus FMU depreciation).
        trend = exact_sum(
            trailing_return(view.history.get(t, []), self._TREND_WINDOW)
            for t in universe
        ) / len(universe)
        if trend - fx_dep <= 0.0:
            return []  # risk-off: stay put

        # Cadence gates entries only; the repatriation risk-off above always fires.
        pers = personality(account, archetype)
        if not pers.acts_today(view.day_index, account):
            return []

        # Foreign re-entry: convert any idle home-currency cash (held after a
        # prior repatriation) back into FMU at the live rate before deploying,
        # so the buy leg has FMU cash to spend (round-trip FX cost is charged).
        if is_foreign and account.home_cash > 0 and view.fx_rate:
            account.fund_from_home(account.home_cash, view.fx_rate)

        intents: List[OrderIntent] = []
        equity = account.equity(prices)
        per_name = approval_capped(
            equity * archetype.constraints.max_position_pct * 0.8 * pers.size_mult,
            archetype,
            pers,
        )
        ranked = sorted(
            universe, key=lambda t: trailing_return(view.history.get(t, []), 21), reverse=True
        )
        held = sum(1 for q in account.holdings.values() if q > 0)
        for ticker in ranked[: archetype.max_stocks]:
            if held >= archetype.max_stocks:
                break
            if account.holdings.get(ticker, 0) > 0:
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


behavior: Behavior = MacroBehavior()
