"""
Tests for ``frontier_market.synthetic.prices``.

Properties verified:
    - Determinism: same seed -> identical OHLCV.
    - OHLCVBar invariants: low <= open, close <= high; volume >= 0.
    - Daily close moves clamped to ±10% of previous close.
    - n_days=0 yields empty per-ticker lists.
    - Output covers every requested security and has exactly ``n_days`` bars each.
    - Trading days advance monotonically and skip weekends.
    - Volumes scale with outstanding shares (turnover-ratio anchored).
    - Different seeds diverge.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.synthetic.prices import (
    NORMAL_BOARD_LIMIT,
    OHLCVBar,
    PriceSimulator,
    simulate_prices,
)
from frontier_market.synthetic.securities import (
    SyntheticSecuritiesFactory,
    generate_securities,
)


def _small_universe(n: int = 10, seed: int = 0):
    return generate_securities(n, seed=seed)


@pytest.mark.unit
class TestPriceSimulatorDeterminism:

    def test_same_seed_produces_identical_output(self):
        secs = _small_universe(10)
        a = PriceSimulator(seed=42).simulate(secs, n_days=20)
        b = PriceSimulator(seed=42).simulate(secs, n_days=20)
        for ticker in (s.ticker for s in secs):
            assert len(a[ticker]) == len(b[ticker])
            for bar_a, bar_b in zip(a[ticker], b[ticker]):
                assert bar_a.close == bar_b.close
                assert bar_a.high == bar_b.high
                assert bar_a.low == bar_b.low
                assert bar_a.open == bar_b.open
                assert bar_a.volume == bar_b.volume

    def test_different_seeds_diverge(self):
        secs = _small_universe(5)
        a = PriceSimulator(seed=1).simulate(secs, n_days=10)
        b = PriceSimulator(seed=2).simulate(secs, n_days=10)
        # At least one bar must differ across all tickers
        any_diff = False
        for ticker in (s.ticker for s in secs):
            for bar_a, bar_b in zip(a[ticker], b[ticker]):
                if bar_a.close != bar_b.close:
                    any_diff = True
                    break
            if any_diff:
                break
        assert any_diff

    def test_one_shot_helper_matches_class(self):
        secs = _small_universe(5)
        cls_out = PriceSimulator(seed=7).simulate(secs, n_days=10)
        helper_out = simulate_prices(secs, n_days=10, seed=7)
        for t in cls_out:
            assert len(cls_out[t]) == len(helper_out[t])
            for a, b in zip(cls_out[t], helper_out[t]):
                assert a.close == b.close


@pytest.mark.unit
class TestPriceSimulatorEdgeCases:

    def test_zero_days_returns_empty_lists(self):
        secs = _small_universe(3)
        out = PriceSimulator(seed=0).simulate(secs, n_days=0)
        for sec in secs:
            assert out[sec.ticker] == []

    def test_negative_days_raises(self):
        secs = _small_universe(3)
        with pytest.raises(ValueError, match="non-negative"):
            PriceSimulator(seed=0).simulate(secs, n_days=-1)

    def test_empty_universe_returns_empty_dict(self):
        out = PriceSimulator(seed=0).simulate([], n_days=10)
        assert out == {}


@pytest.mark.unit
class TestPriceSimulatorCount:

    @pytest.mark.parametrize("n_days", [1, 5, 21, 60])
    def test_bars_per_ticker_matches_n_days(self, n_days):
        secs = _small_universe(5)
        out = PriceSimulator(seed=0).simulate(secs, n_days=n_days)
        for sec in secs:
            assert len(out[sec.ticker]) == n_days

    def test_every_security_in_output(self):
        secs = _small_universe(8)
        out = PriceSimulator(seed=0).simulate(secs, n_days=5)
        assert set(out.keys()) == {s.ticker for s in secs}


@pytest.mark.unit
class TestOHLCVBarInvariants:
    """OHLCVBar.__post_init__ enforces bar invariants. Verify the simulator
    never violates them."""

    def test_low_is_lowest_high_is_highest(self):
        secs = _small_universe(15)
        out = PriceSimulator(seed=0).simulate(secs, n_days=30)
        for ticker, bars in out.items():
            for bar in bars:
                assert bar.low <= bar.open <= bar.high
                assert bar.low <= bar.close <= bar.high

    def test_no_negative_volume(self):
        secs = _small_universe(15)
        out = PriceSimulator(seed=0).simulate(secs, n_days=30)
        for bars in out.values():
            for bar in bars:
                assert bar.volume >= 0

    def test_invalid_bar_construction_rejected(self):
        with pytest.raises(ValueError, match="invalid bar"):
            OHLCVBar(
                ticker="X", date=date(2024, 1, 1),
                open=100.0, high=110.0, low=120.0,  # low > high
                close=105.0, volume=1000,
            )


@pytest.mark.unit
class TestNormalBoardLimitClamp:
    """closes must be within ±10% of previous close."""

    def test_no_close_exceeds_10pct_of_previous_close(self):
        secs = _small_universe(15)
        out = PriceSimulator(seed=0, market_vol=0.50, sector_vol=0.30).simulate(
            secs, n_days=60,
        )
        for ticker, bars in out.items():
            prev = next(s for s in secs if s.ticker == ticker).initial_price
            for bar in bars:
                ratio = bar.close / prev
                assert ratio <= 1.0 + NORMAL_BOARD_LIMIT + 1e-9, (
                    f"{ticker}@{bar.date}: close {bar.close} > +10% of prev {prev}"
                )
                assert ratio >= 1.0 - NORMAL_BOARD_LIMIT - 1e-9, (
                    f"{ticker}@{bar.date}: close {bar.close} < -10% of prev {prev}"
                )
                prev = bar.close

    def test_disabling_clamp_allows_larger_moves(self):
        """With clamp disabled and high vol, some moves should exceed ±10%."""
        secs = _small_universe(10)
        out = PriceSimulator(
            seed=0,
            market_vol=1.5,  # extreme vol
            enforce_normal_board_limit=False,
        ).simulate(secs, n_days=60)
        any_breach = False
        for ticker, bars in out.items():
            prev = next(s for s in secs if s.ticker == ticker).initial_price
            for bar in bars:
                if abs(bar.close / prev - 1.0) > NORMAL_BOARD_LIMIT + 1e-3:
                    any_breach = True
                    break
                prev = bar.close
            if any_breach:
                break
        assert any_breach, "Disabling the clamp should permit ±10% breaches at high vol"


@pytest.mark.unit
class TestTradingDayAdvancement:
    """Dates advance one trading day per bar; weekends skipped."""

    def test_dates_strictly_increasing(self):
        secs = _small_universe(2)
        out = PriceSimulator(seed=0).simulate(secs, n_days=30)
        for ticker, bars in out.items():
            for i in range(1, len(bars)):
                assert bars[i].date > bars[i - 1].date

    def test_weekends_skipped(self):
        secs = _small_universe(1)
        out = PriceSimulator(seed=0).simulate(secs, n_days=20)
        for bar in out[secs[0].ticker]:
            assert bar.date.weekday() < 5, f"{bar.date} is a weekend"

    def test_first_bar_at_or_after_start_date(self):
        secs = _small_universe(1)
        start = date(2024, 6, 3)  # Monday
        out = PriceSimulator(seed=0).simulate(secs, n_days=5, start_date=start)
        first = out[secs[0].ticker][0]
        assert first.date >= start


@pytest.mark.unit
class TestVolumeScaling:
    """Volume scales with outstanding shares (turnover-ratio anchored)."""

    def test_larger_outstanding_implies_larger_average_volume(self):
        # Take two securities — one large-cap, one small-cap.
        secs = generate_securities(50, seed=0)
        large = max(secs, key=lambda s: s.outstanding_shares)
        small = min(secs, key=lambda s: s.outstanding_shares)
        out = PriceSimulator(seed=0).simulate([large, small], n_days=60)

        avg_large = sum(b.volume for b in out[large.ticker]) / len(out[large.ticker])
        avg_small = sum(b.volume for b in out[small.ticker]) / len(out[small.ticker])
        # Per the turnover-ratio model, average volumes should differ in
        # the direction of outstanding sizes.
        assert avg_large > avg_small

    def test_zero_outstanding_yields_zero_volume(self):
        # Synthetic securities never have 0 outstanding by construction; here we
        # construct a degenerate case directly.
        from frontier_market.core.regulatory.listing_segment import ListingSegment
        from frontier_market.synthetic.securities import SyntheticSecurity

        zero = SyntheticSecurity(
            ticker="ZERO", name="Zero PLC", sector="Banking",
            isin="ZZ000000000X", outstanding_shares=0,
            listing_segment=ListingSegment.MAIN_UNRESTRICTED,
            initial_price=100.0,
        )
        # We skip the OHLCVBar invariant check by checking the simulator directly.
        out = PriceSimulator(seed=0).simulate([zero], n_days=5)
        for bar in out["ZERO"]:
            assert bar.volume == 0
