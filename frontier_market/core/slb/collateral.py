"""
SLB collateral rules
====================

The two collateral calculations the lending market (``SLBMarket``) uses:

- the requirement: 100 % + 10 % margin = 110 % of the borrowed securities'
  value (``COLLATERAL_RATIO``);
- the margin-call penalty: 1 % of the shortfall, at least FMU 10,000.

The collateral itself is held on the participant's ``Account``. ``SLBMarket``
posts it when a short opens and marks it to market every day
(``accrue_daily``): it locks more cash when the requirement rises and releases
it when the requirement falls. A shortfall the cash cannot cover is charged
the penalty at once. Haircuts on non-cash collateral, margin-call deadlines
and wind-up are not modeled: collateral is cash.
"""

from __future__ import annotations

from dataclasses import dataclass

from .core import COLLATERAL_RATIO


# Margin call penalty parameters
MARGIN_CALL_PENALTY_RATE = 0.01  # 1% of required additional collateral
MARGIN_CALL_PENALTY_MIN = 10_000.0  # FMU 10,000 minimum


@dataclass
class CollateralManager:
    """The collateral requirement and the margin-call penalty (see the module docstring)."""

    def calculate_required_collateral(
        self, quantity: int, security_price: float
    ) -> float:
        """
        Calculate required collateral for a borrowing.

        = quantity × price × 110%
        """
        return quantity * security_price * COLLATERAL_RATIO

    def calculate_margin_call_penalty(self, shortfall: float) -> float:
        """
        Penalty for failed margin call:
        1% of required additional collateral, min FMU 10,000.
        """
        return max(
            shortfall * MARGIN_CALL_PENALTY_RATE,
            MARGIN_CALL_PENALTY_MIN,
        )
