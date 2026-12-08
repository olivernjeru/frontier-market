"""A restore puts every run state back: rollback, same-object and fresh restore.

``test_step_transaction_boundary.py`` checks the ledgers and the event log
after an ``atomic_steps`` rollback, and ``test_snapshot_fidelity.py`` checks the
component states a fresh-roster restore needs. This file checks the states
that live in the opt-in components and in the loop itself: the AML monitor,
the lending market, the session's deal counts, the maker/taker policy's totals,
the pre-1954 dealer book, the marks behind ``prices()``, the resting-order
ledger, each participant's fee engine, and the poison a failed step leaves.

Each test compares one state with an uninterrupted run (or with the state at
the snapshot). Three ways back are exercised: an ``atomic_steps`` rollback of a
day that fails part-way, a restore into the same simulation after it ran on,
and a restore into a freshly built one.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache

import pytest

from frontier_market.core.orderbook.order import OrderSide, OrderType
from frontier_market.frictions.maker_taker import (
    MakerTakerFeePolicy,
    MakerTakerSchedule,
)
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.simulation.loop import SimulationCorrupted
from frontier_market.simulation.orders import PendingOrderLedger
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.snapshot import restore, snapshot

#: A 2022 run with the opt-in components whose state is checked here. The
#: market maker passes the AML threshold, shorts through the lending market and
#: fills as a maker, so every one of those states changes within a few days.
_OPT_IN = dict(
    seed=7, start_date=date(2022, 3, 1), n_days=30, n_securities=25,
    domestic_per_archetype=1, with_market_makers=1, compliance=True,
    slb_market=True, compute_indices=True, enable_resting_orders=True,
    passive_limit_bps=25.0,
)
#: The day that fails, or the snapshot's cursor.
_WARM = 6
#: Fills booked on the failing day before it raises (it books more than this).
_FILLS_BEFORE_FAULT = 10


class _Fault(RuntimeError):
    """A fault injected part-way through a trading day."""


def _opt_in_sim():
    sim = build_scenario(
        **_OPT_IN,
        maker_taker_policy=MakerTakerFeePolicy(
            schedule=MakerTakerSchedule(maker_fee_bps=-1.0, taker_fee_bps=2.0)
        ),
    ).simulation
    return sim


def _fail_after_fills(sim, n: int) -> dict:
    """Raise at the (n+1)-th booked fill of the next step (``_count_deal`` runs
    once per booked fill on every fill path)."""
    original = sim._count_deal
    box = {"fills": 0}

    def traced(*args, **kwargs):
        box["fills"] += 1
        if box["fills"] > n:
            raise _Fault("injected fault")
        return original(*args, **kwargs)

    sim._count_deal = traced
    return box


def _state(sim) -> dict:
    """The run states this file checks, as plain values."""
    slb = sim.slb_market
    policy = sim.maker_taker_policy
    return {
        "aml": (
            [dict(f) for f in sim.compliance.filings],
            sim.compliance.flagged_count,
            len(sim.compliance.post.flagged_trades),
            dict(sim.compliance.post.daily_values),
            sorted(sim.compliance.post.daily_total_flagged),
        ),
        "lending": (
            len(slb.matching.lend_requests),
            len(slb.matching.borrow_requests),
            list(slb.matching.transactions),
            slb._request_seq,
            slb.matching.current_date,
            {
                (tk, h): pos.borrowing_transaction_id
                for tk, hp in slb.shorts.positions.items()
                for h, pos in hp.items()
            },
        ),
        "index": repr(sim.index_engine.snapshot_state()),
        "policy": {
            name: getattr(policy, name)
            for name in ("exchange_budget", "fees_collected", "rebates_paid",
                         "n_maker_fills", "n_taker_fills", "maker_volume",
                         "taker_volume")
        },
        "equity": {p.participant_id: p.equity(sim.prices()) for p in sim.participants},
    }


@lru_cache(maxsize=None)
def _clean() -> dict:
    sim = _opt_in_sim()
    sim.run()
    return _state(sim)


@lru_cache(maxsize=None)
def _rolled_back() -> dict:
    """A day that fails part-way, rolled back, retried, and the run finished."""
    sim = _opt_in_sim()
    sim.atomic_steps = True
    for _ in range(_WARM):
        sim.step()
    _fail_after_fills(sim, _FILLS_BEFORE_FAULT)
    with pytest.raises(_Fault):
        sim.step()
    del sim.__dict__["_count_deal"]
    sim.run()
    return _state(sim)


@lru_cache(maxsize=None)
def _restored_same() -> tuple:
    """Snapshot after ``_WARM`` days, run on to the end, add a sanction, restore
    into the same simulation, and finish the run again. Also returns the AML
    screening list just after the restore."""
    sim = _opt_in_sim()
    for _ in range(_WARM):
        sim.step()
    snap = snapshot(sim)
    sim.run()
    sim.compliance.pre.add_sanction("added_after_the_snapshot")
    restore(sim, snap)
    sanctioned = set(sim.compliance.pre.sanctioned_ids)
    sim.run()
    return _state(sim), sanctioned


@lru_cache(maxsize=None)
def _restored_fresh() -> dict:
    src = _opt_in_sim()
    for _ in range(_WARM):
        src.step()
    sim = _opt_in_sim()
    restore(sim, snapshot(src))
    sim.run()
    return _state(sim)


def _ways_back() -> dict:
    return {
        "rollback": _rolled_back(),
        "same-object restore": _restored_same()[0],
        "fresh restore": _restored_fresh(),
    }


def test_the_fixture_changes_every_state_checked():
    """Or the tests below pass vacuously."""
    clean = _clean()
    assert clean["aml"][1] > 0, "no AML filing"
    assert clean["lending"][2], "no loan"
    assert clean["policy"]["n_maker_fills"] > 0, "no maker fill"


def test_the_aml_record_comes_back():
    """Filings, flagged trades, counts, tallies and the day's daily-total flags: a same-object restore
    filed every filing after the snapshot twice, and a fresh restore lost the
    ones before it. A sanction added after the snapshot is gone."""
    clean = _clean()["aml"]
    for way, state in _ways_back().items():
        assert state["aml"] == clean, way
    assert "added_after_the_snapshot" not in _restored_same()[1]


def test_the_lending_book_comes_back():
    """Lend and borrow requests, loans, the counters, the engine's date and
    the loan behind each short (a restore named every loan "restored")."""
    clean = _clean()["lending"]
    for way, state in _ways_back().items():
        assert state["lending"] == clean, way


def test_a_mid_day_rollback_drops_the_failed_days_deals():
    """The session's deals feed the index review's activity measure; the
    retried day counted the failed day's deals twice."""
    assert _rolled_back()["index"] == _clean()["index"]


def test_the_maker_taker_totals_come_back():
    """The policy's budget, fees, rebates, fill counts and volumes."""
    clean = _clean()["policy"]
    for way, state in _ways_back().items():
        assert state["policy"] == clean, way


def test_the_ledgers_end_where_an_uninterrupted_run_ends():
    clean = _clean()["equity"]
    for way, state in _ways_back().items():
        assert state["equity"] == clean, way


# --------------------------------------------------------------- dealer book
_DEALER_ERA = dict(
    seed=7, start_date=date(1935, 3, 4), n_days=12, n_securities=30,
    domestic_per_archetype=2,
)


def _dealer_sim():
    return build_scenario(**_DEALER_ERA).simulation


def _dealer_build_day() -> int:
    sim = _dealer_sim()
    while sim._dealer_book is None and sim.step():
        pass
    assert sim._dealer_book is not None, "the run never builds its dealer book"
    return sim.current_index - 1


class TestDealerBook:
    def test_a_rollback_of_the_day_the_book_is_built_removes_it(self):
        """The book is built on the first dealer round. Rolled back, a failed
        first day left it with that day's trades in the dealers' inventories,
        and the retried run ended with other ledgers."""
        day = _dealer_build_day()
        clean = _dealer_sim()
        clean_equity = clean.run().final_equity

        sim = _dealer_sim()
        sim.atomic_steps = True
        for _ in range(day):
            sim.step()
        box = _fail_after_fills(sim, 1)
        with pytest.raises(_Fault):
            sim.step()
        assert box["fills"] == 2, "the fault must fire after a dealer fill"
        assert sim._dealer_book is None
        del sim.__dict__["_count_deal"]
        assert sim.run().final_equity == clean_equity

    def test_a_restore_keeps_only_the_snapshots_dealers(self):
        """A dealer first used after the snapshot kept its inventory through a
        same-object restore, and the run traded against it twice."""
        day = _dealer_build_day()
        sim = _dealer_sim()
        for _ in range(day + 1):
            sim.step()
        snap = snapshot(sim)
        dealers = dict(sim._dealer_book.snapshot_state())
        sim.run()
        assert set(sim._dealer_book.snapshot_state()) - set(dealers), (
            "the run must use a new dealer after the snapshot, or this passes "
            "vacuously"
        )
        restore(sim, snap)
        assert sim._dealer_book.snapshot_state() == dealers


# ----------------------------------------------------- the marks of prices()
def test_a_restore_brings_back_the_marks_behind_prices():
    """``prices()`` values a name that does not print at its last mark. A
    same-object restore kept the marks of the days after the snapshot."""
    sim = build_scenario(seed=7, n_days=20, n_securities=10).simulation
    for _ in range(_WARM):
        sim.step()
    sim.prices()
    marks = dict(sim._last_known_prices)
    snap = snapshot(sim)
    sim.run()
    sim.prices()
    assert sim._last_known_prices != marks
    restore(sim, snap)
    assert sim._last_known_prices == marks


# ------------------------------------------------------------ resting orders
def test_the_ledger_comes_back_in_its_own_order_with_each_orders_type():
    """The ledger was rebuilt in sorted-id order ('p:0:10' before 'p:0:2'),
    and every order came back as a plain limit."""
    ledger = PendingOrderLedger()
    for k in range(11):
        ledger.submit(
            "p",
            OrderIntent(
                ticker="AAA", side=OrderSide.BUY, quantity=100, price=10.0,
                order_type=OrderType.STOP_LIMIT if k == 1 else OrderType.LIMIT,
            ),
            0,
            None,
        )
    copy = PendingOrderLedger()
    copy.restore(ledger.snapshot())
    assert list(copy._orders) == list(ledger._orders)
    assert [o.intent.order_type for o in copy._orders.values()] == [
        o.intent.order_type for o in ledger._orders.values()
    ]


# ---------------------------------------------------------------- fee engine
def test_a_fresh_restore_takes_a_buy_order_before_its_first_step():
    """Each participant gets the fee engine of the last day that opened. A
    fresh restore had none, so a buy placed before its first step raised."""
    kw = dict(seed=7, start_date=date(2022, 3, 1), n_days=20, n_securities=10,
              enable_resting_orders=True)
    src = build_scenario(**kw).simulation
    for _ in range(_WARM):
        src.step()
    fresh = build_scenario(**kw).simulation
    restore(fresh, snapshot(src))

    def place(sim):
        seat = next(p for p in sim.participants if p.archetype.name == "retail")
        px = sim.prices()
        ticker = sorted(px)[0]
        return sim.submit_order(
            seat.participant_id,
            OrderIntent(ticker=ticker, side=OrderSide.BUY, quantity=100,
                        price=round(px[ticker] * 0.9, 2)),
        )

    order = place(src)
    assert order is not None and order.held_cash > 0
    restored = place(fresh)
    assert restored is not None and restored.held_cash == order.held_cash


# -------------------------------------------------------------------- poison
def test_a_restore_clears_the_poison_of_a_failed_step():
    """A failed step poisons the simulation, and the message offers restoring
    a snapshot. Restored into the same simulation, it stayed poisoned."""
    kw = dict(seed=7, n_days=20, n_securities=30, domestic_per_archetype=2)
    clean = build_scenario(**kw).simulation
    clean_equity = clean.run().final_equity

    sim = build_scenario(**kw).simulation
    for _ in range(_WARM):
        sim.step()
    snap = snapshot(sim)
    box = _fail_after_fills(sim, 0)
    with pytest.raises(_Fault):
        sim.step()
    assert box["fills"] == 1
    del sim.__dict__["_count_deal"]
    with pytest.raises(SimulationCorrupted):
        sim.step()
    restore(sim, snap)
    assert sim.run().final_equity == clean_equity
