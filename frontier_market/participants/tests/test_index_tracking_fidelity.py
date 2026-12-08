"""A tracker must track.

``investor_types_comprehensive.yaml`` states the passive archetype's defining
property in a comment — ``risk_tolerance: "low"  # Match benchmark, minimize
tracking error``. These tests make that claim checkable, against two ways a
tracker can fail it:

**Half a rebalancing band.** The Swedroe "5/25" rule rebalances when a holding
deviates from target by the lesser of an absolute 5 percentage points or a
relative 25% of its target weight. With the absolute leg alone, at the shipped
``max_stocks: 25`` the target weight is 1/25 = 4%, so ``target_w - 0.05`` is
negative and the top-up test ``weight < target_w - drift`` can never be
satisfied: the tracker buys each name once and stops, mostly in cash.

**A whole-behavior cadence gate.** Gating ``decide`` on ``acts_today`` would
throttle entry, not just weight maintenance. A tracker allowed to invest one day
in ~30 never completes its basket, because the band and the approval/liquidity
caps each limit how much one acting day can buy; the residual sits in cash while
the index compounds. The gate applies only to the trim branch (weight
maintenance is periodic; inflows are not).

The fast test is a proxy that catches both in seconds; the slow one pins the
property itself.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.behaviors.index_tracking import (
    IndexTrackingBehavior,
)

SEED = 7
START = date(2024, 1, 2)


def _scenario(n_days: int, n_securities: int, **kw):
    from frontier_market.simulation.scenario import build_scenario

    return build_scenario(
        seed=SEED,
        start_date=START,
        n_days=n_days,
        n_securities=n_securities,
        domestic_per_archetype=1,
        extra_archetypes=("passive_investor",),
        with_market_makers=1,
        max_participation=0.15,
        **kw,
    )


#: Universe size for the tracker fixtures: the universe these thresholds are
#: calibrated against. Deployment depends on it. A 2,000,000,000 FMU fund
#: deploying into 25 names of a 26-name universe carries per-name targets of
#: ~80 M against typical ADVs of ~2 M, so at a 15 % participation cap the basket
#: needs ~270 sessions to fill and 120 sessions cannot get there; a larger
#: universe spreads the same book over more liquidity.
_UNIVERSE = 64


def _run_tracker(n_days=120, n_securities=_UNIVERSE, max_stocks=None, **kw):
    sim = _scenario(n_days, n_securities, **kw).simulation
    tracker = next(
        p for p in sim.participants
        if p.account.participant_id.startswith("passive_investor")
    )
    if max_stocks is not None:
        tracker.archetype.max_stocks = max_stocks
    start = tracker.account.initial_cash
    sim.run()
    prices = sim.prices()
    equity = tracker.equity(prices)
    return {
        "sim": sim,
        "invested": tracker.account.market_value(prices) / equity,
        "return_pct": (equity / start - 1.0) * 100.0,
        "names": sum(1 for q in tracker.account.holdings.values() if q > 0),
    }


class TestTheBandHasBothLegs:
    """The relative leg is what keeps the band inside the target weight."""

    @pytest.mark.parametrize("n_names", [5, 8, 12, 20, 25, 30, 50])
    def test_the_top_up_threshold_stays_positive(self, n_names):
        target_w = 1.0 / n_names
        drift = min(
            IndexTrackingBehavior._DRIFT_ABS,
            IndexTrackingBehavior._DRIFT_REL * target_w,
        )
        assert target_w - drift > 0, (
            f"with {n_names} names the band ({drift:.4f}) swallows the target "
            f"weight ({target_w:.4f}); the top-up branch can never fire"
        )

    def test_absolute_leg_binds_for_a_concentrated_basket(self):
        """5pp is the lesser band once a target weight exceeds 20%."""
        target_w = 1.0 / 4                      # 25% target
        drift = min(
            IndexTrackingBehavior._DRIFT_ABS,
            IndexTrackingBehavior._DRIFT_REL * target_w,
        )
        assert drift == IndexTrackingBehavior._DRIFT_ABS

    def test_relative_leg_binds_for_a_real_index(self):
        """Below a 20% target the relative leg is the lesser, and must win."""
        target_w = 1.0 / 25                     # the shipped max_stocks
        drift = min(
            IndexTrackingBehavior._DRIFT_ABS,
            IndexTrackingBehavior._DRIFT_REL * target_w,
        )
        assert drift == pytest.approx(IndexTrackingBehavior._DRIFT_REL * target_w)
        assert drift < IndexTrackingBehavior._DRIFT_ABS


# Deployment is liquidity-limited by design: ``liquidity_capped`` holds each
# order to 15% of a name's ADV, so a large book ramps in over months rather
# than instantly. The fast guard therefore runs 120 days and asserts > 60%
# invested: a tracker throttled by either failure above sits far below that,
# while asserting 80% at 120 days would fail a healthy tracker that simply has
# not finished ramping.
_MIN_INVESTED_AT_120D = 0.60


class TestEntryIsNotThrottled:
    """Fast proxy: a tracker that cannot invest cannot track."""

    def test_tracker_ends_substantially_invested(self):
        got = _run_tracker()
        assert got["invested"] > _MIN_INVESTED_AT_120D, (
            f"tracker ended {got['invested']:.1%} invested; an index fund "
            "holding most of its book in cash is not tracking anything"
        )

    def test_tracker_holds_a_basket_not_a_token_position(self):
        got = _run_tracker()
        assert got["names"] >= 8

    @pytest.mark.parametrize("max_stocks", [8, 25])
    def test_holds_across_universe_sizes(self, max_stocks):
        """25 is the shipped default, where half a band would stall the tracker."""
        got = _run_tracker(max_stocks=max_stocks)
        assert got["invested"] > _MIN_INVESTED_AT_120D


@pytest.mark.slow
class TestTerminalTrackingError:
    """The property itself, against the engine's own index.

    The tracker's basket is tier-filtered and is not the Index-20 constituent
    set, so exact tracking is not expected and the band is correspondingly
    wide. It exists to catch a collapse — the defects above showed -54pp — not
    to certify index-fund-grade replication.
    """

    def _index20_return_pct(self, sim):
        history = sim.index_history
        first = history[0][1] if isinstance(history[0], tuple) else history[0]
        last = history[-1][1] if isinstance(history[-1], tuple) else history[-1]
        return (last["index20"] / first["index20"] - 1.0) * 100.0

    def test_tracking_error_stays_inside_a_band(self):
        got = _run_tracker(n_days=250, n_securities=30, compute_indices=True)
        bench = self._index20_return_pct(got["sim"])
        tracking_error = got["return_pct"] - bench
        assert abs(tracking_error) < 25.0, (
            f"tracking error {tracking_error:+.2f}pp against Index-20 "
            f"({bench:+.2f}%); tracker returned {got['return_pct']:+.2f}%"
        )

    def test_tracker_participates_in_a_rising_index(self):
        """The failure mode is a tracker flat while the index compounds."""
        got = _run_tracker(n_days=250, n_securities=30, compute_indices=True)
        bench = self._index20_return_pct(got["sim"])
        if bench > 20.0:
            assert got["return_pct"] > bench * 0.5, (
                "tracker captured less than half of a strongly rising index"
            )
