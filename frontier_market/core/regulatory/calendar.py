"""
FME Holiday Calendar & Business Day Calculator
===============================================

Comprehensive Frontier public holiday calendar for computing settlement
dates (T+N business days).

The FME settles on T+N *business days*, skipping:
  - Saturdays and Sundays
  - Frontier public holidays
  - FME-specific closure days (e.g. system migration)

Public holidays in the fictional Frontier civic calendar:
  1. New Year's Day (Jan 1)
  2. Good Friday (movable)
  3. Easter Monday (movable)
  4. Labour Day (May 1)
  5. Self-Rule Day (Jun 1)
  6. Eid ul-Fitr (movable, approx.)
  7. Eid ul-Adha (movable, approx.)
  8. Heritage Day (Oct 10)
  9. Heroes' Day (Oct 20)
  10. Republic Day (Dec 12)
  11. Christmas Day (Dec 25)
  12. Boxing Day (Dec 26)

From 1984, when one of the holidays above other than Eid ul-Adha falls on a
Sunday, the first following day that is not a public holiday is one instead,
and the Sunday ceases to be one: Tuesday 27 December when Christmas is a Sunday,
since Monday is Boxing Day (sources document, section 9). Eid ul-Adha is in the
holiday law's second part, which the rule does not cover.

Usage:
------
>>> from frontier_market.core.regulatory.calendar import MarketCalendar
>>> cal = MarketCalendar()
>>> cal.add_business_days(date(2025, 1, 2), 3)  # T+3
datetime.date(2025, 1, 7)
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Easter computation (Anonymous Gregorian algorithm)
# ---------------------------------------------------------------------------

def _easter_date(year: int) -> date:
    """Compute Easter Sunday for a given year (Gregorian)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


# ---------------------------------------------------------------------------
# Frontier Eid holiday lookup table (confirmed observed dates 2010-2025)
# and hijridate-based computation for 2026+
# ---------------------------------------------------------------------------
#
# Sources:
#   2010-2025: a fixed table of observed dates (sources document, section 9).
#   2026+: hijridate (Umm al-Qura algorithm) + 1 day Frontier offset.
#   Umm al-Qura base: https://webspace.science.uu.nl/~gent0113/islam/ummalqura.htm
#
# Caveats:
#   1. Eid ul-Adha is a national Frontier public holiday only from 2016. The
#      table holds no Adha date before then, and ``get_holidays`` also gates
#      on _EID_ADHA_NATIONAL_FROM below.
#   2. Frontier's observed date follows local crescent sighting, typically
#      Umm al-Qura + 1 day. The lookup table reflects this.
#   3. For years beyond 2030 only Umm al-Qura + 1 estimates are available.

# (year) -> (Eid ul-Fitr date, Eid ul-Adha date)
# None for Adha pre-2016 (not yet a national holiday)
_FRONTIER_EID_LOOKUP: Dict[int, Tuple[date, Optional[date]]] = {
    2010: (date(2010, 9, 10), None),             # Adha pre-national
    2011: (date(2011, 8, 31), None),
    2012: (date(2012, 8, 20), None),
    2013: (date(2013, 8,  9), None),
    2014: (date(2014, 7, 30), None),
    2015: (date(2015, 7, 20), None),
    2016: (date(2016, 7,  7), date(2016, 9, 12)),  # Adha national from 2016
    2017: (date(2017, 6, 26), date(2017, 9,  1)),
    2018: (date(2018, 6, 16), date(2018, 8, 22)),
    2019: (date(2019, 6,  5), date(2019, 8, 12)),
    2020: (date(2020, 5, 25), date(2020, 7, 31)),
    2021: (date(2021, 5, 14), date(2021, 7, 21)),
    2022: (date(2022, 5,  2), date(2022, 7,  9)),
    2023: (date(2023, 4, 21), date(2023, 6, 28)),
    2024: (date(2024, 4, 10), date(2024, 6, 17)),
    2025: (date(2025, 3, 31), date(2025, 6,  7)),
}

# Eid ul-Adha is a national holiday only from this year
_EID_ADHA_NATIONAL_FROM: int = 2016

# The Sunday rule applies from this year: a holiday of the law's first part that
# falls on a Sunday moves to the first following day that is not a public
# holiday (sources document, section 9; the amending Act's day in 1984 was not
# found, so the year is applied whole).
_SUNDAY_RULE_FROM: int = 1984


# ---------------------------------------------------------------------------
# Holidays that did not exist for the whole simulated span
# ---------------------------------------------------------------------------
#
# Civic holidays are year-gated: each exists only from the year it was
# introduced, so ``get_holidays(1930)`` holds no civic day of a polity that did
# not exist yet, in an era this package models as pre-exchange
# (``era_profile.py``: *"Pre-1954: informal over-the-counter dealing in a
# pre-exchange frontier economy"*). The gate matters beyond the order-book path:
# ``MarketCalendar`` drives ``SettlementObligation``'s T+N business-day
# arithmetic, ``TradingSessionRules`` GTC horizons, the holiday-aware tape axis,
# and -- reachable from ``build_scenario(event_calendar=True)`` --
# ``EventCalendar.from_world``, so an ungated holiday would move settlement
# dates and put phantom entries on the calendar.
#
# Sourcing. The four days carry FME's own names. Their dates follow the public
# holidays the sources document cites (section 9); the introduction years are
# FME's approximations. They are load-bearing -- ``MarketCalendar`` drives T+N settlement arithmetic, so moving
# one moves a frozen fingerprint. What the gating models is a general property:
# a frontier market whose simulated span begins before the polity that later
# defines its holidays, so the trading calendar must change with the era rather
# than be assumed constant:
#
#   Self-Rule Day (1 Jun)   1963
#   Republic Day (12 Dec)   1963
#   Heroes' Day (20 Oct)    1963
#   Heritage Day (10 Oct)   1989 -- introduced late; note this one is absent for
#                                   most of the 1954-1989 broker-club eras, not
#                                   only the pre-exchange one.
#
# New Year, Labour Day, Christmas, Boxing Day and the Easter pair are not gated:
# they are observed in every simulated year.
_SELF_RULE_DAY_FROM: int = 1963
_REPUBLIC_DAY_FROM: int = 1963
_HEROES_DAY_FROM: int = 1963
_HERITAGE_DAY_FROM: int = 1989


def _eid_dates_from_hijridate(year: int) -> Tuple[Optional[date], Optional[date]]:
    """Compute Eid dates via hijridate (Umm al-Qura + 1 day Frontier offset).

    Returns (eid_fitr, eid_adha) for the Gregorian *year*.
    A year may have two Eid ul-Fitr occurrences (rare); returns the first.
    Returns None for a date type if hijridate is not installed.
    """
    try:
        from hijridate import Hijri, Gregorian  # type: ignore

        results: Tuple[Optional[date], Optional[date]] = (None, None)
        fitr: Optional[date] = None
        adha: Optional[date] = None

        # Hijri year roughly = Gregorian - 579; scan ±1 to catch edge cases
        for hijri_year in range(year - 580, year - 577):
            if hijri_year < 1343:
                continue
            # 1 Shawwal = Eid ul-Fitr
            candidate_fitr = Hijri(hijri_year, 10, 1).to_gregorian()
            g_fitr = date(candidate_fitr.year, candidate_fitr.month, candidate_fitr.day)
            g_fitr += timedelta(days=1)  # Frontier +1 offset
            if g_fitr.year == year and fitr is None:
                fitr = g_fitr

            # 10 Dhul-Hijja = Eid ul-Adha
            candidate_adha = Hijri(hijri_year, 12, 10).to_gregorian()
            g_adha = date(candidate_adha.year, candidate_adha.month, candidate_adha.day)
            g_adha += timedelta(days=1)
            if g_adha.year == year and adha is None:
                adha = g_adha

        return fitr, adha
    except ImportError:
        return None, None


def _frontier_eid_dates(year: int) -> Tuple[Optional[date], Optional[date]]:
    """Return (eid_fitr, eid_adha) for *year*, using lookup table or hijridate."""
    if year in _FRONTIER_EID_LOOKUP:
        return _FRONTIER_EID_LOOKUP[year]
    return _eid_dates_from_hijridate(year)


# ---------------------------------------------------------------------------
# Frontier public holidays for a given year
# ---------------------------------------------------------------------------

def frontier_public_holidays(year: int) -> List[date]:
    """
    Return the list of Frontier public holidays for *year*.

    From 1984 a holiday of the law's first part (every holiday here except Eid
    ul-Adha) that falls on a Sunday moves: the first following day that is not
    a public holiday becomes one, and the Sunday ceases to be one. Holidays are
    taken in date order, so Christmas on a Sunday moves to Tuesday 27 December,
    past Boxing Day. Before 1984 a holiday on a Sunday is not replaced.

    Eid ul-Fitr and Eid ul-Adha dates use a fixed Frontier lookup table
    for 2010-2025 and hijridate (Umm al-Qura + 1 day) for
    2026+. Eid ul-Adha is included only from 2016 onwards, when it
    became a national Frontier public holiday.

    Holidays are year-gated. Self-Rule, Republic, Heroes' (1963) and Heritage
    (1989) Days did not exist for the whole span this package simulates, so each
    is emitted only from its year -- see the constants above for the dates and
    their sourcing. All four are invented Frontier civic days.
    """
    # The law's first part: the days the Sunday rule moves.
    part_one: List[date] = [
        date(year, 1, 1),    # New Year's Day
        date(year, 5, 1),    # Labour Day
        date(year, 12, 25),  # Christmas Day
        date(year, 12, 26),  # Boxing Day
    ]
    # Fixed holidays introduced at a known date — see the constants above.
    # Gated so an early era does not observe civic days that did not exist
    # yet.
    if year >= _SELF_RULE_DAY_FROM:
        part_one.append(date(year, 6, 1))    # Self-Rule Day
    if year >= _HERITAGE_DAY_FROM:
        part_one.append(date(year, 10, 10))  # Heritage Day
    if year >= _HEROES_DAY_FROM:
        part_one.append(date(year, 10, 20))  # Heroes' Day
    if year >= _REPUBLIC_DAY_FROM:
        part_one.append(date(year, 12, 12))  # Republic Day

    # Easter-based moveable holidays (never on a Sunday)
    easter = _easter_date(year)
    part_one.append(easter - timedelta(days=2))  # Good Friday
    part_one.append(easter + timedelta(days=1))  # Easter Monday

    # Eid ul-Fitr (national holiday every year; first part)
    # Eid ul-Adha (national holiday from 2016 onwards only; second part)
    eid_fitr, eid_adha = _frontier_eid_dates(year)
    if eid_fitr is not None:
        part_one.append(eid_fitr)
    holidays: Set[date] = set(part_one)
    if eid_adha is not None and year >= _EID_ADHA_NATIONAL_FROM:
        holidays.add(eid_adha)

    if year >= _SUNDAY_RULE_FROM:
        for d in sorted(set(part_one)):
            if d.weekday() != 6:
                continue
            substitute = d + timedelta(days=1)
            while substitute in holidays:
                substitute += timedelta(days=1)
            holidays.discard(d)
            holidays.add(substitute)

    return sorted(holidays)


# ---------------------------------------------------------------------------
# MarketCalendar
# ---------------------------------------------------------------------------

class MarketCalendar:
    """
    Calendar for computing FME business days.

    Caches public holidays per year.  Can be extended with ad-hoc
    closure dates via :meth:`add_closure`.
    """

    def __init__(self):
        self._holiday_cache: dict[int, Set[date]] = {}
        self._extra_closures: Set[date] = set()

    # ---- holiday resolution ----

    def _holidays_for_year(self, year: int) -> Set[date]:
        if year not in self._holiday_cache:
            self._holiday_cache[year] = set(frontier_public_holidays(year))
        return self._holiday_cache[year]

    def is_holiday(self, d: date) -> bool:
        """Check if *d* is a Frontier public holiday or FME closure."""
        return d in self._holidays_for_year(d.year) or d in self._extra_closures

    def is_weekend(self, d: date) -> bool:
        """Saturday (5) or Sunday (6)."""
        return d.weekday() >= 5

    def is_business_day(self, d: date) -> bool:
        """True if *d* is neither a weekend nor a holiday/closure."""
        return not self.is_weekend(d) and not self.is_holiday(d)

    def add_closure(self, d: date) -> None:
        """Add a one-off FME closure (e.g. system migration)."""
        self._extra_closures.add(d)

    # ---- business-day arithmetic ----

    def add_business_days(self, start: date, n: int) -> date:
        """
        Add *n* business days to *start* (FME settlement cycle: T+3).

        Skips weekends and Frontier public holidays.

        Args:
            start: Start date (trade date)
            n: Number of business days to add

        Returns:
            Settlement date
        """
        current = start
        added = 0
        while added < n:
            current += timedelta(days=1)
            if self.is_business_day(current):
                added += 1
        return current

    def next_business_day(self, d: date) -> date:
        """Return the next business day on or after *d*."""
        while not self.is_business_day(d):
            d += timedelta(days=1)
        return d

    def previous_business_day(self, d: date) -> date:
        """Return the most recent business day on or before *d*."""
        while not self.is_business_day(d):
            d -= timedelta(days=1)
        return d

    def business_days_between(self, start: date, end: date) -> int:
        """Count business days between *start* (exclusive) and *end* (inclusive)."""
        count = 0
        current = start + timedelta(days=1)
        while current <= end:
            if self.is_business_day(current):
                count += 1
            current += timedelta(days=1)
        return count

    def settlement_date(self, trade_date: date, cycle: int = 3) -> date:
        """
        Compute settlement date for a trade (T+*cycle*).

        Default cycle is T+3.

        Args:
            trade_date: The date the trade was executed
            cycle: Number of business days for settlement

        Returns:
            The settlement date
        """
        return self.add_business_days(trade_date, cycle)

    def get_holidays(self, year: int) -> List[date]:
        """Return sorted list of holidays for *year*."""
        return sorted(self._holidays_for_year(year) | self._extra_closures)
