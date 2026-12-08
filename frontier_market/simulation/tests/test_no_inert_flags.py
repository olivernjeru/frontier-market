"""Every opt-in flag must demonstrably DO something.

Why this exists
---------------
A feature can be implemented, documented, unit-tested, exposed as a flag --
and inert: unreachable from ``build_scenario``, absorbed by a cap, or
exercised by a guard that passes with its subject disarmed. The common shape
is general enough to test directly: **a flag that changes nothing observable
is a bug, whatever its implementation looks like.**

What "observable" means here
----------------------------
Two levels, because requiring a fingerprint move would be wrong. Some flags
correctly leave every number identical -- ``simulate_fx`` publishes an exchange
rate that no domestic behavior reads, which is why wiring it is safe. So a
flag passes if it changes the run
fingerprint **or** any probed simulation attribute.

What this is not
----------------
A floor, not a substitute for per-feature tests. It proves a flag does
*something*, never that it does the *right* thing, and a flag with several
effects still passes on any one of them. Verified by disarming wirings:
stripping ``cash_interest_rates`` and ``calendar`` from the loop is caught
here, but stripping ``news_by_date`` is not -- ``news=True`` also changes the
generated tape, so the flag still moves an observable while its loop wiring is
gone. That case is caught by
``test_opt_in_integrations.TestNewsAndCalendarTurnkey`` instead. Keep both.

Algorithm
---------
For each flag: build the scenario twice, once default and once with the flag
on, snapshot a fixed set of observable attributes plus the run fingerprint, and
assert the pair differs. O(flags) full runs, so the horizon is kept short and
the whole module is marked ``slow``.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.simulation.scenario import build_scenario
from frontier_market.synthetic.news import NewsConfig

from .test_run_fingerprint import run_fp

_BASE = dict(
    n_days=40, n_securities=30, domestic_per_archetype=2, seed=5,
    start_date=date(2024, 1, 2),
)

#: Boolean opt-in flags on ``build_scenario`` that are expected to have a
#: visible effect in a short default-era run.
FLAGS = [
    "vol_clustering",
    "compute_indices",
    "compliance",
    "risk_engine",
    "slb_market",
    "tier_map",
    "cash_interest",
    "news",
    "event_calendar",
    "simulate_fx",
    "dynamic_universe",
    # The only channel by which one participant's actions change another's
    # payoff in a CONTINUOUS_LOB era. It passes here through the run
    # fingerprint (impact moves prices, which run_fp folds in) -- not through a
    # build-time observable: ``sim._impact is not None`` would be satisfied by
    # allocating the overlay rather than by using it, the weakness the
    # ``resting_orders_submitted`` note below describes.
    "endogenous_impact",
]

#: Knobs probed with a value: those that are not booleans, so ``test_every_
#: boolean_flag_is_accounted_for`` cannot see them, and booleans that default
#: to ``True``, probed with ``False``. Hand-listed, name -> (value to probe
#: with, extra kwargs the knob requires). Each is checked exactly like a
#: boolean flag; ``test_the_valued_flags_still_exist`` stops the list rotting.
VALUED_FLAGS = {
    "passive_limit_bps": (25.0, {"enable_resting_orders": True}),
    # ``settlement_day_count`` passes here vacuously: the account snapshot
    # records it, and run_fp folds the snapshot in whole. Probed with the
    # non-default "calendar". ``settlement_cycle_days`` moves behavior
    # genuinely -- every adjacent cycle T+0..T+5 was measured distinct. Both
    # are guarded by use in ``test_settlement_reachability.py``; these entries
    # keep the declared-knob list complete.
    "settlement_day_count": ("calendar", {}),
    "settlement_cycle_days": (1, {}),
    # ``lock_sale_proceeds`` defaults to ``True`` (both settlement legs at T+N),
    # so it is probed off. It too passes here vacuously (the snapshot records
    # it); ``test_settlement_reachability.py`` requires behavior to move.
    "lock_sale_proceeds": (False, {}),
    # News-day effects: each needs the news stream it scales.
    "news_spread_widening": (1.0, {"news": True}),
    "news_config": (NewsConfig(news_volume_beta=3.0), {"news": True}),
}

#: Flags not in ``FLAGS``, each with the measured reason. These are the
#: exceptions -- writing them down is the point, because an
#: undocumented exception is indistinguishable from an undetected bug.
#:
#: ``index_halt_on_breaker``
#:     A modifier of ``compute_indices``: it only changes a run in which the
#:     INDEX-20 circuit breaker actually fires. Alone it is correctly inert.
#:     Covered by ``test_opt_in_integrations.TestIndexEngineInLoop``.
#: ``buybacks``
#:     Needs ~600 bars before the generator schedules a program at all, so it
#:     cannot bind at this module's horizon.
#:     Covered instead by
#:     ``test_run_fingerprint.test_the_buyback_matrix_entry_actually_buys_back``.
#: ``era_aware``
#:     Defaults to ``True``, so it is not an opt-in flag.
#: ``enable_resting_orders``
#:     A modifier, like ``index_halt_on_breaker``. It wires the ledger, but
#:     every directional behavior quotes at the tape price, so nothing is
#:     non-marketable and nothing rests. It needs a partner --
#:     ``with_market_makers > 0`` or ``passive_limit_bps``, both of which
#:     quote away from the mid. ``_observable`` counts orders submitted, not the existence of the
#:     ledger object, so the flag is excused here rather than passing
#:     vacuously.
#:     Exercised by ``test_resting_order_policy.py``, which asserts both halves
#:     (nothing rests alone; the maker and ``passive_limit_bps`` both rest).
KNOWN_INERT_AT_THIS_HORIZON = {
    "index_halt_on_breaker", "buybacks", "era_aware", "enable_resting_orders",
}


def _observable(sc) -> dict:
    """A fixed snapshot of what a flag could plausibly change."""
    sim = sc.simulation
    return {
        "tape_closes": repr(sc.tape.closes),
        "roster_size": len(sc.participants),
        "fx_levels": len(sim._fx_levels),
        "fx_by_pair": len(sim._fx_by_pair),
        "news_by_date": len(sim._news_by_date),
        "calendar": sim.calendar is not None,
        "cash_rates": len(sim._cash_rates),
        "tier_map": len(sim.tier_map),
        "slb_market": sim.slb_market is not None,
        "risk_engine": sim.risk_engine is not None,
        "index_engine": sim.index_engine is not None,
        "compliance": sim.compliance is not None,
        # Orders submitted, not "a ledger object exists".
        #
        # Not ``sim.order_ledger is not None``: ``enable_resting_orders=True``
        # constructs a ledger whether or not anything rests, so that would pass
        # the flag while it rests no orders. An observable satisfied by
        # allocating the feature's object rather than by using it cannot
        # distinguish a wired flag from an inert one, which is this module's
        # whole job.
        "resting_orders_submitted": len(sim.order_ledger.snapshot()["orders"])
        if sim.order_ledger is not None else -1,
        "active_mask": len(sim._active_mask or {}),
        "ca_by_step": len(sim._ca_by_step),
        "buyback_programs": len(sim._buyback_programs),
    }


def _probe(**kw):
    sc = build_scenario(**_BASE, **kw)
    state = _observable(sc)
    return run_fp(sc.simulation, sc.simulation.run()), state


@pytest.fixture(scope="module")
def baseline():
    return _probe()


@pytest.mark.slow
@pytest.mark.parametrize("flag", FLAGS)
def test_the_flag_changes_something(flag, baseline):
    base_fp, base_state = baseline
    flag_fp, flag_state = _probe(**{flag: True})

    moved = [k for k in base_state if base_state[k] != flag_state[k]]
    assert flag_fp != base_fp or moved, (
        f"build_scenario({flag}=True) changed NOTHING -- neither the run "
        f"fingerprint nor any observable attribute. Either the flag is not "
        f"wired, or it cannot bind at this horizon (in which case add it to "
        f"KNOWN_INERT_AT_THIS_HORIZON with the measured reason and point at "
        f"the test that does exercise it)."
    )


@pytest.mark.slow
@pytest.mark.parametrize("flag", sorted(VALUED_FLAGS))
def test_the_valued_flag_changes_something(flag, baseline):
    """Same bar as the boolean flags, for the knobs that take a value.

    The baseline must already carry ``extra``. Comparing against
    the module-level baseline instead would re-create the exact vacuous pass
    this module was just repaired for: ``passive_limit_bps`` requires
    ``enable_resting_orders=True``, and that partner flag moves an observable
    all by itself -- so the pair would "change something" with the knob
    completely disarmed. Verified: with ``_shape_order`` ignoring the knob,
    the module-level comparison passes and this one fails.

    The baseline fixture is still requested, so the two stay in one place if
    the ``extra``-free case ever becomes checkable.
    """
    value, extra = VALUED_FLAGS[flag]
    partner_fp, partner_state = _probe(**extra)
    flag_fp, flag_state = _probe(**{flag: value}, **extra)

    moved = [k for k in partner_state if partner_state[k] != flag_state[k]]
    assert flag_fp != partner_fp or moved, (
        f"build_scenario({flag}={value!r}) changed NOTHING beyond what "
        f"{extra} already changes on its own."
    )


@pytest.mark.unit
def test_the_valued_flags_still_exist():
    """The hand-maintained half cannot silently rot."""
    import inspect

    params = inspect.signature(build_scenario).parameters
    missing = sorted(set(VALUED_FLAGS) - set(params))
    assert not missing, (
        f"VALUED_FLAGS names parameters build_scenario no longer has: {missing}"
    )


@pytest.mark.unit
def test_the_exception_list_is_not_a_dumping_ground():
    """The exception list must stay small and must not overlap FLAGS."""
    assert not (set(FLAGS) & KNOWN_INERT_AT_THIS_HORIZON)
    assert not (set(VALUED_FLAGS) & KNOWN_INERT_AT_THIS_HORIZON)
    assert len(KNOWN_INERT_AT_THIS_HORIZON) <= 4, (
        "the inert-flag exception list is growing; every entry is a flag whose "
        "effect nothing checks at this horizon"
    )


@pytest.mark.unit
def test_every_boolean_flag_is_accounted_for():
    """No flag may be added to ``build_scenario`` without a verdict here.

    This is what stops the module going stale the moment someone adds a
    feature -- the failure mode of every hand-maintained list in this
    repository so far.
    """
    import inspect

    params = inspect.signature(build_scenario).parameters
    booleans = {
        name for name, p in params.items()
        if isinstance(p.default, bool)
    }
    unaccounted = (booleans - set(FLAGS) - set(VALUED_FLAGS)
                   - KNOWN_INERT_AT_THIS_HORIZON)
    assert not unaccounted, (
        f"these boolean build_scenario flags are neither exercised nor "
        f"excused: {sorted(unaccounted)}. Add each to FLAGS (or, if it "
        "defaults to True, to VALUED_FLAGS probed with False), or to "
        "KNOWN_INERT_AT_THIS_HORIZON with the measured reason."
    )
    # Note the derivation only reaches booleans. A knob that takes a value
    # (``passive_limit_bps``) is invisible to it, which is why VALUED_FLAGS is
    # hand-maintained and guarded separately. A parameter defaulting to None
    # cannot be swept automatically -- most such defaults (``start_date``,
    # ``turnover_ratio``, ``foreign_currencies``) are configuration rather than
    # feature switches, and probing them all would fail on things that are
    # correctly inert.
