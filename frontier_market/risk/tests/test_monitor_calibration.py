"""The two default-off monitors are worth turning on.

``RiskConfig.enable_stress`` and ``enable_liquidity`` default to ``False``, so
two of the six monitors do not run even with ``build_scenario(risk_engine=True)``.
Turned on, a monitor that yields nothing, or only noise, would be worthless.
These tests assert, over 250 bars of the default world, that each fires when it
should and stays quiet when it should not:

* ``StressMonitor`` (``vol_warn=0.030``) stays quiet on the default tape, which
  has no volatility clustering (the package's own calibrator measures a
  squared-return autocorrelation near 0.002 against a 0.10 target), and fires
  on a volatility-clustered tape. Its thresholds are not lowered to
  manufacture signals on a calm world.
* ``LiquidityMonitor`` warns when a held position exceeds 1.0x the name's
  daily traded value: it flags some positions without flooding, while a 0.10
  threshold would flag ordinary holdings in a thin market over 10,000 times.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.risk.config import RiskConfig
from frontier_market.risk.engine import RiskEngine
import frontier_market.simulation.scenario as scenario_module


def _count_signals(monitor_type, *, days=250, config_kw=None, **scenario_kw):
    """Run a scenario and count signals emitted by one monitor type."""
    seen = {"signals": 0, "calls": 0}
    original = scenario_module._build_risk_engine

    def patched(sector_map, *, event_log=None):
        engine = RiskEngine(
            RiskConfig(**(config_kw or {})), sector_map=sector_map,
            event_log=event_log,
        )
        for monitor in engine._monitors:
            if isinstance(monitor, monitor_type):
                real = monitor.evaluate

                def wrapped(ctx, _real=real):
                    out = _real(ctx) or []
                    seen["signals"] += len(out)
                    seen["calls"] += 1
                    return out

                monitor.evaluate = wrapped
        return engine

    scenario_module._build_risk_engine = patched
    try:
        sc = scenario_module.build_scenario(
            n_days=days, n_securities=30, domestic_per_archetype=2, seed=7,
            start_date=date(2024, 1, 2), risk_engine=True, **scenario_kw
        )
        sc.simulation.run()
    finally:
        scenario_module._build_risk_engine = original
    return seen


@pytest.mark.slow
class TestStressMonitorFiresOnStressAndOnlyOnStress:
    """It stays quiet on a calm tape and fires on a stressed one: prove both."""

    def test_it_runs_every_bar_when_enabled(self):
        """Distinguishes 'never called' from 'called and found nothing'."""
        seen = _count_signals(
            _stress_type(), config_kw={"enable_stress": True}
        )
        assert seen["calls"] > 200, (
            f"StressMonitor evaluated only {seen['calls']} times over 250 bars "
            "-- it is not being driven, which is a different bug from being "
            "correctly silent"
        )

    def test_it_is_silent_on_the_calm_default_tape(self):
        seen = _count_signals(
            _stress_type(), config_kw={"enable_stress": True}
        )
        assert seen["signals"] == 0, (
            f"the default tape now triggers {seen['signals']} stress signals. "
            "On the calm default tape its market volatility stays below the "
            "0.030 threshold. If the tape became more volatile on purpose, "
            "update this test and StressMonitor's docstring."
        )

    def test_it_fires_on_a_clustered_tape(self):
        """The half that proves the monitor is not simply broken."""
        seen = _count_signals(
            _stress_type(), config_kw={"enable_stress": True},
            vol_clustering=True,
        )
        assert seen["signals"] > 0, (
            "StressMonitor produced no signals even on a volatility-clustered "
            "tape, where market volatility was measured at 0.0330 against a "
            "0.030 threshold -- it is inert, not merely quiet"
        )


@pytest.mark.slow
class TestLiquidityMonitorSignalsRatherThanFloods:
    def test_it_fires_on_genuinely_illiquid_positions(self):
        seen = _count_signals(
            _liquidity_type(), config_kw={"enable_liquidity": True}
        )
        assert seen["signals"] > 0, "no illiquid position was ever flagged"

    def test_it_does_not_flood(self):
        """A monitor that fires on a large share of ordinary holdings trains its
        reader to ignore it; the next test shows that a 0.10 threshold does.
        """
        seen = _count_signals(
            _liquidity_type(), config_kw={"enable_liquidity": True}
        )
        assert seen["signals"] < 5_000, (
            f"{seen['signals']} liquidity signals over 250 bars -- the warn "
            "threshold has drifted toward noise (a 0.10 threshold floods; the "
            "calibrated 1.0x does not)"
        )

    def test_the_old_threshold_would_still_flood(self):
        """Proves the test above measures the threshold, not luck."""
        seen = _count_signals(
            _liquidity_type(),
            config_kw={"enable_liquidity": True,
                       "liquidity_participation_warn": 0.10},
        )
        assert seen["signals"] > 10_000, (
            "a 0.10 threshold no longer floods, so the test above no longer "
            "measures the threshold"
        )


@pytest.mark.unit
def test_the_warn_threshold_means_a_position_that_cannot_be_exited_in_a_day():
    """Pins the unit of the threshold.

    It is a multiple of daily traded value, not a fraction of an order.
    """
    assert RiskConfig().liquidity_participation_warn >= 1.0


def _stress_type():
    from frontier_market.risk.monitors.stress import StressMonitor

    return StressMonitor


def _liquidity_type():
    from frontier_market.risk.monitors.liquidity import (
        LiquidityMonitor,
    )

    return LiquidityMonitor
