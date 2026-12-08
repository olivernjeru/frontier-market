"""Unit tests for the Account ledger (cash, T+3 settlement, cost basis, PnL)."""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.substrate.account import Account


def _acct(cash: float = 1_000_000.0) -> Account:
    return Account(participant_id="p", initial_cash=cash, settlement_lag_days=3)


def test_buy_reduces_cash_and_adds_unsettled_holdings():
    a = _acct()
    assert a.apply_buy("MZIM", 1000, 50.0, fee=1050.0, trade_date=date(2024, 1, 2))
    assert a.cash == pytest.approx(1_000_000 - 50_000 - 1050)
    assert a.holdings["MZIM"] == 1000
    assert a.settled_holdings.get("MZIM", 0) == 0
    assert not a.can_sell("MZIM", 1)  # unsettled


def test_insufficient_cash_buy_rejected():
    a = _acct(cash=10_000.0)
    assert not a.apply_buy("MZIM", 1000, 50.0, fee=1050.0, trade_date=date(2024, 1, 2))
    assert a.cash == 10_000.0
    assert "MZIM" not in a.holdings


def test_settlement_makes_shares_sellable():
    a = _acct()
    a.apply_buy("MZIM", 1000, 50.0, fee=0.0, trade_date=date(2024, 1, 2))
    a.process_settlements(date(2024, 1, 4))  # before T+3
    assert not a.can_sell("MZIM", 1000)
    a.process_settlements(date(2024, 1, 5))  # T+3
    assert a.can_sell("MZIM", 1000)


def test_cannot_sell_unsettled_shares():
    a = _acct()
    a.apply_buy("MZIM", 1000, 50.0, fee=0.0, trade_date=date(2024, 1, 2))
    assert not a.apply_sell("MZIM", 500, 55.0, fee=0.0)


def test_roundtrip_pnl_reconciles_with_equity():
    """After a full buy/sell roundtrip with fees, equity == initial + realized PnL."""
    a = _acct()
    a.apply_buy("MZIM", 1000, 50.0, fee=1050.0, trade_date=date(2024, 1, 2))
    a.process_settlements(date(2024, 1, 5))
    assert a.apply_sell("MZIM", 1000, 55.0, fee=1100.0, trade_date=date(2024, 1, 8))
    # realized = (55 - 51.05)*1000 - 1100 = 2850 (basis includes the 1050 buy fee)
    assert a.realized_pnl == pytest.approx(2850.0)
    assert a.holdings.get("MZIM", 0) == 0
    assert a.equity({"MZIM": 55.0}) == pytest.approx(a.initial_cash + a.realized_pnl)
    assert a.cumulative_fees == pytest.approx(2150.0)


def test_unrealized_pnl_and_market_value():
    a = _acct()
    a.apply_buy("MZIM", 1000, 50.0, fee=0.0, trade_date=date(2024, 1, 2))
    prices = {"MZIM": 60.0}
    assert a.market_value(prices) == pytest.approx(60_000)
    assert a.unrealized_pnl(prices) == pytest.approx(10_000)  # (60-50)*1000
    assert a.total_return(prices) == pytest.approx(
        a.equity(prices) / a.initial_cash - 1.0
    )


def test_snapshot_roundtrips_keys():
    a = _acct()
    a.apply_buy("MZIM", 100, 50.0, fee=10.0, trade_date=date(2024, 1, 2))
    snap = a.snapshot()
    assert snap["cash"] == a.cash
    assert snap["holdings"]["MZIM"] == 100
    assert len(snap["pending"]) == 1


# --------------------------------------------------------------- short selling
def test_short_open_records_negative_position_and_collateral():
    a = _acct()
    assert a.apply_short_open("MZIM", 100, 50.0, fee=10.0, collateral=5500.0)
    assert a.holdings["MZIM"] == -100
    assert a.cost_basis["MZIM"] == pytest.approx(49.9)  # (5000 - 10) / 100
    assert a.collateral_posted == pytest.approx(5500.0)
    # equity at entry == initial - open fee (collateral is locked but still equity)
    assert a.equity({"MZIM": 50.0}) == pytest.approx(a.initial_cash - 10.0)
    assert a.is_short("MZIM")


def test_short_roundtrip_pnl_reconciles_with_equity():
    a = _acct()
    a.apply_short_open("MZIM", 100, 50.0, fee=10.0, collateral=5500.0)
    # price falls to 40 -> cover
    assert a.apply_buy("MZIM", 100, 40.0, fee=8.0, trade_date=date(2024, 1, 2))
    assert a.holdings.get("MZIM", 0) == 0
    assert a.realized_pnl == pytest.approx(982.0)  # (49.9-40)*100 - 8
    a.release_collateral(5500.0)  # SLB layer releases on cover
    assert a.collateral_posted == pytest.approx(0.0)
    assert a.equity({"MZIM": 40.0}) == pytest.approx(a.initial_cash + a.realized_pnl)


def test_unrealized_pnl_sign_for_short():
    a = _acct()
    a.apply_short_open("MZIM", 100, 50.0, fee=0.0, collateral=5500.0)  # basis 50
    assert a.unrealized_pnl({"MZIM": 45.0}) == pytest.approx(500.0)   # profit when down
    assert a.unrealized_pnl({"MZIM": 55.0}) == pytest.approx(-500.0)  # loss when up


def test_buy_flips_short_to_long():
    a = _acct()
    a.apply_short_open("MZIM", 100, 50.0, fee=0.0, collateral=5500.0)
    assert a.apply_buy("MZIM", 150, 40.0, fee=0.0, trade_date=date(2024, 1, 2))
    assert a.holdings["MZIM"] == 50            # covered 100, long 50
    assert a.cost_basis["MZIM"] == pytest.approx(40.0)
    assert a.realized_pnl == pytest.approx(1000.0)  # (50-40)*100


def test_short_open_rejected_when_collateral_unaffordable():
    a = _acct(cash=100.0)
    # proceeds 5000, but needs 5500 collateral -> cash 100 + 5000 < 5500
    assert not a.apply_short_open("MZIM", 100, 50.0, fee=0.0, collateral=5500.0)
    assert "MZIM" not in a.holdings


def test_borrow_fee_reduces_cash_and_realized():
    a = _acct()
    a.apply_short_open("MZIM", 100, 50.0, fee=0.0, collateral=5500.0)
    cash_before, pnl_before = a.cash, a.realized_pnl
    a.accrue_borrow_fee(12.0)
    assert a.cash == pytest.approx(cash_before - 12.0)
    assert a.realized_pnl == pytest.approx(pnl_before - 12.0)


def test_collateral_in_snapshot_roundtrip():
    a = _acct()
    a.apply_short_open("MZIM", 100, 50.0, fee=0.0, collateral=5500.0)
    restored = Account.from_snapshot(a.snapshot())
    assert restored.collateral_posted == pytest.approx(5500.0)
    assert restored.holdings["MZIM"] == -100
    assert restored.equity({"MZIM": 50.0}) == pytest.approx(a.equity({"MZIM": 50.0}))


# ---------------------------------------------- locked sale proceeds

def _sold_under_lock(lock: bool) -> Account:
    a = Account(participant_id="p", initial_cash=1_000_000.0,
                settlement_lag_days=3, lock_sale_proceeds=lock)
    assert a.apply_buy("AAA", 1000, 100.0, 0.0, date(2024, 3, 1))
    a.process_settlements(date(2024, 3, 8))
    assert a.apply_sell("AAA", 1000, 100.0, 0.0, trade_date=date(2024, 3, 8))
    return a


def test_locked_proceeds_are_equity_but_not_free_cash():
    """A sale at an unchanged price must not read as a loss.

    With locked proceeds left out of ``equity_exchange``, this sale would show
    equity 1,000,000 -> 900,000 until T+N: a fake loss that grows with the
    cycle, which is the very quantity a settlement sweep measures.
    """
    px = {"AAA": 100.0}
    locked = _sold_under_lock(True)
    assert locked.unsettled_cash == pytest.approx(100_000.0)
    assert locked.cash == pytest.approx(900_000.0)            # not spendable
    assert not locked.can_buy(9_001, 100.0, 0.0)              # buying power excludes it
    assert locked.equity(px) == pytest.approx(1_000_000.0)    # but it is owned
    assert locked.total_return(px) == pytest.approx(0.0)
    assert locked.equity(px) == _sold_under_lock(False).equity(px)


def test_locked_proceeds_release_without_changing_equity():
    px = {"AAA": 100.0}
    a = _sold_under_lock(True)
    before = a.equity(px)
    a.process_settlements(date(2024, 3, 20))
    assert a.unsettled_cash == 0.0
    assert a.cash == pytest.approx(1_000_000.0)
    assert a.equity(px) == before


def test_pending_cash_lists_what_is_due_and_is_a_copy():
    a = _sold_under_lock(True)
    due = a.pending_cash
    assert [(c.settlement_date, c.amount, c.kind) for c in due] == [
        (a.settlement_date_for(date(2024, 3, 8)), 100_000.0, "sale")]
    assert sum(c.amount for c in due) == a.unsettled_cash
    due.clear()                                    # the caller's list, not the ledger
    assert len(a.pending_cash) == 1
    a.process_settlements(date(2024, 3, 20))
    assert a.pending_cash == []


# ---------------------------------------------------------------- order holds
def _settled(shares: int = 1000, price: float = 50.0) -> Account:
    """An account holding ``shares`` settled shares of MZIM bought at no fee."""
    a = _acct()
    assert a.apply_buy("MZIM", shares, price, fee=0.0, trade_date=date(2024, 1, 2))
    a.process_settlements(date(2024, 1, 5))
    return a


def test_hold_leaves_free_balances_and_keeps_equity():
    a = _settled()
    px = {"MZIM": 50.0}
    before = a.equity(px)
    assert a.hold("MZIM", cash=100_000.0, shares=400)
    assert a.cash == pytest.approx(850_000.0)
    assert a.held_cash == pytest.approx(100_000.0)
    assert a.settled_holdings["MZIM"] == 600
    assert a.held_shares == {"MZIM": 400}
    assert a.holdings["MZIM"] == 1000                     # still owned
    assert a.equity(px) == pytest.approx(before)
    assert not a.can_sell("MZIM", 601)                    # held shares are not free
    assert not a.can_buy(17_001, 50.0, 0.0)               # held cash is not free
    assert a.release("MZIM", cash=100_000.0, shares=400) == (100_000.0, 400)
    assert a.cash == pytest.approx(950_000.0)
    assert a.held_cash == 0.0 and a.held_shares == {}
    assert a.settled_holdings["MZIM"] == 1000


def test_hold_refuses_what_is_not_free():
    a = _acct(cash=10_000.0)
    assert not a.hold("MZIM", cash=10_001.0)
    assert not a.hold("MZIM", shares=1)
    assert a.cash == 10_000.0 and a.held_cash == 0.0 and a.held_shares == {}


def test_release_cannot_create_cash_or_shares():
    a = _settled(shares=100)
    a.hold("MZIM", cash=400.0, shares=60)
    assert a.release("MZIM", cash=900.0, shares=90) == (400.0, 60)
    assert a.cash == pytest.approx(1_000_000.0 - 5_000.0)
    assert a.settled_holdings["MZIM"] == 100


def test_holds_survive_a_snapshot():
    a = _settled()
    a.hold("MZIM", cash=12_345.0, shares=250)
    b = Account.from_snapshot(a.snapshot())
    assert b.snapshot() == a.snapshot()
    assert b.held_cash == 12_345.0 and b.held_shares == {"MZIM": 250}


def test_split_rescales_free_shares_and_keeps_held_ones():
    # The open sell keeps its quantity, so its 400 held shares stay held; the
    # other 600 settled shares double.
    a = _settled()
    a.hold("MZIM", shares=400)
    a.apply_share_ratio("MZIM", 2, 1, reference_price=50.0)
    assert a.holdings["MZIM"] == 2000
    assert a.held_shares == {"MZIM": 400}
    assert a.settled_holdings["MZIM"] == 1600


def test_consolidation_caps_held_shares_at_settled():
    # 1-for-2: 1,000 shares become 500, fewer than the 800 held.
    a = _settled()
    a.hold("MZIM", shares=800)
    a.apply_share_ratio("MZIM", 1, 2, reference_price=50.0)
    assert a.holdings["MZIM"] == 500
    assert a.held_shares == {"MZIM": 500}
    assert a.settled_holdings["MZIM"] == 0
    assert a.release("MZIM", shares=800) == (0.0, 500)


def test_held_cash_earns_deposit_interest():
    a = _acct()
    a.hold("MZIM", cash=400_000.0)
    assert a.accrue_cash_interest(0.0252, periods_per_year=252) == pytest.approx(100.0)


def test_a_dividend_is_paid_on_its_payment_date():
    """Income on the ex-date, cash on the payment date; equity counts the
    amount due in between."""
    from datetime import date as _date
    acct = Account("a", initial_cash=1_000.0)
    acct.holdings["T"] = 100.0
    acct.settled_holdings["T"] = 100.0
    eq = acct.equity({"T": 10.0})
    pay = _date(2024, 5, 3)
    assert acct.apply_cash_distribution("T", 0.5, pay) == 50.0
    assert acct.cash == 1_000.0 and acct.unsettled_cash == 50.0
    assert acct.equity({"T": 9.5}) == eq                 # price fell by the dividend
    acct.process_settlements(_date(2024, 5, 2))
    assert acct.cash == 1_000.0
    acct.process_settlements(pay)
    assert acct.cash == 1_050.0 and acct.unsettled_cash == 0.0
