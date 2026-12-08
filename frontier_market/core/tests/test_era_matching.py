"""
Tests for era-aware order-book matching in the live ``core.Simulator`` and the
session machinery (the §C gap closure).

Covers, per era's ``MatchingMode``:
- CONTINUOUS_LOB (2006+): crossing orders match on submit (unchanged).
- CALL_OVER (1954-2005): orders accumulate and clear at discrete calls
  (``run_call``), with no continuous ``REGULAR`` session.
- OTC_DEALER (pre-1954): orders negotiate against the inventory-aware dealer book.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from frontier_market.core.simulator import Simulator
from frontier_market.core.orderbook import (
    MatchingEngine,
    OrderSide,
    OrderType,
)
from frontier_market.core.regulatory import MatchingMode, TradingSession
from frontier_market.core.regulatory.trading_sessions import (
    TradingSessionRules,
)


@pytest.mark.unit
class TestSimulatorEraMatching:
    def test_continuous_matches_on_submit(self):
        sim = Simulator.for_date("2024-06-03")
        assert sim._matching_mode == MatchingMode.CONTINUOUS_LOB
        sim.add_security("MZIM", reference_price=100.0)
        sim.submit_order("MZIM", "SELL", 1000, 100.0, "S1")
        _, _, trades = sim.submit_order("MZIM", "BUY", 1000, 100.0, "B1")
        assert len(trades) == 1  # immediate continuous fill
        assert sim.total_volume == 1000

    def test_call_over_accumulates_then_clears_at_call(self):
        sim = Simulator.for_date("1995-06-05")
        assert sim._matching_mode == MatchingMode.CALL_OVER
        sim.add_security("MZIM", reference_price=100.0)
        _, _, t1 = sim.submit_order("MZIM", "SELL", 1000, 100.0, "S1")
        _, _, t2 = sim.submit_order("MZIM", "BUY", 1000, 100.0, "B1")
        # No continuous fills on submit in a call-over era.
        assert t1 == [] and t2 == []
        assert sim.total_volume == 0
        res = sim.run_call("morning")
        matched = sum(r.matched_quantity for r in res["MZIM"].values())
        assert matched == 1000
        assert sim.total_volume == 1000

    def test_call_over_supports_two_calls_per_day(self):
        sim = Simulator.for_date("1965-06-03")
        sim.add_security("MZIM", reference_price=100.0)
        # Morning call.
        sim.submit_order("MZIM", "SELL", 500, 100.0, "S1")
        sim.submit_order("MZIM", "BUY", 500, 100.0, "B1")
        sim.run_call("morning")
        assert sim.total_volume == 500
        # The book re-arms, so a second (closing) call accepts and clears fresh orders.
        sim.submit_order("MZIM", "SELL", 300, 100.0, "S2")
        sim.submit_order("MZIM", "BUY", 300, 100.0, "B2")
        sim.run_call("closing")
        assert sim.total_volume == 800

    def test_otc_dealer_negotiates_sparsely(self):
        sim = Simulator.for_date("1940-06-03")
        assert sim._matching_mode == MatchingMode.OTC_DEALER
        sim.add_security("MZIM", reference_price=100.0)
        fills = sum(
            len(sim.submit_order("MZIM", "BUY", 1000, None, f"B{i}")[2])
            for i in range(20)
        )
        # Dealer search + inventory cap -> partial (sparse) fill rate, not all-or-none.
        assert 0 < fills < 20


@pytest.mark.unit
class TestRunCallOver:
    """The engine-level call-over helper clears multiple tickers, each at one price."""

    def test_run_call_over_clears_each_ticker_once(self):
        eng = MatchingEngine()
        eng.start_auction()
        for tk in ("AAA", "BBB"):
            eng.submit_order(
                ticker=tk, side=OrderSide.SELL, order_type=OrderType.LIMIT,
                quantity=1000, price=100.0, trader_id="S",
            )
            eng.submit_order(
                ticker=tk, side=OrderSide.BUY, order_type=OrderType.LIMIT,
                quantity=1000, price=100.0, trader_id="B",
            )
        results = eng.run_call_over(["AAA", "BBB"])
        assert set(results) == {"AAA", "BBB"}
        assert all(r.matched_quantity == 1000 for r in results.values())


@pytest.mark.unit
class TestEraSessionReporting:
    def test_no_regular_session_pre_2006(self):
        for d in ("1940-06-01", "1965-06-01", "1995-06-01"):
            rules = TradingSessionRules.for_date(d)
            for h in range(8, 16):
                assert (
                    rules.get_current_session(datetime(2020, 6, 1, h, 0))
                    != TradingSession.REGULAR
                )

    def test_call_over_call_times(self):
        rules = TradingSessionRules.for_date("1995-06-01")
        assert rules.matching_mode == MatchingMode.CALL_OVER
        assert len(rules.call_times()) == 2  # morning + closing

    def test_continuous_session_unchanged(self):
        rules = TradingSessionRules.for_date("2024-06-01")
        assert (
            rules.get_current_session(datetime(2020, 6, 1, 11, 0))
            == TradingSession.REGULAR
        )
