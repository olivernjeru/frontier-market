"""Integration test: intraday-up path on SyntheticMarket.generate()."""

from __future__ import annotations

import pytest

from frontier_market.synthetic.world import SyntheticMarket


@pytest.fixture(scope="module")
def world_intraday():
    return SyntheticMarket.generate(
        seed=42,
        n_securities=25,
        n_days=5,
        intraday_bar_interval_seconds=60.0,
    )


@pytest.fixture(scope="module")
def world_daily():
    return SyntheticMarket.generate(
        seed=42, n_securities=25, n_days=5, daily_only=True,
    )


# ---------------------------------------------------------------------------
# Daily-only fast path is unchanged (default)
# ---------------------------------------------------------------------------


class TestDailyOnlyPathPreserved:
    def test_no_intraday_field_populated(self, world_daily):
        assert world_daily.intraday == {}
        assert world_daily.intraday_bar_interval_seconds is None

    def test_has_intraday_returns_false(self, world_daily):
        assert world_daily.has_intraday() is False

    def test_daily_prices_present(self, world_daily):
        assert len(world_daily.prices) == 25
        for bars in world_daily.prices.values():
            assert len(bars) == 5


# ---------------------------------------------------------------------------
# Intraday-up canonical path
# ---------------------------------------------------------------------------


class TestIntradayUpPath:
    def test_intraday_field_populated(self, world_intraday):
        assert len(world_intraday.intraday) == 25

    def test_has_intraday_returns_true(self, world_intraday):
        assert world_intraday.has_intraday() is True

    def test_bar_interval_recorded(self, world_intraday):
        assert world_intraday.intraday_bar_interval_seconds == 60.0

    def test_each_ticker_has_one_stream_per_day(self, world_intraday):
        for ticker, streams in world_intraday.intraday.items():
            assert len(streams) == 5  # n_days

    def test_each_intraday_stream_has_full_session_bars(self, world_intraday):
        # 1 pre + 1 open + 329 cont + 1 close + 1 post = 333 bars at 60s
        for streams in world_intraday.intraday.values():
            for s in streams:
                assert s.n_bars == 333

    def test_daily_prices_aggregate_from_intraday(self, world_intraday):
        # ``world.prices`` should hold the aggregated daily bars
        assert len(world_intraday.prices) == 25
        for ticker, bars in world_intraday.prices.items():
            assert len(bars) == 5
            for b in bars:
                # Daily envelope must hold
                assert b.low <= b.open <= b.high
                assert b.low <= b.close <= b.high
                assert b.volume >= 0


# ---------------------------------------------------------------------------
# Free-running: same seed produces *different* daily prices on the two paths
# ---------------------------------------------------------------------------


class TestFreeRunning:
    def test_intraday_and_daily_paths_diverge_for_same_seed(
        self, world_daily, world_intraday,
    ):
        """The two paths share calibration but are different stochastic
        models, so daily prices for the same seed should differ."""
        # Pick the first ticker present in both
        ticker = next(iter(world_daily.prices.keys()))
        if ticker not in world_intraday.prices:
            pytest.skip("ticker mismatch — should not happen with same seed")
        d = world_daily.prices[ticker]
        i = world_intraday.prices[ticker]
        # At least one daily close should differ
        differ = any(abs(db.close - ib.close) > 1e-6 for db, ib in zip(d, i))
        assert differ


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_negative_bar_interval_rejected(self):
        with pytest.raises(ValueError, match="intraday_bar_interval_seconds"):
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=2,
                intraday_bar_interval_seconds=-5.0,
            )

    def test_zero_bar_interval_rejected(self):
        with pytest.raises(ValueError, match="intraday_bar_interval_seconds"):
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=2,
                intraday_bar_interval_seconds=0,
            )
