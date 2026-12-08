"""
Simulation Snapshots
====================

Serialize / restore the run state of a :class:`MarketSimulation` — clock
index, the random streams (the run's and each participant's), every
participant's ledger, the event log and the component states listed below —
so a run can be paused to disk, branched, or have new runs started
mid-market. A restored run continues bit-identically, whether restored into
the same simulation (as an ``atomic_steps`` rollback is) or into a freshly
built one.

Beyond the account ledgers this captures the mutable states that live outside
the accounts and would otherwise make a restored run diverge:

- **Stateful behaviors.** A behavior that accumulates its own decision state
  across steps (e.g. ``MarketMakerKit``'s per-name fair-value tracker) exposes
  it via optional ``snapshot_state()`` / ``restore_state()`` (see the
  ``Behavior`` protocol). Duck-typed here, so stateless behaviors are
  unaffected. Without this a restored market maker re-seeds fair values from
  scratch and quotes differently.
- **Buyback programs.** ``BuybackProgram.shares_bought_this_fy`` /
  ``treasury_shares`` are mutated by the loop's ``_record_buyback_fill``. The
  issuer kit reads the same program object, so restoring it in place covers
  both the loop accounting and the issuer's remaining-capacity sizing —
  without this a restored issuer thinks it has bought nothing this year and can
  breach its annual cap.
- **Live-index engine** (opt-in ``compute_indices``). The ``IndexEngine``'s
  per-index roll-forward state (previous close, circuit-breaker inputs, members)
  and its maintenance state (review window, reserve lists, change log) plus the
  loop's ``index_history`` — without these a restored run recomputes index
  values from a re-initialized base, loses ``index_history``, and mis-fires the
  INDEX-20 circuit breaker. Delegated to ``IndexEngine.snapshot_state()``.
  With it go the session's deals per ticker (the review's activity measure):
  empty between days, so a rollback drops a failed day's deals.
- **OTC dealer book** (pre-electronic eras only; lazily built). Each
  per-ticker dealer's inventory shifts its quotes. A restore reinstates the
  snapshot's dealers and only those, and a snapshot taken before the book was
  built removes it, so the next dealer round builds it as the run did.
  Delegated to ``DealerBook.snapshot_state()``; the book is built with the
  era config at the restored cursor when a restore into a fresh simulation
  needs it.
- **AML monitor** (opt-in ``compliance``): its gate, filings, counts, the
  day's tallies, the threshold and the screening lists
  (``ComplianceMonitor.snapshot_state()``).
- **Lending market** (opt-in ``slb_market``): collateral, short positions with
  their loans, margin calls, the request counter and the matching engine's
  requests, loans, date and loan counter (``SLBMarket.snapshot()``).
- **Maker/taker policy** (opt-in ``maker_taker_policy``): its run totals
  (``MakerTakerFeePolicy.snapshot_state()``).
- **The marks behind** ``prices()``: the last observed price per ticker, which
  a name that does not print is valued at.

A custom AML monitor or maker/taker policy without ``snapshot_state()`` /
``restore_state()`` is not carried, as with behaviors.

It also carries two diagnostics that move no result: the impact-saturation
count and the market-health counts (``MarketHealthAccumulator``). Without them
a restored run's ``RunResult.health`` would cover only the days after the
restore.

A restore also gives each participant the fee engine of the last day that
opened, from the simulation's ``fee_engine_factory``, so an order placed
between steps holds what it would have held (a snapshot taken before the first
step leaves the engines as they are), and it clears the poison a failed step
leaves (``SimulationCorrupted``): the half-applied day is gone.

Not carried: per-day scratch that each day sets before reading it. That is
the day's price window and its volatility cache, the day's era profile, each
participant's last proposals, denials and fill refusal, and the fee engines'
memo caches. After a restore they hold another day's values until the next
step; no result reads them before then.

``simulation/tests/test_snapshot_carries_every_state.py`` checks these lists
from the other side: it walks every attribute of a running simulation and fails
on any difference a rollback or a restore leaves outside the scratch named
here, so a state added later that a snapshot does not carry is caught.

Each is read back defensively: a section that is missing or ``None`` leaves
that state as it is (as constructed, in a fresh simulation), except that a
``None`` dealer book removes the book, and a missing list or counter of the
loop itself is reset to its constructed default.
"""

from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import date
from typing import Any, Dict

from .loop import MarketSimulation
from .market_health import MarketHealthAccumulator
from ..participants.substrate.account import Account


def snapshot(sim: MarketSimulation) -> Dict[str, Any]:
    """Capture full simulation state."""
    return {
        "seed": sim.seed,
        "current_index": sim.current_index,
        "halted": sim.halted,
        "rng_state": sim.rng.getstate(),
        # Each participant's own stream (``MarketView.rng``). Read through
        # ``_seat_rng``, which builds a stream not yet drawn from, so an
        # ``atomic_steps`` rollback also resets a stream first drawn on the
        # failed day.
        "seat_rng_states": {
            p.participant_id: sim._seat_rng(p.participant_id).getstate()
            for p in sim.participants
        },
        "accounts": {p.participant_id: p.account.snapshot() for p in sim.participants},
        # The event log with its run id, so a restore keeps the audit trail.
        "run_id": sim.event_log.run_id,
        "event_log": sim.event_log.snapshot(),
        "slb": sim.slb_market.snapshot() if sim.slb_market is not None else None,
        # Mid-simulation injection state (pending queue + active halts).
        "injection_queue": [
            {
                "date": e["date"].isoformat(),
                "kind": e["kind"],
                "ticker": e["ticker"],
                "payload": dict(e["payload"]),
            }
            for e in sim._injection_queue
        ],
        "ticker_halts": dict(sim._ticker_halts),
        # Resting orders + endogenous-impact overlay state.
        "pending_orders": (
            sim.order_ledger.snapshot() if sim.order_ledger is not None else None
        ),
        "impact_offsets": dict(sim._impact_offsets),
        "fx_offset": sim._fx_offset,
        # Risk-engine ledger (frozen ids, breach counts, halt + index markers).
        "risk": sim.risk_engine.snapshot() if sim.risk_engine is not None else None,
        # Stateful-behavior decision state (duck-typed; stateless behaviors
        # contribute nothing). Keyed by participant id.
        "behaviors": {
            p.participant_id: p.behavior.snapshot_state()
            for p in sim.participants
            if hasattr(p.behavior, "snapshot_state")
        },
        # buyback program counters mutated by _record_buyback_fill.
        "buyback_programs": {
            ticker: {
                "shares_bought_this_fy": prog.shares_bought_this_fy,
                "treasury_shares": prog.treasury_shares,
            }
            for ticker, prog in sim._buyback_programs.items()
        },
        # Live-index engine roll-forward state (previous close, circuit-breaker
        # inputs) + the per-day value history. Only present with an index engine.
        "index_engine": (
            sim.index_engine.snapshot_state()
            if sim.index_engine is not None else None
        ),
        "index_history": list(sim.index_history),
        # OTC dealer inventory (pre-electronic eras; lazily built, may be None).
        "dealer_book": (
            sim._dealer_book.snapshot_state()
            if sim._dealer_book is not None else None
        ),
        # Per-participant risk history: peak equity, running max drawdown,
        # start-of-day equity, breach counters. Without them a restore would
        # silently reset every participant's risk state: a drawdown limit keyed
        # on a peak of 0.0 can never bind, and `statistics()` would report zero
        # drawdown for a book that had already lost money.
        "lifecycles": {
            p.participant_id: p.lifecycle.snapshot_state() for p in sim.participants
        },
        # Previous session's closing marks -- the basis for start-of-day equity
        # on the next bar. Without it, the bar after a restore marks its
        # opening book at its own close and `max_daily_loss_pct` goes blind for
        # exactly one session.
        "sod_marks": dict(sim._sod_marks),
        # Diagnostic counter (not trajectory-affecting, but kept faithful).
        "impact_saturation_count": sim.impact_saturation_count,
        # The market-health counts (diagnostic only), so a restored run's
        # report covers the whole run.
        "market_health": asdict(sim.market_health),
        # The AML monitor's gate, record, tallies and lists (opt-in;
        # duck-typed like the behaviors).
        "compliance": (
            sim.compliance.snapshot_state()
            if sim.compliance is not None and hasattr(sim.compliance, "snapshot_state")
            else None
        ),
        # The maker/taker policy's run totals (opt-in; duck-typed).
        "maker_taker_policy": (
            sim.maker_taker_policy.snapshot_state()
            if sim.maker_taker_policy is not None
            and hasattr(sim.maker_taker_policy, "snapshot_state")
            else None
        ),
        # The session's deals per ticker (index reviews). Empty between days;
        # carrying it lets a rollback drop the failed day's deals. None
        # without an index engine.
        "deals_today": (
            dict(sim._deals_today) if sim._deals_today is not None else None
        ),
        # The last observed price per ticker behind ``prices()``.
        "last_known_prices": dict(sim._last_known_prices),
    }


def restore(sim: MarketSimulation, snap: Dict[str, Any]) -> None:
    """Restore ``sim`` in place from a :func:`snapshot`.

    Participants must match the snapshot (same ids); each account is rebuilt,
    and each participant gets the fee engine of the last day that opened.
    A simulation poisoned by a failed step can step again afterwards.
    Raises ``ValueError``, changing nothing, when the event log refuses the
    snapshot (``EventLog.restore``).
    """
    # The event log first, so a restore it refuses changes nothing. The log
    # becomes the snapshot's: its run id and its events, with their original
    # ids and hashes, in place of the events recorded since
    # (``EventLog.restore``). A snapshot without one leaves the log empty, as
    # constructed.
    sim.event_log.restore(
        snap.get("event_log")
        or {"run_id": snap.get("run_id", sim.event_log.run_id), "events": []}
    )
    sim.current_index = snap["current_index"]
    sim.halted = snap["halted"]
    sim.rng.setstate(snap["rng_state"])
    # Each participant's own stream; one the snapshot lacks keeps its state.
    seat_rng_states = snap.get("seat_rng_states", {})
    for p in sim.participants:
        state = seat_rng_states.get(p.participant_id)
        if state is not None:
            sim._seat_rng(p.participant_id).setstate(state)
    accounts = snap["accounts"]
    for p in sim.participants:
        if p.participant_id in accounts:
            p.account = Account.from_snapshot(accounts[p.participant_id])
    sim._by_id = {p.participant_id: p for p in sim.participants}
    if sim.slb_market is not None and snap.get("slb") is not None:
        sim.slb_market.restore(snap["slb"])
    # Injection state; a snapshot without it restores the defaults.
    sim._injection_queue = [
        {
            "date": date.fromisoformat(e["date"]),
            "kind": e["kind"],
            "ticker": e["ticker"],
            "payload": dict(e["payload"]),
        }
        for e in snap.get("injection_queue", [])
    ]
    sim._ticker_halts = dict(snap.get("ticker_halts", {}))
    # Resting orders + impact state.
    if sim.order_ledger is not None and snap.get("pending_orders") is not None:
        sim.order_ledger.restore(snap["pending_orders"])
    sim._impact_offsets = dict(snap.get("impact_offsets", {}))
    sim._fx_offset = snap.get("fx_offset", 0.0)
    # Risk-engine ledger (None when the run has no risk engine: skip).
    if sim.risk_engine is not None and snap.get("risk") is not None:
        sim.risk_engine.restore(snap["risk"])
    # Stateful-behavior decision state. Only applied to behaviors that both
    # were captured and expose restore_state; any other keeps its
    # constructed state.
    behavior_state = snap.get("behaviors", {})
    for p in sim.participants:
        state = behavior_state.get(p.participant_id)
        if state is not None and hasattr(p.behavior, "restore_state"):
            p.behavior.restore_state(state)
    # Per-participant risk history (a snapshot without it restores with a
    # fresh lifecycle rather than failing).
    lifecycles = snap.get("lifecycles", {})
    for p in sim.participants:
        state = lifecycles.get(p.participant_id)
        if state is not None:
            p.lifecycle.restore_state(state)
    # Previous session's closing marks (the basis for start-of-day equity).
    sim._sod_marks = dict(snap.get("sod_marks", {}))
    # Buyback program counters, restored in place (the issuer kit shares the
    # object, so mutating it here reinstates the issuer's remaining capacity).
    for ticker, prog_state in snap.get("buyback_programs", {}).items():
        prog = sim._buyback_programs.get(ticker)
        if prog is not None:
            prog.shares_bought_this_fy = prog_state["shares_bought_this_fy"]
            prog.treasury_shares = prog_state["treasury_shares"]
    # Live-index engine roll-forward state + the per-day value history.
    if sim.index_engine is not None and snap.get("index_engine") is not None:
        sim.index_engine.restore_state(snap["index_engine"])
    sim.index_history = list(snap.get("index_history", []))
    # OTC dealer book. None in the snapshot means it was not built yet: remove
    # it, so the next OTC round builds it as the run did (a failed first OTC
    # day would otherwise leave its trades in the dealers' inventories).
    # Otherwise build it on demand for a fresh simulation, with the era config
    # at the restored cursor so it matches what the loop would build on its
    # next OTC round (a fresh sim has not stepped yet, so
    # ``_era_profile_today`` may be None), and reinstate exactly the
    # snapshot's dealers.
    if "dealer_book" in snap:
        dealer_state = snap["dealer_book"]
        if dealer_state is None:
            sim._dealer_book = None
        else:
            if sim._dealer_book is None:
                from ..core.orderbook.dealer_market import (
                    DealerBook, dealer_config_for_era,
                )
                from ..core.regulatory.era_profile import get_era_profile
                prof = sim._era_profile_today
                if prof is None and 0 <= sim.current_index < len(sim.tape):
                    prof = get_era_profile(sim.tape.dates[sim.current_index])
                sim._dealer_book = DealerBook(dealer_config_for_era(prof))
            sim._dealer_book.restore_state(dealer_state)
    sim.impact_saturation_count = snap.get("impact_saturation_count", 0)
    # Market-health counts, copied so two restores from one snapshot share no
    # list or dict. A snapshot without them keeps the constructed accumulator.
    health_state = snap.get("market_health")
    if health_state is not None:
        sim.market_health = MarketHealthAccumulator(**copy.deepcopy(health_state))
    # The AML monitor and the maker/taker policy, when both the snapshot and
    # the object carry the state (duck-typed, like the behaviors).
    compliance_state = snap.get("compliance")
    if (
        compliance_state is not None
        and sim.compliance is not None
        and hasattr(sim.compliance, "restore_state")
    ):
        sim.compliance.restore_state(compliance_state)
    policy_state = snap.get("maker_taker_policy")
    if (
        policy_state is not None
        and sim.maker_taker_policy is not None
        and hasattr(sim.maker_taker_policy, "restore_state")
    ):
        sim.maker_taker_policy.restore_state(policy_state)
    # The session's deals, in place (an index engine fixes whether it exists).
    if sim._deals_today is not None:
        sim._deals_today.clear()
        sim._deals_today.update(snap.get("deals_today") or {})
    sim._last_known_prices = dict(snap.get("last_known_prices", {}))
    # Each participant's fee engine is the one the loop assigned at the last
    # open, ``fee_engine_factory(day, participant)``; build it again for the
    # restored cursor, so an order placed before the next step holds what it
    # would have held. Before the first step there is none to rebuild.
    if sim.current_index > 0:
        opened = sim.tape.dates[sim.current_index - 1]
        for p in sim.participants:
            p.fee_engine = sim.fee_engine_factory(opened, p)
    # The restore replaced the half-applied day a failed step left, so the
    # simulation may step again.
    sim._corrupted = None
