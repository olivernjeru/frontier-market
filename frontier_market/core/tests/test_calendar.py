"""
Tests for FME Holiday Calendar & Business Day Calculator.

Validates:
- Frontier public holiday generation (fixed + movable)
- Sunday-Monday observed rule
- Easter computation (Anonymous Gregorian algorithm)
- Business day detection (weekends, holidays, closures)
- Business day arithmetic (add_business_days, next/previous)
- Settlement date calculation (T+3)
- business_days_between counting
- Extra closure handling
- Holiday caching
"""

from __future__ import annotations

import pytest
from datetime import date, timedelta

from frontier_market.core.regulatory.calendar import (
    MarketCalendar,
    frontier_public_holidays,
    _easter_date,
)


class TestEasterDate:
    """Verify the Anonymous Gregorian Easter algorithm."""

    @pytest.mark.parametrize(
        "year,expected",
        [
            (2020, date(2020, 4, 12)),
            (2021, date(2021, 4, 4)),
            (2022, date(2022, 4, 17)),
            (2023, date(2023, 4, 9)),
            (2024, date(2024, 3, 31)),
            (2025, date(2025, 4, 20)),
            (2026, date(2026, 4, 5)),
        ],
    )
    def test_known_easter_dates(self, year, expected):
        assert _easter_date(year) == expected


class TestFrontierPublicHolidays:
    """Validate public holiday generation."""

    def test_fixed_holidays_present(self):
        holidays = frontier_public_holidays(2025)
        fixed = [
            date(2025, 1, 1),   # New Year
            date(2025, 5, 1),   # Labour Day
            date(2025, 6, 2),   # Self-Rule Day (1 June 2025 is a Sunday)
            date(2025, 10, 10), # Heritage Day
            date(2025, 10, 20), # Heroes' Day
            date(2025, 12, 12), # Republic Day
            date(2025, 12, 25), # Christmas
            date(2025, 12, 26), # Boxing Day
        ]
        for h in fixed:
            assert h in holidays, f"{h} missing from 2025 holidays"

    def test_easter_based_holidays(self):
        holidays = frontier_public_holidays(2025)
        # Easter 2025 = April 20
        assert date(2025, 4, 18) in holidays  # Good Friday
        assert date(2025, 4, 21) in holidays  # Easter Monday

    def test_sunday_observed_monday(self):
        # 2023: Jan 1 is a Sunday -> Monday Jan 2 is the holiday instead, and
        # the Sunday ceases to be one (the holiday law's section 4)
        holidays = frontier_public_holidays(2023)
        assert date(2023, 1, 1) not in holidays
        assert date(2023, 1, 2) in holidays

    def test_christmas_on_a_sunday_moves_past_boxing_day(self):
        # The first following day that is not a public holiday: Tuesday 27.
        for year in (1988, 1994, 2005, 2011, 2016, 2022):
            holidays = frontier_public_holidays(year)
            assert date(year, 12, 25) not in holidays
            assert date(year, 12, 26) in holidays and date(year, 12, 27) in holidays

    def test_no_sunday_rule_before_1984(self):
        # Christmas 1983 is a Sunday: before the rule, no day replaces it.
        holidays = frontier_public_holidays(1983)
        assert date(1983, 12, 25) in holidays
        assert date(1983, 12, 27) not in holidays

    def test_eid_ul_adha_does_not_move(self):
        # A second-part day: the Sunday rule does not cover it.
        from frontier_market.core.regulatory.calendar import (
            _frontier_eid_dates,
        )
        sundays = 0
        for year in range(2016, 2040):
            _, adha = _frontier_eid_dates(year)
            if adha is not None and adha.weekday() == 6:
                sundays += 1
                assert adha in frontier_public_holidays(year), year
        assert sundays > 0, "no Sunday Eid ul-Adha in the range; the test is vacuous"

    def test_holidays_sorted_and_unique(self):
        holidays = frontier_public_holidays(2025)
        assert holidays == sorted(holidays)
        assert len(holidays) == len(set(holidays))

    def test_minimum_holiday_count(self):
        # At least 10 holidays per year (8 fixed + 2 Easter-based)
        for year in range(2020, 2030):
            holidays = frontier_public_holidays(year)
            assert len(holidays) >= 10, f"Year {year} has only {len(holidays)} holidays"


class TestFMECalendar:
    """Test the MarketCalendar class."""

    @pytest.fixture
    def cal(self):
        return MarketCalendar()

    # ---- is_weekend ----

    def test_saturday_is_weekend(self, cal):
        assert cal.is_weekend(date(2025, 1, 4))  # Saturday

    def test_sunday_is_weekend(self, cal):
        assert cal.is_weekend(date(2025, 1, 5))  # Sunday

    def test_monday_not_weekend(self, cal):
        assert not cal.is_weekend(date(2025, 1, 6))  # Monday

    # ---- is_holiday ----

    def test_christmas_is_holiday(self, cal):
        assert cal.is_holiday(date(2025, 12, 25))

    def test_regular_weekday_not_holiday(self, cal):
        assert not cal.is_holiday(date(2025, 3, 3))

    # ---- is_business_day ----

    def test_weekday_non_holiday_is_business_day(self, cal):
        assert cal.is_business_day(date(2025, 3, 3))  # Monday

    def test_saturday_not_business_day(self, cal):
        assert not cal.is_business_day(date(2025, 1, 4))

    def test_holiday_not_business_day(self, cal):
        assert not cal.is_business_day(date(2025, 12, 25))

    # ---- add_closure ----

    def test_add_closure_makes_non_business_day(self, cal):
        d = date(2025, 3, 3)  # Monday, not a holiday
        assert cal.is_business_day(d)
        cal.add_closure(d)
        assert not cal.is_business_day(d)

    def test_closure_appears_in_get_holidays(self, cal):
        d = date(2025, 7, 15)
        cal.add_closure(d)
        holidays = cal.get_holidays(2025)
        assert d in holidays

    # ---- add_business_days ----

    def test_add_business_days_simple(self, cal):
        # Wednesday Jan 8 + 3 business days = Monday Jan 13
        result = cal.add_business_days(date(2025, 1, 8), 3)
        assert result == date(2025, 1, 13)

    def test_add_business_days_spans_weekend(self, cal):
        # Thursday Jan 2 + 3 business days = Tue Jan 7
        result = cal.add_business_days(date(2025, 1, 2), 3)
        assert result == date(2025, 1, 7)

    def test_add_business_days_zero(self, cal):
        # 0 business days = same date
        result = cal.add_business_days(date(2025, 1, 6), 0)
        assert result == date(2025, 1, 6)

    def test_settlement_date_t_plus_3(self, cal):
        # Friday Jan 3, 2025 + T+3 = Wed Jan 8
        result = cal.settlement_date(date(2025, 1, 3))
        assert result == date(2025, 1, 8)

    def test_settlement_date_custom_cycle(self, cal):
        result = cal.settlement_date(date(2025, 1, 6), cycle=1)
        assert result == date(2025, 1, 7)

    def test_settlement_skips_holiday(self, cal):
        # Trade on April 16, 2025 (Wed). Easter Friday=Apr 18, Easter Monday=Apr 21.
        # T+3 counting: Apr 17 (1), Apr 22 (2, skips 18,19,20,21), Apr 23 (3)
        result = cal.settlement_date(date(2025, 4, 16))
        assert result == date(2025, 4, 23)

    # ---- next_business_day / previous_business_day ----

    def test_next_business_day_on_business_day(self, cal):
        d = date(2025, 1, 6)  # Monday
        assert cal.next_business_day(d) == d

    def test_next_business_day_on_saturday(self, cal):
        assert cal.next_business_day(date(2025, 1, 4)) == date(2025, 1, 6)

    def test_previous_business_day_on_business_day(self, cal):
        d = date(2025, 1, 6)  # Monday
        assert cal.previous_business_day(d) == d

    def test_previous_business_day_on_sunday(self, cal):
        assert cal.previous_business_day(date(2025, 1, 5)) == date(2025, 1, 3)

    # ---- business_days_between ----

    def test_business_days_between_same_day(self, cal):
        assert cal.business_days_between(date(2025, 1, 6), date(2025, 1, 6)) == 0

    def test_business_days_between_one_week(self, cal):
        # Mon to Fri = 4 business days (Tue,Wed,Thu,Fri)
        result = cal.business_days_between(date(2025, 1, 6), date(2025, 1, 10))
        assert result == 4

    def test_business_days_between_spans_weekend(self, cal):
        # Fri Jan 3 to Mon Jan 6 = 1 business day (Mon)
        result = cal.business_days_between(date(2025, 1, 3), date(2025, 1, 6))
        assert result == 1

    # ---- get_holidays ----

    def test_get_holidays_returns_sorted_list(self, cal):
        holidays = cal.get_holidays(2025)
        assert holidays == sorted(holidays)
        assert len(holidays) >= 10

    # ---- holiday cache ----

    def test_holiday_cache_reuse(self, cal):
        h1 = cal.get_holidays(2025)
        h2 = cal.get_holidays(2025)
        assert h1 == h2

    # ---- year boundary ----

    def test_settlement_across_year_boundary(self, cal):
        # Dec 30, 2025 (Tue) + T+3: Dec 31 (1), Jan 2 (2, skip Jan 1), Jan 5 (3, skip Sat/Sun)
        result = cal.settlement_date(date(2025, 12, 30))
        assert result == date(2026, 1, 5)


# =============================================================================
# Anachronistic holidays
# =============================================================================


class TestHolidaysDidNotAlwaysExist:
    """A 1930 run must not observe civic days of a polity that did not exist.

    ``frontier_public_holidays`` year-gates every civic holiday, so
    ``get_holidays(1930)`` contains none of **1930-06-01** (Self-Rule),
    **1930-10-10** (Heritage), **1930-10-20** (Heroes') or **1930-12-12**
    (Republic) -- in an era ``era_profile.py`` labels pre-exchange.

    Not confined to a dormant path: ``MarketCalendar`` drives settlement's T+N
    business-day arithmetic, GTC horizons, the holiday-aware tape axis, and
    ``EventCalendar.from_world`` -- which is reachable from
    ``build_scenario(event_calendar=True)``.
    """

    @pytest.fixture
    def cal(self):
        return MarketCalendar()

    #: (month, day, first year observed). Sourced in ``calendar.py``.
    GATED = [(6, 1, 1963), (10, 20, 1963), (12, 12, 1963), (10, 10, 1989)]

    @pytest.mark.parametrize("month,day,first_year", GATED)
    def test_absent_before_its_introduction(self, cal, month, day, first_year):
        for year in (1930, first_year - 1):
            assert date(year, month, day) not in cal.get_holidays(year), (
                f"{year}-{month:02d}-{day:02d} was observed {first_year - year} "
                f"years before it existed"
            )

    @pytest.mark.parametrize("month,day,first_year", GATED)
    def test_present_from_its_introduction(self, cal, month, day, first_year):
        """The other half: gating must not delete the holiday outright."""
        observed = cal.get_holidays(first_year)
        assert date(first_year, month, day) in observed
        # From 1984 a holiday on a Sunday moves to the next free weekday.
        on_2024 = date(2024, month, day)
        expected = on_2024 + timedelta(days=1) if on_2024.weekday() == 6 else on_2024
        assert expected in cal.get_holidays(2024)

    def test_the_ungated_holidays_are_observed_throughout(self, cal):
        """New Year, Labour Day, Christmas and Boxing Day predate the modern
        state and are not gated."""
        for year in (1930, 1963, 2024):
            observed = cal.get_holidays(year)
            for month, day in ((1, 1), (5, 1), (12, 25), (12, 26)):
                assert date(year, month, day) in observed, (
                    f"{year}-{month:02d}-{day:02d} went missing"
                )

    def test_easter_is_observed_throughout(self, cal):
        """Movable, so it needs its own check that gating did not catch it."""
        for year in (1930, 2024):
            assert any(d.month in (3, 4) for d in cal.get_holidays(year))

    def test_the_modern_era_is_unchanged(self, cal):
        """The control. 2024 is the era everything is tested in: 12 holidays
        (Heroes' Day, Sunday 20 October, moves to Monday 21 October)."""
        assert len(cal.get_holidays(2024)) == 12
        assert date(2024, 10, 21) in cal.get_holidays(2024)

    def test_settlement_arithmetic_stops_skipping_phantom_days(self, cal):
        """The consequence that actually reached a run.

        1930-06-02 is a Monday. With a phantom Self-Rule Day on Sunday
        1930-06-01, the Sunday->Monday observed rule made the Monday a holiday
        too, so T+1 from Friday 1930-05-30 skipped it.
        """
        assert cal.is_business_day(date(1930, 6, 2))
        assert cal.add_business_days(date(1930, 5, 30), 1) == date(1930, 6, 2)
