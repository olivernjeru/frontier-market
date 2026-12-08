"""
Replay
======

Two replay capabilities over the simulation loop:

- **Deterministic replay**: a run is fully determined by ``seed`` + the
  participant roster + the (immutable) tape, so re-running reproduces it
  bit-for-bit, in every era. ``simulate()`` makes this convenient via a roster
  *factory*.
- **Counterfactual replay**: swap one participant's behavior and re-run
  against the *same* seeded background. On a day that fills from the price
  series, one participant's orders do not change the prices or fills of
  another, and each participant draws from its own random stream
  (``view.rng``), so when every day of the run does, every other
  participant's results are identical to the baseline's and only the swapped
  participant's change. This answers "what would this behavior have earned against the same
  market?".

Every day fills from the price series on an era-aware run from 11 September
2006, and on any run with ``era_aware=False``. Before that date an era-aware
run clears each day's orders in a call (from 1954), which crosses the
participants' own orders at one price, or with a dealer (before 1954), whose
quotes move with its inventory and whose search draws on the loop's own random
stream. Either way one participant's orders change another's fills. Measured
with ``build_scenario(seed=0, n_days=60, n_securities=30)`` and ``retail_1``
swapped to ``buy_hold``: 3 of 5 other participants ended with different equity
from 4 March 1935, 1 of 5 from 4 March 1985, and none of 9 from 4 March 2008.

``counterfactual()`` and :func:`.backtest.run_counterfactual_backtest` share one
guard, ``_require_identical_background``, which refuses the three
configurations that void the guarantee: ``endogenous_impact``, an era-aware
tape with a day before 11 September 2006, and a risk engine that is not
replay-safe (a ``SUPERVISED`` engine with a live channel).

Objects passed through ``sim_kwargs`` (a risk engine, a lending market, an
index engine) keep state as they run, so each run must start from the state
the baseline started from: ``counterfactual()`` expects them built afresh, and
``run_counterfactual_backtest()`` gives each of its two runs a deep copy.

The guarantee covers the participants. A run's recorded 10-name index can
differ between the two runs: its review ranks names partly by the session's
deals, which count every participant's fills. No participant reads an index,
and both circuit breakers read the 20-name index, which ranks by market
capitalization alone.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, List, Mapping, Tuple

from .loop import MarketSimulation, RunResult
from ..core.regulatory.era_profile import (
    CONTINUOUS_TRADING_FROM,
    MatchingMode,
    get_era_profile,
)
from ..participants.behaviors.base import Behavior
from ..participants.participant import Participant

ParticipantsFactory = Callable[[], List[Participant]]


def _long_date(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def _require_identical_background(
    tape, sim_kwargs: Mapping[str, Any], *, caller: str, alternative: str
) -> None:
    """Raise ``ValueError`` when ``sim_kwargs`` void the identical-background
    guarantee that ``counterfactual()`` and ``run_counterfactual_backtest()``
    make.

    ``caller`` names the entry point in the message; ``alternative`` is what to
    do instead. The era check reads, for each day of the tape, the matching
    mode the loop reads (``get_era_profile(day).matching_mode``), so the guard
    refuses exactly the days the loop clears in a call or with the dealer.
    """
    if sim_kwargs.get("endogenous_impact"):
        raise ValueError(
            f"{caller} requires tape-driven execution: "
            "endogenous_impact voids the identical-background guarantee. "
            f"{alternative[0].upper()}{alternative[1:]} instead."
        )
    if sim_kwargs.get("era_aware"):
        early = [
            d for d in tape.dates
            if get_era_profile(d).matching_mode != MatchingMode.CONTINUOUS_LOB
        ]
        if early:
            raise ValueError(
                f"{caller} requires every day of an era-aware run to fill from "
                f"the price series, as days from {_long_date(CONTINUOUS_TRADING_FROM)} "
                f"do; this tape has {len(early)} earlier day(s), the first on "
                f"{_long_date(min(early))}. On such a day a call crosses the "
                "participants' own orders, or before 1954 a dealer takes the other "
                "side, so one participant's orders change another's fills: that "
                "voids the identical-background guarantee. Start the tape on or "
                f"after {_long_date(CONTINUOUS_TRADING_FROM)}, pass era_aware=False, "
                f"or {alternative} instead."
            )
    risk_engine = sim_kwargs.get("risk_engine")
    if risk_engine is not None and hasattr(risk_engine, "is_replay_safe") \
            and not risk_engine.is_replay_safe():
        raise ValueError(
            f"{caller} requires a replay-safe risk engine: a SUPERVISED "
            "engine with a live (non-deterministic) channel voids the "
            "identical-background guarantee. Use AUTONOMOUS mode, a deterministic "
            "CallbackChannel, or replay through a RecordedChannel."
        )


def simulate(
    tape,
    factory: ParticipantsFactory,
    *,
    seed: int = 0,
    record_events: bool = False,
    **sim_kwargs,
) -> Tuple[MarketSimulation, RunResult]:
    """Build a fresh roster from ``factory`` and run to terminal."""
    sim = MarketSimulation(
        tape, factory(), seed=seed, record_events=record_events, **sim_kwargs
    )
    return sim, sim.run()


def counterfactual(
    tape,
    factory: ParticipantsFactory,
    swap_id: str,
    swap_behavior: Behavior,
    *,
    seed: int = 0,
    record_events: bool = False,
    **sim_kwargs,
) -> Tuple[MarketSimulation, RunResult]:
    """Re-run with one participant's behavior swapped, same seeded background.

    The objects in ``sim_kwargs`` must be in the state the baseline started
    from: build them afresh, as ``build_scenario`` does for each run. An object
    that has already run (a risk engine, a lending market, an index engine)
    carries that run's state into this one.
    :func:`.backtest.run_counterfactual_backtest` runs both sides and copies the
    objects itself.

    Raises KeyError if ``swap_id`` is not in the roster, and ValueError when the
    configuration voids the identical-background guarantee: ``endogenous_impact``
    (flow moves shared prices), an era-aware tape with a day before 11 September
    2006 (a call or the dealer links the participants), or a risk engine that is
    not replay-safe. Compare paired full re-runs instead.
    """
    _require_identical_background(
        tape, sim_kwargs, caller="counterfactual()",
        alternative="compare paired full re-runs",
    )
    participants = factory()
    if not any(p.participant_id == swap_id for p in participants):
        raise KeyError(f"participant '{swap_id}' not in roster")
    for p in participants:
        if p.participant_id == swap_id:
            p.behavior = swap_behavior
    sim = MarketSimulation(
        tape, participants, seed=seed, record_events=record_events, **sim_kwargs
    )
    return sim, sim.run()
