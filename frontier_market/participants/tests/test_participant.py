"""Tests for the Participant orchestration (act filtering, fills, fees, stats)."""

from __future__ import annotations

import random
from datetime import date

import pytest

from frontier_market.frictions import FeeBreakdown
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.behaviors import MarketView
from frontier_market.core.orderbook.order import OrderSide


TICKERS = ["MZIM", "KIBE", "RAFA", "KAGA", "JIRA"]


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _view() -> MarketView:
    hist = {t: [10.0 * (1.0 + 0.01 * i) for i in range(40)] for t in TICKERS}
    prices = {t: hist[t][-1] for t in TICKERS}
    return MarketView(prices=prices, tickers=TICKERS, history=hist, rng=random.Random(0))


def test_act_filters_constraint_violations(registry):
    p = registry.build_participant("r", "retail", capital=10_000_000)
    # Force an impossible single-name limit so behavior intents get filtered.
    p.archetype.constraints.max_position_pct = 0.0
    assert p.act(_view()) == []


def test_on_fill_books_buy_and_sell(registry):
    p = registry.build_participant("r", "retail", capital=10_000_000)
    price = _view().prices["MZIM"]
    assert p.on_fill("MZIM", OrderSide.BUY, 1000, price, date(2024, 1, 2))
    assert p.account.holdings["MZIM"] == 1000
    # Cannot sell before settlement.
    assert not p.on_fill("MZIM", OrderSide.SELL, 1000, price, date(2024, 1, 2))
    p.account.process_settlements(date(2024, 1, 5))
    assert p.on_fill("MZIM", OrderSide.SELL, 1000, price, date(2024, 1, 5))
    assert p.account.holdings.get("MZIM", 0) == 0


def test_outside_a_simulation_the_trade_date_picks_the_engine(registry):
    """A participant with no engine assigned pays what the era's engine for its
    archetype charges on the trade date; with no date it cannot be priced."""
    from frontier_market.frictions.fees import participant_fee_engine

    p = registry.build_participant("r", "retail")
    assert p.fee_engine is None
    for on in (date(2003, 3, 3), date(2024, 1, 2)):
        expected = participant_fee_engine(on, p.archetype).equity_trade_cost(
            1_000_000, "buy"
        ).total
        assert p.compute_fee(1_000_000, "buy", on=on) == pytest.approx(expected)
    with pytest.raises(RuntimeError, match="no fee engine"):
        p.compute_fee(1_000_000, "buy")


def test_fee_engine_injection(registry):
    p = registry.build_participant("r", "retail")

    class FakeFeeEngine:
        # Returns the real type, so the fake cannot drift from the engine's shape.
        def equity_trade_cost(self, value, side, quantity=None):
            return FeeBreakdown({"brokerage": value * 0.01, "vat_on_brokerage": value * 0.0016})

    p.fee_engine = FakeFeeEngine()
    assert p.compute_fee(1_000_000, "buy") == pytest.approx(11_600)


def test_every_fill_passes_its_share_quantity_to_the_fee_engine(registry):
    """The engine needs the share count to recognize an odd lot. A sell
    charges each part on its own value but passes the whole fill's quantity."""
    p = registry.build_participant("r", "retail", capital=1e6)
    seen = []

    class RecordingFeeEngine:
        def equity_trade_cost(self, value, side, quantity=None):
            seen.append((side, quantity))
            return FeeBreakdown({"brokerage": value * 0.01})

    p.fee_engine = RecordingFeeEngine()
    day = date(2024, 6, 3)
    assert p.on_fill("MZIM", OrderSide.BUY, 30, 100.0, day)
    p.account.process_settlements(date(2024, 6, 10))
    assert p.on_fill("MZIM", OrderSide.SELL, 30, 100.0, day)
    assert seen == [("buy", 30), ("sell", 30), ("sell", 30)]


def test_real_fee_engine_charges_the_total_once(registry):
    """compute_fee charges the breakdown's total, which is the sum of its parts."""
    from frontier_market.frictions.fees import FeeEngine

    p = registry.build_participant("r", "retail")
    p.fee_engine = FeeEngine(on=date(2024, 6, 3))
    breakdown = p.fee_engine.equity_trade_cost(100_000, "buy")
    assert breakdown.total == sum(breakdown.values())
    assert p.compute_fee(100_000, "buy") == pytest.approx(breakdown.total)


def test_risk_limit_breach_detected(registry):
    p = registry.build_participant("prop", "proprietary_trader", capital=1_000_000_000)
    prices = {"MZIM": 50.0}
    p.start_trading_day(prices)
    # Drop equity 5% -> exceeds 2% daily loss limit.
    p.account.cash *= 0.95
    result = p.risk_check(prices)
    assert not result.ok


def test_statistics_keys(registry):
    p = registry.build_participant("r", "retail")
    stats = p.statistics({"MZIM": 50.0})
    for key in ("participant_id", "archetype", "equity", "total_return", "realized_pnl"):
        assert key in stats


def _slb_market():
    from frontier_market.core.slb import SLBMarket
    return SLBMarket(eligible_tickers={"MZIM"}, shares_issued={"MZIM": 1_000_000})


def test_permitted_participant_opens_and_covers_short(registry):
    p = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    p.slb_market = _slb_market()
    assert p.can_short
    d = date(2024, 6, 19)
    # sell with no holdings -> opens a covered short
    assert p.on_fill("MZIM", OrderSide.SELL, 1000, 50.0, d)
    assert p.account.holdings["MZIM"] == -1000
    assert p.account.collateral_posted > 0
    # buy -> covers, releases collateral, realizes (50-45)*1000 less the fee
    # on both legs
    assert p.on_fill("MZIM", OrderSide.BUY, 1000, 45.0, d)
    assert p.account.holdings.get("MZIM", 0) == 0
    assert p.account.collateral_posted == pytest.approx(0.0)
    from frontier_market.frictions.fees import participant_fee_engine

    engine = participant_fee_engine(d, p.archetype)
    fees = (
        engine.equity_trade_cost(50_000.0, "sell", quantity=1000).total
        + engine.equity_trade_cost(45_000.0, "buy", quantity=1000).total
    )
    assert p.account.realized_pnl == pytest.approx(5_000.0 - fees)


def test_non_permitted_participant_cannot_short(registry):
    p = registry.build_participant("r", "retail", capital=1_000_000.0)
    p.slb_market = _slb_market()
    assert not p.can_short
    # sell beyond (zero) holdings is dropped — no negative position
    p.on_fill("MZIM", OrderSide.SELL, 1000, 50.0, date(2024, 6, 19))
    assert p.account.holdings.get("MZIM", 0) == 0


def test_a_sell_whose_short_cannot_open_books_nothing(registry):
    """A fill books in full or not at all: when the short part cannot open,
    the long part is not sold either, and the refusal says why."""
    p = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    p.slb_market = _slb_market()                     # lends MZIM only
    p.account.holdings["KIBE"] = 500.0
    p.account.settled_holdings["KIBE"] = 500.0
    cash = p.account.cash
    assert not p.on_fill("KIBE", OrderSide.SELL, 1_500, 50.0, date(2024, 6, 19))
    assert p.account.holdings["KIBE"] == 500.0 and p.account.cash == cash
    assert "eligible" in p.last_fill_refusal


def test_a_short_needs_no_long_position_left(registry):
    p = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    p.slb_market = _slb_market()
    p.account.holdings["MZIM"] = 300.0               # bought, not yet settled
    assert not p.on_fill("MZIM", OrderSide.SELL, 1_000, 50.0, date(2024, 6, 19))
    assert p.last_fill_refusal == "long position in MZIM still open"
    assert p.account.holdings["MZIM"] == 300.0


def test_the_borrow_is_checked_when_a_sell_is_placed(registry):
    from frontier_market.participants.behaviors.base import MarketView
    from frontier_market.participants.substrate.order_intent import OrderIntent
    p = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    p.slb_market = _slb_market()
    d = date(2024, 6, 19)
    p.slb_market.seed_lenders({"MZIM": 50.0}, d)
    view = MarketView(prices={"MZIM": 50.0, "KIBE": 50.0}, tickers=["MZIM", "KIBE"],
                      current_date=d)
    sell = lambda t: OrderIntent(ticker=t, side=OrderSide.SELL, quantity=1_000, price=50.0)
    assert p._borrow_refusal(sell("MZIM"), [], view) is None
    assert "eligible" in p._borrow_refusal(sell("KIBE"), [], view)
    # Shares the seat already holds free need no borrow.
    p.account.holdings["KIBE"] = 1_000.0
    p.account.settled_holdings["KIBE"] = 1_000.0
    assert p._borrow_refusal(sell("KIBE"), [], view) is None
    # ... unless a sell allowed earlier on the same bar already uses them.
    assert "eligible" in p._borrow_refusal(sell("KIBE"), [sell("KIBE")], view)
