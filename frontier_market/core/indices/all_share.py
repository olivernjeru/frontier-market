"""
All-Share Index (ASI)
==========================

Market-capitalization weighted index of all listed equities.

Formula:
    ASI = (Σ Pₜ × Qₜ) / (Σ Pᵦ × Qᵦ) × 100

Where:
- Pₜ = current price, Qₜ = current outstanding shares
- Pᵦ = base price, Qᵦ = base outstanding shares

Base date: 24 Dec 2007, base value: 100.
Divisor adjusted for corporate actions after market close.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

from ...infrastructure.exact_sum import exact_sum


@dataclass
class AllShareIndex:
    """
    ASI (All-Share Index) calculator.

    Market-cap weighted composite of all listed securities.
    Uses a divisor methodology to neutralize corporate action impact.

    Attributes:
        base_market_cap: Sum of (Pᵦ × Qᵦ) at base date
        divisor: Adjusted divisor for corporate actions
        base_value: Index base value (100)
        previous_close: Previous session's closing index value
    """

    base_value: float = 100.0
    divisor: float = 1.0  # Initialized so that index = base_value at setup
    previous_close: Optional[float] = None
    current_value: Optional[float] = None

    # Shares outstanding per ticker (current)
    shares_outstanding: Dict[str, int] = field(default_factory=dict)

    # Base period data (frozen at base date or after divisor adjustment)
    base_market_cap: float = 0.0

    @property
    def value(self) -> float:
        """Current index value."""
        if self.current_value is not None:
            return self.current_value
        if self.previous_close is not None:
            return self.previous_close
        return self.base_value

    def initialize(
        self,
        prices: Dict[str, float],
        shares: Dict[str, int],
        initial_index: Optional[float] = None,
    ) -> None:
        """
        Initialize the index with current market state.

        Sets the divisor so that the index equals the given initial value
        (or base_value if not specified).

        Args:
            prices: {ticker: price} for all listed securities
            shares: {ticker: outstanding_shares}
            initial_index: Starting index value (default: base_value)
        """
        self.shares_outstanding = dict(shares)

        total_market_cap = exact_sum(
            prices.get(t, 0.0) * s
            for t, s in shares.items()
            if prices.get(t, 0.0) > 0
        )

        target = initial_index or self.base_value

        if total_market_cap > 0:
            # Set divisor so that index = target at this market cap
            self.divisor = total_market_cap / target
            self.base_market_cap = total_market_cap
        else:
            self.divisor = 1.0
            self.base_market_cap = 0.0

        self.previous_close = target
        self.current_value = target

    def compute(self, current_prices: Dict[str, float]) -> float:
        """
        Compute current ASI value.

        ASI = current_total_market_cap / divisor

        Args:
            current_prices: {ticker: current_price}

        Returns:
            Current index value
        """
        if self.divisor == 0:
            return self.base_value

        total_market_cap = exact_sum(
            current_prices.get(t, 0.0) * s
            for t, s in self.shares_outstanding.items()
            if current_prices.get(t, 0.0) > 0
        )

        self.current_value = total_market_cap / self.divisor
        return self.current_value

    def end_of_day(self, current_prices: Dict[str, float]) -> float:
        """Compute final value and roll forward."""
        final = self.compute(current_prices)
        self.previous_close = final
        self.current_value = None
        return final

    def adjust_divisor_for_corporate_action(
        self,
        ticker: str,
        old_price: float,
        new_price: float,
        old_shares: int,
        new_shares: int,
    ) -> None:
        """
        Adjust divisor after corporate action (divisor adjustment).

        ASIdiv = NASIold / NASIun

        Applied after close of trading, after calculating closing ASI.

        Args:
            ticker: Affected security
            old_price: Price before action
            new_price: Price after action (adjusted)
            old_shares: Shares outstanding before
            new_shares: Shares outstanding after
        """
        if self.divisor == 0:
            return

        # Current market cap (pre-action)
        old_mkt_cap = old_price * old_shares
        new_mkt_cap = new_price * new_shares

        # Change in market cap due to corporate action
        cap_change = new_mkt_cap - old_mkt_cap

        # New divisor: adjust to absorb the non-market change
        # NASIun = (current total cap + cap_change) / old_divisor
        # New divisor = old_divisor × (current total cap + cap_change) / current total cap
        current_total = self.value * self.divisor
        if current_total > 0:
            self.divisor = self.divisor * (current_total + cap_change) / current_total

        # Update shares
        self.shares_outstanding[ticker] = new_shares

    def rebase(self, prices: Dict[str, float]) -> None:
        """Reset the divisor so the index value at ``prices`` is unchanged.

        Used after the securities change (a listing joins, a delisting
        leaves): new divisor = market cap at ``prices`` / current value.
        """
        total = exact_sum(
            prices.get(t, 0.0) * s
            for t, s in self.shares_outstanding.items()
            if prices.get(t, 0.0) > 0
        )
        if total > 0 and self.value > 0:
            self.divisor = total / self.value
