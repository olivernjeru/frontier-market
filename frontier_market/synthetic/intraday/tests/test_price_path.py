"""Tests for the per-bar price-path simulator."""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.core.regulatory.tick_sizes import TickSizeRules
from frontier_market.synthetic.intraday.price_path import (
    NORMAL_BOARD_LIMIT_PCT,
    RECOVERY_BOARD_LIMIT_PCT,
    PathBar,
    PricePath,
    PricePathConfig,
    SECONDS_PER_TRADING_DAY,
    simulate_intraday_path,
)
from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def security():
    return generate_securities(1, seed=7)[0]


@pytest.fixture
def trading_date():
    return date(2024, 6, 19)  # arbitrary trading day in ERA_2023_2025


# ---------------------------------------------------------------------------
# Determinism (seed + ticker + date contract)
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_same_seed_same_path(self, security, trading_date):
        a = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=42)
        b = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=42)
        assert a.closes() == b.closes()

    def test_different_seed_different_path(self, security, trading_date):
        a = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
        b = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=2)
        assert a.closes() != b.closes()

    def test_different_date_different_path(self, security):
        a = simulate_intraday_path(security, date(2024, 6, 19), previous_close=100.0, seed=42)
        b = simulate_intraday_path(security, date(2024, 6, 18), previous_close=100.0, seed=42)
        assert a.closes() != b.closes()

    def test_different_ticker_different_path(self, trading_date):
        secs = generate_securities(2, seed=7)
        a = simulate_intraday_path(secs[0], trading_date, previous_close=100.0, seed=42)
        b = simulate_intraday_path(secs[1], trading_date, previous_close=100.0, seed=42)
        assert a.closes() != b.closes()


# ---------------------------------------------------------------------------
# circuit-breaker clamp
# ---------------------------------------------------------------------------


class TestCircuitBreakerClamp:
    def test_normal_board_default_limit(self, security, trading_date):
        """All bars must lie within ±10% of previous close on Normal Board."""
        prev = 100.0
        path = simulate_intraday_path(security, trading_date, previous_close=prev, seed=1)
        upper = prev * (1 + NORMAL_BOARD_LIMIT_PCT)
        lower = prev * (1 - NORMAL_BOARD_LIMIT_PCT)
        for b in path.bars:
            assert lower <= b.mid <= upper, (
                f"bar at {b.timestamp} mid={b.mid} outside ±10% band"
            )

    def test_recovery_board_tighter_limit(self, security, trading_date):
        prev = 100.0
        cfg = PricePathConfig(board_limit_pct=RECOVERY_BOARD_LIMIT_PCT)
        path = simulate_intraday_path(
            security, trading_date, previous_close=prev, seed=1, config=cfg,
        )
        upper = prev * (1 + RECOVERY_BOARD_LIMIT_PCT)
        lower = prev * (1 - RECOVERY_BOARD_LIMIT_PCT)
        for b in path.bars:
            assert lower <= b.mid <= upper

    def test_clamp_actually_binds_under_extreme_vol(self, security, trading_date):
        """High-vol config should produce bars that touch the clamp boundary."""
        cfg = PricePathConfig(annual_vol=5.0, garch_alpha=0.0, garch_beta=0.0)
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1, config=cfg)
        upper = 100.0 * (1 + NORMAL_BOARD_LIMIT_PCT)
        lower = 100.0 * (1 - NORMAL_BOARD_LIMIT_PCT)
        # At least one continuous bar should be at (or essentially at) a band edge
        cont_mids = [b.mid for b in path.bars if b.phase == SessionPhase.CONTINUOUS]
        assert any(math.isclose(m, upper, abs_tol=1.0) or math.isclose(m, lower, abs_tol=1.0) for m in cont_mids)


# ---------------------------------------------------------------------------
# tick-size grid
# ---------------------------------------------------------------------------


class TestTickGrid:
    def test_all_bars_snapped_to_tick(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=3)
        rules = TickSizeRules()
        for b in path.bars:
            tick = rules.get_tick_size(b.mid)
            ratio = b.mid / tick
            assert math.isclose(ratio, round(ratio), abs_tol=1e-6), (
                f"bar mid {b.mid} not on tick grid (tick={tick})"
            )


# ---------------------------------------------------------------------------
# session-aware behavior
# ---------------------------------------------------------------------------


class TestSessionAwareness:
    def test_pre_trading_emits_one_bar(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        pre = [b for b in path.bars if b.phase == SessionPhase.PRE_TRADING]
        assert len(pre) == 1

    def test_post_close_emits_one_bar(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        post = [b for b in path.bars if b.phase == SessionPhase.POST_CLOSE_CORRECTIONS]
        assert len(post) == 1

    def test_opening_auction_emits_one_bar(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        opens = [b for b in path.bars if b.phase == SessionPhase.OPENING_AUCTION]
        assert len(opens) == 1

    def test_closing_auction_emits_one_bar(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        closes = [b for b in path.bars if b.phase == SessionPhase.CLOSING_AUCTION]
        assert len(closes) == 1

    def test_continuous_bar_count_matches_interval(self, security, trading_date):
        # CONTINUOUS spans 09:31 → 15:00 = 5h29m = 19,740 sec.
        # With 60s bars: 329 bars.
        path = simulate_intraday_path(
            security, trading_date, previous_close=100.0, seed=4, bar_interval_seconds=60.0,
        )
        cont = [b for b in path.bars if b.phase == SessionPhase.CONTINUOUS]
        assert len(cont) == 329

    def test_60s_bars_total_count(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        # 1 pre + 1 open + 329 cont + 1 close + 1 post = 333 bars
        assert path.n_bars == 333

    def test_5min_bars_have_fewer_continuous(self, security, trading_date):
        path = simulate_intraday_path(
            security, trading_date, previous_close=100.0, seed=4, bar_interval_seconds=300.0,
        )
        cont = [b for b in path.bars if b.phase == SessionPhase.CONTINUOUS]
        # 19,740 / 300 = 65.8 → 66 bars (cursor < end)
        assert len(cont) == 66

    def test_non_continuous_bars_have_zero_realized_return(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=4)
        for b in path.bars:
            if b.phase != SessionPhase.CONTINUOUS:
                assert b.realized_return == 0.0


# ---------------------------------------------------------------------------
# Configuration validation
# ---------------------------------------------------------------------------


class TestConfigValidation:
    def test_negative_vol_rejected(self):
        with pytest.raises(ValueError, match="annual_vol"):
            PricePathConfig(annual_vol=-0.1)

    def test_garch_alpha_out_of_range(self):
        with pytest.raises(ValueError, match="garch_alpha"):
            PricePathConfig(garch_alpha=1.5)

    def test_garch_beta_out_of_range(self):
        with pytest.raises(ValueError, match="garch_beta"):
            PricePathConfig(garch_beta=-0.1)

    def test_garch_non_stationary_rejected(self):
        with pytest.raises(ValueError, match="stationarity"):
            PricePathConfig(garch_alpha=0.6, garch_beta=0.6)

    def test_band_limit_out_of_range(self):
        with pytest.raises(ValueError, match="board_limit_pct"):
            PricePathConfig(board_limit_pct=1.5)

    def test_zero_previous_close_rejected(self, security, trading_date):
        with pytest.raises(ValueError, match="previous_close"):
            simulate_intraday_path(security, trading_date, previous_close=0.0)

    def test_negative_bar_interval_rejected(self, security, trading_date):
        with pytest.raises(ValueError, match="bar_interval_seconds"):
            simulate_intraday_path(security, trading_date, previous_close=100.0, bar_interval_seconds=-1)

    def test_zero_bar_interval_rejected(self, security, trading_date):
        """Refused, as ``SyntheticMarket.generate`` and ``make_volume_profile`` do."""
        with pytest.raises(ValueError, match="bar_interval_seconds must be > 0"):
            simulate_intraday_path(security, trading_date, previous_close=100.0, bar_interval_seconds=0)


# ---------------------------------------------------------------------------
# Statistical sanity (loose — these are stochastic processes)
# ---------------------------------------------------------------------------


class TestStatisticalSanity:
    def test_low_vol_path_stays_near_open(self, security, trading_date):
        """With a very small annual_vol the path shouldn't wander far from prev close."""
        cfg = PricePathConfig(annual_vol=0.01, annual_drift=0.0)
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1, config=cfg)
        cont = [b.mid for b in path.bars if b.phase == SessionPhase.CONTINUOUS]
        # All bars should stay within 1% of prev close at this low vol
        for m in cont:
            assert abs(m - 100.0) / 100.0 < 0.02

    def test_realized_returns_sum_close_to_log_close_minus_log_open(self, security, trading_date):
        """Sum of per-bar log returns ≈ log(last_continuous_mid) - log(previous_close)."""
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=5)
        cont = [b for b in path.bars if b.phase == SessionPhase.CONTINUOUS]
        total = sum(b.realized_return for b in cont)
        recomputed = math.log(cont[-1].mid / 100.0)
        assert math.isclose(total, recomputed, abs_tol=1e-6)
