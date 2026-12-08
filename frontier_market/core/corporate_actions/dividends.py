"""
Cash Dividend Processing
========================

Handles the ex-dividend reference price:

    Adjusted Price = Cum-Price − Dividend Amount

The price indices are not adjusted for an ordinary cash dividend: the
ex-dividend fall shows in the index. A special dividend (``special=True``) is
adjusted, as the index rules require (``core/indices/maintenance.py``).

Timing: the reference price applies from the Ex-Date; holders are paid on
the payment date (``payment_date``), or on the Ex-Date when it has none.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from .base import CorporateAction, CorporateActionType


@dataclass
class CashDividend(CorporateAction):
    """
    Cash dividend corporate action.

    Attributes:
        dividend_per_share: Dividend amount per share (FMU)
        payment_date: Date dividend is paid to shareholders
        special: A one-off payment outside the regular dividend, which the
            price indices adjust for
    """

    dividend_per_share: float = 0.0
    payment_date: Optional[date] = None
    special: bool = False

    def __post_init__(self) -> None:
        self.action_type = CorporateActionType.CASH_DIVIDEND
        if self.dividend_per_share < 0:
            raise ValueError("dividend_per_share must be non-negative")

    def adjusted_reference_price(self, cum_price: float) -> float:
        """
        Ex-date reference price = Cum-Price − Dividend.

        Returns at least 0.0 (price cannot go negative).
        """
        return max(0.0, cum_price - self.dividend_per_share)
