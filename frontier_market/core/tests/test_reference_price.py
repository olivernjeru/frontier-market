"""
Tests for FME Reference Price & VWAP Calculation.

Validates:
- VWAP calculation
- Tick rounding
- Price limit clamping
- Single-trade exception
- 100-share threshold for closing price update
- Newly listed securities: no reference on day 1
- ETF reference = NAV
- Buy-in board reference price
- Day transition (end_of_day, start_new_day)
- Trade recording and session management
"""

from __future__ import annotations

import pytest
from frontier_market.core.regulatory.reference_price import (
    ReferencePriceEngine,
    TradeSummary,
)


@pytest.fixture
def engine():
    return ReferencePriceEngine()


class TestTradeSummary:
    def test_value_property(self):
        t = TradeSummary(price=100.0, quantity=50)
        assert t.value == 5000.0


class TestTradeRecording:
    def test_record_single_trade(self, engine):
        engine.record_trade("KIBE", 42.0, 200)
        assert engine.get_session_trade_count("KIBE") == 1
        assert engine.get_session_volume("KIBE") == 200

    def test_record_multiple_trades(self, engine):
        engine.record_trade("KIBE", 42.0, 200)
        engine.record_trade("KIBE", 43.0, 300)
        assert engine.get_session_trade_count("KIBE") == 2
        assert engine.get_session_volume("KIBE") == 500

    def test_ticker_case_insensitive(self, engine):
        engine.record_trade("kibe", 42.0, 100)
        assert engine.get_session_trade_count("KIBE") == 1

    def test_clear_session_trades(self, engine):
        engine.record_trade("KIBE", 42.0, 200)
        engine.clear_session_trades()
        assert engine.get_session_trade_count("KIBE") == 0


class TestVWAP:
    def test_single_trade_vwap(self, engine):
        engine.record_trade("KIBE", 50.0, 100)
        assert engine.calculate_vwap("KIBE") == 50.0

    def test_two_trades_vwap(self, engine):
        engine.record_trade("KIBE", 50.0, 100)
        engine.record_trade("KIBE", 60.0, 100)
        # VWAP = (50*100 + 60*100) / (100+100) = 11000/200 = 55.0
        assert engine.calculate_vwap("KIBE") == 55.0

    def test_weighted_vwap(self, engine):
        engine.record_trade("KIBE", 50.0, 300)
        engine.record_trade("KIBE", 60.0, 100)
        # VWAP = (50*300 + 60*100) / (300+100) = 21000/400 = 52.5
        assert engine.calculate_vwap("KIBE") == 52.5

    def test_no_trades_returns_none(self, engine):
        assert engine.calculate_vwap("KIBE") is None

    def test_unknown_ticker_returns_none(self, engine):
        assert engine.calculate_vwap("NONEXISTENT") is None


class TestReferencePriceRules:
    """Core reference price computation rules."""

    def test_rule_7_6_1_vwap_used(self, engine):
        """Reference = VWAP when conditions met."""
        engine.set_previous_reference("MZIM", 20.0)
        engine.record_trade("MZIM", 20.5, 200)
        engine.record_trade("MZIM", 21.0, 100)
        price, reason = engine.compute_reference_price("MZIM")
        assert reason == "vwap_rule_7_6_1"

    def test_a_single_trade_sets_the_vwap(self, engine):
        """No rule keeps the previous reference after one trade: one trade of at
        least 100 shares is the session's VWAP (Rules 7.6.1-7.6.4); Rule 7.6.5
        covers a session without trades."""
        engine.set_previous_reference("KIBE", 40.0)
        engine.record_trade("KIBE", 42.0, 200)
        price, reason = engine.compute_reference_price("KIBE")
        assert price == 42.0
        assert reason == "vwap_rule_7_6_1"

    def test_rule_7_6_6_below_100_shares(self, engine):
        """< 100 shares traded, keep previous reference."""
        engine.set_previous_reference("KIBE", 40.0)
        engine.record_trade("KIBE", 42.0, 30)
        engine.record_trade("KIBE", 43.0, 20)
        price, reason = engine.compute_reference_price("KIBE")
        assert price == 40.0
        assert reason == "below_100_share_threshold_rule_7_6_6"

    def test_rule_7_6_4_upper_limit_clamping(self, engine):
        """VWAP at upper limit uses limit."""
        engine.set_previous_reference("ABC", 100.0)
        engine.record_trade("ABC", 200.0, 150)
        engine.record_trade("ABC", 200.0, 150)
        price, reason = engine.compute_reference_price(
            "ABC", price_limit_upper=110.0
        )
        assert price == 110.0

    def test_rule_7_6_4_lower_limit_clamping(self, engine):
        """VWAP at lower limit uses limit."""
        engine.set_previous_reference("ABC", 100.0)
        engine.record_trade("ABC", 10.0, 150)
        engine.record_trade("ABC", 10.0, 150)
        price, reason = engine.compute_reference_price(
            "ABC", price_limit_lower=90.0
        )
        assert price == 90.0

    def test_no_trades_returns_previous_reference(self, engine):
        engine.set_previous_reference("KIBE", 40.0)
        price, reason = engine.compute_reference_price("KIBE")
        assert price == 40.0
        assert reason == "no_trades_previous_reference"

    def test_no_trades_no_previous_returns_zero(self, engine):
        price, reason = engine.compute_reference_price("UNKNOWN")
        assert price == 0.0
        assert reason == "no_trades_no_previous"


class TestNewlyListed:
    """Newly listed securities."""

    def test_newly_listed_no_reference(self, engine):
        engine.mark_newly_listed("NEW")
        price, reason = engine.compute_reference_price("NEW")
        assert price == 0.0
        assert reason == "newly_listed_no_reference_rule_7_7"

    def test_is_newly_listed(self, engine):
        assert not engine.is_newly_listed("KIBE")
        engine.mark_newly_listed("KIBE")
        assert engine.is_newly_listed("KIBE")

    def test_clear_newly_listed(self, engine):
        engine.mark_newly_listed("KIBE")
        engine.clear_newly_listed("KIBE")
        assert not engine.is_newly_listed("KIBE")


class TestETFReference:
    """Rule 7.8: the last normal-board trade, else the market makers' quotes."""

    def test_the_last_trade_sets_it(self, engine):
        engine.mark_etf("NEWGOLD")
        engine.record_trade("NEWGOLD", 1490.0, 300)
        engine.record_trade("NEWGOLD", 1510.0, 100)
        price, reason = engine.compute_reference_price("NEWGOLD")
        assert (price, reason) == (1510.0, "etf_last_trade_rule_7_8_1")

    def test_without_trades_the_firm_quotes_set_it(self, engine):
        engine.mark_etf("NEWGOLD")
        engine.set_etf_firm_quotes("NEWGOLD", 1495.0, 1505.0)
        price, reason = engine.compute_reference_price("NEWGOLD")
        assert (price, reason) == (1500.0, "etf_firm_quotes_rule_7_8_2")

    def test_without_trades_or_quotes_the_previous_reference_stands(self, engine):
        engine.mark_etf("NEWGOLD")
        engine.set_previous_reference("NEWGOLD", 1480.0)
        price, _reason = engine.compute_reference_price("NEWGOLD")
        assert price == 1480.0

    def test_quotes_last_one_session(self, engine):
        engine.mark_etf("NEWGOLD")
        engine.set_etf_firm_quotes("NEWGOLD", 1495.0, 1505.0)
        engine.clear_session_trades()
        assert "NEWGOLD" not in engine.etf_firm_quotes


class TestDayTransition:
    def test_end_of_day_returns_closing_prices(self, engine):
        engine.set_previous_reference("KIBE", 40.0)
        engine.record_trade("KIBE", 42.0, 200)
        engine.record_trade("KIBE", 43.0, 300)
        closes = engine.end_of_day()
        assert "KIBE" in closes

    def test_start_new_day_clears_trades(self, engine):
        engine.record_trade("KIBE", 42.0, 200)
        engine.start_new_day({"KIBE": 42.0})
        assert engine.get_session_trade_count("KIBE") == 0
        assert engine.previous_reference_prices["KIBE"] == 42.0

    def test_start_new_day_clears_newly_listed(self, engine):
        engine.mark_newly_listed("NEW")
        engine.start_new_day()
        assert not engine.is_newly_listed("NEW")

    def test_update_previous_references_bulk(self, engine):
        engine.update_previous_references({"KIBE": 40.0, "MZIM": 20.0})
        assert engine.previous_reference_prices["KIBE"] == 40.0
        assert engine.previous_reference_prices["MZIM"] == 20.0


class TestClosingPrice:
    def test_compute_closing_stores_result(self, engine):
        engine.set_previous_reference("KIBE", 40.0)
        engine.record_trade("KIBE", 42.0, 200)
        engine.record_trade("KIBE", 43.0, 300)
        price, reason = engine.compute_closing_price("KIBE")
        assert "KIBE" in engine.closing_prices

    def test_compute_all_closing_prices(self, engine):
        engine.set_previous_reference("KIBE", 40.0)
        engine.set_previous_reference("MZIM", 20.0)
        engine.record_trade("KIBE", 42.0, 200)
        engine.record_trade("KIBE", 43.0, 300)
        results = engine.compute_all_closing_prices()
        assert "KIBE" in results
        assert "MZIM" in results
