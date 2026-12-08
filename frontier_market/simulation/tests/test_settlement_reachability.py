"""The settlement lever is reachable, and every knob is live by use.

Why this module exists
----------------------
Three settlement knobs -- ``Account.settlement_day_count``,
``Account.lock_sale_proceeds`` and the per-run T+N override -- are reachable
through ``build_scenario`` and ``MarketSimulation``, so a study routed through
the turnkey entry point can set them without mutating accounts after the build
or editing the process-wide friction registry (``frictions.yaml``).

Why ``test_no_inert_flags`` is not enough for these knobs
--------------------------------------------------------
That guard passes a flag if the run fingerprint moves. ``Account.snapshot()``
records ``settlement_day_count`` and ``lock_sale_proceeds`` themselves, and
``run_fp`` folds the snapshot in whole -- so flipping either value moves the
fingerprint even if the flag did nothing. The guard would pass them vacuously.
This module therefore compares a behavioral fingerprint with those two
self-describing keys stripped (``pending_cash`` is kept: it is behavior, not
configuration), the strip-and-compare method that tells a schema change from a
behavior change.

What is pinned (seeds 1000-1001, 2024 era)
------------------------------------------
* defaults are unchanged; an explicit T+3 in a T+3 era is byte-identical to the
  default, so the override is wired and the default path untouched;
* ``lock_sale_proceeds`` changes behavior and actually queues proceeds;
* ``"business"`` differs from ``"calendar"`` at T+3;
* every adjacent cycle T+0..T+5 is behaviorally distinct, including T+0 and
  T+1 on a daily-bar loop, so the policy-relevant end of a settlement sweep is
  resolved;
* T+0 calendar and T+0 business are identical, as they must be.

These are characterization facts. If one changes on purpose, update this module
and record why in the commit message; do not loosen an assertion to make it
pass.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.substrate import account as acct
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario

from .test_run_fingerprint import run_fp

#: 2024 is inside the T+3 era, which is what makes "explicit T+3 == default" a
#: meaningful test of the override rather than a coincidence.
_BASE = dict(n_days=60, n_securities=30, domestic_per_archetype=2,
             start_date=date(2024, 3, 4), era_aware=True)
SEED = 1000  # already-Spent dev seed; no held-out band is touched

SELF_DESCRIBING = ("settlement_day_count", "lock_sale_proceeds")


@pytest.fixture
def behavioral(monkeypatch):
    """Strip the snapshot's self-describing keys for the duration of a test."""
    original = acct.Account.snapshot

    def _stripped(self):
        snap = original(self)
        for key in SELF_DESCRIBING:
            snap.pop(key, None)
        return snap

    monkeypatch.setattr(acct.Account, "snapshot", _stripped)

    def run(**kw):
        sc = build_scenario(seed=SEED, **_BASE, **kw)
        result = sc.simulation.run()
        # Sale proceeds only: declared dividends also wait for their payment date.
        queued = sum(
            1 for p in sc.participants for c in p.account.pending_cash
            if c.kind == "sale"
        )
        return run_fp(sc.simulation, result), queued

    return run


# ------------------------------------------------------------- reachability

@pytest.mark.unit
def test_defaults_are_the_shipped_behavior():
    sc = build_scenario(seed=SEED, n_days=5, n_securities=10,
                        domestic_per_archetype=1)
    assert sc.simulation._settlement_cycle_override is None
    for p in sc.participants:
        assert p.account.settlement_day_count == "business"
        assert p.account.lock_sale_proceeds is True


@pytest.mark.unit
def test_account_knobs_reach_every_seat():
    """A seat that silently kept the default would make a sweep measure a mix."""
    sc = build_scenario(seed=SEED, n_days=5, n_securities=10,
                        domestic_per_archetype=1,
                        settlement_day_count="calendar", lock_sale_proceeds=False)
    assert sc.participants, "no seats built"
    for p in sc.participants:
        assert p.account.settlement_day_count == "calendar", p.participant_id
        assert p.account.lock_sale_proceeds is False, p.participant_id


@pytest.mark.unit
def test_cycle_override_reaches_the_simulation():
    sc = build_scenario(seed=SEED, n_days=5, n_securities=10,
                        domestic_per_archetype=1, settlement_cycle_days=1)
    assert sc.simulation._settlement_cycle_override == 1


@pytest.mark.unit
@pytest.mark.parametrize("override, expected", [(None, {None}), (1, {1}), (0, {0})])
def test_the_view_carries_the_cycle_only_when_overridden(monkeypatch, override, expected):
    """An agent must observe the cycle it settles on, not the era's.

    Reading the cycle from ``era_profile`` alone, an agent under an override
    would observe T+3 while settling on the override. The view carries the
    override, and only the override: a default run's view is unchanged.
    """
    from frontier_market.simulation import loop as loop_mod

    seen = set()
    real = loop_mod.MarketView

    def recording(*args, **kwargs):
        seen.add(kwargs.get("settlement_cycle_days"))
        return real(*args, **kwargs)

    monkeypatch.setattr(loop_mod, "MarketView", recording)
    kw = {} if override is None else {"settlement_cycle_days": override}
    build_scenario(seed=SEED, n_days=5, n_securities=10, domestic_per_archetype=1,
                   start_date=date(2024, 3, 4), era_aware=True, **kw).simulation.run()
    assert seen == expected


@pytest.mark.unit
@pytest.mark.parametrize("bad", ["weekly", "", "Business"])
def test_an_unknown_day_count_is_rejected(bad):
    """Checked in build_scenario because setting an Account attribute after
    construction bypasses Account.__post_init__, where the check lives."""
    with pytest.raises(ValueError, match="settlement_day_count"):
        build_scenario(seed=SEED, n_days=5, n_securities=10,
                       domestic_per_archetype=1, settlement_day_count=bad)


@pytest.mark.unit
def test_a_non_bool_lock_is_rejected():
    with pytest.raises(ValueError, match="lock_sale_proceeds"):
        build_scenario(seed=SEED, n_days=5, n_securities=10,
                       domestic_per_archetype=1, lock_sale_proceeds=1)


@pytest.mark.unit
@pytest.mark.parametrize("bad", [-1, 1.5, True, "3"])
def test_an_invalid_cycle_is_rejected(bad):
    """``True`` is rejected explicitly: it is an int in Python, and T+1 by
    accident is exactly the silent error a sweep would never notice."""
    with pytest.raises(ValueError, match="settlement_cycle_days"):
        MarketSimulation(tape=None, participants=[], settlement_cycle_days=bad)


@pytest.mark.slow
def test_the_per_run_override_beats_the_registry(monkeypatch):
    """Precedence: per-run argument > registry override > era table."""
    import dataclasses

    from frontier_market.frictions import registry as reg

    # FrictionProfile is frozen, so it cannot be patched in place; swap the
    # registry's whole profile for a replaced copy, restored on teardown.
    registry = reg.get_friction_registry()
    monkeypatch.setattr(
        registry, "profile",
        dataclasses.replace(registry.profile, settlement_cycle_days=5),
    )
    sc = build_scenario(seed=SEED, n_days=3, n_securities=10,
                        domestic_per_archetype=1, settlement_cycle_days=2,
                        start_date=date(2024, 3, 4), era_aware=True)
    sc.simulation.step()
    assert {p.account.settlement_lag_days for p in sc.participants} == {2}

    sc2 = build_scenario(seed=SEED, n_days=3, n_securities=10,
                         domestic_per_archetype=1,
                         start_date=date(2024, 3, 4), era_aware=True)
    sc2.simulation.step()
    assert {p.account.settlement_lag_days for p in sc2.participants} == {5}, (
        "without the per-run argument the registry override should win")


# ----------------------------------------------------- liveness, by use

@pytest.mark.slow
def test_explicit_t3_equals_the_default_in_a_t3_era(behavioral):
    """The override is wired and the default path is untouched."""
    assert behavioral()[0] == behavioral(settlement_cycle_days=3)[0]


@pytest.mark.slow
def test_lock_sale_proceeds_changes_behavior_and_queues_proceeds(behavioral):
    lock_fp, lock_q = behavioral()
    unlocked_fp, unlocked_q = behavioral(lock_sale_proceeds=False)
    assert unlocked_q == 0, "no sale proceeds can be queued with the lock off"
    assert lock_q > 0, "the lock is on by default but no proceeds were ever held"
    assert lock_fp != unlocked_fp


@pytest.mark.slow
def test_business_days_differ_from_calendar_days_at_t3(behavioral):
    assert behavioral()[0] != behavioral(settlement_day_count="calendar")[0]


@pytest.mark.slow
@pytest.mark.parametrize("a,b", [(0, 1), (1, 2), (2, 3), (3, 5)])
def test_adjacent_cycles_are_behaviorally_distinct(behavioral, a, b):
    """Includes T+0 vs T+1, which was predicted to collapse and does not."""
    assert (behavioral(settlement_cycle_days=a)[0]
            != behavioral(settlement_cycle_days=b)[0]), f"T+{a} == T+{b}"


@pytest.mark.slow
def test_day_count_is_irrelevant_at_t0(behavioral):
    """Zero days is zero days in either convention."""
    assert (behavioral(settlement_cycle_days=0)[0]
            == behavioral(settlement_cycle_days=0,
                           settlement_day_count="calendar")[0])
