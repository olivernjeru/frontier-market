"""
Tests for ``frontier_market.synthetic.stylized_facts``.

Verifies the estimators on constructed inputs and the battery verdicts on
generated worlds, including the integrity guarantee (a conditionally-Gaussian
daily world fails the discriminating volatility-clustering fact) and that
intraday facts (fat tails, clustering, aggregational Gaussianity, U-shape)
pass on an intraday-up world with realistic values.
"""

from __future__ import annotations

import numpy as np
import pytest

from frontier_market.synthetic.stylized_facts import (
    StylizedFactReport,
    StylizedFactThresholds,
    acf,
    _block_aggregate,
    _pooled_excess_kurtosis,
    validate_stylized_facts,
)
from frontier_market.synthetic.world import SyntheticMarket


# --- shared worlds (module-scoped for speed) ---------------------------------


@pytest.fixture(scope="module")
def daily_clustered_world():
    return SyntheticMarket.generate(seed=7, n_securities=10, n_days=160,
                                    build_indices=False, daily_only=True,
                                    vol_clustering=True)


@pytest.fixture(scope="module")
def daily_gaussian_world():
    return SyntheticMarket.generate(seed=7, n_securities=10, n_days=160,
                                    build_indices=False, daily_only=True)


@pytest.fixture(scope="module")
def intraday_world():
    return SyntheticMarket.generate(seed=7, n_securities=6, n_days=20,
                                    build_indices=False,
                                    intraday_bar_interval_seconds=60.0,
                                    vol_clustering=True)


@pytest.fixture(scope="session")
def report_worlds_seed0():
    """The validation report's seed-0 worlds, ``(daily, intraday)``, shared."""
    from .shared_worlds import report_worlds

    return report_worlds(0)


# --- estimators --------------------------------------------------------------


class TestEstimators:
    def test_acf_ar1_recovers_phi(self):
        rng = np.random.default_rng(0)
        phi = 0.6
        n = 5000
        x = np.zeros(n)
        for i in range(1, n):
            x[i] = phi * x[i - 1] + rng.standard_normal()
        a = acf(x, 3)
        assert a[0] == pytest.approx(phi, abs=0.05)
        assert a[1] == pytest.approx(phi ** 2, abs=0.05)

    def test_acf_white_noise_near_zero(self):
        rng = np.random.default_rng(1)
        a = acf(rng.standard_normal(5000), 5)
        assert max(abs(v) for v in a) < 0.1

    def test_acf_short_input_is_safe(self):
        assert acf(np.array([1.0]), 4) == [0.0, 0.0, 0.0, 0.0]

    def test_block_aggregate_sums_and_identity(self):
        r = np.arange(10, dtype=float)
        agg = _block_aggregate(r, 5)
        assert list(agg) == [0 + 1 + 2 + 3 + 4, 5 + 6 + 7 + 8 + 9]
        assert list(_block_aggregate(r, 1)) == list(r)

    def test_pooled_excess_kurtosis_heavy_vs_gaussian(self):
        rng = np.random.default_rng(2)
        gauss = [rng.standard_normal(4000)]
        heavy = [rng.standard_t(3, size=4000)]  # t(3) is heavy-tailed
        assert _pooled_excess_kurtosis(gauss, 1) == pytest.approx(0.0, abs=0.6)
        assert _pooled_excess_kurtosis(heavy, 1) > 1.5


# --- daily battery -----------------------------------------------------------


class TestDailyBattery:
    def _fact(self, report, name):
        return next(f for f in report.facts if f.name == name)

    def test_clustered_world_passes_clustering(self, daily_clustered_world):
        rep = validate_stylized_facts(daily_clustered_world)
        assert self._fact(rep, "volatility_clustering").passed
        assert self._fact(rep, "absence_of_linear_autocorrelation").passed

    def test_gaussian_world_fails_clustering(self, daily_gaussian_world):
        """Integrity guarantee: a conditionally-Gaussian daily world must not
        pass the discriminating volatility-clustering fact."""
        rep = validate_stylized_facts(daily_gaussian_world)
        assert not self._fact(rep, "volatility_clustering").passed

    def test_accepts_bare_prices_dict(self, daily_clustered_world):
        rep = validate_stylized_facts(daily_clustered_world.prices)
        assert any(f.frequency == "daily" for f in rep.facts)

    def test_short_history_skips_daily(self):
        w = SyntheticMarket.generate(seed=0, n_securities=8, n_days=10,
                                     build_indices=False, daily_only=True)
        rep = validate_stylized_facts(w)
        assert any("daily" in s for s in rep.skipped)


# --- intraday battery --------------------------------------------------------


class TestIntradayBattery:
    def _fact(self, report, name):
        return next(f for f in report.facts if f.name == name)

    @pytest.mark.xfail(
        strict=True,
        reason="aggregational_gaussianity fails on this 20-day fixture "
               "(measured -4.223; +4.020 with vol_clustering=False). With the "
               "daily regime propagated, each day's volatility is a GARCH-scaled "
               "draw, so pooled intraday returns are a scale mixture, which "
               "keeps kurtosis up under aggregation and works against this "
               "fact. A 20-day world has too few days for the block-20 "
               "comparison to average that out. It passes on seven of seeds "
               "0-7 at 30 securities x 160 days with 60 s bars (seed 4 fails "
               "both arms on tick discreteness). The tension is "
               "recorded in synthetic/README.md: a study that needs clustering "
               "and aggregational Gaussianity together has to state it.",
    )
    def test_all_intraday_facts_pass(self, intraday_world):
        rep = validate_stylized_facts(intraday_world)
        for name in ("intraday_fat_tails", "intraday_volatility_clustering",
                     "aggregational_gaussianity", "intraday_volume_ushape"):
            assert self._fact(rep, name).passed, f"{name} failed: {self._fact(rep, name)}"

    def test_fat_tails_value_is_realistic(self, intraday_world):
        """Block-aggregated excess kurtosis is a realistic heavy tail (single
        digits), not the tick-discreteness-inflated raw value."""
        rep = validate_stylized_facts(intraday_world)
        exk = rep.summary["intraday_excess_kurtosis_block"]
        assert 1.0 < exk < 30.0
        # raw (zero-inflated) kurtosis is reported and is much larger
        assert rep.summary["intraday_excess_kurtosis_raw"] > exk

    def test_zero_return_fraction_reported(self, intraday_world):
        rep = validate_stylized_facts(intraday_world)
        assert 0.5 < rep.summary["intraday_zero_return_fraction"] < 1.0


# --- daily clustering propagation to the intraday-up path --------------------


@pytest.fixture(scope="module")
def intraday_up_clustered_world():
    """Intraday-up world with the daily GARCH regime propagated. Small for
    speed (8 securities x 120 days, 300s bars); the class docstring below says
    what that costs in power. Deterministic."""
    return SyntheticMarket.generate(seed=2, n_securities=8, n_days=120,
                                    build_indices=False,
                                    intraday_bar_interval_seconds=300.0,
                                    vol_clustering=True)


@pytest.fixture(scope="module")
def intraday_up_baseline_world():
    """Same config with vol_clustering OFF — the propagation control arm."""
    return SyntheticMarket.generate(seed=2, n_securities=8, n_days=120,
                                    build_indices=False,
                                    intraday_bar_interval_seconds=300.0)


class TestDailyClusteringPropagation:
    """The daily GARCH(1,1) regime propagating to the intraday-up aggregate.

    The mechanism: ``PriceSimulator.last_vol_regime_path`` is threaded into
    ``_generate_intraday``'s per-day ``vol_mult``. ``prices.py`` applies the
    regime to the daily baseline as well, so the daily-only path clusters with
    or without propagation, and only an intraday-up test can show it works.
    Without it, ``vol_clustering=True`` and ``False`` would give a bit-identical
    daily tape on the intraday-up path.

    The fixtures are 8 securities x 120 days at 300s bars, chosen for speed, and
    they are underpowered: a per-ticker lag-1 ACF from ~120 observations has a
    standard error of about 1/sqrt(120) = 0.091, so an 8-ticker mean carries
    roughly 0.032. Against an effect of ~0.03 that is a coin toss, so a change
    that redraws the paths can move either test across its floor.
    ``TestW4PropagationAtPower`` tests the property at a config with the power to
    see it. The aggregation test is strict xfail, so the suite reports if it
    starts passing.
    """

    def _fact(self, report, name):
        return next(f for f in report.facts if f.name == name)

    def test_clustered_intraday_up_passes_daily_clustering(
            self, intraday_up_clustered_world):
        """Measured 0.052 against the floor of 0.021 (the control arm -0.015).
        Underpowered all the same (see the class docstring): if it fails after a
        change that redraws the paths, check ``TestW4PropagationAtPower`` first."""
        rep = validate_stylized_facts(intraday_up_clustered_world)
        vc = self._fact(rep, "volatility_clustering")
        assert vc.passed, f"propagation regressed: {vc}"
        # Pure per-day amplitude scaling must not introduce linear
        # autocorrelation into the aggregate returns.
        assert self._fact(rep, "absence_of_linear_autocorrelation").passed

    def test_baseline_intraday_up_fails_daily_clustering(
            self, intraday_up_baseline_world):
        rep = validate_stylized_facts(intraday_up_baseline_world)
        vc = self._fact(rep, "volatility_clustering")
        assert not vc.passed, (
            "control arm unexpectedly clusters — discriminability lost: "
            f"{vc}"
        )

    @pytest.mark.xfail(
        strict=True,
        reason="aggregational_gaussianity fails on this fixture (measured "
               "-0.018), while the same fixture without clustering passes it "
               "(0.263): 8 tickers x 120 days at 300s bars is too small to "
               "judge it. It passes on seven of seeds 0-7 at 30 securities x "
               "160 days with 60 s bars, with and without clustering (seed 4 "
               "fails both on tick discreteness).",
    )
    def test_intraday_facts_survive_regime_scaling(
            self, intraday_up_clustered_world):
        """The per-day regime multiplier must not break the intraday facts."""
        rep = validate_stylized_facts(intraday_up_clustered_world)
        for name in ("intraday_fat_tails", "intraday_volatility_clustering",
                     "aggregational_gaussianity", "intraday_volume_ushape"):
            assert self._fact(rep, name).passed, f"{name}: {self._fact(rep, name)}"


# --- report semantics --------------------------------------------------------


class TestReportSemantics:
    def test_is_valid_and_bool(self):
        good = StylizedFactReport(facts=[
            _mk_fact(True), _mk_fact(True)])
        bad = StylizedFactReport(facts=[_mk_fact(True), _mk_fact(False)])
        empty = StylizedFactReport()
        assert good.is_valid and bool(good) is True
        assert not bad.is_valid and bool(bad) is False
        assert not empty.is_valid  # no facts -> not valid
        assert len(bad.failures()) == 1


def _mk_fact(passed: bool):
    from frontier_market.synthetic.stylized_facts import StylizedFact
    return StylizedFact("x", "daily", 0.0, "cond", passed, "cite")


# ---------------------------------------------------------------------------
# The gate half: require_stylized_facts
# ---------------------------------------------------------------------------


class TestTheBatteryGate:
    """``require_stylized_facts`` and its wiring into ``SyntheticMarket.generate``.

    The battery is only a first-class artifact if a caller can demand it, not
    merely ask. These tests pin the three properties that make the gate usable.
    """

    def test_a_passing_world_returns_its_report(self):
        """A world that passes by a wide margin: its absolute-return ACF(1) is
        0.051 against the 0.021 floor. Smaller daily-only worlds pass or fail
        clustering by the draw (8 names x 180 days: 6 of seeds 0-7 pass)."""
        from frontier_market.synthetic.stylized_facts import (
            require_stylized_facts,
        )

        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=252, build_indices=False,
            daily_only=True, vol_clustering=True, require_calibration=False)
        report = require_stylized_facts(world)
        assert report.is_valid
        assert report.facts

    def test_a_failing_world_raises_and_carries_the_report(self):
        """The error must name what failed, not merely that something did."""
        import pytest

        from frontier_market.synthetic.stylized_facts import (
            StylizedFactError,
            StylizedFactThresholds,
            require_stylized_facts,
        )

        world = SyntheticMarket.generate(
            seed=0, n_securities=8, n_days=180, build_indices=False,
            daily_only=True, vol_clustering=True, require_calibration=False)
        # An unreachable clustering threshold: guaranteed failure, no tuning.
        impossible = StylizedFactThresholds(abs_return_acf1_min=10.0)
        with pytest.raises(StylizedFactError) as excinfo:
            require_stylized_facts(world, impossible, context="unit test")
        assert "volatility_clustering" in str(excinfo.value)
        assert excinfo.value.report.failures()

    def test_no_measurable_facts_is_not_a_failure(self):
        """"No evidence" and "bad evidence" are different.

        A world too short to measure anything must not be condemned for it --
        the same rule the calibration gate follows
        (``CalibrationReport.blocking_failures``).
        Otherwise every short unit-test world fails for the wrong reason.
        """
        from frontier_market.synthetic.stylized_facts import (
            require_stylized_facts,
        )

        world = SyntheticMarket.generate(
            seed=0, n_securities=4, n_days=10, build_indices=False,
            daily_only=True, require_calibration=False)
        report = require_stylized_facts(world)   # must not raise
        assert not report.facts
        assert report.skipped

    def test_the_generate_flag_is_opt_in_and_default_off(self):
        """Default runs must be untouched by the battery's existence."""
        import inspect

        sig = inspect.signature(SyntheticMarket.generate)
        assert sig.parameters["require_stylized_facts"].default is False

    def test_the_generate_flag_actually_gates(self):
        import pytest

        from frontier_market.synthetic.stylized_facts import (
            StylizedFactError,
        )

        # A daily-only world with clustering OFF fails the discriminating daily
        # fact by construction -- the documented signature of a Gaussian tape.
        with pytest.raises(StylizedFactError):
            SyntheticMarket.generate(
                seed=0, n_securities=8, n_days=180, build_indices=False,
                daily_only=True, vol_clustering=False,
                require_calibration=False, require_stylized_facts=True)


# ---------------------------------------------------------------------------
# Clustering propagation, tested where it can be measured
# ---------------------------------------------------------------------------


class TestW4PropagationAtPower:
    """A positive test for clustering propagation, at a config with the power to see it.

    Without propagation the daily-only path still clusters, while
    ``vol_clustering`` has no effect on the intraday-up path: ``True`` and
    ``False`` give a bit-identical daily tape there.

    The two fixtures above cannot catch that: at 8 tickers x 120 days the
    estimator's standard error is comparable to the effect, so they fail whether
    or not the mechanism works, and they are xfail. A test that cannot
    distinguish "broken" from "underpowered" is not a regression test.

    This one uses the canonical config (30 securities, 160 days, 60s bars),
    where Cohen's d between the arms is 4.86 over seeds 0-7. It costs one
    intraday world per arm, hence ``slow``. The clustered arm is the validation
    report's seed-0 intraday world, which the documentation's figure test reads
    too, so it is built once per test process (``shared_worlds.py``).

    It asserts both halves of the property, because either alone is passable by
    a broken implementation: the clustered world must show clustering, and the
    control must not. A mechanism that returned a constant would pass the first.
    """

    @pytest.mark.slow
    def test_propagation_holds_and_discriminates_at_the_canonical_config(
            self, report_worlds_seed0):
        def clustering(world):
            report = validate_stylized_facts(world)
            return next(f for f in report.facts if f.name == "volatility_clustering")

        clustered = clustering(report_worlds_seed0[1])
        control = clustering(SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=160, build_indices=False,
            intraday_bar_interval_seconds=60.0,
            vol_clustering=False, require_calibration=False))

        assert clustered.passed, (
            "clustering propagation is not reaching the intraday-up daily "
            f"aggregate: {clustered}."
        )
        assert not control.passed, (
            "the vol_clustering=False control also shows clustering: "
            f"{control}. The fact no longer discriminates, which invalidates "
            "the validation rather than the world."
        )
        assert clustered.measured > control.measured, (
            f"clustered {clustered.measured:+.4f} is not above control "
            f"{control.measured:+.4f}"
        )


# ---------------------------------------------------------------------------
# The battery's curves, for plotting
# ---------------------------------------------------------------------------


class TestTheBatteryCurves:
    """The public curves measure what the battery measures, so a figure drawn
    from them shows what the battery tests."""

    def test_the_daily_curves_are_the_batterys(self, daily_clustered_world):
        from frontier_market.synthetic.stylized_facts import daily_acf_curves

        world = daily_clustered_world
        assert world.corporate_actions, (
            "the world needs a corporate action, or the test cannot tell the "
            "battery's returns (ex-date effects removed) from raw ones")
        th = StylizedFactThresholds()
        report = validate_stylized_facts(world, th)
        measured = {f.name: f.measured for f in report.facts}
        returns_acf, squared_acf = daily_acf_curves(world, th.acf_max_lag)
        assert float(np.mean(np.abs(returns_acf))) == pytest.approx(
            measured["absence_of_linear_autocorrelation"], abs=1e-12)
        assert squared_acf[0] == pytest.approx(
            report.summary["daily_squared_return_acf1"], abs=1e-12)

    def test_the_daily_kurtosis_pools_the_batterys_returns(self, daily_clustered_world):
        from frontier_market.synthetic.calibration import _sample_excess_kurtosis
        from frontier_market.synthetic.stylized_facts import (
            _world_daily_returns,
            daily_excess_kurtosis,
        )

        pooled = np.concatenate(_world_daily_returns(daily_clustered_world, 60))
        assert daily_excess_kurtosis(daily_clustered_world) == pytest.approx(
            _sample_excess_kurtosis(pooled), abs=1e-12)
        short = {"X": daily_clustered_world.prices[next(iter(daily_clustered_world.prices))][:30]}
        assert daily_excess_kurtosis(short) is None

    def test_the_kurtosis_curve_holds_the_batterys_values(self, intraday_world):
        from frontier_market.synthetic.stylized_facts import kurtosis_by_block

        th = StylizedFactThresholds()
        summary = validate_stylized_facts(intraday_world, th).summary
        block, big = th.fat_tails_block, th.fat_tails_block * 4
        curve = kurtosis_by_block(intraday_world, (1, block, big), th)
        assert curve[1] == pytest.approx(summary["intraday_excess_kurtosis_raw"], abs=1e-12)
        assert curve[block] == pytest.approx(
            summary["intraday_excess_kurtosis_block"], abs=1e-12)
        assert curve[block] - curve[big] == pytest.approx(
            summary["aggregational_gaussianity_drop"], abs=1e-12)

    def test_a_daily_world_has_no_kurtosis_curve(self, daily_clustered_world):
        from frontier_market.synthetic.stylized_facts import kurtosis_by_block

        assert kurtosis_by_block(daily_clustered_world) == {}

    def test_the_volume_profile_averages_continuous_bars_by_slice(self):
        """Twenty continuous bars of volume 1..20 in ten slices give the mean of
        each consecutive pair; auction and zero-volume bars do not count, and a
        day with fewer bars than slices is skipped."""
        from types import SimpleNamespace

        from frontier_market.synthetic.stylized_facts import (
            intraday_volume_profile,
        )

        def bar(phase, volume):
            return SimpleNamespace(phase=SimpleNamespace(name=phase), volume=volume)

        day = SimpleNamespace(bars=[bar("OPENING_AUCTION", 1_000)]
                              + [bar("CONTINUOUS", v) for v in range(1, 21)]
                              + [bar("CONTINUOUS", 0)])
        short_day = SimpleNamespace(bars=[bar("CONTINUOUS", 500)] * 9)
        world = SimpleNamespace(intraday={"X": [day, short_day]})
        assert intraday_volume_profile(world, 10) == [1.5 + 2 * i for i in range(10)]
        assert intraday_volume_profile(SimpleNamespace(), 4) == [0.0] * 4


class TestUntradedDays:
    """A name that has not listed, has delisted or sits out an era's no-trade
    day carries its last close flat; the battery counts only returns between
    two traded days, as the calibration gate does."""

    def test_the_daily_facts_skip_the_days_a_name_did_not_trade(self):
        from datetime import date

        from frontier_market.synthetic.calibration import (
            _corporate_action_log_shifts,
            _log_returns,
        )

        world = SyntheticMarket.generate(
            seed=3, n_securities=30, n_days=500, daily_only=True, dynamic_universe=True,
            build_indices=False, start_date=date(1985, 1, 2), require_calibration=False)
        th = StylizedFactThresholds()
        actions = {}
        for action in world.corporate_actions:
            actions.setdefault(action.ticker, []).append(action)
        traded, masked = [], 0
        for ticker, bars in world.prices.items():
            r = _log_returns([b.close for b in bars])
            if ticker in actions:
                r = r - _corporate_action_log_shifts(bars, actions[ticker])
            flags = np.asarray(world.active_mask[ticker], dtype=bool)
            keep = flags[:-1] & flags[1:]
            masked += int((~keep).sum())
            if len(bars) >= th.min_daily_obs and keep.sum() >= th.min_daily_obs - 1:
                traded.append(acf(np.abs(r[keep]), 1)[0])
        assert masked, "the world has no untraded day, so the test cannot tell"
        measured = {f.name: f.measured for f in validate_stylized_facts(world, th).facts}
        assert measured["volatility_clustering"] == pytest.approx(
            float(np.mean(traded)), abs=1e-12)
