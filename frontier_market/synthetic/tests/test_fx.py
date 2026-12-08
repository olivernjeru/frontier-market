"""Tests for the synthetic FX market (fx.py) and its equity coupling."""

from __future__ import annotations

from datetime import date

import pytest

import math
import statistics

from frontier_market.synthetic.bank import RateSnapshot, SyntheticCentralBank
from frontier_market.synthetic.fx import (
    DEFAULT_PAIR,
    SyntheticFXMarket,
    simulate_fx_common_factor,
)
from frontier_market.synthetic.trading_days import trading_days
from frontier_market.synthetic.world import SyntheticMarket


def _corr(a, b):
    ma, mb = statistics.mean(a), statistics.mean(b)
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    return cov / math.sqrt(va * vb)


class TestF2Enrichment:
    def test_correlation_off_is_bit_identical(self):
        base = SyntheticFXMarket(seed=3).simulate(n_days=200)
        same = SyntheticFXMarket(seed=3).simulate(
            n_days=200, common_factor=[0.7] * 200, correlation_load=0.0)
        assert [s.rate for s in base] == [s.rate for s in same]

    def test_common_factor_induces_correlation(self):
        cf = simulate_fx_common_factor(400, seed=3)
        a = SyntheticFXMarket(seed=3, pair="FMUUSD").simulate(
            400, common_factor=cf, correlation_load=0.9)
        b = SyntheticFXMarket(seed=3, pair="FMUEUR").simulate(
            400, common_factor=cf, correlation_load=0.9)
        rho = _corr([s.depreciation_1d for s in a], [s.depreciation_1d for s in b])
        assert rho > 0.5  # vs ~0 without the shared factor

    def test_carry_appreciates_on_high_local_rate(self):
        rates = SyntheticCentralBank(seed=3).simulate(n_days=250)  # ~10% local
        base = SyntheticFXMarket(seed=3).simulate(n_days=250, policy_rates=rates)
        carry = SyntheticFXMarket(seed=3, carry_beta=1.0).simulate(
            n_days=250, policy_rates=rates, foreign_rate_path=[0.02] * 250)
        assert carry[-1].rate < base[-1].rate

    def test_carry_needs_both_rates(self):
        base = SyntheticFXMarket(seed=3).simulate(n_days=100)
        none = SyntheticFXMarket(seed=3, carry_beta=1.0).simulate(n_days=100)
        assert [s.rate for s in base] == [s.rate for s in none]

    def test_world_correlation_requires_simulate_fx(self):
        with pytest.raises(ValueError):
            SyntheticMarket.generate(seed=1, n_securities=25, n_days=10,
                                     daily_only=True, fx_correlation=0.5)


class TestProcess:
    def test_deterministic_and_positive(self):
        a = SyntheticFXMarket(seed=3).simulate(n_days=500)
        b = SyntheticFXMarket(seed=3).simulate(n_days=500)
        assert a == b
        assert all(s.rate > 0 for s in a)
        assert all(s.pair == DEFAULT_PAIR for s in a)

    def test_ppp_drift_depreciates_long_run(self):
        # 10y horizon: 0.04/yr trend dominates 5% annual calm vol.
        path = SyntheticFXMarket(seed=3, pressure_stress_coupling=0.0).simulate(
            n_days=2520,
        )
        assert path[-1].rate > path[0].rate

    def test_pressure_raises_depreciation(self):
        # Pressure 1.0 on the second half of the horizon only.
        n = 1000
        rates = [
            RateSnapshot(
                date=date(2024, 1, 2), rate=0.10, target_rate=0.10,
                flight_pressure=1.0 if i >= n // 2 else 0.0,
            )
            for i in range(n)
        ]
        path = SyntheticFXMarket(seed=3).simulate(n_days=n, policy_rates=rates)
        calm = [s.depreciation_1d for s in path[: n // 2]]
        pressured = [s.depreciation_1d for s in path[n // 2:]]
        assert sum(pressured) / len(pressured) > sum(calm) / len(calm)

    def test_regimes_mostly_calm_with_defaults(self):
        path = SyntheticFXMarket(seed=3).simulate(n_days=1000)
        calm_frac = sum(s.regime == "calm" for s in path) / len(path)
        assert calm_frac > 0.7
        assert any(s.regime == "stress" for s in path)

    def test_shared_axis_same_values(self):
        axis = trading_days(date(2024, 1, 1), 200)
        on_axis = SyntheticFXMarket(seed=3).simulate(n_days=200, dates=axis)
        legacy = SyntheticFXMarket(seed=3).simulate(n_days=200)
        assert [s.date for s in on_axis] == axis
        assert [s.rate for s in on_axis] == [s.rate for s in legacy]

    def test_validation(self):
        with pytest.raises(ValueError):
            SyntheticFXMarket(seed=1, initial_rate=0.0)
        with pytest.raises(ValueError):
            SyntheticFXMarket(seed=1, calm_vol=0.0)
        with pytest.raises(ValueError):
            SyntheticFXMarket(seed=1).simulate(n_days=-1)


class TestWorldWiring:
    def test_fx_off_by_default_and_validations(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=4, n_days=10, daily_only=True, build_indices=False,
        )
        assert w.fx_rates == {}
        with pytest.raises(ValueError):
            SyntheticMarket.generate(
                seed=11, n_securities=0, fx_equity_beta=0.5,
            )
        with pytest.raises(ValueError):
            SyntheticMarket.generate(
                seed=11, n_securities=0, fx_market=SyntheticFXMarket(seed=1),
            )

    def test_fx_equity_beta_drags_daily_prices(self):
        kwargs = dict(
            seed=11, n_securities=6, n_days=300, daily_only=True,
            build_indices=False,
        )
        base = SyntheticMarket.generate(**kwargs, simulate_fx=True)
        coupled = SyntheticMarket.generate(
            **kwargs, simulate_fx=True, fx_equity_beta=2.0,
        )
        # Same FX path either way; equities dragged only when coupled.
        assert (
            [s.rate for s in base.fx_rates[DEFAULT_PAIR]]
            == [s.rate for s in coupled.fx_rates[DEFAULT_PAIR]]
        )
        assert any(
            [b.close for b in base.prices[t]] != [b.close for b in coupled.prices[t]]
            for t in base.prices
        )
        # Drag is non-positive on average: coupled terminal index lower.
        base_sum = sum(base.prices[t][-1].close for t in base.prices)
        coupled_sum = sum(coupled.prices[t][-1].close for t in coupled.prices)
        assert coupled_sum < base_sum

    def test_custom_fx_market_used_as_is(self):
        engine = SyntheticFXMarket(seed=99, pair="FMUEUR", initial_rate=140.0)
        w = SyntheticMarket.generate(
            seed=11, n_securities=4, n_days=10, daily_only=True,
            build_indices=False, simulate_fx=True, fx_market=engine,
        )
        assert list(w.fx_rates) == ["FMUEUR"]
