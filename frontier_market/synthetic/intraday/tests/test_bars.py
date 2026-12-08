"""Tests for the intraday bars + auction prints + aggregation."""

from __future__ import annotations

from datetime import date, time

import pytest

from frontier_market.synthetic.intraday.bars import (
    NORMAL_BOARD_LIMIT_PCT,
    VWAP_MIN_VOLUME,
    IntradayBar,
    IntradayBarStream,
    aggregate_bars,
    aggregate_to_daily,
    build_intraday_bars,
    closing_auction_print,
    opening_auction_print,
)
from frontier_market.synthetic.intraday.price_path import simulate_intraday_path
from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.intraday.volume_profile import make_volume_profile
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def security():
    return generate_securities(1, seed=11)[0]


@pytest.fixture
def trading_date():
    return date(2024, 6, 19)


@pytest.fixture
def streams(security, trading_date):
    path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
    vol = make_volume_profile(security, trading_date, daily_volume=2_000_000.0, seed=1)
    return path, vol


# ---------------------------------------------------------------------------
# Opening Auction Maximum Volume Algorithm + clamp
# ---------------------------------------------------------------------------


class TestOpeningAuctionPrint:
    def test_unclamped_when_no_prev_vwap(self):
        price, vol = opening_auction_print(
            raw_mid=105.0, auction_volume=10_000.0, previous_session_vwap=0.0,
        )
        assert price == 105.0
        assert vol == 10_000.0

    def test_clamped_to_upper_band(self):
        # raw 120, prev VWAP 100 → upper = 110, lower = 90
        price, _ = opening_auction_print(
            raw_mid=120.0, auction_volume=10_000.0, previous_session_vwap=100.0,
        )
        assert price == pytest.approx(110.0)

    def test_clamped_to_lower_band(self):
        price, _ = opening_auction_print(
            raw_mid=80.0, auction_volume=10_000.0, previous_session_vwap=100.0,
        )
        assert price == pytest.approx(90.0)

    def test_passes_through_inside_band(self):
        price, _ = opening_auction_print(
            raw_mid=105.0, auction_volume=10_000.0, previous_session_vwap=100.0,
        )
        assert price == 105.0

    def test_volume_passes_through(self):
        _, vol = opening_auction_print(
            raw_mid=105.0, auction_volume=12_345.0, previous_session_vwap=100.0,
        )
        assert vol == 12_345.0


# ---------------------------------------------------------------------------
# Closing auction band-clamp
# ---------------------------------------------------------------------------


class TestClosingAuctionPrint:
    def test_clamped_to_upper(self):
        price, _ = closing_auction_print(
            raw_mid=115.0, auction_volume=10_000.0, previous_close=100.0,
        )
        assert price == pytest.approx(110.0)

    def test_clamped_to_lower(self):
        price, _ = closing_auction_print(
            raw_mid=85.0, auction_volume=10_000.0, previous_close=100.0,
        )
        assert price == pytest.approx(90.0)

    def test_passes_through_inside_band(self):
        price, _ = closing_auction_print(
            raw_mid=104.0, auction_volume=10_000.0, previous_close=100.0,
        )
        assert price == 104.0

    def test_zero_prev_close_no_clamp(self):
        price, _ = closing_auction_print(
            raw_mid=200.0, auction_volume=10_000.0, previous_close=0.0,
        )
        assert price == 200.0


# ---------------------------------------------------------------------------
# build_intraday_bars
# ---------------------------------------------------------------------------


class TestBuildIntradayBars:
    def test_bar_count_matches_inputs(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        assert s.n_bars == path.n_bars

    def test_phases_align(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        for ib, pb in zip(s.bars, path.bars):
            assert ib.phase == pb.phase
            assert ib.timestamp == pb.timestamp

    def test_traded_continuous_bars_have_a_real_range(self, streams):
        """A bar that traded must have H > L.

        Replaces ``test_continuous_bars_o_eq_h_eq_l_eq_c``, which asserted the
        opposite and was pinning a defect: continuous bars were emitted with
        ``open = high = low = close = mid``, so **166,500 of 166,500** bars in
        a default intraday world had zero range and every intraday high equaled
        its low. Anything reading a range off this stream -- a Parkinson
        estimator, a stop, an intraday book -- saw a market that never moved
        within a bar.
        """
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        traded = [
            b for b in s.bars
            if b.phase == SessionPhase.CONTINUOUS and b.volume > 0
        ]
        assert traded, "fixture produced no traded continuous bars"
        assert all(b.high > b.low for b in traded), (
            "a traded continuous bar has zero range: no high/low bracket"
        )
        # The mid stays the open and the close; the bracket adds the range.
        assert all(b.low <= b.open <= b.high for b in traded)
        assert all(b.low <= b.close <= b.high for b in traded)

    def test_untraded_continuous_bars_stay_flat(self, streams):
        """No volume means a carry-forward quote, not a traded range."""
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        for b in s.bars:
            if b.phase == SessionPhase.CONTINUOUS and b.volume == 0:
                assert b.open == b.close == b.high == b.low

    def test_the_range_is_deterministic(self, streams):
        """Built from a hash of (ticker, timestamp), never from an RNG draw.

        The synthetic layer's whole contract is that a world is a pure function
        of its seed. Taking a draw from a shared stream here would make bar
        construction order-dependent and could desynchronize a replay.
        """
        path, vol = streams
        a = build_intraday_bars(path, vol, previous_close=100.0)
        b = build_intraday_bars(path, vol, previous_close=100.0)
        assert [(x.high, x.low) for x in a.bars] == [(y.high, y.low) for y in b.bars]

    def test_auction_bars_flagged(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        for b in s.bars:
            if b.phase in (SessionPhase.OPENING_AUCTION, SessionPhase.CLOSING_AUCTION):
                assert b.is_auction is True
            else:
                assert b.is_auction is False

    def test_pre_trading_zero_volume(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        for b in s.bars:
            if b.phase == SessionPhase.PRE_TRADING:
                assert b.volume == 0.0

    def test_post_close_zero_volume(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        for b in s.bars:
            if b.phase == SessionPhase.POST_CLOSE_CORRECTIONS:
                assert b.volume == 0.0

    def test_ticker_mismatch_rejected(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
        # Force ticker mismatch
        sec2 = generate_securities(2, seed=11)[1]
        vol = make_volume_profile(sec2, trading_date, daily_volume=1e6, seed=1)
        with pytest.raises(ValueError, match="ticker mismatch"):
            build_intraday_bars(path, vol, previous_close=100.0)


# ---------------------------------------------------------------------------
# Session VWAP
# ---------------------------------------------------------------------------


class TestSessionVWAP:
    def test_zero_volume_returns_zero_vwap(self):
        s = IntradayBarStream(
            ticker="MZIM",
            trading_date=date(2024, 6, 19),
            bar_interval_seconds=60.0,
            bars=[
                IntradayBar(
                    timestamp=__import__("datetime").datetime(2024, 6, 19, 10, 0),
                    phase=SessionPhase.CONTINUOUS,
                    open=100.0, high=100.0, low=100.0, close=100.0, volume=0.0,
                ),
            ],
        )
        assert s.session_vwap() == 0.0

    def test_below_min_volume_returns_zero(self):
        # VWAP only updates when cumulative volume ≥ 100 shares.
        s = IntradayBarStream(
            ticker="MZIM", trading_date=date(2024, 6, 19),
            bar_interval_seconds=60.0,
            bars=[
                IntradayBar(
                    timestamp=__import__("datetime").datetime(2024, 6, 19, 10, 0),
                    phase=SessionPhase.CONTINUOUS,
                    open=100.0, high=100.0, low=100.0, close=100.0, volume=50.0,
                ),
            ],
        )
        assert s.session_vwap() == 0.0

    def test_real_session_vwap(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        v = s.session_vwap()
        assert v > 0
        # Should be close to 100 for a realistic random walk
        assert 80 < v < 120


# ---------------------------------------------------------------------------
# Daily aggregation
# ---------------------------------------------------------------------------


class TestAggregateDaily:
    def test_open_is_opening_auction(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        opening = next(b for b in s.bars if b.phase == SessionPhase.OPENING_AUCTION)
        daily = aggregate_to_daily(s)
        assert daily.open == opening.open

    def test_close_is_closing_auction(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        closing = next(b for b in reversed(s.bars) if b.phase == SessionPhase.CLOSING_AUCTION)
        daily = aggregate_to_daily(s)
        assert daily.close == closing.close

    def test_high_is_max_of_traded_bars(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        traded = [b for b in s.bars if b.volume > 0]
        expected_high = max(b.high for b in traded)
        daily = aggregate_to_daily(s)
        assert daily.high == expected_high

    def test_low_is_min_of_traded_bars(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        traded = [b for b in s.bars if b.volume > 0]
        expected_low = min(b.low for b in traded)
        daily = aggregate_to_daily(s)
        assert daily.low == expected_low

    def test_volume_is_sum(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        expected_total = sum(b.volume for b in s.bars)
        daily = aggregate_to_daily(s)
        assert daily.volume == pytest.approx(expected_total)

    def test_high_low_envelope(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        daily = aggregate_to_daily(s)
        assert daily.low <= daily.open <= daily.high
        assert daily.low <= daily.close <= daily.high

    def test_empty_stream_rejected(self):
        s = IntradayBarStream(
            ticker="MZIM", trading_date=date(2024, 6, 19),
            bar_interval_seconds=60.0, bars=[],
        )
        with pytest.raises(ValueError, match="empty stream"):
            aggregate_to_daily(s)


# ---------------------------------------------------------------------------
# Re-aggregation to coarser intervals
# ---------------------------------------------------------------------------


class TestAggregateBars:
    def test_5min_count_matches(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        five_min = aggregate_bars(s, target_minutes=5)
        # CONTINUOUS source bars: 329 / 5 = ceil(65.8) = 66 groups
        n_cont_5m = sum(1 for b in five_min if b.phase == SessionPhase.CONTINUOUS)
        assert n_cont_5m == 66

    def test_5min_preserves_auctions(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        five_min = aggregate_bars(s, target_minutes=5)
        assert any(b.phase == SessionPhase.OPENING_AUCTION for b in five_min)
        assert any(b.phase == SessionPhase.CLOSING_AUCTION for b in five_min)

    def test_5min_volume_conservation(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        five_min = aggregate_bars(s, target_minutes=5)
        src_vol = sum(b.volume for b in s.bars)
        agg_vol = sum(b.volume for b in five_min)
        assert agg_vol == pytest.approx(src_vol)

    def test_5min_high_envelope(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        five_min = aggregate_bars(s, target_minutes=5)
        for b in five_min:
            assert b.low <= b.open <= b.high
            assert b.low <= b.close <= b.high

    def test_misaligned_target_rejected(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        # 1-min source can't be regrouped to 70 sec
        s.bar_interval_seconds = 60.0
        with pytest.raises(ValueError, match="target_minutes"):
            aggregate_bars(s, target_minutes=0)

    def test_target_finer_than_source_rejected(self, streams):
        path, vol = streams
        s = build_intraday_bars(path, vol, previous_close=100.0)
        # source 60s, target 1 min would be group_size = 1 (not finer)
        # Use a 5-min source instead
        s.bar_interval_seconds = 300.0
        with pytest.raises(ValueError, match="align"):
            aggregate_bars(s, target_minutes=2)
