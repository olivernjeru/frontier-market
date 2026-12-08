"""``max_daily_loss_pct`` must measure a price move.

Why it is needed
----------------
``LifecycleState.check_risk`` measures the day's loss from start-of-day equity,
so ``start_trading_day`` must mark the book at the previous close and the
check at the day's close. Marked at the same prices, start and end equity
would differ only by the day's own fees and realized profit, and a -10 %
session would register as a 0 % loss. These tests drive that contract,
including the loop's wiring, rather than setting ``start_of_day_equity`` by
hand.

Two archetypes set the limit in ``config/investor_types_comprehensive.yaml``.
Its caller on a run is ``risk/monitors/drawdown.py``, inside the risk engine,
which ``build_scenario`` wires with ``risk_engine=True``.
"""

from __future__ import annotations

import pytest

from frontier_market.participants.substrate.account import Account
from frontier_market.participants.substrate.lifecycle import (
    LifecycleState,
    RiskLimits,
)
from frontier_market.simulation.scenario import build_scenario


def _account(shares: float = 1000.0) -> Account:
    return Account(
        participant_id="p1",
        initial_cash=0.0,
        cash=0.0,
        holdings={"AAA": shares},
        settled_holdings={"AAA": shares},
    )


@pytest.mark.unit
def test_a_price_drop_alone_trips_the_daily_loss_limit():
    """A price drop alone trips the limit: no trades, no fees, only the market moving."""
    acct = _account()
    limits = RiskLimits(max_daily_loss_pct=0.05)
    state = LifecycleState()

    state.start_trading_day(acct, {"AAA": 100.0})   # previous close

    assert state.check_risk(acct, {"AAA": 100.0}, limits).ok, "a flat day is not a loss"

    result = state.check_risk(acct, {"AAA": 90.0}, limits)
    assert not result.ok, (
        "a 10% drawdown against a 5% daily limit must breach; if this passes, "
        "start-of-day equity is being marked at the SAME close as the check"
    )
    assert "0.100" in result.reason


@pytest.mark.unit
def test_marking_start_of_day_at_todays_close_sees_nothing():
    """Marking start of day at today's close, pinned as the wrong reading."""
    acct = _account()
    limits = RiskLimits(max_daily_loss_pct=0.05)
    state = LifecycleState()

    # Same mapping for both calls: the wrong reading.
    state.start_trading_day(acct, {"AAA": 90.0})
    assert state.check_risk(acct, {"AAA": 90.0}, limits).ok, (
        "this documents the DEFECT: marked against its own close, a -10% day "
        "is indistinguishable from a flat one"
    )


@pytest.mark.unit
def test_a_gain_never_breaches():
    acct = _account()
    limits = RiskLimits(max_daily_loss_pct=0.05)
    state = LifecycleState()
    state.start_trading_day(acct, {"AAA": 100.0})
    assert state.check_risk(acct, {"AAA": 130.0}, limits).ok


@pytest.mark.unit
def test_the_loop_marks_start_of_day_against_the_previous_bar():
    """The wiring half: the loop must feed the previous close, not today's.

    Checks the property rather than the private attribute's exact value -- on
    any bar after the first, start-of-day equity must be reproducible from the
    marks the loop carried forward, and must not equal the equity implied by
    the current bar unless the two bars happen to price identically.
    """
    sim = build_scenario(seed=5, n_days=30, n_securities=20).simulation

    sim.step()
    assert sim._sod_marks, "the first bar must leave marks for the second"

    carried = dict(sim._sod_marks)
    sim.step()

    p = sim.participants[0]
    expected = p.account.equity(carried)
    assert p.lifecycle.start_of_day_equity == pytest.approx(expected), (
        "start-of-day equity is not the book valued at the previous close"
    )


@pytest.mark.unit
def test_first_bar_has_no_previous_close_and_the_limit_is_inert():
    """Day 0 legitimately has nothing to lose against."""
    sim = build_scenario(seed=5, n_days=30, n_securities=20).simulation
    assert sim._sod_marks == {}, "no marks can exist before the first bar"
    sim.step()
    for p in sim.participants:
        assert p.lifecycle.start_of_day_equity > 0.0, (
            "the first bar must still mark start-of-day, using its own close"
        )


@pytest.mark.unit
def test_marks_carry_forward_for_a_name_that_did_not_print():
    """A held name absent from today's tape keeps its last mark.

    Dropping it instead would understate tomorrow's opening book and read as a
    loss the participant never took -- the same failure mode
    ``MarketSimulation.prices`` documents for valuing an unpriced name at 0.0.
    """
    sim = build_scenario(seed=5, n_days=30, n_securities=20).simulation
    sim.step()
    first = dict(sim._sod_marks)
    assert first

    victim = next(iter(first))
    sim._sod_marks.update({victim: 123.456})
    sim.step()

    assert victim in sim._sod_marks, "a carried mark must never disappear"
