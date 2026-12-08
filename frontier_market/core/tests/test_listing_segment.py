"""
Tests for FME Listing Segments.

Validates:
- ListingSegment enum members and properties
- is_main / is_growth classification
- is_restricted / allows_foreign_investors_unrestricted
- description property
- trading_board property (post-July 2025 consolidation)
- SecurityListing dataclass
- has_foreign_cap logic
- pct_of_outstanding calculation
"""

from __future__ import annotations

import pytest
from frontier_market.core.regulatory.listing_segment import ListingSegment, SecurityListing


class TestListingSegment:
    def test_four_segments_exist(self):
        assert len(ListingSegment) == 4

    @pytest.mark.parametrize("seg", [ListingSegment.MAIN_RESTRICTED, ListingSegment.MAIN_UNRESTRICTED])
    def test_mims_segments_are_mims(self, seg):
        assert seg.is_main
        assert not seg.is_growth

    @pytest.mark.parametrize("seg", [ListingSegment.GROWTH_RESTRICTED, ListingSegment.GROWTH_UNRESTRICTED])
    def test_gems_segments_are_gems(self, seg):
        assert seg.is_growth
        assert not seg.is_main

    @pytest.mark.parametrize("seg", [ListingSegment.MAIN_RESTRICTED, ListingSegment.GROWTH_RESTRICTED])
    def test_restricted_segments(self, seg):
        assert seg.is_restricted
        assert not seg.allows_foreign_investors_unrestricted

    @pytest.mark.parametrize("seg", [ListingSegment.MAIN_UNRESTRICTED, ListingSegment.GROWTH_UNRESTRICTED])
    def test_unrestricted_segments(self, seg):
        assert not seg.is_restricted
        assert seg.allows_foreign_investors_unrestricted

    def test_description_not_empty(self):
        for seg in ListingSegment:
            assert len(seg.description) > 0

    def test_trading_board_mims(self):
        assert ListingSegment.MAIN_RESTRICTED.trading_board == "MAIN"
        assert ListingSegment.MAIN_UNRESTRICTED.trading_board == "MAIN"

    def test_trading_board_gems(self):
        assert ListingSegment.GROWTH_RESTRICTED.trading_board == "SME"
        assert ListingSegment.GROWTH_UNRESTRICTED.trading_board == "SME"

    def test_value_strings(self):
        assert ListingSegment.MAIN_RESTRICTED.value == "MAIN_RESTRICTED"
        assert ListingSegment.GROWTH_UNRESTRICTED.value == "GROWTH_UNRESTRICTED"


class TestSecurityListing:
    @pytest.fixture
    def listing(self):
        return SecurityListing(
            ticker="KIBE",
            segment=ListingSegment.MAIN_RESTRICTED,
            isin="ZZ0000000001",
            name="Synthetic Co KIBE",
            outstanding_shares=3_200_000_000,
            foreign_ownership_cap=0.75,
        )

    def test_basic_attributes(self, listing):
        assert listing.ticker == "KIBE"
        assert listing.segment == ListingSegment.MAIN_RESTRICTED
        assert listing.outstanding_shares == 3_200_000_000

    def test_has_foreign_cap_restricted_with_cap(self, listing):
        assert listing.has_foreign_cap

    def test_has_foreign_cap_unrestricted(self):
        sec = SecurityListing(
            ticker="MZIM",
            segment=ListingSegment.MAIN_UNRESTRICTED,
            foreign_ownership_cap=0.75,
        )
        assert not sec.has_foreign_cap

    def test_has_foreign_cap_restricted_no_cap(self):
        sec = SecurityListing(
            ticker="ABC",
            segment=ListingSegment.MAIN_RESTRICTED,
        )
        assert not sec.has_foreign_cap  # cap is None

    def test_pct_of_outstanding(self, listing):
        pct = listing.pct_of_outstanding(320_000_000)
        assert abs(pct - 0.1) < 1e-9

    def test_pct_of_outstanding_zero_shares(self):
        sec = SecurityListing(ticker="X", segment=ListingSegment.MAIN_RESTRICTED, outstanding_shares=0)
        assert sec.pct_of_outstanding(100) == 0.0

    def test_defaults(self):
        sec = SecurityListing(ticker="X", segment=ListingSegment.MAIN_RESTRICTED)
        assert sec.isin is None
        assert sec.name is None
        assert sec.outstanding_shares == 0
        assert not sec.is_newly_listed
        assert not sec.is_suspended
        assert sec.foreign_ownership_cap is None
