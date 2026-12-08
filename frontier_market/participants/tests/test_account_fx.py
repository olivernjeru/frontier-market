"""Account home-currency (full currency cash accounting) tests.

Covers funding (home->FMU entry conversion), repatriation (FMU->home exit
conversion with realized currency P&L), home-currency reporting, and the
identity guarantee for domestic (home_currency=None) accounts.
"""

from __future__ import annotations

import pytest

from frontier_market.participants.substrate.account import (
    Account,
    build_funded_account,
)


def test_domestic_account_is_identity():
    a = Account(participant_id="dom", initial_cash=1_000_000.0)
    assert a.is_foreign is False
    assert a.equity({}) == pytest.approx(1_000_000.0)
    # Home-currency reporting is inert for a domestic account.
    assert a.total_return_home({}, 130.0) == 0.0
    assert a.unrealized_fx_pnl({}, 130.0) == 0.0
    assert a.realized_fx_pnl == 0.0


def test_funding_charges_entry_spread_and_sets_reference():
    a = build_funded_account(
        "fii", home_capital=10_000.0, opening_fx_rate=130.0,
        home_currency="USD", conversion_spread=0.005,
    )
    net_fmu = 10_000.0 * 130.0 * 0.995
    assert a.is_foreign
    assert a.cash == pytest.approx(net_fmu)
    assert a.initial_cash == pytest.approx(net_fmu)   # FMU return base
    assert a.home_cash == 0.0
    assert a.opening_fx_rate == 130.0
    # At the entry rate, home equity = capital minus the entry spread.
    assert a.equity_home({}, 130.0) == pytest.approx(10_000.0 * 0.995)


def test_depreciation_hits_home_value_via_translation():
    a = build_funded_account(
        "fii", home_capital=10_000.0, opening_fx_rate=130.0,
        home_currency="USD", conversion_spread=0.005,
    )
    base = a.equity_home({}, 130.0)
    # FMU weakens 130 -> 150 FMU/USD: fewer USD per FMU.
    weak = a.equity_home({}, 150.0)
    assert weak < base
    assert a.unrealized_fx_pnl({}, 150.0) < 0.0
    assert a.total_return_home({}, 150.0) < 0.0


def test_repatriation_books_realized_fx_pnl():
    a = build_funded_account(
        "fii", home_capital=10_000.0, opening_fx_rate=130.0,
        home_currency="USD", conversion_spread=0.005,
    )
    fmu_before = a.cash
    home = a.repatriate(a.cash, 150.0)        # depreciated -> FX loss
    assert a.cash == pytest.approx(0.0)
    assert a.home_cash == pytest.approx(home)
    assert a.realized_fx_pnl < 0.0
    # Repatriation is capped at free cash (cannot pull more than is there).
    assert a.repatriate(fmu_before, 150.0) == 0.0


def test_funding_round_trip_at_flat_rate_only_loses_spreads():
    a = build_funded_account(
        "fii", home_capital=10_000.0, opening_fx_rate=130.0,
        home_currency="USD", conversion_spread=0.005,
    )
    fmu = a.cash                              # 10_000 * 130 * 0.995
    a.repatriate(fmu, 130.0)                  # same rate -> no FX move
    # Two 0.5% conversions (in + out): ~1% of capital lost to spread.
    assert a.home_cash == pytest.approx(10_000.0 * 0.995 * 0.995)
    # No currency move; the realized FX line carries only the exit-spread cost.
    exit_spread = (fmu / 130.0) * 0.005
    assert a.realized_fx_pnl == pytest.approx(-exit_spread)


def test_snapshot_round_trip_preserves_home_layer():
    a = build_funded_account(
        "fii", home_capital=10_000.0, opening_fx_rate=130.0,
        home_currency="EUR", conversion_spread=0.01,
    )
    a.repatriate(a.cash * 0.5, 140.0)
    b = Account.from_snapshot(a.snapshot())
    assert b.home_currency == "EUR"
    assert b.home_cash == pytest.approx(a.home_cash)
    assert b.home_capital == pytest.approx(a.home_capital)
    assert b.opening_fx_rate == a.opening_fx_rate
    assert b.conversion_spread == a.conversion_spread
    assert b.realized_fx_pnl == pytest.approx(a.realized_fx_pnl)
