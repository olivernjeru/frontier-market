"""Every order validity means what it says.

A validity that does not bind is the failure these tests guard against, in six
forms:

1. ``end_trading_day()`` sweeps against the session close, not the clock: a
   DAY order must not survive a day ended early and fill in the next session at
   a price nobody still stood behind.

2. ``IOC``/``FOK`` residual never rests, in continuous trading as well as at
   entry and in the auction; otherwise an IOC residual could trade hours after
   submission.

3. Expiries are swept on every clock advance, not only at end-of-day, so every
   intraday horizon binds, including IOC/FOK's own.

4. ``GTC`` is counted in trading days, so it does not land on a weekend for a
   large share of submission dates and die at the previous close.

5. ``GTD`` rejects a past target and rolls a non-trading target forward.

6. Horizons scale with the era's settlement cycle: a fixed "GTC 30 days" would
   be 2.1 settlement cycles in a T+14 era and 10.0 in T+3.

``FOK`` is also all-or-nothing: a FOK buy for 1,000 against 300 offered must not
fill 300 and rest 700.

**The daily tape loop is absent from these tests by design.** It expires on
bar index (``expiry_index``), never a clock, and a bar is a trading day, so it
is trading-day correct by construction. It also has no validity vocabulary —
only a TIF in bars. See ``simulation/orders.py``.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest

from frontier_market.core.boards import BoardType
from frontier_market.core.regulatory.trading_sessions import (
    OrderValidity,
    TradingSessionRules,
)
from frontier_market.core.simulator import Simulator

TICKER = "MZIM"
DAY_1 = date(2024, 6, 3)          # a Monday


def _sim(on: date = DAY_1) -> Simulator:
    sim = Simulator.for_date(on)
    sim.add_security(TICKER, 25.0)
    sim.start_trading_day()
    return sim


def _book(sim: Simulator):
    return sim.securities[TICKER].get_board(BoardType.NORMAL)


def _submit(sim, side, qty, price, trader, **kw):
    return sim.submit_order(
        ticker=TICKER, side=side, quantity=qty, price=price, trader_id=trader, **kw
    )


class TestDayOrdersDoNotOutliveTheirDay:
    def test_end_trading_day_sweeps_regardless_of_the_clock(self):
        """The reported bug: closing at 10:00 expired nothing."""
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _bt, order, _tr = _submit(sim, "sell", 1000, 24.90, "b", validity="DAY")

        result = sim.end_trading_day()

        assert _book(sim).get_resting_orders() == []
        assert order.status.name == "EXPIRED"
        boards = result["expired_orders"][TICKER]
        assert any(boards.values()), "expired_orders must report what it swept"

    def test_a_day_order_cannot_trade_in_the_next_session(self):
        """The material harm: it filled the next day at a stale price."""
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _submit(sim, "sell", 1000, 24.90, "b", validity="DAY")
        sim.end_trading_day()

        sim.set_time(datetime(2024, 6, 4, 11, 0))
        sim.start_trading_day()
        sim.set_time(datetime(2024, 6, 4, 11, 0))
        _bt, buy, trades = _submit(sim, "buy", 1000, 24.90, "c")

        assert trades == []
        assert buy.status.name != "FILLED"

    def test_expiry_binds_the_moment_the_clock_passes_it(self):
        """No end_trading_day call: the clock alone must be enough."""
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _bt, order, _tr = _submit(sim, "buy", 100, 24.0, "a", validity="DAY")
        assert len(_book(sim).get_resting_orders()) == 1

        sim.set_time(datetime(2024, 6, 3, 14, 59))
        assert len(_book(sim).get_resting_orders()) == 1, "not due yet"

        sim.set_time(datetime(2024, 6, 3, 15, 0))
        assert _book(sim).get_resting_orders() == []
        assert order.status.name == "EXPIRED"


class TestExecuteOrDieNeverRests:
    """Guarded in ``OrderBook.submit_order`` — the one place resting happens."""

    @pytest.mark.parametrize("validity", ["IOC", "FOK"])
    def test_no_liquidity_means_canceled_not_resting(self, validity):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 11, 0))
        _bt, order, _tr = _submit(sim, "buy", 1000, 24.50, "a", validity=validity)

        assert _book(sim).get_resting_orders() == []
        assert order.status.name == "CANCELED"

    def test_ioc_takes_what_it_can_and_kills_the_rest(self):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 11, 0))
        _submit(sim, "sell", 300, 24.50, "mm")
        _bt, ioc, _tr = _submit(sim, "buy", 1000, 24.50, "a", validity="IOC")

        assert ioc.filled_quantity == 300
        assert ioc.status.name == "CANCELED"
        assert _book(sim).get_resting_orders() == []

    def test_fok_is_all_or_nothing(self):
        """It must not fill 300 of 1,000 and rest the other 700."""
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 11, 0))
        _submit(sim, "sell", 300, 24.50, "mm")
        _bt, fok, trades = _submit(sim, "buy", 1000, 24.50, "a", validity="FOK")

        assert fok.filled_quantity == 0
        assert trades == []
        assert fok.status.name == "CANCELED"
        resting = _book(sim).get_resting_orders()
        assert [o.trader_id for o in resting] == ["mm"], "the maker must be untouched"

    def test_fok_fills_whole_when_liquidity_suffices(self):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 11, 0))
        _submit(sim, "sell", 1000, 24.50, "mm")
        _bt, fok, trades = _submit(sim, "buy", 1000, 24.50, "a", validity="FOK")

        assert fok.status.name == "FILLED"
        assert fok.filled_quantity == 1000
        assert trades

    def test_an_ioc_residual_cannot_trade_hours_later(self):
        """The measured symptom: an IOC traded three hours after submission."""
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 11, 0))
        _submit(sim, "sell", 300, 24.50, "mm")
        _submit(sim, "buy", 1000, 24.50, "a", validity="IOC")

        sim.set_time(datetime(2024, 6, 3, 14, 0))
        _bt, sell, trades = _submit(sim, "sell", 700, 24.50, "z")
        assert trades == [], "there is no phantom IOC left to trade against"
        assert sell.status.name != "FILLED"


class TestHorizonsLandOnTradingDays:
    def _rules(self, on: date = DAY_1) -> TradingSessionRules:
        return TradingSessionRules.for_date(on)

    @pytest.mark.parametrize("day", range(1, 29))
    def test_no_expiry_falls_on_a_weekend(self, day):
        rules = self._rules()
        submit = datetime(2024, 6, day, 10, 0)
        for validity in (OrderValidity.DAY, OrderValidity.GTC):
            expiry = rules.calculate_expiry(validity, submit)
            assert expiry.weekday() < 5, f"{validity.value} expired on a weekend"

    def test_a_friday_gtc_does_not_expire_on_a_sunday(self):
        """30 calendar days from Friday 2024-06-07 landed on Sunday 07-07."""
        rules = self._rules()
        expiry = rules.calculate_expiry(
            OrderValidity.GTC, datetime(2024, 6, 7, 10, 0)
        )
        assert expiry.weekday() < 5

    def test_gtd_rolls_a_weekend_target_forward(self):
        rules = self._rules()
        expiry = rules.calculate_expiry(
            OrderValidity.GTD,
            datetime(2024, 6, 3, 10, 0),
            gtd_date=datetime(2024, 6, 8),      # a Saturday
        )
        assert expiry.weekday() < 5
        assert expiry.date() >= date(2024, 6, 8), "must not shorten the request"

    def test_gtd_rejects_a_target_in_the_past(self):
        rules = self._rules()
        with pytest.raises(ValueError, match="before the submission date"):
            rules.calculate_expiry(
                OrderValidity.GTD,
                datetime(2024, 6, 3, 10, 0),
                gtd_date=datetime(2024, 6, 1),
            )

    def test_gtd_still_requires_a_target(self):
        rules = self._rules()
        with pytest.raises(ValueError, match="require a target date"):
            rules.calculate_expiry(OrderValidity.GTD, datetime(2024, 6, 3, 10, 0))


class TestGtcHorizonIsThirtyCalendarDays:
    """Rule 5.2: a GTC order expires "not later than 30 days from the date on
    which it was input" -- the close of the last trading day on or before the
    30th calendar day, in every era."""

    @pytest.mark.parametrize(
        "submitted,expires",
        [
            (date(2024, 6, 3), date(2024, 7, 3)),    # the 30th day trades
            (date(2024, 6, 7), date(2024, 7, 5)),    # the 30th is a Sunday
            (date(1985, 3, 4), date(1985, 4, 3)),    # the same rule in the call-over
        ],
    )
    def test_the_last_trading_day_within_thirty_days(self, submitted, expires):
        rules = TradingSessionRules.for_date(submitted)
        expiry = rules.calculate_expiry(
            OrderValidity.GTC, datetime.combine(submitted, time(10, 30)),
        )
        assert expiry.date() == expires
        assert expiry.date() - submitted <= timedelta(days=30)

    def test_it_expires_at_that_days_close(self):
        submitted = date(1985, 3, 4)
        rules = TradingSessionRules.for_date(submitted)
        expiry = rules.calculate_expiry(
            OrderValidity.GTC, datetime.combine(submitted, time(10, 30)),
        )
        assert expiry.time() == time(12, 0)  # the floor's close


class TestLongerHorizonsSurviveTheDayEnd:
    def test_gtc_is_not_swept_by_end_trading_day(self):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _bt, gtc, _tr = _submit(sim, "buy", 100, 24.0, "a", validity="GTC")
        assert gtc.expiry_time.date() > DAY_1

        sim.set_time(datetime(2024, 6, 3, 15, 30))
        sim.end_trading_day()

        assert len(_book(sim).get_resting_orders()) == 1
        assert gtc.status.name == "PENDING"

    def test_gtc_is_not_swept_by_a_clock_advance_inside_its_horizon(self):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _submit(sim, "buy", 100, 24.0, "a", validity="GTC")

        sim.set_time(datetime(2024, 6, 10, 10, 0))
        assert len(_book(sim).get_resting_orders()) == 1
