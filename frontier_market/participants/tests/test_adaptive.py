"""
Unit tests for the adaptive post-vs-take behavior
(``frontier_market.participants.behaviors.adaptive``).
"""

from __future__ import annotations

import pytest

from frontier_market.participants.behaviors.adaptive import (
    AdaptiveLiquidityBehavior,
)
from frontier_market.participants.behaviors.base import MarketView
from frontier_market.participants.registry import get_participant_registry
from frontier_market.frictions.maker_taker import MakerTakerSchedule
from frontier_market.core.orderbook.order import OrderType


def _view(tickers, price=50.0):
    return MarketView(prices={t: price for t in tickers}, tickers=tickers, day_index=0)


def _participant(behavior, capital=1_000_000.0):
    return get_participant_registry().build_participant(
        "t0", "retail", capital=capital, behavior=behavior)


class TestPostProb:
    def test_fixed_ignores_theta(self):
        beh = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=-20.0, taker_fee_bps=50.0),
            adapt=False, base_post_prob=0.3)
        assert beh.post_prob() == pytest.approx(0.3)

    def test_adaptive_rises_with_incentive(self):
        low = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=0.0, taker_fee_bps=1.0), adapt=True)
        high = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=-10.0, taker_fee_bps=20.0), adapt=True)
        assert high.post_prob() > low.post_prob()

    def test_post_prob_clipped(self):
        beh = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=-100.0, taker_fee_bps=100.0),
            adapt=True, adapt_gain=1.0)
        assert 0.0 <= beh.post_prob() <= 1.0


class TestDecide:
    def test_all_take_emits_market_orders(self):
        tickers = [f"T{i}" for i in range(8)]
        beh = AdaptiveLiquidityBehavior(schedule=MakerTakerSchedule(), adapt=False,
                                        base_post_prob=0.0, universe=tickers)
        p = _participant(beh)
        orders = beh.decide(p.archetype, p.account, p.portfolio, _view(tickers))
        assert orders, "expected some orders"
        assert all(o.order_type == OrderType.MARKET and o.price is None for o in orders)

    def test_all_post_emits_nonmarketable_limits(self):
        tickers = [f"T{i}" for i in range(8)]
        beh = AdaptiveLiquidityBehavior(schedule=MakerTakerSchedule(), adapt=False,
                                        base_post_prob=1.0, universe=tickers,
                                        post_distance_bps=25.0)
        p = _participant(beh)
        px = 50.0
        orders = beh.decide(p.archetype, p.account, p.portfolio, _view(tickers, px))
        assert orders
        for o in orders:
            assert o.order_type == OrderType.LIMIT and o.price is not None
            # initial demand is all buys (no holdings yet); posted below the price
            assert o.is_buy and o.price < px

    def test_no_orders_when_flat_target(self):
        # zero equity -> no orders
        tickers = ["A", "B"]
        beh = AdaptiveLiquidityBehavior(schedule=MakerTakerSchedule(), adapt=False,
                                        universe=tickers)
        p = _participant(beh, capital=0.0)
        assert beh.decide(p.archetype, p.account, p.portfolio, _view(tickers)) == []


class TestPassthroughAndTick:
    def test_rebate_passes_through_to_tighter_posting(self):
        base = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=0.0), adapt=True,
            post_distance_bps=25.0, passthrough_gain=1.0)
        rebated = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=-10.0), adapt=True,
            post_distance_bps=25.0, passthrough_gain=1.0)
        assert rebated.post_distance() == pytest.approx(15.0)
        assert rebated.post_distance() < base.post_distance()

    def test_nonadaptive_ignores_rebate_on_distance(self):
        beh = AdaptiveLiquidityBehavior(
            schedule=MakerTakerSchedule(maker_fee_bps=-10.0), adapt=False,
            post_distance_bps=25.0)
        assert beh.post_distance() == pytest.approx(25.0)

    def test_tick_grid_blocks_passthrough(self):
        """With a coarse grid, a huge rebate cannot bring the post closer than
        one grid step inside the tape price (the tick binds)."""
        from frontier_market.participants.behaviors.adaptive import _post_price
        from frontier_market.frictions.bid_ask_spread import get_tick_size
        px = 50.0
        fine = _post_price(px, distance_bps=0.5, is_buy=True, tick_multiple=1)
        coarse = _post_price(px, distance_bps=0.5, is_buy=True, tick_multiple=10)
        grid = get_tick_size(px)
        assert fine <= px - grid                 # at least one fine step inside
        assert coarse <= px - 10 * grid          # coarse grid forces further away
        assert coarse < fine                     # pass-through blocked by the grid

    def test_post_price_sell_side_above_tape(self):
        from frontier_market.participants.behaviors.adaptive import _post_price
        px = 50.0
        p = _post_price(px, distance_bps=0.5, is_buy=False, tick_multiple=5)
        assert p > px
