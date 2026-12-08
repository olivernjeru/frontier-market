"""Equity tells the truth, or says it cannot.

Two mechanisms could make equity read zero when nothing was lost, both "unknown
treated as zero":

1. ``Account.equity`` must include ``home_cash``. ``_settle_foreign_fx``
   repatriates a fleeing seat's entire FMU balance into its home currency, so
   without the term the seat would report 0.00 FMU while holding its whole
   balance abroad, and recover the moment it re-entered: an impossible -100 %
   drawdown.

2. A held name with no print this bar is an unknown mark, not a worthless
   asset. Valuing it with ``prices.get(ticker, 0.0)`` would reach position
   limits, the concentration and liquidity risk monitors, the index engines,
   and — worst — the drawdown check that gates a participant out of the run.

The gating is why this matters beyond reporting: a data gap could terminate a
participant through its own risk limit, killed by a missing price rather than by
its strategy, silently and seed-dependently.
"""

from __future__ import annotations

import pytest

from frontier_market.participants.substrate.account import Account
from frontier_market.participants.substrate.lifecycle import (
    LifecycleState,
    RiskLimits,
)

TICKER = "MZIM"


def _foreign(cash: float = 5_000_000_000.0) -> Account:
    return Account(
        participant_id="foreign_USD_1",
        initial_cash=cash,
        home_currency="USD",
        opening_fx_rate=130.0,
        conversion_spread=0.002,
    )


class TestRepatriatedCashIsStillWorthSomething:
    def test_equity_is_not_zero_after_a_full_repatriation(self):
        a = _foreign()
        a.repatriate(a.cash, 130.0)
        assert a.cash == 0.0
        assert a.home_cash > 0
        assert a.equity({}) > 0, "a seat holding its balance abroad is not worthless"

    def test_equity_recovers_the_home_value_at_the_last_known_rate(self):
        a = _foreign()
        a.repatriate(a.cash, 130.0)
        assert a.equity({}) == pytest.approx(a.home_cash * 130.0)

    def test_round_trip_costs_the_spread_and_nothing_more(self):
        a = _foreign()
        before = a.equity({})
        a.repatriate(a.cash, 130.0)
        after = a.equity({})
        assert after == pytest.approx(before * (1.0 - a.conversion_spread))

    def test_home_cash_is_counted_exactly_once_in_home_terms(self):
        """``equity_home`` adds home_cash directly, so it must use the
        on-exchange value, not the total, or the balance is double counted."""
        a = _foreign()
        a.repatriate(a.cash, 130.0)
        assert a.equity_home({}, 130.0) == pytest.approx(a.home_cash)

    def test_domestic_accounts_are_unaffected(self):
        d = Account(participant_id="retail_1", initial_cash=1_000_000.0)
        assert d.equity({}) == 1_000_000.0
        assert d.home_cash_fmu() == 0.0


class TestUnknownPriceIsNotZeroValue:
    def _held(self) -> Account:
        a = Account(participant_id="retail_1", initial_cash=1_000_000.0)
        a.holdings[TICKER] = 1_000
        return a

    def test_a_missing_mark_does_not_erase_the_position(self):
        a = self._held()
        assert a.market_value({}) == 0.0        # nothing valued
        assert a.unpriced_holdings({}) == [TICKER]

    def test_a_present_mark_values_normally(self):
        a = self._held()
        assert a.market_value({TICKER: 25.0}) == 25_000.0
        assert a.unpriced_holdings({TICKER: 25.0}) == []

    def test_closed_positions_are_not_reported_unpriced(self):
        a = self._held()
        a.holdings[TICKER] = 0
        assert a.unpriced_holdings({}) == []


class TestRiskGateRefusesAnIncompleteValuation:
    def _state(self, account):
        s = LifecycleState()
        s.start_trading_day(account, {TICKER: 25.0})
        return s

    def test_a_missing_mark_does_not_trip_the_drawdown_limit(self):
        a = Account(participant_id="retail_1", initial_cash=1_000_000.0)
        a.holdings[TICKER] = 1_000
        state = self._state(a)
        limits = RiskLimits(max_drawdown_pct=0.10)

        result = state.check_risk(a, {}, limits)          # mark missing
        assert result.ok, "a data gap must not gate a participant out of the run"
        assert state.unpriced_marks == 1

    def test_a_real_breach_is_still_caught(self):
        """The guard excuses a MISSING mark, never a genuine loss."""
        a = Account(participant_id="retail_1", initial_cash=1_000.0)
        a.holdings[TICKER] = 1_000                        # position dominates
        state = self._state(a)
        limits = RiskLimits(max_drawdown_pct=0.10)

        state.update(a, {TICKER: 25.0})
        assert not state.check_risk(a, {TICKER: 1.0}, limits).ok

    def test_drawdown_is_not_recorded_from_a_partial_mark(self):
        a = Account(participant_id="retail_1", initial_cash=1_000_000.0)
        a.holdings[TICKER] = 1_000
        state = self._state(a)
        state.update(a, {TICKER: 25.0})
        before = state.max_drawdown

        state.update(a, {})                               # mark missing
        assert state.max_drawdown == before
        assert state.unpriced_marks == 1


class TestCarryForwardAtThePriceSource:
    def test_a_bar_without_a_print_keeps_the_last_mark(self):
        from datetime import date

        from frontier_market.simulation.scenario import build_scenario

        sc = build_scenario(
            seed=7, start_date=date(2024, 1, 2), n_days=10, n_securities=10,
            domestic_per_archetype=1, with_market_makers=0,
        )
        sim = sc.simulation
        sim.step()
        first = sim.prices()
        assert first, "the tape must price something on the first bar"

        seen = set(first)
        while sim.step():
            now = sim.prices()
            assert seen <= set(now), "a previously priced name lost its mark"
            seen |= set(now)

    def test_no_participant_holds_an_unpriced_name_during_a_run(self):
        from datetime import date

        from frontier_market.simulation.scenario import build_scenario

        sc = build_scenario(
            seed=7, start_date=date(2024, 1, 2), n_days=20, n_securities=10,
            domestic_per_archetype=1, with_market_makers=1,
        )
        sim = sc.simulation
        while sim.step():
            px = sim.prices()
            for p in sim.participants:
                assert not p.account.unpriced_holdings(px)
