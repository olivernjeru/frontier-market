"""Loop tests: corporate-action holder effects (no wealth leak),
deposit interest on idle cash, and replay/snapshot safety of both."""

from __future__ import annotations

from datetime import date, timedelta
from typing import List

import pytest

from frontier_market.core.corporate_actions import (
    BonusIssue,
    CashDividend,
    RightsIssue,
    StockSplit,
)
from frontier_market.participants.behaviors import build_behavior
from frontier_market.simulation.corporate_actions import (
    actions_by_step,
    apply_corporate_action,
)
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.snapshot import restore, snapshot
from frontier_market.simulation.tape import PriceTape
from frontier_market.participants.registry import ParticipantRegistry

TICKER = "MZIM"


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _adjusted_tape(action, n: int = 12, px: float = 100.0) -> PriceTape:
    """Flat tape with the action's price adjustment applied from its ex-bar,
    mirroring what apply_to_daily_prices does at world generation."""
    dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
    ex_idx = next(i for i, d in enumerate(dates) if d >= action.ex_date)
    factor = action.adjusted_reference_price(px) / px
    closes = {TICKER: [px if i < ex_idx else px * factor for i in range(n)]}
    volumes = {TICKER: [1e7] * n}
    return PriceTape(dates=dates, closes=closes, volumes=volumes)


def _buy_hold_roster(registry) -> List:
    return [
        registry.build_participant(
            "bh_1", "institutional", capital=50_000_000,
            behavior=build_behavior("buy_hold"),
        )
    ]


def _equity_curve(sim, participant_id: str) -> List[float]:
    curve = []
    while not sim.is_terminal():
        i = sim.current_index
        if not sim.step():
            break
        prices = sim.tape.prices_at(i)
        p = next(x for x in sim.participants if x.participant_id == participant_id)
        curve.append(p.equity(prices))
    return curve


class TestDividendLeak:
    DIV = CashDividend(
        ticker=TICKER, action_type=None,
        ex_date=date(2024, 3, 9), dividend_per_share=5.0,
    )

    def test_without_actions_holder_leaks_exactly_the_dividend(self, registry):
        tape = _adjusted_tape(self.DIV)
        sim = MarketSimulation(tape, _buy_hold_roster(registry), seed=7)
        curve = _equity_curve(sim, "bh_1")
        ex_idx = next(i for i, d in enumerate(tape.dates) if d >= self.DIV.ex_date)
        qty = sim.participants[0].account.holdings[TICKER]
        leak = curve[ex_idx - 1] - curve[ex_idx]
        assert qty > 0
        assert leak == pytest.approx(qty * 5.0)

    def test_with_actions_equity_is_continuous(self, registry):
        tape = _adjusted_tape(self.DIV)
        sim = MarketSimulation(
            tape, _buy_hold_roster(registry), seed=7, corporate_actions=[self.DIV],
        )
        curve = _equity_curve(sim, "bh_1")
        ex_idx = next(i for i, d in enumerate(tape.dates) if d >= self.DIV.ex_date)
        assert curve[ex_idx] == pytest.approx(curve[ex_idx - 1])
        # And the event was recorded.
        from frontier_market.infrastructure.event_store import EventType
        events = sim.event_log.of_type(EventType.CORPORATE_ACTION_APPLIED)
        assert len(events) == 1
        assert events[0].payload["action"] == "CASH_DIVIDEND"


class TestDividendPaymentDate:
    def test_cash_arrives_on_the_payment_date_and_equity_stays_continuous(self, registry):
        div = CashDividend(
            ticker=TICKER, action_type=None, ex_date=date(2024, 3, 9),
            dividend_per_share=5.0, payment_date=date(2024, 3, 13),
        )
        tape = _adjusted_tape(div)
        sim = MarketSimulation(tape, _buy_hold_roster(registry), seed=7, corporate_actions=[div])
        acct = sim.participants[0].account
        cash, eq, dates = [], [], []
        while not sim.is_terminal():
            i = sim.current_index
            sim.step()
            dates.append(tape.dates[i])
            cash.append(acct.cash)
            eq.append(acct.equity(tape.prices_at(i)))
        ex = next(k for k, d in enumerate(dates) if d >= div.ex_date)
        pay = next(k for k, d in enumerate(dates) if d >= div.payment_date)
        qty = acct.holdings[TICKER]
        assert eq[ex] == pytest.approx(eq[ex - 1])
        assert cash[ex] == pytest.approx(cash[ex - 1])               # not paid yet
        assert cash[pay] - cash[pay - 1] == pytest.approx(qty * 5.0)  # paid now


class TestSplit:
    SPLIT = StockSplit(
        ticker=TICKER, action_type=None,
        ex_date=date(2024, 3, 9), ratio_new=2, ratio_old=1,
    )

    def test_holdings_double_basis_halves_equity_continuous(self, registry):
        tape = _adjusted_tape(self.SPLIT)
        sim = MarketSimulation(
            tape, _buy_hold_roster(registry), seed=7, corporate_actions=[self.SPLIT],
        )
        acct = sim.participants[0].account
        # Run to just before the ex bar, capture, then cross it.
        ex_idx = next(i for i, d in enumerate(tape.dates) if d >= self.SPLIT.ex_date)
        for _ in range(ex_idx):
            sim.step()
        qty_before = acct.holdings[TICKER]
        basis_before = acct.cost_basis[TICKER]
        eq_before = acct.equity(tape.prices_at(ex_idx - 1))
        sim.step()
        assert acct.holdings[TICKER] == pytest.approx(qty_before * 2)
        assert acct.cost_basis[TICKER] == pytest.approx(basis_before / 2)
        assert acct.equity(tape.prices_at(ex_idx)) == pytest.approx(eq_before)


class TestRightsAndBonusAndShorts:
    def test_rights_sell_rights_credit_keeps_equity_continuous(self, registry):
        rights = RightsIssue(
            ticker=TICKER, action_type=None, ex_date=date(2024, 3, 9),
            rights_price=80.0, ratio_new=1, ratio_existing=5,
        )
        tape = _adjusted_tape(rights)
        sim = MarketSimulation(
            tape, _buy_hold_roster(registry), seed=7, corporate_actions=[rights],
        )
        curve = _equity_curve(sim, "bh_1")
        ex_idx = next(i for i, d in enumerate(tape.dates) if d >= rights.ex_date)
        assert curve[ex_idx] == pytest.approx(curve[ex_idx - 1])

    def test_bonus_share_ratio(self, registry):
        bonus = BonusIssue(
            ticker=TICKER, action_type=None, ex_date=date(2024, 3, 9),
            bonus_shares=1, per_existing=10,
        )
        acct = registry.build_participant("x", "institutional", capital=1.0).account
        acct.holdings[TICKER] = 100.0
        acct.settled_holdings[TICKER] = 100.0
        acct.cost_basis[TICKER] = 50.0
        payload = apply_corporate_action(acct, bonus, prev_close=100.0)
        assert payload["share_ratio"] == "11:10"
        assert acct.holdings[TICKER] == pytest.approx(110.0)
        assert acct.cost_basis[TICKER] == pytest.approx(50.0 / 1.1)

    def test_short_pays_manufactured_dividend(self, registry):
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=date(2024, 3, 9), dividend_per_share=5.0,
        )
        acct = registry.build_participant("s", "fund_manager", capital=1_000.0).account
        acct.holdings[TICKER] = -40.0
        cash_before = acct.cash
        payload = apply_corporate_action(acct, div, prev_close=100.0)
        assert payload["amount"] == pytest.approx(-200.0)
        assert acct.cash == pytest.approx(cash_before - 200.0)

    def test_no_position_no_effect(self, registry):
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=date(2024, 3, 9), dividend_per_share=5.0,
        )
        acct = registry.build_participant("n", "retail", capital=1_000.0).account
        assert apply_corporate_action(acct, div, prev_close=100.0) is None


class TestActionsByStep:
    def test_mapping_and_skips(self):
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(10)]
        tape = PriceTape(
            dates=dates, closes={TICKER: [100.0] * 10}, volumes={TICKER: [1e6] * 10},
        )
        on_first = CashDividend(TICKER, None, dates[0], dividend_per_share=1.0)
        between = CashDividend(TICKER, None, dates[3] + timedelta(hours=0), dividend_per_share=1.0)
        after_end = CashDividend(TICKER, None, dates[-1] + timedelta(days=5), dividend_per_share=1.0)
        mapped = actions_by_step(tape, [on_first, between, after_end])
        assert 0 not in mapped              # no prior bar -> dropped (as tape adjuster does)
        assert mapped[3] == [between]
        assert all(after_end not in v for v in mapped.values())


class TestCashInterest:
    def test_idle_cash_compounds_at_policy_rate(self, registry):
        n = 10
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={TICKER: [100.0] * n}, volumes={TICKER: [1e6] * n},
        )
        p = registry.build_participant(
            "idle", "retail", capital=1_000_000.0,
            behavior=build_behavior("value"),  # never buys on a flat tape
        )
        # Rate dated before the tape start: carry-forward lookup applies it.
        sim = MarketSimulation(
            tape, [p], seed=1,
            cash_interest_rates={date(2024, 1, 1): 0.252},
        )
        sim.run()
        expected = 1_000_000.0 * (1 + 0.252 / 252) ** n
        assert p.account.cash == pytest.approx(expected)
        assert p.account.cumulative_interest == pytest.approx(expected - 1_000_000.0)

    def test_off_by_default(self, registry):
        n = 5
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={TICKER: [100.0] * n}, volumes={TICKER: [1e6] * n},
        )
        p = registry.build_participant(
            "idle", "retail", capital=1_000_000.0, behavior=build_behavior("value"),
        )
        MarketSimulation(tape, [p], seed=1).run()
        assert p.account.cash == 1_000_000.0
        assert p.account.cumulative_interest == 0.0


class TestReplaySafety:
    def test_snapshot_restore_across_ex_date_is_bit_identical(self, registry):
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=date(2024, 3, 9), dividend_per_share=5.0,
        )
        tape = _adjusted_tape(div)

        def run(sim):
            while not sim.is_terminal():
                if not sim.step():
                    break
            return {p.participant_id: p.account.snapshot() for p in sim.participants}

        straight = MarketSimulation(
            tape, _buy_hold_roster(registry), seed=7, corporate_actions=[div],
            cash_interest_rates={date(2024, 1, 1): 0.10},
        )
        final_straight = run(straight)

        interrupted = MarketSimulation(
            tape, _buy_hold_roster(registry), seed=7, corporate_actions=[div],
            cash_interest_rates={date(2024, 1, 1): 0.10},
        )
        interrupted.step()
        interrupted.step()
        snap = snapshot(interrupted)
        interrupted.step()  # advance past the snapshot point...
        restore(interrupted, snap)  # ...then rewind
        final_interrupted = run(interrupted)
        assert final_straight == final_interrupted
