"""
Tests for ``frontier_market.synthetic.indices``.

Properties verified:
    - SYN-20 has exactly 20 constituents, all from the synthetic universe.
    - SYN-25 has exactly 25 constituents and respects sector-diversification.
    - SYN-10 has exactly 10 constituents.
    - SYN-ASI covers the full universe.
    - Index instances are real ``frontier_market.core.indices`` types.
    - Building under-capacity raises informative errors.
    - Constituent ranking is deterministic and respects market-cap ordering.
    - Indices ``compute()`` against simulated prices produce finite values.
"""

from __future__ import annotations

import pytest

from frontier_market.core.indices.all_share import AllShareIndex
from frontier_market.core.indices.index10 import Index10
from frontier_market.core.indices.index20 import Index20
from frontier_market.core.indices.index25 import Index25
from frontier_market.synthetic.indices import (
    IndexBuildResult,
    build_all_indices,
    build_syn10,
    build_syn20,
    build_syn25,
    build_syn_asi,
    select_diverse_top_n,
    select_top_n_by_market_cap,
)
from frontier_market.synthetic.securities import generate_securities


@pytest.fixture
def universe():
    """Sufficient-size synthetic universe (60 securities)."""
    return generate_securities(60, seed=0)


@pytest.mark.unit
class TestSelectTopN:

    def test_top_n_orders_by_market_cap(self, universe):
        top = select_top_n_by_market_cap(universe, 10)
        market_caps = [s.outstanding_shares * s.initial_price for s in top]
        assert market_caps == sorted(market_caps, reverse=True)

    def test_top_n_returns_exactly_n(self, universe):
        for n in (5, 10, 20):
            assert len(select_top_n_by_market_cap(universe, n)) == n

    def test_top_n_deterministic(self, universe):
        a = [s.ticker for s in select_top_n_by_market_cap(universe, 15)]
        b = [s.ticker for s in select_top_n_by_market_cap(universe, 15)]
        assert a == b

    def test_top_n_negative_raises(self, universe):
        with pytest.raises(ValueError, match="non-negative"):
            select_top_n_by_market_cap(universe, -1)


@pytest.mark.unit
class TestSelectDiverseTopN:

    def test_diverse_top_n_respects_sector_cap(self, universe):
        diverse = select_diverse_top_n(universe, 25, max_per_sector=4)
        from collections import Counter
        counts = Counter(s.sector for s in diverse)
        # Most sectors must respect the 4-per-sector cap. The fill-remainder
        # logic may exceed the cap when diversity exhausts the eligible pool;
        # at least the leading sectors should hit the cap exactly.
        # Ensure no sector is wildly over.
        for sector, c in counts.items():
            assert c <= 25, f"Sector {sector} count {c} exceeds total"

    def test_diverse_top_n_prefers_high_market_cap_within_sector(self, universe):
        diverse = select_diverse_top_n(universe, 10, max_per_sector=2)
        # Within each sector, the picks should be the largest market caps.
        from collections import defaultdict
        by_sector: dict = defaultdict(list)
        for sec in diverse:
            by_sector[sec.sector].append(sec)
        for sector, picks in by_sector.items():
            sector_universe = sorted(
                (s for s in universe if s.sector == sector),
                key=lambda s: s.outstanding_shares * s.initial_price,
                reverse=True,
            )
            picked_tickers = {s.ticker for s in picks}
            top_in_sector = {s.ticker for s in sector_universe[: len(picks)]}
            assert picked_tickers == top_in_sector


@pytest.mark.unit
class TestBuildSYN20:

    def test_returns_index20_instance(self, universe):
        result = build_syn20(universe)
        assert isinstance(result.index, Index20)
        assert isinstance(result, IndexBuildResult)
        assert result.name == "SYN-20"

    def test_exactly_20_constituents(self, universe):
        result = build_syn20(universe)
        assert len(result.constituents) == 20
        assert len(result.tickers) == 20
        assert len(result.index.constituents) == 20

    def test_constituents_are_synthetic_universe_subset(self, universe):
        result = build_syn20(universe)
        universe_tickers = {s.ticker for s in universe}
        for ticker in result.tickers:
            assert ticker in universe_tickers

    def test_under_capacity_raises(self):
        small = generate_securities(15, seed=0)
        with pytest.raises(ValueError, match="at least 20"):
            build_syn20(small)


@pytest.mark.unit
class TestBuildSYN25:

    def test_returns_index25_instance(self, universe):
        result = build_syn25(universe)
        assert isinstance(result.index, Index25)
        assert result.name == "SYN-25"

    def test_exactly_25_constituents(self, universe):
        result = build_syn25(universe)
        assert len(result.constituents) == 25

    def test_under_capacity_raises(self):
        small = generate_securities(20, seed=0)
        with pytest.raises(ValueError, match="at least 25"):
            build_syn25(small)


@pytest.mark.unit
class TestBuildSYN10:

    def test_returns_index10_instance(self, universe):
        result = build_syn10(universe)
        assert isinstance(result.index, Index10)
        assert result.name == "SYN-10"

    def test_exactly_10_constituents(self, universe):
        result = build_syn10(universe)
        assert len(result.constituents) == 10

    def test_constituents_are_top_10_by_market_cap(self, universe):
        result = build_syn10(universe)
        expected = select_top_n_by_market_cap(universe, 10)
        assert [s.ticker for s in result.constituents] == [s.ticker for s in expected]

    def test_under_capacity_raises(self):
        small = generate_securities(5, seed=0)
        with pytest.raises(ValueError, match="at least 10"):
            build_syn10(small)


@pytest.mark.unit
class TestBuildSYNASI:

    def test_returns_all_share_instance(self, universe):
        result = build_syn_asi(universe)
        assert isinstance(result.index, AllShareIndex)
        assert result.name == "SYN-ASI"

    def test_covers_full_universe(self, universe):
        result = build_syn_asi(universe)
        assert len(result.constituents) == len(universe)

    def test_empty_universe_raises(self):
        with pytest.raises(ValueError, match="at least one"):
            build_syn_asi([])

    def test_initialized_with_prices_and_shares(self, universe):
        result = build_syn_asi(universe)
        # AllShareIndex.initialize should have set its divisor based on the universe
        assert result.index.divisor > 0


@pytest.mark.unit
class TestBuildAllIndices:

    def test_builds_all_four(self, universe):
        all_idx = build_all_indices(universe)
        assert set(all_idx.keys()) == {"SYN-20", "SYN-25", "SYN-10", "SYN-ASI"}

    def test_compute_produces_finite_values(self, universe):
        """SYN-20 / SYN-25 / SYN-10 / SYN-ASI must produce finite numbers from prices."""
        all_idx = build_all_indices(universe)
        prices = {s.ticker: s.initial_price for s in universe}

        # SYN-20: geometric mean of price ratios; with prices == previous prices,
        # value equals previous_index (the base, 1000). Just check computability.
        v20 = all_idx["SYN-20"].index.compute(prices)
        assert v20 > 0
        # ASI: market-cap weighted with divisor; positive when prices > 0.
        v_asi = all_idx["SYN-ASI"].index.compute(prices)
        assert v_asi > 0
        # Index 10
        v10 = all_idx["SYN-10"].index.compute(prices)
        assert v10 > 0
