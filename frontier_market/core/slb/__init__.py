"""
Securities Lending & Borrowing (SLB) module.
=============================================

Implements the CDR's centrally cleared, screen-based lending model and the
regulator's short-selling rules (sources document, section 4).

Key features:
- CDR as central counterparty via novation
- Each request names its SLB agent (a CDA) and client
- Eligible securities: Index 20 constituents only
- 110% collateral (100% + 10% margin)
- Automatic matching: borrowers by highest rate, lenders by lowest rate
"""

from .core import (
    SLBRequest,
    SLBRequestSide,
    SLBTransaction,
    SLBTransactionStatus,
)
from .collateral import CollateralManager
from .matching import SLBMatchingEngine
from .short_selling import ShortSellingManager, ShortPosition
from .fees import SLBFeeCalculator
from .market import SLBMarket, SHORT_SELLING_EFFECTIVE_DATE

__all__ = [
    "SLBRequest",
    "SLBRequestSide",
    "SLBTransaction",
    "SLBTransactionStatus",
    "CollateralManager",
    "SLBMatchingEngine",
    "ShortSellingManager",
    "ShortPosition",
    "SLBFeeCalculator",
    "SLBMarket",
    "SHORT_SELLING_EFFECTIVE_DATE",
]
