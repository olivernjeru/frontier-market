"""Market-neutral long/short behavior tests.

The hedger goes long top-ranked names and short bottom-ranked names in equal
notional; the short leg only materializes when the archetype permits shorting
(it is further gated to 2017+ by the SLB layer at fill time).
"""

from __future__ import annotations

import random

import pytest

from frontier_market.participants.behaviors.base import MarketView
from frontier_market.participants.behaviors.market_neutral_long_short import (
    MarketNeutralLongShort,
)
from frontier_market.participants.registry import get_participant_registry
from frontier_market.core.orderbook.order import OrderSide


def _view(n=6):
    tickers = [f"T{i}" for i in range(n)]
    prices, hist = {}, {}
    for i, t in enumerate(tickers):
        # First half rising (winners), second half falling (losers).
        if i < n // 2:
            series = [100.0 + j * (i + 1) * 0.5 for j in range(22)]
        else:
            series = [100.0 - j * (i - n // 2 + 1) * 0.5 for j in range(22)]
        hist[t] = series
        prices[t] = series[-1]
    return MarketView(prices=prices, tickers=tickers, history=hist,
                      rng=random.Random(0), day_index=0)


@pytest.fixture(scope="module")
def registry():
    return get_participant_registry()


def test_builds_both_legs_when_short_permitted(registry):
    p = registry.build_participant("ls", "long_short_fund", capital=3_000_000_000.0)
    intents = MarketNeutralLongShort(top_k=2).decide(
        p.archetype, p.account, p.portfolio, _view()
    )
    buys = {i.ticker for i in intents if i.side == OrderSide.BUY}
    sells = {i.ticker for i in intents if i.side == OrderSide.SELL}
    assert buys, "expected a long leg"
    assert sells, "expected a short leg (archetype permits shorting)"
    # Winners are bought, losers are sold.
    assert buys & {"T0", "T1"}
    assert sells & {"T4", "T5"}


def test_long_only_fallback_when_short_not_permitted(registry):
    # institutional cannot short -> the behavior emits only the long leg.
    p = registry.build_participant("inst", "institutional", capital=3_000_000_000.0)
    intents = MarketNeutralLongShort(top_k=2).decide(
        p.archetype, p.account, p.portfolio, _view()
    )
    assert intents, "should still build a long leg"
    assert all(i.side == OrderSide.BUY for i in intents), "no short leg without permission"


def test_respects_single_name_position_limit(registry):
    p = registry.build_participant("ls", "long_short_fund", capital=3_000_000_000.0)
    arch = p.archetype
    view = _view()
    intents = MarketNeutralLongShort(top_k=1, gross_exposure=2.0).decide(
        arch, p.account, p.portfolio, view
    )
    equity = p.account.equity(view.prices)
    for i in intents:
        notional = i.quantity * view.prices[i.ticker]
        assert notional <= equity * arch.constraints.max_position_pct + 1.0
