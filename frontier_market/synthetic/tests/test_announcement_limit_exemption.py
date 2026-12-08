"""Rule 5.10.5(i) in the generator: no daily limit in an issuer's announcement
session.

The daily path clamps each move to 10 % of the previous close, as the normal
board's limit does, except on the days the issuer itself announces (its
firm-scope news). A market-wide jump the same size stays clamped.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.synthetic.news import NewsImpactPath
from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import SyntheticSecuritiesFactory

_N = 20
_DAY = 8


def _impact(ticker: str, issuer_day: bool) -> NewsImpactPath:
    jump = [0.0] * _N
    jump[_DAY] = math.log(1.35)                    # a 35 % jump
    return NewsImpactPath(
        n_days=_N, drift_add={ticker: [0.0] * _N}, vol_mult={ticker: [1.0] * _N},
        jump={ticker: jump},
        issuer_event_days={ticker: frozenset({_DAY})} if issuer_day else {},
    )


def _move(issuer_day: bool) -> float:
    sec = SyntheticSecuritiesFactory(seed=3).generate(1)[0]
    bars = PriceSimulator(seed=3).simulate(
        [sec], n_days=_N, start_date=date(2024, 1, 2),
        news_impact=_impact(sec.ticker, issuer_day),
    )[sec.ticker]
    return bars[_DAY].close / bars[_DAY - 1].close - 1.0


@pytest.mark.unit
def test_the_issuers_announcement_day_has_no_limit():
    assert _move(issuer_day=True) > 0.20


@pytest.mark.unit
def test_the_same_jump_without_an_announcement_is_clamped():
    assert _move(issuer_day=False) == pytest.approx(0.10, abs=1e-9)


@pytest.mark.unit
def test_firm_news_marks_its_issuers_days():
    from frontier_market.synthetic.news import (
        NewsEvent, compute_news_impacts,
    )

    secs = SyntheticSecuritiesFactory(seed=3).generate(3)
    dates = [date(2024, 1, d) for d in (2, 3, 4, 5, 8)]
    firm = NewsEvent(
        event_id="e1", date=date(2024, 1, 4), scope="firm", kind="earnings_fy",
        surprise=0.0, drift_shift=0.0, vol_mult=1.0, jump=0.0, decay_days=1,
        headline="results", ticker=secs[0].ticker,
    )
    impacts = compute_news_impacts([firm], secs, dates)
    assert impacts.is_issuer_event_day(secs[0].ticker, 2)
    assert not impacts.is_issuer_event_day(secs[1].ticker, 2)
