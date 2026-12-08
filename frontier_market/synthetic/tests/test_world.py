"""
Tests for ``frontier_market.synthetic.world``.

End-to-end smoke tests for the top-level ``SyntheticMarket.generate``
factory: verify all components are produced, sized correctly, and
internally consistent.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import date

import pytest


from frontier_market.core.regulatory.board_lots import BoardLotRules, BoardType
from frontier_market.core.regulatory.timeline import Timeline
from frontier_market.synthetic.bank import RateSnapshot
from frontier_market.synthetic.indices import IndexBuildResult
from frontier_market.synthetic.prices import OHLCVBar
from frontier_market.synthetic.securities import SyntheticSecurity
from frontier_market.synthetic.world import (
    MIN_SECURITIES_FOR_FULL_INDEX_SUITE,
    SyntheticMarket,
)


@contextlib.contextmanager
def _capture_records(logger_name: str):
    """Capture records emitted by ``logger_name`` via a handler attached
    directly to that logger.

    Not ``caplog``: caplog captures at the root and relies on
    propagation, so a downstream logging config that disables propagation or
    raises an ancestor's level makes it miss records that are being emitted.
    This attaches a handler directly to the target logger, forces its level,
    and clears the process-global ``logging.disable`` threshold — the one
    switch (``logging.disable(WARNING)``) that suppresses a record before any
    handler runs, and the most likely reason the notice "vanishes" under a
    demo's logging setup. All state is restored on exit.
    """
    records: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger(logger_name)
    handler = _ListHandler()
    prev_level, prev_disabled = logger.level, logger.disabled
    prev_global_disable = logging.root.manager.disable
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    logging.disable(logging.NOTSET)   # lift any global logging.disable(...)
    try:
        yield records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prev_level)
        logger.disabled = prev_disabled
        logging.disable(prev_global_disable)


def _assert_capture_live(records: list, logger_name: str) -> int:
    """Positive control: prove the capture sees this module's output, then
    return the index to assert from.

    An assertion of the form "no notice was logged" is satisfied trivially by a
    logger that receives nothing, so alone it can provide zero coverage. The
    control must be a real emission from the module under test — a canary
    logged directly to ``logger_name`` would not do, because on a WRONG logger
    name the canary lands too (proving only that some handler exists, not that
    it is attached to the logger the module actually emits on).

    Generates a known-noticing world (sub-minute cadence, post-Oct-2019) and
    requires the notice to be captured. Returns ``len(records)`` afterwards so
    the caller asserts its negative over subsequent records only.
    """
    SyntheticMarket.generate(
        seed=1, n_securities=25, n_days=1, start_date=date(2024, 1, 2),
        intraday_bar_interval_seconds=30.0,
    )
    assert any(
        "simulator-cadence notice" in r.getMessage() for r in records
    ), (
        f"log capture on {logger_name!r} never saw a notice the module DOES "
        "emit — the negative assertion would have passed vacuously (is the "
        "logger name derived from the module under test?)"
    )
    return len(records)


@pytest.mark.unit
class TestSyntheticMarketGenerate:

    def test_default_generation_produces_all_components(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=20, daily_only=True)
        assert len(world.securities) == 30
        assert all(isinstance(s, SyntheticSecurity) for s in world.securities)
        assert len(world.prices) == 30
        assert all(len(bars) == 20 for bars in world.prices.values())
        assert set(world.indices.keys()) == {"SYN-20", "SYN-25", "SYN-10", "SYN-ASI"}
        assert all(
            isinstance(r, IndexBuildResult) for r in world.indices.values()
        )
        assert len(world.policy_rates) == 20
        assert all(isinstance(s, RateSnapshot) for s in world.policy_rates)

    def test_n_securities_property(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=10, daily_only=True)
        assert world.n_securities == 30

    def test_n_days_property(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=15, daily_only=True)
        assert world.n_days == 15

    def test_latest_prices_size_matches_securities(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=20, daily_only=True)
        latest = world.latest_prices()
        assert len(latest) == 30
        assert set(latest.keys()) == set(world.ticker_list())

    def test_latest_rate_returns_last_simulated(self):
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=20, daily_only=True)
        assert world.latest_rate() == world.policy_rates[-1].rate


@pytest.mark.unit
class TestSyntheticMarketDeterminism:

    def test_same_seed_produces_identical_world(self):
        a = SyntheticMarket.generate(seed=99, n_securities=30, n_days=15, daily_only=True)
        b = SyntheticMarket.generate(seed=99, n_securities=30, n_days=15, daily_only=True)
        assert a.ticker_list() == b.ticker_list()
        assert a.latest_prices() == b.latest_prices()
        assert a.latest_rate() == b.latest_rate()

    def test_different_seeds_diverge(self):
        a = SyntheticMarket.generate(seed=1, n_securities=30, n_days=15, daily_only=True)
        b = SyntheticMarket.generate(seed=2, n_securities=30, n_days=15, daily_only=True)
        assert a.ticker_list() != b.ticker_list()


@pytest.mark.unit
class TestSyntheticMarketEdgeCases:

    def test_negative_n_securities_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            SyntheticMarket.generate(seed=0, n_securities=-1, n_days=10, daily_only=True)

    def test_indices_require_min_25_securities(self):
        """build_indices=True with under 25 securities -> ValueError."""
        with pytest.raises(ValueError, match=str(MIN_SECURITIES_FOR_FULL_INDEX_SUITE)):
            SyntheticMarket.generate(
                seed=0, n_securities=20, n_days=10, build_indices=True,
            daily_only=True,)

    def test_can_skip_indices(self):
        """build_indices=False should permit small universes."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=10, n_days=10, build_indices=False,
            daily_only=True,)
        assert world.indices == {}
        assert world.n_securities == 10

    def test_can_skip_bank(self):
        """simulate_bank=False -> empty rate path."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=10, simulate_bank=False,
            daily_only=True,)
        assert world.policy_rates == []
        assert world.latest_rate() is None


@pytest.mark.unit
class TestSyntheticMarketIntegration:

    def test_synthetic_securities_validate_under_frontier_market_rules(self):
        """End-to-end: every synthetic security routes correctly through BoardLotRules."""
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=10, daily_only=True)
        rules = BoardLotRules(Timeline.POST_JULY_2025)
        for sec in world.securities:
            value = sec.initial_price * 100
            board = rules.get_board_for_order(sec.ticker, 100, value)
            assert isinstance(board, BoardType)

    def test_simulated_prices_respect_normal_board_limit(self):
        """Daily moves in the simulated tape stay within ±10%."""
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=30, daily_only=True)
        for sec in world.securities:
            prev = sec.initial_price
            for bar in world.prices[sec.ticker]:
                assert 0.9 - 1e-9 <= (bar.close / prev) <= 1.1 + 1e-9
                prev = bar.close

    def test_indices_compute_finite_values_from_initial_prices(self):
        """SYN-20/25/10/ASI all compute finite values from constituent initial prices."""
        world = SyntheticMarket.generate(seed=0, n_securities=30, n_days=10, daily_only=True)
        prices = {s.ticker: s.initial_price for s in world.securities}
        for name, result in world.indices.items():
            value = result.index.compute(prices)
            assert value > 0, f"Index {name} computed non-positive value {value}"


@pytest.mark.unit
class TestSimulatorCadenceNotice:
    """When bar_interval_seconds < 60 and the start date is on or after 1 October
    2019, the generator logs an informational notice citing the exchange's
    direct market access guidelines (sources document, section 2.8). Both
    cadences run; the notice only records the departure from the default.
    """

    # Derived, never hard-coded: the module emits under
    # ``logging.getLogger(__name__)``, so the logger name IS the module's import
    # path — which differs between layouts (``frontier_market.*``
    # here, a bare ``frontier_market.*`` under a downstream bootstrap). A
    # hard-coded name in the other layout is a sibling tree, not an ancestor, so
    # the handler sees nothing: the positive test fails and — worse — the
    # negative tests below pass vacuously. Hence the canary in each of them.
    LOGGER = SyntheticMarket.__module__

    def test_notice_fires_for_sub_minute_post_oct_2019(self):
        with _capture_records(self.LOGGER) as records:
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=1,
                start_date=date(2024, 1, 2),
                intraday_bar_interval_seconds=30.0,
            )
        msgs = [r.getMessage() for r in records]
        assert any(
            "simulator-cadence notice" in m
            and "30.000s" in m
            and "2024-01-02" in m
            for m in msgs
        ), msgs

    def test_notice_silent_at_minute_cadence(self):
        with _capture_records(self.LOGGER) as records:
            # Positive control first: proves the capture sees this module's
            # output, so the negative assertion below cannot pass vacuously.
            mark = _assert_capture_live(records, self.LOGGER)
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=1,
                start_date=date(2024, 1, 2),
                intraday_bar_interval_seconds=60.0,
            )
        assert not any(
            "simulator-cadence notice" in r.getMessage() for r in records[mark:]
        )

    def test_notice_silent_pre_oct_2019(self):
        """Before 1 October 2019 the direct market access guidelines do not
        apply, so a sub-minute cadence is not flagged (no rule to deviate
        from)."""
        with _capture_records(self.LOGGER) as records:
            # Positive control first: proves the capture sees this module's
            # output, so the negative assertion below cannot pass vacuously.
            mark = _assert_capture_live(records, self.LOGGER)
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=1,
                start_date=date(2018, 6, 1),
                intraday_bar_interval_seconds=30.0,
            )
        assert not any(
            "simulator-cadence notice" in r.getMessage() for r in records[mark:]
        )

    def test_notice_silent_when_daily_only(self):
        with _capture_records(self.LOGGER) as records:
            # Positive control first: proves the capture sees this module's
            # output, so the negative assertion below cannot pass vacuously.
            mark = _assert_capture_live(records, self.LOGGER)
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=5,
                start_date=date(2024, 1, 2),
                daily_only=True,
            )
        assert not any(
            "simulator-cadence notice" in r.getMessage() for r in records[mark:]
        )
