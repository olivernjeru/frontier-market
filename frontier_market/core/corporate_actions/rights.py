"""
Rights Issue Processing
=======================

Handles nil-paid rights period and reference price adjustment.

The ex-rights reference price is the theoretical ex-rights price (TERP):
for ``ratio_new`` new shares per ``ratio_existing`` held, at subscription
price S and cum price P,

    TERP = (ratio_existing × P + ratio_new × S) / (ratio_existing + ratio_new)

This is the index rules' "price of parent − price of rights / rights ratio"
when the price of rights is the value of the right to one new share
(TERP − S) and the rights ratio is the rights needed per new share
(``ratio_existing / ratio_new``). Divisor adjustment: **Yes**.

Rights Issues / Entitlement Offers adjusted before start
of business on Ex-Date.

 SLB: the rules let a lender recall securities to take up rights; loan recalls
 are not modeled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Optional

from .base import CorporateAction, CorporateActionType

if TYPE_CHECKING:
    from ..indices.engine import IndexEngine


@dataclass
class RightsIssue(CorporateAction):
    """
    Rights issue (entitlement offer).

    Attributes:
        rights_price: Subscription price per new share
        ratio_new: New shares offered per existing shares
        ratio_existing: Existing shares in the ratio (e.g., 1:4 → 1 new per 4 existing)
        nil_paid_start: Start of nil-paid rights trading period
        nil_paid_end: End of nil-paid rights trading period
        subscription_deadline: Last date to subscribe
    """

    rights_price: float = 0.0
    ratio_new: int = 1
    ratio_existing: int = 4
    nil_paid_start: Optional[date] = None
    nil_paid_end: Optional[date] = None
    subscription_deadline: Optional[date] = None

    def __post_init__(self) -> None:
        self.action_type = CorporateActionType.RIGHTS_ISSUE
        if self.rights_price < 0:
            raise ValueError("rights_price must be non-negative")
        if self.ratio_new <= 0 or self.ratio_existing <= 0:
            raise ValueError("Rights ratio components must be positive")

    @property
    def rights_ratio(self) -> float:
        """Ratio denominator (existing shares per new share). e.g., 1:4 → 4.0."""
        return self.ratio_existing / self.ratio_new

    @property
    def subscription_factor(self) -> float:
        """Multiplier for total shares assuming full take-up."""
        return 1.0 + (self.ratio_new / self.ratio_existing)

    def adjusted_reference_price(self, cum_price: float) -> float:
        """
        Ex-rights reference price, the theoretical ex-rights price:

            TERP = (ratio_existing × cum + ratio_new × rights_price)
                   / (ratio_existing + ratio_new)

        A right to subscribe at or above the cum price is worthless, so the
        price is not adjusted (TERP would exceed the cum price).
        """
        if cum_price <= 0.0 or self.rights_price >= cum_price:
            return max(0.0, cum_price)
        return (
            self.ratio_existing * cum_price + self.ratio_new * self.rights_price
        ) / (self.ratio_existing + self.ratio_new)

    def theoretical_nil_paid_value(self, cum_price: float) -> float:
        """
        Theoretical value of the nil-paid right.

        TNPV = Cum-Price − Ex-Rights Price
             = ratio_new × (Cum-Price − Rights Price) / (ratio_existing + ratio_new)

        per existing share; zero when the subscription price is at or
        above the cum price.
        """
        ex_price = self.adjusted_reference_price(cum_price)
        return max(0.0, cum_price - ex_price)

    def is_in_nil_paid_period(self, current_date: date) -> bool:
        """Check if currently within the nil-paid trading window."""
        if self.nil_paid_start is None or self.nil_paid_end is None:
            return False
        return self.nil_paid_start <= current_date <= self.nil_paid_end

    def apply_to_indices(
        self,
        index_engine: "IndexEngine",
        cum_price: float,
        old_shares: int,
        take_up_pct: float = 1.0,
    ) -> None:
        """
        Apply rights issue to all indices (divisor adjustment Yes).

        Args:
            index_engine: IndexEngine to adjust
            cum_price: Last cum-rights price
            old_shares: Pre-rights shares outstanding
            take_up_pct: Fraction of rights taken up (0.0-1.0, default full)
        """
        take_up_pct = max(0.0, min(1.0, take_up_pct))
        new_price = self.adjusted_reference_price(cum_price)
        new_shares_added = int(
            old_shares * (self.ratio_new / self.ratio_existing) * take_up_pct
        )
        new_shares = old_shares + new_shares_added

        index_engine.adjust_for_corporate_action(
            ticker=self.ticker,
            old_price=cum_price,
            new_price=new_price,
            old_shares=old_shares,
            new_shares=new_shares,
        )
