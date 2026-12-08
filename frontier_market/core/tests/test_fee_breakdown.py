"""FeeBreakdown, and the fee and levy calculations that return one.

A breakdown's values are its components and its total is an attribute, so
summing the values gives the total: no caller can count the charge twice.
"""

from __future__ import annotations

import datetime as dt
from datetime import datetime

import pytest

from frontier_market.core.fee_breakdown import FeeBreakdown
from frontier_market.core.regulatory.trading_sessions import TradingSessionRules
from frontier_market.core.slb import fees as slb
from frontier_market.core.slb.fees import SLBFeeCalculator
from frontier_market.frictions.market_impact import EnhancedMarketImpactModel


class TestFeeBreakdown:
    def test_the_total_is_the_sum_of_the_components(self):
        b = FeeBreakdown({"brokerage": 100.0, "levy": 12.5})
        assert b.total == 112.5 == sum(b.values())
        assert dict(b) == {"brokerage": 100.0, "levy": 12.5}
        assert "total" not in b

    def test_a_stated_total_wins(self):
        b = FeeBreakdown({"a": 1.0, "b": 2.0}, total=3.5)
        assert b.total == 3.5

    def test_labels_are_kept_apart_from_amounts(self):
        b = FeeBreakdown({"brokerage": 10.0}, tier="small_trades")
        assert b.info["tier"] == "small_trades"
        assert list(b) == ["brokerage"]

    def test_it_is_read_only(self):
        b = FeeBreakdown({"brokerage": 10.0}, tier="x")
        with pytest.raises(TypeError):
            b["brokerage"] = 0.0          # type: ignore[index]
        with pytest.raises(TypeError):
            b.info["tier"] = "y"          # type: ignore[index]
        with pytest.raises(AttributeError):
            b.total = 0.0                 # type: ignore[misc]

    def test_plus_adds_a_component_and_raises_the_total(self):
        b = FeeBreakdown({"brokerage": 10.0}, tier="x").plus("topup", 2.5)
        assert dict(b) == {"brokerage": 10.0, "topup": 2.5}
        assert b.total == 12.5 and b.info["tier"] == "x"

    def test_to_dict_and_equality(self):
        b = FeeBreakdown({"a": 1.0}, tier="t")
        assert b.to_dict() == {"a": 1.0, "total": 1.0, "tier": "t"}
        assert b == FeeBreakdown({"a": 1.0}, tier="t")
        assert b != FeeBreakdown({"a": 1.0}, total=2.0, tier="t")
        assert b != {"a": 1.0}

    def test_an_empty_breakdown_costs_nothing(self):
        assert FeeBreakdown({}).total == 0


class TestSLBFees:
    _CALC = SLBFeeCalculator()

    def test_the_stated_combined_rates_match_their_parts(self):
        """The totals are stated rates; this pins them to the parts they combine."""
        assert slb.LENDER_TOTAL_LEVY == pytest.approx(
            slb.LENDER_CDR_LEVY + slb.LENDER_AGENT_COMMISSION + slb.LENDER_GUARANTEE_LEVY)
        assert slb.BORROWER_TOTAL_LEVY == pytest.approx(
            slb.BORROWER_CDR_LEVY + slb.BORROWER_AGENT_COMMISSION + slb.BORROWER_GUARANTEE_LEVY)

    def test_lender_commissions(self):
        b = self._CALC.lender_commissions(1_000.0)
        assert set(b) == {"cdr", "agent", "guarantee"}
        assert b.total == pytest.approx(160.0) == pytest.approx(sum(b.values()))

    def test_net_lending_fee_is_gross_less_the_commissions(self):
        gross = self._CALC.gross_lending_fee(1_000, 25.0, 0.03, 30)
        net = self._CALC.net_lending_fee(1_000, 25.0, 0.03, 30)
        assert net == pytest.approx(gross - self._CALC.lender_commissions(gross).total)

    def test_borrower_levies_prorate_by_duration(self):
        year = self._CALC.borrower_levies(1_000, 25.0, 365)
        month = self._CALC.borrower_levies(1_000, 25.0, 30)
        assert year.total == pytest.approx(25_000.0 * slb.BORROWER_TOTAL_LEVY)
        assert month.total == pytest.approx(year.total * 30 / 365)

    def test_total_borrower_cost(self):
        b = self._CALC.total_borrower_cost(1_000, 25.0, 0.03, 30)
        assert set(b) == {"lending_fee", "levies"}
        assert b["lending_fee"] == pytest.approx(self._CALC.gross_lending_fee(1_000, 25.0, 0.03, 30))
        assert b["levies"] == pytest.approx(self._CALC.borrower_levies(1_000, 25.0, 30).total)
        assert b.total == pytest.approx(sum(b.values()))


def test_total_execution_cost_adds_impact_and_transaction_cost():
    model = EnhancedMarketImpactModel()
    on = dt.date(2024, 6, 3)
    b = model.calculate_total_execution_cost("MZIM", 500_000.0, 50_000_000.0, "buy", on)
    assert b["market_impact"] == pytest.approx(
        model.calculate_market_impact("MZIM", 500_000.0, 50_000_000.0))
    assert b["transaction_cost"] == pytest.approx(
        model.calculate_transaction_cost("MZIM", 500_000.0, "buy", on))
    assert b.total == pytest.approx(b["market_impact"] + b["transaction_cost"])


def test_transaction_cost_raises_for_a_date_the_schedule_does_not_cover():
    """A missing fee rule is an error, never an invented rate."""
    with pytest.raises(ValueError, match="No effective fee rule"):
        EnhancedMarketImpactModel().calculate_transaction_cost(
            "MZIM", 2_000.0, "buy", dt.date(1900, 1, 1))


@pytest.mark.parametrize("clock, expected", [
    ((14, 59), False), ((15, 0), True), ((15, 14), True), ((15, 15), False)])
def test_the_correction_window_is_the_quarter_hour_after_the_close(clock, expected):
    rules = TradingSessionRules()
    assert rules.is_correction_window(datetime(2024, 6, 3, *clock)) is expected


def test_repr_shows_the_parts_the_total_and_the_labels():
    b = FeeBreakdown({"brokerage": 100.0, "levy": 12.5}, tier="small")
    assert repr(b) == "FeeBreakdown({'brokerage': 100.0, 'levy': 12.5}, total=112.5, tier='small')"
