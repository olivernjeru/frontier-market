"""Enum-typed order fields are normalized on construction.

``Simulator.submit_order`` types ``side``, ``order_type`` and ``validity`` all
as ``Union[str, Enum]``. A string that reached the book uncoerced would cause
two failures:

- ``order.validity == OrderValidity.IOC`` would be False, so the auction's
  IOC/FOK guard would never fire and an IOC submitted pre-open would rest for
  the whole day;
- ``Order.to_dict()`` would raise ``AttributeError``, so every serialization
  path would crash for such an order.

Two structural decisions keep it out:

1. Normalization lives in ``Order.__post_init__``, so the invariant holds for
   every construction path.
2. ``MatchingEngine._NO_REST_VALIDITY`` holds enum members. Name matching
   would degrade to "no match" on a bad value without an error; member matching
   cannot, because ``__post_init__`` has already normalized or raised.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from frontier_market.core import OrderSide
from frontier_market.core.boards import BoardType
from frontier_market.core.orderbook import OrderType, OrderValidity
from frontier_market.core.orderbook.order import Order
from frontier_market.core.simulator import Simulator


def _sim():
    sim = Simulator.for_date(date(2024, 6, 3))
    sim.add_security("MZIM", 25.0)
    sim.start_trading_day()
    return sim


def _order(**kw):
    base = dict(
        ticker="MZIM",
        side="BUY",
        order_type="LIMIT",
        quantity=100,
        price=25.0,
        trader_id="t",
    )
    base.update(kw)
    return Order(**base)


class TestConstructionNormalizesEveryEnumField:
    def test_validity_string_becomes_an_enum(self):
        assert _order(validity="IOC").validity is OrderValidity.IOC

    def test_side_and_order_type_too(self):
        o = _order(side="sell", order_type="market", price=None)
        assert o.side is OrderSide.SELL
        assert o.order_type is OrderType.MARKET

    @pytest.mark.parametrize("spelling", ["IOC", "ioc", "Ioc"])
    def test_case_insensitive(self, spelling):
        assert _order(validity=spelling).validity is OrderValidity.IOC

    def test_enum_input_is_passed_through_unchanged(self):
        assert _order(validity=OrderValidity.GTC).validity is OrderValidity.GTC

    @pytest.mark.parametrize(
        "spelling,expected",
        [
            ("STOP_LIMIT", OrderType.STOP_LIMIT),
            ("STOP_LMT", OrderType.STOP_LIMIT),
            ("MARKET_TO_LIMIT", OrderType.MARKET_TO_LIMIT),
            ("MTL", OrderType.MARKET_TO_LIMIT),
        ],
    )
    def test_name_or_value_spelling_both_resolve(self, spelling, expected):
        """These members' value differs from their name, so name-only lookup
        rejected the value spelling."""
        o = _order(order_type=spelling, stop_price=24.0)
        assert o.order_type is expected

    def test_a_bad_value_raises_instead_of_passing_through(self):
        with pytest.raises(ValueError, match="not a valid OrderValidity"):
            _order(validity="NONSENSE")

    def test_serialization_no_longer_crashes(self):
        d = _order(validity="IOC").to_dict()
        assert d["validity"] == "IOC"
        assert d["side"] == "BUY"
        assert d["order_type"] == "LIMIT"


class TestSimulatorCoercesValidity:
    def test_submit_order_stores_an_enum(self):
        sim = _sim()
        sim.set_time(datetime(2024, 6, 3, 10, 0))
        _bt, order, _tr = sim.submit_order(
            ticker="MZIM",
            side="BUY",
            order_type="LIMIT",
            price=24.0,
            quantity=100,
            trader_id="a",
            validity="IOC",
        )
        assert order.validity is OrderValidity.IOC
        assert order.validity == OrderValidity.IOC


class TestStringAndEnumBehaveIdentically:
    """The defect was a divergence between two spellings of the same thing."""

    def _uncrossed_auction(self, validity):
        sim = _sim()
        sim.start_opening_auction()
        sim.set_time(datetime(2024, 6, 3, 9, 5))
        _bt, order, _tr = sim.submit_order(
            ticker="MZIM",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=25.20,
            quantity=1000,
            trader_id="a",
            validity=validity,
        )
        sim.set_time(datetime(2024, 6, 3, 9, 10))
        sim.run_opening_auction()
        sim.end_opening_auction()
        book = sim.securities["MZIM"].get_board(BoardType.NORMAL)
        return order.status.name, len(book.get_resting_orders())

    @pytest.mark.parametrize(
        "as_string,as_enum",
        [("IOC", OrderValidity.IOC), ("FOK", OrderValidity.FOK)],
    )
    def test_execute_or_die_is_refused_either_way(self, as_string, as_enum):
        """Rejected at entry now: auction order entry is regulator-validated,
        and IOC/FOK require a continuously matching session. Either spelling
        must reach the same verdict — that equivalence is the point."""
        assert self._uncrossed_auction(as_string) == ("REJECTED", 0)
        assert self._uncrossed_auction(as_enum) == ("REJECTED", 0)

    @pytest.mark.parametrize("validity", ["DAY", OrderValidity.DAY])
    def test_resting_validity_still_rests_either_way(self, validity):
        status, resting = self._uncrossed_auction(validity)
        assert (status, resting) == ("PENDING", 1)

    def test_a_string_ioc_no_longer_rests_all_day(self):
        """The reported symptom: a pre-open IOC showed as a live order."""
        status, resting = self._uncrossed_auction("IOC")
        assert resting == 0, "IOC must never rest"
        assert status == "REJECTED"


class TestAuctionGuardIsDefenseInDepth:
    """Entry rejection is the first line; the auction guard is the second.

    ``Simulator.submit_order`` refuses IOC/FOK outside continuous trading,
    so the residual guard is unreachable through it. It still matters, because
    the auction queue can be driven directly — and a guard that only works via
    one entry point is not an invariant.
    """

    def test_residual_guard_still_cancels_an_ioc_placed_directly(self):
        sim = _sim()
        sim.start_opening_auction()
        sim.set_time(datetime(2024, 6, 3, 9, 5))

        engine = sim.securities["MZIM"].matching_engines[BoardType.NORMAL]
        order = engine._queue_auction_order(
            "MZIM",
            OrderSide.BUY,
            OrderType.LIMIT,
            1000,
            25.20,
            "direct",
            validity=OrderValidity.IOC,
        )
        assert order.status.name == "REJECTED"


class TestGuardCannotBeSilentlyDisarmed:
    def test_no_rest_validity_holds_members_not_names(self):
        from frontier_market.core.orderbook.matching import MatchingEngine

        assert MatchingEngine._NO_REST_VALIDITY == frozenset(
            {OrderValidity.IOC, OrderValidity.FOK}
        )
        assert all(
            isinstance(v, OrderValidity)
            for v in MatchingEngine._NO_REST_VALIDITY
        )
