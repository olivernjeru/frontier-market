"""
Tests for ``frontier_market.synthetic.tickers``.

Properties verified:
    - Deterministic from seed (same seed -> identical output).
    - Internal uniqueness within a single generation.
    - 4-letter format for the curated pool; ``XS`` + 2-letter suffix for fallback.
    - Curated pool exhaustion -> procedural fallback engages.
    - Reset semantics: same generator instance can re-emit same set after reset.
    - Invalid configurations rejected (bad prefix, negative n).
    - n=0 returns empty list.
"""

from __future__ import annotations

import pytest

from frontier_market.synthetic.tickers import (
    TickerGenerator,
    generate_tickers,
)


@pytest.mark.unit
class TestTickerGeneratorDeterminism:
    """Same seed -> same ticker sequence, regardless of platform."""

    def test_same_seed_produces_same_output(self):
        a = TickerGenerator(seed=42).generate(50)
        b = TickerGenerator(seed=42).generate(50)
        assert a == b

    def test_different_seeds_produce_different_output(self):
        a = TickerGenerator(seed=1).generate(20)
        b = TickerGenerator(seed=2).generate(20)
        assert a != b

    def test_one_shot_helper_matches_class_output(self):
        cls_out = TickerGenerator(seed=7).generate(15)
        helper_out = generate_tickers(15, seed=7)
        assert cls_out == helper_out


@pytest.mark.unit
class TestTickerGeneratorCorrectness:
    """Output respects all invariants."""

    def test_internal_uniqueness(self):
        tickers = TickerGenerator(seed=0).generate(100)
        assert len(tickers) == len(set(tickers))

    def test_count_matches_request(self):
        for n in (0, 1, 5, 50, 100):
            tickers = TickerGenerator(seed=0).generate(n)
            assert len(tickers) == n

    def test_curated_tickers_are_4_chars(self):
        gen = TickerGenerator(seed=0)
        pool_size = gen.curated_pool_size()
        # Take only from the curated pool
        curated_subset = gen.generate(min(pool_size, 30))
        for t in curated_subset:
            assert len(t) == 4, f"Curated ticker {t} should be 4 chars"
            assert t.isupper(), f"Curated ticker {t} should be uppercase"

    def test_curated_pool_size_positive(self):
        # Must have a meaningful curated vocabulary
        assert TickerGenerator(seed=0).curated_pool_size() >= 100


@pytest.mark.unit
class TestTickerGeneratorFallback:
    """When curated pool is drained, procedural fallback engages."""

    def test_request_exceeding_curated_pool_engages_fallback(self):
        gen = TickerGenerator(seed=0)
        pool = gen.curated_pool_size()
        n_request = pool + 50
        out = gen.generate(n_request)
        assert len(out) == n_request

    def test_fallback_tickers_use_configured_prefix(self):
        gen = TickerGenerator(seed=0, fallback_prefix="XS")
        pool = gen.curated_pool_size()
        out = gen.generate(pool + 30)
        # The last 30 should all start with "XS"
        fallback_section = out[pool:]
        for t in fallback_section:
            assert t.startswith("XS"), f"Fallback {t} should start with XS"
            assert len(t) == 4

    def test_fallback_extends_the_curated_pool_without_repeats(self):
        gen = TickerGenerator(seed=0)
        pool = gen.curated_pool_size()
        out = gen.generate(pool + 50)
        assert len(out) == pool + 50 == len(set(out))


@pytest.mark.unit
class TestTickerGeneratorReset:
    """reset() lets the same instance re-emit the same set."""

    def test_reset_replays_same_sequence(self):
        gen = TickerGenerator(seed=0)
        a = gen.generate(20)
        gen.reset()
        b = gen.generate(20)
        assert a == b


@pytest.mark.unit
class TestTickerGeneratorErrors:
    """Invalid configurations raise informative errors."""

    def test_negative_n_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            TickerGenerator(seed=0).generate(-1)

    def test_invalid_fallback_prefix_length_raises(self):
        with pytest.raises(ValueError, match="2 alphabetic"):
            TickerGenerator(seed=0, fallback_prefix="X")
        with pytest.raises(ValueError, match="2 alphabetic"):
            TickerGenerator(seed=0, fallback_prefix="XYZ")

    def test_invalid_fallback_prefix_non_alpha_raises(self):
        with pytest.raises(ValueError, match="2 alphabetic"):
            TickerGenerator(seed=0, fallback_prefix="X1")


@pytest.mark.unit
class TestTickerGeneratorCrossSeed:
    """Different seeds with same n -> different outputs but identical invariants."""

    def test_multiple_seeds_all_safe(self):
        for seed in (0, 1, 42, 999, 12345):
            tickers = TickerGenerator(seed=seed).generate(80)
            assert len(tickers) == 80
            assert len(set(tickers)) == 80
