"""
Index 10
==================

Float-adjusted market capitalization weighted index, 10 constituents.

Formula:
    INDEX10 = Σ(pᵢ × eᵢ × sᵢ × fᵢ) / d

Where:
- pᵢ = latest VWAP (or previous close if no trades)
- eᵢ = exchange rate (1.0 for FMU-denominated)
- sᵢ = tradable shares in issue
- fᵢ = Investability Weighting Factor (free-float percentage)
- d = divisor (adjusted for capital changes)

Base date: 30 Aug 2023.  Base value: 1000.
Always exactly 10 constituents. Display: 2 decimal places.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


# Default constituents v2.0 (21 May 2025)
DEFAULT_INDEX10_CONSTITUENTS = [
    "RAFA", "MZIM", "KIBE", "JIRA", "KAGA",
    "BUNG", "PALM", "RYNO", "MTOM", "MERU",
]

BASE_VALUE = 1000.0


@dataclass
class Index10:
    """
    Index 10 calculator.

    Float-adjusted market-cap weighted. Same methodology as ASI
    but limited to 10 constituents and different base value/date.

    Attributes:
        constituents: List of 10 ticker symbols
        divisor: Adjusted for capital changes
        free_float_factors: {ticker: free_float_pct} (0.0 to 1.0)
    """

    constituents: List[str] = field(
        default_factory=lambda: list(DEFAULT_INDEX10_CONSTITUENTS)
    )
    divisor: float = 1.0
    previous_close: Optional[float] = None
    current_value: Optional[float] = None

    shares_outstanding: Dict[str, int] = field(default_factory=dict)
    free_float_factors: Dict[str, float] = field(default_factory=dict)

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
        initial_index: float = BASE_VALUE,
    ) -> None:
        """
        Initialize divisor from starting market cap.

        Args:
            prices: {ticker: price}
            shares: {ticker: tradable_shares}
            free_floats: {ticker: free_float_fraction} (0.0 to 1.0)
            initial_index: Starting index value (default 1000)
        """
        self.shares_outstanding = {
            t: shares.get(t, 0)
            for t in self.constituents
        }
        self.free_float_factors = {
            t: free_floats.get(t, 1.0)
            for t in self.constituents
        }

        total = self._float_adjusted_cap(prices)
        if total > 0:
            self.divisor = total / initial_index
        else:
            self.divisor = 1.0

        self.previous_close = initial_index
        self.current_value = initial_index

    def _float_adjusted_cap(self, prices: Dict[str, float]) -> float:
        """Compute Σ(pᵢ × sᵢ × fᵢ) for all constituents."""
        total = 0.0
        for t in self.constituents:
            p = prices.get(t, 0.0)
            s = self.shares_outstanding.get(t, 0)
            f = self.free_float_factors.get(t, 1.0)
            total += p * s * f
        return total

    def compute(self, current_prices: Dict[str, float]) -> float:
        """
        Compute current Index 10 value.

        Args:
            current_prices: {ticker: VWAP_or_previous_close}

        Returns:
            Index value
        """
        if self.divisor == 0:
            return 0.0

        total = self._float_adjusted_cap(current_prices)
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
        total = self._float_adjusted_cap(prices)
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
        """Adjust divisor for corporate action (same as ASI methodology)."""
        if self.divisor == 0:
            return

        f = self.free_float_factors.get(ticker, 1.0)
        old_contrib = old_price * old_shares * f
        new_contrib = new_price * new_shares * f
        change = new_contrib - old_contrib

        current_total = self.value * self.divisor
        if current_total > 0:
            self.divisor = self.divisor * (current_total + change) / current_total

        self.shares_outstanding[ticker] = new_shares
