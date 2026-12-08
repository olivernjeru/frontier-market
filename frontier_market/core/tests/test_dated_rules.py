"""Rules that change on their own dates, inside eras.

The era table holds what changes with an era; these rules change on dates of
their own, so a run that crosses one changes the rule on that day: the dividend
withholding rates, the tick table and the session hours (the settlement cycle,
physical settlement and foreign access are pinned in ``test_era_profile.py``).
Each date is the source's (sources document, sections 1.2, 2.1, 2.2 and 5.3).
"""

from __future__ import annotations

from datetime import date, time

import pytest

from frontier_market.core.regulatory.era_profile import (
    dated_value,
    dividend_wht_on,
)
from frontier_market.core.regulatory.tick_sizes import (
    FLOOR_TICK_TABLE,
    TICK_TABLE,
    TickSizeRules,
    get_tick_size,
    tick_table_on,
)
from frontier_market.core.regulatory.trading_sessions import (
    TradingSessionRules,
    session_hours_on,
    session_times_on,
)


@pytest.mark.unit
class TestDividendWithholding:
    @pytest.mark.parametrize(
        "on,rate",
        [
            (date(1980, 1, 1), 0.15),
            (date(1992, 5, 31), 0.15),
            (date(1992, 6, 1), 0.10),    # cut to 10 % in June 1992
            (date(1995, 6, 1), 0.075),   # 7.5 % in June 1995
            (date(1996, 5, 31), 0.075),
            (date(1996, 6, 1), 0.05),    # 5 % in June 1996
            (date(2024, 6, 19), 0.05),
        ],
    )
    def test_resident_rate(self, on, rate):
        assert dividend_wht_on(on, non_resident=False) == rate

    @pytest.mark.parametrize(
        "on,rate",
        [
            (date(1988, 12, 31), 0.15),
            (date(1989, 1, 1), 0.10),
            (date(2020, 4, 24), 0.10),
            (date(2020, 4, 25), 0.15),   # in force on assent of the amending statute
            (date(2024, 6, 19), 0.15),
        ],
    )
    def test_non_resident_rate(self, on, rate):
        assert dividend_wht_on(on, non_resident=True) == rate

    def test_a_schedule_reads_the_last_entry_in_force(self):
        schedule = ((None, "a"), (date(2000, 1, 1), "b"), (date(2010, 1, 1), "c"))
        assert dated_value(schedule, date(1999, 12, 31)) == "a"
        assert dated_value(schedule, date(2000, 1, 1)) == "b"
        assert dated_value(schedule, "2015-06-01") == "c"


@pytest.mark.unit
class TestTickTables:
    def test_the_floor_table_before_automated_trading(self):
        assert tick_table_on(date(2006, 9, 10)) is FLOOR_TICK_TABLE
        assert tick_table_on(date(2006, 9, 11)) is TICK_TABLE
        assert tick_table_on(None) is TICK_TABLE

    @pytest.mark.parametrize(
        "price,tick",
        [(19.99, 0.05), (20.0, 0.25), (49.99, 0.25), (50.0, 0.50), (99.0, 0.50),
         (100.0, 1.00), (450.0, 1.00)],
    )
    def test_the_floor_spreads(self, price, tick):
        # 5, 25, 50 and 100 cents below 20, to 50, to 100 and above.
        assert get_tick_size(price, date(1985, 3, 4)) == tick

    def test_a_dated_rules_object_rounds_on_its_table(self):
        floor = TickSizeRules(on=date(1985, 3, 4))
        modern = TickSizeRules(on=date(2024, 6, 19))
        assert floor.round_to_tick(45.13) == pytest.approx(45.25)
        assert modern.round_to_tick(45.13) == pytest.approx(45.15)
        assert floor.is_valid_price(45.25) and not floor.is_valid_price(45.15)

    def test_the_spread_model_takes_the_dated_tick(self):
        from frontier_market.frictions.bid_ask_spread import BidAskSpreadModel

        model = BidAskSpreadModel()
        assert model.calculate_spread("X", 45.0, on=date(1985, 3, 4)).tick_size == 0.25
        assert model.calculate_spread("X", 45.0).tick_size == 0.05


@pytest.mark.unit
class TestSessionHours:
    @pytest.mark.parametrize(
        "on,hours",
        [
            (date(1950, 6, 1), (time(9, 0), time(15, 0))),     # dealer session (stylized)
            (date(1985, 3, 4), (time(10, 0), time(12, 0))),    # the floor's two hours
            (date(2006, 9, 11), (time(10, 0), time(13, 0))),   # automated trading
            (date(2008, 2, 1), (time(9, 0), time(15, 0))),     # the current hours
        ],
    )
    def test_the_hours_by_date(self, on, hours):
        assert session_hours_on(on) == hours

    def test_the_current_hours_give_the_rulebook_times(self):
        times = session_times_on(date(2024, 6, 19))
        assert times == {
            "PRE_TRADING_START": time(8, 45),
            "OPENING_AUCTION_START": time(9, 0),
            "REGULAR_START": time(9, 31),
            "CLOSE_START": time(15, 0),
            "AFTER_HOURS_START": time(15, 15),
        }

    def test_rules_for_a_date_take_its_hours_and_can_move_on(self):
        rules = TradingSessionRules.for_date(date(2008, 1, 31))
        assert (rules.OPENING_AUCTION_START, rules.CLOSE_START) == (time(10, 0), time(13, 0))
        assert rules.follows_dated_hours
        rules.set_date(date(2008, 2, 1))
        assert (rules.OPENING_AUCTION_START, rules.CLOSE_START) == (time(9, 0), time(15, 0))

    def test_explicit_times_are_kept(self):
        rules = TradingSessionRules.for_date(date(1985, 3, 4), CLOSE_START=time(11, 0))
        assert rules.CLOSE_START == time(11, 0) and not rules.follows_dated_hours

    def test_the_call_over_calls_sit_at_the_floors_open_and_close(self):
        rules = TradingSessionRules.for_date(date(1985, 3, 4))
        assert rules.call_times() == [time(10, 31), time(12, 0)]
