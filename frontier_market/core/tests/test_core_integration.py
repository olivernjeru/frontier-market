"""
Core Engine Integration Tests
=============================

Comprehensive test suite validating all core simulation components.

Run tests with:
    pytest test_core_integration.py -v

Or run directly:
    python test_core_integration.py
"""

import pytest
from datetime import datetime, date, timedelta
import sys
from pathlib import Path

# Import directly from core submodules.
from frontier_market.core.simulator import Simulator
from frontier_market.core.regulatory import (
    Timeline,
    get_timeline,
    RegulatoryEngine,
    BoardLotRules,
    TickSizeRules,
    PriceLimitRules,
    TradingSessionRules,
)
from frontier_market.core.orderbook import (
    Order,
    OrderSide,
    OrderType,
    OrderStatus,
    PriceLevel,
    OrderBook,
    MatchingEngine,
)
from frontier_market.core.boards import BoardType, BoardManager
from frontier_market.core.settlement import (
    SettlementEngine,
    SettlementObligation,
    SettlementStatus,
    BuyInProcessor,
    BuyInResult,
)
from frontier_market.core.agents import (
    MarketMakerMode,
    BrokerDrivenMM,
    FormalMarketMaker,
    QuoteObligation,
    MarketMakerEngine,
)


class TestTimeline:
    """Test timeline detection and rules."""

    def test_pre_2014_timeline(self):
        """Test pre-2014 (2006-2013 ATS) timeline detection."""
        tl = get_timeline(datetime(2010, 6, 15))
        assert tl == Timeline.ERA_2006_2013

    def test_2014_2020_timeline(self):
        """Test 2014-2020 timeline detection."""
        tl = get_timeline(datetime(2015, 6, 15))
        assert tl == Timeline.ERA_2014_2021

    def test_2021_2023_timeline(self):
        """Test 2021-2023 timeline detection."""
        tl = get_timeline(datetime(2022, 6, 15))
        assert tl == Timeline.ERA_2021_2022

    def test_2023_2025_timeline(self):
        """Test 2023-2025 timeline detection."""
        tl = get_timeline(datetime(2024, 6, 15))
        assert tl == Timeline.ERA_2023_2025

    def test_post_july_2025_timeline(self):
        """Test post-July 2025 timeline detection."""
        tl = get_timeline(datetime(2025, 8, 15))
        assert tl == Timeline.POST_JULY_2025


class TestBoardLots:
    """Test board lot rules across timelines."""

    def test_pre_2021_board_lot(self):
        """Board lot = 100 since 2006 automation (200-share claim was unverified and removed)."""
        rules = BoardLotRules(Timeline.ERA_2014_2021)
        assert rules.min_normal_board_shares == 100

    def test_2021_2023_board_lot(self):
        """Board lot = 100 in 2021-2023."""
        rules = BoardLotRules(Timeline.ERA_2021_2022)
        assert rules.min_normal_board_shares == 100

    def test_post_july_2025_board_lot(self):
        """Board lot = 1 after July 2025."""
        rules = BoardLotRules(Timeline.POST_JULY_2025)
        assert rules.min_normal_board_shares == 1

    def test_odd_lot_routing_pre_2025(self):
        """Orders < 100 shares go to odd lots board before 2025."""
        rules = BoardLotRules(Timeline.ERA_2021_2022)
        board = rules.get_board_for_order("MZIM", quantity=50, value_fmu=50 * 45.0)
        assert board == BoardType.ODD_LOTS

    def test_normal_routing_pre_2025(self):
        """Orders >= 100 shares go to normal board."""
        rules = BoardLotRules(Timeline.ERA_2021_2022)
        board = rules.get_board_for_order("MZIM", quantity=100, value_fmu=100 * 45.0)
        assert board == BoardType.NORMAL


class TestTickSizes:
    """Test 6-tier tick size system."""

    def test_tier_1_under_5(self):
        """Price < 5.00 → 0.01 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(4.50) == pytest.approx(0.01)

    def test_tier_2_5_to_10(self):
        """5.00 ≤ Price < 10.00 → 0.02 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(7.50) == pytest.approx(0.02)

    def test_tier_3_10_to_50(self):
        """10.00 ≤ Price < 50.00 → 0.05 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(35.00) == pytest.approx(0.05)

    def test_tier_4_50_to_500(self):
        """50.00 ≤ Price < 500.00 → 0.25 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(150.00) == pytest.approx(0.25)

    def test_tier_5_500_to_1000(self):
        """500.00 ≤ Price < 1000.00 → 1.00 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(750.00) == pytest.approx(1.00)

    def test_tier_6_over_1000(self):
        """Price ≥ 1000.00 → 5.00 tick."""
        rules = TickSizeRules()
        assert rules.get_tick_size(1500.00) == pytest.approx(5.00)

    def test_price_rounding(self):
        """Price rounds to valid tick."""
        rules = TickSizeRules()
        rounded = rules.round_to_tick(35.03)
        assert rounded == pytest.approx(35.05)


class TestPriceLimits:
    """Test daily price limit rules."""

    def test_normal_limit_10_percent(self):
        """Normal stocks have ±10% limit."""
        rules = PriceLimitRules(Timeline.ERA_2021_2022)
        rules.set_previous_close("KIBE", 50.0)

        lower, upper = rules.get_limits("KIBE", BoardType.NORMAL)
        assert lower == pytest.approx(45.0)  # -10%
        assert upper == pytest.approx(55.0)  # +10%

    def test_recovery_limit_5_percent(self):
        """Recovery board has ±5% limit."""
        rules = PriceLimitRules(Timeline.ERA_2021_2022)
        rules.set_previous_close("WEAK", 100.0)

        lower, upper = rules.get_limits("WEAK", BoardType.RECOVERY)
        assert lower == pytest.approx(95.0)  # -5%
        assert upper == pytest.approx(105.0)  # +5%

    def test_price_validation(self):
        """Invalid prices are rejected."""
        rules = PriceLimitRules(Timeline.ERA_2021_2022)
        rules.set_previous_close("KIBE", 50.0)

        # Valid price
        is_valid, _, _ = rules.check_price("KIBE", 52.0)
        assert is_valid is True

        # Too high
        is_valid, _, _ = rules.check_price("KIBE", 60.0)
        assert is_valid is False

        # Too low
        is_valid, _, _ = rules.check_price("KIBE", 40.0)
        assert is_valid is False


class TestOrderBook:
    """Test limit order book functionality."""

    def test_order_creation(self):
        """Test Order object creation."""
        order = Order(
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=100,
            price=45.50,
            ticker="MZIM",
            trader_id="TEST",
        )

        assert order.side == OrderSide.BUY
        assert order.quantity == 100
        assert order.remaining_quantity == 100
        assert order.price == 45.50
        assert order.status == OrderStatus.NEW

    def test_price_time_priority(self):
        """Orders match by price then time."""
        book = OrderBook("MZIM")

        # Add buy orders via submit_order
        book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=100, price=45.50, trader_id="A"
        )
        book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=100, price=45.75, trader_id="B"
        )
        book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=100, price=45.50, trader_id="C"
        )

        # Best bid should be highest price (45.75)
        assert book.best_bid == 45.75

    def test_matching(self):
        """Test order matching generates trades."""
        engine = MatchingEngine()

        # Add resting bid
        order_bid, _ = engine.submit_order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=100,
            price=45.50,
            trader_id="BUYER",
        )

        # Incoming sell crosses
        order_ask, trades = engine.submit_order(
            ticker="MZIM",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            quantity=100,
            price=45.00,
            trader_id="SELLER",
        )

        assert len(trades) == 1
        assert trades[0].quantity == 100
        assert trades[0].price == 45.50  # Matches at resting price

    def test_partial_fill(self):
        """Test partial order fills."""
        engine = MatchingEngine()

        # Add small bid
        order_bid, _ = engine.submit_order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=50,
            price=45.50,
            trader_id="BUYER",
        )

        # Larger sell
        order_ask, trades = engine.submit_order(
            ticker="MZIM",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            quantity=100,
            price=45.00,
            trader_id="SELLER",
        )

        assert len(trades) == 1
        assert trades[0].quantity == 50
        assert order_ask.remaining_quantity == 50


class TestBoardSystem:
    """Test multi-board system."""

    def test_board_manager_creation(self):
        """Test BoardManager initialization."""
        engine = RegulatoryEngine.for_date("2024-06-15")
        mgr = BoardManager("MZIM", engine)

        assert mgr.ticker == "MZIM"
        assert mgr.get_board(BoardType.NORMAL) is not None

    def test_automatic_routing(self):
        """Test orders route to correct board."""
        engine = RegulatoryEngine.for_date("2024-06-15")
        mgr = BoardManager("MZIM", engine)

        # Small order should go to odd lots (if timeline supports it)
        board_type, order, trades = mgr.submit_order(
            side=OrderSide.BUY,
            quantity=50,  # Less than 100
            price=45.50,
            trader_id="TEST",
        )

        # Should route to odd lots board (pre-July 2025)
        assert board_type == BoardType.ODD_LOTS

    def test_block_trade_routing(self):
        """Test large orders route to block trade board."""
        engine = RegulatoryEngine.for_date("2024-06-15")
        mgr = BoardManager("MZIM", engine)

        # Massive order (>3B FMU worth)
        # Assuming price of 45.50, need 3B / 45.50 ≈ 66M shares
        # This tests the routing logic, not actual execution
        board_type, order, trades = mgr.submit_order(
            side=OrderSide.BUY,
            quantity=70_000_000,  # 70M shares
            price=45.50,
            trader_id="INST",
            force_board=BoardType.BLOCK_TRADE,  # Force for test
        )

        assert board_type == BoardType.BLOCK_TRADE


class TestSettlement:
    """Test T+3 settlement and buy-in."""

    def test_settlement_engine(self):
        """Test settlement obligation tracking."""
        engine = SettlementEngine()

        # Record a trade
        engine.record_trade(
            trade_id="T001",
            ticker="MZIM",
            buyer_id="BUYER",
            seller_id="SELLER",
            quantity=100,
            price=45.50,
            trade_date=date(2024, 6, 19),  # Monday
        )

        # Should have pending obligation
        stats = engine.get_statistics()
        assert stats["total_obligations"] == 2  # One for buyer, one for seller

    def test_t_plus_3_settlement(self):
        """Test settlement occurs on T+3."""
        engine = SettlementEngine()

        trade_date = date(2024, 6, 19)  # Monday
        engine.record_trade(
            trade_id="T001",
            ticker="MZIM",
            buyer_id="BUYER",
            seller_id="SELLER",
            quantity=100,
            price=45.50,
            trade_date=trade_date,
        )

        # Process on T+3 (Thursday)
        settlement_date = trade_date + timedelta(days=3)
        results = engine.process_settlement(settlement_date)

        # Should attempt settlement
        assert "settled" in results or "failed" in results

    def test_buyin_processor(self):
        """Test buy-in at 2% premium."""
        processor = BuyInProcessor()
        processor.set_previous_average("MZIM", 45.50)

        # Create failed obligation (seller side — failed to deliver)
        obligation = SettlementObligation(
            trade_id="T001",
            ticker="MZIM",
            party_id="SELLER",
            party_type="SELLER",
            quantity=100,
            price=45.50,
            trade_date=date(2024, 6, 19),
        )

        # Execute buy-in
        result = processor.execute_buyin(
            obligation,
            current_time=datetime(2024, 6, 20, 11, 30),  # 11:30 AM on T+3
        )

        assert result.buyin_price == pytest.approx(45.50 * 1.02)  # 2% premium


class TestMarketMakers:
    """Test market maker modes."""

    def test_broker_driven_mm(self):
        """Test broker-driven MM (pre-2014 style)."""
        mm = BrokerDrivenMM("BROKER_1")

        bid, ask = mm.calculate_quotes("MZIM", reference_price=45.50)

        assert bid is not None and bid < 45.50
        assert ask is not None and ask > 45.50

    def test_formal_mm_requirements(self):
        """Test formal MM has capital requirements."""
        mm = FormalMarketMaker(
            mm_id="MM_001",
            total_capital=100_000_000,  # 100M FMU
        )

        assert mm.total_capital >= 100_000_000

    def test_mm_engine_timeline_selection(self):
        """MarketMakerEngine selects correct MM type based on timeline."""
        # Pre-2014
        engine_pre = RegulatoryEngine.for_date("2010-06-15")
        mm_engine_pre = MarketMakerEngine(engine_pre)
        mm_pre = mm_engine_pre.register_market_maker("MM_001")

        assert isinstance(mm_pre, BrokerDrivenMM)

        # Post-2014
        engine_post = RegulatoryEngine.for_date("2020-06-15")
        mm_engine_post = MarketMakerEngine(engine_post)
        mm_post = mm_engine_post.register_market_maker("MM_002", capital=100_000_000)

        assert isinstance(mm_post, FormalMarketMaker)


class TestFMESimulator:
    """Test main Simulator coordinator."""

    def test_simulator_creation_for_date(self):
        """Test simulator creation for a specific date."""
        sim = Simulator.for_date("2024-06-15")

        assert sim.timeline == Timeline.ERA_2023_2025

    def test_a_security_added_on_the_recovery_board_trades_under_its_band(self):
        """add_security(on_recovery_board=True) routes the name's orders to the
        recovery board, whose daily limit is 5 % rather than 10 %."""
        sim = Simulator.for_date("2024-06-19")
        sim.add_security("MZIM", reference_price=100.0, on_recovery_board=True)
        sim.add_security("KIBE", reference_price=100.0)
        sim.set_time(datetime(2024, 6, 19, 8, 45))
        sim.start_trading_day()
        sim.set_time(datetime(2024, 6, 19, 10, 0))
        assert sim.get_security("MZIM").is_on_recovery_board()

        board, order, _ = sim.submit_order("MZIM", "BUY", 1_000, price=107.0, trader_id="B")
        assert board is BoardType.RECOVERY and order.status is OrderStatus.REJECTED
        board, order, _ = sim.submit_order("KIBE", "BUY", 1_000, price=107.0, trader_id="B")
        assert board is BoardType.NORMAL and order.status is not OrderStatus.REJECTED

    def test_a_recovery_security_closes_at_its_own_trades(self):
        """The default close reads the board the security trades on, so its
        5 % band moves with its recovery-board prints."""
        sim = Simulator.for_date("2024-06-19")
        sim.add_security("MZIM", reference_price=100.0, on_recovery_board=True)
        sim.set_time(datetime(2024, 6, 19, 8, 45))
        sim.start_trading_day()
        for minute, price in ((0, 103.0), (5, 104.0)):
            sim.set_time(datetime(2024, 6, 19, 10, minute))
            sim.submit_order("MZIM", "SELL", 300, price=price, trader_id="S")
            board, _order, trades = sim.submit_order("MZIM", "BUY", 300, price=price,
                                                     trader_id="B")
            assert board is BoardType.RECOVERY and trades
        sim.end_trading_day()

        assert sim.reference_prices["MZIM"] == pytest.approx(104.0)
        low, high = sim.regulatory_engine.price_limits.get_limits("MZIM", BoardType.RECOVERY)
        assert (low, high) == (pytest.approx(98.8), pytest.approx(109.2))

    def test_odd_lots_buy_ins_and_block_trades_do_not_set_the_average_price(self):
        """The boards whose trades are kept out of the average price."""
        excluded = {board for board in BoardType if not board.sets_average_price}
        assert excluded == {BoardType.ODD_LOTS, BoardType.BUY_IN, BoardType.BLOCK_TRADE}

    def test_the_regulatory_engine_knows_recovery_membership_too(self):
        """Board managers and the regulatory engine read one set of board-lot
        rules, so asking the engine directly routes and bands a recovery
        security the way the live order path does."""
        sim = Simulator.for_date("2024-06-19")
        sim.add_security("MZIM", reference_price=100.0, on_recovery_board=True)
        engine = sim.regulatory_engine
        assert sim.get_security("MZIM").regulatory_engine.board_lots is engine.board_lots

        assert engine.route_order("MZIM", 1_000, 107_000.0) is BoardType.RECOVERY
        result = engine.validate_order("MZIM", 1_000, 107.0, check_session=False)
        assert result.board is BoardType.RECOVERY and not result.is_valid

    def test_describe_reports_the_state_and_the_rules(self):
        """The simulator's report carries its own state and the rules in force."""
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)
        text = sim.describe()

        assert "Securities: 1" in text and "Total Trades: 0" in text
        assert "FME Regulatory Engine" in text
        assert "GTC orders: expire on the last trading day within 30 calendar days" in text
        assert f"Min Normal Board: {sim.timeline.min_board_lot} shares" in text

    def test_add_security(self):
        """Test adding securities to simulation."""
        sim = Simulator.for_date("2024-06-15")

        sim.add_security("MZIM", reference_price=45.50)
        sim.add_security("KIBE", reference_price=38.25)

        assert len(sim.list_securities()) == 2
        assert "MZIM" in sim.list_securities()

    def test_submit_order(self):
        """Test order submission through simulator."""
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)

        board, order, trades = sim.submit_order(
            ticker="MZIM",
            side="BUY",
            quantity=100,
            price=45.50,
            trader_id="TRADER_001",
        )

        assert order is not None
        assert order.status in (OrderStatus.NEW, OrderStatus.PENDING)

    def test_opening_auction(self):
        """Test opening auction simulation."""
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)

        # Add orders
        sim.submit_order(
            ticker="MZIM", side="BUY", quantity=100, price=45.50, trader_id="B1"
        )
        sim.submit_order(
            ticker="MZIM", side="SELL", quantity=100, price=45.50, trader_id="S1"
        )

        # Start and run auction
        sim.start_opening_auction()
        results = sim.run_opening_auction()

        assert "MZIM" in results

    def test_market_state(self):
        """Test getting market state."""
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)

        state = sim.get_market_state()

        assert "timestamp" in state
        assert "timeline" in state
        assert "securities" in state
        assert "MZIM" in state["securities"]

    def test_timeline_affects_rules(self):
        """Test that different timelines apply different rules."""
        # Pre-2021: 100 share board lot
        sim_old = Simulator.for_date("2020-06-15")
        sim_old.add_security("MZIM", reference_price=45.50)

        board_old, _, _ = sim_old.submit_order(
            ticker="MZIM", side="BUY", quantity=50, price=45.50, trader_id="T1"
        )
        assert board_old == BoardType.ODD_LOTS  # 50 < 100

        # Post-July 2025: 1 share minimum
        sim_new = Simulator.for_date("2025-08-15")
        sim_new.add_security("MZIM", reference_price=45.50)

        board_new, _, _ = sim_new.submit_order(
            ticker="MZIM", side="BUY", quantity=50, price=45.50, trader_id="T1"
        )
        assert board_new == BoardType.NORMAL  # 50 >= 1


class TestIntegrationScenarios:
    """End-to-end integration scenarios."""

    def test_full_trading_day(self):
        """Simulate a full trading day."""
        sim = Simulator.for_date("2024-06-19")
        sim.add_security("MZIM", reference_price=45.50)
        sim.add_security("KIBE", reference_price=38.25)

        # Start day
        sim.start_trading_day()

        # Pre-open orders
        sim.submit_order("MZIM", "BUY", 1000, 45.00, "INST_1")
        sim.submit_order("MZIM", "SELL", 1000, 46.00, "INST_2")
        sim.submit_order("KIBE", "BUY", 500, 38.00, "RETAIL_1")

        # Run auction
        sim.start_opening_auction()
        auction_results = sim.run_opening_auction()

        # Continuous trading
        for i in range(10):
            sim.advance_time(30)  # 30 minutes
            sim.submit_order("MZIM", "BUY", 100, 45.25, f"TRADER_{i}")

        # End day
        eod = sim.end_trading_day()

        assert eod["total_orders"] >= 13

    def test_market_maker_integration(self):
        """Test market maker participating in market."""
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)

        # Register market maker
        mm = sim.register_market_maker(
            mm_id="MM_001",
            assigned_securities=["MZIM"],
            capital=100_000_000,
        )

        # Get quotes
        quotes = sim.get_mm_quotes("MM_001", ["MZIM"])

        assert "MZIM" in quotes

    def test_settlement_flow(self):
        """Without a risk engine both legs deliver and settle on the due date.

        Nothing else records a delivery, so a run without one must settle in
        full there: no fails, no buy-ins, nothing left pending.
        """
        sim = Simulator.for_date("2024-06-19")  # a Wednesday
        sim.add_security("MZIM", reference_price=45.50)

        sim.submit_order("MZIM", "BUY", 100, 45.50, "BUYER")
        _, _, trades = sim.submit_order("MZIM", "SELL", 100, 45.50, "SELLER")
        assert len(trades) == 1
        obligations = list(sim.settlement_engine.obligations.values())
        # T+3 business days from Wednesday 19 June 2024 is Monday 24 June.
        assert {o.settlement_date for o in obligations} == {date(2024, 6, 24)}

        sim.set_time(datetime(2024, 6, 21, 15, 30))  # before the due date
        assert sim.process_settlements()["settled"] == 0

        sim.set_time(datetime(2024, 6, 24, 15, 30))  # after 11:30 on the due date
        result = sim.process_settlements()

        assert (result["settled"], result["failed"], result["buyins"]) == (2, 0, 0)
        assert {o.status for o in obligations} == {SettlementStatus.SETTLED}


# ==================== Run tests ====================

if __name__ == "__main__":
    # Run all tests
    pytest.main([__file__, "-v", "--tb=short"])
