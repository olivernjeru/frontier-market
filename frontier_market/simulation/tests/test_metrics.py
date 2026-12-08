"""Tests for frontier_market.simulation.metrics (canonical FinancialMetrics home)."""

from __future__ import annotations

import numpy as np
import pytest

from frontier_market.simulation.metrics import FinancialMetrics


def _returns(seed: int = 0, n: int = 252, mu: float = 0.0005, sigma: float = 0.01):
    """Deterministic pseudo-return series."""
    rng = np.random.default_rng(seed)
    return rng.normal(mu, sigma, n)


class TestFinancialMetrics:
    def test_sharpe_positive_for_positive_mean(self):
        m = FinancialMetrics(returns=_returns(seed=1, mu=0.001))
        assert m.sharpe_ratio > 0

    def test_sharpe_zero_for_constant_returns(self):
        # Zero dispersion -> undefined ratio, reported as 0.0 rather than inf.
        m = FinancialMetrics(returns=np.full(50, 0.001))
        assert m.sharpe_ratio == 0.0

    def test_max_drawdown_hand_computed(self):
        # +10%, -50%, +10%: peak 1.10 -> trough 0.55 => -50% drawdown.
        m = FinancialMetrics(returns=np.array([0.10, -0.50, 0.10]))
        assert m.max_drawdown == pytest.approx(-0.5, abs=1e-9)

    def test_cvar_at_least_as_severe_as_var(self):
        # CVaR is the mean of the tail beyond VaR, so it can never be milder.
        m = FinancialMetrics(returns=_returns(seed=3))
        assert m.cvar_95 <= m.var_95
        assert m.cvar_99 <= m.var_99

    def test_benchmark_relative_metrics_against_self(self):
        # A series benchmarked against itself: beta 1, R^2 1, alpha ~0.
        r = _returns(seed=5)
        m = FinancialMetrics(returns=r, benchmark_returns=r)
        assert m.beta == pytest.approx(1.0, abs=1e-9)
        assert m.r_squared == pytest.approx(1.0, abs=1e-9)
        assert m.alpha == pytest.approx(0.0, abs=1e-9)

    def test_to_dict_keys(self):
        m = FinancialMetrics(returns=_returns(seed=7))
        d = m.to_dict()
        for key in ("sharpe_ratio", "sortino_ratio", "max_drawdown", "var_95"):
            assert key in d

    def test_summary_renders(self):
        m = FinancialMetrics(returns=_returns(seed=9))
        s = m.summary()
        assert isinstance(s, str) and s.strip()


class TestBenchmarkAndNormalityMeasures:
    def test_treynor_and_information_ratio_against_a_half_scale_benchmark(self):
        r = _returns(seed=1)
        bench = 0.5 * r                                   # beta 2; active return 0.5 r
        m = FinancialMetrics(returns=r, benchmark_returns=bench)
        assert m.beta == pytest.approx(2.0)
        assert m.treynor_ratio == pytest.approx(np.mean(r) * 252 / 2.0)
        active = r - bench
        assert m.information_ratio == pytest.approx(
            np.mean(active) / np.std(active, ddof=1) * np.sqrt(252))
        alone = FinancialMetrics(returns=r)
        assert np.isnan(alone.treynor_ratio) and np.isnan(alone.information_ratio)

    def test_jarque_bera_statistic_and_exact_tail(self):
        m = FinancialMetrics(returns=_returns(seed=2))
        jb, p = m.jarque_bera
        n = len(m.returns)
        assert jb == pytest.approx(n / 6 * (m.skewness ** 2 + m.kurtosis ** 2 / 4))
        assert p == pytest.approx(np.exp(-jb / 2))       # chi-squared, 2 degrees of freedom
        rng = np.random.default_rng(3)
        fat = FinancialMetrics(returns=rng.standard_t(3, size=2000) * 0.01)
        jb_fat, p_fat = fat.jarque_bera
        assert jb_fat > 100 and 0.0 <= p_fat < 1e-20
        assert FinancialMetrics(returns=np.array([0.01, -0.01, 0.0])).jarque_bera == (0.0, 1.0)
