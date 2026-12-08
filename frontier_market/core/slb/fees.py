"""
SLB Fee Structure
=================

Implements the depository's lending fees and its finance model's formulas
(sources document, section 4).

Borrower-side fees (0.55% of borrowed value, total):
    CDR Levy: 0.20%
    SLB Agent Commission: 0.30%
    Guarantee Fund Levy: 0.05%

Lender-side fees (16% of lending fee, total):
    CDR Levy: 7%
    SLB Agent Commission: 8%
    Guarantee Fund Levy: 1%

Lending fee formula:
    Gross = S × P × R × D/365
    Net to lender = Gross − 16% commissions

Borrower total cost:
    = Gross lending fee + 0.55% × D/365 × S × P + trading levies
"""

from __future__ import annotations

from dataclasses import dataclass
from ..fee_breakdown import FeeBreakdown


# Borrower-side rates (% of borrowed value)
BORROWER_CDR_LEVY = 0.0020       # 0.20%
BORROWER_AGENT_COMMISSION = 0.0030  # 0.30%
BORROWER_GUARANTEE_LEVY = 0.0005   # 0.05%
BORROWER_TOTAL_LEVY = 0.0055       # 0.55% total

# Lender-side rates (% of lending fee)
LENDER_CDR_LEVY = 0.07           # 7%
LENDER_AGENT_COMMISSION = 0.08     # 8%
LENDER_GUARANTEE_LEVY = 0.01       # 1%
LENDER_TOTAL_LEVY = 0.16           # 16% total

# Annual agent subscription
ANNUAL_AGENT_SUBSCRIPTION = 25_000.0  # FMU 25,000


@dataclass
class SLBFeeCalculator:
    """
    Calculates all SLB-related fees.

    Uses the CDR finance model with market-determined lending rates.
    """

    def gross_lending_fee(
        self,
        shares: int,
        price: float,
        rate: float,
        days: int,
    ) -> float:
        """
        Gross lending fee:
        L_gross = S × P × R × D/365

        Args:
            shares: Number of shares lent
            price: Price at contract inception
            rate: Annualized lending rate (decimal, e.g., 0.02 for 2%)
            days: Loan duration in days
        """
        return shares * price * rate * days / 365

    def lender_commissions(self, gross_fee: float) -> FeeBreakdown:
        """
        Lender-side commissions deducted from gross fee.

        Components ``cdr``, ``agent`` and ``guarantee``; ``total`` is charged at
        the combined rate ``LENDER_TOTAL_LEVY``.
        """
        return FeeBreakdown(
            {
                "cdr": gross_fee * LENDER_CDR_LEVY,
                "agent": gross_fee * LENDER_AGENT_COMMISSION,
                "guarantee": gross_fee * LENDER_GUARANTEE_LEVY,
            },
            total=gross_fee * LENDER_TOTAL_LEVY,
        )

    def net_lending_fee(
        self,
        shares: int,
        price: float,
        rate: float,
        days: int,
    ) -> float:
        """Net return to lender = Gross − 16% commissions."""
        gross = self.gross_lending_fee(shares, price, rate, days)
        return gross * (1.0 - LENDER_TOTAL_LEVY)

    def borrower_levies(
        self,
        shares: int,
        price: float,
        days: int,
    ) -> FeeBreakdown:
        """
        Borrower-side levies on borrowed value.

        Prorated by duration: rate × D/365 × S × P

        Components ``cdr``, ``agent`` and ``guarantee``; ``total`` is charged at
        the combined rate ``BORROWER_TOTAL_LEVY``.
        """
        value = shares * price
        factor = days / 365

        return FeeBreakdown(
            {
                "cdr": value * BORROWER_CDR_LEVY * factor,
                "agent": value * BORROWER_AGENT_COMMISSION * factor,
                "guarantee": value * BORROWER_GUARANTEE_LEVY * factor,
            },
            total=value * BORROWER_TOTAL_LEVY * factor,
        )

    def total_borrower_cost(
        self,
        shares: int,
        price: float,
        rate: float,
        days: int,
    ) -> FeeBreakdown:
        """
        Total cost to the borrower: the gross lending fee plus the borrower levies.

        Components ``lending_fee`` and ``levies``; ``total`` is their sum. The
        trading fees on the stock legs are not included: the fee engine charges
        them.
        """
        lending = self.gross_lending_fee(shares, price, rate, days)
        levies = self.borrower_levies(shares, price, days)

        return FeeBreakdown({"lending_fee": lending, "levies": levies.total})
