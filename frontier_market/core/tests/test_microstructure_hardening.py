"""
Microstructure hardening invariants
===================================

Locks in the order-entry safeguards: market-halt rejection (added), plus
self-trade prevention and MARKET-order balance expiry (already present in the
matching engine — verified here so they cannot silently regress).
"""

from __future__ import annotations

from frontier_market.core.simulator import Simulator
from frontier_market.core.orderbook.order import OrderSide, OrderType, OrderStatus


def _sim() -> Simulator:
    sim = Simulator.for_date("2024-06-19")  # a normal trading day
    sim.add_security("MZIM", reference_price=50.0)
    return sim


# ----------------------------------------------------------- market halt
def test_orders_rejected_during_market_halt():
    sim = _sim()
    reg = sim.regulatory_engine

    # Normal: order accepted (not rejected).
    _, order, _ = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=49.5, trader_id="A")
    assert order.status != OrderStatus.REJECTED

    # Trigger a market-wide circuit-breaker halt.
    reg.price_limits.trigger_market_halt(reg.current_datetime, duration_minutes=30)
    assert reg.price_limits.is_market_halted(reg.current_datetime)

    _, halted_order, trades = sim.submit_order(
        "MZIM", OrderSide.BUY, 1000, price=49.5, trader_id="A"
    )
    assert halted_order.status == OrderStatus.REJECTED
    assert halted_order.rejection_reason == "market_halted"
    assert trades == []

    # Clearing the halt restores order entry.
    reg.price_limits.clear_market_halt()
    _, ok_order, _ = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=49.5, trader_id="A")
    assert ok_order.status != OrderStatus.REJECTED


def test_a_security_halt_blocks_entry_for_the_session():
    # Rule 6.10.4: a halted security does not trade for the rest of the session.
    sim = _sim()
    sim.regulatory_engine.price_limits.trigger_security_halt("MZIM", reason="test")
    _, order, _ = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=49.5, trader_id="A")
    assert order.status == OrderStatus.REJECTED
    assert order.rejection_reason == "security_halted"


def test_a_halt_purges_pending_orders_and_the_next_session_has_no_limit():
    # Rules 6.10.5 and 6.10.6.
    sim = _sim()
    _, resting, _ = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=49.5, trader_id="A")
    assert resting.is_active
    sim.halt_security("MZIM", reason="announcement")
    assert not resting.is_active
    limits = sim.regulatory_engine.price_limits
    limits.start_new_session()
    assert not limits.is_security_halted("MZIM")
    ok, _price, reason = limits.check_price("MZIM", 1000.0)  # far outside +/-10 %
    assert ok and reason == "after_security_halt_rule_6_10_6"
    limits.start_new_session()
    assert not limits.check_price("MZIM", 1000.0)[0]  # one session only


# --------------------------------------------------- self-trade prevention
def test_self_trade_prevented_same_trader():
    sim = _sim()
    # Resting sell from trader A.
    sim.submit_order("MZIM", OrderSide.SELL, 1000, price=50.0, trader_id="A")
    # Crossing buy from the same trader A -> no self-trade.
    _, _, trades = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=50.0, trader_id="A")
    assert trades == []


def test_different_traders_do_trade():
    sim = _sim()
    sim.submit_order("MZIM", OrderSide.SELL, 1000, price=50.0, trader_id="A")
    _, _, trades = sim.submit_order("MZIM", OrderSide.BUY, 1000, price=50.0, trader_id="B")
    assert len(trades) >= 1


# ------------------------------------------------- MARKET balance expiry
def test_market_order_balance_expires_no_resting_order():
    sim = _sim()
    # Market buy with an empty book -> nothing to fill, balance must expire
    #, leaving no resting bid.
    sim.submit_order("MZIM", OrderSide.BUY, 1000, price=None, trader_id="A",
                     order_type=OrderType.MARKET)
    book = sim.get_order_book("MZIM")
    bids = book.get("bids", []) if isinstance(book, dict) else []
    assert not bids  # no resting bid from an unfilled market order


def test_an_announcement_or_ex_date_session_trades_without_the_limit():
    # Rule 5.10.5(i)-(ii): the caller that knows the event declares it.
    from frontier_market.core.regulatory.price_limits import (
        LIMIT_EXEMPT_ANNOUNCEMENT,
    )
    sim = _sim()
    limits = sim.regulatory_engine.price_limits
    assert not limits.check_price("MZIM", 70.0)[0]          # 40 % above 50
    limits.exempt_from_limits("MZIM", LIMIT_EXEMPT_ANNOUNCEMENT)
    ok, _price, reason = limits.check_price("MZIM", 70.0)
    assert ok and reason == LIMIT_EXEMPT_ANNOUNCEMENT
    limits.start_new_session()
    assert not limits.check_price("MZIM", 70.0)[0]          # the next session's limit


def test_a_security_untraded_for_over_three_months_trades_without_the_limit():
    # Rule 5.10.5(iii), from the trade dates the rules record.
    from datetime import date

    sim = _sim()
    limits = sim.regulatory_engine.price_limits
    limits.record_trade("MZIM", date(2024, 1, 31))
    limits.start_new_session(date(2024, 4, 30))              # exactly three months
    assert not limits.check_price("MZIM", 70.0)[0]
    limits.start_new_session(date(2024, 5, 1))               # over three months
    assert limits.check_price("MZIM", 70.0) == (
        True, 70.0, "untraded_over_three_months_rule_5_10_5_iii",
    )
