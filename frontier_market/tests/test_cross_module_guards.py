"""Guards that do not belong to one leaf module's own test file:
synthetic liquidity/volatility knobs, the era-aware index engine, the backtest
report round trip, the OTC dealer accessor, and the package version marker.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from frontier_market.synthetic.prices import DEFAULT_TURNOVER_RATIO
from frontier_market.synthetic.world import SyntheticMarket


class TestSyntheticLiquidityKnobs:
    """turnover_ratio / market_vol / sector_vol / per_asset_idio_vol_mean were
    hardcoded constants reachable only by editing the engine."""

    def _world(self, **kw):
        return SyntheticMarket.generate(
            seed=3, n_securities=25, n_days=30, daily_only=True,
            start_date=date(2024, 1, 2), **kw,
        )

    @staticmethod
    def _median_volume(world) -> float:
        vols = sorted(
            bar.volume for bars in world.prices.values() for bar in bars
        )
        return vols[len(vols) // 2]

    def test_default_is_bit_identical_to_explicit_default(self):
        a = self._world()
        b = self._world(turnover_ratio=DEFAULT_TURNOVER_RATIO)
        assert self._median_volume(a) == self._median_volume(b)

    def test_raising_turnover_raises_volume(self):
        thin = self._world()
        thick = self._world(turnover_ratio=DEFAULT_TURNOVER_RATIO * 10)
        assert self._median_volume(thick) > 5 * self._median_volume(thin)

    @pytest.mark.parametrize(
        "knob", ["market_vol", "sector_vol", "per_asset_idio_vol_mean"],
    )
    def test_volatility_knobs_are_reachable(self, knob):
        # Note: these are annualized vols (defaults 0.18 / 0.10 / 0.20, scaled
        # by sqrt(252) internally), and the three components add in quadrature
        # — so a small change in one is swamped by the other two. The contrast
        # here is wide for that reason.
        def mean_abs_return(w):
            rets = []
            for bars in w.prices.values():
                closes = [b.close for b in bars]
                rets += [
                    abs(closes[i] / closes[i - 1] - 1.0)
                    for i in range(1, len(closes))
                    if closes[i - 1]
                ]
            return sum(rets) / len(rets)

        calm = mean_abs_return(self._world(**{knob: 0.01}))
        wild = mean_abs_return(self._world(**{knob: 1.5}))
        assert wild > 2 * calm, f"{knob} had no effect ({calm=}, {wild=})"

    @pytest.mark.parametrize(
        "knob", ["turnover_ratio", "market_vol", "sector_vol",
                 "per_asset_idio_vol_mean"],
    )
    def test_non_positive_knob_rejected(self, knob):
        with pytest.raises(ValueError, match=knob):
            self._world(**{knob: 0.0})


class TestEraAwareIndexEngine:
    """Pre-1954 eras list ~3 names, so no index baskets exist; that is a
    historical fact, not a misconfiguration."""

    def test_pre_1954_era_runs_without_indices(self):
        from frontier_market.simulation.scenario import build_scenario

        sc = build_scenario(
            seed=1, n_days=5, start_date=date(1950, 6, 2),
            era_aware=True, compute_indices=True,
        )
        assert sc.simulation.index_engine is None

    def test_modern_era_still_builds_indices(self):
        from frontier_market.simulation.scenario import build_scenario

        sc = build_scenario(
            seed=1, n_days=5, start_date=date(2024, 1, 2),
            era_aware=True, compute_indices=True,
        )
        assert sc.simulation.index_engine is not None

    def test_explicitly_too_few_securities_still_raises(self):
        from frontier_market.simulation.scenario import build_scenario

        with pytest.raises(ValueError, match="n_securities >= 25"):
            build_scenario(seed=1, n_days=5, n_securities=20, compute_indices=True)


class TestReportRoundTrip:
    def test_save_then_load(self, tmp_path):
        from frontier_market.participants.registry import (
            ParticipantRegistry,
        )
        from frontier_market.simulation import (
            PriceTape, load_report, run_backtest, save_report,
        )

        n = 12
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
        closes = {"AAA": [50.0 * (1.002 ** i) for i in range(n)]}
        tape = PriceTape(dates=dates, closes=closes, volumes={"AAA": [1e7] * n})
        reg = ParticipantRegistry()
        reports = run_backtest(tape, lambda: [
            reg.build_participant("retail_1", "retail")
        ])
        report = reports["retail_1"]
        p = save_report(report, tmp_path / "r.json")
        back = load_report(p)
        assert back["participant_id"] == "retail_1"
        assert back["metrics"] == report.to_dict()["metrics"]
        assert back["equity_curve"] == report.to_dict()["equity_curve"]

    def test_rejects_a_foreign_json_file(self, tmp_path):
        from frontier_market.simulation import load_report

        p = tmp_path / "other.json"
        p.write_text('{"schema": "something-else", "metrics": {}}')
        with pytest.raises(ValueError, match="not a fme-backtest-report"):
            load_report(p)


class TestMiscAccessors:
    def test_dealer_book_accessor_exists_and_is_none_in_modern_era(self):
        from frontier_market.participants.registry import (
            ParticipantRegistry,
        )
        from frontier_market.simulation.loop import MarketSimulation
        from frontier_market.simulation.tape import PriceTape

        n = 5
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={"AAA": [50.0] * n}, volumes={"AAA": [1e7] * n},
        )
        reg = ParticipantRegistry()
        sim = MarketSimulation(
            tape, [reg.build_participant("retail_1", "retail")], seed=1,
        )
        sim.run()
        assert sim.dealer_book is None

    def test_package_exposes_a_version(self):
        """A parseable version with at least MAJOR.MINOR.PATCH.

        A fourth component is allowed (it can mark a behavioral change without
        implying the API break a minor bump would suggest). The assertion
        rejects a missing or malformed version.
        """
        import frontier_market as fm

        assert isinstance(fm.__version__, str)
        parts = fm.__version__.split(".")
        assert len(parts) >= 3, fm.__version__
        assert all(p.isdigit() for p in parts), fm.__version__
