"""
Stock Split & Bonus Issue Processing
=====================================

Stock Split:
    Shares × ratio, Price ÷ ratio
    Divisor adjustment: **No** (market cap unchanged)

Bonus Issue:
    Shares + newly issued bonus shares
    Divisor adjustment: **Yes** (shares increase without price offset)

INDEX-20 (geometric): previous price adjusted by factor
    For split:  1 / split_ratio  (e.g., 2:1 → factor 0.5)
    For bonus:  old_shares / new_shares  (price dilution factor)

Open orders: quantities adjusted, prices adjusted inversely.
Timing: before start of business on Ex-Date.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .base import CorporateAction, CorporateActionType

if TYPE_CHECKING:
    from ..indices.engine import IndexEngine


@dataclass
class StockSplit(CorporateAction):
    """
    Stock split (sub-division) or reverse split (consolidation).

    Attributes:
        ratio_new: New shares per old share (e.g., 2 for a 2:1 split)
        ratio_old: Old shares (usually 1)
    """

    ratio_new: int = 2
    ratio_old: int = 1

    def __post_init__(self) -> None:
        self.action_type = CorporateActionType.STOCK_SPLIT
        if self.ratio_new <= 0 or self.ratio_old <= 0:
            raise ValueError("Split ratio components must be positive")

    @property
    def split_factor(self) -> float:
        """Multiplier for shares (e.g., 2.0 for a 2:1 split)."""
        return self.ratio_new / self.ratio_old

    @property
    def price_factor(self) -> float:
        """Multiplier for price (inverse of split factor)."""
        return self.ratio_old / self.ratio_new

    def adjusted_reference_price(self, cum_price: float) -> float:
        """Post-split price = Cum-Price × (old / new)."""
        return cum_price * self.price_factor

    def apply_to_indices(
        self,
        index_engine: "IndexEngine",
        cum_price: float,
        old_shares: int,
    ) -> None:
        """
        Apply split to all indices.

        Stock split → Divisor adjustment: **No**.
        Shares × ratio, Price ÷ ratio — market cap unchanged.
        IndexEngine still receives the call so INDEX-20 can adjust
        its previous prices (geometric price factor update).

        Args:
            index_engine: IndexEngine to adjust
            cum_price: Pre-split price
            old_shares: Pre-split shares outstanding
        """
        new_price = self.adjusted_reference_price(cum_price)
        new_shares = int(old_shares * self.split_factor)

        index_engine.adjust_for_corporate_action(
            ticker=self.ticker,
            old_price=cum_price,
            new_price=new_price,
            old_shares=old_shares,
            new_shares=new_shares,
        )


@dataclass
class BonusIssue(CorporateAction):
    """
    Bonus (scrip / capitalization) issue.

    Attributes:
        bonus_shares: New shares issued per existing share ratio denominator
        per_existing: Existing shares in the ratio (e.g., 1:5 → 1 bonus per 5 existing)
    """

    bonus_shares: int = 1
    per_existing: int = 5

    def __post_init__(self) -> None:
        self.action_type = CorporateActionType.BONUS_ISSUE
        if self.bonus_shares <= 0 or self.per_existing <= 0:
            raise ValueError("Bonus issue ratio components must be positive")

    @property
    def bonus_factor(self) -> float:
        """Multiplier for total shares (e.g., 1:5 → 1.2)."""
        return 1.0 + (self.bonus_shares / self.per_existing)

    @property
    def price_dilution_factor(self) -> float:
        """Price adjustment factor (inverse of bonus factor)."""
        return 1.0 / self.bonus_factor

    def adjusted_reference_price(self, cum_price: float) -> float:
        """Post-bonus price = Cum-Price / bonus_factor."""
        return cum_price * self.price_dilution_factor

    def apply_to_indices(
        self,
        index_engine: "IndexEngine",
        cum_price: float,
        old_shares: int,
    ) -> None:
        """
        Apply bonus issue to all indices.

        Bonus issue → Divisor adjustment: **Yes**.
        Shares increase; price diluted but not by exact inverse
        (company keeps reserves → dilution without capital change).

        Args:
            index_engine: IndexEngine to adjust
            cum_price: Pre-bonus price
            old_shares: Pre-bonus shares outstanding
        """
        new_price = self.adjusted_reference_price(cum_price)
        new_shares = int(old_shares * self.bonus_factor)

        index_engine.adjust_for_corporate_action(
            ticker=self.ticker,
            old_price=cum_price,
            new_price=new_price,
            old_shares=old_shares,
            new_shares=new_shares,
        )
