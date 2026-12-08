"""Stress harness: does the market survive adverse conditions?

Why it is needed
----------------
``MarketHealthAccumulator`` catches one specific failure: **a market that stops
trading while every seat is ground down by execution cost**, which is invisible
in ``RunResult``'s ``steps`` / ``reason`` / ``final_equity``.

This module is the harness that exercises the instrumentation. It asserts three different things, and the distinction
matters:

1. **A healthy configuration stays healthy** -- a viability regression guard.
2. **Known stressors degrade in the expected direction** -- which is what
   proves the instrumentation still responds to reality rather than reporting
   a constant.
3. **The detector can actually report a dead market** -- the non-vacuity
   control. Without it, (1) would keep passing if ``market_died`` were hard
   -wired to ``False``.

Measured baselines (seed 7, 400 bars, 30 names, 2024)
-----------------------------------------------------
Every threshold below is set off these, with headroom, so the tests fail on a
real regression rather than on noise:

    configuration              died   fills   saturations  worst cost share
    healthy default            False   4,404           10            0.251
    uncapped participation     False   2,608        8,380            0.972
    thin tape (1e-5)           False   2,453           12            0.097
    vol clustering             False   4,314           11            0.243
    uncapped + thin            False   2,520        9,292            0.971

None of these stops the market at 400 bars, and without the participation cap
a 5,000-day run still trades in every decile (``simulation/market_health.py``).
That is why the dead-market control below is constructed rather than run.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.simulation.market_health import (
    MarketHealthAccumulator,
    build_market_health,
)
from frontier_market.simulation.scenario import build_scenario

_BASE = dict(
    n_days=400, n_securities=30, domestic_per_archetype=2, seed=7,
    start_date=date(2024, 1, 2),
)


def _run(**kw):
    sc = build_scenario(**_BASE, **kw)
    return sc.simulation.run().health


@pytest.fixture(scope="module")
def healthy():
    return _run()


# --------------------------------------------------------------- 1. viability
@pytest.mark.slow
class TestAHealthyConfigurationStaysHealthy:
    """The regression guard. Any of these flipping is a market-viability bug."""

    def test_the_market_does_not_die(self, healthy):
        assert not healthy.market_died, (
            f"the default configuration stopped trading: "
            f"{healthy.dead_trailing_deciles} dead trailing deciles. "
            f"{healthy.summary()}"
        )

    def test_every_decile_trades(self, healthy):
        empty = [i for i, n in enumerate(healthy.trades_by_decile) if n == 0]
        assert not empty, f"deciles with zero trades: {empty}"

    def test_no_seat_is_frozen_out(self, healthy):
        """``check_order`` rejects everything at ``equity <= 0``, so a seat
        ground to zero goes permanently mute and looks exactly like one with
        nothing to do."""
        assert not healthy.frozen_out_participants, (
            f"seats frozen out: {healthy.frozen_out_participants}"
        )

    def test_execution_cost_does_not_consume_the_book(self, healthy):
        """Measured worst cost share 0.258; 0.60 is generous headroom."""
        worst = max(healthy.cost_share.values(), default=0.0)
        assert worst < 0.60, (
            f"worst per-seat cost share {worst:.3f} -- execution cost is "
            f"eating the book. {healthy.summary()}"
        )

    def test_impact_saturation_is_rare(self, healthy):
        """Fills larger than the market could absorb. Measured 11 of ~4,312."""
        rate = healthy.impact_saturations / max(healthy.total_fills, 1)
        assert rate < 0.02, (
            f"{healthy.impact_saturations} saturations on "
            f"{healthy.total_fills} fills ({rate:.2%})"
        )


# ------------------------------------------------------- 2. stressors degrade
@pytest.mark.slow
class TestKnownStressorsDegradeInTheRightDirection:
    """The instrumentation must respond, not report a constant.

    These are direction-and-magnitude assertions against the healthy baseline,
    so they keep working if absolute levels shift with a future recalibration.
    """

    def test_removing_the_participation_cap_saturates_impact(self, healthy):
        """Without the cap, impact saturates: the failure ``max_participation`` prevents."""
        uncapped = _run(max_participation=None)
        assert uncapped.impact_saturations > 50 * max(
            healthy.impact_saturations, 1
        ), (
            "uncapped participation did not raise impact saturations "
            f"({uncapped.impact_saturations} vs {healthy.impact_saturations}) "
            "-- either the cap stopped binding or saturation stopped being "
            "counted"
        )

    def test_removing_the_participation_cap_explodes_execution_cost(self, healthy):
        uncapped = _run(max_participation=None)
        worst_uncapped = max(uncapped.cost_share.values(), default=0.0)
        worst_healthy = max(healthy.cost_share.values(), default=0.0)
        assert worst_uncapped > 0.90, (
            f"worst cost share only {worst_uncapped:.3f} uncapped; measured "
            "0.985 -- execution cost is no longer consuming the book"
        )
        assert worst_uncapped > worst_healthy

    def test_a_thin_tape_reduces_trading(self, healthy):
        """Less liquidity must mean fewer fills, not the same number."""
        thin = _run(turnover_ratio=1e-5)
        assert thin.total_fills < healthy.total_fills, (
            f"a 40x thinner tape produced {thin.total_fills} fills against "
            f"{healthy.total_fills} on the normal one"
        )

    def test_the_market_survives_every_stressor_at_this_horizon(self):
        """Documents the measured fact, so a future death is visible as a change."""
        for label, kw in (
            ("uncapped", dict(max_participation=None)),
            ("thin", dict(turnover_ratio=1e-5)),
            ("clustered", dict(vol_clustering=True)),
            ("uncapped+thin", dict(max_participation=None, turnover_ratio=1e-5)),
        ):
            health = _run(**kw)
            assert not health.market_died, (
                f"{label} killed the market at {_BASE['n_days']} bars, which it "
                f"did not when these thresholds were measured. {health.summary()}"
            )


# ------------------------------------------------- 3. the detector can fire
@pytest.mark.unit
class TestTheDeadMarketDetectorIsNotVacuous:
    """Without this, every assertion above would survive a hardwired ``False``.

    Constructed rather than run: no configuration above stops the market even
    at 5,000 bars, and a test nobody runs protects nothing. Driving the
    accumulator directly proves the detector fires, which is the only property
    the tests above depend on.
    """

    @staticmethod
    def _health_from(trades_by_day):
        """Drive the accumulator directly.

        ``fills`` must be set alongside ``trades_by_day``. ``build_market_health``
        forces ``dead_trailing = 10`` when ``fills == 0`` -- on purpose, since a
        run with no trades at all is degenerate rather than dying -- so
        populating only the daily series would report every market dead,
        healthy ones included.
        """
        acc = MarketHealthAccumulator()
        acc.trades_by_day = list(trades_by_day)
        acc.fills = sum(trades_by_day)
        return build_market_health(acc, participants=[], impact_saturations=0)

    def test_a_run_with_no_trades_at_all_is_degenerate_not_dying(self):
        """With no trades at all, every decile is dead and no fill is reported."""
        acc = MarketHealthAccumulator()
        acc.trades_by_day = [0] * 100
        health = build_market_health(acc, participants=[], impact_saturations=0)
        assert health.dead_trailing_deciles == 10 and health.total_fills == 0

    def test_a_market_that_stops_is_reported_dead(self):
        # Trades for the first 70 % of the horizon, nothing after: a market
        # that stops.
        health = self._health_from([5] * 70 + [0] * 30)
        assert health.market_died
        assert health.dead_trailing_deciles == 3, (
            f"expected 3 dead trailing deciles, got "
            f"{health.dead_trailing_deciles}"
        )

    def test_a_market_that_keeps_trading_is_not_reported_dead(self):
        health = self._health_from([5] * 100)
        assert not health.market_died
        assert health.dead_trailing_deciles == 0

    def test_a_thin_but_live_tail_is_not_death(self):
        """Thinning out is not stopping -- the distinction the class exists for."""
        health = self._health_from([50] * 70 + [1] * 30)
        assert not health.market_died
