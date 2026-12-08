"""
Tests for Corporate Actions (dividends, splits, bonus, rights, buybacks).

Validates:
- CashDividend: adjusted reference price, negative rejected
- StockSplit: split/price factors, order adjustments
- BonusIssue: bonus factor, price dilution
- RightsIssue: ex-rights adjusted price, nil-paid period
- BuybackProgram: pricing, volume limits, blackout, validation
"""

from __future__ import annotations

import pytest
from datetime import date, timedelta

from frontier_market.core.corporate_actions.base import CorporateAction, CorporateActionType
from frontier_market.core.corporate_actions.dividends import CashDividend
from frontier_market.core.corporate_actions.splits import StockSplit, BonusIssue
from frontier_market.core.corporate_actions.rights import RightsIssue
from frontier_market.core.corporate_actions.buybacks import BuybackProgram


class TestCashDividend:
    def test_adjusted_price(self):
        d = CashDividend(ticker="KIBE", action_type=CorporateActionType.CASH_DIVIDEND, ex_date=date(2025, 5, 1), dividend_per_share=2.0)
        assert d.adjusted_reference_price(50.0) == 48.0

    def test_adjusted_price_floor_zero(self):
        d = CashDividend(ticker="KIBE", action_type=CorporateActionType.CASH_DIVIDEND, ex_date=date(2025, 5, 1), dividend_per_share=100.0)
        assert d.adjusted_reference_price(50.0) == 0.0

    def test_action_type(self):
        d = CashDividend(ticker="KIBE", action_type=CorporateActionType.CASH_DIVIDEND, ex_date=date(2025, 5, 1), dividend_per_share=2.0)
        assert d.action_type == CorporateActionType.CASH_DIVIDEND

    def test_negative_dividend_rejected(self):
        with pytest.raises(ValueError):
            CashDividend(ticker="KIBE", action_type=CorporateActionType.CASH_DIVIDEND, ex_date=date(2025, 5, 1), dividend_per_share=-1.0)


class TestStockSplit:
    def test_split_factor_2_1(self):
        s = StockSplit(ticker="ABC", action_type=CorporateActionType.STOCK_SPLIT, ex_date=date(2025, 5, 1), ratio_new=2, ratio_old=1)
        assert s.split_factor == 2.0

    def test_price_factor_2_1(self):
        s = StockSplit(ticker="ABC", action_type=CorporateActionType.STOCK_SPLIT, ex_date=date(2025, 5, 1), ratio_new=2, ratio_old=1)
        assert s.price_factor == 0.5

    def test_adjusted_reference_price(self):
        s = StockSplit(ticker="ABC", action_type=CorporateActionType.STOCK_SPLIT, ex_date=date(2025, 5, 1), ratio_new=2, ratio_old=1)
        assert s.adjusted_reference_price(100.0) == 50.0

    def test_invalid_ratio_rejected(self):
        with pytest.raises(ValueError):
            StockSplit(ticker="ABC", action_type=CorporateActionType.STOCK_SPLIT, ex_date=date(2025, 5, 1), ratio_new=0, ratio_old=1)

    def test_action_type(self):
        s = StockSplit(ticker="ABC", action_type=CorporateActionType.STOCK_SPLIT, ex_date=date(2025, 5, 1))
        assert s.action_type == CorporateActionType.STOCK_SPLIT


class TestBonusIssue:
    def test_bonus_factor_1_5(self):
        b = BonusIssue(ticker="KIBE", action_type=CorporateActionType.BONUS_ISSUE, ex_date=date(2025, 5, 1), bonus_shares=1, per_existing=5)
        assert abs(b.bonus_factor - 1.2) < 1e-9

    def test_price_dilution_factor(self):
        b = BonusIssue(ticker="KIBE", action_type=CorporateActionType.BONUS_ISSUE, ex_date=date(2025, 5, 1), bonus_shares=1, per_existing=5)
        expected = 1.0 / 1.2
        assert abs(b.price_dilution_factor - expected) < 1e-9

    def test_adjusted_reference_price(self):
        b = BonusIssue(ticker="KIBE", action_type=CorporateActionType.BONUS_ISSUE, ex_date=date(2025, 5, 1), bonus_shares=1, per_existing=5)
        result = b.adjusted_reference_price(120.0)
        assert abs(result - 100.0) < 0.01

    def test_invalid_ratio_rejected(self):
        with pytest.raises(ValueError):
            BonusIssue(ticker="KIBE", action_type=CorporateActionType.BONUS_ISSUE, ex_date=date(2025, 5, 1), bonus_shares=0, per_existing=5)

    def test_action_type(self):
        b = BonusIssue(ticker="KIBE", action_type=CorporateActionType.BONUS_ISSUE, ex_date=date(2025, 5, 1))
        assert b.action_type == CorporateActionType.BONUS_ISSUE


class TestRightsIssue:
    @pytest.fixture
    def rights(self):
        return RightsIssue(
            ticker="KIBE",
            action_type=CorporateActionType.RIGHTS_ISSUE,
            ex_date=date(2025, 5, 1),
            rights_price=50.0,
            ratio_new=1,
            ratio_existing=4,
            nil_paid_start=date(2025, 5, 1),
            nil_paid_end=date(2025, 5, 15),
        )

    def test_rights_ratio(self, rights):
        assert rights.rights_ratio == 4.0

    def test_subscription_factor(self, rights):
        assert abs(rights.subscription_factor - 1.25) < 1e-9

    def test_adjusted_reference_price(self, rights):
        # TERP = (4 x 100 + 1 x 50) / 5 = 90
        assert abs(rights.adjusted_reference_price(100.0) - 90.0) < 1e-9

    def test_terp_matches_the_index_rules_form(self, rights):
        # Price of parent - (value of the right to one new share / rights
        # needed per new share) = 100 - (90 - 50) / 4 = 90.
        terp = rights.adjusted_reference_price(100.0)
        assert 100.0 - (terp - rights.rights_price) / rights.rights_ratio == pytest.approx(terp)

    def test_theoretical_nil_paid_value(self, rights):
        # TNPV = 100 - 90 = 10 = 1 x (100 - 50) / 5
        assert abs(rights.theoretical_nil_paid_value(100.0) - 10.0) < 1e-9

    def test_out_of_the_money_rights_leave_the_price(self, rights):
        assert rights.adjusted_reference_price(40.0) == 40.0
        assert rights.theoretical_nil_paid_value(40.0) == 0.0

    def test_nil_paid_period_within(self, rights):
        assert rights.is_in_nil_paid_period(date(2025, 5, 10))

    def test_nil_paid_period_outside(self, rights):
        assert not rights.is_in_nil_paid_period(date(2025, 4, 30))

    def test_negative_rights_price_rejected(self):
        with pytest.raises(ValueError):
            RightsIssue(ticker="KIBE", action_type=CorporateActionType.RIGHTS_ISSUE, ex_date=date(2025, 5, 1), rights_price=-1.0)

    def test_action_type(self, rights):
        assert rights.action_type == CorporateActionType.RIGHTS_ISSUE


class TestBuybackProgram:
    @pytest.fixture
    def program(self):
        return BuybackProgram(
            ticker="KIBE",
            commencement_date=date(2025, 1, 1),
            shares_class_total=1_000_000_000,
            nominal_value=5.0,
            avg_daily_volume_4w=100_000,
        )

    def test_expiry_date_18_months(self, program):
        assert program.expiry_date == date(2025, 1, 1) + timedelta(days=548)

    def test_annual_limit_10pct(self, program):
        assert program.annual_limit == 100_000_000

    def test_treasury_limit_10pct(self, program):
        assert program.treasury_limit == 100_000_000

    def test_daily_volume_limit_25pct(self, program):
        assert program.daily_volume_limit == 25_000

    def test_max_buyback_price(self, program):
        assert abs(program.max_buyback_price(100.0) - 110.0) < 1e-9

    def test_min_buyback_price(self, program):
        # Regulation 60(b): the higher of the nominal value (5.0) and the
        # market price; without a resolution price, the price at the purchase.
        assert program.min_buyback_price(10.0) == 10.0
        assert program.min_buyback_price(4.0) == 5.0

    def test_min_buyback_price_is_fixed_on_the_resolution_date(self, program):
        # Set from the board resolution's date: a later market price does not
        # move it.
        program.resolution_price = 9.0
        assert program.min_buyback_price(7.0) == 9.0
        assert program.min_buyback_price(12.0) == 9.0

    def test_blackout_period(self, program):
        stmt_date = date(2025, 3, 31)
        program.add_blackout(stmt_date)
        assert program.is_in_blackout(date(2025, 3, 20))
        assert not program.is_in_blackout(date(2025, 3, 16))

    def test_program_active(self, program):
        assert program.is_program_active(date(2025, 6, 1))
        assert not program.is_program_active(date(2027, 1, 1))

    def test_validate_valid_order(self, program):
        ok, reason = program.validate_order(
            current_date=date(2025, 6, 1),
            price=100.0,
            quantity=10_000,
            vwap_30d=95.0,
            current_market_price=100.0,
        )
        assert ok
        assert reason == ""

    def test_validate_rejects_pre_open(self, program):
        ok, reason = program.validate_order(
            current_date=date(2025, 6, 1),
            price=100.0,
            quantity=10_000,
            vwap_30d=95.0,
            current_market_price=100.0,
            is_pre_open=True,
        )
        assert not ok
        assert "pre-open" in reason.lower()

    def test_validate_rejects_exceeded_daily_volume(self, program):
        ok, reason = program.validate_order(
            current_date=date(2025, 6, 1),
            price=100.0,
            quantity=50_000,  # > 25,000 daily limit
            vwap_30d=95.0,
            current_market_price=100.0,
        )
        assert not ok

    def test_record_buyback(self, program):
        program.record_buyback(10_000)
        assert program.shares_bought_this_fy == 10_000
        assert program.treasury_shares == 10_000
        assert program.remaining_annual_capacity == 100_000_000 - 10_000
