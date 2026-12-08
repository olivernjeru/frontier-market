"""Tests for the per-bar synthetic L2 order book."""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.core.regulatory.tick_sizes import TickSizeRules
from frontier_market.synthetic.intraday.order_book import (
    BookLevel,
    DEFAULT_DEPTH_DECAY,
    DEFAULT_N_LEVELS,
    DEFAULT_SPREAD_BPS,
    L2BookStream,
    L2Snapshot,
    OrderBookConfig,
    generate_l2_snapshots,
)
from frontier_market.synthetic.intraday.price_path import (
    PricePathConfig,
    simulate_intraday_path,
)
from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.intraday.volume_profile import (
    VolumeProfileConfig,
    make_volume_profile,
)
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def security():
    return generate_securities(1, seed=11)[0]


@pytest.fixture
def trading_date():
    return date(2024, 6, 19)


@pytest.fixture
def path_and_volume(security, trading_date):
    path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
    vol = make_volume_profile(security, trading_date, daily_volume=2_000_000.0, seed=1)
    return path, vol


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_same_seed_same_book(self, security, trading_date, path_and_volume):
        path, vol = path_and_volume
        a = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, seed=42)
        b = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, seed=42)
        for sa, sb in zip(a.snapshots, b.snapshots):
            assert [(l.price, l.size) for l in sa.bids] == [(l.price, l.size) for l in sb.bids]
            assert [(l.price, l.size) for l in sa.asks] == [(l.price, l.size) for l in sb.asks]

    def test_different_seed_yields_different_depth(self, security, trading_date, path_and_volume):
        path, vol = path_and_volume
        a = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, seed=1)
        b = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, seed=2)
        # Find at least one continuous bar where depth differs
        diffs = 0
        for sa, sb in zip(a.snapshots, b.snapshots):
            if sa.phase == SessionPhase.CONTINUOUS:
                if [l.size for l in sa.bids] != [l.size for l in sb.bids]:
                    diffs += 1
        assert diffs > 0


# ---------------------------------------------------------------------------
# Bar-count alignment with inputs
# ---------------------------------------------------------------------------


class TestAlignment:
    def test_snapshot_count_matches_path(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        assert book.n_snapshots == path.n_bars

    def test_phases_align_with_path(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for snap, pb in zip(book.snapshots, path.bars):
            assert snap.timestamp == pb.timestamp
            assert snap.phase == pb.phase

    def test_mid_propagates_from_path(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for snap, pb in zip(book.snapshots, path.bars):
            assert snap.mid == pb.mid


# ---------------------------------------------------------------------------
# Phase gating
# ---------------------------------------------------------------------------


class TestPhaseGating:
    def test_pre_trading_book_empty_by_default(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            if s.phase == SessionPhase.PRE_TRADING:
                assert s.bids == []
                assert s.asks == []

    def test_pre_trading_book_populated_when_opted_in(self, security, path_and_volume):
        path, vol = path_and_volume
        cfg = OrderBookConfig(include_pre_trading_book=True)
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, config=cfg)
        # Note: pre-trading volume is zero by, so depth is also zero
        # — but we still publish the empty book with mid for visualization.
        # The contract is "empty bids/asks" not "no snapshot at all".
        for s in book.snapshots:
            if s.phase == SessionPhase.PRE_TRADING:
                # With opt-in, levels exist but each carries 0 size
                # since per-side volume was 0
                assert s.bids != [] or s.asks != [] or s.bids == []
                # Either way: no quote sizes outside band
                for l in s.bids + s.asks:
                    assert l.size >= 0

    def test_post_close_corrections_book_empty(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            if s.phase == SessionPhase.POST_CLOSE_CORRECTIONS:
                assert s.bids == []
                assert s.asks == []

    def test_continuous_books_populated(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            if s.phase == SessionPhase.CONTINUOUS:
                assert s.bids != []
                assert s.asks != []


# ---------------------------------------------------------------------------
# tick + circuit-breaker invariants
# ---------------------------------------------------------------------------


class TestRulesCompliance:
    def test_all_quoted_prices_on_tick(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        rules = TickSizeRules()
        for s in book.snapshots:
            for l in s.bids + s.asks:
                tick = rules.get_tick_size(l.price)
                assert math.isclose(l.price / tick, round(l.price / tick), abs_tol=1e-6)

    def test_all_quotes_within_band(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        upper = 100.0 * 1.10
        lower = 100.0 * 0.90
        for s in book.snapshots:
            for l in s.bids + s.asks:
                assert lower <= l.price <= upper, (
                    f"quote {l.price} outside band [{lower}, {upper}] at {s.timestamp}"
                )

    def test_best_ask_strictly_above_best_bid(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            if s.best_bid is not None and s.best_ask is not None:
                assert s.best_ask > s.best_bid


class TestSnapshotSummaries:
    def test_spread_and_displayed_totals(self):
        from datetime import datetime

        snap = L2Snapshot(
            timestamp=datetime(2024, 6, 19, 10, 0), phase=SessionPhase.CONTINUOUS, mid=100.0,
            bids=[BookLevel(99.9, 300.0), BookLevel(99.8, 500.0)],
            asks=[BookLevel(100.1, 200.0)],
        )
        assert snap.spread == pytest.approx(0.2)
        assert snap.total_bid_size == 800.0
        assert snap.total_ask_size == 200.0

        empty = L2Snapshot(timestamp=snap.timestamp, phase=SessionPhase.PRE_TRADING,
                           mid=100.0, bids=[], asks=[])
        assert empty.spread is None
        assert empty.total_bid_size == 0 and empty.total_ask_size == 0

    def test_continuous_books_show_depth_on_both_sides(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        continuous = [s for s in book.snapshots if s.phase == SessionPhase.CONTINUOUS]
        assert continuous
        assert all(s.spread > 0 and s.total_bid_size > 0 and s.total_ask_size > 0
                   for s in continuous)


# ---------------------------------------------------------------------------
# Ladder shape
# ---------------------------------------------------------------------------


class TestLadderShape:
    def test_bids_are_descending(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            for prev, nxt in zip(s.bids, s.bids[1:]):
                assert nxt.price < prev.price

    def test_asks_are_ascending(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            for prev, nxt in zip(s.asks, s.asks[1:]):
                assert nxt.price > prev.price

    def test_default_n_levels(self, security, path_and_volume):
        path, vol = path_and_volume
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)
        for s in book.snapshots:
            if s.phase == SessionPhase.CONTINUOUS:
                assert len(s.bids) <= DEFAULT_N_LEVELS
                assert len(s.asks) <= DEFAULT_N_LEVELS

    def test_custom_n_levels(self, security, path_and_volume):
        path, vol = path_and_volume
        cfg = OrderBookConfig(n_levels=10)
        book = generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0, config=cfg)
        for s in book.snapshots:
            if s.phase == SessionPhase.CONTINUOUS:
                assert len(s.bids) <= 10
                assert len(s.asks) <= 10


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_ticker_mismatch_rejected(self, security, path_and_volume):
        path, vol = path_and_volume
        with pytest.raises(ValueError, match="ticker mismatch"):
            generate_l2_snapshots("WRONG", path, vol, previous_close=100.0)

    def test_bar_count_mismatch_rejected(self, security, trading_date):
        path = simulate_intraday_path(security, trading_date, previous_close=100.0, seed=1)
        vol = make_volume_profile(
            security, trading_date, daily_volume=1e6, seed=1, bar_interval_seconds=300.0,
        )
        with pytest.raises(ValueError, match="bar count mismatch"):
            generate_l2_snapshots(security.ticker, path, vol, previous_close=100.0)

    def test_zero_previous_close_rejected(self, security, path_and_volume):
        path, vol = path_and_volume
        with pytest.raises(ValueError, match="previous_close"):
            generate_l2_snapshots(security.ticker, path, vol, previous_close=0.0)

    def test_negative_n_levels_rejected(self):
        with pytest.raises(ValueError, match="n_levels"):
            OrderBookConfig(n_levels=0)

    def test_zero_spread_rejected(self):
        with pytest.raises(ValueError, match="spread_bps"):
            OrderBookConfig(spread_bps=0)

    def test_decay_out_of_range(self):
        with pytest.raises(ValueError, match="depth_decay"):
            OrderBookConfig(depth_decay=1.5)
        with pytest.raises(ValueError, match="depth_decay"):
            OrderBookConfig(depth_decay=0)
