"""
SLB Core Types
==============

Base data structures for the Securities Lending & Borrowing system.

CDR model: centrally cleared, screen-based lending with novation;
transactions are irrevocable once matched.

Eligible securities: INDEX-20 constituents only.
Minimum quantity: 100 shares.
Loan duration: 1-365 days.

The sources document (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 4)
gives the depository rules these follow.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum, auto
from typing import Optional


# --- Enums ---

class SLBRequestSide(Enum):
    BORROW = auto()
    LEND = auto()


class SLBTransactionStatus(Enum):
    ACTIVE = auto()
    SETTLED = auto()
    RECALLED = auto()
    EARLY_RETURN = auto()
    WOUND_UP = auto()
    FAILED = auto()


# Operational parameters
MIN_SLB_QUANTITY = 100    # FME design parameter

# Fallback trade date when a driver does not inject one (see
# ``SLBMatchingEngine.current_date``). Never ``date.today()``: a wall-clock
# default makes the same seed produce different loan dates on different days
# and stamps a historical study's borrows with the present. Chosen to match the
# ``DEFAULT_FEE_DATE`` convention in ``frictions/fees.py`` -- SLB has been
# permitted on the exchange since 29 December 2017, so this sits inside the regime that
# allows the transaction at all.
DEFAULT_SLB_DATE = date(2022, 8, 12)
# --- Loan tenor and collateral ---------------------------------------------
#
# Sourcing (sources document, section 4):
#
#   COLLATERAL_RATIO 1.10 -- the depository's collateral and margin: the
#     borrower posts 110 % of the borrowed value, above the regulations'
#     minimum of 100 %, and the excess absorbs adverse price moves between
#     loan and collateral.
#
#   MIN/MAX_LOAN_DAYS -- the depository's loan term, 1 to 365 days.
MIN_LOAN_DAYS = 1
MAX_LOAN_DAYS = 365
COLLATERAL_RATIO = 1.10    # 100% + 10% margin (see sourcing note above)


# --- Data Structures ---

@dataclass
class SLBRequest:
    """
    A borrowing or lending request submitted through an SLB Agent.

    Attributes:
        request_id: Unique identifier
        agent_id: SLB Agent submitting the request
        client_id: Underlying client (or agent's own-account)
        side: BORROW or LEND
        ticker: Security (must be INDEX-20 constituent)
        quantity: Number of shares (≥100)
        fee_rate: Annualized lending fee rate (% expressed as decimal, e.g., 0.02 for 2%)
        duration_days: Requested loan duration in days
        allow_multiple: Whether partial fills from multiple counterparties allowed
        expiry_date: Request expiry (default: same day if not specified)
        created_at: Timestamp of submission
        is_active: Whether request is still available for matching
    """

    request_id: str
    agent_id: str
    client_id: str
    side: SLBRequestSide
    ticker: str
    quantity: int
    fee_rate: float
    duration_days: int
    allow_multiple: bool = True
    expiry_date: Optional[date] = None
    created_at: Optional[datetime] = None
    is_active: bool = True

    # Remaining quantity after partial matches
    remaining_quantity: int = 0

    def __post_init__(self) -> None:
        if self.remaining_quantity == 0:
            self.remaining_quantity = self.quantity
        if self.quantity < MIN_SLB_QUANTITY:
            raise ValueError(
                f"SLB quantity {self.quantity} below minimum {MIN_SLB_QUANTITY}"
            )
        if self.duration_days < MIN_LOAN_DAYS or self.duration_days > MAX_LOAN_DAYS:
            raise ValueError(
                f"Duration {self.duration_days} outside {MIN_LOAN_DAYS}-{MAX_LOAN_DAYS} range"
            )
        if self.fee_rate < 0:
            raise ValueError("Fee rate must be non-negative")


@dataclass
class SLBTransaction:
    """
    A matched SLB transaction (irrevocable).

    Created when a borrow request matches a lend request.
    CDR becomes the central counterparty via novation.

    Attributes:
        transaction_id: Unique reference
        borrower_agent_id: Borrowing SLB Agent
        lender_agent_id: Lending SLB Agent
        borrower_client_id: Borrower's client
        lender_client_id: Lender's client
        ticker: Security lent
        quantity: Number of shares
        agreed_rate: Agreed lending fee rate (annualized decimal)
        start_date: Loan commencement date
        return_date: Original return date
        status: Current transaction status
    """

    transaction_id: str
    borrower_agent_id: str
    lender_agent_id: str
    borrower_client_id: str
    lender_client_id: str
    ticker: str
    quantity: int
    agreed_rate: float
    start_date: date
    return_date: date
    status: SLBTransactionStatus = SLBTransactionStatus.ACTIVE

    # Adjusted quantity (may change due to corporate actions)
    adjusted_quantity: Optional[int] = None

    # Accrued manufactured dividends owed by borrower

