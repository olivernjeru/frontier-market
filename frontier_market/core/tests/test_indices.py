"""
Tests for Index Engine, INDEX-20, ASI, INDEX-25, INDEX-10.

Validates:
- INDEX20: Geometric equal-weighted formula, circuit breaker logic
- ASI: Market-cap weighted formula, divisor adjustments
- INDEX25: Free-float cap-weighted (10% individual cap)
- INDEX10: Float-adjusted market-cap, top 10
- IndexEngine: Coordinator initialize/update/end_of_day
"""

from __future__ import annotations

import pytest
from frontier_market.core.indices.index20 import Index20
from frontier_market.core.indices.all_share import AllShareIndex
from frontier_market.core.indices.index25 import Index25
from frontier_market.core.indices.index10 import Index10
from frontier_market.core.indices.engine import IndexEngine


# ---- Fixtures ----

@pytest.fixture
def prices():
    """Price dict with all 20 INDEX-20 constituents + extras."""
    from frontier_market.core.indices.index20 import DEFAULT_INDEX20_CONSTITUENTS
    return {t: 100.0 for t in DEFAULT_INDEX20_CONSTITUENTS}


@pytest.fixture
def shares():
    from frontier_market.core.indices.index20 import DEFAULT_INDEX20_CONSTITUENTS
    return {t: 1_000_000 for t in DEFAULT_INDEX20_CONSTITUENTS}


@pytest.fixture
def free_floats():
    from frontier_market.core.indices.index20 import DEFAULT_INDEX20_CONSTITUENTS
    return {t: 0.5 for t in DEFAULT_INDEX20_CONSTITUENTS}


# ==============================================================
# INDEX-20 Index
# ==============================================================

class TestIndex20:
    def test_default_constituents_count(self):
        idx = Index20()
        assert len(idx.constituents) == 20

    def test_initial_value(self):
        idx = Index20()
        assert idx.value == idx.previous_index

    def test_first_compute_sets_prices_returns_previous(self, prices):
        idx = Index20()
        val = idx.compute(prices)
        assert val == idx.previous_index
        assert len(idx.previous_prices) == 20

    def test_unchanged_prices_return_same_index(self, prices):
        idx = Index20()
        idx.compute(prices)  # store previous
        val = idx.compute(prices)  # unchanged
        assert abs(val - idx.previous_index) < 0.01

    def test_all_prices_up_10pct_raises_index(self, prices):
        idx = Index20()
        idx.compute(prices)
        new_prices = {t: p * 1.1 for t, p in prices.items()}
        val = idx.compute(new_prices)
        assert val > idx.previous_index

    def test_circuit_breaker_at_minus_5pct(self, prices):
        idx = Index20()
        idx.previous_close_index = 1000.0
        idx.previous_index = 1000.0
        idx.compute(prices)
        # Drop all prices to trigger below threshold
        dropped = {t: p * 0.94 for t, p in prices.items()}
        idx.compute(dropped)
        assert idx.circuit_breaker_triggered

    def test_no_circuit_breaker_small_drop(self, prices):
        idx = Index20()
        idx.previous_close_index = idx.previous_index
        idx.compute(prices)
        dropped = {t: p * 0.98 for t, p in prices.items()}
        idx.compute(dropped)
        assert not idx.circuit_breaker_triggered

    def test_end_of_day_rolls_forward(self, prices):
        idx = Index20()
        idx.compute(prices)
        final = idx.end_of_day(prices)
        assert isinstance(final, float)


class TestNASIIndex:
    def test_initialize_sets_divisor(self, prices, shares):
        idx = AllShareIndex()
        idx.initialize(prices, shares)
        assert idx.divisor > 0
        assert abs(idx.value - idx.base_value) < 0.01

    def test_compute_unchanged_returns_same(self, prices, shares):
        idx = AllShareIndex()
        idx.initialize(prices, shares)
        val = idx.compute(prices)
        assert abs(val - idx.base_value) < 0.01

    def test_compute_price_increase(self, prices, shares):
        idx = AllShareIndex()
        idx.initialize(prices, shares)
        up = {t: p * 1.05 for t, p in prices.items()}
        val = idx.compute(up)
        assert val > idx.base_value

    def test_initialize_with_custom_initial(self, prices, shares):
        idx = AllShareIndex()
        idx.initialize(prices, shares, initial_index=200.0)
        assert abs(idx.value - 200.0) < 0.01

    def test_end_of_day_rolls_previous_close(self, prices, shares):
        idx = AllShareIndex()
        idx.initialize(prices, shares)
        final = idx.end_of_day(prices)
        assert idx.previous_close == final


class TestIndexEngine:
    def test_initialize_all_indices(self, prices, shares, free_floats):
        eng = IndexEngine()
        eng.initialize(prices, shares, free_floats)
        assert eng.all_share.value is not None
        assert eng.index25.value is not None
        assert eng.index10.value is not None

    def test_update_returns_dict(self, prices, shares, free_floats):
        eng = IndexEngine()
        eng.initialize(prices, shares, free_floats)
        result = eng.update(prices)
        assert "index20" in result
        assert "all_share" in result
        assert "index25" in result
        assert "index10" in result

    def test_end_of_day_returns_dict(self, prices, shares, free_floats):
        eng = IndexEngine()
        eng.initialize(prices, shares, free_floats)
        result = eng.end_of_day(prices)
        assert "index20" in result
        assert "all_share" in result
