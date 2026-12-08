"""
Index 20
==================

Equal-weighted geometric mean of 20 large ordinary stocks.

Formula:
    I(t) = I(t-1) × ²⁰√[ ∏(j=1..20) Pⱼₜ / Pⱼₜ₋₁ ]

Where Pⱼₜ is the VWAP (or last traded price) of stock j at time t.

Calculation rules:
- No rounding at any intermediate stage
- If a stock's price is unchanged, it can be omitted from the product
  but the 20th root must still be taken over all 20 constituents
- Published end-of-day before 17:00
- Used for circuit breaker: >5% drop from previous close triggers
  30-minute trading halt
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..data.securities_registry import SecuritiesRegistry


# The index members, in index order, as listed under
# `index_constituents.fme_20_core` in config/market_data/securities.yaml.
DEFAULT_INDEX20_CONSTITUENTS: List[str] = SecuritiesRegistry().index_tickers("fme_20_core")


@dataclass
class Index20:
    """
    Index 20 calculator.

    Implements the geometric equal-weighted formula.
    Always exactly 20 constituents. Computed end-of-day.

    Attributes:
        constituents: List of 20 ticker symbols
        previous_index: Previous session's index value
        previous_prices: Previous session's prices {ticker: price}
        current_index: Current session's index value (after compute())
    """

    constituents: List[str] = field(
        default_factory=lambda: list(DEFAULT_INDEX20_CONSTITUENTS)
    )
    previous_index: float = 1000.0  # conventional base level
    previous_prices: Dict[str, float] = field(default_factory=dict)
    current_index: Optional[float] = None

    # Circuit breaker state: the previous close, and this session's opening
    # value (recorded at the first step of continuous trading, ``mark_open``).
    previous_close_index: Optional[float] = None
    opening_index: Optional[float] = None

    @property
    def value(self) -> float:
        """Current index value (or previous if not yet computed today)."""
        return self.current_index if self.current_index is not None else self.previous_index

    @property
    def change_pct(self) -> Optional[float]:
        """Percentage change from previous close."""
        ref = self.previous_close_index or self.previous_index
        if ref is None or ref == 0:
            return None
        return (self.value - ref) / ref * 100

    @property
    def change_from_open_pct(self) -> Optional[float]:
        """Percentage change from this session's opening value (None before it)."""
        if not self.opening_index:
            return None
        return (self.value - self.opening_index) / self.opening_index * 100

    @property
    def circuit_breaker_triggered(self) -> bool:
        """Whether INDEX-20 is down more than 5 % from the previous close: the
        halt test at the opening session (Rule 9.4.1(ii))."""
        pct = self.change_pct
        if pct is None:
            return False
        return pct < -5.0

    @property
    def circuit_breaker_triggered_from_open(self) -> bool:
        """Whether INDEX-20 is down more than 5 % from this session's opening
        value: the halt test during continuous trading (Rule 9.4.1(ii))."""
        pct = self.change_from_open_pct
        if pct is None:
            return False
        return pct < -5.0

    def mark_open(self) -> None:
        """Record this session's opening value, once (the first call wins)."""
        if self.opening_index is None:
            self.opening_index = self.value

    def compute(self, current_prices: Dict[str, float]) -> float:
        """
        Compute index value using geometric mean formula.

        I(t) = I(t-1) × ²⁰√[ ∏(j=1..20) Pⱼₜ / Pⱼₜ₋₁ ]

        Args:
            current_prices: {ticker: VWAP_or_last_traded_price}

        Returns:
            New index value

        Raises:
            ValueError: If insufficient price data for computation
        """
        if not self.previous_prices:
            # First computation — just store prices, keep previous index
            self.previous_prices = {
                t: current_prices[t]
                for t in self.constituents
                if t in current_prices
            }
            self.current_index = self.previous_index
            return self.current_index

        # Build product of price ratios
        product = 1.0
        n_constituents = len(self.constituents)
        missing = []

        for ticker in self.constituents:
            curr = current_prices.get(ticker)
            prev = self.previous_prices.get(ticker)

            if curr is None or prev is None or prev == 0:
                missing.append(ticker)
                continue

            # If price unchanged, ratio = 1.0 (can be omitted from product
            # but the 20th root exponent stays the same)
            product *= curr / prev

        if len(missing) == n_constituents:
            raise ValueError(
                f"No valid price data for any of the {n_constituents} constituents"
            )

        # If some constituents missing, use available count for root
        # (the rules say always 20th root — missing stocks have ratio 1.0 implicitly)
        # product already excludes them, so take nth root where n = total constituents
        root = product ** (1.0 / n_constituents)

        # No rounding at any stage ( critical note)
        self.current_index = self.previous_index * root

        return self.current_index

    def end_of_day(self, current_prices: Dict[str, float]) -> float:
        """
        End-of-day settlement: compute final index and roll forward.

        Args:
            current_prices: End-of-day VWAP prices

        Returns:
            Final index value for the day
        """
        final = self.compute(current_prices)

        # Roll forward for next day
        self.previous_index = final
        self.previous_close_index = final
        self.opening_index = None
        self.previous_prices = {
            t: current_prices.get(t, self.previous_prices.get(t, 0.0))
            for t in self.constituents
        }
        self.current_index = None

        return final

    def adjust_for_corporate_action(
        self,
        ticker: str,
        adjustment_factor: float,
    ) -> None:
        """
        Adjust previous price for corporate action (changes to weightings).

        Applied before start of business on Ex-Date.
        E.g. 2:1 split → factor = 0.5 (price halves).

        Args:
            ticker: Affected constituent ticker
            adjustment_factor: Price adjustment multiplier
        """
        if ticker in self.previous_prices and self.previous_prices[ticker] > 0:
            self.previous_prices[ticker] *= adjustment_factor
