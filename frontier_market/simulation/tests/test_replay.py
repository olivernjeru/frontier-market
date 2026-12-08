"""Tests for deterministic replay, counterfactual replay, and fast-forward."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.core.regulatory.era_profile import (
    CONTINUOUS_TRADING_FROM,
)
from frontier_market.simulation.backtest import run_counterfactual_backtest
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.replay import simulate, counterfactual
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.snapshot import snapshot, restore
from frontier_market.simulation.tape import PriceTape
from frontier_market.participants.behaviors import get_behavior
from frontier_market.participants.behaviors.base import buy


def _weekdays_from(first: date, n: int = 3) -> PriceTape:
    """A flat tape on the ``n`` weekdays from ``first``."""
    days, d = [], first
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    tickers = ("MZIM", "KIBE", "RAFA")
    return PriceTape(
        dates=days,
        closes={t: [10.0] * n for t in tickers},
        volumes={t: [5_000_000.0] * n for t in tickers},
    )


def test_deterministic_replay(tape, roster_factory):
    _, r1 = simulate(tape, roster_factory, seed=7)
    _, r2 = simulate(tape, roster_factory, seed=7)
    assert r1.final_equity == r2.final_equity


def test_snapshot_restore_roundtrip(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=7)
    sim.run(max_steps=8)
    snap = snapshot(sim)

    sim.run()  # baseline continuation to end
    baseline = {p.participant_id: round(p.equity(sim.prices()), 6) for p in sim.participants}

    restore(sim, snap)
    sim.run()  # restored continuation
    restored = {p.participant_id: round(p.equity(sim.prices()), 6) for p in sim.participants}
    assert baseline == restored


def _events(sim):
    """The run's event log in full: ids, sequence numbers, types, timestamps,
    payloads and hashes."""
    return [e.to_dict() for e in sim.event_log.events()]


def test_a_restore_into_the_same_simulation_replaces_its_event_log(tape, roster_factory):
    """Restoring a snapshot into the simulation that took it puts the log back
    as it was at the snapshot, and running on records the uninterrupted run's
    events, the same ids and sequence numbers included."""
    ref = MarketSimulation(tape, roster_factory(), seed=7)
    ref.run()
    sim = MarketSimulation(tape, roster_factory(), seed=7)
    sim.run(max_steps=8)
    at_snapshot = _events(sim)
    snap = snapshot(sim)
    sim.run()
    restore(sim, snap)
    assert _events(sim) == at_snapshot
    sim.run()
    assert len(_events(ref)) > len(at_snapshot) > 0
    assert _events(sim) == _events(ref)


def test_a_branch_restored_into_a_shared_store_is_refused(tape, roster_factory):
    """A snapshot restored into a simulation whose store already holds the
    snapshot's run, recorded by another log, would replace that run's events:
    the restore is refused and changes neither simulation."""
    from frontier_market.infrastructure.event_store import EventStore
    from frontier_market.simulation.events import EventLog

    store = EventStore()
    source = MarketSimulation(tape, roster_factory(), seed=7,
                              event_log=EventLog(store=store, run_id="source"))
    for _ in range(3):
        source.step()
    snap = snapshot(source)
    for _ in range(3):
        source.step()
    before = _events(source)
    branch = MarketSimulation(tape, roster_factory(), seed=7,
                              event_log=EventLog(store=store, run_id="branch"))
    with pytest.raises(ValueError, match="already records in this log's store"):
        restore(branch, snap)
    assert before and _events(source) == before
    assert branch.current_index == 0 and branch.event_log.run_id == "branch"


def test_a_restore_from_another_run_replaces_the_log_it_had(tape, roster_factory):
    """A simulation that recorded its own days and is then restored from
    another seed's snapshot keeps none of its own events, takes the snapshot's
    run id, and runs on as the snapshot's run did, ids included."""
    ref = MarketSimulation(tape, roster_factory(), seed=7)
    ref.run()
    source = MarketSimulation(tape, roster_factory(), seed=7)
    for _ in range(8):
        source.step()
    other = MarketSimulation(tape, roster_factory(), seed=3)
    for _ in range(3):
        other.step()
    own_run = other.event_log.run_id
    restore(other, snapshot(source))
    assert other.event_log.store.get_correlated_events(own_run) == []
    other.run()
    assert _events(other) == _events(ref)


def test_fast_forward_matches_stepping(tape, roster_factory):
    a = MarketSimulation(tape, roster_factory(), seed=7, record_events=False)
    b = MarketSimulation(tape, roster_factory(), seed=7, record_events=False)
    for _ in range(12):
        a.step()
    b.fast_forward(12)
    ea = {p.participant_id: round(p.equity(a.prices()), 6) for p in a.participants}
    eb = {p.participant_id: round(p.equity(b.prices()), 6) for p in b.participants}
    assert ea == eb


def test_fast_forward_idle_participant_does_not_trade(tape, roster_factory):
    sim = MarketSimulation(tape, roster_factory(), seed=7, record_events=False)
    sim.fast_forward(10, idle_ids=frozenset({"retail_1"}))
    retail = sim._by_id["retail_1"]
    # Idle the whole time -> no positions, cash untouched.
    assert all(v == 0 for v in retail.account.holdings.values())
    assert retail.account.cash == retail.account.initial_cash


def test_counterfactual_background_invariance(tape, roster_factory):
    _, base = simulate(tape, roster_factory, seed=7)
    _, cf = counterfactual(tape, roster_factory, "retail_1", get_behavior("value"), seed=7)
    # Tape-driven => background participants are unaffected by the swap.
    assert base.final_equity["institutional_1"] == cf.final_equity["institutional_1"]
    assert base.final_equity["crowd_1"] == cf.final_equity["crowd_1"]


def test_counterfactual_refuses_an_era_aware_tape_before_continuous_trading(
    roster_factory,
):
    """Both entry points refuse an era-aware tape with a day the loop clears in a
    call (8 September 2006, the last such day) or with the dealer (1935), and
    run a tape that starts on the first continuous day, or any tape with the era
    off."""
    last_call = date(2006, 9, 8)
    swap = ("retail_1", get_behavior("buy_hold"))
    for first in (last_call, date(1935, 3, 4)):
        tape = _weekdays_from(first)
        with pytest.raises(ValueError, match="identical-background"):
            counterfactual(tape, roster_factory, *swap, era_aware=True)
        with pytest.raises(ValueError, match="identical-background"):
            run_counterfactual_backtest(tape, roster_factory, *swap, era_aware=True)
    with pytest.raises(ValueError, match=r"1 earlier day\(s\), the first on 8 September 2006"):
        counterfactual(_weekdays_from(last_call), roster_factory, *swap, era_aware=True)
    for tape, era_aware in (
        (_weekdays_from(CONTINUOUS_TRADING_FROM), True),
        (_weekdays_from(last_call), False),
    ):
        _, result = counterfactual(tape, roster_factory, *swap, era_aware=era_aware)
        assert result.steps == 3
        _, report = run_counterfactual_backtest(
            tape, roster_factory, *swap, era_aware=era_aware
        )
        assert len(report.dates) == 3


def test_a_swap_moves_other_participants_only_before_continuous_trading():
    """The reason for the guard, measured: in 1935 the dealer links the
    participants, so swapping one moves others; in 2008 none moves."""
    def others_moved(start: date):
        kw = dict(seed=0, n_days=60, n_securities=30, start_date=start)
        base, swapped = build_scenario(**kw), build_scenario(**kw)
        for p in swapped.simulation.participants:
            if p.participant_id == "retail_1":
                p.behavior = get_behavior("buy_hold")
        r0, r1 = base.simulation.run(), swapped.simulation.run()
        return [k for k in r0.final_equity
                if k != "retail_1" and r0.final_equity[k] != r1.final_equity[k]]

    assert others_moved(date(1935, 3, 4))
    assert others_moved(date(2008, 3, 4)) == []


class _CoinBuyer:
    """Buys 100 shares of a name drawn from ``view.rng`` on about half the days.

    With ``fail_once`` its first call raises after the day's draws.
    """

    def __init__(self, fail_once: bool = False):
        self.fail_once = fail_once

    def decide(self, archetype, account, portfolio, view):
        intents = []
        if view.rng.random() >= 0.5:
            t = view.tickers[int(view.rng.random() * len(view.tickers))]
            if view.prices.get(t, 0.0) > 0:
                intents.append(buy(t, 100, view.prices[t]))
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("injected after the day's draws")
        return intents


def _drawing_factory(roster_factory, fail_once=()):
    """The conftest roster with ``retail_1`` and ``institutional_1`` drawing
    from their views' streams."""
    def factory():
        roster = roster_factory()
        for p in roster:
            if p.participant_id in ("retail_1", "institutional_1"):
                p.behavior = _CoinBuyer(fail_once=p.participant_id in fail_once)
        return roster
    return factory


def _fills(sim, participant_id):
    return [e.payload for e in sim.event_log.fills
            if e.payload["participant"] == participant_id]


def _ledgers(sim):
    return {p.participant_id: p.account.snapshot() for p in sim.participants}


def test_a_swap_leaves_another_participants_draws_unchanged(tape, roster_factory):
    """Each participant draws from its own stream: with two drawing from
    ``view.rng``, swapping one leaves the other's fills and ledger as they were.
    Guards against a stream shared between participants, which would pass the
    swapped participant's draws on to the other."""
    factory = _drawing_factory(roster_factory)
    base_sim, base = simulate(tape, factory, seed=7, record_events=True)
    cf_sim, cf = counterfactual(
        tape, factory, "retail_1", get_behavior("buy_hold"), seed=7,
        record_events=True,
    )
    assert base.steps == cf.steps == len(tape)
    other = "institutional_1"
    assert _fills(base_sim, other), "the other drawing participant never traded"
    assert _fills(cf_sim, other) == _fills(base_sim, other)
    assert _ledgers(cf_sim)[other] == _ledgers(base_sim)[other]
    assert cf.final_equity[other] == base.final_equity[other]
    assert _fills(cf_sim, "retail_1") != _fills(base_sim, "retail_1")


def test_a_restored_run_continues_each_participants_stream(tape, roster_factory):
    """A snapshot carries each participant's stream, so a fresh roster restored
    mid-run draws and fills as the uninterrupted run did."""
    factory = _drawing_factory(roster_factory)
    ref = MarketSimulation(tape, factory(), seed=7)
    ref.run()
    first = MarketSimulation(tape, factory(), seed=7)
    first.run(max_steps=8)
    resumed = MarketSimulation(tape, factory(), seed=7)
    restore(resumed, snapshot(first))
    resumed.run()
    for pid in ("retail_1", "institutional_1"):
        assert _fills(ref, pid), f"{pid} never traded"
        assert _fills(resumed, pid) == _fills(ref, pid)
    assert _ledgers(resumed) == _ledgers(ref)


def test_a_rollback_redraws_a_stream_first_drawn_on_the_failed_day(
    tape, roster_factory,
):
    """``atomic_steps`` checkpoints every participant's stream, even one not yet
    drawn from, so a first day that draws and then fails replays as if it never
    ran."""
    clean = MarketSimulation(tape, _drawing_factory(roster_factory)(), seed=7)
    clean.run()
    roster = _drawing_factory(roster_factory, fail_once=("institutional_1",))()
    sim = MarketSimulation(tape, roster, seed=7, atomic_steps=True)
    with pytest.raises(RuntimeError, match="injected after the day's draws"):
        sim.step()
    assert sim.current_index == 0
    sim.run()
    assert _ledgers(sim) == _ledgers(clean)
