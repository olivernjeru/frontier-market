"""Same-archetype seats are independent agents, not one stream replayed.

Seats of one archetype that produce byte-identical equity curves and fill lists
are not N agents; they are one agent's order stream replayed N times, so market
composition, liquidity provision and anything sensitive to participant count
would be wrong, and the error would scale with the count.

``personality()`` returns distinct values for every pair. These tests guard the
three places downstream that could destroy the difference:

1. **The approval headroom.** ``approval_capped`` clamps to
   ``threshold * headroom``. With one shared headroom, any two seats whose raw
   target exceeded the threshold would clamp to the same number; the headroom
   is drawn per seat.

2. **The liquidity ceiling.** ``liquidity_capped`` caps at a fraction of the
   name's ADV — a per-ticker constant, identical for both seats — so
   heterogeneity that survives the approval cap would die at this one. The
   seat's ``appetite`` is applied after the cap rather than before it, so no
   shared ceiling can erase it. It is <= 1.0, so the ADV ceiling still holds.

3. **Behaviors that consume no personality.** Their seats would be identical by
   construction, with no cap involved; every behavior module must reference it.

The cadence ``phase`` is nearly inert and is not relied upon:
``(day_index + phase) % rebalance_every == 0`` fires on the same number of days
regardless of phase, and ``acts_today`` short-circuits with
``if not invested: return True``. The cadence period is therefore drawn per seat
as well.
"""

from __future__ import annotations

import pytest

from frontier_market.participants.behaviors.base import (
    approval_capped,
    personality,
)
from frontier_market.participants.substrate.account import Account


class _Constraints:
    approval_threshold_fmu = 200_000_000.0
    max_position_pct = 0.25


class _Archetype:
    risk_tolerance = "medium"
    avg_holding_period_days = 60
    rebalancing_frequency_days = 30
    constraints = _Constraints()


def _pers(pid: str):
    return personality(Account(participant_id=pid, initial_cash=5e9), _Archetype())


class TestDrawsAreIndependentPerSeat:
    @pytest.mark.parametrize(
        "field", ["size_mult", "headroom", "conviction", "appetite"]
    )
    def test_two_seats_differ_on_every_drawn_dimension(self, field):
        a, b = _pers("foreign_USD_1"), _pers("foreign_USD_2")
        assert getattr(a, field) != getattr(b, field)

    def test_draws_are_stable_for_a_given_id(self):
        """Replay-safety: derived from the id, never from a live RNG."""
        assert _pers("retail_1") == _pers("retail_1")

    def test_one_seat_does_not_perturb_another(self):
        """Counterfactual-safety: no shared draw stream between seats."""
        before = _pers("retail_2")
        _pers("retail_1")
        assert _pers("retail_2") == before

    @pytest.mark.parametrize("field,lo,hi", [
        ("headroom", 0.80, 0.98),
        ("conviction", 0.85, 1.15),
        ("appetite", 0.82, 1.00),
        ("size_mult", 0.0, 1.0),
    ])
    def test_draws_stay_in_their_documented_band(self, field, lo, hi):
        for i in range(40):
            v = getattr(_pers(f"seat_{i}"), field)
            assert lo <= v <= hi, f"{field}={v} outside [{lo}, {hi}]"

    def test_appetite_never_amplifies(self):
        """It is applied after the caps, so >1.0 would breach a hard ceiling."""
        for i in range(40):
            assert _pers(f"seat_{i}").appetite <= 1.0


class TestApprovalCapNoLongerPinsTwoSeats:
    def test_two_clamped_seats_get_different_ceilings(self):
        a, b = _pers("foreign_USD_1"), _pers("foreign_USD_2")
        arch = _Archetype()
        huge = 10_000_000_000.0            # far above the threshold: both clamp
        assert approval_capped(huge, arch, a) != approval_capped(huge, arch, b)

    def test_the_ceiling_is_still_respected(self):
        arch = _Archetype()
        threshold = _Constraints.approval_threshold_fmu
        for i in range(20):
            got = approval_capped(1e12, arch, _pers(f"seat_{i}"))
            assert got < threshold

    def test_targets_below_the_threshold_are_untouched(self):
        arch = _Archetype()
        assert approval_capped(1_000.0, arch, _pers("seat_1")) == 1_000.0

    def test_omitting_personality_keeps_the_old_flat_headroom(self):
        """Back-compatible for any caller that has no seat in hand."""
        arch = _Archetype()
        assert approval_capped(1e12, arch) == pytest.approx(
            _Constraints.approval_threshold_fmu * 0.95
        )


class TestCadencePeriodVariesNotJustPhase:
    def test_period_differs_between_seats(self):
        periods = {_pers(f"seat_{i}").rebalance_every for i in range(40)}
        assert len(periods) > 1, "cadence length must vary, not only its offset"

    def test_period_stays_positive(self):
        for i in range(40):
            assert _pers(f"seat_{i}").rebalance_every >= 1


class TestEveryBehaviorConsumesPersonality:
    """The three that did not were identical by construction."""

    @pytest.mark.parametrize(
        "module",
        [
            "index_tracking",
            "param_momentum",
            "momentum",
            "value",
            "balanced",
            "quantitative",
            "arbitrage",
            "macro",
            "buy_hold",
            "market_neutral_long_short",
        ],
    )
    def test_behavior_references_personality(self, module):
        import importlib
        import inspect

        mod = importlib.import_module(
            f"frontier_market.participants.behaviors.{module}"
        )
        src = inspect.getsource(mod)
        assert "personality(" in src, f"{module} derives no per-seat personality"
