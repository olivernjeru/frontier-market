"""Tests for the synthetic corporate-actions scheduler + applier."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from frontier_market.core.corporate_actions import (
    BonusIssue,
    CashDividend,
    CorporateAction,
    CorporateActionType,
    RightsIssue,
    StockSplit,
)
from frontier_market.synthetic.corporate_actions import (
    CorporateActionsConfig,
    apply_to_daily_prices,
    generate_corporate_actions,
)
from frontier_market.synthetic.prices import OHLCVBar
from frontier_market.synthetic.securities import generate_securities
from frontier_market.synthetic.world import SyntheticMarket


@pytest.fixture
def universe():
    return generate_securities(20, seed=42)


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_same_seed_same_calendar(self, universe):
        a = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=7)
        b = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=7)
        # Compare by (ticker, ex_date, action_type)
        assert [(x.ticker, x.ex_date, x.action_type) for x in a] == \
               [(x.ticker, x.ex_date, x.action_type) for x in b]

    def test_different_seed_different_calendar(self, universe):
        a = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=1)
        b = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=2)
        # Different seeds → different (split / bonus / rights) outcomes,
        # though the annual-dividend calendar may overlap.
        differ = (
            [(x.ticker, x.ex_date, x.action_type) for x in a]
            != [(x.ticker, x.ex_date, x.action_type) for x in b]
        )
        assert differ


# ---------------------------------------------------------------------------
# Schedule structure
# ---------------------------------------------------------------------------


class TestSchedule:
    def test_actions_sorted_by_ex_date(self, universe):
        actions = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=1)
        for a, b in zip(actions, actions[1:]):
            assert a.ex_date <= b.ex_date

    def test_every_security_gets_at_least_one_dividend(self, universe):
        actions = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=1)
        dividend_tickers = {
            a.ticker for a in actions if a.action_type == CorporateActionType.CASH_DIVIDEND
        }
        assert dividend_tickers == {s.ticker for s in universe}

    def test_ex_dates_within_horizon(self, universe):
        start = date(2024, 1, 2)
        n_days = 252
        actions = generate_corporate_actions(universe, start, n_days, seed=1)
        # Allow events within roughly the horizon; the scheduler uses an
        # extended end_date so subsequent year(s) may appear too.
        for a in actions:
            assert a.ex_date >= start

    def test_split_probability_is_low(self, universe):
        """With p=0.02/year × 20 securities × 1 year ≈ 0.4 expected splits."""
        # Aggregate across many seeds to get a stable estimate
        total = 0
        runs = 50
        for s in range(runs):
            actions = generate_corporate_actions(
                universe, date(2024, 1, 2), 252, seed=s,
            )
            total += sum(1 for a in actions if a.action_type == CorporateActionType.STOCK_SPLIT)
        per_run = total / runs
        # Expectation = 0.02 × 20 × 1 = 0.4. Allow generous bounds.
        assert 0 <= per_run <= 2.0

    def test_action_type_correctly_set_on_each(self, universe):
        actions = generate_corporate_actions(universe, date(2024, 1, 2), 252, seed=1)
        for a in actions:
            if isinstance(a, CashDividend):
                assert a.action_type == CorporateActionType.CASH_DIVIDEND
            elif isinstance(a, StockSplit):
                assert a.action_type == CorporateActionType.STOCK_SPLIT
            elif isinstance(a, BonusIssue):
                assert a.action_type == CorporateActionType.BONUS_ISSUE
            elif isinstance(a, RightsIssue):
                assert a.action_type == CorporateActionType.RIGHTS_ISSUE


# ---------------------------------------------------------------------------
# Per-security yield biasing
# ---------------------------------------------------------------------------


class TestYieldBiasing:
    def test_zero_yield_alpha_rejected(self):
        with pytest.raises(ValueError, match="Beta"):
            CorporateActionsConfig(dividend_yield_alpha=0)

    def test_negative_split_prob_rejected(self):
        with pytest.raises(ValueError, match="probability"):
            CorporateActionsConfig(split_prob_per_year=-0.1)

    def test_split_ratio_below_2_rejected(self):
        with pytest.raises(ValueError, match="split_ratio_new"):
            CorporateActionsConfig(split_ratio_new=1)

    def test_rights_discount_geq_one_rejected(self):
        with pytest.raises(ValueError, match="rights_discount"):
            CorporateActionsConfig(rights_discount=1.0)


# ---------------------------------------------------------------------------
# apply_to_daily_prices
# ---------------------------------------------------------------------------


def _make_bars(ticker: str, n: int, price: float = 100.0) -> list[OHLCVBar]:
    return [
        OHLCVBar(
            ticker=ticker,
            date=date(2024, 1, 1) + __import__("datetime").timedelta(days=i),
            open=price, high=price, low=price, close=price, volume=1_000.0,
        )
        for i in range(n)
    ]


class TestApplyToDailyPrices:
    def test_no_actions_returns_copy(self):
        prices = {"MZIM": _make_bars("MZIM", 5)}
        out = apply_to_daily_prices(prices, [])
        # Defensive copy: same content, different lists
        assert out["MZIM"] == prices["MZIM"]
        assert out["MZIM"] is not prices["MZIM"]

    def test_dividend_reduces_close_on_ex_date(self):
        # 5-day series at price 100; dividend $5 on day 2 → adjustment factor = 95/100
        prices = {"MZIM": _make_bars("MZIM", 5)}
        ex = prices["MZIM"][2].date
        actions = [
            CashDividend(
                ticker="MZIM", action_type=None, ex_date=ex,
                dividend_per_share=5.0,
            ),
        ]
        out = apply_to_daily_prices(prices, actions)
        # Day 0, 1 unchanged
        assert out["MZIM"][0].close == 100.0
        assert out["MZIM"][1].close == 100.0
        # Day 2 onward scaled by 95/100 = 0.95
        assert out["MZIM"][2].close == pytest.approx(95.0)
        assert out["MZIM"][3].close == pytest.approx(95.0)

    def test_split_2_for_1_halves_subsequent_prices(self):
        prices = {"MZIM": _make_bars("MZIM", 5)}
        ex = prices["MZIM"][2].date
        actions = [
            StockSplit(
                ticker="MZIM", action_type=None, ex_date=ex,
                ratio_new=2, ratio_old=1,
            ),
        ]
        out = apply_to_daily_prices(prices, actions)
        assert out["MZIM"][1].close == 100.0
        assert out["MZIM"][2].close == pytest.approx(50.0)
        assert out["MZIM"][3].close == pytest.approx(50.0)

    def test_volume_unchanged(self):
        prices = {"MZIM": _make_bars("MZIM", 5)}
        ex = prices["MZIM"][2].date
        actions = [
            CashDividend(
                ticker="MZIM", action_type=None, ex_date=ex,
                dividend_per_share=5.0,
            ),
        ]
        out = apply_to_daily_prices(prices, actions)
        for b in out["MZIM"]:
            assert b.volume == 1_000.0

    def test_high_low_envelope_preserved(self):
        bars = [
            OHLCVBar(
                ticker="MZIM", date=date(2024, 1, 1),
                open=100, high=110, low=90, close=105, volume=1000,
            ),
            OHLCVBar(
                ticker="MZIM", date=date(2024, 1, 2),
                open=105, high=115, low=95, close=110, volume=1000,
            ),
        ]
        prices = {"MZIM": bars}
        actions = [
            CashDividend(
                ticker="MZIM", action_type=None, ex_date=date(2024, 1, 2),
                dividend_per_share=5.0,
            ),
        ]
        out = apply_to_daily_prices(prices, actions)
        b = out["MZIM"][1]
        assert b.low <= b.open <= b.high
        assert b.low <= b.close <= b.high

    def test_unknown_ticker_skipped(self):
        prices = {"MZIM": _make_bars("MZIM", 5)}
        actions = [
            CashDividend(
                ticker="UNKNOWN", action_type=None,
                ex_date=date(2024, 1, 3), dividend_per_share=5.0,
            ),
        ]
        # No KeyError; MZIM untouched
        out = apply_to_daily_prices(prices, actions)
        assert out["MZIM"][2].close == 100.0


# ---------------------------------------------------------------------------
# Integration with SyntheticMarket.generate
# ---------------------------------------------------------------------------


class TestWorldIntegration:
    def test_world_has_corporate_actions_by_default(self):
        world = SyntheticMarket.generate(
            seed=1, n_securities=25, n_days=400, daily_only=True,
        )
        # 1-year-plus horizon should produce at least one annual dividend per security
        assert len(world.corporate_actions) >= 25

    def test_world_can_disable_corporate_actions(self):
        world = SyntheticMarket.generate(
            seed=1, n_securities=25, n_days=400, daily_only=True,
            corporate_actions=False,
        )
        assert world.corporate_actions == []

    def test_actions_reflected_in_price_tape(self):
        """A multi-day horizon must show ex-date adjustments in the
        daily prices for at least one security."""
        on = SyntheticMarket.generate(
            seed=3, n_securities=25, n_days=400, daily_only=True,
        )
        off = SyntheticMarket.generate(
            seed=3, n_securities=25, n_days=400, daily_only=True,
            corporate_actions=False,
        )
        # Aggregate close-of-horizon delta across tickers — at least
        # one ticker must differ thanks to the dividend adjustment
        differ = any(
            abs(on.prices[t][-1].close - off.prices[t][-1].close) > 1e-6
            for t in on.prices
        )
        assert differ


class TestF4DividendClimate:
    def _n_div(self, actions):
        return sum(isinstance(a, CashDividend) for a in actions)

    def test_no_climate_is_bit_identical(self, universe):
        base = generate_corporate_actions(universe, date(2024, 1, 2), 252 * 3, seed=42)
        none = generate_corporate_actions(universe, date(2024, 1, 2), 252 * 3,
                                          seed=42, dividend_climate=None)
        assert base == none

    def test_deep_stress_suspends_dividends(self, universe):
        climate = {y: -0.9 for y in range(2022, 2032)}
        acts = generate_corporate_actions(universe, date(2024, 1, 2), 252 * 3,
                                          seed=42, dividend_climate=climate)
        assert self._n_div(acts) == 0

    def test_boom_adds_special_dividends(self, universe):
        base = generate_corporate_actions(universe, date(2024, 1, 2), 252 * 3, seed=42)
        boom = generate_corporate_actions(universe, date(2024, 1, 2), 252 * 3, seed=42,
                                          dividend_climate={y: 0.9 for y in range(2022, 2032)})
        assert self._n_div(boom) > self._n_div(base)

    def test_climate_validation(self):
        with pytest.raises(ValueError):
            CorporateActionsConfig(stress_suspension_threshold=-1.5)
        with pytest.raises(ValueError):
            CorporateActionsConfig(dividend_climate_sensitivity=-0.1)

    def test_world_macro_couple_reproduces_dividends(self):
        kw = dict(seed=4, n_securities=25, n_days=60, daily_only=True,
                  simulate_macro=True, macro_couple=True)
        a = SyntheticMarket.generate(**kw).corporate_actions
        b = SyntheticMarket.generate(**kw).corporate_actions
        assert [(x.ticker, x.ex_date, getattr(x, "dividend_per_share", 0)) for x in a] \
            == [(x.ticker, x.ex_date, getattr(x, "dividend_per_share", 0)) for x in b]


# ---------------------------------------------------------------------------
# Dividend timing: each company's own ex-date and payment date
# ---------------------------------------------------------------------------

class TestDividendTiming:
    def test_ex_and_payment_dates_fall_in_their_windows(self, universe):
        cfg = CorporateActionsConfig()
        acts = generate_corporate_actions(universe, date(2024, 1, 2), 500, seed=7, config=cfg)
        divs = [a for a in acts if isinstance(a, CashDividend) and not a.special]
        assert divs
        lo, hi = cfg.ex_date_delay_days
        plo, phi = cfg.payment_delay_days
        for a in divs:
            fye = date(a.ex_date.year - 1, 12, 31)
            assert lo <= (a.ex_date - fye).days <= hi
            assert plo <= (a.payment_date - a.ex_date).days <= phi
        # Companies spread over the season instead of sharing one date.
        assert len({a.ex_date for a in divs}) > len(divs) // 2

    def test_the_fiscal_year_before_the_start_pays_inside_the_run(self, universe):
        acts = generate_corporate_actions(universe, date(2024, 1, 2), 250, seed=7)
        assert any(isinstance(a, CashDividend) and a.ex_date.year == 2024 for a in acts)

    def test_bonus_and_rights_follow_the_company_dates(self, universe):
        cfg = CorporateActionsConfig(bonus_prob_per_year=1.0, rights_prob_per_year=1.0)
        acts = generate_corporate_actions(universe, date(2024, 1, 2), 250, seed=7, config=cfg)
        ex = {(a.ticker, a.ex_date.year): a.ex_date for a in acts
              if isinstance(a, CashDividend) and not a.special}
        for a in acts:
            if isinstance(a, (BonusIssue, RightsIssue)):
                offset = 60 if isinstance(a, BonusIssue) else 90
                base = a.ex_date - timedelta(days=offset)
                assert ex.get((a.ticker, base.year)) == base

    def test_delay_windows_are_validated(self):
        with pytest.raises(ValueError):
            CorporateActionsConfig(payment_delay_days=(35, 28))
