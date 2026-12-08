"""
Tests for ``frontier_market.synthetic.batch``.
"""

from __future__ import annotations

import pytest

from frontier_market.synthetic.batch import (
    generate_multi_seed_universes,
    generate_multi_seed_universes_parallel,
    stack_latest_prices,
)


@pytest.mark.unit
class TestGenerateMultiSeedUniversesSequential:

    def test_returns_one_world_per_seed(self):
        worlds = generate_multi_seed_universes(
            seeds=[1, 2, 3], n_securities=30, n_days=20,
            daily_only=True,)
        assert len(worlds) == 3

    def test_seed_order_preserved(self):
        worlds = generate_multi_seed_universes(
            seeds=[7, 3, 11], n_securities=30, n_days=20,
            daily_only=True,)
        assert [w.seed for w in worlds] == [7, 3, 11]

    def test_empty_seeds_returns_empty(self):
        assert generate_multi_seed_universes(
            seeds=[], n_securities=30, n_days=20,
            daily_only=True,) == []

    def test_duplicate_seeds_rejected(self):
        with pytest.raises(ValueError, match="Duplicate seeds"):
            generate_multi_seed_universes(
                seeds=[1, 2, 1], n_securities=30, n_days=20,
            daily_only=True,)

    def test_each_world_independent_per_seed(self):
        a, b = generate_multi_seed_universes(
            seeds=[1, 2], n_securities=30, n_days=20,
            daily_only=True,)
        assert a.ticker_list() != b.ticker_list()

    def test_kwargs_forwarded(self):
        """flight_pressure_beta forwards through kwargs."""
        worlds = generate_multi_seed_universes(
            seeds=[1, 2], n_securities=30, n_days=10,
            flight_pressure_beta=0.5, simulate_bank=True,
            daily_only=True,)
        assert all(w.policy_rates for w in worlds)


@pytest.mark.unit
class TestGenerateMultiSeedUniversesParallel:

    def test_thread_pool_matches_sequential(self):
        seq = generate_multi_seed_universes(
            seeds=[1, 2, 3], n_securities=30, n_days=20,
            daily_only=True,)
        par = generate_multi_seed_universes_parallel(
            seeds=[1, 2, 3], n_securities=30, n_days=20,
            max_workers=2, use_processes=False,
            daily_only=True,)
        assert [w.ticker_list() for w in seq] == [w.ticker_list() for w in par]
        assert [w.latest_prices() for w in seq] == [w.latest_prices() for w in par]

    @pytest.mark.slow
    def test_process_pool_matches_sequential(self):
        """The process path runs and matches the sequential one.

        ``ProcessPoolExecutor`` pickles the callable to reach a worker, so the
        worker must be a module-level function: a closure raises ``AttributeError:
        Can't pickle local object``. Threads pickle nothing, so only this test
        covers the process path. Marked ``slow`` because spawning interpreters
        costs seconds, not milliseconds.
        """
        seq = generate_multi_seed_universes(
            seeds=[1, 2, 3], n_securities=30, n_days=20,
            daily_only=True,)
        par = generate_multi_seed_universes_parallel(
            seeds=[1, 2, 3], n_securities=30, n_days=20,
            max_workers=2, use_processes=True,
            daily_only=True,)
        # Determinism must survive the process boundary, not just the call.
        assert [w.ticker_list() for w in seq] == [w.ticker_list() for w in par]
        assert [w.latest_prices() for w in seq] == [w.latest_prices() for w in par]
        # And order must follow `seeds`, not completion order.
        assert [w.seed for w in par] == [1, 2, 3]

    def test_empty_seeds_returns_empty_in_parallel(self):
        assert generate_multi_seed_universes_parallel(
            seeds=[], n_securities=30, n_days=20, max_workers=2,
            daily_only=True,) == []

    def test_duplicate_seeds_rejected_in_parallel(self):
        with pytest.raises(ValueError, match="Duplicate seeds"):
            generate_multi_seed_universes_parallel(
                seeds=[1, 1], n_securities=30, n_days=20, max_workers=2,
            daily_only=True,)

    def test_invalid_max_workers_rejected(self):
        with pytest.raises(ValueError, match="max_workers"):
            generate_multi_seed_universes_parallel(
                seeds=[1], n_securities=30, n_days=20, max_workers=0,
            daily_only=True,)


@pytest.mark.unit
class TestStackLatestPrices:

    def test_returns_list_of_dicts(self):
        worlds = generate_multi_seed_universes(
            seeds=[1, 2], n_securities=30, n_days=10,
            daily_only=True,)
        stacked = stack_latest_prices(worlds)
        assert len(stacked) == 2
        assert all(isinstance(d, dict) for d in stacked)
        # Each dict has one entry per ticker
        assert all(len(d) == 30 for d in stacked)
