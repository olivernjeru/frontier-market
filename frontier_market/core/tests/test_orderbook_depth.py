"""Order-book depth and the liquidity checks that read a level's totals.

A level caches its total and displayed quantities; the book fills resting orders
itself and tells the level (``PriceLevel.record_fill``). Depth shows the
displayed quantity, so an iceberg's hidden part is left out; the fill-or-kill
and MITO checks count it, because it trades.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from frontier_market.core.boards import BoardType
from frontier_market.core.orderbook.order import OrderStatus
from frontier_market.core.simulator import Simulator

_DAY = datetime(2024, 6, 19)


def _session():
    sim = Simulator.for_date("2024-06-19")
    sim.add_security("SEC", reference_price=100.0)
    sim.set_time(_DAY.replace(hour=8, minute=45))
    sim.start_trading_day()
    sim.set_time(_DAY.replace(hour=10, minute=0))
    return sim, sim.get_security("SEC").boards[BoardType.NORMAL]


def _resting(book) -> int:
    return sum(o.remaining_quantity for _price, level in book.asks.items() for o in level.orders)


@pytest.mark.unit
def test_depth_follows_a_partial_fill():
    sim, book = _session()
    sim.submit_order("SEC", "SELL", 100, price=100.0, trader_id="S1")
    sim.submit_order("SEC", "SELL", 100, price=100.0, trader_id="S2")
    sim.submit_order("SEC", "BUY", 150, price=100.0, trader_id="B")

    assert _resting(book) == 50
    assert book.get_depth()["asks"] == [{"price": 100.0, "quantity": 50, "orders": 1}]
    assert book.best_ask_quantity == 50


@pytest.mark.unit
def test_fill_or_kill_does_not_partly_fill_after_a_partial_fill():
    sim, _book = _session()
    sim.submit_order("SEC", "SELL", 100, price=100.0, trader_id="S1")
    sim.submit_order("SEC", "SELL", 100, price=100.0, trader_id="S2")
    sim.submit_order("SEC", "BUY", 100, price=100.0, trader_id="B0")   # 100 left

    _board, order, trades = sim.submit_order("SEC", "BUY", 150, price=100.0,
                                             trader_id="B", validity="FOK")
    assert order.status is OrderStatus.CANCELED
    assert order.filled_quantity == 0 and not trades


@pytest.mark.unit
def test_depth_shows_an_icebergs_slice_not_its_hidden_part():
    sim, book = _session()
    sim.submit_order("SEC", "SELL", 1_000, price=100.0, trader_id="S1",
                     is_iceberg=True, min_visible_pct=0.25)
    assert book.get_depth()["asks"][0]["quantity"] == 250
    assert book.get_l1()["ask_size"] == 250

    _board, _order, trades = sim.submit_order("SEC", "BUY", 300, price=100.0, trader_id="B")
    assert [t.quantity for t in trades] == [300]
    (iceberg,) = [o for _price, level in book.asks.items() for o in level.orders]
    assert (iceberg.remaining_quantity, iceberg.visible_quantity, iceberg.hidden_quantity) == (700, 250, 450)
    assert book.get_depth()["asks"][0]["quantity"] == 250


@pytest.mark.unit
def test_the_hidden_part_still_counts_for_fill_or_kill():
    sim, _book = _session()
    sim.submit_order("SEC", "SELL", 1_000, price=100.0, trader_id="S1",
                     is_iceberg=True, min_visible_pct=0.25)
    _board, order, trades = sim.submit_order("SEC", "BUY", 600, price=100.0,
                                             trader_id="B", validity="FOK")
    assert order.status is OrderStatus.FILLED and sum(t.quantity for t in trades) == 600


@pytest.mark.unit
def test_mito_is_market_if_touched():
    """Rule 5.8: a MITO is held until the price touches its trigger, then
    entered as a market order. A buy triggers when the price falls to it."""
    sim, _book = _session()
    sim.get_security("SEC").matching_engines[BoardType.NORMAL].auto_activate_stops = True
    # Board lots of 100: smaller orders would route to the odd-lot board.
    sim.submit_order("SEC", "SELL", 200, price=100.0, trader_id="S1")
    sim.submit_order("SEC", "BUY", 100, price=100.0, trader_id="B1")   # prints at 100

    _board, mit, trades = sim.submit_order(
        "SEC", "BUY", 100, price=None, trader_id="M", order_type="MITO",
        stop_price=95.0,
    )
    assert not trades and mit.status is not OrderStatus.FILLED  # held: 100 > 95

    sim.submit_order("SEC", "SELL", 100, price=95.0, trader_id="S2")
    _board, _o, trades = sim.submit_order("SEC", "BUY", 100, price=95.0, trader_id="B2")
    assert mit.status is OrderStatus.STOPPED  # touched at 95, entered
    fills = [t for t in trades if t.buyer_trader_id == "M"]
    assert sum(t.quantity for t in fills) == 100   # bought the 100 left at 100
    assert all(t.price == 100.0 for t in fills)


@pytest.mark.unit
def test_mfmo_fills_its_minimum_and_the_remainder_expires():
    """Rule 5.6: the stated minimum fills on entry, the remainder expires."""
    sim, book = _session()
    sim.submit_order("SEC", "SELL", 300, price=100.0, trader_id="S1")
    _board, order, trades = sim.submit_order(
        "SEC", "BUY", 500, price=None, trader_id="B", order_type="MFMO",
        min_quantity=200,
    )
    assert sum(t.quantity for t in trades) == 300
    assert order.status is OrderStatus.CANCELED      # the remainder expired
    assert not book.bids                              # nothing rests


@pytest.mark.unit
def test_an_mfmo_without_its_minimum_available_does_not_trade():
    sim, book = _session()
    sim.submit_order("SEC", "SELL", 100, price=100.0, trader_id="S1")
    _board, order, trades = sim.submit_order(
        "SEC", "BUY", 500, price=None, trader_id="B", order_type="MFMO",
        min_quantity=200,
    )
    assert not trades and order.status is OrderStatus.CANCELED
    assert _resting(book) == 100                      # the offer is untouched


@pytest.mark.unit
def test_mflo_rests_its_remainder_as_a_limit_order():
    """Rule 5.7: executes as a market order; the remainder rests at its limit."""
    sim, book = _session()
    sim.submit_order("SEC", "SELL", 200, price=100.0, trader_id="S1")
    _board, order, trades = sim.submit_order(
        "SEC", "BUY", 500, price=99.0, trader_id="B", order_type="MFLO",
        min_quantity=100,
    )
    assert sum(t.quantity for t in trades) == 200
    assert order.order_type.name == "LIMIT" and order.min_quantity is None
    assert book.best_bid == 99.0
