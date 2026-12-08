"""Unit tests for the synthetic macro driver (F0 backbone)."""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.synthetic.bank import SyntheticCentralBank
from frontier_market.synthetic.macro import (
    REGIMES,
    SECTOR_FX_EXPORT_BETA,
    SECTOR_RATE_DURATION_BETA,
    MacroConfig,
    SyntheticMacroEconomy,
    build_equity_coupling,
    simulate_macro,
)
from frontier_market.synthetic.securities import FME_SECTORS, generate_securities


def test_same_seed_produces_identical_path():
    a = SyntheticMacroEconomy(seed=42).simulate(n_days=250)
    b = SyntheticMacroEconomy(seed=42).simulate(n_days=250)
    assert a == b


def test_different_seeds_diverge():
    a = SyntheticMacroEconomy(seed=1).simulate(n_days=250)
    b = SyntheticMacroEconomy(seed=2).simulate(n_days=250)
    assert a != b


def test_regime_mode_reproducible_and_valid_labels():
    a = SyntheticMacroEconomy(seed=7, mode="regime").simulate(n_days=500)
    b = SyntheticMacroEconomy(seed=7, mode="regime").simulate(n_days=500)
    assert a == b
    assert all(s.regime in REGIMES for s in a)


def test_structural_labels_are_valid():
    path = SyntheticMacroEconomy(seed=3).simulate(n_days=500)
    assert all(s.regime in REGIMES for s in path)


def test_state_bounds_and_baseline_target():
    path = SyntheticMacroEconomy(seed=11).simulate(n_days=250)
    # risk_appetite is a tanh -> strictly within (-1, 1)
    assert all(-1.0 < s.risk_appetite < 1.0 for s in path)
    # policy target stays within configured bounds
    cfg = MacroConfig()
    assert all(cfg.rate_floor <= s.policy_target <= cfg.rate_ceiling for s in path)
    # Baseline nominal target at t0 ~ r_neutral_real + inflation_target (~10%)
    assert abs(path[0].policy_target - (cfg.r_neutral_real + cfg.inflation_target)) < 0.02


def test_taylor_target_rises_with_inflation():
    eco = SyntheticMacroEconomy(seed=0)
    low = eco._taylor_target(g=0.05, pi=0.04)
    high = eco._taylor_target(g=0.05, pi=0.09)
    assert high > low


def test_dates_axis_alignment():
    axis = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]
    path = SyntheticMacroEconomy(seed=5).simulate(n_days=3, dates=axis)
    assert [s.date for s in path] == axis


def test_empty_and_validation():
    assert SyntheticMacroEconomy(seed=0).simulate(n_days=0) == []
    with pytest.raises(ValueError):
        SyntheticMacroEconomy(seed=0, mode="bogus")
    with pytest.raises(ValueError):
        SyntheticMacroEconomy(seed=0).simulate(n_days=-1)


def test_convenience_matches_class():
    a = simulate_macro(n_days=100, seed=9)
    b = SyntheticMacroEconomy(seed=9).simulate(n_days=100)
    assert a == b


# ----- F1: macro->equity coupling -----


def test_sector_beta_keys_match_fme_sectors():
    assert set(SECTOR_RATE_DURATION_BETA) == set(FME_SECTORS)
    assert set(SECTOR_FX_EXPORT_BETA) == set(FME_SECTORS)


def test_build_equity_coupling_reproducible_and_demeaned():
    secs = generate_securities(60, seed=4)
    macro = SyntheticMacroEconomy(seed=4).simulate(120)
    rate = [0.10 + 0.0005 * i for i in range(120)]
    a = build_equity_coupling(macro, rate, secs)
    b = build_equity_coupling(macro, rate, secs)
    assert a == b
    # De-meaned: the per-asset sector tilt sums to ~0 each day (no market leak).
    for day in (1, 10, 50):
        per_asset = [a.sector_reprice[day].get(s.sector, 0.0) for s in secs]
        assert abs(sum(per_asset)) < 1e-9
    assert all(m >= 1.0 for m in a.market_vol_mult)  # >=1 (risk-off only raises vol)


def test_equity_coupling_sign_sanity():
    secs = generate_securities(60, seed=4)
    macro = SyntheticMacroEconomy(seed=4).simulate(60)
    rising = [0.10 + 0.001 * i for i in range(60)]  # successive rate hikes
    ec = build_equity_coupling(macro, rising, secs)
    day = 5
    assert ec.sector_reprice[day]["Banking"] > 0
    assert ec.sector_reprice[day]["Real Estate Investment Trust"] < 0


def test_bank_policy_targets_track_and_default_unchanged():
    base = SyntheticCentralBank(seed=2).simulate(n_days=120)
    # Default path is stable and unaffected by the new optional arg.
    assert SyntheticCentralBank(seed=2).simulate(n_days=120) == base
    # A high reversion target pulls the rate up vs the ~10% default neutral.
    coupled = SyntheticCentralBank(seed=2).simulate(
        n_days=120, policy_targets=[0.20] * 120)
    assert coupled != base
    assert coupled[-1].rate > base[-1].rate


# ----- F2: FX sector-exposure tilt + foreign-rate path -----


def test_fx_sector_tilt_demeaned_and_signed():
    secs = generate_securities(60, seed=4)
    macro = SyntheticMacroEconomy(seed=4).simulate(60)
    rate = [0.10] * 60
    dep = [0.01] * 60  # FMU depreciating 1%/day
    ec = build_equity_coupling(macro, rate, secs, fx_depreciation=dep)
    day = 5
    assert ec.sector_reprice[day]["Agricultural"] > 0                  # exporter gains
    assert ec.sector_reprice[day]["Automobiles & Accessories"] < 0     # importer loses
    # The combined (rate + FX) sector tilt is still de-meaned (no market leak).
    per_asset = [ec.sector_reprice[day].get(s.sector, 0.0) for s in secs]
    assert abs(sum(per_asset)) < 1e-9


def test_foreign_rate_reproducible_and_nonnegative():
    from frontier_market.synthetic.macro import simulate_foreign_rate
    a = simulate_foreign_rate(250, seed=4)
    b = simulate_foreign_rate(250, seed=4)
    assert a == b and len(a) == 250
    assert all(r >= 0.0 for r in a)


# ----- Artifact 6: tape-vs-loop no-double-count guard -----


def test_macro_couple_subsumes_flight_pressure_no_double_count():
    """When macro-coupled, the risk-appetite channel generalizes the legacy
    flight-pressure drag, so flight_pressure_beta must have NO additional
    effect on the tape (no double-count of the same risk-off channel)."""
    from frontier_market.synthetic.world import SyntheticMarket

    def closes(beta):
        w = SyntheticMarket.generate(
            seed=4, n_securities=25, n_days=40, daily_only=True,
            simulate_macro=True, macro_couple=True, flight_pressure_beta=beta)
        tk = w.ticker_list()[0]
        return [b.close for b in w.prices[tk]]

    # Same tape regardless of flight_pressure_beta when macro-coupled.
    assert closes(0.0) == closes(0.30)
