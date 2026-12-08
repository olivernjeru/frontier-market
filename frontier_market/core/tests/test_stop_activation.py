"""Opt-in stop-order self-activation in the MatchingEngine.

By default a stop is only checked when submitted; a later print that crosses
its trigger does not fire it, and an activated stop is returned to the caller
rather than matched. ``MatchingEngine(auto_activate_stops=True)`` makes a
crossing print fire and route the stop; the default (False) parks the stop and
never self-fires.
"""

from __future__ import annotations

import pytest

from frontier_market.core.orderbook.matching import MatchingEngine
from frontier_market.core.orderbook.order import OrderSide, OrderType

TK = "AAA"


def _seed_last_price(m: MatchingEngine, px: float = 25.0) -> None:
    """Cross a pair so the book has a last trade price."""
    m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 100, px, "seed_b")
    m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 100, px, "seed_s")


class TestLegacyDefault:
    def test_stop_parks_and_never_self_activates(self):
        m = MatchingEngine()  # default: auto_activate_stops=False
        _seed_last_price(m)
        stop, _ = m.submit_order(
            TK, OrderSide.SELL, OrderType.STOP, 100, None, "st", stop_price=24.5
        )
        # A print at 24.0 crosses the 24.5 trigger.
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 50, 24.0, "b1")
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 50, 24.0, "s1")
        assert any(o.order_id == stop.order_id for o in m.stop_orders[TK]), (
            "the default must leave the stop parked"
        )

    def test_flag_does_not_change_a_no_stop_market(self):
        def run(auto):
            m = MatchingEngine(auto_activate_stops=auto)
            m.submit_order("B", OrderSide.BUY, OrderType.LIMIT, 100, 10.0, "x")
            _o, t = m.submit_order("B", OrderSide.SELL, OrderType.LIMIT, 100, 10.0, "y")
            return m.get_or_create_book("B").last_trade_price, len(t)

        assert run(False) == run(True)


class TestAutoActivation:
    def _armed_engine(self):
        m = MatchingEngine(auto_activate_stops=True)
        _seed_last_price(m)
        stop, _ = m.submit_order(
            TK, OrderSide.SELL, OrderType.STOP, 100, None, "st", stop_price=24.5
        )
        # Resting bid to absorb the fired stop.
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 100, 24.0, "resting_bid")
        return m, stop

    def test_crossing_print_fires_and_executes_the_stop(self):
        m, stop = self._armed_engine()
        _o, trades = m.submit_order(
            TK, OrderSide.SELL, OrderType.LIMIT, 50, 24.0, "s1"
        )
        assert not any(o.order_id == stop.order_id for o in m.stop_orders[TK]), (
            "stop should have fired"
        )
        assert stop.status.name == "STOPPED"
        # The crossing print returns its own fill and the fired stop's fill.
        assert len(trades) >= 2

    def test_stop_that_is_not_crossed_stays_parked(self):
        m, stop = self._armed_engine()
        # A print at 24.6 does not cross the 24.5 sell-stop trigger.
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 10, 24.6, "b2")
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 10, 24.6, "s2")
        assert any(o.order_id == stop.order_id for o in m.stop_orders[TK])

    def test_stop_submitted_into_an_already_crossed_market_fires_immediately(self):
        m = MatchingEngine(auto_activate_stops=True)
        _seed_last_price(m, px=24.0)             # market already at 24.0
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 100, 24.0, "resting_bid")
        stop, trades = m.submit_order(
            TK, OrderSide.SELL, OrderType.STOP, 100, None, "st", stop_price=24.5
        )
        assert not any(o.order_id == stop.order_id for o in m.stop_orders[TK])
        assert trades, "an already-triggered stop must execute on submission"

    def test_buy_stop_fires_when_price_rises_through_trigger(self):
        m = MatchingEngine(auto_activate_stops=True)
        _seed_last_price(m, px=25.0)
        buy_stop, _ = m.submit_order(
            TK, OrderSide.BUY, OrderType.STOP, 100, None, "bs", stop_price=26.0
        )
        # Resting ask to fill the fired buy-stop.
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 100, 26.5, "resting_ask")
        # A print at 26.5 rises through the 26.0 trigger.
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 50, 26.5, "b3")
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 50, 26.5, "s3")
        assert not any(o.order_id == buy_stop.order_id for o in m.stop_orders[TK])

    def test_cascade_is_depth_bounded(self):
        # Two sell stops below the market both fire off one downward print,
        # without runaway recursion.
        m = MatchingEngine(auto_activate_stops=True)
        _seed_last_price(m, px=25.0)
        for i, sp in enumerate((24.5, 24.2)):
            m.submit_order(
                TK, OrderSide.SELL, OrderType.STOP, 50, None, f"st{i}", stop_price=sp
            )
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 200, 24.0, "deep_bid")
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 10, 24.0, "s1")
        assert m.stop_orders[TK] == [], "both crossed stops should have fired"


class TestStopValidity:
    """A stop keeps the caller's validity and expires like any order of it.

    The dates are trading days: 17 June 2024 is a holiday in FME's calendar, and
    a DAY order entered on a holiday belongs to the next session.
    """

    def _engine(self):
        from datetime import datetime

        from frontier_market.core.regulatory.engine import RegulatoryEngine

        reg = RegulatoryEngine.for_date("2024-06-19")
        m = MatchingEngine(regulatory_engine=reg, auto_activate_stops=True)
        start = datetime(2024, 6, 19, 10, 0)
        reg.set_simulation_time(start)
        reg.set_previous_close(TK, 100.0)
        m.set_time(start)
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 100, 100.0, "seed_b")
        m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 100, 100.0, "seed_s")
        return m, reg

    def _next_day_print_at_94(self, m, reg):
        from datetime import datetime

        m.expire_orders(as_of=datetime(2024, 6, 19, 15, 0))      # the close
        next_day = datetime(2024, 6, 20, 10, 0)
        reg.set_simulation_time(next_day)
        m.set_time(next_day)
        m.submit_order(TK, OrderSide.BUY, OrderType.LIMIT, 100, 94.0, "bid")
        _order, trades = m.submit_order(TK, OrderSide.SELL, OrderType.LIMIT, 50, 94.0, "seller")
        return trades

    def test_an_untriggered_day_stop_expires_at_the_close(self):
        m, reg = self._engine()
        stop, _ = m.submit_order(TK, OrderSide.SELL, OrderType.STOP, 100, None, "st",
                                 stop_price=95.0, validity="DAY")
        trades = self._next_day_print_at_94(m, reg)
        assert stop.status.name == "EXPIRED"
        assert m.stop_orders[TK] == []
        assert not any(t.seller_trader_id == "st" for t in trades)

    def test_a_gtc_stop_keeps_its_validity_and_survives_the_close(self):
        m, reg = self._engine()
        stop, _ = m.submit_order(TK, OrderSide.SELL, OrderType.STOP, 100, None, "st",
                                 stop_price=95.0, validity="GTC")
        assert stop.validity.name == "GTC" and stop.expiry_time is not None
        trades = self._next_day_print_at_94(m, reg)
        assert any(t.seller_trader_id == "st" for t in trades), "the GTC stop must fire"
