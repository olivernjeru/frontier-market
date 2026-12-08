"""
Tests for the EraProfile registry and the 10-era timeline model.

Covers: era-boundary date resolution, matching modes, settlement cycles
(era-representative + date-precise), AML no-regime pre-2002, pre-2002
fees on the exchange's commission scales (with stamp duty to June 1990), and
era friction multipliers.
"""

from __future__ import annotations

import datetime as dt

import pytest

from frontier_market.core.regulatory import (
    Timeline,
    get_timeline,
    get_era_profile,
    settlement_cycle_for_date,
    foreign_investors_allowed_on,
    MatchingMode,
    ERA_PROFILES,
)
from frontier_market.frictions.fees import FeeEngine


@pytest.mark.unit
class TestEraBoundaries:
    """Each boundary date resolves to the expected era."""

    @pytest.mark.parametrize(
        "date_str,expected",
        [
            ("1940-06-01", Timeline.PRE_1954),
            ("1953-12-31", Timeline.PRE_1954),
            ("1954-01-01", Timeline.ERA_1954_1974),
            ("1974-12-31", Timeline.ERA_1954_1974),
            ("1975-01-01", Timeline.ERA_1975_1989),  # regional-market break-up
            ("1989-12-14", Timeline.ERA_1975_1989),
            ("1989-12-15", Timeline.ERA_1989_2001),  # statutory regulator
            ("2001-12-31", Timeline.ERA_1989_2001),
            ("2002-01-01", Timeline.ERA_2002_2006),
            ("2006-09-10", Timeline.ERA_2002_2006),
            ("2006-09-11", Timeline.ERA_2006_2013),  # automated trading
            ("2013-12-31", Timeline.ERA_2006_2013),
            ("2014-01-01", Timeline.ERA_2014_2021),
            ("2021-10-06", Timeline.ERA_2014_2021),
            ("2021-10-07", Timeline.ERA_2021_2022),  # buyback guidelines
            ("2022-12-31", Timeline.ERA_2021_2022),
            ("2023-01-01", Timeline.ERA_2023_2025),
            ("2025-08-07", Timeline.ERA_2023_2025),
            ("2025-08-08", Timeline.POST_JULY_2025),  # one-share lots applied
            ("2030-01-01", Timeline.POST_JULY_2025),
        ],
    )
    def test_resolution(self, date_str, expected):
        assert get_timeline(date_str) == expected

    def test_ten_eras(self):
        assert len(list(Timeline)) == 10
        assert len(ERA_PROFILES) == 10

    def test_profile_ids_match_enum(self):
        ids = {p.era_id for p in ERA_PROFILES}
        assert ids == {t.value for t in Timeline}


@pytest.mark.unit
class TestMatchingModes:
    def test_otc_pre_1954(self):
        assert Timeline.PRE_1954.matching_mode == MatchingMode.OTC_DEALER

    def test_call_over_outcry_decades(self):
        for era in (
            Timeline.ERA_1954_1974,
            Timeline.ERA_1975_1989,
            Timeline.ERA_1989_2001,
            Timeline.ERA_2002_2006,
        ):
            assert era.matching_mode == MatchingMode.CALL_OVER

    def test_continuous_from_ats(self):
        for era in (
            Timeline.ERA_2006_2013,
            Timeline.ERA_2014_2021,
            Timeline.POST_JULY_2025,
        ):
            assert era.matching_mode == MatchingMode.CONTINUOUS_LOB


@pytest.mark.unit
class TestSettlementCycles:
    @pytest.mark.parametrize(
        "date_str,expected",
        [
            ("1940-01-01", 14),
            ("1953-12-31", 14),
            ("1954-01-01", 7),
            ("2000-07-31", 7),
            ("2000-08-01", 5),   # delivery against payment
            ("2004-11-09", 5),
            ("2004-11-10", 4),   # the depository commissioned
            ("2008-06-15", 4),
            ("2011-07-03", 4),
            ("2011-07-04", 3),   # T+4 -> T+3
            ("2025-08-08", 3),
        ],
    )
    def test_date_precise(self, date_str, expected):
        assert settlement_cycle_for_date(date_str) == expected

    def test_one_schedule_for_both_paths(self):
        # The run loop and the order book read one dated schedule: the order
        # book's cycle on a date equals the loop's.
        from frontier_market.core.simulator import Simulator
        for on in ("1965-06-03", "2003-06-02", "2008-06-16", "2012-06-04"):
            assert (
                Simulator.for_date(on).settlement_engine.settlement_days
                == settlement_cycle_for_date(on)
            )


@pytest.mark.unit
class TestPreStatutoryFees:
    def test_exchange_scale_with_stamp_duty_before_1990(self):
        fe = FeeEngine(on=dt.date(1960, 1, 1))
        b = fe.equity_trade_cost(1_000_000, "buy")
        assert b.info["tier"] == "exchange_scale"
        # Without a share count the scale's rate above 20 FMU a share applies.
        assert b["brokerage"] == pytest.approx(20_000.0)  # 2.0%
        assert b["stamp_duty"] == pytest.approx(10_000.0)  # 1.0% before December 1967
        # No statutory levies before the compensation levies of July 1995.
        assert "cmr_investor_fee" not in b and "fme_fee" not in b
        later = FeeEngine(on=dt.date(1980, 1, 1)).equity_trade_cost(1_000_000, "buy")
        assert later["stamp_duty"] == pytest.approx(5_000.0)  # 0.5%
        assert later["brokerage"] == pytest.approx(15_000.0)  # the 1966 scale, 1.5%

    def test_stamp_duty_ends_on_7_june_1990(self):
        before = FeeEngine(on=dt.date(1990, 6, 6)).equity_trade_cost(1_000_000, "buy")
        after = FeeEngine(on=dt.date(1990, 6, 7)).equity_trade_cost(1_000_000, "buy")
        assert before["stamp_duty"] == pytest.approx(10_000.0)  # 1% from 14 June 1985
        assert after.info["tier"] == "exchange_scale"
        assert "stamp_duty" not in after

    def test_no_levy_on_sales(self):
        # Transfer duty falls on the buyer; every other charge on both sides.
        for on in (dt.date(1990, 1, 1), dt.date(2016, 1, 1), dt.date(2024, 6, 1)):
            fe = FeeEngine(on=on)
            buy = fe.equity_trade_cost(1_000_000, "buy")
            sell = fe.equity_trade_cost(1_000_000, "sell")
            assert sell.total == pytest.approx(buy.total - buy.get("stamp_duty", 0.0))
            assert "government_transaction_levy" not in sell and "stamp_duty" not in sell

    def test_physical_settlement_cost_pre_dematerialization(self):
        # Dates before dematerialization carry a certificate-handling cost.
        b = FeeEngine(on=dt.date(1990, 1, 1)).equity_trade_cost(1_000_000, "buy")
        assert b["physical_settlement_cost"] == pytest.approx(1000.0)  # 0.10%
        b2 = FeeEngine(on=dt.date(2004, 11, 9)).equity_trade_cost(1_000_000, "buy")
        assert b2["physical_settlement_cost"] == pytest.approx(1000.0)
        # The depository dematerializes settlement from 10 November 2004.
        d = FeeEngine(on=dt.date(2004, 11, 10)).equity_trade_cost(1_000_000, "buy")
        assert "physical_settlement_cost" not in d
        m = FeeEngine(on=dt.date(2024, 1, 1)).equity_trade_cost(1_000_000, "buy")
        assert "physical_settlement_cost" not in m


@pytest.mark.unit
class TestOrderBookEraSettlement:
    """The order-book Simulator's settlement cycle is era-derived (matches the loop)."""

    def test_simulator_settlement_cycle_follows_era(self):
        from frontier_market.core.simulator import Simulator
        assert Simulator.for_date("1940-06-03").settlement_engine.settlement_days == 14
        assert Simulator.for_date("1965-06-03").settlement_engine.settlement_days == 7
        assert Simulator.for_date("2001-06-04").settlement_engine.settlement_days == 5
        assert Simulator.for_date("2008-06-16").settlement_engine.settlement_days == 4
        assert Simulator.for_date("2024-06-03").settlement_engine.settlement_days == 3


@pytest.mark.unit
class TestEraFrictions:
    def test_friction_worsens_going_back(self):
        assert Timeline.PRE_1954.spread_multiplier > Timeline.ERA_1989_2001.spread_multiplier
        assert Timeline.ERA_1989_2001.spread_multiplier > Timeline.POST_JULY_2025.spread_multiplier
        assert Timeline.PRE_1954.no_trade_probability > 0.0
        assert Timeline.POST_JULY_2025.no_trade_probability == 0.0

    def test_foreign_access_gating(self):
        assert foreign_investors_allowed_on("1980-01-01") is False
        assert foreign_investors_allowed_on("1994-12-31") is False
        assert foreign_investors_allowed_on("1995-01-01") is True
        assert foreign_investors_allowed_on("2003-01-01") is True

    def test_regional_listings_only_1954_1974(self):
        assert get_era_profile("1965-01-01").regional_listings is True
        assert get_era_profile("1980-01-01").regional_listings is False
