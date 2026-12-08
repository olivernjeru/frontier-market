"""
FME Trading-Day Session Schedule
================================

Encodes the FME equities trading-day session structure. Used by the
intraday simulator to gate order entry, matching, auction prints, and
corrections.

Rule-grounded session windows (amended July 2025 rules)
-------------------------------------------------------

============================  ===========  ============  ============================
Phase                         Start        End           Behavior
============================  ===========  ============  ============================
Pre-Trading (Pre-Open)        08:45:00     08:59:59      Order entry / mod / cancel;
                                                          NO matching
Opening Auction               09:00:00     09:30:59      Call auction; single
                                                          equilibrium price (Maximum
                                                          Volume Algorithm); orders
                                                          accumulate then match at
                                                          open
Continuous (Regular) Trading  09:31:00     15:00:00      Continuous order matching;
                                                          price-time priority
Closing Auction               15:00:00     15:00:00      Close print; VWAP reference
                                                          price calculated
Post-Close Corrections        15:00:01     15:14:59      Trade corrections only
                                                          (CDR account); no new trades
============================  ===========  ============  ============================

The times above are the current hours, 09:00 - 15:00, which the January 2023
and July 2025 editions of the rules share. The hours change on their own dates
(``core.regulatory.trading_sessions.SESSION_HOURS_SCHEDULE``): 10:00 - 12:00
on the floor before 11 September 2006, 10:00 - 13:00 from then, 09:00 - 15:00
from 1 February 2008; before 1954, 09:00 - 15:00 (stylized). Each phase sits at
the same offset from the day's open and close at every hours
(``session_times_on``), so :func:`schedule_for_date` builds a day's schedule
from its hours and its era's matching mode.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Dict, Tuple, Union

from ...core.regulatory.timeline import get_timeline
from ...core.regulatory.era_profile import MatchingMode
from ...core.regulatory.trading_sessions import session_times_on


class SessionPhase(Enum):
    """Phases of a single equities trading day on the FME.

    Names follow. Auctions are modeled as two distinct phases
    (``OPENING_AUCTION`` and ``CLOSING_AUCTION``) even though the
    closing event is instantaneous, so callers can attach an
    auction-print bar to it.
    """

    PRE_TRADING = "pre_trading"
    OPENING_AUCTION = "opening_auction"
    CONTINUOUS = "continuous"
    CLOSING_AUCTION = "closing_auction"
    POST_CLOSE_CORRECTIONS = "post_close_corrections"

    @property
    def matches_orders(self) -> bool:
        """Whether matching engine processes orders during this phase.

        - PRE_TRADING: order entry/mod/cancel only, no matching
        - OPENING_AUCTION: matches once at the auction print
        - CONTINUOUS: continuous matching
        - CLOSING_AUCTION: matches once at the closing print
        - POST_CLOSE_CORRECTIONS: no new trades, corrections only
        """
        return self in (
            SessionPhase.OPENING_AUCTION,
            SessionPhase.CONTINUOUS,
            SessionPhase.CLOSING_AUCTION,
        )

    @property
    def accepts_new_orders(self) -> bool:
        """Whether a fresh order may be entered during this phase.

        Post-close corrections accept *corrections* only, not new orders
        . All other phases accept new orders.
        """
        return self != SessionPhase.POST_CLOSE_CORRECTIONS


@dataclass(frozen=True)
class SessionWindow:
    """Half-open time window ``[start, end)`` for a session phase.

    Both bounds are :class:`datetime.time` (clock-time within the day),
    not full datetimes. The closing auction is modeled as a zero-width
    window at exactly the close (15:00:00 at the current hours) — callers
    should treat it as an instantaneous event rather than an interval.
    """

    phase: SessionPhase
    start: time
    end: time

    def contains(self, t: time) -> bool:
        """Half-open membership test ``[start, end)``.

        For the zero-width closing auction (start == end == the close),
        ``contains`` of that instant returns True so callers can locate
        the closing print without a separate special-case.
        """
        if self.start == self.end:
            return t == self.start
        return self.start <= t < self.end

    def duration_seconds(self) -> float:
        """Length of the window in seconds (0 for instantaneous events)."""
        s = self.start.hour * 3600 + self.start.minute * 60 + self.start.second
        e = self.end.hour * 3600 + self.end.minute * 60 + self.end.second
        return float(e - s)


@dataclass(frozen=True)
class TradingDaySchedule:
    """Ordered phases of a single FME equities trading day.

    Iteration yields :class:`SessionWindow` instances from pre-trading
    through post-close corrections. ``locate(t)`` returns the phase
    active at clock-time ``t``, or ``None`` if ``t`` falls outside the
    full trading day (08:45 → 15:15 at the current hours).
    """

    windows: Tuple[SessionWindow, ...]

    def __iter__(self):
        return iter(self.windows)

    def locate(self, t: time) -> SessionPhase | None:
        """Return the phase active at clock-time ``t``, or None."""
        # Closing auction is instantaneous and overlaps the boundary
        # between continuous-end and post-close-start at the close. The
        # closing print takes precedence over either neighbor at
        # exactly the close.
        for w in self.windows:
            if w.phase == SessionPhase.CLOSING_AUCTION and t == w.start:
                return SessionPhase.CLOSING_AUCTION
        for w in self.windows:
            if w.phase == SessionPhase.CLOSING_AUCTION:
                continue
            if w.contains(t):
                return w.phase
        return None

    def window_for(self, phase: SessionPhase) -> SessionWindow:
        """Return the SessionWindow for a given phase (raises if absent)."""
        for w in self.windows:
            if w.phase == phase:
                return w
        raise KeyError(f"phase {phase!r} not in schedule")

    @property
    def day_start(self) -> time:
        """First clock-time at which any session activity occurs (08:45 at the current hours)."""
        return self.windows[0].start

    @property
    def day_end(self) -> time:
        """Last clock-time at which any session activity occurs (15:15 at the current hours)."""
        return self.windows[-1].end


# ---------------------------------------------------------------------------
# Schedules built from a day's phase boundaries
# ---------------------------------------------------------------------------

def _plus_one_second(t: time) -> time:
    return (datetime.combine(date(2000, 1, 3), t) + timedelta(seconds=1)).time()


def _continuous_schedule(times: Dict[str, time]) -> TradingDaySchedule:
    """Pre-trading, opening auction, continuous block, closing auction,
    post-close corrections."""
    return TradingDaySchedule(
        windows=(
            SessionWindow(SessionPhase.PRE_TRADING,
                          times["PRE_TRADING_START"], times["OPENING_AUCTION_START"]),
            SessionWindow(SessionPhase.OPENING_AUCTION,
                          times["OPENING_AUCTION_START"], times["REGULAR_START"]),
            SessionWindow(SessionPhase.CONTINUOUS,
                          times["REGULAR_START"], times["CLOSE_START"]),
            SessionWindow(SessionPhase.CLOSING_AUCTION,
                          times["CLOSE_START"], times["CLOSE_START"]),
            SessionWindow(SessionPhase.POST_CLOSE_CORRECTIONS,
                          _plus_one_second(times["CLOSE_START"]), times["AFTER_HOURS_START"]),
        ),
    )


def _call_over_schedule(times: Dict[str, time]) -> TradingDaySchedule:
    """The auction-only shape: no continuous block; the day clears at a morning
    call (modeled as OPENING_AUCTION over the call period) and a closing call
    (CLOSING_AUCTION). Between them nothing trades continuously (``locate``
    returns None there), the defining intraday difference from the continuous
    market. The daily loop models the OTC-vs-call-over distinction (dealer vs
    single-price auction); this schedule is the shape both share."""
    return TradingDaySchedule(
        windows=(
            SessionWindow(SessionPhase.PRE_TRADING,
                          times["PRE_TRADING_START"], times["OPENING_AUCTION_START"]),
            SessionWindow(SessionPhase.OPENING_AUCTION,  # the call (morning)
                          times["OPENING_AUCTION_START"], times["REGULAR_START"]),
            SessionWindow(SessionPhase.CLOSING_AUCTION,  # the closing call
                          times["CLOSE_START"], times["CLOSE_START"]),
            SessionWindow(SessionPhase.POST_CLOSE_CORRECTIONS,
                          _plus_one_second(times["CLOSE_START"]), times["AFTER_HOURS_START"]),
        ),
    )


# ---------------------------------------------------------------------------
# Named schedules
# ---------------------------------------------------------------------------

#: The continuous market at the current hours (09:00 - 15:00; R2023 and R2025).
SESSION_SCHEDULE_AMENDED = _continuous_schedule(session_times_on(date(2025, 8, 8)))

#: The January 2023 edition's schedule: the same clock times.
SESSION_SCHEDULE_ORIGINAL = SESSION_SCHEDULE_AMENDED

#: The continuous market at the current hours. Alias of the Amended schedule.
SESSION_SCHEDULE_CONTINUOUS = SESSION_SCHEDULE_AMENDED

#: The floor's call-over day, 10:00 - 12:00 (1954 to 10 September 2006).
SESSION_SCHEDULE_CALL_OVER = _call_over_schedule(session_times_on(date(1985, 3, 4)))

_SCHEDULE_CACHE: Dict[Tuple[Tuple[time, ...], bool], TradingDaySchedule] = {}


def schedule_for_date(d: Union[str, datetime, date]) -> TradingDaySchedule:
    """Return the intraday session schedule for a calendar date.

    The phase boundaries are the date's session hours
    (``core.regulatory.trading_sessions.session_times_on``) and the shape follows
    the era's matching mode (``EraProfile.matching_mode``):

    - **Continuous-LOB eras (from 11 September 2006)**: pre-trading, opening
      auction, a continuous block, closing auction, post-close
      (:data:`SESSION_SCHEDULE_CONTINUOUS` at the current hours).
    - **Call-over / OTC eras**: no continuous block; the day clears at discrete
      morning + closing calls (:data:`SESSION_SCHEDULE_CALL_OVER` on the floor).

    Schedules are cached by (boundaries, shape), so a run builds each once.

    Args:
        d: A date / datetime / ISO date string.

    Returns:
        :class:`TradingDaySchedule` for that date.
    """
    timeline = get_timeline(d)  # validates & normalizes the input
    on = d if isinstance(d, date) and not isinstance(d, datetime) else (
        d.date() if isinstance(d, datetime) else date.fromisoformat(str(d)[:10])
    )
    times = session_times_on(on)
    continuous = timeline.matching_mode == MatchingMode.CONTINUOUS_LOB
    key = (tuple(times[k] for k in sorted(times)), continuous)
    sched = _SCHEDULE_CACHE.get(key)
    if sched is None:
        sched = _continuous_schedule(times) if continuous else _call_over_schedule(times)
        _SCHEDULE_CACHE[key] = sched
    return sched
