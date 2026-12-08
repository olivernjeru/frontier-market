"""Tests for PriceTape."""

from __future__ import annotations

import pytest

from frontier_market.simulation.tape import PriceTape


def test_tape_accessors(tape):
    assert len(tape) == 20
    p0 = tape.prices_at(0)
    assert p0["MZIM"] == pytest.approx(10.0)
    p_last = tape.prices_at(len(tape) - 1)
    assert p_last["MZIM"] > p0["MZIM"]
    vols = tape.volumes_at(3)
    assert vols["MZIM"] == 5_000_000.0


def test_history_window(tape):
    hist = tape.history_at(10, window=5)
    assert len(hist["MZIM"]) == 5
    # Last element is the day-10 close.
    assert hist["MZIM"][-1] == pytest.approx(tape.prices_at(10)["MZIM"])


def test_mismatched_series_rejected():
    with pytest.raises(ValueError):
        PriceTape(dates=[1, 2, 3], closes={"X": [1.0, 2.0]})  # type: ignore[list-item]


def test_from_synthetic_market():
    from frontier_market.synthetic.world import SyntheticMarket

    world = SyntheticMarket.generate(seed=3, n_securities=25, n_days=6, daily_only=True)
    tape = PriceTape.from_synthetic_market(world)
    assert len(tape) == 6
    assert len(tape.tickers) == 25
    # Closes and volumes aligned to dates.
    for t in tape.tickers:
        assert len(tape.closes[t]) == 6
        assert len(tape.volumes[t]) == 6
