"""Default-constructed components must not read the wall clock.

Reproducibility is the scientific claim this package makes: identical inputs
must give identical outputs, this year and next. The date a fee is priced on
selects the fee schedule and the era (see ``settlement_is_physical``), so two
defaults matter:

1. ``FeeEngine()`` with no ``on`` uses the fixed ``DEFAULT_FEE_DATE``, so the
   same script gives the same fees in every calendar year.

2. ``EnhancedMarketImpactModel.calculate_transaction_cost`` uses the same fixed
   date when ``trade_date`` is not given, so its cost and its result cache do
   not move with the calendar.

The fixed dates are fallbacks, not recommendations: callers that know the
simulated date should pass it. These tests pin the fallbacks so they cannot
become wall-clock reads.
"""

from __future__ import annotations

import datetime as dt

import pytest

from frontier_market.frictions.fees import DEFAULT_FEE_DATE, FeeEngine


class TestFeeEngineDefaultDate:
    def test_default_is_a_fixed_date_not_today(self):
        assert FeeEngine().on == DEFAULT_FEE_DATE
        assert FeeEngine().on != dt.date.today()

    def test_default_is_the_current_statutory_schedule(self):
        """A fixed date inside the schedule in force from 2016, whose values the
        2025 schedule keeps (fees.yaml), after VAT on brokerage ended."""
        assert DEFAULT_FEE_DATE == dt.date(2022, 8, 12)

    def test_default_reproduces_the_present_day_schedule(self):
        """The fixed date prices exactly as today's date does."""
        default = FeeEngine().equity_trade_cost(100_000, "buy").total
        today = FeeEngine(on=dt.date.today()).equity_trade_cost(
            100_000, "buy"
        ).total
        assert default == pytest.approx(today)

    def test_two_default_engines_agree(self):
        a = FeeEngine().equity_trade_cost(250_000, "sell").total
        b = FeeEngine().equity_trade_cost(250_000, "sell").total
        assert a == b

    def test_explicit_date_still_selects_its_era(self):
        """The point of the parameter: a pre-demat study must price as such."""
        old = FeeEngine(on=dt.date(1998, 1, 15))
        assert old._physical_settlement is True
        assert FeeEngine()._physical_settlement is False

    def test_none_is_the_only_fallback_trigger(self):
        """``or`` would have swallowed a falsy-but-valid date; ``is None`` does not."""
        explicit = dt.date(2016, 3, 11)
        assert FeeEngine(on=explicit).on == explicit


class TestMarketImpactDefaultDate:
    def _model(self):
        from frontier_market.frictions.market_impact import (
            EnhancedMarketImpactModel,
        )

        return EnhancedMarketImpactModel()

    def test_transaction_cost_is_stable_across_calls(self):
        a = self._model().calculate_transaction_cost("MZIM", 500_000, "buy")
        b = self._model().calculate_transaction_cost("MZIM", 500_000, "buy")
        assert a == pytest.approx(b)

    def test_default_matches_the_fixed_fee_date(self):
        model = self._model()
        default = model.calculate_transaction_cost("MZIM", 500_000, "buy")
        pinned = self._model().calculate_transaction_cost(
            "MZIM", 500_000, "buy", trade_date=DEFAULT_FEE_DATE
        )
        assert default == pytest.approx(pinned)

    def test_explicit_era_still_changes_the_cost(self):
        model = self._model()
        modern = model.calculate_transaction_cost(
            "MZIM", 500_000, "sell", trade_date=dt.date(2024, 1, 2)
        )
        old = model.calculate_transaction_cost(
            "MZIM", 500_000, "sell", trade_date=dt.date(1998, 1, 15)
        )
        assert modern != pytest.approx(old)
