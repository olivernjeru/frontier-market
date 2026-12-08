"""Liquidity tiers come from the run's own universe, ranked on pre-trade data.

Spread tiers and the participant tier map rank the securities by opening market
capitalization (shares outstanding times initial price), which is fixed before
trading starts; a simulation built without a world ranks by its warmup history
or, with none, leaves every security moderate.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.frictions.bid_ask_spread import LiquidityTier
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import (
    _build_tier_map,
    _opening_market_cap,
    build_scenario,
)
from frontier_market.simulation.tape import PriceTape


@pytest.fixture(scope="module")
def scenario():
    return build_scenario(seed=3, n_days=10, n_securities=12, domestic_per_archetype=1)


def test_spread_tiers_rank_the_opening_market_cap(scenario):
    caps = _opening_market_cap(scenario.world)
    tiers = scenario.simulation.spread_model.liquidity_tiers
    assert set(tiers) == set(caps)
    ranked = sorted(caps, key=lambda t: (-caps[t], t))
    assert [tiers[t] for t in ranked[:3]] == [LiquidityTier.TIER_1_HIGHLY_LIQUID] * 3
    assert [tiers[t] for t in ranked[-3:]] == [LiquidityTier.TIER_4_ILLIQUID] * 3


def test_the_tiers_use_no_data_from_the_run(scenario):
    """Opening market cap is fixed at generation: the price path never enters it."""
    caps = _opening_market_cap(scenario.world)
    for sec in scenario.world.securities:
        assert caps[sec.ticker] == pytest.approx(sec.outstanding_shares * sec.initial_price)


def test_the_participant_tier_map_uses_terciles_of_the_same_ranking(scenario):
    caps = _opening_market_cap(scenario.world)
    tier_map = _build_tier_map(scenario.world)
    largest = max(caps, key=lambda t: (caps[t], t))
    smallest = min(caps, key=lambda t: (caps[t], t))
    assert tier_map[largest] == "TIER_1" and tier_map[smallest] == "TIER_3"
    assert sorted(tier_map.values()).count("TIER_1") == 4      # 12 names, three bands


def _tape(warmup_volumes):
    dates = [date(2024, 3, 4), date(2024, 3, 5)]
    kw = {}
    if warmup_volumes:
        kw = dict(warmup_dates=[date(2024, 3, 1)],
                  warmup_closes={"AAAA": [10.0], "BBBB": [10.0]},
                  warmup_volumes=warmup_volumes)
    return PriceTape(dates=dates, closes={"AAAA": [10.0, 10.0], "BBBB": [10.0, 10.0]},
                     volumes={"AAAA": [1.0, 1.0], "BBBB": [1.0, 1.0]}, **kw)


def test_a_simulation_without_a_world_ranks_by_its_warmup_history():
    sim = MarketSimulation(_tape({"AAAA": [500.0], "BBBB": [5.0]}), [], era_aware=True)
    tiers = sim.spread_model.liquidity_tiers
    assert tiers["AAAA"] == LiquidityTier.TIER_1_HIGHLY_LIQUID
    assert tiers["BBBB"] == LiquidityTier.TIER_2_LIQUID


def test_a_simulation_without_history_leaves_every_security_moderate():
    sim = MarketSimulation(_tape(None), [], era_aware=True)
    assert sim.spread_model.liquidity_tiers == {}
    assert sim.spread_model.get_liquidity_tier("AAAA") == LiquidityTier.TIER_3_MODERATE
