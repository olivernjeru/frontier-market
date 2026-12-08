"""Tests for the turnkey scenario bundler (Deliverable E)."""

from __future__ import annotations

from datetime import date

from frontier_market.simulation.scenario import Scenario, build_scenario


def test_bundles_runnable_sim_with_roster():
    sc = build_scenario(
        seed=3, start_date=date(2024, 1, 2), n_days=60, n_securities=30,
        domestic_per_archetype=2, n_foreign=3, foreign_currencies=["USD", "EUR"],
        realism_preset="coupled", dynamic_universe=True)
    assert isinstance(sc, Scenario)
    assert len(sc.participants) > 0
    assert len(sc.tape.closes) > 0
    # Foreign cohort wired in (modern era admits foreign_investor).
    n_foreign = sum(1 for p in sc.participants
                    if getattr(p.archetype, "name", "") == "foreign_investor")
    assert n_foreign == 3
    result = sc.simulation.run()
    assert result.steps > 0


def test_old_era_excludes_foreign_cohort():
    # 1960 (regional era) does not admit foreign_investor.
    sc = build_scenario(seed=3, start_date=date(1960, 1, 4), n_days=30,
                        n_securities=25, n_foreign=3, foreign_currencies=["USD"])
    n_foreign = sum(1 for p in sc.participants
                    if getattr(p.archetype, "name", "") == "foreign_investor")
    assert n_foreign == 0
    assert len(sc.participants) > 0
    assert sc.simulation.run().steps > 0


def test_reproducible():
    kw = dict(seed=5, start_date=date(2024, 1, 2), n_days=40, n_securities=30)
    a = build_scenario(**kw)
    b = build_scenario(**kw)
    tk = next(iter(a.tape.closes))
    assert a.tape.closes[tk] == b.tape.closes[tk]
    assert [p.participant_id for p in a.participants] == \
        [p.participant_id for p in b.participants]
