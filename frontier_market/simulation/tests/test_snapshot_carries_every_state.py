"""A rollback or a restore puts back every state a run holds, found by walking it.

``simulation/snapshot.py`` lists the states a snapshot carries, and
``test_snapshot_restores_run_state.py`` checks each of them by name. This file
checks the list from the other side, so a state added later that a snapshot
does not carry fails here at once, without anyone naming it.

Algorithm and data structure
----------------------------
``_walk`` visits every attribute reachable from a running ``MarketSimulation``
(participants, accounts, engines, monitors, and the closures of function
attributes such as the fee-engine factory) depth first, and records each leaf
in a flat map ``path -> value``. Leaves are normalized so two walks compare by
value: floats by ``repr`` (full precision), dates in ISO form, enums by name,
arrays and random-stream states by a SHA-256 of their bytes, sets as sorted
``repr`` tuples, and each dict's keys in their own order (so an order change
shows). A map from object id to its first path handles cycles and shared
objects: a second reference is recorded as ``<ref first-path>``, so sharing
that changes also shows. Two walks differ at the paths in the symmetric
difference of their keys and at the keys whose values differ.

Each era builds one simulation with ``atomic_steps`` and every opt-in on, runs
a few days, and walks it. Then it checks four ways back against that walk:

- a day that fails at its close (after every fill is booked), rolled back;
- in a continuous-market era, a day that fails part-way through its trading
  round, rolled back;
- the snapshot restored into a freshly built simulation;
- the simulation run on, used between steps (``prices()``, ``submit_order``),
  and restored from the snapshot.

Only the per-day scratch that the snapshot module's docstring names as not
carried may differ: ``NOT_CARRIED``, one pattern per item. A new difference
means a state is missing from ``simulation/snapshot.py``; if it is scratch that
each day sets before reading it, name it there and here instead.
"""

from __future__ import annotations

import hashlib
import random
import re
import threading
import types
from collections import deque
from contextlib import contextmanager
from datetime import date, datetime
from enum import Enum
from typing import Dict, List

import numpy as np
import pytest

from frontier_market.core.orderbook.order import OrderSide
from frontier_market.frictions.maker_taker import (
    MakerTakerFeePolicy,
    MakerTakerSchedule,
)
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.simulation.market_health import MarketHealthAccumulator
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.snapshot import restore, snapshot

#: The per-day scratch ``simulation/snapshot.py`` names as not carried: the
#: day's price window, its volatility cache, the day's era profile, each
#: participant's last proposals, denials and fill refusal, and the fee
#: engines' memo caches.
NOT_CARRIED = tuple(re.compile(p) for p in (
    r"^sim\._history_today\b",
    r"^sim\._vol_cache(_day)?\b",
    r"^sim\._era_profile_today\b",
    r"^sim\._by_id\[[^\]]+\]\.(last_proposed|last_denials|last_fill_refusal)\b",
    r"\.fee_engine\._rule_cache\b",
))

#: Each era's start, and the day that fails (or the snapshot's cursor): a day
#: on which the era's own clearing books fills.
ERAS = {
    "continuous 2022": (date(2022, 3, 1), 6),
    "call-over 1985": (date(1985, 3, 4), 23),
    "dealer 1935": (date(1935, 3, 4), 6),
}
#: Days run on before the same-object restore.
RUN_ON = 8
#: Fills the continuous day books before its mid-round fault.
FILLS_BEFORE_FAULT = 30

_LOCKS = (type(threading.Lock()), type(threading.RLock()))


# ---------------------------------------------------------------- the walk
def _walk(obj, path: str, out: Dict[str, object], seen: Dict[int, str]) -> None:
    if obj is None or isinstance(obj, (bool, int, str, bytes)):
        out[path] = obj
        return
    if isinstance(obj, float):
        out[path] = repr(obj)
        return
    if isinstance(obj, Enum):
        out[path] = f"{type(obj).__name__}.{obj.name}"
        return
    if isinstance(obj, (date, datetime)):
        out[path] = obj.isoformat()
        return
    if isinstance(obj, np.generic):
        out[path] = repr(obj)
        return
    if isinstance(obj, np.ndarray):
        out[path] = (obj.shape, str(obj.dtype),
                     hashlib.sha256(np.ascontiguousarray(obj).tobytes()).hexdigest())
        return
    if isinstance(obj, random.Random):
        out[path] = hashlib.sha256(repr(obj.getstate()).encode()).hexdigest()
        return
    if isinstance(obj, np.random.Generator):
        out[path] = hashlib.sha256(repr(obj.bit_generator.state).encode()).hexdigest()
        return
    if isinstance(obj, (_LOCKS, types.ModuleType, type, types.MethodType,
                        types.BuiltinFunctionType)):
        return
    if id(obj) in seen:
        out[path] = f"<ref {seen[id(obj)]}>"
        return
    seen[id(obj)] = path
    if isinstance(obj, types.FunctionType):
        # A closure's cells hold state (the fee-engine factory's cache).
        for name, cell in zip(obj.__code__.co_freevars, obj.__closure__ or ()):
            try:
                contents = cell.cell_contents
            except ValueError:  # an empty cell
                continue
            _walk(contents, f"{path}.<closure {name}>", out, seen)
        return
    if isinstance(obj, dict):
        out[path + ".__keys__"] = tuple(repr(k) for k in obj)
        for k in sorted(obj, key=repr):
            _walk(obj[k], f"{path}[{k!r}]", out, seen)
        return
    if isinstance(obj, (list, tuple, deque)):
        out[path + ".__len__"] = len(obj)
        for i, v in enumerate(obj):
            _walk(v, f"{path}[{i}]", out, seen)
        return
    if isinstance(obj, (set, frozenset)):
        out[path] = tuple(sorted(repr(v) for v in obj))
        return
    out[path + ".__type__"] = type(obj).__name__
    attrs = dict(vars(obj)) if hasattr(obj, "__dict__") else {}
    for cls in type(obj).__mro__:
        for slot in getattr(cls, "__slots__", ()):
            if hasattr(obj, slot):
                attrs[slot] = getattr(obj, slot)
    if not attrs and not hasattr(obj, "__dict__"):
        out[path + ".__opaque__"] = repr(obj)[:80]
    for k in sorted(attrs):
        _walk(attrs[k], f"{path}.{k}", out, seen)


def _state(sim) -> Dict[str, object]:
    out: Dict[str, object] = {}
    _walk(sim, "sim", out, {})
    return out


def _differences(before: Dict[str, object], after: Dict[str, object]) -> List[str]:
    """Paths that differ between two walks, outside the named scratch."""
    return sorted(
        p for p in set(before) | set(after)
        if before.get(p, "<absent>") != after.get(p, "<absent>")
        and not any(rx.search(p) for rx in NOT_CARRIED)
    )


# ------------------------------------------------------------ the run
def _build(start: date, warm: int):
    sim = build_scenario(
        seed=7, start_date=start, n_days=40, n_securities=30, domestic_per_archetype=2,
        n_foreign=2, simulate_fx=True, dynamic_universe=True, buybacks=True,
        vol_clustering=True, compute_indices=True, index_halt_on_breaker=True,
        compliance=True, with_market_makers=1, enable_resting_orders=True,
        passive_limit_bps=25.0, ex_date_order_policy="cancel", risk_engine=True,
        slb_market=True, tier_map=True, cash_interest=True, news=True,
        news_spread_widening=0.5, event_calendar=True, endogenous_impact=True,
        maker_taker_policy=MakerTakerFeePolicy(schedule=MakerTakerSchedule(
            maker_fee_bps=-1.0, taker_fee_bps=2.0, retail_rebate_bps=0.5)),
    ).simulation
    sim.atomic_steps = True
    first, second = sorted(sim.tape.tickers)[:2]
    days = sim.tape.dates
    sim.inject_event(days[3], "cash_dividend", {"dividend_per_share": 0.5}, ticker=first)
    sim.inject_event(days[warm], "trading_halt", {"days": 2}, ticker=second)
    sim.inject_event(days[warm + 3], "market_closure")
    return sim


class _Fault(RuntimeError):
    """A fault injected into a trading day."""


@contextmanager
def _counting_fills(sim, fail_after=None):
    """Count the fills booked (``_count_deal`` runs once per booked fill on every
    path); raise ``_Fault`` at the fill after ``fail_after``."""
    original = sim._count_deal
    booked = [0]

    def counted(*args, **kwargs):
        booked[0] += 1
        if fail_after is not None and booked[0] > fail_after:
            raise _Fault(f"fault at fill {booked[0]}")
        return original(*args, **kwargs)

    sim._count_deal = counted
    try:
        yield booked
    finally:
        del sim.__dict__["_count_deal"]


@contextmanager
def _fault_at_close():
    """Raise ``_Fault`` once, after the market-health accumulator closes a day."""
    original = MarketHealthAccumulator.end_day

    def failing(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise _Fault("fault at the close")

    MarketHealthAccumulator.end_day = failing
    try:
        yield
    finally:
        MarketHealthAccumulator.end_day = original


def _use_between_steps(sim) -> None:
    """The public calls a caller may make between steps."""
    prices = sim.prices()
    seat = next(p for p in sim.participants if p.archetype.name == "retail")
    ticker = sorted(t for t in prices if prices[t] > 0)[0]
    sim.submit_order(seat.participant_id, OrderIntent(
        ticker=ticker, side=OrderSide.BUY, quantity=100,
        price=round(prices[ticker] * 0.9, 2)))


def _ways_back(start: date, warm: int) -> Dict[str, List[str]]:
    """Differences from the state before day ``warm``, per way back."""
    sim = _build(start, warm)
    for _ in range(warm):
        sim.step()
    before = _state(sim)
    found: Dict[str, List[str]] = {}

    with _fault_at_close(), _counting_fills(sim) as booked:
        with pytest.raises(_Fault):
            sim.step()
    assert booked[0] > 0, f"the failing day ({sim.tape.dates[warm]}) booked no fill"
    found["rollback at the close"] = _differences(before, _state(sim))

    if start.year >= 2006:
        with _counting_fills(sim, fail_after=FILLS_BEFORE_FAULT):
            with pytest.raises(_Fault):
                sim.step()
        found["rollback mid-round"] = _differences(before, _state(sim))

    snap = snapshot(sim)
    fresh = _build(start, warm)
    restore(fresh, snap)
    found["restore into a fresh simulation"] = _differences(before, _state(fresh))

    for _ in range(RUN_ON):
        sim.step()
    _use_between_steps(sim)
    restore(sim, snap)
    found["restore into the same simulation"] = _differences(before, _state(sim))
    return found


# ------------------------------------------------------------ the tests
@pytest.mark.unit
def test_the_walk_sees_a_changed_value_and_a_new_attribute():
    start, warm = ERAS["continuous 2022"]
    sim = _build(start, warm)
    sim.step()
    before = _state(sim)
    seat = sorted(sim.participants, key=lambda p: p.participant_id)[0]
    seat.account.cash += 1.0
    sim._a_new_state = {"count": 1}
    assert _differences(before, _state(sim)) == [
        "sim._a_new_state.__keys__",
        "sim._a_new_state['count']",
        f"sim._by_id[{seat.participant_id!r}].account.cash",
    ]


@pytest.mark.parametrize("era", sorted(ERAS))
def test_a_rollback_or_restore_puts_back_every_state(era):
    start, warm = ERAS[era]
    found = {way: paths for way, paths in _ways_back(start, warm).items() if paths}
    assert not found, "\n".join(
        f"{era}, {way}: {len(paths)} paths differ, e.g. {paths[:6]}"
        for way, paths in found.items()
    ) + (
        "\nA state the snapshot does not carry: add it to simulation/snapshot.py, "
        "or, if each day sets it before reading it, name it there and in NOT_CARRIED."
    )
