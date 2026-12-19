"""The dated fee schedule and the era rosters resolve to the values in the configuration.

``FeeEngine`` picks the fee rule in force on its date from the effective-dated
entries of ``config/market_data/fees.yaml``. These tests pin the statutory fees
on a 100,000 FMU trade in each statutory period (with a date after the 2022
amendment, which leaves the equity levies unchanged), the boundaries of the
periods, the day-trading rebate, and that the participant registry admits
exactly the archetypes each era's profile allows. A failure means the resolver
or the schedule moved.
"""

from __future__ import annotations

import datetime as dt

import pytest

from frontier_market.core.regulatory import Timeline, foreign_investors_allowed_on
from frontier_market.frictions.fees import FeeEngine, fee_schedule_dates
from frontier_market.participants.registry import ParticipantRegistry

_VALUE = 100_000


def _fees(on: dt.date, **kwargs):
    return FeeEngine(on=on, **kwargs).equity_trade_cost(_VALUE)


@pytest.mark.unit
def test_an_equity_trade_costs_something():
    assert FeeEngine(on=dt.date(2025, 9, 14)).equity_trade_cost(_VALUE).total > 0


@pytest.mark.unit
@pytest.mark.parametrize("on, expected", [
    # 1997-07-01 to 2002-07-18: the regulator's fee (stylized rate) and the
    # two compensation levies; no exchange transaction fee yet
    (dt.date(1998, 3, 2), {"cmr_investor_fee": 140.0, "fme_fee": 0.0,
                           "fme_compensation_fund_fee": 10.0,
                           "icf_broker_contribution": 10.0}),
    # 2002-07-19 to 2004-10-28: the fund fees come out of the commission
    (dt.date(2003, 3, 3), {"cmr_investor_fee": 140.0, "fme_fee": 140.0,
                           "fme_compensation_fund_fee": 0.0,
                           "icf_broker_contribution": 0.0, "cdr_fee": 0.0}),
    # 2004-10-29 to 2012-08-16
    (dt.date(2010, 3, 1), {"cmr_investor_fee": 120.0, "icf_broker_contribution": 10.0,
                           "fme_fee": 120.0, "fme_compensation_fund_fee": 10.0,
                           "cdr_fee": 60.0, "cdr_guarantee_fund_fee": 0.0}),
    # 2012-08-17 to 2016-02-25
    (dt.date(2015, 1, 1), {"cmr_investor_fee": 120.0, "icf_broker_contribution": 10.0,
                           "fme_fee": 120.0, "cdr_fee": 60.0,
                           "cdr_guarantee_fund_fee": 10.0,
                           "fme_compensation_fund_fee": 0.0}),
    # from 2016-02-26
    (dt.date(2020, 1, 1), {"cdr_fee": 80.0}),
    # after the 2022 amendment: the equity levies are unchanged
    (dt.date(2023, 1, 1), {"cmr_investor_fee": 120.0, "cdr_fee": 80.0}),
])
def test_statutory_fees_follow_the_schedule_in_force(on, expected):
    fees = _fees(on)
    for name, amount in expected.items():
        assert round(fees.get(name, 0.0), 2) == amount, (name, on)


@pytest.mark.unit
def test_day_trading_pays_the_rebated_exchange_fee():
    # 0.12% exchange fee less the 5% day-trading rebate: 0.114% of 100,000.
    assert round(_fees(dt.date(2023, 1, 1), is_day_trading=True).get("fme_fee", 0.0), 2) == 114.0


@pytest.mark.unit
def test_day_trading_starts_on_22_november_2021():
    """The exchange launched day trading on 22 November 2021 (sources document,
    section 5.4): a flagged trade the day before has no rule, and on that day it
    pays the rebated exchange fee."""
    with pytest.raises(ValueError, match="No effective fee rule"):
        _fees(dt.date(2021, 11, 21), is_day_trading=True)
    assert round(_fees(dt.date(2021, 11, 22), is_day_trading=True).get("fme_fee", 0.0), 2) == 114.0


@pytest.mark.unit
def test_day_trading_without_standard_brokerage_rates_raises():
    """A day-trading rule that does not point at the standard brokerage rates
    has no defensible brokerage rate, so the engine raises rather than guess one."""
    engine = FeeEngine(on=dt.date(2023, 1, 1), is_day_trading=True)
    with pytest.raises(ValueError, match="could not be resolved"):
        engine._equity_itemized_day_trading(_VALUE, {"rebated_statutory_fees": {}})


@pytest.mark.unit
@pytest.mark.parametrize("era", list(Timeline))
def test_era_rosters_follow_the_era_profile(era):
    eligible = set(ParticipantRegistry().eligible_archetypes(era))
    profile = era.profile
    first_day = profile.start or profile.end
    assert ("foreign_investor" in eligible) == foreign_investors_allowed_on(first_day)
    assert ("market_maker" in eligible) == profile.has_formal_market_makers
    assert {"retail", "hnwi", "institutional"} <= eligible


# ------------------------------------------------- era scales and dated duties


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, quantity, value, expected",
    [
        (dt.date(1960, 1, 1), 1_000, 10_000, 350.0),  # 1954 scale: 35 a share below 15
        (dt.date(1960, 1, 1), 1_000, 25_000, 500.0),  # 2 % at 20 FMU and above
        (dt.date(1960, 1, 1), 30, 300, 40.0),  # minimum 40 on 200-600
        (dt.date(1960, 1, 1), 10, 100, 3.5),  # no minimum below 200
        (dt.date(1970, 1, 1), 1_000, 10_000, 250.0),  # 1966 scale
        (dt.date(1970, 1, 1), 100, 1_000, 40.0),  # 1966 minimum above 600
        (dt.date(1990, 1, 1), 1_000, 10_000, 450.0),  # 1989 scale
        (dt.date(1990, 1, 1), 10, 100, 100.0),  # 1989 minimum 100
    ],
)
def test_the_exchange_scales_charge_by_share_price(on, quantity, value, expected):
    b = FeeEngine(on=on).equity_trade_cost(value, "sell", quantity=quantity)
    assert b.info["tier"] == "exchange_scale"
    assert b["brokerage"] == pytest.approx(expected)


@pytest.mark.unit
def test_the_1995_scale_is_marginal_with_a_minimum():
    fe = FeeEngine(on=dt.date(1996, 1, 1))
    assert fe.equity_trade_cost(20_000_000)["brokerage"] == pytest.approx(320_000.0)
    assert fe.equity_trade_cost(60_000_000)["brokerage"] == pytest.approx(850_000.0)
    assert fe.equity_trade_cost(50)["brokerage"] == pytest.approx(100.0)


@pytest.mark.unit
def test_compensation_levies_start_in_july_1995():
    before = FeeEngine(on=dt.date(1995, 6, 30)).equity_trade_cost(1_000_000)
    after = FeeEngine(on=dt.date(1995, 7, 1)).equity_trade_cost(1_000_000)
    assert "fme_compensation_fund_fee" not in before
    assert "icf_broker_contribution" not in before
    assert after["fme_compensation_fund_fee"] == pytest.approx(100.0)
    assert after["icf_broker_contribution"] == pytest.approx(100.0)
    assert "fme_fee" not in after  # no exchange transaction fee before 2002


@pytest.mark.unit
def test_the_regulators_transaction_fee_starts_in_july_1997():
    """Charged at the 0.14 % of the 2002 fee structure, a stylized rate."""
    before = FeeEngine(on=dt.date(1997, 6, 30)).equity_trade_cost(1_000_000)
    after = FeeEngine(on=dt.date(1997, 7, 1)).equity_trade_cost(1_000_000)
    assert "cmr_investor_fee" not in before
    assert after["cmr_investor_fee"] == pytest.approx(1_400.0)
    assert after.info["tier"] == "exchange_scale"


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, small, large",
    [
        (dt.date(2002, 7, 18), None, None),  # the exchange's scale
        (dt.date(2002, 7, 19), 0.0180, 0.015),
        (dt.date(2004, 10, 28), 0.0180, 0.015),
        (dt.date(2004, 10, 29), 0.0178, 0.015),
        (dt.date(2016, 2, 25), 0.0178, 0.015),
        (dt.date(2016, 2, 26), 0.0176, 0.0136),
        (dt.date(2016, 3, 10), 0.0176, 0.0136),
    ],
)
def test_the_commission_cap_follows_each_statutory_schedule(on, small, large):
    """19 July 2002: 1.80 %, at most 1.5 % above 100,000; 29 October 2004:
    1.78 %; 26 February 2016, the date of the supplement that prints it: 1.76 %,
    at most 1.36 % above (10 March 2016 is the last day the listing date would
    have left at 1.78 %)."""
    fe = FeeEngine(on=on)
    small_trade = fe.equity_trade_cost(50_000)
    large_trade = fe.equity_trade_cost(1_000_000)
    if small is None:
        assert small_trade.info["tier"] == "exchange_scale"
        return
    assert small_trade["brokerage"] == pytest.approx(small * 50_000)
    assert large_trade["brokerage"] == pytest.approx(large * 1_000_000)


@pytest.mark.unit
def test_the_2012_amendment_only_renames_a_fund():
    """17 August 2012: the exchange's 0.01 % compensation fund fee becomes the
    depository's guarantee fund fee; the total is unchanged."""
    before = FeeEngine(on=dt.date(2012, 8, 16)).equity_trade_cost(100_000)
    after = FeeEngine(on=dt.date(2012, 8, 17)).equity_trade_cost(100_000)
    assert before["fme_compensation_fund_fee"] == pytest.approx(10.0)
    assert after["cdr_guarantee_fund_fee"] == pytest.approx(10.0)
    assert "cdr_guarantee_fund_fee" not in before
    assert "fme_compensation_fund_fee" not in after
    assert after.total == pytest.approx(before.total)


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, rate",
    [
        (dt.date(2020, 4, 24), 0.0),
        (dt.date(2020, 4, 25), 0.14),
        (dt.date(2020, 12, 31), 0.14),
        (dt.date(2021, 1, 1), 0.16),
        (dt.date(2021, 12, 15), 0.16),
        (dt.date(2021, 12, 16), 0.0),
    ],
)
def test_vat_on_brokerage_follows_its_dated_table(on, rate):
    b = _fees(on)
    assert b.get("vat_on_brokerage", 0.0) == pytest.approx(rate * b["brokerage"])


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, value, duty",
    [
        (dt.date(1957, 6, 1), 10_000, None),
        (dt.date(1970, 1, 1), 2_000, 0.5),
        (dt.date(1970, 1, 1), 25_000, 3.0),
        (dt.date(2024, 6, 1), 2_000, 1.0),
        (dt.date(2024, 6, 1), 10_000, 2.0),
        (dt.date(2024, 6, 1), 25_000, 6.0),
    ],
)
def test_each_side_pays_the_contract_note_duty(on, value, duty):
    fe = FeeEngine(on=on)
    for side in ("buy", "sell"):
        assert fe.equity_trade_cost(value, side).get("contract_note_stamp_duty") == duty


@pytest.mark.unit
def test_the_contract_note_duty_reads_the_value_to_the_cent():
    """A value on a band edge pays that band, though its binary value can lie a
    hair above the edge; one cent more is part of a further step."""
    fe = FeeEngine(on=dt.date(2024, 6, 1))
    edge = 0.55 * 200_000
    assert edge > 110_000  # stored as 110000.00000000001
    assert fe.equity_trade_cost(edge, "buy")["contract_note_stamp_duty"] == 22.0
    assert fe.equity_trade_cost(110_000.01, "buy")["contract_note_stamp_duty"] == 24.0


@pytest.mark.unit
def test_transfer_duty_and_contract_note_amounts_rise_on_the_same_day():
    """Both double between the 1982 text and the later ones, and move together."""
    before = FeeEngine(on=dt.date(1985, 6, 13)).equity_trade_cost(1_000_000, "buy")
    after = FeeEngine(on=dt.date(1985, 6, 14)).equity_trade_cost(1_000_000, "buy")
    assert before["stamp_duty"] == pytest.approx(5_000.0)  # 0.5 %
    assert after["stamp_duty"] == pytest.approx(10_000.0)  # 1 %
    # 1 FMU to 10,000, then 1 per further 10,000 (99 steps); then 2 and 2.
    assert before["contract_note_stamp_duty"] == 100.0
    assert after["contract_note_stamp_duty"] == 200.0


@pytest.mark.unit
def test_the_2025_schedule_keeps_the_2016_values():
    assert dict(_fees(dt.date(2025, 12, 11))) == dict(_fees(dt.date(2025, 12, 10)))


@pytest.mark.slow
def test_every_day_a_charge_changes_is_a_schedule_date():
    """``fee_schedule_dates`` lists every date a charge can change on.

    Prices, on each side and every day from 1950 to 2026, a trade by value
    alone, a board lot of 1,000 shares, and odd lots of 10 shares worth 2,000
    and 50,000 (an odd lot while the board lot is 100 shares). Each day whose
    charge differs from the day before must be on the list.
    """
    listed = set(fee_schedule_dates())
    trades = ((100_000.0, None), (100_000.0, 1_000), (2_000.0, 10), (50_000.0, 10))
    unlisted, previous = [], None
    day = dt.date(1950, 1, 1)
    while day <= dt.date(2026, 12, 31):
        engine = FeeEngine(on=day)
        charges = tuple(engine.equity_trade_cost(value, side, quantity=quantity).to_dict()
                        for value, quantity in trades for side in ("buy", "sell"))
        if previous is not None and charges != previous and day not in listed:
            unlisted.append(day)
        previous = charges
        day += dt.timedelta(days=1)
    assert not unlisted, f"charges change on dates fee_schedule_dates does not list: {unlisted}"
    assert dt.date(2004, 11, 10) in listed      # physical settlement ends there
