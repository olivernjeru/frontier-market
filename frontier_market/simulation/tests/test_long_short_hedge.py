"""Integration: the market-neutral long/short hedge reduces drawdown.

Same ``long_short_fund`` behavior and tape, run two ways:
- Hedged: with an SLB market, so the short leg materializes (long winners,
  short losers).
- Control: with no SLB market, so the short leg is dropped at fill and the book
  is long-only.

On a dispersed market crash the shorts profit and cushion the long losses, so
the hedged book draws down less. Also verifies covered-short borrow fees accrue.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.core.slb import SLBMarket
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.tape import PriceTape

# Index-20-eligible names so the SLB market lends them.
TICKERS = ["MZIM", "KIBE", "RAFA", "SAFI", "TUZO", "BIDI"]


@pytest.fixture
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _dispersed_crash_tape(n: int = 40, crash_at: int = 25) -> PriceTape:
    dates = [date(2024, 6, 3) + timedelta(days=i) for i in range(n)]
    closes = {}
    for i, t in enumerate(TICKERS):
        winner = i < len(TICKERS) // 2          # first half = winners (longed)
        s = [100.0]
        for d in range(1, n):
            if d < crash_at:
                r = 0.006 if winner else 0.001   # winners lead, losers lag
            else:
                r = -0.010 if winner else -0.025  # crash; losers fall hardest
            s.append(s[-1] * (1.0 + r))
        closes[t] = s
    return PriceTape(dates=dates, closes=closes,
                     volumes={t: [5_000_000.0] * n for t in TICKERS})


def _slb() -> SLBMarket:
    return SLBMarket(eligible_tickers=set(TICKERS),
                     shares_issued={t: 1_000_000_000 for t in TICKERS})


def _run_track(tape, participant, slb):
    sim = MarketSimulation(
        tape, [participant], seed=1, slb_market=slb, record_events=False,
        tier_map={t: "TIER_1" for t in TICKERS},
    )
    peak = participant.account.equity(tape.prices_at(0))
    max_dd = 0.0
    while not sim.is_terminal():
        if not sim.step():
            break
        eq = participant.account.equity(sim.prices())
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
    return max_dd


def test_long_short_hedge_reduces_drawdown(registry):
    tape = _dispersed_crash_tape()
    hedged = registry.build_participant("ls_h", "long_short_fund", capital=3_000_000_000.0)
    control = registry.build_participant("ls_c", "long_short_fund", capital=3_000_000_000.0)

    dd_hedged = _run_track(tape, hedged, slb=_slb())
    dd_control = _run_track(tape, control, slb=None)   # no SLB -> long-only

    # The hedged book actually shorts; the control is long-only.
    assert any(q < 0 for q in hedged.account.holdings.values()), "hedged book has shorts"
    assert all(q >= 0 for q in control.account.holdings.values()), "control is long-only"
    # Covered-short borrow fees accrued on the hedged book.
    assert hedged.account.cumulative_fees > 0
    # The hedge cushions the crash: smaller peak-to-trough drawdown.
    assert dd_hedged < dd_control, (dd_hedged, dd_control)
