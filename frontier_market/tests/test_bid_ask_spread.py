"""
Tests for frictions/bid_ask_spread.py (the bid-ask spread model).

Validates:
- Tick size rules for all price bands
- round_to_tick (nearest, up, down)
- LiquidityTier classification
- BidAskQuote properties (half_spread, half_spread_pct)
- BidAskSpreadModel: calculate_spread, get_execution_price, get_effective_cost
- Volatility scaling
- Time-of-day effects (wider at open/close)
- Trading halt returns zero spread
- Module-level convenience functions
"""

from __future__ import annotations

import pytest
from frontier_market.frictions.bid_ask_spread import (
    get_tick_size,
    round_to_tick,
    LiquidityTier,
    BidAskQuote,
    BidAskSpreadModel,
    SPREAD_TICK_MULTIPLIERS,
    get_spread_model,
)


class TestTickSize:
    @pytest.mark.parametrize("price,expected", [
        (3.00, 0.01),
        (4.99, 0.01),
        (5.00, 0.02),
        (9.99, 0.02),
        (10.00, 0.05),
        (49.99, 0.05),
        (50.00, 0.25),
        (499.99, 0.25),
        (500.00, 1.00),
        (999.99, 1.00),
        (1000.00, 5.00),
        (5000.00, 5.00),
    ])
    def test_tick_size_by_price(self, price, expected):
        assert get_tick_size(price) == expected


class TestRoundToTick:
    def test_round_nearest(self):
        result = round_to_tick(45.03, direction="nearest")
        # tick=0.05 at 45.03 → round(45.03/0.05)*0.05 = 45.05
        assert abs(result - 45.05) < 1e-9

    def test_round_up(self):
        result = round_to_tick(45.01, direction="up")
        assert abs(result - 45.05) < 1e-9

    def test_round_down(self):
        result = round_to_tick(45.04, direction="down")
        assert abs(result - 45.00) < 1e-9


class TestBidAskQuote:
    def test_half_spread(self):
        q = BidAskQuote(
            ticker="KIBE", bid_price=40.0, ask_price=40.50,
            mid_price=40.25, spread=0.50, spread_bps=124.0,
            tick_size=0.25, liquidity_tier=LiquidityTier.TIER_1_HIGHLY_LIQUID,
        )
        assert q.half_spread == 0.25

    def test_half_spread_pct(self):
        q = BidAskQuote(
            ticker="KIBE", bid_price=40.0, ask_price=40.50,
            mid_price=40.25, spread=0.50, spread_bps=124.0,
            tick_size=0.25, liquidity_tier=LiquidityTier.TIER_1_HIGHLY_LIQUID,
        )
        assert q.half_spread_pct > 0

    def test_half_spread_pct_zero_mid(self):
        q = BidAskQuote(
            ticker="X", bid_price=0.0, ask_price=0.0,
            mid_price=0.0, spread=0.0, spread_bps=0.0,
            tick_size=0.01, liquidity_tier=LiquidityTier.TIER_5_HIGHLY_ILLIQUID,
        )
        assert q.half_spread_pct == 0


class TestFMEBidAskSpreadModel:
    @pytest.fixture
    def model(self):
        return BidAskSpreadModel()

    def test_no_ticker_has_a_tier_by_default(self, model):
        """Tiers come from the universe being simulated, never from a fixed table."""
        assert model.liquidity_tiers == {}
        assert model.get_liquidity_tier("MZIM") == LiquidityTier.TIER_3_MODERATE

    def test_default_tier_for_unknown_ticker(self, model):
        assert model.get_liquidity_tier("UNKNOWN") == LiquidityTier.TIER_3_MODERATE

    def test_set_liquidity_tier(self, model):
        model.set_liquidity_tier("NEWCO", LiquidityTier.TIER_4_ILLIQUID)
        assert model.get_liquidity_tier("NEWCO") == LiquidityTier.TIER_4_ILLIQUID

    def test_calculate_spread_basic(self, model):
        quote = model.calculate_spread("MZIM", mid_price=20.0)
        assert quote.bid_price < quote.ask_price
        assert quote.spread > 0
        assert quote.ticker == "MZIM"

    def test_tier_1_tighter_than_tier_5(self, model):
        q1 = model.calculate_spread("MZIM", mid_price=50.0)
        model.set_liquidity_tier("ILLIQ", LiquidityTier.TIER_5_HIGHLY_ILLIQUID)
        q5 = model.calculate_spread("ILLIQ", mid_price=50.0)
        assert q1.spread < q5.spread

    def test_trading_halt_zero_spread(self, model):
        quote = model.calculate_spread("KIBE", mid_price=42.0, is_trading_halt=True)
        assert quote.bid_price == 0.0
        assert quote.ask_price == 0.0
        assert quote.spread == 0.0

    def test_volatility_scaling_widens_spread(self, model):
        q_normal = model.calculate_spread("KIBE", mid_price=42.0, volatility=0.02)
        q_high = model.calculate_spread("KIBE", mid_price=42.0, volatility=0.10)
        assert q_high.spread >= q_normal.spread

    def test_opening_bar_widens_spread(self, model):
        q_mid = model.calculate_spread("KIBE", mid_price=42.0, bar_of_day=3)
        q_open = model.calculate_spread("KIBE", mid_price=42.0, bar_of_day=0)
        assert q_open.spread >= q_mid.spread


class TestExecutionPrice:
    @pytest.fixture
    def model(self):
        return BidAskSpreadModel()

    def test_buy_pays_ask(self, model):
        price, cost = model.get_execution_price("KIBE", mid_price=42.0, is_buy=True, quantity=100)
        assert price >= 42.0

    def test_sell_gets_bid(self, model):
        price, cost = model.get_execution_price("KIBE", mid_price=42.0, is_buy=False, quantity=100)
        assert price <= 42.0

    def test_spread_cost_positive(self, model):
        _, cost = model.get_execution_price("KIBE", mid_price=42.0, is_buy=True, quantity=100)
        assert cost > 0


class TestEffectiveCost:
    @pytest.fixture
    def model(self):
        return BidAskSpreadModel()

    def test_effective_cost_breakdown(self, model):
        result = model.get_effective_cost(fmu_value=500_000, spread_cost=100.0)
        assert "spread_cost" in result
        assert "statutory_cost" in result
        assert "total_cost" in result
        assert result["total_cost"] == result["spread_cost"] + result["statutory_cost"]

    def test_small_transaction_higher_rate(self, model):
        r_small = model.get_effective_cost(fmu_value=50_000, spread_cost=0)
        r_large = model.get_effective_cost(fmu_value=500_000, spread_cost=0)
        small_pct = r_small["statutory_cost"] / 50_000
        large_pct = r_large["statutory_cost"] / 500_000
        assert small_pct > large_pct


class TestModuleLevelConvenience:
    def test_get_spread_model_returns_instance(self):
        model = get_spread_model()
        assert isinstance(model, BidAskSpreadModel)


class TestTierRanking:
    def test_bands_are_equal_and_ordered_largest_first(self):
        from frontier_market.frictions.bid_ask_spread import spread_tiers

        caps = {f"T{i:02d}": float(100 - i) for i in range(8)}      # T00 largest
        tiers = spread_tiers(caps)
        assert [tiers[f"T{i:02d}"] for i in range(8)] == [
            LiquidityTier.TIER_1_HIGHLY_LIQUID, LiquidityTier.TIER_1_HIGHLY_LIQUID,
            LiquidityTier.TIER_2_LIQUID, LiquidityTier.TIER_2_LIQUID,
            LiquidityTier.TIER_3_MODERATE, LiquidityTier.TIER_3_MODERATE,
            LiquidityTier.TIER_4_ILLIQUID, LiquidityTier.TIER_4_ILLIQUID]

    def test_ties_break_by_ticker_and_the_remainder_goes_first(self):
        from frontier_market.frictions.bid_ask_spread import rank_into_bands

        assert rank_into_bands({"B": 1.0, "A": 1.0, "C": 1.0}, ("x", "y")) == {
            "A": "x", "B": "x", "C": "y"}
        assert rank_into_bands({"A": 2.0, "B": 1.0}, ("x", "y", "z")) == {"A": "x", "B": "y"}
        assert rank_into_bands({}, ("x",)) == {}
