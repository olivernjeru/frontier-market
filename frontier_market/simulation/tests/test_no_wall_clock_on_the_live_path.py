"""The live simulation path must never read the wall clock.

Why this exists
---------------
A simulator that reads ``datetime.now()`` is not reproducible and not
historically honest: the same seed produces different output on different days,
and a 1935 trade gets stamped with today's date.

**A maximal ``build_scenario`` run executes zero wall-clock reads.** The
package still holds wall-clock reads, but every one sits in code the daily tape
loop cannot reach -- the order-book exchange path (``core/orderbook/order.py``)
and ``core/simulator.py``, the second engine, among them -- and a static grep
cannot distinguish a reachable call from an unreachable one. What matters is
that the property holds for the path that produces published numbers, and that
it keeps holding. Hence this test: it makes a regression visible on the day it
is introduced.

Algorithm / data structure
--------------------------
Every module on the live path that imports ``datetime`` / ``date`` has that
module-level name swapped for a recording proxy, then a maximal scenario is
built and run. The proxy is a plain object that forwards via ``__getattr__``
rather than a ``datetime`` subclass: subclassing and reassigning
``datetime.datetime`` globally crashes the interpreter (tried, dumped core),
because C-level code depends on the concrete type. Forwarding costs one extra
attribute lookup on paths that are not supposed to be hit at all.

The proxy is installed by module reference, so it catches
``from datetime import datetime`` (the dominant form here) as well as
``import datetime as dt``.
"""

from __future__ import annotations

import collections
import datetime as _dt
import importlib

import pytest

from frontier_market.simulation.scenario import build_scenario

#: Live-path modules that hold a module-level ``datetime`` / ``date`` / ``dt``.
#: Derived from a grep for wall-clock reads, filtered to what a maximal
#: ``build_scenario`` actually imports. Over-inclusive on purpose -- a module
#: listed here that never reads the clock costs nothing, while one omitted
#: would leave a blind spot.
_LIVE_MODULES = (
    "simulation.loop",
    "simulation.events",
    "simulation.scenario",
    "simulation.corporate_actions",
    "simulation.orders",
    "simulation.tape",
    "simulation.provenance",
    "frictions.fees",
    "frictions.market_impact",
    "frictions.bid_ask_spread",
    "participants.participant",
    "participants.substrate.account",
    "core.regulatory.era_profile",
    "core.regulatory.engine",
    "core.regulatory.trading_sessions",
    "core.orderbook.order",
    "core.orderbook.call_over",
    "core.orderbook.dealer_market",
    "core.settlement.obligation",
    "core.compliance.hooks",
    "synthetic.world",
    "synthetic.prices",
    "infrastructure.event_store",
    "infrastructure.settlement_risk",
)


class _ClockProxy:
    """Records ``now`` / ``today`` / ``utcnow``, forwards everything else."""

    def __init__(self, real, key, hits):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_hits", hits)

    def now(self, tz=None):
        self._hits[f"{self._key}:datetime.now"] += 1
        return self._real.now(tz)

    def utcnow(self):
        self._hits[f"{self._key}:datetime.utcnow"] += 1
        return self._real.utcnow()

    def today(self):
        self._hits[f"{self._key}:today"] += 1
        return self._real.today()

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_real"), name)

    def __call__(self, *args, **kwargs):
        return object.__getattribute__(self, "_real")(*args, **kwargs)

    # ``isinstance(x, date)`` is a real pattern on this path -- ``era_profile``
    # normalizes str/datetime/date that way -- and the second argument must
    # behave like a type. For ``isinstance(obj, proxy)`` Python calls
    # ``type(proxy).__instancecheck__(proxy, obj)``, so defining it here on the
    # proxy class is enough to delegate to the wrapped class.
    def __instancecheck__(self, obj):
        return isinstance(obj, object.__getattribute__(self, "_real"))

    def __subclasscheck__(self, cls):
        return issubclass(cls, object.__getattribute__(self, "_real"))


def _install(monkeypatch, hits) -> int:
    """Swap the clock in every live module. Returns how many were patched."""
    patched = 0
    for target in _LIVE_MODULES:
        try:
            module = importlib.import_module(
                f"frontier_market.{target}"
            )
        except Exception:  # pragma: no cover - module list drifted
            continue
        for attr, real in (("datetime", _dt.datetime), ("date", _dt.date)):
            if getattr(module, attr, None) is real:
                monkeypatch.setattr(
                    module, attr, _ClockProxy(real, target, hits), raising=False
                )
                patched += 1
        if getattr(module, "dt", None) is _dt:
            shim = type(
                "DatetimeShim",
                (),
                {
                    "datetime": _ClockProxy(_dt.datetime, target, hits),
                    "date": _ClockProxy(_dt.date, target, hits),
                    "__getattr__": lambda _s, n: getattr(_dt, n),
                },
            )()
            monkeypatch.setattr(module, "dt", shim, raising=False)
            patched += 1
    return patched


def test_the_instrument_actually_detects_a_clock_read(monkeypatch):
    """Positive control. Without this, a broken patch reads as a clean run.

    The order-book path's clocks are simulated time, so a read there no longer
    serves as a control; a control that stops controlling anything makes this
    test fail, which is the behavior a positive control is supposed to have.

    The control is a bare ``RegulatoryEngine(...)`` — not ``for_date``,
    which now seeds its clock from the date it was given. Constructing one with
    no date at all falls back to ``datetime.now()``, on purpose: "now"
    is the only sensible answer when the caller supplied no date to derive one
    from. That read resolves through the module's ``datetime`` at call time, so
    the proxy sees it.

    (``Order.submit_time`` is also still a wall-clock default and would be the
    more natural choice, but ``field(default_factory=datetime.now)`` binds the
    function at class-definition time, so patching the module afterwards cannot
    observe it. A control has to be a runtime lookup.)
    """
    hits: collections.Counter = collections.Counter()
    assert _install(monkeypatch, hits) > 0, "no live module exposed a clock to patch"

    from frontier_market.core.regulatory import (
        RegulatoryEngine,
        Timeline,
    )

    RegulatoryEngine.for_timeline(Timeline.POST_JULY_2025)
    assert hits, "the proxy failed to record a known wall-clock read"


@pytest.mark.slow
def test_a_maximal_run_reads_no_wall_clock(monkeypatch):
    """The invariant. Every flag on, and not one clock read.

    Marked slow because it builds and runs the widest scenario the package
    supports; the property it guards is worth the seconds.
    """
    hits: collections.Counter = collections.Counter()
    _install(monkeypatch, hits)

    scenario = build_scenario(
        seed=7, n_days=120, n_securities=40,
        compliance=True, with_market_makers=2, compute_indices=True, risk_engine=True,
        enable_resting_orders=True, n_foreign=1, foreign_currencies=["USD"],
        extra_archetypes=("passive_investor", "long_short_fund"),
    )
    scenario.simulation.record_events = True
    scenario.simulation.run()

    assert not hits, (
        "the live path read the wall clock, which breaks reproducibility and "
        "stamps simulated events with real-world dates:\n"
        + "\n".join(f"  {n}x {site}" for site, n in sorted(hits.items()))
        + "\nInject the simulated date instead (see "
        "MarketSimulation._simulated_now and EventLog.clock)."
    )


def test_event_stamps_come_from_the_tape_not_the_wall_clock():
    """The narrow version of the same property, fast enough to run always."""
    scenario = build_scenario(
        seed=3, n_days=10, n_securities=30, start_date=_dt.date(1962, 5, 7)
    )
    scenario.simulation.record_events = True
    scenario.simulation.run()
    events = scenario.simulation.event_log.events()
    assert events
    assert {e.timestamp.year for e in events} == {1962}
