"""Tests for the sophisticated synthetic market maker."""

from __future__ import annotations

import pytest

from frontier_market.core.regulatory.timeline import Timeline
from frontier_market.synthetic.intraday.market_maker import (
    DEFAULT_LIQUID_CAPITAL_FLOOR_FMU,
    DEFAULT_MIN_QUANTITY,
    MMQuoteSide,
    MarketMakerConfig,
    SyntheticMarketMaker,
)
from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def security():
    return generate_securities(1, seed=11)[0]


@pytest.fixture
def mm_post_2025(security):
    return SyntheticMarketMaker(
        security=security,
        timeline=Timeline.POST_JULY_2025,
        initial_fair_value=100.0,
    )


@pytest.fixture
def mm_pre_2014(security):
    return SyntheticMarketMaker(
        security=security,
        timeline=Timeline.ERA_2006_2013,
        initial_fair_value=100.0,
    )


# ---------------------------------------------------------------------------
# Era gating
# ---------------------------------------------------------------------------


class TestEraGating:
    def test_pre_2014_inactive(self, mm_pre_2014):
        assert mm_pre_2014.is_active() is False

    def test_pre_2014_returns_no_quote(self, mm_pre_2014):
        q = mm_pre_2014.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q is None

    def test_post_2025_active(self, mm_post_2025):
        assert mm_post_2025.is_active() is True

    def test_2014_2020_active(self, security):
        mm = SyntheticMarketMaker(
            security=security,
            timeline=Timeline.ERA_2014_2021,
            initial_fair_value=100.0,
        )
        assert mm.is_active() is True

    def test_era_gate_can_be_disabled(self, security):
        cfg = MarketMakerConfig(require_formal_mm_era=False)
        mm = SyntheticMarketMaker(
            security=security,
            timeline=Timeline.ERA_2006_2013,
            config=cfg,
            initial_fair_value=100.0,
        )
        assert mm.is_active() is True


# ---------------------------------------------------------------------------
# Capital constraints
# ---------------------------------------------------------------------------


class TestCapitalConstraints:
    def test_initial_capital_above_floor(self, mm_post_2025):
        assert mm_post_2025.state.capital_fmu >= DEFAULT_LIQUID_CAPITAL_FLOOR_FMU

    def test_below_floor_forces_withdrawal(self, security):
        cfg = MarketMakerConfig(
            initial_capital_fmu=31_000_000.0,
            liquid_capital_floor_fmu=30_000_000.0,
        )
        mm = SyntheticMarketMaker(
            security=security,
            timeline=Timeline.POST_JULY_2025,
            config=cfg,
            initial_fair_value=100.0,
        )
        # Take a hit large enough to breach the floor: a 2M-FMU loss
        # on a 10k-share buy when price suddenly drops by 200 FMU each
        mm.state.fair_value = 100.0
        # We force a fill that loses 2M FMU directly
        mm.state.capital_fmu = 29_000_000.0  # below floor by construction
        mm._check_withdrawal()
        assert mm.state.withdrawn is True
        assert mm.state.withdraw_reason is not None
        assert "below liquid floor" in mm.state.withdraw_reason

    def test_initial_capital_below_floor_rejected(self):
        with pytest.raises(ValueError, match="liquid_capital_floor_fmu"):
            MarketMakerConfig(
                initial_capital_fmu=10_000_000.0,
                liquid_capital_floor_fmu=30_000_000.0,
            )


# ---------------------------------------------------------------------------
# Quote generation
# ---------------------------------------------------------------------------


class TestQuoting:
    def test_no_quote_during_pre_trading(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.PRE_TRADING, mid=100.0, vol_estimate=0.5)
        assert q is None

    def test_no_quote_during_opening_auction(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.OPENING_AUCTION, mid=100.0, vol_estimate=0.5)
        assert q is None

    def test_no_quote_during_closing_auction(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.CLOSING_AUCTION, mid=100.0, vol_estimate=0.5)
        assert q is None

    def test_no_quote_during_post_close(self, mm_post_2025):
        q = mm_post_2025.quote_for(
            SessionPhase.POST_CLOSE_CORRECTIONS, mid=100.0, vol_estimate=0.5,
        )
        assert q is None

    def test_continuous_quote_pair_returned(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q is not None
        assert q.bid.side == MMQuoteSide.BID
        assert q.ask.side == MMQuoteSide.ASK

    def test_ask_strictly_above_bid(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q.ask.price > q.bid.price

    def test_default_quote_size_is_min_quantity(self, mm_post_2025):
        q = mm_post_2025.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q.bid.size == DEFAULT_MIN_QUANTITY
        assert q.ask.size == DEFAULT_MIN_QUANTITY

    def test_inventory_skew_lowers_bid_when_long(self, security):
        # Two MMs, one with positive inventory
        mm_flat = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025, initial_fair_value=100.0,
        )
        mm_long = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025, initial_fair_value=100.0,
        )
        mm_long.state.inventory = 500_000.0

        q_flat = mm_flat.quote_for(SessionPhase.CONTINUOUS, 100.0, 0.5)
        q_long = mm_long.quote_for(SessionPhase.CONTINUOUS, 100.0, 0.5)
        # Long inventory → MM wants to offload → bid lower or equal
        assert q_long.bid.price <= q_flat.bid.price
        # And ask lower (cheaper) to encourage selling — inventory mgmt
        assert q_long.ask.price <= q_flat.ask.price


class TestInventoryLimit:
    def test_max_long_suppresses_bid(self, security):
        cfg = MarketMakerConfig(max_inventory=10_000.0, inventory_skew_coef=0.0)
        mm = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025, config=cfg,
            initial_fair_value=100.0,
        )
        mm.state.inventory = 10_000.0
        q = mm.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q.bid.size == 0   # MM won't add more
        assert q.ask.size > 0

    def test_max_short_suppresses_ask(self, security):
        cfg = MarketMakerConfig(max_inventory=10_000.0, inventory_skew_coef=0.0)
        mm = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025, config=cfg,
            initial_fair_value=100.0,
        )
        mm.state.inventory = -10_000.0
        q = mm.quote_for(SessionPhase.CONTINUOUS, mid=100.0, vol_estimate=0.5)
        assert q.bid.size > 0
        assert q.ask.size == 0


# ---------------------------------------------------------------------------
# Fill bookkeeping + adverse-selection toxicity
# ---------------------------------------------------------------------------


class TestFillBookkeeping:
    def test_buy_fill_increases_inventory(self, mm_post_2025):
        mm_post_2025.apply_fill(MMQuoteSide.BID, price=99.5, size=1000)
        assert mm_post_2025.state.inventory == 1000

    def test_sell_fill_decreases_inventory(self, mm_post_2025):
        mm_post_2025.apply_fill(MMQuoteSide.ASK, price=100.5, size=1000)
        assert mm_post_2025.state.inventory == -1000

    def test_pnl_positive_when_buying_below_fair(self, mm_post_2025):
        # fair = 100, buy at 99.5 → PnL = (100 - 99.5) × 1000 = 500
        mm_post_2025.apply_fill(MMQuoteSide.BID, price=99.5, size=1000)
        assert mm_post_2025.state.cumulative_realized_pnl == pytest.approx(500.0)

    def test_pnl_positive_when_selling_above_fair(self, mm_post_2025):
        mm_post_2025.apply_fill(MMQuoteSide.ASK, price=100.5, size=1000)
        # PnL = (100 - 100.5) × -1000 = 500
        assert mm_post_2025.state.cumulative_realized_pnl == pytest.approx(500.0)

    def test_capital_updates_with_pnl(self, mm_post_2025):
        before = mm_post_2025.state.capital_fmu
        mm_post_2025.apply_fill(MMQuoteSide.BID, price=99.5, size=1000)
        assert mm_post_2025.state.capital_fmu == pytest.approx(before + 500.0)


class TestToxicFlowDetection:
    def test_one_sided_flow_widens_spread(self, security):
        # Use a max_spread_pct large enough that toxic widening can take
        # effect without hitting the cap. Default 1% → max_half=0.5 at
        # mid=100 which would already cap a vol-driven half-spread of 1.0.
        cfg = MarketMakerConfig(
            toxic_flow_window_bars=5,
            toxic_widen_multiplier=3.0,
            inventory_skew_coef=0.0,    # isolate the spread effect
            spread_vol_coef=1.0,        # smaller half-spread so cap doesn't bind
            max_spread_pct=0.05,        # 500 bps cap (room to widen)
        )
        mm = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025, config=cfg,
            initial_fair_value=100.0,
        )
        # Get baseline spread (no toxic flow): half = max(tick, 0.5) = 0.5
        baseline = mm.quote_for(SessionPhase.CONTINUOUS, 100.0, 0.5).spread

        # Push 5 bars of one-sided buys (MM keeps buying = inventory grows)
        for _ in range(5):
            mm.apply_fill(MMQuoteSide.BID, price=99.5, size=1000)

        # Toxic-flow detected: half = min(0.5×3, 5.0) = 1.5
        widened = mm.quote_for(SessionPhase.CONTINUOUS, 100.0, 0.5).spread
        assert widened > baseline


# ---------------------------------------------------------------------------
# Auction obligations
# ---------------------------------------------------------------------------


class TestAuctionObligation:
    def test_no_provision_outside_auctions(self, mm_post_2025):
        assert mm_post_2025.auction_provision(SessionPhase.CONTINUOUS, imbalance=10_000) == 0
        assert mm_post_2025.auction_provision(SessionPhase.PRE_TRADING, imbalance=10_000) == 0

    def test_opening_auction_provides_up_to_imbalance(self, mm_post_2025):
        size = mm_post_2025.auction_provision(
            SessionPhase.OPENING_AUCTION, imbalance=2_000,
        )
        assert size == 2_000

    def test_capped_at_5x_min_quantity(self, mm_post_2025):
        size = mm_post_2025.auction_provision(
            SessionPhase.OPENING_AUCTION, imbalance=1_000_000,
        )
        # Cap = 5 × DEFAULT_MIN_QUANTITY = 5_000
        assert size == 5 * DEFAULT_MIN_QUANTITY

    def test_inactive_mm_provides_zero(self, mm_pre_2014):
        size = mm_pre_2014.auction_provision(
            SessionPhase.OPENING_AUCTION, imbalance=2_000,
        )
        assert size == 0


# ---------------------------------------------------------------------------
# Fair-value tracker
# ---------------------------------------------------------------------------


class TestFairValueTracker:
    def test_first_observation_initializes(self, security):
        mm = SyntheticMarketMaker(
            security=security, timeline=Timeline.POST_JULY_2025,
        )
        # No initial_fair_value provided
        assert mm.state.fair_value == 0.0
        mm.observe(100.0)
        assert mm.state.fair_value == 100.0

    def test_smoothing_blends(self, mm_post_2025):
        # Initial fair = 100, observe 110 with smoothing 0.10
        # → 100 * 0.9 + 110 * 0.1 = 101.0
        mm_post_2025.observe(110.0, smoothing=0.10)
        assert mm_post_2025.state.fair_value == pytest.approx(101.0)

    def test_smoothing_validation(self, mm_post_2025):
        with pytest.raises(ValueError, match="smoothing"):
            mm_post_2025.observe(110.0, smoothing=0)
        with pytest.raises(ValueError, match="smoothing"):
            mm_post_2025.observe(110.0, smoothing=1.5)


# ---------------------------------------------------------------------------
# Status diagnostics
# ---------------------------------------------------------------------------


class TestStatus:
    def test_status_reflects_active(self, mm_post_2025):
        assert mm_post_2025.status().active is True

    def test_status_reflects_inactive_pre_2014(self, mm_pre_2014):
        assert mm_pre_2014.status().active is False

    def test_presence_ratio_initially_zero(self, mm_post_2025):
        assert mm_post_2025.status().presence_ratio == 0.0

    def test_presence_ratio_grows_with_quoting(self, mm_post_2025):
        for _ in range(10):
            mm_post_2025.quote_for(SessionPhase.CONTINUOUS, 100.0, 0.5)
        assert mm_post_2025.status().presence_ratio == 1.0


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------


class TestConfigValidation:

    def test_min_quantity_zero_rejected(self):
        with pytest.raises(ValueError, match="min_quantity"):
            MarketMakerConfig(min_quantity=0)

    def test_max_inventory_zero_rejected(self):
        with pytest.raises(ValueError, match="max_inventory"):
            MarketMakerConfig(max_inventory=0)

    def test_toxic_widen_below_one_rejected(self):
        with pytest.raises(ValueError, match="toxic_widen_multiplier"):
            MarketMakerConfig(toxic_widen_multiplier=0.5)
