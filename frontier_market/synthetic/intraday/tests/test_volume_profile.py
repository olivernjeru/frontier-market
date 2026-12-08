"""Tests for the U-shape + auction-concentration volume profile."""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.intraday.volume_profile import (
    DEFAULT_CLOSING_AUCTION_FRAC,
    DEFAULT_OPENING_AUCTION_FRAC,
    VolumeProfile,
    VolumeProfileConfig,
    _u_shape_weights,
    make_volume_profile,
)
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def security():
    return generate_securities(1, seed=11)[0]


@pytest.fixture
def trading_date():
    return date(2024, 6, 19)


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_same_seed_same_profile(self, security, trading_date):
        a = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=42)
        b = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=42)
        assert [bar.volume for bar in a.bars] == [bar.volume for bar in b.bars]

    def test_different_seeds_differ(self, security, trading_date):
        a = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=1)
        b = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=2)
        assert [bar.volume for bar in a.bars] != [bar.volume for bar in b.bars]


# ---------------------------------------------------------------------------
# Total volume conservation
# ---------------------------------------------------------------------------


class TestVolumeConservation:
    def test_total_matches_target(self, security, trading_date):
        target = 5_000_000.0
        prof = make_volume_profile(security, trading_date, daily_volume=target, seed=3)
        assert math.isclose(prof.total_volume, target, rel_tol=1e-6)

    def test_zero_target_yields_zero_volume(self, security, trading_date):
        prof = make_volume_profile(security, trading_date, daily_volume=0.0, seed=3)
        assert prof.total_volume == 0.0


# ---------------------------------------------------------------------------
# Auction concentrations
# ---------------------------------------------------------------------------


class TestAuctionConcentrations:
    def test_opening_auction_default_fraction(self, security, trading_date):
        target = 1_000_000.0
        prof = make_volume_profile(security, trading_date, daily_volume=target, seed=3)
        assert math.isclose(
            prof.opening_auction_volume,
            target * DEFAULT_OPENING_AUCTION_FRAC,
            rel_tol=1e-6,
        )

    def test_closing_auction_default_fraction(self, security, trading_date):
        target = 1_000_000.0
        prof = make_volume_profile(security, trading_date, daily_volume=target, seed=3)
        assert math.isclose(
            prof.closing_auction_volume,
            target * DEFAULT_CLOSING_AUCTION_FRAC,
            rel_tol=1e-6,
        )

    def test_continuous_volume_is_remainder(self, security, trading_date):
        target = 1_000_000.0
        prof = make_volume_profile(security, trading_date, daily_volume=target, seed=3)
        expected = target * (1 - DEFAULT_OPENING_AUCTION_FRAC - DEFAULT_CLOSING_AUCTION_FRAC)
        assert math.isclose(prof.continuous_volume, expected, rel_tol=1e-6)


# ---------------------------------------------------------------------------
# U-shape property
# ---------------------------------------------------------------------------


class TestUShape:
    def test_weights_sum_to_n(self):
        for n in (5, 10, 50, 329):
            ws = _u_shape_weights(n, depth=0.4)
            assert math.isclose(sum(ws), float(n), rel_tol=1e-9)

    def test_weights_endpoints_higher_than_midpoint(self):
        ws = _u_shape_weights(101, depth=0.4)
        midpoint = ws[50]
        assert ws[0] > midpoint
        assert ws[-1] > midpoint

    def test_weights_symmetric(self):
        ws = _u_shape_weights(101, depth=0.4)
        for i in range(50):
            assert math.isclose(ws[i], ws[-1 - i], rel_tol=1e-9)

    def test_depth_one_yields_flat_weights(self):
        ws = _u_shape_weights(50, depth=1.0)
        for w in ws:
            assert math.isclose(w, 1.0, rel_tol=1e-9)

    def test_continuous_bars_show_u_shape_on_average(self, security, trading_date):
        """With noise off, the early-and-late continuous bars should
        carry more volume than the midday bars."""
        cfg = VolumeProfileConfig(noise_cv=0.0)
        prof = make_volume_profile(
            security, trading_date, daily_volume=1_000_000.0, seed=1, config=cfg,
        )
        cont = [b.volume for b in prof.bars if b.phase == SessionPhase.CONTINUOUS]
        # 329 continuous bars: compare first + last 30 against midday 30
        edge = sum(cont[:30]) + sum(cont[-30:])
        midday_start = (len(cont) // 2) - 15
        middle = sum(cont[midday_start:midday_start + 30])
        assert edge > middle * 1.5


# ---------------------------------------------------------------------------
# Phase-level invariants
# ---------------------------------------------------------------------------


class TestPhaseInvariants:
    def test_pre_trading_volume_is_zero(self, security, trading_date):
        prof = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=1)
        for b in prof.bars:
            if b.phase == SessionPhase.PRE_TRADING:
                assert b.volume == 0.0

    def test_post_close_corrections_volume_is_zero(self, security, trading_date):
        prof = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=1)
        for b in prof.bars:
            if b.phase == SessionPhase.POST_CLOSE_CORRECTIONS:
                assert b.volume == 0.0

    def test_all_volumes_non_negative(self, security, trading_date):
        prof = make_volume_profile(security, trading_date, daily_volume=1_000_000.0, seed=1)
        assert all(b.volume >= 0 for b in prof.bars)


# ---------------------------------------------------------------------------
# Bar count parity with price_path
# ---------------------------------------------------------------------------


class TestBarCountParity:
    """Volume bars must align with price-path bars at the same interval."""

    def test_bar_count_matches_price_path_count(self, security, trading_date):
        from frontier_market.synthetic.intraday.price_path import simulate_intraday_path
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
        prof = make_volume_profile(security, trading_date, daily_volume=1e6, seed=1)
        assert path.n_bars == prof.n_bars

    def test_bar_phases_align(self, security, trading_date):
        from frontier_market.synthetic.intraday.price_path import simulate_intraday_path
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
        prof = make_volume_profile(security, trading_date, daily_volume=1e6, seed=1)
        for pb, vb in zip(path.bars, prof.bars):
            assert pb.phase == vb.phase
            assert pb.timestamp == vb.timestamp


# ---------------------------------------------------------------------------
# Configuration validation
# ---------------------------------------------------------------------------


class TestConfigValidation:
    def test_negative_auction_fraction_rejected(self):
        with pytest.raises(ValueError, match="opening_auction_fraction"):
            VolumeProfileConfig(opening_auction_fraction=-0.01)

    def test_auction_fractions_summing_to_one_rejected(self):
        with pytest.raises(ValueError, match="must sum to < 1"):
            VolumeProfileConfig(opening_auction_fraction=0.6, closing_auction_fraction=0.4)

    def test_zero_u_depth_rejected(self):
        with pytest.raises(ValueError, match="u_depth"):
            VolumeProfileConfig(u_depth=0.0)

    def test_negative_noise_cv_rejected(self):
        with pytest.raises(ValueError, match="noise_cv"):
            VolumeProfileConfig(noise_cv=-0.1)

    def test_negative_daily_volume_rejected(self, security, trading_date):
        with pytest.raises(ValueError, match="daily_volume"):
            make_volume_profile(security, trading_date, daily_volume=-1.0)

    def test_zero_bar_interval_rejected(self, security, trading_date):
        with pytest.raises(ValueError, match="bar_interval_seconds"):
            make_volume_profile(security, trading_date, daily_volume=1e6, bar_interval_seconds=0)
