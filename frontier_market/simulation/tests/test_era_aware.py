"""
Tests for the opt-in era-aware frictions in MarketSimulation:
- execution spread/impact scaling by the active era's friction multipliers,
- the era's matching mode: the dealer, found with probability one minus the
  era's no-trade probability, and the call-over,
- the settlement lag, the default spread and impact models, delisting, and
- era-aware dividend withholding tax.

Default (era_aware=False) is exercised as bit-identical by the rest of the
simulation test suite; here we assert the opt-in behavior switches on correctly.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.infrastructure.event_store import EventType
from frontier_market.core.corporate_actions import CashDividend
from frontier_market.core.orderbook.order import OrderSide
from frontier_market.core.regulatory import get_era_profile
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.corporate_actions import (
    apply_corporate_action,
)
from frontier_market.simulation.tape import PriceTape

TICKERS = ["MZIM", "KIBE", "RAFA", "KAGA", "JIRA"]


def _trending_tape(start: date, n: int = 20) -> PriceTape:
    """A gently trending tape (drives the built-in momentum behaviors)."""
    dates = [start + timedelta(days=i) for i in range(n)]
    closes = {t: [10.0 * (1.0 + 0.01 * i) for i in range(n)] for t in TICKERS}
    volumes = {t: [5_000_000.0] * n for t in TICKERS}
    return PriceTape(dates=dates, closes=closes, volumes=volumes)


def _roster():
    reg = ParticipantRegistry()
    return [
        reg.build_participant("retail_1", "retail", capital=1_000_000),
        reg.build_participant("institutional_1", "institutional", capital=50_000_000),
    ]


@pytest.mark.unit
class TestEraFrictionScaling:
    def test_execution_price_widens_for_early_ats_era(self):
        # Continuous-LOB eras fill via _execution_price; the early-ATS era
        # (2006-2013) carries higher spread/impact multipliers than today, so a
        # buy fills at a worse (higher) price. (Pre-2006 eras route to the
        # call-over / OTC dealer paths instead, tested separately.)
        sim = MarketSimulation(_trending_tape(date(2008, 1, 1)), _roster(), seed=1,
                               era_aware=True)
        intent = OrderIntent(ticker="MZIM", side=OrderSide.BUY, quantity=100, price=10.0)
        prices = {"MZIM": 10.0}
        volumes = {"MZIM": 5_000_000.0}
        # Profile not set yet -> no scaling (baseline).
        base = sim._execution_price(intent, prices, volumes)
        sim._era_profile_today = get_era_profile("2008-01-01")  # spread x1.5, impact x1.4
        scaled = sim._execution_price(intent, prices, volumes)
        assert scaled > base

    def test_modern_era_no_scaling(self):
        sim = MarketSimulation(_trending_tape(date(2024, 1, 1)), _roster(), seed=1,
                               era_aware=True)
        intent = OrderIntent(ticker="MZIM", side=OrderSide.BUY, quantity=100, price=10.0)
        prices = {"MZIM": 10.0}
        volumes = {"MZIM": 5_000_000.0}
        base = sim._execution_price(intent, prices, volumes)
        sim._era_profile_today = get_era_profile("2025-08-08")  # POST_JULY_2025: multipliers 1.0
        same = sim._execution_price(intent, prices, volumes)
        assert same == pytest.approx(base)


@pytest.mark.unit
class TestMatchingModesInLoop:
    def test_otc_era_routes_to_dealer_and_emits_search_rejects(self):
        """PRE_1954 routes to the OTC dealer (contact prob = 1 - 0.6 = 0.4), so
        search failures yield fewer fills than the continuous baseline.

        Pooled over ten seeds: one run of this fixture makes five fills, too
        few to decide "fewer", and about half the seeds tie on their own.
        """
        trades_off = trades_on = rejects = 0
        for seed in range(10):
            sim_off = MarketSimulation(_trending_tape(date(1940, 1, 1)), _roster(),
                                       seed=seed, era_aware=False)
            while sim_off.step():
                pass
            trades_off += len(sim_off.event_log.of_type(EventType.TRADE_EXECUTED))

            sim_on = MarketSimulation(_trending_tape(date(1940, 1, 1)), _roster(),
                                      seed=seed, era_aware=True)
            while sim_on.step():
                pass
            trades_on += len(sim_on.event_log.of_type(EventType.TRADE_EXECUTED))
            rejects += sum(
                1 for e in sim_on.event_log.of_type(EventType.ORDER_REJECTED)
                if e.payload.get("reason") == "no_dealer_counterparty_otc"
            )

        assert trades_off > 0
        assert trades_on < trades_off  # dealer search failures dropped some fills
        assert rejects > 0

    def test_call_over_round_clears_crossing_flow_single_price(self):
        # Direct test of the call-over integration: opposing intents that cross
        # all fill at one clearing price (behavior-driven crossing on the same
        # ticker/day is rare in thin markets, so we drive it explicitly).
        reg = ParticipantRegistry()
        buyer = reg.build_participant("b", "retail", capital=10_000_000)
        seller = reg.build_participant("s", "institutional", capital=10_000_000)
        seller.account.holdings["MZIM"] = 1000.0
        seller.account.settled_holdings["MZIM"] = 1000.0
        sim = MarketSimulation(_trending_tape(date(1960, 1, 1)), [buyer, seller],
                               seed=1, era_aware=True)
        sim._era_profile_today = get_era_profile("1960-01-01")
        collected = [
            (buyer, OrderIntent(ticker="MZIM", side=OrderSide.BUY, quantity=100, price=10.5)),
            (seller, OrderIntent(ticker="MZIM", side=OrderSide.SELL, quantity=100, price=9.5)),
        ]
        booked = sim._clear_call_over_round(collected, {"MZIM": 10.0}, date(1960, 1, 5), "full")
        trades = sim.event_log.of_type(EventType.TRADE_EXECUTED)
        assert len(trades) == 2  # buyer and seller both fill
        assert len({round(t.payload["price"], 6) for t in trades}) == 1  # single price
        assert len(booked) == 2


@pytest.mark.unit
class TestEraSettlementAndModels:
    def test_settlement_lag_follows_era(self):
        for d, expected in [
            (date(1940, 1, 1), 14), (date(1965, 1, 1), 7),
            (date(2001, 1, 1), 5), (date(2008, 1, 1), 4), (date(2024, 1, 1), 3),
        ]:
            sim = MarketSimulation(_trending_tape(d), _roster(), seed=1, era_aware=True)
            sim.step()
            assert sim.participants[0].account.settlement_lag_days == expected

    def test_settlement_lag_unchanged_when_era_agnostic(self):
        sim = MarketSimulation(_trending_tape(date(1940, 1, 1)), _roster(), seed=1)
        sim.step()
        assert sim.participants[0].account.settlement_lag_days == 3  # bit-identical

    def test_era_aware_defaults_rich_friction_models_on(self):
        sim = MarketSimulation(_trending_tape(date(2008, 1, 1)), _roster(), seed=1,
                               era_aware=True)
        assert sim.spread_model is not None        # tier-aware spreads
        assert sim.impact_model is not None        # square-root-law impact
        # Default (era-agnostic) keeps the flat ExecutionConfig path.
        sim0 = MarketSimulation(_trending_tape(date(2008, 1, 1)), _roster(), seed=1)
        assert sim0.spread_model is None and sim0.impact_model is None

    def test_injected_models_not_overridden(self):
        sentinel = object()
        sim = MarketSimulation(_trending_tape(date(2008, 1, 1)), _roster(), seed=1,
                               era_aware=True, spread_model=sentinel)
        assert sim.spread_model is sentinel  # caller injection wins


@pytest.mark.unit
class TestDelisting:
    def test_delisted_security_stops_trading_after_date(self):
        tickers = ["MZIM", "KIBE"]
        dates = [date(1977, 6, 20) + timedelta(days=i) for i in range(30)]
        closes = {t: [10.0 + 0.05 * i for i in range(30)] for t in tickers}
        vol = {t: [5_000_000.0] * 30 for t in tickers}
        tape = PriceTape(dates=dates, closes=closes, volumes=vol)
        reg = ParticipantRegistry()
        roster = [reg.build_participant("r", "retail", capital=5_000_000)]
        sim = MarketSimulation(tape, roster, seed=1,
                               delistings={"KIBE": date(1977, 7, 1)})
        while sim.step():
            pass
        trades = sim.event_log.of_type(EventType.TRADE_EXECUTED)
        kibe_after = [
            e for e in trades
            if e.payload["ticker"] == "KIBE" and e.payload["date"] >= "1977-07-01"
        ]
        assert kibe_after == []  # delisted -> no trading on/after the delisting date


@pytest.mark.unit
class TestDividendWHT:
    def test_dividend_credited_net_of_wht(self):
        reg = ParticipantRegistry()
        div = CashDividend(ticker="MZIM", action_type=None, ex_date=date(1940, 1, 5),
                           dividend_per_share=5.0)
        p_gross = reg.build_participant("g", "retail", capital=1_000_000)
        p_net = reg.build_participant("n", "retail", capital=1_000_000)
        for p in (p_gross, p_net):
            p.account.apply_buy("MZIM", 100, 10.0, 0.0, date(1940, 1, 2))

        c_g0, c_n0 = p_gross.account.cash, p_net.account.cash
        # prev_close 105, adjusted 100 -> cash_per_share 5.0 on 100 shares.
        pg = apply_corporate_action(p_gross.account, div, 105.0)  # gross (wht 0)
        pn = apply_corporate_action(p_net.account, div, 105.0, dividend_wht_rate=0.15)

        assert (p_gross.account.cash - c_g0) == pytest.approx(500.0)   # 5 * 100
        assert (p_net.account.cash - c_n0) == pytest.approx(425.0)     # 5 * 0.85 * 100
        assert pn["wht_rate"] == 0.15
        assert "wht_rate" not in pg
