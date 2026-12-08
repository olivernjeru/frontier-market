"""
FME Listing Segments
====================

Defines the listing segments (market boards) of R2025 Rule 6.2, the trading
rules FME follows (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 2.7).

The FME operates four *listing segments* (called "market boards" in the
rules), each of which has its own set of *trading boards* (Normal, Odd
Lots, Block Trade, etc.):

    Main Restricted
    Main Unrestricted
    Growth/SME Restricted
    Growth/SME Unrestricted

The restricted and unrestricted labels follow the rulebook's boards. FME
enforces no foreign-ownership cap on either (sources document, section
2.7); ``allows_foreign_investors_unrestricted`` reports the label only.
Every security is listed on exactly one segment.

Usage:
------
>>> from frontier_market.core.regulatory.listing_segment import ListingSegment
>>> seg = ListingSegment.MAIN_UNRESTRICTED
>>> seg.allows_foreign_investors_unrestricted
True
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass
from typing import Optional


class ListingSegment(Enum):
    """
    FME listing segments.

    Each security is placed in exactly one segment at listing time.
    The segment determines foreign-investor access and some
    regulatory requirements (e.g. minimum free-float).
    """

    MAIN_RESTRICTED = "MAIN_RESTRICTED"
    MAIN_UNRESTRICTED = "MAIN_UNRESTRICTED"
    GROWTH_RESTRICTED = "GROWTH_RESTRICTED"       # a.k.a. SME Restricted
    GROWTH_UNRESTRICTED = "GROWTH_UNRESTRICTED"   # a.k.a. SME Unrestricted

    # ---- convenience aliases ----

    @property
    def is_main(self) -> bool:
        """Whether this is a main-market segment."""
        return self in (
            ListingSegment.MAIN_RESTRICTED,
            ListingSegment.MAIN_UNRESTRICTED,
        )

    @property
    def is_growth(self) -> bool:
        """Whether this is a growth-market (SME) segment."""
        return self in (
            ListingSegment.GROWTH_RESTRICTED,
            ListingSegment.GROWTH_UNRESTRICTED,
        )

    @property
    def is_restricted(self) -> bool:
        """Whether this segment restricts foreign ownership."""
        return self in (
            ListingSegment.MAIN_RESTRICTED,
            ListingSegment.GROWTH_RESTRICTED,
        )

    @property
    def allows_foreign_investors_unrestricted(self) -> bool:
        """Whether foreign investors face NO aggregate cap."""
        return not self.is_restricted

    @property
    def description(self) -> str:
        """Human-readable label."""
        descs = {
            ListingSegment.MAIN_RESTRICTED: "Main Market — Restricted",
            ListingSegment.MAIN_UNRESTRICTED: "Main Market — Unrestricted",
            ListingSegment.GROWTH_RESTRICTED: "Growth Market — Restricted",
            ListingSegment.GROWTH_UNRESTRICTED: "Growth Market — Unrestricted",
        }
        return descs[self]

    @property
    def trading_board(self) -> str:
        """
        Post-July 2025 trading board name.

        The listing taxonomy (main/growth) remains for eligibility; the
        trading taxonomy consolidates to the Main Board and the SME Board.
        """
        if self.is_growth:
            return "SME"
        return "MAIN"


@dataclass
class SecurityListing:
    """
    Represents a security's listing attributes on the FME.

    These are properties of the security itself—not of any individual
    order or trade.
    """

    ticker: str
    segment: ListingSegment
    isin: Optional[str] = None
    name: Optional[str] = None
    outstanding_shares: int = 0
    is_newly_listed: bool = False # — no price limits day-1
    is_suspended: bool = False
    foreign_ownership_cap: Optional[float] = None  # e.g. 0.75 for 75%

    @property
    def has_foreign_cap(self) -> bool:
        """Whether foreign ownership is capped."""
        return self.segment.is_restricted and self.foreign_ownership_cap is not None

    def pct_of_outstanding(self, quantity: int) -> float:
        """Return *quantity* as a fraction of outstanding shares."""
        if self.outstanding_shares <= 0:
            return 0.0
        return quantity / self.outstanding_shares
