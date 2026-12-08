"""Tests that each bespoke behavior emits sensible, distinct order intents."""

from __future__ import annotations

import random

import pytest

from frontier_market.participants.behaviors import MarketView, get_behavior
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.substrate.portfolio import Portfolio
from frontier_market.core.orderbook.order import OrderSide


TICKERS = ["MZIM", "KIBE", "RAFA", "KAGA", "JIRA"]


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _rising_view() -> MarketView:
    hist = {t: [10.0 * (1.0 + 0.01 * i) for i in range(40)] for t in TICKERS}
    prices = {t: hist[t][-1] for t in TICKERS}
    return MarketView(prices=prices, tickers=TICKERS, history=hist, rng=random.Random(0))


def _falling_view() -> MarketView:
    hist = {t: [10.0 * (1.0 - 0.005 * i) for i in range(40)] for t in TICKERS}
    prices = {t: hist[t][-1] for t in TICKERS}
    return MarketView(prices=prices, tickers=TICKERS, history=hist, rng=random.Random(0))


def test_all_intents_valid(registry):
    view = _rising_view()
    for name in registry.list_archetypes():
        p = registry.build_participant(f"{name}_x", name, capital=10_000_000)
        intents = p.behavior.decide(p.archetype, p.account, p.portfolio, view)
        for it in intents:
            assert it.quantity > 0
            assert it.side in (OrderSide.BUY, OrderSide.SELL)
            assert it.ticker in TICKERS


def test_momentum_buys_in_uptrend(registry):
    p = registry.build_participant("r", "retail", capital=10_000_000)
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _rising_view())
    assert any(i.side == OrderSide.BUY for i in intents)


def test_momentum_idle_in_downtrend(registry):
    p = registry.build_participant("r", "retail", capital=10_000_000)
    # No holdings + falling market -> momentum should not buy.
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _falling_view())
    assert all(i.side != OrderSide.BUY for i in intents)


def test_market_maker_quotes_two_sided(registry):
    p = registry.build_participant("mm", "market_maker", capital=5_000_000_000)
    # Give it settled inventory so it can also quote asks.
    p.account.holdings["MZIM"] = 100_000
    p.account.settled_holdings["MZIM"] = 100_000
    p.account.cost_basis["MZIM"] = 9.0
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _rising_view())
    sides = {i.side for i in intents if i.ticker == "MZIM"}
    assert OrderSide.BUY in sides and OrderSide.SELL in sides


def test_buy_hold_holds_after_invested(registry):
    p = registry.build_participant("c", "crowdfunding_investor", capital=100_000)
    first = p.behavior.decide(p.archetype, p.account, p.portfolio, _rising_view())
    assert first, "buy_hold should invest initially"
    # Simulate being invested.
    p.account.holdings["MZIM"] = 1000
    second = p.behavior.decide(p.archetype, p.account, p.portfolio, _rising_view())
    assert second == []


def test_index_tracking_builds_basket(registry):
    p = registry.build_participant("idx", "passive_investor", capital=1_000_000_000)
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _rising_view())
    assert all(i.side == OrderSide.BUY for i in intents)
    assert len(intents) >= 1


# --------------------------------------------------------- silent-inertness
# Guards: behaviors must size under
# their archetype's approval threshold (constraint gate) at default capital,
# and the index tracker must build its initial basket even when the
# equal-weight target is inside the rebalance drift band (universe >= 20).

def _wide_rising_view(nbars: int = 64, n: int = 20) -> MarketView:
    tickers = [f"T{i:02d}" for i in range(n)]
    hist = {t: [50.0 * (1.0 + 0.002) ** i for i in range(nbars)] for t in tickers}
    prices = {t: hist[t][-1] for t in tickers}
    return MarketView(
        prices=prices, tickers=tickers, history=hist, rng=random.Random(0),
        tier_map={t: "TIER_1" for t in tickers},
    )


def test_fund_manager_default_capital_passes_approval_gate(registry):
    # 5B default capital sized per-name orders at 545-642M against the 500M
    # threshold, so act() dropped every intent and the archetype was inert.
    p = registry.build_participant("fund_manager_1", "fund_manager")
    view = _wide_rising_view()
    proposed = p.behavior.decide(p.archetype, p.account, p.portfolio, view)
    allowed = p.act(view)
    assert proposed and allowed, "fund manager must deploy at default capital"
    thr = p.archetype.constraints.approval_threshold_fmu
    for it in proposed:
        assert it.quantity * it.price <= thr


def test_passive_investor_deploys_at_default_capital(registry):
    # Universe >= 20: the drift-band gate deadlocked the initial build.
    # Universe < 20: per-order notional breached the 100M threshold at 2B.
    for n in (8, 20, 25):
        p = registry.build_participant("pv_1", "passive_investor")
        view = _wide_rising_view(n=n)
        allowed = p.act(view)
        assert allowed, f"passive investor inert with a {n}-name universe"


def test_balanced_needs_64_bars_for_63_day_trend(registry):
    # trailing_return(series, 63) needs 64 observations; at exactly 63 bars
    # the entry signal is 0.0.
    p = registry.build_participant("h", "hnwi")
    assert p.act(_wide_rising_view(nbars=63)) == []
    assert p.act(_wide_rising_view(nbars=64))


def test_no_archetype_silently_inert_at_default_capital(registry):
    # Invariant: whatever a behavior proposes at its archetype's default
    # capital, the constraint gate must not drop all of it.
    view = _wide_rising_view()
    for name in registry.list_archetypes():
        p = registry.build_participant(f"{name}_1", name)
        proposed = p.behavior.decide(p.archetype, p.account, p.portfolio, view)
        if proposed:
            assert p.act(view), f"{name} proposes orders but all are rejected"
