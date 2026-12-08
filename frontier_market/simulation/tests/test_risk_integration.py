"""
Risk engine <-> MarketSimulation integration.

Confirms the opt-in wiring: OFF / no-engine is bit-identical, an AUTONOMOUS engine
runs deterministically, a market-wide crash halts the run, and the risk ledger is
captured by snapshot/restore.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.simulation.backtest import run_counterfactual_backtest
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.replay import counterfactual
from frontier_market.simulation.snapshot import snapshot, restore
from frontier_market.simulation.tape import PriceTape
from frontier_market.participants.behaviors import get_behavior
from frontier_market.risk import (
    AgentChannel,
    CallbackChannel,
    RiskConfig,
    RiskEngine,
    RiskMode,
)


def test_off_engine_is_bit_identical(tape, roster_factory):
    base = MarketSimulation(tape, roster_factory(), seed=7).run()
    off = MarketSimulation(
        tape, roster_factory(), seed=7,
        risk_engine=RiskEngine(RiskConfig(mode=RiskMode.OFF)),
    ).run()
    assert base.steps == off.steps
    assert base.final_equity == off.final_equity


def test_autonomous_engine_is_deterministic(tape, roster_factory):
    r1 = MarketSimulation(
        tape, roster_factory(), seed=7,
        risk_engine=RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS)),
    ).run()
    r2 = MarketSimulation(
        tape, roster_factory(), seed=7,
        risk_engine=RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS)),
    ).run()
    assert r1.final_equity == r2.final_equity


def _crash_tape() -> PriceTape:
    n = 6
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    # ~12% single-day index drop on bar 3 (102 -> 90) trips the 5% market halt.
    closes = {"MZIM": [100.0, 101.0, 102.0, 90.0, 89.0, 88.0]}
    volumes = {"MZIM": [1_000_000.0] * n}
    return PriceTape(dates=dates, closes=closes, volumes=volumes)


def test_market_crash_halts_run(roster_factory):
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    sim = MarketSimulation(_crash_tape(), roster_factory(), seed=7, risk_engine=eng)
    result = sim.run()
    assert sim.halted
    assert result.reason == "terminal_halt"
    assert eng.state.market_halted
    assert result.steps < len(_crash_tape())  # stopped before the horizon


def test_snapshot_round_trips_risk_state(tape, roster_factory):
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    sim = MarketSimulation(tape, roster_factory(), seed=7, risk_engine=eng)
    sim.step()
    sim.step()
    eng.state.freeze("retail_1", "manual")
    snap = snapshot(sim)
    assert snap["risk"] is not None

    eng2 = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    sim2 = MarketSimulation(tape, roster_factory(), seed=7, risk_engine=eng2)
    restore(sim2, snap)
    assert eng2.is_frozen("retail_1")


def test_counterfactual_refuses_live_supervised_engine(tape, roster_factory):
    live = RiskEngine(RiskConfig(mode=RiskMode.SUPERVISED),
                      channel=AgentChannel(lambda m, c: "approve"))
    with pytest.raises(ValueError, match="replay-safe risk engine"):
        counterfactual(tape, roster_factory, "retail_1", get_behavior("buy_hold"),
                       seed=7, risk_engine=live)


def test_backtest_counterfactual_refuses_live_supervised_engine(tape, roster_factory):
    """The backtest's counterfactual shares counterfactual()'s guard."""
    live = RiskEngine(RiskConfig(mode=RiskMode.SUPERVISED),
                      channel=AgentChannel(lambda m, c: "approve"))
    with pytest.raises(ValueError, match="replay-safe risk engine"):
        run_counterfactual_backtest(tape, roster_factory, "retail_1",
                                    get_behavior("buy_hold"), risk_engine=live)


def test_counterfactual_allows_replay_safe_engine(tape, roster_factory):
    safe = RiskEngine(RiskConfig(mode=RiskMode.SUPERVISED),
                      channel=CallbackChannel(lambda m, c: "approve"))  # deterministic
    sim, result = counterfactual(tape, roster_factory, "retail_1",
                                 get_behavior("buy_hold"), seed=7, risk_engine=safe)
    assert result.steps > 0
