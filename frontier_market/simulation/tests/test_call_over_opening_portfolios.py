"""Call-over seats start with opening portfolios (``build_scenario``).

The call-over clears a batch cross among the seats, and nobody may short before
the lending market exists. The exchange had no jobber or specialist (sources
document, section 10.1), so every seat in a call-over era starts holding half
its capital (stylized) in the names it trades, settled at the opening price,
with its equity unchanged. Later eras start in cash, since orders there fill
against the tape.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.simulation.scenario import (
    _CALL_OVER_OPENING_PORTFOLIO_PCT,
    build_scenario,
)


def _opening(start: date):
    sc = build_scenario(seed=2, n_days=20, n_securities=30, start_date=start)
    px = {t: bars[0].close for t, bars in sc.world.prices.items()}
    return sc, px


@pytest.mark.unit
def test_call_over_seats_hold_half_their_capital_and_keep_their_equity():
    sc, px = _opening(date(1985, 3, 4))
    assert sc.participants
    for p in sc.participants:
        a = p.account
        invested = sum(q * px[t] for t, q in a.holdings.items())
        assert a.equity(px) == pytest.approx(a.initial_cash)
        assert invested / a.initial_cash == pytest.approx(
            _CALL_OVER_OPENING_PORTFOLIO_PCT, abs=0.01
        )
        assert a.settled_holdings == a.holdings      # predates the run: settled


@pytest.mark.unit
def test_later_eras_start_in_cash():
    sc, _px = _opening(date(2024, 3, 4))
    assert all(not p.account.holdings for p in sc.participants)


@pytest.mark.unit
def test_without_era_aware_rules_no_portfolio_is_endowed():
    sc = build_scenario(seed=2, n_days=20, n_securities=30,
                        start_date=date(1985, 3, 4), era_aware=False)
    assert all(not p.account.holdings for p in sc.participants)
