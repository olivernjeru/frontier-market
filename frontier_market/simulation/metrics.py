"""
Financial Metrics
=================

Comprehensive financial metrics for portfolio analysis beyond basic Sharpe ratio.

Used by the simulator's own tooling (e.g.
:mod:`frontier_market.simulation.backtest`). Pure numpy — no other
dependencies.

Metrics Provided:
-----------------
Risk-Adjusted Returns:
- Sortino Ratio: Downside deviation (penalizes only negative volatility)
- Calmar Ratio: Return / Max Drawdown
- Omega Ratio: Probability-weighted gains vs losses
- Treynor Ratio: Excess return / Beta
- Information Ratio: Active return / Tracking error

Risk Measures:
- Value at Risk (VaR): Maximum expected loss at confidence level
- Conditional VaR (CVaR/ES): Expected loss beyond VaR
- Maximum Drawdown: Peak-to-trough decline
- Ulcer Index: Drawdown duration and depth

Distribution Metrics:
- Skewness: Asymmetry of returns
- Kurtosis: Fat-tail risk
- Jarque-Bera Test: Normality test

Market-Relative Metrics:
- Alpha: Risk-adjusted excess return over benchmark
- Beta: Sensitivity to benchmark
- R-squared: Proportion of variance explained by benchmark

Usage:
------
>>> import numpy as np
>>> from frontier_market.simulation.metrics import FinancialMetrics
>>>
>>> rng = np.random.default_rng(7)
>>> returns = rng.normal(0.0005, 0.01, 252)
>>> benchmark_returns = rng.normal(0.0004, 0.009, 252)
>>> metrics = FinancialMetrics(returns, benchmark_returns)
>>> print(f"Sortino: {metrics.sortino_ratio:.4f}")
Sortino: ...
>>> print(f"VaR 95%: {metrics.var_95:.4f}")
VaR 95%: ...
>>> print(f"Alpha: {metrics.alpha:.4f}")
Alpha: ...
"""

import numpy as np
from dataclasses import dataclass
from typing import Optional, Dict, Any, Tuple


@dataclass
class FinancialMetrics:
    """
    Comprehensive financial metrics calculator.

    Computes risk-adjusted returns, risk measures, and market-relative metrics
    from a series of portfolio returns.

    Attributes:
        returns: Array of portfolio returns (daily, hourly, etc.)
        benchmark_returns: Optional benchmark returns for relative metrics
        risk_free_rate: Annualized risk-free rate (default 0.0)
        periods_per_year: Number of periods per year for annualization
    """

    returns: np.ndarray
    benchmark_returns: Optional[np.ndarray] = None
    risk_free_rate: float = 0.0
    periods_per_year: int = 252  # Trading days per year

    def __post_init__(self):
        """Validate inputs and compute metrics."""
        self.returns = np.asarray(self.returns, dtype=np.float64)
        if self.benchmark_returns is not None:
            self.benchmark_returns = np.asarray(
                self.benchmark_returns, dtype=np.float64
            )

        # Pre-compute common values
        self._mean_return = np.mean(self.returns)
        self._std_return = (
            np.std(self.returns, ddof=1) if len(self.returns) > 1 else 0.0
        )
        self._excess_returns = (
            self.returns - self.risk_free_rate / self.periods_per_year
        )

    # ==================== Risk-adjusted returns ====================

    @property
    def sharpe_ratio(self) -> float:
        """
        Sharpe Ratio: Risk-adjusted return.

        Formula: (Mean Return - Risk Free Rate) / Std Dev
        Annualized by multiplying by sqrt(periods_per_year).
        """
        if self._std_return < 1e-10:
            return 0.0

        excess_mean = self._mean_return - self.risk_free_rate / self.periods_per_year
        sharpe = excess_mean / self._std_return
        return sharpe * np.sqrt(self.periods_per_year)

    @property
    def sortino_ratio(self) -> float:
        """
        Sortino Ratio: Downside risk-adjusted return.

        Only penalizes negative volatility (downside deviation).
        More appropriate for asymmetric return distributions.

        Formula: (Mean Return - MAR) / Downside Deviation
        MAR = Minimum Acceptable Return (usually 0 or risk-free rate)
        """
        mar = self.risk_free_rate / self.periods_per_year  # Minimum acceptable return
        downside_returns = np.minimum(self.returns - mar, 0.0)

        if len(downside_returns) < 2:
            return 0.0

        downside_std = np.sqrt(np.mean(downside_returns**2))

        if downside_std < 1e-10:
            return 0.0 if self._mean_return <= mar else np.inf

        sortino = (self._mean_return - mar) / downside_std
        return sortino * np.sqrt(self.periods_per_year)

    @property
    def calmar_ratio(self) -> float:
        """
        Calmar Ratio: Return / Maximum Drawdown.

        Measures return per unit of drawdown risk.
        Higher is better - indicates good returns with limited drawdowns.
        """
        mdd = abs(self.max_drawdown)
        if mdd < 1e-10:
            return 0.0 if self._mean_return <= 0 else np.inf

        annual_return = self._mean_return * self.periods_per_year
        return annual_return / mdd

    @property
    def omega_ratio(self, threshold: float = 0.0) -> float:
        """
        Omega Ratio: Probability-weighted ratio of gains to losses.

        Unlike Sharpe, considers entire return distribution.
        Values > 1 indicate more probability-weighted gains than losses.

        Formula: Sum(max(R-T, 0)) / Sum(max(T-R, 0))
        where T is the threshold (default 0).
        """
        gains = np.maximum(self.returns - threshold, 0.0)
        losses = np.maximum(threshold - self.returns, 0.0)

        sum_losses = np.sum(losses)
        if sum_losses < 1e-10:
            return np.inf if np.sum(gains) > 0 else 1.0

        return np.sum(gains) / sum_losses

    @property
    def treynor_ratio(self) -> float:
        """
        Treynor Ratio: Excess return per unit of systematic risk (beta).

        Useful for diversified portfolios where unsystematic risk is eliminated.

        Formula: (Portfolio Return - Risk Free Rate) / Beta

        Requires benchmark returns to compute beta.
        """
        if self.benchmark_returns is None:
            return np.nan

        beta = self.beta
        if abs(beta) < 1e-10:
            return 0.0

        excess_return = self._mean_return * self.periods_per_year - self.risk_free_rate
        return excess_return / beta

    @property
    def information_ratio(self) -> float:
        """
        Information Ratio: Active return per unit of active risk.

        Measures consistency of outperformance over benchmark.

        Formula: (Portfolio Return - Benchmark Return) / Tracking Error

        Requires benchmark returns.
        """
        if self.benchmark_returns is None:
            return np.nan

        active_returns = self.returns - self.benchmark_returns[: len(self.returns)]
        tracking_error = np.std(active_returns, ddof=1)

        if tracking_error < 1e-10:
            return 0.0

        ir = np.mean(active_returns) / tracking_error
        return ir * np.sqrt(self.periods_per_year)

    # ==================== Risk measures ====================

    @property
    def var_95(self) -> float:
        """
        Value at Risk at 95% confidence level.

        Maximum expected loss under normal market conditions.
        Interpreted as: "95% of the time, loss will not exceed this amount."

        Returns negative value (loss).
        """
        return np.percentile(self.returns, 5)

    @property
    def var_99(self) -> float:
        """Value at Risk at 99% confidence level."""
        return np.percentile(self.returns, 1)

    @property
    def cvar_95(self) -> float:
        """
        Conditional VaR (Expected Shortfall) at 95% confidence.

        Expected loss given that we're in the worst 5% of scenarios.
        More sensitive to tail risk than VaR.

        Also known as Expected Shortfall (ES) or Average Value at Risk (AVaR).
        """
        var_95 = self.var_95
        tail_returns = self.returns[self.returns <= var_95]
        if len(tail_returns) == 0:
            return var_95
        return np.mean(tail_returns)

    @property
    def cvar_99(self) -> float:
        """Conditional VaR at 99% confidence level."""
        var_99 = self.var_99
        tail_returns = self.returns[self.returns <= var_99]
        if len(tail_returns) == 0:
            return var_99
        return np.mean(tail_returns)

    @property
    def max_drawdown(self) -> float:
        """
        Maximum Drawdown: Largest peak-to-trough decline.

        Returns negative value (e.g., -0.20 for 20% drawdown).
        """
        if len(self.returns) == 0:
            return 0.0

        # Convert returns to cumulative wealth
        cumulative = np.cumprod(1 + self.returns)
        running_max = np.maximum.accumulate(cumulative)

        # Avoid division by zero
        running_max_safe = np.where(running_max > 1e-10, running_max, 1e-10)
        drawdowns = (cumulative - running_max) / running_max_safe

        return np.min(drawdowns)

    @property
    def ulcer_index(self) -> float:
        """
        Ulcer Index: Measures depth and duration of drawdowns.

        Lower is better. Captures the "pain" of holding through drawdowns.

        Formula: sqrt(mean(drawdown^2))
        """
        if len(self.returns) == 0:
            return 0.0

        cumulative = np.cumprod(1 + self.returns)
        running_max = np.maximum.accumulate(cumulative)
        running_max_safe = np.where(running_max > 1e-10, running_max, 1e-10)

        drawdowns = (cumulative - running_max) / running_max_safe
        return np.sqrt(np.mean(drawdowns**2))

    # ==================== Distribution metrics ====================

    @property
    def skewness(self) -> float:
        """
        Skewness: Asymmetry of return distribution.

        - Positive skew: More extreme positive returns (desirable)
        - Negative skew: More extreme negative returns (risky)
        - Normal distribution has skewness of 0
        """
        if len(self.returns) < 3 or self._std_return < 1e-10:
            return 0.0

        n = len(self.returns)
        m3 = np.mean((self.returns - self._mean_return) ** 3)
        return m3 / (self._std_return**3) * n * n / ((n - 1) * (n - 2))

    @property
    def kurtosis(self) -> float:
        """
        Excess Kurtosis: Fat-tail risk.

        - Positive excess kurtosis: Fat tails (more extreme events)
        - Negative excess kurtosis: Thin tails
        - Normal distribution has excess kurtosis of 0

        Financial returns typically have positive excess kurtosis.
        """
        if len(self.returns) < 4 or self._std_return < 1e-10:
            return 0.0

        n = len(self.returns)
        m4 = np.mean((self.returns - self._mean_return) ** 4)
        kurtosis = m4 / (self._std_return**4)

        # Convert to excess kurtosis (subtract 3)
        excess_kurtosis = kurtosis - 3.0

        # Adjust for sample size (Fisher correction)
        if n > 3:
            adj = (n - 1) * ((n + 1) * kurtosis - 3 * (n - 1)) / ((n - 2) * (n - 3))
            return adj

        return excess_kurtosis

    @property
    def jarque_bera(self) -> Tuple[float, float]:
        """
        Jarque-Bera test for normality.

        Returns (test statistic, p-value), the statistic being
        ``n / 6 * (S**2 + K**2 / 4)`` with ``S`` the :attr:`skewness` and ``K``
        the excess :attr:`kurtosis`. Under normality it is asymptotically
        chi-squared with two degrees of freedom, whose upper tail is exactly
        ``exp(-JB / 2)``. A low p-value indicates a non-normal distribution.
        """
        n = len(self.returns)
        if n < 8:
            return (0.0, 1.0)

        s = self.skewness
        k = self.kurtosis

        jb = n / 6 * (s**2 + k**2 / 4)
        return (jb, float(np.exp(-jb / 2)))

    # ==================== MARKET-RELATIVE metrics ====================

    @property
    def beta(self) -> float:
        """
        Beta: Sensitivity to benchmark movements.

        - Beta > 1: More volatile than benchmark
        - Beta < 1: Less volatile than benchmark
        - Beta = 1: Same volatility as benchmark
        - Beta < 0: Negatively correlated (rare)

        Requires benchmark returns.
        """
        if self.benchmark_returns is None:
            return np.nan

        bench = self.benchmark_returns[: len(self.returns)]

        if len(bench) < 2:
            return np.nan

        cov = np.cov(self.returns, bench)
        var_benchmark = np.var(bench, ddof=1)

        if var_benchmark < 1e-10:
            return 0.0

        return cov[0, 1] / var_benchmark

    @property
    def alpha(self) -> float:
        """
        Jensen's Alpha: Risk-adjusted excess return over benchmark.

        Measures manager skill - return above what beta would predict.

        Formula: Portfolio Return - (Risk Free + Beta * (Benchmark Return - Risk Free))

        Annualized. Requires benchmark returns.
        """
        if self.benchmark_returns is None:
            return np.nan

        bench = self.benchmark_returns[: len(self.returns)]

        portfolio_return = self._mean_return * self.periods_per_year
        benchmark_return = np.mean(bench) * self.periods_per_year
        beta = self.beta

        expected_return = self.risk_free_rate + beta * (
            benchmark_return - self.risk_free_rate
        )
        return portfolio_return - expected_return

    @property
    def r_squared(self) -> float:
        """
        R-squared: Proportion of variance explained by benchmark.

        High R² (close to 1): Portfolio tracks benchmark closely
        Low R² (close to 0): Portfolio behavior independent of benchmark

        Requires benchmark returns.
        """
        if self.benchmark_returns is None:
            return np.nan

        bench = self.benchmark_returns[: len(self.returns)]

        if len(bench) < 2:
            return np.nan

        correlation = np.corrcoef(self.returns, bench)[0, 1]
        return correlation**2 if not np.isnan(correlation) else 0.0

    # ==================== Utility methods ====================

    def to_dict(self) -> Dict[str, Any]:
        """Convert all metrics to dictionary."""
        result = {
            # Risk-adjusted returns
            "sharpe_ratio": self.sharpe_ratio,
            "sortino_ratio": self.sortino_ratio,
            "calmar_ratio": self.calmar_ratio,
            "omega_ratio": self.omega_ratio,
            # Risk measures
            "var_95": self.var_95,
            "var_99": self.var_99,
            "cvar_95": self.cvar_95,
            "cvar_99": self.cvar_99,
            "max_drawdown": self.max_drawdown,
            "ulcer_index": self.ulcer_index,
            # Distribution
            "skewness": self.skewness,
            "kurtosis": self.kurtosis,
            # Basic stats
            "mean_return": self._mean_return * self.periods_per_year,
            "volatility": self._std_return * np.sqrt(self.periods_per_year),
            "n_periods": len(self.returns),
        }

        # Add market-relative metrics if benchmark provided
        if self.benchmark_returns is not None:
            result.update(
                {
                    "beta": self.beta,
                    "alpha": self.alpha,
                    "r_squared": self.r_squared,
                    "treynor_ratio": self.treynor_ratio,
                    "information_ratio": self.information_ratio,
                }
            )

        return result

    def summary(self) -> str:
        """Generate human-readable summary."""
        lines = [
            "=" * 60,
            "Financial Metrics Summary",
            "=" * 60,
            "",
            "Risk-Adjusted Returns:",
            f"  Sharpe Ratio:    {self.sharpe_ratio:>10.4f}",
            f"  Sortino Ratio:   {self.sortino_ratio:>10.4f}",
            f"  Calmar Ratio:    {self.calmar_ratio:>10.4f}",
            f"  Omega Ratio:     {self.omega_ratio:>10.4f}",
            "",
            "Risk Measures:",
            f"  VaR (95%):       {self.var_95:>10.4%}",
            f"  CVaR (95%):      {self.cvar_95:>10.4%}",
            f"  Max Drawdown:    {self.max_drawdown:>10.4%}",
            f"  Ulcer Index:     {self.ulcer_index:>10.4f}",
            "",
            "Distribution:",
            f"  Skewness:        {self.skewness:>10.4f}",
            f"  Kurtosis:        {self.kurtosis:>10.4f}",
        ]

        if self.benchmark_returns is not None:
            lines.extend(
                [
                    "",
                    "Market-Relative (vs Benchmark):",
                    f"  Alpha:           {self.alpha:>10.4%}",
                    f"  Beta:            {self.beta:>10.4f}",
                    f"  R-squared:       {self.r_squared:>10.4f}",
                    f"  Info Ratio:      {self.information_ratio:>10.4f}",
                ]
            )

        lines.append("=" * 60)
        return "\n".join(lines)


__all__ = [
    "FinancialMetrics",
]
