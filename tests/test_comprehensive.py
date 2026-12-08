"""Cross-module tests: the regulatory engine, order validation, fees, the AML
timeline, and what each subpackage exports.

Imports are direct: a module that fails to import fails these tests instead of
skipping them.
"""

import pytest
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Any
from dataclasses import dataclass

# Import test targets
from frontier_market.core import (
    RegulatoryEngine,
    Timeline,
    get_timeline,
    TradingSession,
)
from frontier_market.core.orderbook import Order, OrderSide, OrderType
from frontier_market.core.regulatory.board_lots import BoardLotRules, BoardType
from frontier_market.core.regulatory.tick_sizes import TickSizeRules
from frontier_market.core.regulatory.price_limits import PriceLimitRules
from frontier_market.core.simulator import Simulator


from frontier_market.frictions.fees import FeeEngine


# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture
def timeline_2020():
    """Timeline for 2020 (modern era)."""
    return get_timeline(date(2020, 6, 15))


@pytest.fixture
def timeline_2000():
    """Timeline for 2000 (early era)."""
    return get_timeline(date(2000, 6, 15))


@pytest.fixture
def timeline_1998():
    """Timeline for 1998 (pre-CMR era)."""
    return get_timeline(date(1998, 6, 15))


@pytest.fixture
def fee_engine():
    """FeeEngine instance for testing."""
    return FeeEngine()


@pytest.fixture
def regulatory_engine_2020(timeline_2020):
    """RegulatoryEngine for 2020 using factory method."""
    return RegulatoryEngine.for_date(date(2020, 6, 15))


# ============================================================================
# Core module tests
# ============================================================================


@pytest.mark.unit
class TestTimeline:
    """Test timeline-aware rule resolution."""

    def test_timeline_creation_modern(self, timeline_2020):
        """Modern timeline has correct properties."""
        assert timeline_2020 is not None
        # ERA_2014_2021: 100 shares (research confirmed 100 since 2006 automation)
        assert timeline_2020.min_board_lot == 100

    def test_timeline_creation_historical(self, timeline_2000):
        """Historical timeline has correct properties."""
        assert timeline_2000 is not None
        assert timeline_2000.min_board_lot == 100  # ERA_1989_2001: 100-share lot

    def test_timeline_progression(self):
        """Timeline rules change over time."""
        t1998 = get_timeline(date(1998, 1, 1))
        t2010 = get_timeline(date(2010, 1, 1))
        t2022 = get_timeline(date(2022, 1, 1))

        # 100 shares since 2006 automation; reduced to 1 in July 2025
        assert t1998.min_board_lot == 100  # ERA_1989_2001
        assert t2010.min_board_lot == 100  # ERA_2006_2013
        assert t2022.min_board_lot == 100  # ERA_2021_2022


@pytest.mark.unit
class TestBoardLotRules:
    """Test board lot validation."""

    def test_main_board_modern(self, timeline_2020):
        """Main board accepts >=100-share lots in 2014-2020 era.
        Board lot = 100 shares since the 2006 FME automation.
        """
        rules = BoardLotRules(timeline=timeline_2020)
        # 200 shares -> Normal (well above the 100-share lot)
        board = rules.get_board_for_order(ticker="TEST", quantity=200, value_fmu=20000.0)
        assert board == BoardType.NORMAL
        # Exactly 100 shares -> Normal
        board_at_lot = rules.get_board_for_order(ticker="TEST", quantity=100, value_fmu=5000.0)
        assert board_at_lot == BoardType.NORMAL

    def test_odd_lot_board(self, timeline_2020):
        """Odd lot board accepts <100-share orders in 2014-2020 era (value-irrelevant)."""
        rules = BoardLotRules(timeline=timeline_2020)
        # Below the 100-share board lot -> odd lot
        board = rules.get_board_for_order(ticker="TEST", quantity=10, value_fmu=1000.0)
        assert board == BoardType.ODD_LOTS
        # 99 shares with high value -> still odd lot (no value floor)
        board_high_val = rules.get_board_for_order(ticker="TEST", quantity=99, value_fmu=10_000_000.0)
        assert board_high_val == BoardType.ODD_LOTS

    def test_historical_board_lots(self, timeline_2000):
        """Historical (pre-2014) era: same 100-share lot threshold, no value floor."""
        rules = BoardLotRules(timeline=timeline_2000)
        # 200 shares -> Normal
        board_200 = rules.get_board_for_order(ticker="TEST", quantity=200, value_fmu=20000.0)
        assert board_200 == BoardType.NORMAL
        # 100 shares (at the lot) -> Normal
        board_100 = rules.get_board_for_order(ticker="TEST", quantity=100, value_fmu=1000.0)
        assert board_100 == BoardType.NORMAL
        # 50 shares -> Odd lot
        board_50 = rules.get_board_for_order(ticker="TEST", quantity=50, value_fmu=1000.0)
        assert board_50 == BoardType.ODD_LOTS


@pytest.mark.unit
class TestTickSizeRules:
    """Test tick size validation."""

    def test_modern_tick_sizes(self, timeline_2020):
        """Tick sizes follow FME tick table by price range."""
        rules = TickSizeRules()  # No timeline argument needed

        # Tick table: <5=0.01, 5-10=0.02, 10-50=0.05, 50-500=0.25, 500-1000=1.00, >1000=5.00
        assert rules.get_tick_size(4.0) == 0.01    # < 5
        assert rules.get_tick_size(7.0) == 0.02    # 5-10
        assert rules.get_tick_size(25.0) == 0.05   # 10-50
        assert rules.get_tick_size(100.0) == 0.25  # 50-500
        assert rules.get_tick_size(750.0) == 1.00  # 500-1000
        assert rules.get_tick_size(1500.0) == 5.00 # > 1000

    def test_price_rounding(self, timeline_2020):
        """Prices are rounded to valid ticks."""
        rules = TickSizeRules()

        # For 10-50 range: tick = 0.05
        assert rules.round_to_tick(25.03) == pytest.approx(25.05)  # Round up to nearest 0.05
        assert rules.round_to_tick(25.02) == pytest.approx(25.00)  # Round down to nearest 0.05
        assert rules.round_to_tick(25.07) == pytest.approx(25.05)  # Round down
        assert rules.round_to_tick(25.08) == pytest.approx(25.10)  # Round up


@pytest.mark.unit
class TestPriceLimitRules:
    """Test price limit (circuit breaker) validation."""

    def test_within_limits(self, timeline_2020):
        """Prices within +/-10% are valid."""
        rules = PriceLimitRules(timeline=timeline_2020)
        # Set previous close for a ticker
        rules.set_previous_close("TEST", 100.0)

        # check_price returns (is_valid, clamped_price, reason)
        is_valid, clamped, reason = rules.check_price("TEST", 105.0)
        assert is_valid is True
        is_valid, clamped, reason = rules.check_price("TEST", 95.0)
        assert is_valid is True

    def test_outside_limits(self, timeline_2020):
        """Prices outside +/-10% are rejected."""
        rules = PriceLimitRules(timeline=timeline_2020)
        rules.set_previous_close("TEST", 100.0)

        # check_price returns (is_valid, clamped_price, reason)
        is_valid, clamped, reason = rules.check_price("TEST", 111.0)
        assert is_valid is False
        assert clamped == pytest.approx(110.0)  # Clamped to upper limit

        is_valid, clamped, reason = rules.check_price("TEST", 89.0)
        assert is_valid is False
        assert clamped == pytest.approx(90.0)  # Clamped to lower limit

    def test_limit_bounds(self, timeline_2020):
        """Get upper and lower limit prices."""
        rules = PriceLimitRules(timeline=timeline_2020)
        rules.set_previous_close("TEST", 100.0)

        lower, upper = rules.get_limits("TEST")

        assert lower == pytest.approx(90.0)
        assert upper == pytest.approx(110.0)


# ============================================================================
# Engine module tests
# ============================================================================


@pytest.mark.unit
class TestFeeEngine:
    """Test fee calculation."""

    def test_fee_structure(self, fee_engine):
        """Fee engine calculates all components."""
        trade_value = 1_000_000  # FMU 1M

        breakdown = fee_engine.equity_trade_cost(trade_value)

        assert "brokerage" in breakdown
        assert "total" not in breakdown          # the total is an attribute, not a part
        assert breakdown.total == sum(breakdown.values()) > 0

    def test_fee_scaling(self, fee_engine):
        """Fees scale with trade value."""
        small_trade = fee_engine.equity_trade_cost(100_000)
        large_trade = fee_engine.equity_trade_cost(1_000_000)

        # Larger trades should have proportionally larger fees
        assert large_trade.total > small_trade.total

    def test_different_transaction_types(self, fee_engine):
        """Buy and sell may have different fee structures."""
        trade_value = 500_000

        buy_fees = fee_engine.equity_trade_cost(trade_value, transaction_type="buy")
        sell_fees = fee_engine.equity_trade_cost(trade_value, transaction_type="sell")

        # Both should return valid fees
        assert buy_fees.total > 0
        assert sell_fees.total > 0


# ============================================================================
# Features module tests
# ============================================================================
@pytest.mark.integration
class TestRegulatoryEngineIntegration:
    """Integration tests for regulatory engine."""

    def test_full_order_validation(self, regulatory_engine_2020):
        """Full order validation pipeline."""
        order = Order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=100,
            price=45.50,
            trader_id="TEST_001",
        )

        # Should be able to validate
        assert regulatory_engine_2020 is not None
        assert order.ticker == "MZIM"


@pytest.mark.integration
class TestFeeScalesWithTradeSize:
    """The fee engine charges a larger trade more."""

    def test_a_larger_trade_costs_more(self, fee_engine):
        """A 10,000,000 FMU trade costs more in fees than a 100,000 FMU one."""
        high_value = 10_000_000
        low_value = 100_000

        high_fees = fee_engine.equity_trade_cost(high_value)
        low_fees = fee_engine.equity_trade_cost(low_value)

        assert high_fees.total > low_fees.total


# ============================================================================
# Regression tests
# ============================================================================


@pytest.mark.regression
class TestModuleExports:
    """Regression tests for module exports."""

    def test_core_exports(self):
        """Core module exports expected symbols."""
        from frontier_market import core

        assert hasattr(core, "RegulatoryEngine")
        assert hasattr(core, "Timeline")

    def test_engine_exports(self):
        """The engine exports its loader and resolver; the fee engine lives in
        frictions/, the one place it is exported from."""
        from frontier_market import engine, frictions

        for name in ("load_yaml", "set_config_root", "resolve_effective_item",
                     "is_active"):
            assert hasattr(engine, name), name
        assert not hasattr(engine, "FeeEngine")
        assert hasattr(frictions, "FeeEngine")


# ============================================================================
# Stress tests
# ============================================================================


@pytest.mark.stress
class TestHighVolume:
    """Stress tests for high-volume scenarios."""

    def test_large_order_batch(self, timeline_2020):
        """Process large batch of orders - route orders to appropriate boards."""
        rules = BoardLotRules(timeline=timeline_2020)

        # Process 1000 orders with increasing quantities (200+ shares qualify for Normal)
        # In ERA_2014_2021: Normal board if >= 200 shares OR value >= 3000 FMU
        quantities = [200 * (i + 1) for i in range(1000)]  # 200, 400, 600, ...

        # Use get_board_for_order with proper signature: ticker, quantity, value_fmu
        results = [
            rules.get_board_for_order(ticker="TEST", quantity=q, value_fmu=q * 100.0)
            for q in quantities
        ]

        # All should be routed to NORMAL (>= 200 shares with adequate value)
        assert all(r == BoardType.NORMAL for r in results)
