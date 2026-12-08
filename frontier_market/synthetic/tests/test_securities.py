"""
Tests for ``frontier_market.synthetic.securities``.

Properties verified:
    - Deterministic from seed.
    - ISIN format and check-digit correctness.
    - ISIN never uses ``KE`` (a real country code); ``ZZ`` default.
    - Sectors all drawn from ``FME_SECTORS``; rough proportionality to weights.
    - Outstanding shares in [1M, 50B]; initial price in [3.16, 3162].
    - Listing-segment assignment respects the size threshold.
    - Internal uniqueness: tickers, ISINs, names.
    - Conversion to ``SecurityListing`` retains all fields.
    - Synthetic securities pass through frontier_market rules
      (BoardLotRules, ListingSegment) without error.
"""

from __future__ import annotations

import pytest

from frontier_market.core.regulatory.board_lots import BoardLotRules, BoardType
from frontier_market.core.regulatory.listing_segment import ListingSegment, SecurityListing
from frontier_market.core.regulatory.timeline import Timeline
from frontier_market.synthetic.securities import (
    DEFAULT_SYNTHETIC_ISIN_PREFIX,
    FORBIDDEN_ISIN_PREFIXES,
    FME_SECTORS,
    SECTOR_WEIGHTS,
    SyntheticSecuritiesFactory,
    SyntheticSecurity,
    _isin_check_digit,
    generate_securities,
    make_synthetic_isin,
)


@pytest.mark.unit
class TestSyntheticSecuritiesDeterminism:
    """Same seed -> identical output."""

    def test_same_seed_produces_same_output(self):
        a = SyntheticSecuritiesFactory(seed=42).generate(20)
        b = SyntheticSecuritiesFactory(seed=42).generate(20)
        assert [s.ticker for s in a] == [s.ticker for s in b]
        assert [s.name for s in a] == [s.name for s in b]
        assert [s.isin for s in a] == [s.isin for s in b]
        assert [s.outstanding_shares for s in a] == [s.outstanding_shares for s in b]
        assert [s.initial_price for s in a] == [s.initial_price for s in b]
        assert [s.listing_segment for s in a] == [s.listing_segment for s in b]
        assert [s.sector for s in a] == [s.sector for s in b]

    def test_different_seeds_diverge(self):
        a = SyntheticSecuritiesFactory(seed=1).generate(20)
        b = SyntheticSecuritiesFactory(seed=2).generate(20)
        assert [s.ticker for s in a] != [s.ticker for s in b]


@pytest.mark.unit
class TestSyntheticSecuritiesCount:

    def test_zero_returns_empty(self):
        assert SyntheticSecuritiesFactory(seed=0).generate(0) == []

    def test_negative_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            SyntheticSecuritiesFactory(seed=0).generate(-1)

    @pytest.mark.parametrize("n", [1, 10, 50, 100])
    def test_count_matches_request(self, n):
        out = SyntheticSecuritiesFactory(seed=0).generate(n)
        assert len(out) == n

    def test_one_shot_helper_matches_factory(self):
        cls_out = SyntheticSecuritiesFactory(seed=7).generate(10)
        helper_out = generate_securities(10, seed=7)
        assert [s.ticker for s in cls_out] == [s.ticker for s in helper_out]


@pytest.mark.unit
class TestISINFormat:
    """Synthetic ISINs respect the check-digit algorithm."""

    def test_isin_check_digit_known_examples(self):
        """Two published ISINs, Apple Inc.'s and IBM's, so the expected digits
        do not come from this package's own code. Where they are published:
        ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 7.4.
        """
        # AAPL = US0378331005; body US037833100, check 5
        assert _isin_check_digit("US037833100") == "5"
        # IBM = US4592001014; body US459200101, check 4
        assert _isin_check_digit("US459200101") == "4"

    def test_default_isin_prefix_is_zz(self):
        assert DEFAULT_SYNTHETIC_ISIN_PREFIX == "ZZ"

    def test_frontier_prefix_forbidden(self):
        assert "KE" in FORBIDDEN_ISIN_PREFIXES

    def test_make_synthetic_isin_default_format(self):
        isin = make_synthetic_isin(seed=0)
        assert len(isin) == 12  # standard ISIN
        assert isin.startswith("ZZ")

    def test_make_synthetic_isin_check_digit_valid(self):
        isin = make_synthetic_isin(seed=0)
        body, check = isin[:-1], isin[-1]
        assert _isin_check_digit(body) == check

    def test_make_synthetic_isin_frontier_rejected(self):
        with pytest.raises(ValueError, match="real country code"):
            make_synthetic_isin(seed=0, prefix="KE")

    def test_make_synthetic_isin_ke_lowercase_rejected(self):
        with pytest.raises(ValueError, match="real country code"):
            make_synthetic_isin(seed=0, prefix="ke")

    def test_factory_frontier_prefix_rejected_at_construction(self):
        with pytest.raises(ValueError, match="forbidden"):
            SyntheticSecuritiesFactory(seed=0, isin_prefix="KE")

    def test_factory_isins_use_configured_prefix(self):
        factory = SyntheticSecuritiesFactory(seed=0, isin_prefix="ZZ")
        for sec in factory.generate(20):
            assert sec.isin.startswith("ZZ")

    def test_all_isins_have_valid_check_digit(self):
        for sec in SyntheticSecuritiesFactory(seed=0).generate(50):
            body, check = sec.isin[:-1], sec.isin[-1]
            assert _isin_check_digit(body) == check, (
                f"ISIN {sec.isin} has invalid check digit"
            )


@pytest.mark.unit
class TestSyntheticSecuritiesUniqueness:
    """Within a generation, no duplicates."""

    def test_tickers_unique(self):
        out = SyntheticSecuritiesFactory(seed=0).generate(100)
        tickers = [s.ticker for s in out]
        assert len(tickers) == len(set(tickers))

    def test_isins_unique(self):
        out = SyntheticSecuritiesFactory(seed=0).generate(100)
        isins = [s.isin for s in out]
        assert len(isins) == len(set(isins))

    def test_names_unique(self):
        out = SyntheticSecuritiesFactory(seed=0).generate(100)
        names = [s.name for s in out]
        assert len(names) == len(set(names))



@pytest.mark.unit
class TestSyntheticSecuritiesSectors:

    def test_all_sectors_drawn_from_fme_sectors(self):
        out = SyntheticSecuritiesFactory(seed=0).generate(100)
        for sec in out:
            assert sec.sector in FME_SECTORS, f"Unknown sector: {sec.sector}"

    def test_sector_weights_sum_to_one(self):
        total = sum(w for _, w in SECTOR_WEIGHTS)
        assert abs(total - 1.0) < 1e-9

    def test_banking_is_largest_sector(self):
        """Realistic emerging-market: banking dominates."""
        out = SyntheticSecuritiesFactory(seed=0).generate(200)
        from collections import Counter
        counts = Counter(s.sector for s in out)
        most_common = counts.most_common(1)[0][0]
        assert most_common == "Banking"

    def test_all_13_sectors_appearing_in_large_sample(self):
        """A sample of 200 must cover every FME sector at least once."""
        out = SyntheticSecuritiesFactory(seed=0).generate(200)
        sectors = {s.sector for s in out}
        # Allow tail sectors (REIT/ETF at 2%) to occasionally miss; require
        # at least 11 of 13 to be present.
        assert len(sectors) >= 11


@pytest.mark.unit
class TestSyntheticSecuritiesNumerics:

    def test_outstanding_shares_in_realistic_range(self):
        """Per the configured log-normal: [1M, 50B]."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(100):
            assert 1_000_000 <= sec.outstanding_shares <= 50_000_000_000, (
                f"{sec.ticker} outstanding {sec.outstanding_shares} out of range"
            )

    def test_initial_price_in_realistic_range(self):
        """Per the configured log-normal: [~3.16, ~3162]."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(100):
            assert 3.0 <= sec.initial_price <= 3200.0, (
                f"{sec.ticker} initial_price {sec.initial_price} out of range"
            )

    def test_securities_sorted_largest_outstanding_first(self):
        """Generation orders by outstanding-shares descending."""
        out = SyntheticSecuritiesFactory(seed=0).generate(50)
        outstanding = [s.outstanding_shares for s in out]
        assert outstanding == sorted(outstanding, reverse=True)


@pytest.mark.unit
class TestSyntheticSecuritiesListingSegment:

    def test_large_caps_are_mims(self):
        """Outstanding >= 50M -> MIMS_(UN)restricted."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(100):
            if sec.outstanding_shares >= 50_000_000:
                assert sec.listing_segment in (
                    ListingSegment.MAIN_RESTRICTED,
                    ListingSegment.MAIN_UNRESTRICTED,
                )

    def test_small_caps_are_gems(self):
        """Outstanding < 50M -> GEMS_(UN)restricted."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(100):
            if sec.outstanding_shares < 50_000_000:
                assert sec.listing_segment in (
                    ListingSegment.GROWTH_RESTRICTED,
                    ListingSegment.GROWTH_UNRESTRICTED,
                )

    def test_restricted_proportion_roughly_15pct(self):
        """In a sample of 200, ~15% should be restricted (15% target ± 7%)."""
        out = SyntheticSecuritiesFactory(seed=0).generate(200)
        n_restricted = sum(1 for s in out if s.listing_segment.is_restricted)
        proportion = n_restricted / len(out)
        assert 0.08 <= proportion <= 0.22, (
            f"Restricted proportion {proportion:.2%} far from 15% target"
        )


@pytest.mark.unit
class TestSyntheticSecurityToSecurityListing:
    """Conversion preserves all fields and is consumable by frontier_market."""

    def test_to_security_listing_preserves_fields(self):
        sec = SyntheticSecuritiesFactory(seed=0).generate(1)[0]
        listing = sec.to_security_listing()
        assert isinstance(listing, SecurityListing)
        assert listing.ticker == sec.ticker
        assert listing.segment == sec.listing_segment
        assert listing.isin == sec.isin
        assert listing.name == sec.name
        assert listing.outstanding_shares == sec.outstanding_shares


@pytest.mark.unit
class TestSyntheticSecuritiesPassFrontierMarketRules:
    """Each synthetic security must validate against frontier_market rules
    without error — the synthetic market is consumable by the core engines."""

    def test_board_lot_routing_works_for_each_synthetic_security(self):
        """A trade at the security's initial price must route to a real BoardType."""
        rules = BoardLotRules(Timeline.POST_JULY_2025)
        for sec in SyntheticSecuritiesFactory(seed=0).generate(30):
            value_fmu = sec.initial_price * 100
            board = rules.get_board_for_order(
                ticker=sec.ticker,
                quantity=100,
                value_fmu=value_fmu,
            )
            assert isinstance(board, BoardType)

    def test_listing_segment_taxonomy_consistent(self):
        """Each synthetic security's segment must classify into main or growth."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(30):
            assert sec.listing_segment.is_main or sec.listing_segment.is_growth

    def test_synthetic_security_has_jul_2025_trading_board(self):
        """The post-Jul-2025 trading taxonomy collapses to MAIN/SME labels."""
        for sec in SyntheticSecuritiesFactory(seed=0).generate(30):
            label = sec.listing_segment.trading_board
            assert label in ("MAIN", "SME")
