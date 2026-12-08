"""Tests for the MarketSimulation loop: stepping, termination, settlement."""

from __future__ import annotations

import pytest

from frontier_market.simulation.loop import (
    MarketSimulation,
    TerminationConfig,
)


def test_step_advances_index(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=1)
    assert sim.current_index == 0
    assert sim.step() is True
    assert sim.current_index == 1


def test_run_terminates_at_horizon(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=1)
    result = sim.run()
    assert result.reason == "horizon_exhausted"
    assert result.steps == len(tape)
    assert sim.at_end


def test_max_steps_caps_run(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=1)
    result = sim.run(max_steps=5)
    assert result.steps == 5
    assert sim.current_index == 5


def test_settlement_clears_through_loop(tape, roster_factory):
    # crowdfunding (buy_hold) buys on day 0; after T+3 it has settled shares.
    sim = MarketSimulation(tape, roster_factory(), seed=1)
    sim.run(max_steps=6)
    crowd = sim._by_id["crowd_1"]
    assert any(v > 0 for v in crowd.account.holdings.values())
    assert any(v > 0 for v in crowd.account.settled_holdings.values())


def test_all_bankrupt_termination():
    from datetime import date, timedelta
    from frontier_market.simulation.tape import PriceTape
    from frontier_market.participants.registry import ParticipantRegistry

    # Crashing tape; tiny capital -> bankruptcy termination path is reachable.
    n = 30
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    closes = {"MZIM": [100.0 * (0.8 ** i) for i in range(n)]}
    tape = PriceTape(dates=dates, closes=closes, volumes={"MZIM": [1e6] * n})
    reg = ParticipantRegistry()
    parts = [reg.build_participant("c_1", "crowdfunding_investor", capital=100_000)]
    sim = MarketSimulation(
        tape, parts, seed=1, termination=TerminationConfig(bankruptcy_equity_fraction=0.5)
    )
    result = sim.run()
    # Either bankrupts out or exhausts horizon, but must terminate cleanly.
    assert result.reason in ("all_bankrupt", "horizon_exhausted")


def test_default_window_lets_balanced_style_enter():
    # The balanced (hnwi) 63-day trend signal needs 64 observations, so the
    # default history window must hold at least 64, or hnwi never opens a
    # position through the loop.
    from datetime import date, timedelta
    from frontier_market.simulation.tape import PriceTape
    from frontier_market.participants.registry import ParticipantRegistry

    n = 75
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    tickers = [f"T{i:02d}" for i in range(5)]
    closes = {t: [50.0 * (1.002 ** i) for i in range(n)] for t in tickers}
    tape = PriceTape(
        dates=dates, closes=closes, volumes={t: [1e7] * n for t in tickers}
    )
    reg = ParticipantRegistry()
    hnwi = reg.build_participant("h_1", "hnwi")
    MarketSimulation(tape, [hnwi], seed=1).run()
    assert any(q > 0 for q in hnwi.account.holdings.values()), (
        "hnwi (balanced) must enter once 64 bars of history exist"
    )


def test_a_roster_that_repeats_an_id_is_refused(tape, registry):
    """The loop keys each participant's state by id, so a roster that repeats
    one is refused at construction, with every repeated id named."""
    roster = [
        registry.build_participant("dup", "retail", capital=1_000_000),
        registry.build_participant("solo", "retail", capital=1_000_000),
        registry.build_participant("dup", "institutional", capital=50_000_000),
        registry.build_participant("pair", "retail", capital=1_000_000),
        registry.build_participant("pair", "hnwi", capital=5_000_000),
    ]
    with pytest.raises(
        ValueError,
        match=r"duplicated: 'dup' \(2 participants\), 'pair' \(2 participants\)$",
    ):
        MarketSimulation(tape, roster)


def test_events_recorded(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=1)
    sim.run()
    assert sim.event_log.count() > 0
    # Open/close per day at minimum.
    from frontier_market.infrastructure.event_store import EventType
    opens = sim.event_log.of_type(EventType.MARKET_OPENED)
    assert len(opens) == len(tape)
