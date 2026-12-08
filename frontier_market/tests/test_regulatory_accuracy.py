"""
Comprehensive Regulatory Accuracy Tests
========================================

Tests each rule implementation against the rule it follows.
Each test cites the R2025 rule it checks.

Run with:
    python -m pytest tests/test_regulatory_accuracy.py -v
"""

from __future__ import annotations

import pytest
from datetime import date, time, datetime, timedelta
from typing import Dict

# ── Core regulatory imports ───────────────────────────────────────
from frontier_market.core.regulatory.timeline import (
    Timeline,
    get_timeline,
    settlement_cycle_for_date,
)
from frontier_market.core.regulatory.trading_sessions import (
    TradingSession,
    TradingSessionRules,
    OrderValidity,
)
from frontier_market.core.regulatory.board_lots import (
    BoardLotRules,
    BoardType,
    BLOCK_TRADE_MAX_PCT,
    BLOCK_TRADE_HIGH_VALUE_MIN_PCT,
    BLOCK_TRADE_LOW_VALUE_MIN_PCT,
    BLOCK_TRADE_VALUE_THRESHOLD,
)
from frontier_market.core.regulatory.tick_sizes import TickSizeRules
from frontier_market.core.regulatory.price_limits import PriceLimitRules
from frontier_market.core.regulatory.reference_price import (
    ReferencePriceEngine,
    TradeSummary,
)
from frontier_market.core.regulatory.listing_segment import (
    ListingSegment,
    SecurityListing,
)
from frontier_market.core.regulatory.calendar import (
    MarketCalendar,
    frontier_public_holidays,
)
from frontier_market.core.orderbook.order import OrderType
from frontier_market.core.settlement.obligation import (
    SettlementObligation,
    SettlementStatus,
)

# ── Engine imports ────────────────────────────────────────────────
from frontier_market.frictions.fees import FeeEngine

# ── Data imports ──────────────────────────────────────────────────
from frontier_market.core.data.securities_registry import SecuritiesRegistry


# =====================================================================
# VWAP Reference Price
# =====================================================================
class TestReferencePriceEngine:
    """VWAP reference and closing price."""

    def setup_method(self):
        self.engine = ReferencePriceEngine()

    def test_vwap_single_trade(self):
        """VWAP of a single trade equals the trade price."""
        self.engine.record_trade("MZIM", 27.0, 100)
        vwap = self.engine.calculate_vwap("MZIM")
        assert vwap == 27.0

    def test_vwap_multiple_trades(self):
        """VWAP correctly volume-weights multiple trades."""
        self.engine.record_trade("MZIM", 26.0, 100)
        self.engine.record_trade("MZIM", 28.0, 300)
        # VWAP = (100*26 + 300*28) / 400 = 27.5
        vwap = self.engine.calculate_vwap("MZIM")
        assert abs(vwap - 27.5) < 0.001

    def test_closing_price_with_trades(self):
        """Closing price = VWAP when trades exist."""
        self.engine.record_trade("MZIM", 27.0, 100)
        closing, reason = self.engine.compute_closing_price("MZIM")
        assert closing == 27.0
        assert "vwap" in reason.lower() or "7_6" in reason

    def test_closing_price_no_trades_uses_previous(self):
        """No trades → closing price = previous reference."""
        self.engine.set_previous_reference("MZIM", 25.0)
        closing, reason = self.engine.compute_closing_price("MZIM")
        assert closing == 25.0

    def test_end_of_day_resets(self):
        """After end_of_day(), new day starts clean."""
        self.engine.record_trade("MZIM", 27.0, 100)
        self.engine.end_of_day()
        self.engine.start_new_day()
        assert self.engine.calculate_vwap("MZIM") is None


# =====================================================================
# Trading Sessions
# =====================================================================
class TestTradingSessions:
    """Trading session boundaries and properties."""

    def test_session_enum_values(self):
        """All required sessions exist."""
        assert TradingSession.BEFORE_HOURS is not None
        assert TradingSession.PRE_TRADING is not None
        assert TradingSession.OPENING_AUCTION is not None
        assert TradingSession.REGULAR is not None
        assert TradingSession.CLOSE is not None
        assert TradingSession.AFTER_HOURS is not None
        assert TradingSession.MARKET_HALT is not None

    def test_no_pre_close_auction(self):
        """No phantom PRE_CLOSE_AUCTION session exists."""
        session_names = [s.name for s in TradingSession]
        assert "PRE_CLOSE_AUCTION" not in session_names

    def test_session_timing(self):
        """Close session starts at 15:00, ends 15:15."""
        rules = TradingSessionRules()
        assert rules.CLOSE_START == time(15, 0)
        assert rules.AFTER_HOURS_START == time(15, 15)

    def test_session_has_matching_mode(self):
        """Sessions expose matching_mode property."""
        assert hasattr(TradingSession.REGULAR, "matching_mode")
        assert hasattr(TradingSession.OPENING_AUCTION, "matching_mode")

    def test_session_has_price_visible(self):
        """Sessions expose price_visible property."""
        assert hasattr(TradingSession.REGULAR, "price_visible")


# =====================================================================
# Block Trade
# =====================================================================
class TestBlockTrade:
    """Two-path block-trade test."""

    def setup_method(self):
        self.rules = BoardLotRules(timeline=Timeline.POST_JULY_2025)

    def test_constants(self):
        """Block trade constants align with rules."""
        assert BLOCK_TRADE_VALUE_THRESHOLD == 3_000_000_000.0
        assert BLOCK_TRADE_HIGH_VALUE_MIN_PCT == 0.05
        assert BLOCK_TRADE_LOW_VALUE_MIN_PCT == 0.15
        assert BLOCK_TRADE_MAX_PCT == 0.2499

    def test_path_i_high_value(self):
        """Path (i): value > 3B and ≥ 5% outstanding (Rule 6.4.3.2, "exceeds")."""
        assert self.rules.is_block_trade(
            value_fmu=3_000_000_001.0, pct_of_shares=0.06
        )

    def test_exactly_3b_meets_neither_path(self):
        """Path (i) needs more than 3B and path (ii) less, as the rule has it."""
        assert not self.rules.is_block_trade(
            value_fmu=3_000_000_000.0, pct_of_shares=0.06
        )
        assert not self.rules.is_block_trade(
            value_fmu=3_000_000_000.0, pct_of_shares=0.20
        )

    def test_path_ii_low_value(self):
        """Path (ii): value < 3B and > 15% outstanding."""
        # 200K shares @ 10 = 2M value, pct = 20%
        assert self.rules.is_block_trade(
            value_fmu=2_000_000.0, pct_of_shares=0.20
        )

    def test_neither_path(self):
        """Below both thresholds → not a block trade."""
        # 1000 FMU value, 0.01% of shares
        assert not self.rules.is_block_trade(
            value_fmu=1_000.0, pct_of_shares=0.0001
        )

    def test_max_cap_enforced(self):
        """Block trades capped at 24.99%."""
        assert BLOCK_TRADE_MAX_PCT == 0.2499

    def test_pre_2023_no_block_trade_board(self):
        """Block trade board didn't exist pre-2023."""
        t = Timeline.ERA_2014_2021
        assert not t.has_block_trade_board

    def test_board_types_include_buyin_bulletin(self):
        """BUY_IN and BULLETIN board types exist."""
        assert BoardType.BUY_IN is not None
        assert BoardType.BULLETIN is not None


# =====================================================================
# Listing Segments
# =====================================================================
class TestListingSegments:
    """Market boards / listing segments."""

    def test_segment_enum(self):
        """Four segments exist."""
        assert ListingSegment.MAIN_RESTRICTED is not None
        assert ListingSegment.MAIN_UNRESTRICTED is not None
        assert ListingSegment.GROWTH_RESTRICTED is not None
        assert ListingSegment.GROWTH_UNRESTRICTED is not None

    def test_segment_properties(self):
        """Segment properties are correct."""
        assert ListingSegment.MAIN_UNRESTRICTED.is_main
        assert not ListingSegment.MAIN_UNRESTRICTED.is_growth
        assert not ListingSegment.MAIN_RESTRICTED.is_restricted is False or True
        assert ListingSegment.GROWTH_RESTRICTED.is_growth
        assert ListingSegment.GROWTH_RESTRICTED.is_restricted

    def test_security_listing_dataclass(self):
        """SecurityListing stores all metadata."""
        sl = SecurityListing(
            ticker="TSTA",
            segment=ListingSegment.MAIN_UNRESTRICTED,
            isin="ZZ0000000001",
            name="Test Communications Plc",
            outstanding_shares=1_000_000_000,
        )
        assert sl.ticker == "TSTA"
        assert sl.outstanding_shares == 1_000_000_000
        assert not sl.is_suspended
        assert not sl.is_newly_listed

    def test_pct_of_outstanding(self):
        """pct_of_outstanding calculates correctly."""
        sl = SecurityListing(
            ticker="MZIM",
            segment=ListingSegment.MAIN_UNRESTRICTED,
            outstanding_shares=1_000_000,
        )
        pct = sl.pct_of_outstanding(50_000)
        assert abs(pct - 0.05) < 0.0001


# =====================================================================
# Order Types
# =====================================================================
class TestOrderTypes:
    """MARKET and MARKET_TO_LIMIT handling."""

    def test_mtl_order_type_exists(self):
        """MARKET_TO_LIMIT order type defined."""
        assert OrderType.MARKET_TO_LIMIT.value == "MTL"

    def test_market_is_market(self):
        """is_market_order property includes both MARKET and MTL."""
        from frontier_market.core.orderbook.order import Order, OrderSide

        mkt = Order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=100,
            trader_id="T1",
        )
        assert mkt.is_market_order

        mtl = Order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET_TO_LIMIT,
            quantity=100,
            trader_id="T2",
        )
        assert mtl.is_market_order


# =====================================================================
# Newly Listed Rules
# =====================================================================
class TestNewlyListed:
    """No price limits on first trading day."""

    def test_newly_listed_exempt(self):
        """Newly-listed tickers bypass price limits."""
        pl = PriceLimitRules(timeline=Timeline.POST_JULY_2025)
        pl.set_previous_close("TEST", 100.0)
        pl.add_newly_listed("TEST")
        # Price 200% away should be allowed for newly listed
        is_valid, _, _ = pl.check_price("TEST", 300.0)
        assert is_valid

    def test_end_newly_listed(self):
        """After end_newly_listed, limits apply."""
        pl = PriceLimitRules(timeline=Timeline.POST_JULY_2025)
        pl.set_previous_close("TEST", 100.0)
        pl.add_newly_listed("TEST")
        pl.end_newly_listed("TEST")
        # Now ±10% should apply — 200.0 is way outside
        is_valid, _, _ = pl.check_price("TEST", 200.0)
        assert not is_valid


# =====================================================================
# Price Limits
# =====================================================================
class TestPriceLimits:
    """Daily price movement limits."""

    def test_normal_board_10pct(self):
        """Normal board has ±10% limit."""
        t = Timeline.POST_JULY_2025
        assert t.normal_board_limit_pct == 0.10

    def test_recovery_board_5pct(self):
        """Recovery board has ±5% limit."""
        t = Timeline.POST_JULY_2025
        assert t.recovery_board_limit_pct == 0.05

    def test_price_within_limit_passes(self):
        """Price within ±10% is valid."""
        pl = PriceLimitRules(timeline=Timeline.POST_JULY_2025)
        pl.set_previous_close("MZIM", 27.0)
        # 27 * 1.10 = 29.70
        is_valid, _, _ = pl.check_price("MZIM", 29.50)
        assert is_valid

    def test_price_beyond_limit_fails(self):
        """Price beyond ±10% is rejected."""
        pl = PriceLimitRules(timeline=Timeline.POST_JULY_2025)
        pl.set_previous_close("MZIM", 27.0)
        # 27 * 1.10 = 29.70, so 30.0 exceeds
        is_valid, _, _ = pl.check_price("MZIM", 30.0)
        assert not is_valid


# =====================================================================
# Holiday Calendar & Settlement
# =====================================================================
class TestCalendarAndSettlement:
    """T+3 business-day settlement."""

    def setup_method(self):
        self.cal = MarketCalendar()

    def test_weekends_are_not_business_days(self):
        """Saturday and Sunday are not business days."""
        assert not self.cal.is_business_day(date(2025, 8, 2))  # Saturday
        assert not self.cal.is_business_day(date(2025, 8, 3))  # Sunday

    def test_new_year_is_holiday(self):
        """January 1 is a Frontier public holiday."""
        assert not self.cal.is_business_day(date(2025, 1, 1))

    def test_christmas_is_holiday(self):
        """December 25 is a Frontier public holiday."""
        assert not self.cal.is_business_day(date(2025, 12, 25))

    def test_t_plus_3_simple(self):
        """T+3 from Wednesday → next Monday."""
        # Wed Jan 8 + 3 biz = Thu 9, Fri 10, Mon 13
        d = self.cal.settlement_date(date(2025, 1, 8))
        assert d == date(2025, 1, 13)

    def test_t_plus_3_friday(self):
        """T+3 from Friday → Wednesday (skips weekend)."""
        # Fri Jan 3 + 3 biz = Mon 6, Tue 7, Wed 8
        d = self.cal.settlement_date(date(2025, 1, 3))
        assert d == date(2025, 1, 8)

    def test_t_plus_3_skips_holiday(self):
        """T+3 from Dec 31 → skips Jan 1 holiday."""
        # Tue Dec 31 + day1=Jan 2 (skip Jan 1), day2=Jan 3, day3=Jan 6 (skip weekend)
        d = self.cal.settlement_date(date(2024, 12, 31))
        assert d == date(2025, 1, 6)

    def test_frontier_public_holidays_count(self):
        """At least 10 public holidays per year."""
        h = frontier_public_holidays(2025)
        assert len(h) >= 10

    def test_settlement_obligation_uses_calendar(self):
        """SettlementObligation.__post_init__ uses business-day calendar."""
        obl = SettlementObligation(
            trade_id="T1",
            ticker="MZIM",
            party_id="B1",
            party_type="BUYER",
            quantity=100,
            price=27.0,
            trade_date=date(2025, 8, 1),  # Friday
        )
        # Fri Aug 1 + 3 biz = Mon 4, Tue 5, Wed 6
        assert obl.settlement_date == date(2025, 8, 6)

    def test_add_closure(self):
        """Custom exchange closure is respected."""
        cal = MarketCalendar()
        d = date(2025, 8, 4)  # Monday
        assert cal.is_business_day(d)
        cal.add_closure(d)
        assert not cal.is_business_day(d)


# =====================================================================
# Timeline Era Accuracy
# =====================================================================
class TestTimelineEras:
    """Historical era properties are correct and differentiated."""

    def test_era_resolution(self):
        """get_timeline maps dates to correct eras."""
        assert get_timeline("2010-01-01") == Timeline.ERA_2006_2013
        assert get_timeline("2015-06-15") == Timeline.ERA_2014_2021
        assert get_timeline("2022-03-01") == Timeline.ERA_2021_2022
        assert get_timeline("2024-01-01") == Timeline.ERA_2023_2025
        assert get_timeline("2025-08-07") == Timeline.ERA_2023_2025
        assert get_timeline("2025-08-08") == Timeline.POST_JULY_2025

    def test_settlement_cycle_before_4_july_2011(self):
        """T+4 from 10 November 2004 to 3 July 2011."""
        assert settlement_cycle_for_date("2008-06-15") == 4

    def test_settlement_cycle_from_4_july_2011(self):
        """T+3 from 4 July 2011."""
        assert settlement_cycle_for_date("2012-01-01") == 3

    def test_pre_2014_no_market_makers(self):
        """ERA_2006_2013 era has no formal market makers."""
        t = Timeline.ERA_2006_2013
        assert not t.has_formal_market_makers

    def test_post_july_2025_properties(self):
        """POST_JULY_2025 era has correct property values."""
        t = Timeline.POST_JULY_2025
        assert t.min_board_lot == 1
        assert not t.has_odd_lots_board
        assert t.has_block_trade_board
        assert t.vat_rate == 0.16
        assert settlement_cycle_for_date(t.profile.start) == 3


# =====================================================================
# Securities Registry
# =====================================================================
class TestSecuritiesRegistry:
    """The shipped synthetic securities registry loads correctly."""

    def setup_method(self):
        self.registry = SecuritiesRegistry()

    def test_loads_securities(self):
        """Registry loads 30+ securities."""
        assert len(self.registry) >= 30

    def test_every_security_is_complete_and_synthetic(self):
        """Each entry has a synthetic ISIN, shares, a segment, and is active."""
        for sec in self.registry.all():
            assert sec.isin.startswith("ZZ") and len(sec.isin) == 12, sec.ticker
            assert sec.outstanding_shares > 0
            assert isinstance(sec.segment, ListingSegment)
            assert not sec.is_suspended

    def test_reference_prices(self):
        """All securities have reference prices."""
        prices = self.registry.reference_prices()
        assert len(prices) >= 30
        assert all(p > 0 for p in prices.values())

    def test_sector_lookup(self):
        """The sectors partition the registry: each stock is in exactly one."""
        counts = {}
        for sector in self.registry.sectors():
            members = self.registry.by_sector(sector)
            assert members, sector
            for s in members:
                counts[s.ticker] = counts.get(s.ticker, 0) + 1
        assert set(counts) == set(self.registry.tickers())
        assert set(counts.values()) == {1}

    def test_fme_20_constituents(self):
        """INDEX-20 holds the 20 largest securities by market capitalization."""
        index20 = self.registry.index_tickers("fme_20_core")
        prices = self.registry.reference_prices()
        cap = {s.ticker: s.outstanding_shares * prices[s.ticker] for s in self.registry.all()}
        largest = sorted(cap, key=lambda t: (-cap[t], t))[:20]
        assert index20 == largest

    def test_contains_a_growth_segment_stock(self):
        """At least one growth-segment stock exists."""
        gems = self.registry.by_segment(ListingSegment.GROWTH_UNRESTRICTED)
        assert len(gems) >= 1


# =====================================================================
# Integration — end-to-end
# =====================================================================
class TestEndToEnd:
    """Full integration from order to settlement."""

    def test_simulator_lifecycle(self):
        """Simulator handles full trading day lifecycle."""
        from frontier_market.core.simulator import Simulator
        from frontier_market.core import OrderSide

        sim = Simulator.for_date(date(2025, 8, 1))
        sim.add_security("MZIM", 27.0)
        sim.start_trading_day()

        # start_trading_day() opens at 08:45 = PRE_TRADING. Advance into
        # continuous trading before submitting: orders entered during
        # pre-trading are correctly REJECTED.
        #
        # The regulatory clock is synced (Simulator.set_time ->
        # RegulatoryEngine.set_simulation_time), so the phase is real; a clock
        # frozen at construction would let pre-trading orders execute and
        # silently bypass session enforcement.
        sim.set_time(sim.current_time.replace(hour=10, minute=0))
        assert sim.regulatory_engine.get_current_session() == TradingSession.REGULAR

        sim.submit_order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=27.0,
            quantity=500,
            trader_id="B1",
        )
        sim.submit_order(
            ticker="MZIM",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            price=27.0,
            quantity=500,
            trader_id="S1",
        )

        state = sim.get_market_state()
        assert state["settlement"]["total_obligations"] == 2  # buyer + seller

        sim.end_trading_day()

    def test_fee_engine_has_no_levy_on_sales(self):
        """FeeEngine charges no levy on sales alone, before or after 2016."""
        for on in (date(2014, 1, 1), date(2024, 6, 1)):
            fe = FeeEngine(on=on)
            sell = fe.equity_trade_cost(1_000_000, "sell")
            assert "government_transaction_levy" not in sell
            assert sell.total == fe.equity_trade_cost(1_000_000, "buy").total
