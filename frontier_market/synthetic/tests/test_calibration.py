"""
Tests for ``frontier_market.synthetic.calibration``.

Properties verified:
    - ``compute_moments`` produces sensible values on a known constant series.
    - Edge cases: empty / single-bar inputs return zero-moment records.
    - Default-configured ``PriceSimulator`` output passes the
      ``StylizedFactTargets`` validator on a 252-day horizon.
    - The validator's failure list is populated when targets are breached.
    - Aggregate summary keys are present and finite.
    - Tolerance behavior: tightening tolerance flips a passing report
      to failing.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.synthetic.calibration import (
    CalibrationReport,
    StylizedFactTargets,
    MeasuredMoments,
    compute_moments,
    measure_couplings,
    validate_couplings,
    validate_market_calibration,
)
from frontier_market.synthetic.macro import MacroEquityConfig
from frontier_market.synthetic.news import NewsConfig
from frontier_market.synthetic.prices import OHLCVBar, PriceSimulator
from frontier_market.synthetic.securities import generate_securities
from frontier_market.synthetic.world import SyntheticMarket


class TestCouplingValidation:
    def _coupled_world(self):
        cfg = MacroEquityConfig(discount_beta=-3.0, erp_appetite=0.3,
                                vol_appetite=1.0, rate_duration_scale=0.4,
                                fx_exposure_scale=4.0)
        return SyntheticMarket.generate(
            seed=3, n_securities=60, n_days=252 * 2, daily_only=True,
            simulate_macro=True, macro_couple=True, macro_equity_config=cfg,
            macro_mode="regime", simulate_fx=True, fx_currencies=["USD"],
            fx_equity_beta=0.1, news=True,
            news_config=NewsConfig(news_volume_beta=3.0))

    def test_coupled_world_signatures_aligned(self):
        w = self._coupled_world()
        d = measure_couplings(w)
        # Sector tilts act in the expected direction; news days more volatile.
        assert d.rate_duration_alignment is not None and d.rate_duration_alignment > 0
        assert d.fx_export_alignment is not None and d.fx_export_alignment > 0
        assert d.news_day_vol_ratio is not None and d.news_day_vol_ratio > 1.0
        assert validate_couplings(w) == []

    def test_decoupled_world_has_no_false_failures(self):
        w = SyntheticMarket.generate(seed=3, n_securities=60, n_days=252,
                                     daily_only=True)
        assert validate_couplings(w) == []


def _make_constant_series(ticker: str, n: int, price: float = 100.0):
    return [
        OHLCVBar(
            ticker=ticker, date=date(2024, 1, 2),
            open=price, high=price, low=price, close=price, volume=1000,
        )
        for _ in range(n)
    ]


@pytest.mark.unit
class TestComputeMoments:

    def test_constant_series_zero_vol_zero_drift(self):
        bars = _make_constant_series("X", 60)
        m = compute_moments(bars)
        assert m.ticker == "X"
        assert m.annual_vol == pytest.approx(0.0)
        assert m.annual_drift == pytest.approx(0.0)

    def test_empty_input_yields_zero_record(self):
        m = compute_moments([])
        assert m.n_obs == 0
        assert m.annual_vol == 0.0
        assert m.annual_drift == 0.0

    def test_single_bar_yields_zero_record(self):
        m = compute_moments(_make_constant_series("X", 1))
        # Only 1 bar -> 0 returns -> zero record.
        assert m.n_obs == 0

    def test_simulated_series_has_finite_moments(self):
        secs = generate_securities(5, seed=0)
        prices = PriceSimulator(seed=0).simulate(secs, n_days=252)
        for ticker, bars in prices.items():
            m = compute_moments(bars)
            assert math.isfinite(m.annual_vol)
            assert math.isfinite(m.annual_drift)
            assert math.isfinite(m.skew)
            assert math.isfinite(m.excess_kurtosis)
            assert m.n_obs == 251  # n bars - 1 returns

    def test_simulated_series_vol_in_realistic_range(self):
        """A 252-day simulated path should produce per-asset vol roughly
        between 5% and 80% (very wide; just sanity)."""
        secs = generate_securities(20, seed=0)
        prices = PriceSimulator(seed=0).simulate(secs, n_days=252)
        for ticker, bars in prices.items():
            m = compute_moments(bars)
            assert 0.02 < m.annual_vol < 1.5, (
                f"{ticker} annual_vol={m.annual_vol:.3f} outside sanity range"
            )


@pytest.mark.unit
class TestEmpiricalTargets:

    def test_default_target_construction(self):
        t = StylizedFactTargets()
        assert 0.0 < t.annual_vol_mean < 1.0
        assert 0.0 < t.annual_vol_std < t.annual_vol_mean
        assert 0.0 < t.daily_excess_kurtosis_tolerance

    def test_targets_immutable(self):
        t = StylizedFactTargets()
        with pytest.raises(Exception):  # frozen dataclass
            t.annual_vol_mean = 0.5  # type: ignore[misc]


@pytest.mark.unit
class TestValidateMarketCalibration:

    # 252 bars cannot discriminate clustering -- 2 s.e. on a lag-1
    # autocorrelation is 0.126 there, which spans the whole 0.10 target, so a
    # verdict at 252 bars asserts on noise. The verdict tests below run at 800
    # bars, above the 400-observation decidability floor. See the clustering
    # block in ``validate_market_calibration``.
    _DECIDABLE_DAYS = 800

    def test_default_world_is_uncalibrated_gaussian_baseline(self):
        """The default (Gaussian) tape must not pass as 'FME-like': it has ~0
        volatility clustering, so the discriminating squared-return-ACF target
        flags it uncalibrated. This is the calibration-integrity guarantee — a
        conditionally-Gaussian world cannot pass as realistic."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=self._DECIDABLE_DAYS,
            build_indices=True, daily_only=True,)
        report = validate_market_calibration(world)
        assert report.is_decidable, "the sample must be able to answer at all"
        assert not report.is_calibrated
        assert any("squared_return_acf_lag1" in f for f in report.failures), (
            f"expected a clustering failure, got {report.failures}"
        )

    def test_clustered_world_passes_calibration(self):
        """Turning on the opt-in GARCH volatility-clustering knob makes the tape
        meet the discriminating clustering target -> is_calibrated True."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=self._DECIDABLE_DAYS,
            build_indices=True, daily_only=True, vol_clustering=True)
        report = validate_market_calibration(world)
        assert report.is_calibrated, (
            f"Clustered world failed calibration: {report.failures}"
        )
        assert report.summary["squared_return_acf_lag1_mean"] > 0.03

    def test_a_short_world_is_undecidable_not_calibrated(self):
        """Three states, and the middle one must not collapse into either.

        A 252-bar world cannot tell clustering from its absence. It must not
        report as calibrated (that would let a Gaussian tape pass as realistic,
        which widening the band by the sampling error would do) and it must
        not be condemned by the hard gate either, since nothing was
        demonstrated. ``is_calibrated`` False, ``is_decidable`` False, and
        ``require_market_calibration`` does not raise.
        """
        from frontier_market.synthetic.calibration import (
            require_market_calibration,
        )

        for clustering in (False, True):
            world = SyntheticMarket.generate(
                seed=0, n_securities=30, n_days=252, build_indices=True,
                daily_only=True, vol_clustering=clustering,
                require_calibration=False,
            )
            report = validate_market_calibration(world)
            assert not report.is_decidable
            assert not report.is_calibrated
            assert any("UNDECIDABLE" in f for f in report.failures)
            # Undecidable must never raise: no evidence is not bad evidence.
            require_market_calibration(world)

    def test_report_summary_populated(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=252, daily_only=True)
        report = validate_market_calibration(world)
        for key in (
            "n_tickers", "vol_mean", "vol_std", "drift_mean",
            "skew_mean", "excess_kurtosis_mean",
            "return_acf_lag1_mean", "squared_return_acf_lag1_mean",
        ):
            assert key in report.summary
            assert math.isfinite(report.summary[key])

    def test_short_history_returns_no_observations(self):
        """Below min_observations, no measurements collected."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=10, build_indices=True,
            daily_only=True,)
        report = validate_market_calibration(world, min_observations=60)
        assert report.is_calibrated is False
        assert "No tickers had >= 60 bars" in report.failures[0]

    def test_extreme_vol_breaches_targets(self):
        """Crank market_vol way up -> calibration fails on vol_mean."""
        secs = generate_securities(30, seed=0)
        prices = PriceSimulator(
            seed=0, market_vol=2.0, sector_vol=1.0,
            enforce_normal_board_limit=False,
        ).simulate(secs, n_days=252)
        report = validate_market_calibration(prices, StylizedFactTargets())
        assert report.is_calibrated is False
        assert any("vol_mean" in f for f in report.failures)

    def test_report_bool_aliases_is_calibrated(self):
        """``CalibrationReport.__bool__`` returns ``is_calibrated``."""
        good = CalibrationReport(is_calibrated=True)
        bad = CalibrationReport(is_calibrated=False)
        assert bool(good) is True
        assert bool(bad) is False

    def test_accepts_dict_input(self):
        secs = generate_securities(20, seed=0)
        prices = PriceSimulator(seed=0).simulate(secs, n_days=252)
        report = validate_market_calibration(prices)
        assert isinstance(report, CalibrationReport)

    def test_tolerance_tightening_flips_pass_to_fail(self):
        """Tightening tolerance to zero must produce failures."""
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=252, daily_only=True)
        # Construct a target with zero tolerance everywhere — virtually
        # any sample deviation will breach.
        zero_tol = StylizedFactTargets(
            annual_vol_std=0.001,
            annual_drift_tolerance=0.001,
            daily_return_skew_tolerance=0.001,
            daily_excess_kurtosis_tolerance=0.001,
            return_acf_lag1_tolerance=0.001,
            # The clustering target is explicit bounds rather than
            # center-and-tolerance, so here the band is collapsed instead:
            # the same intent, an unsatisfiable check.
            squared_return_acf_lag1_min=0.999,
            squared_return_acf_lag1_max=1.0,
        )
        report = validate_market_calibration(world, zero_tol)
        assert report.is_calibrated is False
        assert len(report.failures) >= 1


class TestListedLifeOnly:
    """Returns outside a security's listed life are not measured."""

    @staticmethod
    def _bars(closes):
        from datetime import timedelta

        start = date(2024, 1, 1)
        return [OHLCVBar(ticker="AAAA", date=start + timedelta(days=i), open=c, high=c,
                         low=c, close=c, volume=1000) for i, c in enumerate(closes)]

    def test_a_jump_outside_the_listed_life_is_ignored(self):
        closes = [1.0, 1.0, 1.0, 10.0] + [10.0 * (1.01 if i % 2 else 0.99) for i in range(20)]
        active = [False, False, False] + [True] * 21
        whole = compute_moments(self._bars(closes))
        listed = compute_moments(self._bars(closes), active=active)
        assert whole.excess_kurtosis > 5          # the listing jump dominates
        assert listed.n_obs == 20 and abs(listed.excess_kurtosis) < 3

    def test_without_a_mask_every_return_is_measured(self):
        closes = [10.0 * (1.01 if i % 2 else 0.99) for i in range(30)]
        assert compute_moments(self._bars(closes)).n_obs == 29


class TestHowTheGateDecides:
    """Each check blocks on its own evidence, and the kurtosis target follows the path."""

    @staticmethod
    def _prices(shocks=()):
        import numpy as np
        from datetime import timedelta

        out = {}
        for k in range(6):
            rng = np.random.default_rng(k)
            r = rng.normal(0.0002, 0.30 / math.sqrt(252), 120)     # 120 bars: < 400
            for i, s in shocks:
                r[i] = s
            closes = 10.0 * np.exp(np.cumsum(np.concatenate([[0.0], r])))
            out[f"T{k}"] = [OHLCVBar(ticker=f"T{k}", date=date(2024, 1, 1) + timedelta(days=i),
                                     open=c, high=c, low=c, close=c, volume=1000)
                            for i, c in enumerate(closes)]
        return out

    _FAT = ((30, 0.12), (70, -0.11), (100, 0.10))

    class _IntradayWorld:
        def __init__(self, prices):
            self.prices = prices

        def has_intraday(self):
            return True

    def test_an_undecidable_check_does_not_block(self):
        from frontier_market.synthetic.calibration import require_market_calibration

        report = validate_market_calibration(self._prices())
        assert report.undecidable and not report.blocking_failures
        require_market_calibration(self._prices())          # does not raise

    def test_a_decided_failure_blocks_on_a_short_sample(self):
        from frontier_market.synthetic.calibration import (
            CalibrationError,
            require_market_calibration,
        )

        report = validate_market_calibration(self._prices(self._FAT))
        assert any("excess_kurtosis" in f for f in report.blocking_failures)
        with pytest.raises(CalibrationError):
            require_market_calibration(self._prices(self._FAT))

    def test_an_intraday_world_takes_the_wide_artifact_band(self):
        fat = validate_market_calibration(self._IntradayWorld(self._prices(self._FAT)))
        assert not any("excess_kurtosis" in f for f in fat.failures)       # 7.7 is inside [0, 50]
        thin = validate_market_calibration(self._IntradayWorld(self._prices()))
        assert any("intraday-up range" in f for f in thin.failures)        # about 0 is below it
