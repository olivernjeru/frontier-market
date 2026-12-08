"""A failed trading day must not be silently resumable.

Why this exists
---------------
``MarketSimulation.step`` mutates every account, the settlement queue, the
order ledger, the health accumulator and the price offsets, across 500+ lines
with **no ``try``**, and advances its cursor second-to-last. A fault part-way
through leaves a half-applied day with the cursor unmoved -- and calling
``step()`` again would re-run that day on top of itself, corrupting the
ledgers and conjuring cash out of nothing. A fault raised mid-round can happen
to be idempotent and a late one not, and nothing distinguishes the two from
outside. Silent partial application that
looks like a valid run is the worst available failure mode.

Two mechanisms, tested here:

* **poisoning** -- always on, free: a failed step marks the simulation
  unusable and the next ``step()`` raises ``SimulationCorrupted``;
* **atomic steps** -- opt-in: snapshot before the day, roll back on failure,
  simulation still usable.
"""

from __future__ import annotations

import pytest

from frontier_market.simulation.loop import (
    MarketSimulation,
    SimulationCorrupted,
)
from frontier_market.simulation.scenario import build_scenario

_KW = dict(seed=7, n_days=40, n_securities=30, domestic_per_archetype=2)


class _Boom(RuntimeError):
    """A fault injected at a late phase of the day."""


def _fail_after(sim: MarketSimulation, n_calls: int) -> None:
    """Raise inside the LATE part of the day, after fills are booked.

    ``_execution_price`` is called once per fill, so failing on a later call
    guarantees earlier fills of the same day are already in the ledgers -- the
    shape of a corrupting retry.
    """
    original = sim._execution_price
    state = {"n": 0}

    def traced(*args, **kwargs):
        state["n"] += 1
        if state["n"] > n_calls:
            raise _Boom("injected late-phase fault")
        return original(*args, **kwargs)

    sim._execution_price = traced


def _ledger(sim: MarketSimulation):
    return {p.participant_id: p.account.snapshot() for p in sim.participants}


def _events(sim: MarketSimulation):
    """The run's event log in full: ids, sequence numbers, types, timestamps,
    payloads and hashes."""
    return [e.to_dict() for e in sim.event_log.events()]


#: Bars to advance before injecting a fault.
#:
#: The first days of this fixture produce NO fills -- measured
#: ``_execution_price`` calls per day: ``[0, 0, 0, 2, 4, 59, 14, 5]`` -- so
#: injecting on day 2 (as a first draft did) never fires and the test passes
#: vacuously. Warming to here puts the fault on a heavily-trading day, which is
#: also the shape that corrupts: several fills already booked when it raises.
_WARM_UP = 5


def _warm(sim: MarketSimulation) -> None:
    for _ in range(_WARM_UP):
        sim.step()


class TestPoisoningIsTheDefault:
    def test_a_failed_step_propagates(self):
        sim = build_scenario(**_KW).simulation
        _warm(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()

    def test_stepping_again_after_a_failure_is_refused(self):
        """The invariant. Retrying the partial day is what corrupted ledgers."""
        sim = build_scenario(**_KW).simulation
        _warm(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        with pytest.raises(SimulationCorrupted) as exc:
            sim.step()
        assert "HALF-APPLIED" in str(exc.value)

    def test_run_is_refused_too(self):
        """``run()`` loops over ``step()``, so it must inherit the poison."""
        sim = build_scenario(**_KW).simulation
        _warm(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        with pytest.raises(SimulationCorrupted):
            sim.run()

    def test_the_message_names_the_failing_day(self):
        sim = build_scenario(**_KW).simulation
        _warm(sim)
        failed_on = sim.tape.dates[sim.current_index]
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        with pytest.raises(SimulationCorrupted) as exc:
            sim.step()
        assert str(failed_on) in str(exc.value)

    def test_a_healthy_run_is_never_poisoned(self):
        sim = build_scenario(**_KW).simulation
        sim.run()
        assert sim._corrupted is None


class TestAtomicStepsRollBack:
    def _atomic(self):
        sc = build_scenario(**_KW)
        sc.simulation.atomic_steps = True
        return sc.simulation

    def test_a_failed_atomic_step_leaves_the_ledgers_untouched(self):
        sim = self._atomic()
        _warm(sim)
        before = _ledger(sim)
        cursor = sim.current_index

        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()

        assert sim.current_index == cursor, "the cursor moved despite the failure"
        assert _ledger(sim) == before, (
            "a rolled-back day still changed the ledgers -- the snapshot does "
            "not cover all mutated state"
        )

    def test_the_simulation_stays_usable_after_a_rollback(self):
        sim = self._atomic()
        _warm(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        assert sim._corrupted is None, "an atomic step must not poison"

        # Remove the fault and continue; the day should apply cleanly.
        sim._execution_price = type(sim)._execution_price.__get__(sim)
        cursor = sim.current_index
        assert sim.step() is True
        assert sim.current_index == cursor + 1

    def test_rollback_then_replay_matches_an_uninterrupted_run(self):
        """The strong statement: a rolled-back day is as if it never ran."""
        clean = build_scenario(**_KW).simulation
        for _ in range(_WARM_UP + 1):
            clean.step()

        sim = self._atomic()
        _warm(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        sim._execution_price = type(sim)._execution_price.__get__(sim)
        sim.step()

        assert _ledger(sim) == _ledger(clean)
        assert sim.current_index == clean.current_index

    def test_a_rolled_back_day_leaves_no_event_and_the_retry_records_the_clean_log(self):
        """The event log is part of where the day started: a rollback removes
        the failed day's events, fills included, and the retry and the day after
        it record the uninterrupted run's events, the same ids and sequence
        numbers included."""
        clean = build_scenario(**_KW).simulation
        for _ in range(_WARM_UP + 2):
            clean.step()

        sim = self._atomic()
        _warm(sim)
        at_checkpoint = _events(sim)
        _fail_after(sim, 3)
        with pytest.raises(_Boom):
            sim.step()
        assert _events(sim) == at_checkpoint
        sim._execution_price = type(sim)._execution_price.__get__(sim)
        sim.step()
        sim.step()

        assert len(_events(clean)) > len(at_checkpoint) > 0
        assert _events(sim) == _events(clean)


def test_atomic_steps_are_off_by_default():
    """They snapshot every account every bar; that is not a default cost."""
    assert build_scenario(**_KW).simulation.atomic_steps is False
