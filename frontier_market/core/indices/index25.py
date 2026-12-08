"""
Index 25
==================

Free-float market-cap weighted index with capping factor.

Formula:
    INDEX25 = Σ(i=1..25) [pᵢ × eᵢ × sᵢ × fᵢ × cᵢ] / d

Where:
- pᵢ = latest VWAP (or previous close if no trades)
- eᵢ = exchange rate (1.0 for FMU-denominated)
- sᵢ = tradable shares in issue
- fᵢ = Investability Weighting Factor (free-float percentage)
- cᵢ = Capping Factor (max 10% weight per constituent)
- d = divisor (adjusted for capital changes)

Always exactly 25 constituents. Semi-annual review.
Base date: 1 Sep 2015. Display: 2 decimal places.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..data.securities_registry import SecuritiesRegistry
from ...infrastructure.exact_sum import exact_sum


# The index members, in index order, as listed under
# `index_constituents.fme_25_core` in config/market_data/securities.yaml.
DEFAULT_INDEX25_CONSTITUENTS: List[str] = SecuritiesRegistry().index_tickers("fme_25_core")

# Maximum individual constituent weight (capping factor)
MAX_CONSTITUENT_WEIGHT = 0.10  # 10%


@dataclass
class Index25:
    """
    Index 25 calculator.

    Free-float market-cap weighted with 10% individual constituent cap.

    Attributes:
        constituents: List of 25 ticker symbols
        divisor: Adjusted for capital changes
        free_float_factors: {ticker: free_float_pct} (0.0 to 1.0)
        capping_factors: {ticker: capping_factor} (computed during rebalance)
    """

    constituents: List[str] = field(
        default_factory=lambda: list(DEFAULT_INDEX25_CONSTITUENTS)
    )
    divisor: float = 1.0
    previous_close: Optional[float] = None
    current_value: Optional[float] = None

    # Per-constituent data
    shares_outstanding: Dict[str, int] = field(default_factory=dict)
    free_float_factors: Dict[str, float] = field(default_factory=dict)
    capping_factors: Dict[str, float] = field(default_factory=dict)

    @property
    def value(self) -> float:
        """Current index value."""
        if self.current_value is not None:
            return self.current_value
        if self.previous_close is not None:
            return self.previous_close
        return 0.0

    def initialize(
        self,
        prices: Dict[str, float],
        shares: Dict[str, int],
        free_floats: Dict[str, float],
        initial_index: Optional[float] = None,
    ) -> None:
        """
        Initialize index and compute capping factors.

        Args:
            prices: {ticker: price}
            shares: {ticker: tradable_shares}
            free_floats: {ticker: free_float_fraction} (0.0-1.0)
            initial_index: Starting index value
        """
        self.shares_outstanding = {
            t: shares.get(t, 0)
            for t in self.constituents
        }
        self.free_float_factors = {
            t: free_floats.get(t, 1.0)
            for t in self.constituents
        }

        self._compute_capping_factors(prices)

        total = self._raw_cap(prices)
        target = initial_index or 100.0

        if total > 0:
            self.divisor = total / target
        else:
            self.divisor = 1.0

        self.previous_close = target
        self.current_value = target

    def _raw_cap(self, prices: Dict[str, float]) -> float:
        """Compute sum of pᵢ × sᵢ × fᵢ × cᵢ for all constituents."""
        total = 0.0
        for t in self.constituents:
            p = prices.get(t, 0.0)
            s = self.shares_outstanding.get(t, 0)
            f = self.free_float_factors.get(t, 1.0)
            c = self.capping_factors.get(t, 1.0)
            total += p * s * f * c
        return total

    def _compute_capping_factors(self, prices: Dict[str, float]) -> None:
        """
        Compute capping factors to enforce 10% max weight.

        Iteratively reduces weights of over-10% constituents and
        redistributes to ensure no single stock exceeds 10%.
        """
        # Compute uncapped free-float market caps
        ff_caps = {}
        for t in self.constituents:
            p = prices.get(t, 0.0)
            s = self.shares_outstanding.get(t, 0)
            f = self.free_float_factors.get(t, 1.0)
            ff_caps[t] = p * s * f

        total = exact_sum(ff_caps.values())
        if total == 0:
            self.capping_factors = {t: 1.0 for t in self.constituents}
            return

        # Iterative capping: reduce any constituent > 10% to exactly 10%
        capping = {t: 1.0 for t in self.constituents}
        for _ in range(10):  # Max iterations to converge
            weights = {}
            effective_total = exact_sum(ff_caps[t] * capping[t] for t in self.constituents)
            if effective_total == 0:
                break

            capped_any = False
            for t in self.constituents:
                w = (ff_caps[t] * capping[t]) / effective_total
                weights[t] = w
                if w > MAX_CONSTITUENT_WEIGHT and capping[t] == 1.0:
                    # Cap this constituent
                    capping[t] = (MAX_CONSTITUENT_WEIGHT * effective_total) / ff_caps[t]
                    capped_any = True

            if not capped_any:
                break

        self.capping_factors = capping

    def compute(self, current_prices: Dict[str, float]) -> float:
        """
        Compute current Index 25 value.

        Args:
            current_prices: {ticker: VWAP_or_previous_close}

        Returns:
            Index value (2 decimal places for display)
        """
        if self.divisor == 0:
            return 0.0

        total = self._raw_cap(current_prices)
        self.current_value = total / self.divisor
        return self.current_value

    def end_of_day(self, current_prices: Dict[str, float]) -> float:
        """Compute final value and roll forward."""
        final = self.compute(current_prices)
        self.previous_close = final
        self.current_value = None
        return final

    def rebase(self, prices: Dict[str, float]) -> None:
        """Reset the divisor so the index value at ``prices`` is unchanged
        (after the members change)."""
        total = self._raw_cap(prices)
        if total > 0 and self.value > 0:
            self.divisor = total / self.value

    def adjust_divisor(
        self,
        ticker: str,
        old_price: float,
        new_price: float,
        old_shares: int,
        new_shares: int,
    ) -> None:
        """Adjust divisor for corporate action (same methodology as ASI)."""
        if self.divisor == 0:
            return

        f = self.free_float_factors.get(ticker, 1.0)
        c = self.capping_factors.get(ticker, 1.0)

        old_contrib = old_price * old_shares * f * c
        new_contrib = new_price * new_shares * f * c
        change = new_contrib - old_contrib

        current_total = self.value * self.divisor
        if current_total > 0:
            self.divisor = self.divisor * (current_total + change) / current_total

        self.shares_outstanding[ticker] = new_shares
