"""
Behavioral Scenario Tests
==========================

End-to-end scenarios verifying that FME market components interact
correctly under realistic conditions.

Covers:
- Circuit breaker halt → order rejection → resumption
- Short selling: borrowing required, disclosure and aggregate thresholds
- Corporate actions: dividend and split adjustments to price and quantity
- Board routing: block trades, odd lots, price limits by board
- Compliance integration: sanctions block, cash-trade flags, audit trail
- Order book: matching, partial fills, price-time priority, cancels
"""

from __future__ import annotations

import pytest
from datetime import date, datetime, timedelta

from frontier_market.core.orderbook.book import OrderBook
from frontier_market.core.orderbook.order import (
    OrderSide,
    OrderType,
    OrderStatus,
)
from frontier_market.core.regulatory.engine import RegulatoryEngine
from frontier_market.core.regulatory.timeline import Timeline
from frontier_market.core.regulatory.board_lots import BoardLotRules, BoardType
from frontier_market.core.slb.short_selling import ShortSellingManager
from frontier_market.core.corporate_actions.base import CorporateActionType
from frontier_market.core.corporate_actions.dividends import CashDividend
from frontier_market.core.corporate_actions.splits import StockSplit
from frontier_market.core.compliance.hooks import PreTradeCheck, PostTradeCheck, CheckResult


# =====================================================================
# Circuit breaker scenarios
# =====================================================================


@pytest.mark.unit
class TestCircuitBreakerScenarios:
    """Verify circuit breaker halts prevent trading and resume correctly."""

    def _make_engine(self) -> RegulatoryEngine:
        eng = RegulatoryEngine.for_timeline(Timeline.ERA_2023_2025)
        # Set regular trading hours
        eng.set_simulation_time(datetime(2024, 6, 3, 11, 0))
        return eng

    def test_halt_blocks_order_validation(self):
        """Orders rejected while market is halted."""
        eng = self._make_engine()
        eng.set_previous_close("MZIM", 100.0)

        # Trigger market halt
        eng.trigger_market_halt(duration_minutes=30)
        assert eng.is_trading_halted()

        # Order validation should fail during halt
        result = eng.validate_order(
            ticker="MZIM", quantity=100,
            price=100.0, check_session=True,
        )
        assert not result.is_valid

    def test_halt_ends_after_duration(self):
        """Trading resumes after halt duration expires."""
        eng = self._make_engine()
        eng.set_previous_close("MZIM", 100.0)

        eng.trigger_market_halt(duration_minutes=30)
        assert eng.is_trading_halted()

        # Advance past halt
        eng.set_simulation_time(datetime(2024, 6, 3, 11, 35))
        assert not eng.is_trading_halted()

        # Order should now be valid
        result = eng.validate_order(
            ticker="MZIM", quantity=100,
            price=100.0, check_session=True,
        )
        assert result.is_valid

    def test_security_specific_halt(self):
        """Per-security halt blocks that ticker but not others."""
        eng = self._make_engine()
        eng.set_previous_close("MZIM", 100.0)
        eng.set_previous_close("KIBE", 50.0)

        eng.trigger_security_halt("MZIM", reason="Pending announcement")

        assert eng.is_trading_halted("MZIM")
        assert not eng.is_trading_halted("KIBE")


# =====================================================================
# Short selling scenarios
# =====================================================================


@pytest.mark.unit
class TestShortSellingScenarios:
    """Short selling position tracking and threshold disclosure."""

    def test_short_sale_requires_borrowing(self):
        """Short sale without borrowing transaction is rejected."""
        mgr = ShortSellingManager()
        mgr.shares_issued["MZIM"] = 1_000_000

        ok, msg = mgr.validate_short_sale(
            holder_id="H001",
            ticker="MZIM",
            quantity=500,
            borrowing_transaction_id=None,
        )
        assert not ok

    def test_short_sale_with_borrowing_accepted(self):
        """Short sale with valid borrowing transaction is accepted."""
        mgr = ShortSellingManager()
        mgr.shares_issued["MZIM"] = 1_000_000

        ok, msg = mgr.validate_short_sale(
            holder_id="H001",
            ticker="MZIM",
            quantity=500,
            borrowing_transaction_id="SLB_TX001",
        )
        assert ok

    def test_disclosure_threshold_5pct(self):
        """Disclosure triggered when short position reaches 5% of issued."""
        mgr = ShortSellingManager()
        mgr.shares_issued["MZIM"] = 100_000

        mgr.open_position("H001", "MZIM", 5_000, "SLB_001")
        assert mgr.check_disclosure_threshold("H001", "MZIM")

    def test_participant_max_10pct_blocks(self):
        """Regulation 16(3) caps each participant's short position at 10 % of
        the shares in issue: the participant at the cap is blocked, another
        participant is not."""
        mgr = ShortSellingManager()
        mgr.shares_issued["MZIM"] = 100_000

        # One participant's position at exactly 10%
        mgr.open_position("H001", "MZIM", 10_000, "SLB_001")

        ok, _msg = mgr.validate_short_sale(
            holder_id="H001", ticker="MZIM", quantity=100,
            borrowing_transaction_id="SLB_002",
        )
        assert not ok
        ok, _msg = mgr.validate_short_sale(
            holder_id="H002", ticker="MZIM", quantity=100,
            borrowing_transaction_id="SLB_003",
        )
        assert ok


# =====================================================================
# Corporate action scenarios
# =====================================================================


@pytest.mark.unit
class TestCorporateActionScenarios:
    """Corporate actions adjust prices and quantities correctly."""

    def test_dividend_reduces_reference_price(self):
        """Ex-date reference drops by dividend per share."""
        div = CashDividend(
            ticker="MZIM",
            action_type=CorporateActionType.CASH_DIVIDEND,
            ex_date=date(2024, 3, 1),
            dividend_per_share=5.0,
        )
        # Cum-price 120 → ex-price 115
        assert div.adjusted_reference_price(120.0) == 115.0

    def test_dividend_cannot_go_negative(self):
        """Dividend larger than price → adjusted price floors at 0."""
        div = CashDividend(
            ticker="MZIM",
            action_type=CorporateActionType.CASH_DIVIDEND,
            ex_date=date(2024, 3, 1),
            dividend_per_share=50.0,
        )
        assert div.adjusted_reference_price(30.0) == 0.0

    def test_stock_split_adjusts_price_and_quantity(self):
        """2-for-1 split halves price and doubles quantity."""
        split = StockSplit(
            ticker="MZIM",
            action_type=CorporateActionType.STOCK_SPLIT,
            ex_date=date(2024, 3, 1),
            ratio_new=2,
            ratio_old=1,
        )
        assert split.adjusted_reference_price(200.0) == 100.0
        assert split.split_factor == 2.0

    def test_5_for_1_split(self):
        """5-for-1 split divides price by 5 and multiplies shares by 5."""
        split = StockSplit(
            ticker="KIBE",
            action_type=CorporateActionType.STOCK_SPLIT,
            ex_date=date(2024, 6, 1),
            ratio_new=5,
            ratio_old=1,
        )
        assert split.adjusted_reference_price(500.0) == 100.0
        assert split.split_factor == 5.0


# =====================================================================
# Board routing scenarios
# =====================================================================


@pytest.mark.unit
class TestBoardRoutingScenarios:
    """Orders routed to the correct board based on size/value."""

    def _engine(self, timeline: Timeline = Timeline.POST_JULY_2025):
        return RegulatoryEngine.for_timeline(timeline)

    def test_odd_lot_routed_pre_2025(self):
        """Quantity below board lot → Odd Lots Board (pre-Jul 2025)."""
        eng = self._engine(Timeline.ERA_2023_2025)
        board = eng.route_order(
            ticker="MZIM", quantity=50, value_fmu=5_000,
        )
        assert board == BoardType.ODD_LOTS

    def test_normal_board_for_standard_lot(self):
        """Standard lot → Normal Board."""
        eng = self._engine(Timeline.ERA_2023_2025)
        board = eng.route_order(
            ticker="MZIM", quantity=100, value_fmu=10_000,
        )
        assert board == BoardType.NORMAL

    def test_block_trade_routing(self):
        """Large value order → Block Trade Board."""
        eng = self._engine(Timeline.POST_JULY_2025)
        board = eng.route_order(
            ticker="MZIM", quantity=100_000,
            value_fmu=4_000_000_000,  # 4B FMU (≥3B threshold)
            pct_of_shares=0.06,       # ≥5%
        )
        assert board == BoardType.BLOCK_TRADE

    def test_price_limit_varies_by_board(self):
        """Different boards have different price limits."""
        eng = self._engine(Timeline.POST_JULY_2025)
        rules = BoardLotRules(Timeline.POST_JULY_2025)

        assert rules.get_daily_price_limit(BoardType.NORMAL) == 0.10
        assert rules.get_daily_price_limit(BoardType.RECOVERY) == 0.05
        assert rules.get_daily_price_limit(BoardType.BLOCK_TRADE) == 0.30


# =====================================================================
# Compliance integration scenarios
# =====================================================================


@pytest.mark.unit
class TestComplianceScenarios:
    """Pre-trade checks block sanctioned entities; audit trail recorded."""

    def test_sanctions_block_order(self):
        """Sanctioned trader's order is blocked."""
        ptc = PreTradeCheck()
        ptc.add_sanction("TRADER_BANNED")

        result, reason = ptc.check("TRADER_BANNED")
        assert result == CheckResult.FREEZE
        assert "sanction" in reason.lower()

    def test_clean_trader_allowed(self):
        """Non-sanctioned trader passes pre-trade check."""
        ptc = PreTradeCheck()

        result, reason = ptc.check("TRADER_OK")
        assert result == CheckResult.ALLOW

    def test_large_cash_trade_flagged(self):
        """A trade at or above the cash threshold is flagged (a cash-transaction report)."""
        ptc = PostTradeCheck()
        ptc.set_era_threshold(post_2023=True)  # 1,950,000 FMU

        result, _ = ptc.check_trade(
            trader_id="T001", value_fmu=2_000_000,
        )
        assert result in (CheckResult.FLAG, CheckResult.BLOCK)

    def test_below_threshold_no_flag(self):
        """Trade below threshold passes cleanly."""
        ptc = PostTradeCheck()
        ptc.set_era_threshold(post_2023=True)

        result, _ = ptc.check_trade(
            trader_id="T001", value_fmu=500_000,
        )
        assert result == CheckResult.ALLOW

    def test_a_flag_keeps_the_time_it_was_given(self):
        """A flagged trade carries the timestamp its caller passed, or none:
        the check never reads the clock."""
        ptc = PostTradeCheck()
        ptc.set_era_threshold(post_2023=True)
        ptc.check_trade(trader_id="T001", value_fmu=2_000_000)
        ptc.check_trade(trader_id="T001", value_fmu=2_000_000,
                        timestamp=datetime(2024, 1, 2))
        assert [t["timestamp"] for t in ptc.flagged_trades] == [
            None, datetime(2024, 1, 2)]


# =====================================================================
# Order book matching scenarios
# =====================================================================


@pytest.mark.unit
class TestOrderBookScenarios:
    """Multi-order matching, partial fills, and price-time priority."""

    def test_limit_order_match(self):
        """Crossing limit orders produce a trade."""
        book = OrderBook(ticker="MZIM")
        book.set_time(datetime(2024, 6, 3, 11, 0))

        # Resting sell
        sell_order, _ = book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="SELLER",
        )

        # Aggressive buy crosses the spread
        buy_order, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="BUYER",
        )

        assert len(trades) == 1
        assert trades[0].price == 100.0
        assert trades[0].quantity == 100

    def test_partial_fill(self):
        """Buy partially fills against smaller sell."""
        book = OrderBook(ticker="MZIM")
        book.set_time(datetime(2024, 6, 3, 11, 0))

        book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=50, price=100.0, trader_id="SELLER",
        )

        buy_order, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="BUYER",
        )

        assert len(trades) == 1
        assert trades[0].quantity == 50
        assert buy_order.status == OrderStatus.PARTIALLY_FILLED

    def test_price_time_priority(self):
        """Earlier order at same price fills first."""
        book = OrderBook(ticker="MZIM")
        book.set_time(datetime(2024, 6, 3, 11, 0))

        # Two sells at same price — first should fill first
        sell1, _ = book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="SELLER_1",
        )
        sell2, _ = book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="SELLER_2",
        )

        # Buy 100 — should match against SELLER_1 (time priority)
        _, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="BUYER",
        )

        assert len(trades) == 1
        assert trades[0].seller_trader_id == "SELLER_1"

    def test_sweep_multiple_price_levels(self):
        """Large buy sweeps through multiple ask levels."""
        book = OrderBook(ticker="MZIM")
        book.set_time(datetime(2024, 6, 3, 11, 0))

        book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="S1",
        )
        book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=101.0, trader_id="S2",
        )

        _, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=200, price=101.0, trader_id="BUYER",
        )

        assert len(trades) == 2
        assert trades[0].price == 100.0
        assert trades[1].price == 101.0

    def test_cancel_removes_from_book(self):
        """Canceled order no longer matches."""
        book = OrderBook(ticker="MZIM")
        book.set_time(datetime(2024, 6, 3, 11, 0))

        sell, _ = book.submit_order(
            side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="SELLER",
        )

        assert book.cancel_order(sell.order_id)

        # Buy should not match
        buy, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=100, price=100.0, trader_id="BUYER",
        )
        assert len(trades) == 0
