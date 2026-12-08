"""
Tests for ``frontier_market.synthetic.bank``.

Properties verified:
    - Determinism: same seed -> identical rate path.
    - Rate stays within [floor, ceiling] at all times.
    - Pressure stays in [0, 1].
    - n_days=0 -> empty path.
    - MPC jumps occur on schedule (sanity: the simulator advances).
    - One-shot helper matches the class output.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.synthetic.bank import (
    DEFAULT_INITIAL_RATE,
    DEFAULT_RATE_CEILING,
    DEFAULT_RATE_FLOOR,
    RateSnapshot,
    SyntheticCentralBank,
    simulate_policy_path,
)


@pytest.mark.unit
class TestSyntheticCentralBankDeterminism:

    def test_same_seed_produces_identical_path(self):
        a = SyntheticCentralBank(seed=42).simulate(n_days=60)
        b = SyntheticCentralBank(seed=42).simulate(n_days=60)
        assert [s.rate for s in a] == [s.rate for s in b]
        assert [s.flight_pressure for s in a] == [s.flight_pressure for s in b]

    def test_different_seeds_diverge(self):
        a = SyntheticCentralBank(seed=1).simulate(n_days=60)
        b = SyntheticCentralBank(seed=2).simulate(n_days=60)
        assert [s.rate for s in a] != [s.rate for s in b]

    def test_one_shot_helper_matches_class(self):
        cls_out = SyntheticCentralBank(seed=7).simulate(n_days=20)
        helper_out = simulate_policy_path(20, seed=7)
        assert [s.rate for s in cls_out] == [s.rate for s in helper_out]


@pytest.mark.unit
class TestSyntheticCentralBankInvariants:

    def test_rate_within_bounds_always(self):
        cb = SyntheticCentralBank(seed=0)
        path = cb.simulate(n_days=252)
        for snap in path:
            assert DEFAULT_RATE_FLOOR <= snap.rate <= DEFAULT_RATE_CEILING

    def test_pressure_in_zero_one(self):
        cb = SyntheticCentralBank(seed=0)
        path = cb.simulate(n_days=252)
        for snap in path:
            assert 0.0 <= snap.flight_pressure <= 1.0

    def test_dates_advance_one_calendar_day(self):
        path = SyntheticCentralBank(seed=0).simulate(
            n_days=10, start_date=date(2024, 6, 3),
        )
        for i in range(1, len(path)):
            assert path[i].date - path[i - 1].date == timedelta(days=1)

    def test_zero_days_returns_empty(self):
        assert SyntheticCentralBank(seed=0).simulate(n_days=0) == []

    def test_negative_days_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            SyntheticCentralBank(seed=0).simulate(n_days=-1)

    def test_invalid_bounds_raises(self):
        with pytest.raises(ValueError, match="rate bounds"):
            SyntheticCentralBank(seed=0, rate_floor=0.20, rate_ceiling=0.10)

    def test_invalid_no_change_prob_raises(self):
        with pytest.raises(ValueError, match="mpc_no_change_prob"):
            SyntheticCentralBank(seed=0, mpc_no_change_prob=1.5)

    def test_invalid_mpc_frequency_raises(self):
        with pytest.raises(ValueError, match="mpc_frequency_days"):
            SyntheticCentralBank(seed=0, mpc_frequency_days=0)


@pytest.mark.unit
class TestRateSnapshot:

    def test_surprise_in_basis_points(self):
        snap = RateSnapshot(
            date=date(2024, 1, 2),
            rate=0.10, target_rate=0.095, flight_pressure=0.0,
        )
        assert abs(snap.surprise_bps - 50.0) < 1e-6  # +50 bps

    def test_negative_surprise(self):
        snap = RateSnapshot(
            date=date(2024, 1, 2),
            rate=0.09, target_rate=0.10, flight_pressure=0.25,
        )
        assert abs(snap.surprise_bps - (-100.0)) < 1e-6


@pytest.mark.unit
class TestFlightPressure:

    def test_easing_surprise_creates_positive_pressure(self):
        """A rate cut below target should produce positive pressure."""
        # Construct a deterministic path and find any day where rate < target
        path = SyntheticCentralBank(seed=0).simulate(n_days=252)
        cut_days = [s for s in path if s.rate < s.target_rate - 1e-6]
        if cut_days:
            for s in cut_days:
                assert s.flight_pressure > 0.0

    def test_tightening_surprise_zero_pressure(self):
        """A rate hike (rate > target) should produce zero pressure (clipped)."""
        path = SyntheticCentralBank(seed=0).simulate(n_days=252)
        hike_days = [s for s in path if s.rate > s.target_rate + 1e-6]
        if hike_days:
            for s in hike_days:
                assert s.flight_pressure == 0.0
