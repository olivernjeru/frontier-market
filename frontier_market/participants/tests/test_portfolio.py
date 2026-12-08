"""The Portfolio views a behavior receives: weights, cash, exposures, largest position."""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.substrate.account import Account
from frontier_market.participants.substrate.portfolio import Portfolio

PRICES = {"AAA": 100.0, "BBB": 100.0, "CCC": 40.0}


def _long_short_book() -> Portfolio:
    """Long 1,000 AAA and 500 CCC, short 2,000 BBB with 110 % collateral.

    Cash 1,000,000 - 100,000 - 20,000 + 200,000 (short proceeds) - 220,000
    (collateral) = 860,000; equity at PRICES is exactly 1,000,000.
    """
    a = Account(participant_id="p", initial_cash=1_000_000.0, settlement_lag_days=3)
    assert a.apply_buy("AAA", 1000, 100.0, 0.0, date(2024, 1, 2))
    assert a.apply_buy("CCC", 500, 40.0, 0.0, date(2024, 1, 2))
    assert a.apply_short_open("BBB", 2000, 100.0, fee=0.0, collateral=220_000.0)
    return Portfolio(
        a,
        sector_map={"AAA": "BANK", "BBB": "BANK", "CCC": "TELCO"},
        tier_map={"AAA": "TIER_1", "CCC": "TIER_3"},   # BBB has no tier
    )


def test_cash_weight_is_free_cash_over_equity():
    pf = _long_short_book()
    assert pf.account.equity(PRICES) == pytest.approx(1_000_000.0)
    assert pf.cash_weight(PRICES) == pytest.approx(0.86)
    # The rest of equity is the positions' weights and the collateral.
    rest = sum(pf.weights(PRICES).values()) + pf.account.collateral_posted / 1_000_000.0
    assert pf.cash_weight(PRICES) + rest == pytest.approx(1.0)


def test_exposures_are_net_of_shorts():
    pf = _long_short_book()
    assert pf.sector_exposure(PRICES) == pytest.approx({"BANK": -0.10, "TELCO": 0.02})
    assert pf.tier_exposure(PRICES) == pytest.approx(
        {"TIER_1": 0.10, "TIER_3": 0.02, "UNKNOWN": -0.20})


def test_largest_position_counts_a_short_by_its_size():
    pf = _long_short_book()
    assert pf.largest_position(PRICES) == "BBB"      # -200,000 outranks +100,000


def test_largest_position_tie_goes_to_the_first_holding():
    a = Account(participant_id="p", initial_cash=1_000_000.0)
    assert a.apply_buy("AAA", 1000, 100.0, 0.0, date(2024, 1, 2))
    assert a.apply_short_open("BBB", 1000, 100.0, fee=0.0, collateral=110_000.0)
    assert Portfolio(a).largest_position(PRICES) == "AAA"


def test_no_weight_is_defined_without_positive_equity():
    a = Account(participant_id="p", initial_cash=100_000.0)
    assert a.apply_short_open("BBB", 2000, 100.0, fee=0.0, collateral=220_000.0)
    up = {"BBB": 200.0}                      # the short doubles against the seat
    assert a.equity(up) == pytest.approx(-100_000.0)
    pf = Portfolio(a, sector_map={"BBB": "BANK"})
    assert pf.cash_weight(up) is None
    assert pf.weights(up) == {} and pf.sector_exposure(up) == {} and pf.tier_exposure(up) == {}
    assert pf.largest_position(up) == "BBB"   # a position, not a weight

    empty = Portfolio(Account(participant_id="q", initial_cash=0.0))
    assert empty.cash_weight({}) is None and empty.largest_position({}) is None
