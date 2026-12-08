"""Performance regression tests for synthetic-world generation + persistence.

These tests use stdlib ``time.perf_counter()`` with **time-budget
assertions** rather than pytest-benchmark, to keep dependencies
minimal. Budgets are loose so machine-to-machine
variance doesn't produce false positives — they catch order-of-
magnitude regressions, not micro-tuning.

All tests are marked ``slow`` so the fast suite stays fast; run them
explicitly with::

    pytest -m slow frontier_market/synthetic/tests/test_performance.py
"""

from __future__ import annotations

import time

import pytest

from frontier_market.synthetic.batch import generate_multi_seed_universes
from frontier_market.synthetic.persistence import (
    load_market,
    save_market,
)
from frontier_market.synthetic.world import SyntheticMarket


pytestmark = pytest.mark.slow


# Time budgets (seconds). Loose by design.
BUDGET_DAILY_SMALL = 5.0          # 30 securities × 30 days, daily-only
BUDGET_INTRADAY_SMALL = 30.0       # 25 securities × 3 days, intraday 60s
BUDGET_JSON_SAVE_LOAD = 5.0       # daily-only round-trip
BUDGET_PARQUET_SAVE_LOAD = 10.0   # daily-only round-trip
BUDGET_BATCH_10_WORLDS = 30.0     # 10 daily-only worlds × 30×30


# ---------------------------------------------------------------------------
# Generation timing
# ---------------------------------------------------------------------------


class TestGenerationBudgets:
    def test_daily_only_world_under_budget(self):
        t0 = time.perf_counter()
        SyntheticMarket.generate(
            seed=1, n_securities=30, n_days=30, daily_only=True,
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < BUDGET_DAILY_SMALL, (
            f"Daily-only generation took {elapsed:.2f}s, budget {BUDGET_DAILY_SMALL}s"
        )

    def test_intraday_world_under_budget(self):
        t0 = time.perf_counter()
        SyntheticMarket.generate(
            seed=1, n_securities=25, n_days=3,
            intraday_bar_interval_seconds=60.0,
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < BUDGET_INTRADAY_SMALL, (
            f"Intraday generation took {elapsed:.2f}s, budget {BUDGET_INTRADAY_SMALL}s"
        )

    def test_batch_10_worlds_under_budget(self):
        t0 = time.perf_counter()
        worlds = generate_multi_seed_universes(
            seeds=list(range(1, 11)),
            n_securities=30, n_days=30, daily_only=True,
        )
        elapsed = time.perf_counter() - t0
        assert len(worlds) == 10
        assert elapsed < BUDGET_BATCH_10_WORLDS, (
            f"Batch of 10 worlds took {elapsed:.2f}s, budget {BUDGET_BATCH_10_WORLDS}s"
        )


# ---------------------------------------------------------------------------
# Persistence timing
# ---------------------------------------------------------------------------


# Class-scoped, one instance per test class, and defined at module level: pytest
# 9.1 deprecates class-scoped fixtures written as instance methods, and pytest 10
# removes them (seen in the release gate).
@pytest.fixture(scope="class")
def world():
    return SyntheticMarket.generate(
        seed=1, n_securities=30, n_days=30, daily_only=True,
    )


class TestPersistenceBudgets:
    def test_json_round_trip_under_budget(self, world, tmp_path_factory):
        path = tmp_path_factory.mktemp("perf") / "world.json"
        t0 = time.perf_counter()
        save_market(world, path, format="json")
        load_market(path)
        elapsed = time.perf_counter() - t0
        assert elapsed < BUDGET_JSON_SAVE_LOAD

    def test_parquet_round_trip_under_budget(self, world, tmp_path_factory):
        pytest.importorskip("pyarrow")  # the optional "parquet" extra
        path = tmp_path_factory.mktemp("perf") / "world.pq"
        t0 = time.perf_counter()
        save_market(world, path, format="parquet")
        load_market(path)
        elapsed = time.perf_counter() - t0
        assert elapsed < BUDGET_PARQUET_SAVE_LOAD


# ---------------------------------------------------------------------------
# Diagnostic — non-asserting; printed for inspection when run with -s
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_print_timings_for_diagnosis(capsys):
    """Diagnostic only: print actual timings so a regression can be
    triaged. Always passes."""
    measurements = {}

    t0 = time.perf_counter()
    SyntheticMarket.generate(
        seed=1, n_securities=30, n_days=30, daily_only=True,
    )
    measurements["daily_30x30"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    SyntheticMarket.generate(
        seed=1, n_securities=25, n_days=3,
        intraday_bar_interval_seconds=60.0,
    )
    measurements["intraday_25x3_60s"] = time.perf_counter() - t0

    with capsys.disabled():
        print("\n[perf] synthetic-world generation timings:")
        for k, v in measurements.items():
            print(f"  {k:24s} {v:.3f}s")
