"""
Smoke test for ``frontier_market.synthetic.demo``.

Runs the end-to-end demo with small parameters and verifies that every
declared step succeeds and returns the documented result fields.
"""

from __future__ import annotations

import pytest

from frontier_market.synthetic.calibration import CalibrationReport
from frontier_market.synthetic.demo import run_demo
from frontier_market.synthetic.world import SyntheticMarket


@pytest.mark.unit
class TestDemoSmoke:

    def test_run_demo_returns_all_fields(self, tmp_path):
        out = run_demo(
            seed=7,
            n_securities=30,
            n_days=120,
            flight_pressure_beta=0.10,
            output_path=tmp_path / "demo_world.json",
            batch_seeds=[1, 2, 3],
            print_summary=False,
        )
        assert isinstance(out["world"], SyntheticMarket)
        assert out["persist_path"].exists()
        assert out["round_trip_ok"] is True
        assert isinstance(out["calibration"], CalibrationReport)
        assert len(out["batch_worlds"]) == 3
        assert out["batch_summary"]["n_worlds"] == 3
        assert "cross_seed_avg_return" in out["batch_summary"]

    def test_run_demo_with_default_seeds(self, tmp_path):
        out = run_demo(
            seed=11,
            n_securities=30,
            n_days=60,
            output_path=tmp_path / "demo_default_batch.json",
            print_summary=False,
        )
        # Default batch_seeds=[1,2,3,4,5]
        assert len(out["batch_worlds"]) == 5
