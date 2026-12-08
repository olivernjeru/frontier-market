"""Tests for the rule-grounded intraday session schedule."""

from __future__ import annotations

from datetime import time

import pytest

from frontier_market.synthetic.intraday.sessions import (
    SESSION_SCHEDULE_AMENDED,
    SESSION_SCHEDULE_ORIGINAL,
    SessionPhase,
    SessionWindow,
    TradingDaySchedule,
    schedule_for_date,
)


# ---------------------------------------------------------------------------
# boundary times
# ---------------------------------------------------------------------------


class TestKBBoundaries:
    """Each phase boundary must match exactly."""

    def test_pre_trading_window(self):
        w = SESSION_SCHEDULE_AMENDED.window_for(SessionPhase.PRE_TRADING)
        assert w.start == time(8, 45)
        # Half-open: end is 09:00 (the rules document 08:45–08:59:59 inclusive).
        assert w.end == time(9, 0)

    def test_opening_auction_window(self):
        w = SESSION_SCHEDULE_AMENDED.window_for(SessionPhase.OPENING_AUCTION)
        assert w.start == time(9, 0)
        assert w.end == time(9, 31) # 09:00–09:30:59 inclusive

    def test_continuous_window(self):
        w = SESSION_SCHEDULE_AMENDED.window_for(SessionPhase.CONTINUOUS)
        assert w.start == time(9, 31)
        assert w.end == time(15, 0)

    def test_closing_auction_is_instantaneous(self):
        w = SESSION_SCHEDULE_AMENDED.window_for(SessionPhase.CLOSING_AUCTION)
        assert w.start == time(15, 0)
        assert w.end == time(15, 0)
        assert w.duration_seconds() == 0.0

    def test_post_close_corrections_window(self):
        w = SESSION_SCHEDULE_AMENDED.window_for(
            SessionPhase.POST_CLOSE_CORRECTIONS,
        )
        assert w.start == time(15, 0, 1)
        assert w.end == time(15, 15) # 15-min window after close

    def test_full_day_span(self):
        s = SESSION_SCHEDULE_AMENDED
        assert s.day_start == time(8, 45)
        assert s.day_end == time(15, 15)


# ---------------------------------------------------------------------------
# Phase semantics
# ---------------------------------------------------------------------------


class TestPhaseSemantics:
    """Pre-Trading and Post-Close are non-matching; auctions and continuous match."""

    @pytest.mark.parametrize(
        "phase, matches",
        [
            (SessionPhase.PRE_TRADING, False),
            (SessionPhase.OPENING_AUCTION, True),
            (SessionPhase.CONTINUOUS, True),
            (SessionPhase.CLOSING_AUCTION, True),
            (SessionPhase.POST_CLOSE_CORRECTIONS, False),
        ],
    )
    def test_matches_orders(self, phase, matches):
        assert phase.matches_orders is matches

    @pytest.mark.parametrize(
        "phase, accepts",
        [
            (SessionPhase.PRE_TRADING, True),
            (SessionPhase.OPENING_AUCTION, True),
            (SessionPhase.CONTINUOUS, True),
            (SessionPhase.CLOSING_AUCTION, True),
            (SessionPhase.POST_CLOSE_CORRECTIONS, False),  # corrections only
        ],
    )
    def test_accepts_new_orders(self, phase, accepts):
        assert phase.accepts_new_orders is accepts


# ---------------------------------------------------------------------------
# Window membership and locate()
# ---------------------------------------------------------------------------


class TestLocate:
    @pytest.mark.parametrize(
        "clock, expected",
        [
            (time(8, 30), None),  # before pre-trading
            (time(8, 45), SessionPhase.PRE_TRADING),
            (time(8, 59, 59), SessionPhase.PRE_TRADING),
            (time(9, 0), SessionPhase.OPENING_AUCTION),
            (time(9, 30, 59), SessionPhase.OPENING_AUCTION),
            (time(9, 31), SessionPhase.CONTINUOUS),
            (time(12, 0), SessionPhase.CONTINUOUS),
            (time(14, 59, 59), SessionPhase.CONTINUOUS),
            (time(15, 0), SessionPhase.CLOSING_AUCTION),  # zero-width takes precedence
            (time(15, 0, 1), SessionPhase.POST_CLOSE_CORRECTIONS),
            (time(15, 14, 59), SessionPhase.POST_CLOSE_CORRECTIONS),
            (time(15, 15), None),  # after corrections window closes
            (time(16, 0), None),
        ],
    )
    def test_locate(self, clock, expected):
        assert SESSION_SCHEDULE_AMENDED.locate(clock) is expected


# ---------------------------------------------------------------------------
# Era equivalence
# ---------------------------------------------------------------------------


class TestEraEquivalence:
    """ confirms equity session times unchanged across all rule versions."""

    def test_original_and_amended_are_identical(self):
        assert SESSION_SCHEDULE_ORIGINAL is SESSION_SCHEDULE_AMENDED or (
            SESSION_SCHEDULE_ORIGINAL.windows == SESSION_SCHEDULE_AMENDED.windows
        )

    @pytest.mark.parametrize(
        "iso_date",
        [
            "2010-06-15",  # ERA_2006_2013
            "2017-03-01",  # ERA_2014_2021
            "2022-08-15",  # ERA_2021_2022
            "2024-04-12",  # ERA_2023_2025
            "2025-09-01",  # POST_JULY_2025
        ],
    )
    def test_schedule_for_date_returns_consistent_windows(self, iso_date):
        sched = schedule_for_date(iso_date)
        assert sched.day_start == time(8, 45)
        assert sched.day_end == time(15, 15)
        assert sched.window_for(SessionPhase.OPENING_AUCTION).start == time(9, 0)


class TestEraAccurateSchedule:
    """Before 11 September 2006 the day is a call-over (no continuous session),
    10:00-12:00 on the floor; from then it is continuous, at the dated hours."""

    @pytest.mark.parametrize(
        "iso_date",
        ["1940-06-15", "1965-03-01", "1985-07-01", "1995-02-02", "2003-04-04"],
    )
    def test_pre_2006_is_call_over_no_continuous(self, iso_date):
        sched = schedule_for_date(iso_date)
        phases = [w.phase for w in sched]
        assert SessionPhase.CONTINUOUS not in phases       # no continuous trading
        assert SessionPhase.OPENING_AUCTION in phases      # morning call
        assert SessionPhase.CLOSING_AUCTION in phases      # closing call
        assert sched.locate(time(11, 0)) is None           # nothing trades mid-session

    @pytest.mark.parametrize("iso_date", ["2006-09-11", "2024-04-12", "2025-09-01"])
    def test_from_september_2006_it_is_continuous(self, iso_date):
        sched = schedule_for_date(iso_date)
        assert SessionPhase.CONTINUOUS in [w.phase for w in sched]
        assert sched.locate(time(12, 0)) == SessionPhase.CONTINUOUS

    @pytest.mark.parametrize(
        "iso_date,opening,close",
        [
            ("1985-07-01", time(10, 0), time(12, 0)),   # the floor's two hours
            ("2006-09-10", time(10, 0), time(12, 0)),
            ("2006-09-11", time(10, 0), time(13, 0)),   # automated trading
            ("2008-01-31", time(10, 0), time(13, 0)),
            ("2008-02-01", time(9, 0), time(15, 0)),    # the current hours
        ],
    )
    def test_the_hours_follow_the_date(self, iso_date, opening, close):
        sched = schedule_for_date(iso_date)
        assert sched.window_for(SessionPhase.OPENING_AUCTION).start == opening
        assert sched.window_for(SessionPhase.CLOSING_AUCTION).start == close


# ---------------------------------------------------------------------------
# Window contains() edge cases
# ---------------------------------------------------------------------------


class TestSessionWindowContains:
    def test_half_open_lower_bound_inclusive(self):
        w = SessionWindow(SessionPhase.CONTINUOUS, time(9, 31), time(15, 0))
        assert w.contains(time(9, 31)) is True

    def test_half_open_upper_bound_exclusive(self):
        w = SessionWindow(SessionPhase.CONTINUOUS, time(9, 31), time(15, 0))
        assert w.contains(time(15, 0)) is False

    def test_zero_width_window_matches_only_exact(self):
        w = SessionWindow(SessionPhase.CLOSING_AUCTION, time(15, 0), time(15, 0))
        assert w.contains(time(15, 0)) is True
        assert w.contains(time(14, 59, 59)) is False
        assert w.contains(time(15, 0, 1)) is False


def test_iter_yields_phases_in_order():
    phases = [w.phase for w in SESSION_SCHEDULE_AMENDED]
    assert phases == [
        SessionPhase.PRE_TRADING,
        SessionPhase.OPENING_AUCTION,
        SessionPhase.CONTINUOUS,
        SessionPhase.CLOSING_AUCTION,
        SessionPhase.POST_CLOSE_CORRECTIONS,
    ]


def test_window_for_unknown_phase_raises():
    sched = TradingDaySchedule(
        windows=(SessionWindow(SessionPhase.CONTINUOUS, time(9, 0), time(15, 0)),),
    )
    with pytest.raises(KeyError):
        sched.window_for(SessionPhase.PRE_TRADING)
