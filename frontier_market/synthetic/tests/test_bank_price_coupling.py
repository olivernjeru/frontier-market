"""
Tests for the bank-equity coupling in ``PriceSimulator``.

Properties verified:
    - flight_pressure_beta=0 -> output identical to no-pressure-path
      (backwards compat).
    - With high beta and a high-pressure path, mean returns are
      systematically lower than the decoupled baseline.
    - bank_pressure_path length mismatch raises.
    - Out-of-range pressure values raise.
    - SyntheticMarket.generate(flight_pressure_beta>0, daily_only=True) wires the rate
      path into prices automatically.
    - SyntheticMarket.generate rejects negative beta and beta>0 with
      simulate_bank=False.
"""

from __future__ import annotations

import math
import statistics

import pytest

from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import generate_securities
from frontier_market.synthetic.world import SyntheticMarket


@pytest.mark.unit
class TestBankPriceCouplingBackwardsCompat:

    def test_default_beta_zero_produces_unchanged_output(self):
        """With flight_pressure_beta=0, supplying or omitting the
        pressure path must produce identical output."""
        secs = generate_securities(8, seed=0)
        sim_a = PriceSimulator(seed=0, flight_pressure_beta=0.0)
        sim_b = PriceSimulator(seed=0, flight_pressure_beta=0.0)
        a = sim_a.simulate(secs, n_days=30)
        b = sim_b.simulate(secs, n_days=30, bank_pressure_path=[1.0] * 30)
        for ticker in a:
            for ba, bb in zip(a[ticker], b[ticker]):
                assert ba.close == bb.close


@pytest.mark.unit
class TestBankPriceCouplingPressureDrag:

    def test_high_pressure_with_positive_beta_lowers_mean_return(self):
        """A constant max-pressure path with beta>0 should drag returns down."""
        secs = generate_securities(15, seed=0)
        sim_dec = PriceSimulator(seed=0, flight_pressure_beta=0.0)
        sim_cpl = PriceSimulator(seed=0, flight_pressure_beta=2.0)
        dec = sim_dec.simulate(secs, n_days=120)
        cpl = sim_cpl.simulate(
            secs, n_days=120, bank_pressure_path=[1.0] * 120,
        )

        # Compute average daily log-return per scenario.
        def _avg_log_return(prices):
            vals = []
            for ticker, bars in prices.items():
                if len(bars) < 2:
                    continue
                rets = [
                    math.log(bars[i].close / bars[i - 1].close)
                    for i in range(1, len(bars))
                ]
                vals.extend(rets)
            return statistics.mean(vals)

        avg_dec = _avg_log_return(dec)
        avg_cpl = _avg_log_return(cpl)
        # Coupled path mean must be measurably lower than decoupled.
        assert avg_cpl < avg_dec - 1e-5

    def test_zero_pressure_with_positive_beta_unchanged(self):
        """Pressure=0 everywhere -> beta has no effect."""
        secs = generate_securities(8, seed=0)
        sim_a = PriceSimulator(seed=0, flight_pressure_beta=0.0)
        sim_b = PriceSimulator(seed=0, flight_pressure_beta=2.0)
        a = sim_a.simulate(secs, n_days=30)
        b = sim_b.simulate(
            secs, n_days=30, bank_pressure_path=[0.0] * 30,
        )
        for ticker in a:
            for ba, bb in zip(a[ticker], b[ticker]):
                assert ba.close == bb.close


@pytest.mark.unit
class TestBankPriceCouplingValidation:

    def test_pressure_path_too_short_raises(self):
        secs = generate_securities(3, seed=0)
        with pytest.raises(ValueError, match="shorter than n_days"):
            PriceSimulator(seed=0, flight_pressure_beta=0.5).simulate(
                secs, n_days=10, bank_pressure_path=[0.1] * 5,
            )

    def test_pressure_value_above_one_raises(self):
        secs = generate_securities(3, seed=0)
        with pytest.raises(ValueError, match=r"out of \[0,1\]"):
            PriceSimulator(seed=0, flight_pressure_beta=0.5).simulate(
                secs, n_days=10, bank_pressure_path=[0.5] * 5 + [1.5] + [0.5] * 4,
            )

    def test_pressure_value_below_zero_raises(self):
        secs = generate_securities(3, seed=0)
        with pytest.raises(ValueError, match=r"out of \[0,1\]"):
            PriceSimulator(seed=0, flight_pressure_beta=0.5).simulate(
                secs, n_days=10, bank_pressure_path=[-0.1] + [0.1] * 9,
            )


@pytest.mark.unit
class TestSyntheticMarketCouplingIntegration:

    def test_world_with_beta_couples_bank_to_prices(self):
        decoupled = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=120, flight_pressure_beta=0.0,
            daily_only=True,)
        coupled = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=120, flight_pressure_beta=2.0,
            daily_only=True,)
        # Average terminal returns should differ between coupled / decoupled.
        avg_dec = statistics.mean(
            decoupled.latest_prices()[s.ticker] / s.initial_price - 1.0
            for s in decoupled.securities
        )
        avg_cpl = statistics.mean(
            coupled.latest_prices()[s.ticker] / s.initial_price - 1.0
            for s in coupled.securities
        )
        assert avg_cpl != avg_dec

    def test_negative_beta_rejected(self):
        with pytest.raises(ValueError, match="non-negative"):
            SyntheticMarket.generate(
                seed=0, n_securities=30, n_days=10,
                flight_pressure_beta=-0.1,
            daily_only=True,)

    def test_beta_without_bank_rejected(self):
        with pytest.raises(ValueError, match="simulate_bank=True"):
            SyntheticMarket.generate(
                seed=0, n_securities=30, n_days=10,
                flight_pressure_beta=0.5, simulate_bank=False,
            daily_only=True,)

    def test_beta_zero_with_no_bank_still_works(self):
        """beta=0 with simulate_bank=False must continue to work."""
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=10,
            flight_pressure_beta=0.0, simulate_bank=False,
            daily_only=True,)
        assert world.policy_rates == []
        assert world.n_securities == 30
