"""
Unified Trading-Day Axis
========================

One date axis for every synthetic generator. ``trading_days()`` is weekday-
and holiday-aware, built on the same :class:`MarketCalendar` as settlement,
and shared by prices, bank and intraday generation when
``SyntheticMarket.generate(holiday_aware_dates=True)``.

The default (``holiday_aware_dates=False``) keeps each generator's own axis:
the daily price simulator and the intraday path skip weekends only, while the
central bank advances consecutive calendar days (weekends included). None of
them consults the holiday calendar that settlement uses, so the axes can
disagree on weekends and holidays. Turning the flag on changes every
generated series.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import List, Optional

from ..core.regulatory.calendar import MarketCalendar


def trading_days(
    start_date: date,
    n_days: int,
    calendar: Optional[MarketCalendar] = None,
) -> List[date]:
    """``n_days`` consecutive FME business days starting on/after ``start_date``.

    Skips weekends and Frontier public holidays (plus any ad-hoc closures
    registered on ``calendar`` via ``add_closure``). The first entry is
    ``start_date`` itself when it is a business day, else the next one.
    """
    if n_days < 0:
        raise ValueError(f"n_days must be non-negative, got {n_days}")
    cal = calendar or MarketCalendar()
    out: List[date] = []
    d = start_date
    while len(out) < n_days:
        if cal.is_business_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


__all__ = ["trading_days"]
