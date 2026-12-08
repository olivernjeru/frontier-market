"""
FME Order Representation
========================

Defines the Order class and related enums for the limit order book.

Order Types:
------------
- LIMIT: Execute at specified price or better
- MARKET: Execute immediately at best available
- STOP: Activated when stop price is reached
- STOP_LIMIT: Stop order that becomes limit order
- ICEBERG: Large order with hidden quantity

Order Validity:
---------------
- DAY: Expires at 15:00
- GTC: Good Till Canceled (30 days max)
- GTD: Good Till Date
- IOC: Immediate Or Cancel
- FOK: Fill Or Kill

Note: OrderValidity is imported from trading_sessions, its single source of truth.
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, TYPE_CHECKING
from uuid import NAMESPACE_OID, uuid5

# Import OrderValidity from canonical location to avoid duplication
from ..regulatory.trading_sessions import OrderValidity


class OrderSide(Enum):
    """Order side (buy or sell)."""

    BUY = "BUY"
    SELL = "SELL"


class OrderType(Enum):
    """Order type per R2025 Rules 5 and 7.4, the trading rules FME follows."""

    LIMIT = "LIMIT"              # Limit order
    MARKET = "MARKET" # Market order — unexecuted balance expires
    MARKET_TO_LIMIT = "MTL" # Market-to-Limit — balance queued as limit
    MFMO = "MFMO"               # Minimum Fill Market Order — a stated minimum fills on entry, the remainder expires (Rule 5.6)
    MFLO = "MFLO"               # Minimum Fill Limit Order — a stated minimum fills on entry, the remainder rests at the limit (Rule 5.7)
    MITO = "MITO"               # Market If Touched — held until the price touches its trigger, then a market order (Rule 5.8)
    STOP = "STOP"                # Stop order (becomes market)
    STOP_LIMIT = "STOP_LMT"     # Stop-limit order
    ICEBERG = "ICEBERG"          # Iceberg order (hidden qty)


class OrderStatus(Enum):
    """Order status."""

    NEW = "NEW"  # Just created
    PENDING = "PENDING"  # In order book
    PARTIALLY_FILLED = "PARTIAL"  # Partially executed
    FILLED = "FILLED"  # Fully executed
    CANCELED = "CANCELED"  # Canceled by user
    REJECTED = "REJECTED"  # Rejected by system
    EXPIRED = "EXPIRED"  # Order expired
    STOPPED = "STOPPED"  # Stop triggered, pending execution


# OrderValidity is imported from trading_sessions.py (its single source of truth).


def _coerce_enum(value, enum_cls):
    """Return ``value`` as a member of ``enum_cls``, accepting its name or value.

    Callers legitimately pass strings — ``Simulator.submit_order`` is typed
    ``Union[str, OrderValidity]`` and friends. Name is tried first because that
    is the convention the simulator already used; value is tried second so the
    members whose value differs from their name (``MARKET_TO_LIMIT`` -> "MTL",
    ``STOP_LIMIT`` -> "STOP_LMT") are reachable by either spelling.
    """
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        key = value.upper()
        try:
            return enum_cls[key]
        except KeyError:
            pass
        for member in enum_cls:
            if member.value.upper() == key:
                return member
        raise ValueError(
            f"{value!r} is not a valid {enum_cls.__name__} "
            f"(expected one of {[m.name for m in enum_cls]})"
        )
    return value


#: Namespace for content-derived order ids. Fixed so the derivation is stable
#: across processes and Python versions -- a per-run namespace would defeat the
#: point.
_ORDER_ID_NAMESPACE = uuid5(NAMESPACE_OID, "frontier_market.orderbook.order")


def _derived_order_id(order: "Order") -> str:
    """Deterministic id for an order built outside a book.

    uuid5 over the fields that describe the order, so the same order in the
    same run replays to the same id. ``OrderBook`` overrides it with a
    book-scoped counter, which is both collision-free and readable; this exists
    so that no construction path anywhere falls back to randomness.
    """
    key = "|".join(str(part) for part in (
        order.ticker, order.side.name, order.order_type.name, order.quantity,
        order.price, order.stop_price, order.trader_id, order.broker_id,
        order.validity.name, order.submit_time.isoformat(),
    ))
    return str(uuid5(_ORDER_ID_NAMESPACE, key))


@dataclass(slots=True)
class Order:
    """
    Represents a single order in the limit order book.

    Attributes:
        order_id: Unique order identifier
        ticker: Stock ticker symbol
        side: BUY or SELL
        order_type: LIMIT, MARKET, STOP, etc.
        price: Limit price (None for market orders)
        quantity: Total order quantity
        filled_quantity: Quantity already filled
        hidden_quantity: Hidden quantity (for iceberg)
        trader_id: Trader/agent identifier
        broker_id: Broker identifier
        validity: Order validity (DAY, GTC, etc.)
        status: Current order status
        submit_time: Order submission time
        expiry_time: Order expiry time
        stop_price: Trigger price (stop orders; a MITO's touch price)
        min_quantity: The stated minimum an MFMO or MFLO must fill on entry
            (None: one share)
        is_iceberg: Whether order is iceberg type
        min_visible: Minimum visible quantity for iceberg
    """

    # Core attributes
    ticker: str
    side: OrderSide
    order_type: OrderType
    quantity: int
    trader_id: str

    # Pricing
    price: Optional[float] = None
    stop_price: Optional[float] = None
    min_quantity: Optional[int] = None

    # Execution state
    filled_quantity: int = 0
    average_fill_price: float = 0.0

    # Iceberg support
    hidden_quantity: int = 0
    is_iceberg: bool = False
    min_visible_pct: float = 0.25  # 25% minimum visible

    # Identification
    #: Identity, deterministic by default. Order ids are not private: they
    #: propagate into ``Trade.buyer_order_id`` / ``seller_order_id``, so a
    #: random id would make nothing downstream of a fill comparable between
    #: two identical runs. As for ``EventLog``'s ``run_id`` / ``event_id``:
    #: derive, do not randomize.
    #:
    #: ``OrderBook`` overrides this with a book-scoped counter
    #: (``O-<TICKER>:<BOARD>-00000001``) the moment an order is submitted, which
    #: is the id that actually circulates. This default covers orders built
    #: outside a book (the OTC dealer path, tests): a uuid5 over the order's own
    #: content, so identical inputs give an identical id and a run replays
    #: byte-for-byte. Content-identical orders would collide, which is exactly
    #: why the book assigns its own rather than trusting this.
    order_id: str = ""
    broker_id: Optional[str] = None

    # Validity
    validity: OrderValidity = OrderValidity.DAY
    status: OrderStatus = OrderStatus.NEW

    # Timestamps
    submit_time: datetime = field(default_factory=datetime.now)
    expiry_time: Optional[datetime] = None
    last_update_time: Optional[datetime] = None
    #: Target date for ``OrderValidity.GTD``, the one validity whose horizon
    #: cannot be derived from the submit time. ``OrderBook.submit_order``
    #: passes it to ``calculate_order_expiry``, which needs a target for GTD.
    gtd_date: Optional[datetime] = None

    # Flags
    is_amendment: bool = False
    original_order_id: Optional[str] = None
    is_omnibus: bool = False # Omnibus accounts exempt from self-trade prevention

    # Rejection / cancellation reason (populated when status transitions to REJECTED or CANCELED)
    rejection_reason: Optional[str] = None

    def __post_init__(self):
        """Validate and initialize order."""
        # Normalize the enum-typed fields first — every check below reads them.
        #
        # ``Simulator.submit_order`` types all three as ``Union[str, Enum]``.
        # A string that reached the book uncoerced would compare unequal to
        # every ``OrderValidity`` member: that would disable the auction's
        # IOC/FOK guard without an error (an IOC would rest all day) and make
        # ``to_dict()`` raise ``AttributeError``. Normalizing here makes the
        # invariant hold for every construction path, not just the ones that
        # coerce.
        self.side = _coerce_enum(self.side, OrderSide)
        self.order_type = _coerce_enum(self.order_type, OrderType)
        self.validity = _coerce_enum(self.validity, OrderValidity)

        # Validate order type requirements
        if self.order_type == OrderType.LIMIT and self.price is None:
            raise ValueError("Limit orders require a price")

        # A price on a pure market order is meaningless; accepting and
        # discarding it would read as a limit that does not bind. A MITO is
        # entered as a market order once its trigger is touched, so it has no
        # limit either: filling a buy at an ask of 200 against a supplied 100
        # would be correct. Rejecting the price is safe because neither type
        # has any use for it.
        #
        # Not extended to the other market-family types, whose use of
        # ``price`` differs: MFLO requires a price (its remainder rests there),
        # MARKET_TO_LIMIT reads ``price`` in its no-execution fallback. "Market
        # type" does not uniformly mean "price is ignored".
        if self.order_type in (OrderType.MARKET, OrderType.MITO):
            if self.price is not None:
                raise ValueError(
                    f"{self.order_type.name} orders execute at the best "
                    f"available price and cannot carry a limit "
                    f"(got price={self.price!r}). Use LIMIT, or MFLO if you "
                    f"want an unfilled remainder to rest at a limit."
                )

        if self.order_type == OrderType.MFLO and self.price is None:
            raise ValueError("MFLO orders require a limit price for unfilled remainder")

        if self.order_type == OrderType.MITO and self.stop_price is None:
            raise ValueError("MITO orders require a trigger price (stop_price)")

        if self.min_quantity is not None:
            if self.order_type not in (OrderType.MFMO, OrderType.MFLO):
                raise ValueError("min_quantity applies to MFMO and MFLO orders only")
            if not 1 <= self.min_quantity <= self.quantity:
                raise ValueError(
                    f"min_quantity must be between 1 and the quantity "
                    f"({self.quantity}), got {self.min_quantity}"
                )

        if self.order_type in (OrderType.STOP, OrderType.STOP_LIMIT):
            if self.stop_price is None:
                raise ValueError("Stop orders require a stop price")

        # Enforce iceberg minimum 25% disclosed quantity
        if self.is_iceberg and self.min_visible_pct < 0.25:
            raise ValueError(
                f"Iceberg orders require minimum 25% disclosed quantity, "
                f"got {self.min_visible_pct:.0%}"
            )

        # Initialize iceberg hidden quantity
        if self.is_iceberg and self.hidden_quantity == 0:
            visible = int(self.quantity * self.min_visible_pct)
            self.hidden_quantity = self.quantity - visible

        # Derived identity — see the ``order_id`` field comment.
        if not self.order_id:
            self.order_id = _derived_order_id(self)

    @property
    def remaining_quantity(self) -> int:
        """Quantity still to be filled."""
        return self.quantity - self.filled_quantity

    @property
    def visible_quantity(self) -> int:
        """Quantity visible in order book (for iceberg orders)."""
        if self.is_iceberg:
            return min(
                int(self.quantity * self.min_visible_pct), self.remaining_quantity
            )
        return self.remaining_quantity

    @property
    def is_buy(self) -> bool:
        """Whether this is a buy order."""
        return self.side == OrderSide.BUY

    @property
    def is_sell(self) -> bool:
        """Whether this is a sell order."""
        return self.side == OrderSide.SELL

    @property
    def is_market_order(self) -> bool:
        """Whether this is a market-type order (executes at best available)."""
        return self.order_type in (
            OrderType.MARKET,
            OrderType.MARKET_TO_LIMIT,
            OrderType.MFMO,
            OrderType.MFLO,
            OrderType.MITO,
        )

    @property
    def is_limit_order(self) -> bool:
        """Whether this is a limit order."""
        return self.order_type == OrderType.LIMIT

    @property
    def is_stop_order(self) -> bool:
        """Whether this is a stop order."""
        return self.order_type in (OrderType.STOP, OrderType.STOP_LIMIT)

    @property
    def is_active(self) -> bool:
        """Whether order is active (can be filled)."""
        return self.status in (
            OrderStatus.NEW,
            OrderStatus.PENDING,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.STOPPED,
        )

    @property
    def is_complete(self) -> bool:
        """Whether order is complete (no more fills possible)."""
        return self.status in (
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
        )

    def fill(
        self, quantity: int, price: float, at: Optional[datetime] = None
    ) -> int:
        """
        Record a fill against this order.

        Args:
            quantity: Quantity filled
            price: Fill price
            at: Simulated time of the fill. ``None`` leaves
                ``last_update_time`` alone rather than stamping the wall clock,
                which would give a 1935 order a present-day update time and
                make two identical runs disagree. The book passes its own
                clock. Nothing in the package reads ``last_update_time``.

        Returns:
            Actual quantity filled (may be less than requested)
        """
        # Can't fill more than remaining
        fill_qty = min(quantity, self.remaining_quantity)

        if fill_qty <= 0:
            return 0

        # Update average fill price
        old_value = self.filled_quantity * self.average_fill_price
        new_value = fill_qty * price
        self.filled_quantity += fill_qty
        self.average_fill_price = (old_value + new_value) / self.filled_quantity

        # Update status
        if self.remaining_quantity == 0:
            self.status = OrderStatus.FILLED
        else:
            self.status = OrderStatus.PARTIALLY_FILLED

        self.last_update_time = at

        # For iceberg orders, replenish visible quantity
        if self.is_iceberg and self.remaining_quantity > 0:
            self._replenish_iceberg()

        return fill_qty

    def _replenish_iceberg(self) -> None:
        """Replenish visible quantity from hidden for iceberg orders."""
        if not self.is_iceberg:
            return

        # Move from hidden to visible
        visible = self.visible_quantity
        remaining = self.remaining_quantity

        if visible < remaining:
            self.hidden_quantity = remaining - visible

    def cancel(self, reason: str = "", at: Optional[datetime] = None) -> bool:
        """
        Cancel this order.

        Args:
            reason: Cancellation reason

        Returns:
            True if order was canceled
        """
        if self.is_complete:
            return False

        self.status = OrderStatus.CANCELED
        self.last_update_time = at
        if reason:
            self.rejection_reason = reason
        return True

    def reject(self, reason: str = "", at: Optional[datetime] = None) -> None:
        """Reject this order."""
        self.status = OrderStatus.REJECTED
        self.last_update_time = at
        if reason:
            self.rejection_reason = reason

    def expire(self, at: Optional[datetime] = None) -> None:
        """Mark order as expired."""
        if not self.is_complete:
            self.status = OrderStatus.EXPIRED
            self.last_update_time = at

    def activate_stop(self) -> None:
        """Activate a parked order: a stop's or a MITO's trigger has been
        reached. A stop or MITO becomes a market order, a stop-limit a limit
        order."""
        if self.is_stop_order or self.order_type == OrderType.MITO:
            self.status = OrderStatus.STOPPED
            if self.order_type in (OrderType.STOP, OrderType.MITO):
                self.order_type = OrderType.MARKET
            else:  # STOP_LIMIT
                self.order_type = OrderType.LIMIT

    def amend(
        self,
        new_price: Optional[float] = None,
        new_quantity: Optional[int] = None,
    ) -> "Order":
        """
        Create an amended order (cancels this one).

        Price/Time Priority: Amendment loses time priority.

        Args:
            new_price: New price (or keep existing)
            new_quantity: New quantity (or keep existing)

        Returns:
            New amended order

        What an amendment must not do
        -----------------------------
        **Re-expose filled quantity.** An amendment re-prices what is left, so
        the default is ``remaining_quantity``, not the original ``quantity``:
        amending a 1,000-share order with 400 filled gives 600, not a fresh
        1,000 that would put 400 already-bought shares back into the market. An
        explicit ``new_quantity`` is taken at face value, and is validated
        against the remaining size by the caller
        (``MarketSimulation.amend_order`` re-checks archetype constraints).

        **Drop flags.** Every field that describes the order rather than its
        execution state must survive, including ``is_omnibus`` (dropping it
        would put an omnibus account back under self-trade prevention) and
        ``min_visible_pct`` (resetting it would change an iceberg's
        disclosure). ``test_amend_carries_every_descriptive_field`` checks the
        construction below field by field against ``Order``'s own field list,
        so a new field cannot be forgotten here.

        Not carried: ``filled_quantity`` / ``average_fill_price``
        (execution state belongs to the canceled original), ``order_id``,
        ``status``, ``submit_time`` and ``last_update_time`` (the amendment is
        a new order and loses time priority), and ``rejection_reason``.
        """
        if self.is_complete:
            raise ValueError("Cannot amend completed order")

        remaining = self.remaining_quantity

        # Cancel original
        self.cancel("Amended")

        # Create new order
        amended = Order(
            ticker=self.ticker,
            side=self.side,
            order_type=self.order_type,
            price=new_price if new_price is not None else self.price,
            quantity=new_quantity if new_quantity is not None else remaining,
            trader_id=self.trader_id,
            broker_id=self.broker_id,
            validity=self.validity,
            expiry_time=self.expiry_time,
            gtd_date=self.gtd_date,
            stop_price=self.stop_price,
            is_iceberg=self.is_iceberg,
            min_visible_pct=self.min_visible_pct,
            is_omnibus=self.is_omnibus,
            is_amendment=True,
            original_order_id=self.order_id,
            # Inherit rather than default to the wall clock. The book restamps
            # both the id and the time when the amendment is re-submitted; this
            # only has to be deterministic for a bare ``Order.amend`` caller.
            submit_time=self.submit_time,
        )

        return amended

    def to_dict(self) -> dict:
        """Convert order to dictionary."""
        return {
            "order_id": self.order_id,
            "ticker": self.ticker,
            "side": self.side.value,
            "order_type": self.order_type.value,
            "price": self.price,
            "quantity": self.quantity,
            "filled_quantity": self.filled_quantity,
            "remaining_quantity": self.remaining_quantity,
            "average_fill_price": self.average_fill_price,
            "trader_id": self.trader_id,
            "broker_id": self.broker_id,
            "status": self.status.value,
            "validity": self.validity.value,
            "submit_time": self.submit_time.isoformat(),
            "expiry_time": self.expiry_time.isoformat() if self.expiry_time else None,
            "is_iceberg": self.is_iceberg,
            "visible_quantity": self.visible_quantity,
        }
