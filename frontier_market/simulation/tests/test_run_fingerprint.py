"""Reproducibility + frozen-baseline regression for the simulation loop.

Why this exists
---------------
``synthetic/tests/test_reproducibility_all.py`` proves the *world generator* is a
pure function of (seed, parameters). This module proves the same for the *loop*
that trades over it -- every published number comes out of the loop, not the
generator -- and freezes a fingerprint per default configuration, so a change
that moves a default must update the frozen value and say why in the commit
message. Without it, a default change is indistinguishable from a bug.

Four layers
  1. ``test_run_reproducible``          -- the seed x era x flag matrix, twice,
                                           identical.
  2. ``test_step_by_step_equals_run``   -- ``run()`` == N x ``step()``.
  3. ``test_frozen_default_fingerprints``-- Default-config runs hash to a frozen
                                           value.
  4. ``test_cross_process_run_identical``-- two fresh interpreters, different
                                           PYTHONHASHSEED, identical fingerprint.

Algorithm / data structure
--------------------------
Equality is checked with the same canonical, memory-address-free normalizer the
synthetic suite uses -- ``canon`` (recursive: dataclass -> field dict, enum ->
[type, name], date -> isoformat, float -> ``repr`` for full precision, fallback
to sorted ``__dict__`` so no ``0x...`` addresses leak) folded into a SHA-256
over a sort-keyed JSON dump. It is imported, not re-implemented, so the two
suites can never disagree about what "identical" means.

What is not folded into ``run_fp``
----------------------------------
The event log. It is reproducible -- the run id derives from the seed, the
event id from ``(correlation_id, sequence_number)``, the timestamp from the
simulated tape date -- as ``test_event_identity_is_reproducible``,
``test_event_timestamps_are_simulated_not_wall_clock`` and
``test_snapshot_round_trips_the_event_log`` assert directly.

It stays out of ``run_fp`` because the frozen baselines answer a different
question -- "did the numbers a study reports move" -- and folding in the log
would make every added or reworded event a default moved event. The two
properties are tested separately.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import textwrap
from datetime import date

import pytest

# Reuse the canonical normalizer rather than writing a second one -- if these
# ever diverge, "identical" would mean two different things in one repo.
from frontier_market.synthetic.tests.test_reproducibility_all import (
    canon,
    fp,
)
from frontier_market.simulation.scenario import build_scenario


# ---------------------------------------------------------------------------
# Run fingerprint
# ---------------------------------------------------------------------------


def run_fp(sim, result) -> str:
    """Canonical fingerprint of a completed run.

    Covers everything a study would report: the run summary, every participant
    ledger (via ``Account.snapshot()``, which is the account's own definition of
    its serializable state), and the terminal price vector. It excludes the
    event log -- see the module docstring.
    """
    return fp(
        {
            "steps": result.steps,
            "reason": result.reason,
            "final_equity": {k: canon(v) for k, v in sorted(result.final_equity.items())},
            "accounts": {
                p.participant_id: canon(p.account.snapshot())
                for p in sorted(sim.participants, key=lambda x: x.participant_id)
            },
            "terminal_prices": {
                t: canon(v) for t, v in sorted(sim.prices().items())
            },
        }
    )


def _run(**kw) -> str:
    sc = build_scenario(**kw)
    return run_fp(sc.simulation, sc.simulation.run())


# ---------------------------------------------------------------------------
# 1. Determinism matrix: seed x era x feature flag
# ---------------------------------------------------------------------------

# Kept small on purpose -- this runs on every commit. The long-horizon behavior
# it is protecting is covered by the soak tier, not here.
_BASE = dict(n_days=40, n_securities=30, domestic_per_archetype=2)

MATRIX = {
    "default_seed0": dict(_BASE, seed=0),
    "default_seed7": dict(_BASE, seed=7),
    # Era coverage: one per matching mode (OTC_DEALER / CALL_OVER /
    # CONTINUOUS_LOB), because execution routes through different code per era.
    "era_1935_otc": dict(_BASE, seed=3, start_date=date(1935, 3, 4)),
    "era_1985_callover": dict(_BASE, seed=3, start_date=date(1985, 3, 4)),
    "era_2024_lob": dict(_BASE, seed=3, start_date=date(2024, 3, 4)),
    # Feature flags that alter the loop's execution path.
    "indices": dict(_BASE, seed=5, n_securities=40, compute_indices=True),
    # 600 days from 2024: the buyback generator is sparse, and a shorter horizon
    # produces no program, no issuer and no buyback, so the entry would assert
    # reproducibility against a run containing none. Pinned non-vacuous by
    # ``test_the_buyback_matrix_entry_actually_buys_back``.
    "buybacks": dict(_BASE, seed=0, n_days=600, buybacks=True,
                     start_date=date(2024, 1, 2)),
    "foreign_fx": dict(_BASE, seed=5, n_foreign=2, foreign_currencies=["USD"]),
    "market_makers": dict(_BASE, seed=5, with_market_makers=2),
    "resting_orders": dict(_BASE, seed=5, enable_resting_orders=True),
    "vol_clustering": dict(_BASE, seed=5, vol_clustering=True),
    "compliance": dict(_BASE, seed=5, compliance=True),
    "dynamic_universe": dict(_BASE, seed=5, dynamic_universe=True),
    "liquidity_capped": dict(_BASE, seed=5, max_participation=0.2,
                             turnover_ratio=4e-4),
}


@pytest.mark.unit
def test_the_buyback_matrix_entry_actually_buys_back():
    """A determinism entry must exercise the thing it is named after.

    A run with no program, issuer or buyback would be a second copy of the
    default configuration wearing a flag that does nothing, and it would pass
    however broken the buyback machinery became.
    """
    sc = build_scenario(**MATRIX["buybacks"])
    sc.simulation.record_events = True
    assert sc.world.buyback_programs, "world generated no buyback programs"
    assert sc.simulation._buyback_programs, "no program reached the loop"
    issuers = [
        p for p in sc.participants
        if getattr(p.archetype, "name", None) == "issuer"
    ]
    assert issuers, "no issuer participant was seated"

    sc.simulation.run()
    executed = sum(
        1 for e in sc.simulation.event_log.events()
        if "BUYBACK" in str(e.event_type)
    )
    assert executed > 0, "the issuer never executed a single buyback"


@pytest.mark.parametrize("name", sorted(MATRIX))
def test_run_reproducible(name):
    """Same inputs twice -> byte-identical fingerprint."""
    kw = MATRIX[name]
    a, b = _run(**kw), _run(**kw)
    assert a == b, (
        f"{name}: two identical build_scenario(**{kw}) runs produced different "
        f"fingerprints ({a} vs {b}) -> nondeterminism in the loop"
    )


# ---------------------------------------------------------------------------
# 2. run() must equal N x step()
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_step_by_step_equals_run():
    """Driving the loop manually must land in exactly the same state.

    ``step()`` is the unit of simulation and ``run()`` is a loop over it; if
    they diverge, every incremental/interactive consumer silently disagrees with
    the batch path.
    """
    kw = dict(_BASE, seed=11)

    sc_a = build_scenario(**kw)
    res_a = sc_a.simulation.run()

    sc_b = build_scenario(**kw)
    sim_b = sc_b.simulation
    steps = 0
    while sim_b.step():
        steps += 1
    # run() reports the number of completed steps; stepping manually until the
    # tape is exhausted must complete the same number.
    assert steps == res_a.steps, (
        f"manual stepping completed {steps} steps, run() reported {res_a.steps}"
    )

    # ``run()`` builds RunResult itself, so compare the state manual stepping
    # actually produced: the ledgers and the terminal prices.
    def _state(sim):
        return fp({
            "accounts": {p.participant_id: canon(p.account.snapshot())
                         for p in sorted(sim.participants,
                                         key=lambda x: x.participant_id)},
            "terminal_prices": {t: canon(v)
                                for t, v in sorted(sim.prices().items())},
        })

    assert _state(sc_a.simulation) == _state(sim_b), (
        "run() and step()-until-exhausted produced different final state"
    )


# ---------------------------------------------------------------------------
# 3. Frozen baselines for default configurations
# ---------------------------------------------------------------------------

# Frozen fingerprints of the default configurations. A change to one is a
# default moved event: update the value and record what moved and why in the
# commit message.
#
# The fingerprint folds in ``Account.snapshot()`` wholesale, so it cannot by
# itself distinguish "a number moved" from "the snapshot schema grew": both
# present as a changed hash. Before accepting a rehash, recompute the old
# fingerprint with any new snapshot keys stripped; if it reproduces the old
# hash, only the schema moved.
#
# ``era_1985_callover`` is the only configuration in a call-over era, so it
# alone moves with the call-over seats' opening portfolios.
FROZEN_DEFAULTS = {
    "default_seed0": "551086442ae0341138f1c3172f3118778fae45ed0e6a09c7aa5b41dc050a7065",
    "era_1935_otc": "aaad3d8afa613c9a3244d40c89f10f76ecaf9970e11a3995b39a07b62ed52b38",
    "era_1985_callover": "1475d9341aa4e642d7bf6252ca7f75ad8761b9a267ea394798eec70287439c41",
    "era_2024_lob": "4d0f2d9388aaf9272e908b80d81d3dec12ac33837df7f2b46237593c5177d28d",
}


@pytest.mark.parametrize("name", sorted(FROZEN_DEFAULTS))
def test_frozen_default_fingerprints(name):
    expected = FROZEN_DEFAULTS[name]
    actual = _run(**MATRIX[name])
    assert actual == expected, (
        f"{name}: DEFAULT-config run output changed (got {actual}, expected "
        f"{expected}). If a default changed on purpose, update FROZEN_DEFAULTS "
        f"and record why in the commit message."
    )


def _sum_left_to_right(iterable, start=0):
    """Python 3.11's float sum: each item added in turn, uncompensated."""
    total = start
    for x in iterable:
        total = total + x
    return total


@pytest.mark.parametrize("name", sorted(FROZEN_DEFAULTS))
def test_frozen_fingerprints_hold_under_left_to_right_float_addition(name, monkeypatch):
    """The frozen values do not depend on how the built-in ``sum()`` adds floats.

    Python 3.12 made the built-in sum of floats compensated; 3.11 adds left to
    right, so a float total reached through ``sum()`` differs in the last bit
    between the two. Float totals go through ``infrastructure.exact_sum``
    (``math.fsum``), which is the same on every version. Here the built-in is
    replaced by 3.11's addition, so on 3.12 and later a float total that
    bypasses ``exact_sum`` moves a frozen fingerprint and fails this test.
    """
    import builtins

    monkeypatch.setattr(builtins, "sum", _sum_left_to_right)
    assert _run(**MATRIX[name]) == FROZEN_DEFAULTS[name], (
        f"{name}: the run changed when sum() added floats left to right, so a "
        "float total in its path does not use infrastructure.exact_sum"
    )


def print_frozen_defaults() -> dict:
    """Helper to (re)generate the frozen table. Not a test."""
    return {name: _run(**MATRIX[name]) for name in sorted(FROZEN_DEFAULTS)}


# ---------------------------------------------------------------------------
# 4. Cross-process determinism
# ---------------------------------------------------------------------------

# Paths are derived from what the parent actually imported, and the parent's
# sys.path is injected, so the child resolves the package identically under a
# non-canonical layout. Same rationale as the synthetic suite's child template.
_SCENARIO_MODULE = build_scenario.__module__

_CHILD = textwrap.dedent(
    """
    import sys
    sys.path[:0] = {paths!r}
    import hashlib, json
    from {scenario_mod} import build_scenario
    sc = build_scenario(seed=42, n_days=40, n_securities=30,
                        domestic_per_archetype=2)
    s = sc.simulation
    res = s.run()
    px = s.prices()
    blob = repr(sorted(
        (p.participant_id,
         repr(float(p.account.cash)),
         repr(float(p.account.equity(px))),
         sorted((k, repr(float(v))) for k, v in p.account.holdings.items()))
        for p in s.participants
    ))
    print(hashlib.sha256(blob.encode("utf-8")).hexdigest())
    """
)


def _run_child(hashseed: str) -> str:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = hashseed
    out = subprocess.run(
        [sys.executable, "-c",
         _CHILD.format(paths=list(sys.path), scenario_mod=_SCENARIO_MODULE)],
        capture_output=True, text=True, env=env, check=True,
    )
    return out.stdout.strip()


@pytest.mark.slow
def test_cross_process_run_identical():
    """Different PYTHONHASHSEED, fresh interpreters -> identical ledgers.

    Catches global-state and dict/set-ordering leaks that an in-process repeat
    cannot: within one process the same insertion order recurs by accident.
    """
    h0 = _run_child("0")
    h1 = _run_child("123456789")
    assert h0 and h0 == h1, (
        "run fingerprint differs across processes with different PYTHONHASHSEED "
        f"({h0!r} vs {h1!r}) -> a global-state / hash-ordering leak in the loop"
    )


# ---------------------------------------------------------------------------
# 5. Event identity is reproducible
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_event_identity_is_reproducible():
    """Two identical-seed runs produce identical audit trails.

    The run id derives from the seed, the event id from
    ``(correlation_id, sequence_number)``, and the timestamp from the simulated
    tape date, so ids, hashes and timestamps all match across two runs of the
    same seed. An event log that cannot be diffed against another run loses
    most of the value of event sourcing.
    """
    kw = dict(n_days=10, n_securities=30, seed=21, domestic_per_archetype=2)
    a, b = build_scenario(**kw), build_scenario(**kw)
    a.simulation.record_events = True
    b.simulation.record_events = True
    res_a, res_b = a.simulation.run(), b.simulation.run()

    assert run_fp(a.simulation, res_a) == run_fp(b.simulation, res_b)
    assert a.simulation.event_log.run_id == b.simulation.event_log.run_id

    ev_a = a.simulation.event_log.events()
    ev_b = b.simulation.event_log.events()
    assert ev_a, "no events recorded; this test would pass vacuously"
    assert [(e.event_id, e.content_hash) for e in ev_a] == [
        (e.event_id, e.content_hash) for e in ev_b
    ]
    # Unique despite being derived -- derivation must not collapse ids.
    assert len({e.event_id for e in ev_a}) == len(ev_a)


def test_event_timestamps_are_simulated_not_wall_clock():
    """A 1935 trade must not carry a 2026 timestamp.

    ``datetime.now()`` in an event stamp is both a reproducibility defect and a
    factual one: it dates a simulated event to the moment the simulation
    happened to be run.
    """
    sc = build_scenario(seed=3, n_days=10, n_securities=30,
                        start_date=date(1935, 6, 3))
    sc.simulation.record_events = True
    sc.simulation.run()
    events = sc.simulation.event_log.events()
    assert events
    years = {e.timestamp.year for e in events}
    assert years == {1935}, f"expected 1935 stamps, got {sorted(years)}"


def test_snapshot_round_trips_the_event_log():
    """``restore()`` keeps the audit trail: the run id and the events.

    A snapshot that dropped them would restore a simulation that looked
    perfect numerically and had no history.
    """
    from frontier_market.simulation.snapshot import restore, snapshot

    kw = dict(n_days=40, n_securities=30, seed=11, domestic_per_archetype=2)
    src = build_scenario(**kw).simulation
    src.record_events = True
    for _ in range(20):
        src.step()
    snap = snapshot(src)

    dst = build_scenario(**kw).simulation
    dst.record_events = True
    restore(dst, snap)

    assert len(dst.event_log.events()) == len(src.event_log.events()) > 0
    assert dst.event_log.run_id == src.event_log.run_id
    assert [(e.event_id, e.content_hash) for e in dst.event_log.events()] == [
        (e.event_id, e.content_hash) for e in src.event_log.events()
    ]

    # Continuing after a restore must not mint colliding ids.
    for _ in range(5):
        dst.step()
    ids = [e.event_id for e in dst.event_log.events()]
    assert len(set(ids)) == len(ids)
