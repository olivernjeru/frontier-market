"""
Intraday Session Driver
=======================

Advances the exchange-grade :class:`~frontier_market.core.simulator.Simulator`
through a trading day: it owns the clock, detects phase transitions, lets
registered agents act on each tick, and collects the resulting trades.

What it gives
-------------
Two measurements need a running clock, and this driver provides it:

- **Quote presence.** ``QuoteObligation.tick_presence`` is driven by the
  datetime, so ``presence_pct`` is measured only while a session runs. See
  :mod:`frontier_market.core.agents.presence_harness`.
- **Bilateral counterparty data.** Only the order book produces a genuine
  buyer/seller pair (``Trade.buyer_trader_id`` / ``seller_trader_id``). The
  daily tape-driven loop cannot: in continuous eras participants fill against
  the tape, in ``CALL_OVER`` eras a single-price batch auction has no bilateral
  pairing at all, and in ``OTC_DEALER`` eras the counterparty is the dealer.
  A study of who trades with whom therefore needs this driver.

Scope — read before wiring this anywhere
----------------------------------------
This is separate from ``simulation.MarketSimulation`` (the daily tape-driven
loop) and must not be wired into it. The daily loop's defining property is
that, from 11 September 2006 (or with the era off), participants do not move
each other's prices, which is what makes counterfactual replay exact. An
order-book session is the opposite by construction: agents interact. The two execution models are kept side by side
(see ``simulation/README.md``, "Two order-lifecycle implementations,
intentionally separate").

Determinism
-----------
The driver introduces no randomness of its own: ticks advance by a fixed
``tick_minutes`` and agents are invoked in registration order, so a session is
a pure function of (simulator state, agents, start, end, tick size).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Protocol, Sequence

from .regulatory.trading_sessions import TradingSession
from ..infrastructure.exact_sum import exact_sum


class SessionAgent(Protocol):
    """Something that acts during a session (submits orders to the book).

    Duck-typed: the driver only requires ``agent_id`` and ``on_tick``. Agents
    submit through the simulator themselves, so the driver never has to model
    an order abstraction of its own.
    """

    agent_id: str

    def on_tick(
        self, simulator: Any, current_time: datetime, phase: TradingSession
    ) -> None:
        ...


class SessionObserver(Protocol):
    """Receives session events. Implemented by the presence harness.

    ``on_tick`` carries ``elapsed_seconds`` (the exposure this tick represents)
    so an observer can accrue exposure-weighted measures without assuming a
    uniform sampling cadence.
    """

    def on_tick(
        self,
        simulator: Any,
        current_time: datetime,
        phase: TradingSession,
        elapsed_seconds: float,
    ) -> None:
        ...

    def on_phase_change(
        self, old: TradingSession, new: TradingSession, at: datetime
    ) -> None:
        ...


@dataclass
class PhaseInterval:
    """One contiguous stretch of a single trading phase."""

    phase: TradingSession
    start: datetime
    end: datetime

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass
class IntradaySessionResult:
    """What a driven session produced."""

    date: date
    start: datetime
    end: datetime
    ticks: int
    trades: List[Any] = field(default_factory=list)
    phases: List[PhaseInterval] = field(default_factory=list)

    def seconds_in(self, *phases: TradingSession) -> float:
        """Total wall-clock seconds spent in the given phase(s)."""
        wanted = set(phases)
        return exact_sum(p.seconds for p in self.phases if p.phase in wanted)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-safe summary (UI/report friendly)."""
        return {
            "date": self.date.isoformat(),
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "ticks": self.ticks,
            "n_trades": len(self.trades),
            "phases": [
                {
                    "phase": p.phase.value,
                    "start": p.start.isoformat(),
                    "end": p.end.isoformat(),
                    "seconds": p.seconds,
                }
                for p in self.phases
            ],
        }


@dataclass
class IntradaySession:
    """Drives a :class:`Simulator` through one trading session.

    Args:
        simulator: duck-typed; needs ``current_time``, ``trading_session``,
            ``advance_time`` / ``set_time``.
        agents: acted in registration order on every tick (deterministic).
        observers: notified of ticks and phase changes.
        tick_minutes: clock granularity. Exposure-weighted observers are
            insensitive to this by construction; see ``presence.py``.
    """

    simulator: Any
    agents: List[SessionAgent] = field(default_factory=list)
    observers: List[SessionObserver] = field(default_factory=list)
    tick_minutes: int = 1

    def __post_init__(self) -> None:
        if self.tick_minutes < 1:
            raise ValueError(
                f"tick_minutes must be >= 1, got {self.tick_minutes}"
            )

    # ------------------------------------------------------------------ hooks

    # ------------------------------------------------------------------- loop
    def run(
        self,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        max_ticks: int = 10_000,
    ) -> IntradaySessionResult:
        """Advance from ``start`` to ``end``, ticking every ``tick_minutes``.

        ``start`` defaults to the simulator's current time. ``max_ticks`` is a
        hard guard against a mis-specified window walking forever.
        """
        sim = self.simulator
        if start is not None:
            sim.set_time(start)
        begin = sim.current_time
        if end is None:
            end = begin + timedelta(hours=8)
        if end <= begin:
            raise ValueError(f"end ({end}) must be after start ({begin})")

        result = IntradaySessionResult(
            date=begin.date(), start=begin, end=end, ticks=0,
        )
        phase = sim.trading_session
        phase_started = begin
        ticks = 0

        while sim.current_time < end and ticks < max_ticks:
            prev_time = sim.current_time
            # Never overshoot the window: the final tick is truncated so the
            # measured exposure matches the requested session exactly.
            step = min(
                timedelta(minutes=self.tick_minutes), end - sim.current_time
            )
            sim.set_time(prev_time + step)
            ticks += 1
            elapsed = step.total_seconds()
            new_phase = sim.trading_session

            # ``elapsed`` measures the interval [prev_time, current_time], which
            # was spent in the phase active during it — i.e. the phase before
            # any transition detected at current_time. Observers accrue exposure
            # over that interval and must therefore be told the interval's
            # phase, not the one that has just begun; otherwise the last stretch
            # of every phase (for REGULAR, one tick per transition) would be
            # booked against the next phase and dropped from presence.
            interval_phase = phase

            if new_phase != phase:
                result.phases.append(
                    PhaseInterval(phase, phase_started, sim.current_time)
                )
                phase, phase_started = new_phase, sim.current_time

            # Agents act going forward, so they see the phase now in effect.
            for agent in self.agents:
                trades = agent.on_tick(sim, sim.current_time, phase)
                # Agents may return trades (convenience) or submit directly.
                if trades:
                    result.trades.extend(trades)

            # Observers accrue the interval that just elapsed, under its phase.
            for obs in self.observers:
                obs.on_tick(sim, sim.current_time, interval_phase, elapsed)

            # Phase change is announced after the accrual, so an observer that
            # re-baselines its clock on a boundary does not discard the very
            # interval it was just handed.
            if new_phase != interval_phase:
                for obs in self.observers:
                    obs.on_phase_change(
                        interval_phase, new_phase, sim.current_time
                    )

        result.phases.append(PhaseInterval(phase, phase_started, sim.current_time))
        result.ticks = ticks
        return result


__all__ = [
    "IntradaySession",
    "IntradaySessionResult",
    "PhaseInterval",
    "SessionAgent",
    "SessionObserver",
]
