"""
Background-participant heterogeneity.

Same-archetype background traders are made diverse (not identical) via a
deterministic per-participant ``personality`` derived from the participant id +
archetype params (risk tolerance, holding period, rebalancing cadence). The
derivation draws no randomness, so it is replay- and counterfactual-safe.
"""

from __future__ import annotations

from types import SimpleNamespace

from frontier_market.participants.behaviors.base import personality
from frontier_market.participants.registry import ParticipantRegistry


def _fake_archetype(tol="medium", hold=60, rebal=5):
    return SimpleNamespace(
        risk_tolerance=tol, avg_holding_period_days=hold, rebalancing_frequency_days=rebal
    )


def _fake_account(pid, holdings=None):
    return SimpleNamespace(participant_id=pid, holdings=holdings or {})


def test_personality_is_deterministic_per_id():
    acct, arch = _fake_account("alpha"), _fake_archetype()
    assert personality(acct, arch) == personality(acct, arch)


def test_same_archetype_participants_are_diverse():
    arch = _fake_archetype()
    pers = [personality(_fake_account(f"retail_{c}"), arch) for c in "abcde"]
    assert len({(p.size_mult, p.phase) for p in pers}) > 1   # per-id spread
    assert all(0.0 < p.size_mult <= 1.0 for p in pers)        # only ever shrinks


def test_risk_tolerance_orders_size():
    acct = _fake_account("fixed_id")
    low = personality(acct, _fake_archetype(tol="low"))
    high = personality(acct, _fake_archetype(tol="high"))
    assert high.size_mult > low.size_mult   # same id + horizon -> tolerance orders size


def test_cadence_warms_up_until_invested_then_gates():
    pers = personality(_fake_account("retail_cad"), _fake_archetype(rebal=5))
    # No positions -> always acts (forms the initial portfolio promptly).
    assert pers.acts_today(7, _fake_account("retail_cad"))
    # Once invested, a multi-day cadence skips at least one day.
    invested = _fake_account("retail_cad", holdings={"MZIM": 100})
    if pers.rebalance_every > 1:
        acted = [pers.acts_today(d, invested) for d in range(1, pers.rebalance_every * 2 + 1)]
        assert not all(acted)


def test_archetype_params_are_actually_used():
    # The three archetype params each move the personality.
    base = personality(_fake_account("z"), _fake_archetype(tol="medium", hold=60, rebal=5))
    assert personality(_fake_account("z"), _fake_archetype(tol="high", hold=60, rebal=5)).size_mult != base.size_mult
    assert personality(_fake_account("z"), _fake_archetype(tol="medium", hold=365, rebal=5)).size_mult != base.size_mult
    assert personality(_fake_account("z"), _fake_archetype(tol="medium", hold=60, rebal=20)).rebalance_every != base.rebalance_every


def test_real_roster_personalities_resolve():
    reg = ParticipantRegistry()
    for name in reg.list_archetypes():
        p = reg.build_participant(f"{name}_h", name, capital=10_000_000)
        pers = personality(p.account, p.archetype)
        assert 0.0 < pers.size_mult <= 1.0 and pers.rebalance_every >= 1
