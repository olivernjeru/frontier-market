"""Opening-auction residual handling.

These tests pin four properties of the pre-open path, each of which would fail
without an error:

1. **Uncrossed interest is parked at the open.** Every exit of ``run_auction``
   parks auction orders into the continuous book, including a one-sided
   pre-open and a book whose bid sits below the ask. Otherwise an order would
   stay ``PENDING``, full size and reported by ``get_active_orders``, yet sit in
   no price level and never trade. Pre-open entry exists so that non-crossing
   interest becomes the opening book.

2. **The residual is parked once.** ``end_auction`` re-runs ``run_auction`` for
   every ticker still queued; ``OrderBook._add_to_book`` is idempotent, so a
   partially filled remainder cannot appear twice in its price level (an
   800-share residual reported as 1,600 shares of depth).

3. **``validity`` reaches the book.** ``Simulator.submit_order`` forwards it,
   so IOC/FOK residual is canceled rather than parked: it must never rest.

4. **``get_active_orders`` does not mean "in the book".** It reports the
   submission registry — every order the book has seen that is still active.
   ``get_resting_orders`` answers "what is actually in the market".
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from frontier_market.core import OrderSide
from frontier_market.core.boards import BoardType
from frontier_market.core.orderbook import OrderType, OrderValidity
from frontier_market.core.simulator import Simulator

TRADING_DAY = date(2024, 6, 3)
# ``start_trading_day`` opens at 08:45 = PRE_TRADING, which does not allow
# order entry. Pre-open entry happens in the OPENING_AUCTION window (09:00
# onwards), so submit there. Auction entry is regulator-validated like any
# other entry, so submitting at 08:45 is correctly rejected.
ENTRY_TIME = datetime(2024, 6, 3, 9, 5)
AUCTION_TIME = datetime(2024, 6, 3, 9, 10)
CONTINUOUS_TIME = datetime(2024, 6, 3, 10, 0)
REF = 25.0


def _sim() -> Simulator:
    sim = Simulator.for_date(TRADING_DAY)
    sim.add_security("MZIM", REF)
    sim.start_trading_day()
    sim.start_opening_auction()
    sim.set_time(ENTRY_TIME)
    return sim


def _run_auction(sim: Simulator) -> None:
    sim.set_time(AUCTION_TIME)
    sim.run_opening_auction()
    sim.end_opening_auction()


def _book(sim: Simulator):
    return sim.securities["MZIM"].get_board(BoardType.NORMAL)


def _submit(sim, side, qty, price, trader, **kw):
    return sim.submit_order(
        ticker="MZIM",
        side=side,
        order_type=OrderType.LIMIT,
        price=price,
        quantity=qty,
        trader_id=trader,
        **kw,
    )


class TestUncrossedInterestBecomesTheOpeningBook:
    def test_one_sided_preopen_rests(self):
        """A lone pre-open bid must open the book, not vanish."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _run_auction(sim)

        book = _book(sim)
        assert len(book.get_resting_orders()) == 1
        assert book.best_bid == 25.20
        assert book.get_depth(1)["bids"][0]["quantity"] == 1000

    def test_two_sided_preopen_that_does_not_cross_rests_both(self):
        """Bid below ask is a healthy book, not a reason to discard it."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 24.90, "a")
        _submit(sim, OrderSide.SELL, 1000, 25.10, "b")
        _run_auction(sim)

        book = _book(sim)
        assert len(book.get_resting_orders()) == 2
        assert book.best_bid == 24.90
        assert book.best_ask == 25.10

    def test_parked_interest_is_tradeable_after_the_open(self):
        """The real symptom: the order existed but could never trade."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _run_auction(sim)

        sim.set_time(CONTINUOUS_TIME)
        _bt, order, trades = _submit(sim, OrderSide.SELL, 100, 25.20, "c")
        assert order.status.name == "FILLED"
        assert trades

    def test_active_orders_did_not_reveal_the_defect(self):
        """``get_active_orders`` reports the registry, so it looked fine."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _run_auction(sim)

        book = _book(sim)
        assert len(book.get_active_orders()) == len(book.get_resting_orders())


class TestResidualIsParkedExactlyOnce:
    def test_crossing_residual_is_not_double_counted(self):
        """``end_auction`` re-runs the auction; 800 must not report 1,600."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _submit(sim, OrderSide.SELL, 200, 25.00, "b")
        _run_auction(sim)

        book = _book(sim)
        resting = book.get_resting_orders()
        assert len(resting) == 1
        assert book.get_depth(1)["bids"][0]["quantity"] == 800
        assert resting[0].remaining_quantity == 800

    def test_no_order_appears_twice(self):
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _submit(sim, OrderSide.SELL, 200, 25.00, "b")
        _run_auction(sim)

        ids = [o.order_id for o in _book(sim).get_resting_orders()]
        assert len(ids) == len(set(ids))

    def test_add_to_book_is_idempotent(self):
        """The invariant lives in the book, so no caller can break it."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _run_auction(sim)

        book = _book(sim)
        order = book.get_resting_orders()[0]
        before = book.get_depth(1)["bids"][0]["quantity"]

        book._add_to_book(order)
        book._add_to_book(order)

        assert book.get_depth(1)["bids"][0]["quantity"] == before
        assert len(book.get_resting_orders()) == 1


class TestValidityReachesTheBook:
    @pytest.mark.parametrize("validity", [OrderValidity.IOC, OrderValidity.FOK])
    def test_execute_or_die_residual_never_rests(self, validity):
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a", validity=validity)
        _run_auction(sim)

        book = _book(sim)
        assert book.get_resting_orders() == []
        assert book.best_bid is None

    def test_simulator_forwards_validity(self):
        """It was a named parameter that was accepted and then dropped."""
        sim = _sim()
        _bt, order, _tr = _submit(
            sim, OrderSide.BUY, 100, 24.00, "a", validity=OrderValidity.IOC
        )
        assert order.validity == OrderValidity.IOC

    def test_day_validity_still_rests(self):
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a", validity=OrderValidity.DAY)
        _run_auction(sim)
        assert len(_book(sim).get_resting_orders()) == 1


class TestRestingAccessor:
    def test_reports_book_order(self):
        """Bids descending, then asks ascending."""
        sim = _sim()
        _submit(sim, OrderSide.BUY, 100, 24.80, "a")
        _submit(sim, OrderSide.BUY, 100, 24.90, "b")
        _submit(sim, OrderSide.SELL, 100, 25.20, "c")
        _submit(sim, OrderSide.SELL, 100, 25.10, "d")
        _run_auction(sim)

        prices = [o.price for o in _book(sim).get_resting_orders()]
        assert prices == [24.90, 24.80, 25.10, 25.20]

    def test_is_resting_tracks_the_price_level(self):
        sim = _sim()
        _submit(sim, OrderSide.BUY, 1000, 25.20, "a")
        _run_auction(sim)

        book = _book(sim)
        order = book.get_resting_orders()[0]
        assert book.is_resting(order)

        book.cancel_order(order.order_id)
        assert not book.is_resting(order)
        assert book.get_resting_orders() == []


class TestPriceLevelIdIndex:
    """Membership is O(1) so idempotency costs nothing per insertion.

    The index must agree with the deque after every mutation, or
    ``is_resting`` — and therefore ``_add_to_book`` — silently misbehaves.
    """

    def _level(self, sim):
        return _book(sim).bids[25.20]

    def test_index_matches_after_adds(self):
        sim = _sim()
        for i in range(5):
            _submit(sim, OrderSide.BUY, 100, 25.20, f"t{i}")
        _run_auction(sim)

        level = self._level(sim)
        assert level._ids == {o.order_id for o in level.orders}

    def test_index_matches_after_partial_fill(self):
        sim = _sim()
        for i in range(3):
            _submit(sim, OrderSide.BUY, 100, 25.20, f"t{i}")
        _run_auction(sim)

        sim.set_time(CONTINUOUS_TIME)
        _submit(sim, OrderSide.SELL, 150, 25.20, "s")

        book = _book(sim)
        level = book.bids.get(25.20)
        if level is not None:
            assert level._ids == {o.order_id for o in level.orders}
            assert level.order_count == len(level.orders)

    def test_index_matches_after_cancel(self):
        sim = _sim()
        for i in range(4):
            _submit(sim, OrderSide.BUY, 100, 25.20, f"t{i}")
        _run_auction(sim)

        book = _book(sim)
        victim = book.get_resting_orders()[1]
        book.cancel_order(victim.order_id)

        level = book.bids[25.20]
        assert level._ids == {o.order_id for o in level.orders}
        assert victim.order_id not in level

    def test_missing_id_lookup_is_a_miss_not_an_error(self):
        sim = _sim()
        _submit(sim, OrderSide.BUY, 100, 25.20, "a")
        _run_auction(sim)

        level = self._level(sim)
        assert "nope" not in level
        assert level.get_order("nope") is None
        assert level.remove_order("nope") is None
