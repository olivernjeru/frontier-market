"""The contract every ``build_scenario`` parameter must honor.

The rule
--------
A documented parameter must **do what it says or refuse the call**. Silently
accepting a value and then ignoring it is the worst of the three outcomes,
because the caller's study is then measuring something other than what they
configured -- and nothing anywhere says so.

The tests below pin it: ``n_securities`` is honored (it wins over the era's
listings regime); an unknown ``extra_archetypes`` name is rejected rather than
swallowed, and so is one the default mix seats or one listed twice;
``n_days=0`` is rejected like a negative horizon;
``dynamic_universe=True`` alone lists and delists names at the eras' rates.

How a standing violation is encoded
-----------------------------------
As ``xfail(strict=True)``. That states the intended contract as a normal
assertion, keeps the suite green while the defect stands, and **fails the moment
the defect is fixed** -- forcing whoever fixes it to come here and promote the
test. A characterization test that merely asserts the bug would go on passing
after the fix and quietly stop meaning anything.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.core.regulatory.era_profile import (
    REGIONAL_DELISTING_DATE,
)
from frontier_market.simulation.scenario import build_scenario


# ---------------------------------------------------------------------------
# Contracts that hold -- the standard every parameter must meet
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "kwargs, expected_fragment",
    [
        (dict(n_days=-10), "n_days"),
        (dict(turnover_ratio=0.0), "turnover_ratio"),
        (dict(turnover_ratio=-1.0), "turnover_ratio"),
        (dict(max_participation=0.0), "max_participation"),
        (dict(max_participation=-0.5), "max_participation"),
        (dict(realism_preset="nonsense"), "realism_preset"),
        (dict(n_securities=5, compute_indices=True), "compute_indices"),
    ],
)
def test_invalid_values_raise_a_named_error(kwargs, expected_fragment):
    """A rejected value must name itself in the message.

    ``ValueError("bad input")`` is nearly as unhelpful as silence; the caller
    needs to know which knob they got wrong.
    """
    base = dict(seed=1, n_days=10, n_securities=30)
    base.update(kwargs)
    with pytest.raises(ValueError) as exc:
        build_scenario(**base)
    assert expected_fragment in str(exc.value)


@pytest.mark.unit
def test_known_archetype_names_produce_seats():
    """The positive case, so the negative case below is unambiguous."""
    sc = build_scenario(seed=1, n_days=5, n_securities=30,
                        extra_archetypes=("passive_investor", "long_short_fund"))
    ids = {p.participant_id for p in sc.simulation.participants}
    assert "passive_investor_1" in ids
    assert "long_short_fund_1" in ids


@pytest.mark.unit
def test_era_gating_is_honored_not_silent():
    """An archetype the era forbids must be absent -- this IS correct today.

    Distinguished from the typo case below: era-gating is a documented,
    intentional filter, whereas an unknown name is a caller error.
    """
    modern = build_scenario(seed=1, n_days=5, n_securities=30,
                            start_date=date(2024, 3, 4))
    archaic = build_scenario(seed=1, n_days=5, n_securities=30,
                             start_date=date(1935, 3, 4))
    modern_types = {p.participant_id.rsplit("_", 1)[0]
                    for p in modern.simulation.participants}
    archaic_types = {p.participant_id.rsplit("_", 1)[0]
                     for p in archaic.simulation.participants}
    assert "proprietary_trader" in modern_types
    assert "proprietary_trader" not in archaic_types
    assert archaic_types < modern_types


# ---------------------------------------------------------------------------
# Parameters that must do what they say
# ---------------------------------------------------------------------------


# A size given wins over the era's listings regime: 60, the size of a world that
# is not era-aware, included.
@pytest.mark.unit
@pytest.mark.parametrize("requested", [30, 60, 100])
def test_n_securities_is_honored_or_rejected(requested):
    sc = build_scenario(seed=1, n_days=3, n_securities=requested)
    assert len(sc.world.securities) == requested


@pytest.mark.unit
def test_no_size_given_takes_the_eras_listed_count():
    from frontier_market.core.regulatory.era_profile import get_era_profile

    for sc in (build_scenario(seed=1, n_days=3),
               build_scenario(seed=1, n_days=3, n_securities=None)):
        era = get_era_profile(sc.tape.dates[0])
        assert len(sc.world.securities) == era.typical_listed_count
    off = build_scenario(seed=1, n_days=3, n_securities=None, era_aware=False)
    assert len(off.world.securities) == 60


@pytest.mark.unit
def test_n_securities_is_honored_when_the_era_universe_is_off():
    """Proves the parameter itself works with the era universe off."""
    from frontier_market.synthetic.world import SyntheticMarket

    for n in (12, 30, 100):
        w = SyntheticMarket.generate(seed=1, n_days=3, n_securities=n,
                                     daily_only=True, era_aware_universe=False,
                                     build_indices=False)
        assert len(w.securities) == n


@pytest.mark.unit
def test_unknown_extra_archetype_is_rejected():
    with pytest.raises(ValueError) as exc:
        build_scenario(seed=1, n_days=5, n_securities=30,
                       extra_archetypes=("definitely_not_an_archetype",))
    assert "definitely_not_an_archetype" in str(exc.value)


@pytest.mark.unit
def test_an_extra_archetype_the_default_mix_seats_or_listed_twice_is_rejected():
    """Either would seat a second participant under each of its ids."""
    with pytest.raises(ValueError, match=r"\['retail'\] are in the default mix"):
        build_scenario(seed=1, n_days=5, n_securities=30, extra_archetypes=("retail",))
    with pytest.raises(ValueError, match=r"lists \['passive_investor'\] more than once"):
        build_scenario(seed=1, n_days=5, n_securities=30,
                       extra_archetypes=("passive_investor", "passive_investor"))


@pytest.mark.unit
def test_zero_days_is_rejected_like_negative_days():
    with pytest.raises(ValueError) as exc:
        build_scenario(seed=1, n_days=0, n_securities=30)
    assert "n_days" in str(exc.value)


@pytest.mark.unit
def test_dynamic_universe_actually_produces_lifecycle_events():
    """Over a long modern horizon, something lists or delists.

    Without a ``lifecycle_config`` the probabilities come from the eras'
    listing and delisting rates (``LifecycleConfig.era_default``).
    """
    sc = build_scenario(seed=5, n_days=2000, n_securities=40,
                        dynamic_universe=True)
    assert sc.world.listings() or sc.world.delistings()


@pytest.mark.unit
def test_dynamic_universe_delists_the_regional_cohort():
    """The regional cohort still delists under ``dynamic_universe``.

    The regional names carry a pre-set ``delisting_date``, the regional-market
    break-up on 1 January 1975, which the lifecycle honors on top of the era
    rates: each regional name keeps that date, trades before it and does not
    trade from it.
    """
    sc = build_scenario(seed=2, n_days=3000, n_securities=40,
                        dynamic_universe=True, start_date=date(1970, 1, 5))
    regional = [s.ticker for s in sc.world.securities if s.region != "FRONTIER"]
    assert regional, "the world has no regional name, so the test cannot tell"
    for ticker in regional:
        assert sc.world.delistings()[ticker] == REGIONAL_DELISTING_DATE
        days = [bar.date for bar in sc.world.prices[ticker]]
        active = sc.world.active_mask[ticker]
        assert any(a for d, a in zip(days, active) if d < REGIONAL_DELISTING_DATE)
        assert not any(a for d, a in zip(days, active) if d >= REGIONAL_DELISTING_DATE)
