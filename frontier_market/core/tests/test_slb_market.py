"""
SLBMarket short-selling orchestration tests.

Covers borrow/match against finite synthetic-lender supply, rule gating
(archetype/era/eligibility/suspension/min-qty/10% cap), 110% collateral,
daily borrow-fee accrual + mark-to-market margin calls, cover/release, the
research toggle, and snapshot/restore.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.core.slb.market import (
    SLBMarket,
    SHORT_SELLING_EFFECTIVE_DATE,
)
from frontier_market.participants.substrate.account import Account


D = date(2024, 6, 19)  # a trading day after short selling began (29 December 2017)


def _mkt(**kw) -> SLBMarket:
    return SLBMarket(eligible_tickers={"MZIM"}, shares_issued={"MZIM": 1_000_000}, **kw)


def _acct(cash: float = 10_000_000.0) -> Account:
    return Account("fund_1", initial_cash=cash)


def test_open_short_borrows_and_locks_collateral():
    m, a = _mkt(), _acct()
    ok, why = m.open_short(a, "MZIM", 1000, 50.0, fee=100.0, sim_date=D, can_short_sell=True)
    assert ok, why
    assert a.holdings["MZIM"] == -1000
    assert a.collateral_posted == pytest.approx(1.10 * 50_000)  # 110% of notional
    assert a.equity({"MZIM": 50.0}) == pytest.approx(a.initial_cash - 100.0)
    assert m.aggregate_short_pct("MZIM") == pytest.approx(1000 / 1_000_000)


def test_gating_archetype_era_eligibility_suspension():
    m, a = _mkt(), _acct()
    assert not m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=False)[0]
    assert not m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=date(2010, 1, 1), can_short_sell=True)[0]
    assert not m.open_short(a, "ZZZZ", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]
    m.suspend_ticker("MZIM")
    assert not m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]


def test_min_quantity_and_participant_cap():
    m, a = _mkt(), _acct()
    # below SLB minimum (100)
    assert not m.open_short(a, "MZIM", 50, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]
    # 10% cap per participant: 1,000,000 issued -> 100,000. But lendable is only
    # 5% (50,000), so supply binds first; widen lendable to test the cap.
    m2 = _mkt(lendable_fraction=0.5)  # 500k lendable
    a2 = _acct(cash=10_000_000_000.0)
    ok, why = m2.open_short(a2, "MZIM", 120_000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    assert not ok and "short position cap" in why

def test_the_cap_is_per_participant():
    """Regulation 16(3): one participant at the cap does not block another."""
    m = _mkt(lendable_fraction=0.5)
    a = Account("fund_1", initial_cash=10_000_000_000.0)
    b = Account("fund_2", initial_cash=10_000_000_000.0)
    assert m.open_short(a, "MZIM", 100_000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]
    assert not m.open_short(a, "MZIM", 100, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]
    assert m.open_short(b, "MZIM", 100, 50.0, fee=0.0, sim_date=D, can_short_sell=True)[0]

def test_short_selling_starts_on_29_december_2017():
    """The date of the official supplement that prints the 2017 regulations."""
    m, a = _mkt(), _acct()
    assert SHORT_SELLING_EFFECTIVE_DATE == date(2017, 12, 29)
    assert not m.short_allowed_on(date(2017, 12, 28))
    assert m.short_allowed_on(date(2017, 12, 29))
    ok, why = m.validate("p", "MZIM", 100, date(2017, 12, 28), can_short_sell=True)
    assert not ok and why.endswith("before 29 December 2017)")


def test_finite_supply_borrow_can_fail():
    m, a = _mkt(), _acct(cash=10_000_000_000.0)
    # lendable = 5% of 1,000,000 = 50,000; ask for 60,000
    ok, why = m.open_short(a, "MZIM", 60_000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    assert not ok and "inventory" in why


def test_a_short_borrow_after_the_supply_check_raises(monkeypatch):
    """open_short checks the lendable supply before borrowing; if matching then
    fills less, the two disagree and the market raises rather than leave the
    matched loans open with no short booked."""
    m, a = _mkt(lendable_fraction=0.01), _acct()
    m.seed_lenders({"MZIM": 50.0})
    real = m._lendable("MZIM")
    monkeypatch.setattr(m, "seed_lenders", lambda *args, **kwargs: None)
    monkeypatch.setattr(m, "_lendable", lambda ticker: real + 1_000)
    with pytest.raises(RuntimeError, match="after the supply check passed"):
        m.open_short(a, "MZIM", real + 1_000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)


def test_an_account_refusal_after_the_borrow_raises(monkeypatch):
    """The account refuses a short only for reasons can_open_short checks first;
    a refusal after the borrow means the two disagree, so the market raises."""
    m, a = _mkt(), _acct()
    monkeypatch.setattr(a, "apply_short_open", lambda *args, **kwargs: False)
    with pytest.raises(RuntimeError, match="after its checks passed"):
        m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)


def test_daily_accrual_borrow_fee_and_mtm_release():
    m, a = _mkt(), _acct()
    m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    cash0, pnl0 = a.cash, a.realized_pnl
    # price falls to 40 -> short gain -> collateral marked down (released), borrow fee charged
    m.accrue_daily({"fund_1": a}, {"MZIM": 40.0}, D)
    assert a.collateral_posted == pytest.approx(1.10 * 1000 * 40.0, abs=1.0)
    assert a.realized_pnl < pnl0  # borrow fee reduces realized PnL


def test_margin_call_on_insufficient_cash():
    m = _mkt()
    # Tiny free cash: proceeds fund most collateral, but an adverse move needs more.
    a = Account("fund_1", initial_cash=6_000.0)
    ok, why = m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    assert ok, why
    # price jumps to 70 -> required collateral rises sharply; free cash can't cover
    m.accrue_daily({"fund_1": a}, {"MZIM": 70.0}, D)
    assert m.margin_calls and m.margin_calls[-1]["participant"] == "fund_1"


def test_cover_releases_collateral_and_reconciles():
    m, a = _mkt(), _acct()
    m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    a.apply_buy("MZIM", 1000, 45.0, fee=0.0, trade_date=D)  # cover at 45
    m.on_cover(a, "MZIM", 1000, short_mag_before=1000)
    assert a.holdings.get("MZIM", 0) == 0
    assert a.collateral_posted == pytest.approx(0.0)
    assert a.realized_pnl == pytest.approx(5000.0)  # (50-45)*1000
    assert a.equity({"MZIM": 45.0}) == pytest.approx(a.initial_cash + 5000.0)


def test_research_toggle_relaxes_kb():
    # enforce_rules=False allows shorting a non-Index-20 ticker, pre-2017, sub-100.
    m = SLBMarket(eligible_tickers={"MZIM"}, shares_issued={"ZZZZ": 1_000_000},
                  enforce_rules=False)
    a = _acct()
    # seed ZZZZ lendable by giving it issued shares + eligibility-free path
    m.eligible_tickers.add("ZZZZ")
    ok, why = m.open_short(a, "ZZZZ", 1000, 50.0, fee=0.0, sim_date=date(2010, 1, 1),
                           can_short_sell=True)
    assert ok, why


def test_snapshot_restore_roundtrip():
    m, a = _mkt(), _acct()
    m.open_short(a, "MZIM", 1000, 50.0, fee=0.0, sim_date=D, can_short_sell=True)
    snap = m.snapshot()
    m2 = _mkt()
    m2.restore(snap)
    assert m2.aggregate_short_pct("MZIM") == pytest.approx(m.aggregate_short_pct("MZIM"))
    assert m2._posted.get(("fund_1", "MZIM")) == pytest.approx(a.collateral_posted)


# --- checks before borrowing: locate (order entry) and can_open_short (fill) ---

def test_locate_answers_for_the_rules_and_todays_supply():
    m = _mkt()
    m.seed_lenders({"MZIM": 50.0}, D)
    assert m.locate("p", "MZIM", 1_000, D) == (True, "")
    ok, why = m.locate("p", "KIBE", 1_000, D)
    assert not ok and "eligible" in why
    ok, why = m.locate("p", "MZIM", 50, D)
    assert not ok and "minimum" in why
    # 60,000 is inside the 10 % short cap (100,000) but beyond the 5 % lendable.
    assert m.locate("p", "MZIM", 60_000, D) == (False, "insufficient lendable inventory")


def test_can_open_short_names_each_cause():
    m, a = _mkt(), _acct(cash=0.0)
    ok, why = m.can_open_short(a, "MZIM", 1_000, 50.0, 100.0, D)
    assert not ok and why == "insufficient collateral for short"
    a2 = _acct()
    a2.holdings["MZIM"] = 300.0                      # bought, not yet settled
    ok, why = m.can_open_short(a2, "MZIM", 1_000, 50.0, 100.0, D)
    assert not ok and why == "long position in MZIM still open"
    # The long part sold just before the short opens is taken into account.
    a2.settled_holdings["MZIM"] = 300.0
    assert m.can_open_short(a2, "MZIM", 1_000, 50.0, 100.0, D, long_sold=300.0) == (True, "")


def test_a_refused_short_leaves_no_loan_behind():
    m, a = _mkt(), _acct()
    a.holdings["MZIM"] = 300.0
    before = dict(m.matching.transactions)
    ok, why = m.open_short(a, "MZIM", 1_000, 50.0, fee=100.0, sim_date=D, can_short_sell=True)
    assert not ok and why == "long position in MZIM still open"
    assert m.matching.transactions == before
