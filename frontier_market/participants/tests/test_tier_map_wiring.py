"""``tier_map``, wired into the daily loop.

Why this exists
---------------
Liquidity tiers have two consumers, and both are inert unless a map is passed
(``build_scenario(tier_map=True)``):

* ``behaviors.base.candidate_universe`` filters a behavior's tradable universe
  to its archetype's ``tier_preference`` -- read by ten behaviors, and a
  no-op while ``view.tier_map`` is empty.
* ``ConstraintSet.max_tier_exposure`` caps exposure to a tier, populated from
  ``max_tier3_exposure`` for ten of the eleven archetypes in the YAML.

Two tier vocabularies, kept separate
------------------------------------
``TIER_1``/``TIER_2``/``TIER_3`` here are what the YAML and ``ConstraintSet``
speak. ``frictions.bid_ask_spread.LiquidityTier`` is a different enum
(``tier_1`` .. ``tier_5``) for the spread model. Both are ranked from the same
measure, opening market capitalization, but they are not merged: merging them
by lowercasing would disable every tier rule, because a lookup of "TIER_3"
against a map keyed "tier_3" finds nothing, and every gate that reads it falls
through when the tier is unknown.
"""

from __future__ import annotations

from collections import Counter

import pytest

from frontier_market.simulation.scenario import (
    _TIER_LABELS,
    _build_tier_map,
    build_scenario,
)


@pytest.fixture(scope="module")
def scenario():
    return build_scenario(seed=5, n_days=60, n_securities=30, tier_map=True)


# ------------------------------------------------------------- reachability


@pytest.mark.unit
def test_default_run_has_no_tier_map():
    assert build_scenario(
        seed=4, n_days=20, n_securities=25
    ).simulation.tier_map == {}


@pytest.mark.unit
def test_opt_in_tiers_every_ticker(scenario):
    tier_map = scenario.simulation.tier_map
    assert tier_map
    assert set(tier_map) == {s.ticker for s in scenario.world.securities}
    assert set(tier_map.values()) <= set(_TIER_LABELS)


# ------------------------------------------------------------ classification


@pytest.mark.unit
def test_terciles_are_balanced(scenario):
    counts = Counter(scenario.simulation.tier_map.values())
    assert counts["TIER_1"] == counts["TIER_2"] == counts["TIER_3"] == 10


@pytest.mark.unit
def test_the_largest_names_land_in_tier_1(scenario):
    """The classification follows opening market capitalization exactly."""
    caps = {s.ticker: s.outstanding_shares * s.initial_price for s in scenario.world.securities}
    tier_map = scenario.simulation.tier_map
    t1 = [caps[t] for t, v in tier_map.items() if v == "TIER_1"]
    t3 = [caps[t] for t, v in tier_map.items() if v == "TIER_3"]
    assert min(t1) > max(t3)


@pytest.mark.unit
def test_the_ranking_agrees_with_realized_traded_value(scenario):
    """The opening-cap ranking predicts which names actually trade most.

    Synthetic volume is shares outstanding times a common turnover ratio, times
    noise, so realized traded value over the run separates the extreme terciles
    the same way.
    """
    world = scenario.world
    traded = {
        t: sum(b.close * b.volume for b in bars) / len(bars)
        for t, bars in world.prices.items()
        if bars
    }
    tier_map = scenario.simulation.tier_map
    t1 = [traded[t] for t, v in tier_map.items() if v == "TIER_1"]
    t3 = [traded[t] for t, v in tier_map.items() if v == "TIER_3"]
    assert min(t1) > max(t3), (
        "the least liquid TIER_1 name is not more liquid than the most liquid "
        "TIER_3 name -- the ranking is not by traded value"
    )


@pytest.mark.unit
def test_classification_is_deterministic(scenario):
    again = _build_tier_map(scenario.world)
    assert again == scenario.simulation.tier_map


@pytest.mark.unit
def test_a_tiny_universe_still_produces_a_map():
    """`n < 3` must not yield an empty map, which would silently re-disable
    every tier rule rather than failing."""

    class _Sec:
        def __init__(self, ticker, shares):
            self.ticker, self.outstanding_shares, self.initial_price = ticker, shares, 10.0

    class _World:
        securities = [_Sec("AAA", 1000), _Sec("BBB", 500)]

    out = _build_tier_map(_World())
    assert set(out) == {"AAA", "BBB"}
    assert set(out.values()) <= set(_TIER_LABELS)


@pytest.mark.unit
def test_a_world_with_no_securities_yields_an_empty_map():
    class _World:
        securities = []

    assert _build_tier_map(_World()) == {}


# ---------------------------------------------------------------- behavior


@pytest.mark.slow
def test_enabling_tiers_shifts_holdings_out_of_the_illiquid_tercile():
    """The point of the wiring.

    Most archetypes declare ``tier_preference: ["TIER_1", "TIER_2"]`` and a
    ``max_tier3_exposure`` well below 1.0. With no map, both are ignored and
    participants hold illiquid names as readily as liquid ones.
    """
    def run(**kwargs):
        sim = build_scenario(
            seed=5, n_days=250, n_securities=30, **kwargs
        ).simulation
        while sim.step():
            pass
        return sim

    reference = build_scenario(
        seed=5, n_days=250, n_securities=30, tier_map=True
    ).simulation.tier_map

    def held_by_tier(sim):
        counts = Counter()
        for p in sim.participants:
            for ticker, qty in p.account.holdings.items():
                if qty > 0:
                    counts[reference.get(ticker, "?")] += 1
        return counts

    off, on = held_by_tier(run()), held_by_tier(run(tier_map=True))

    assert on["TIER_3"] < off["TIER_3"], (
        f"illiquid holdings did not fall: off={dict(off)} on={dict(on)}"
    )
    assert on["TIER_3"] * 2 < off["TIER_3"], (
        "the shift out of the illiquid tercile is smaller than expected; "
        f"off={dict(off)} on={dict(on)}"
    )
