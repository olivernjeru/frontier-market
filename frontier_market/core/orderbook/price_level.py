"""
Price Level Implementation
==========================

A price level contains all orders at a specific price in the order book.
Orders within a price level are maintained in FIFO (time priority) order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional
from collections import deque

from .order import Order, OrderSide


@dataclass
class PriceLevel:
    """
    Represents a single price level in the order book.

    Orders at the same price are queued in time priority (FIFO).

    Attributes:
        price: The price for this level
        side: BUY or SELL
        orders: Queue of orders at this price
        total_quantity: Sum of all order quantities
        visible_quantity: Sum of visible quantities (for iceberg)
    """

    price: float
    side: OrderSide
    orders: deque = field(default_factory=deque)

    # Cached aggregates
    _total_quantity: int = 0
    _visible_quantity: int = 0
    _order_count: int = 0
    # O(1) membership index. Every mutation of ``self.orders`` happens inside
    # this class, so this set is maintained exactly where the aggregates above
    # are: incrementally at the four incremental sites, rebuilt wherever
    # ``_recalculate_aggregates`` runs. Without it, ``OrderBook.is_resting``
    # scans the level and insertion degrades to O(n^2) on a deep level (4,000
    # orders at one price took 833ms; a thin market stacking at a round number
    # or a limit-band edge reaches that for real).
    _ids: set = field(default_factory=set)

    def __post_init__(self):
        """Initialize order queue if needed."""
        if not isinstance(self.orders, deque):
            self.orders = deque(self.orders)
        self._recalculate_aggregates()

    @property
    def total_quantity(self) -> int:
        """Total quantity at this price level."""
        return self._total_quantity

    @property
    def visible_quantity(self) -> int:
        """Visible quantity (excludes hidden iceberg portions)."""
        return self._visible_quantity

    @property
    def order_count(self) -> int:
        """Number of orders at this price level."""
        return self._order_count

    @property
    def is_empty(self) -> bool:
        """Whether this price level has no orders."""
        return len(self.orders) == 0

    @property
    def first_order(self) -> Optional[Order]:
        """Get the first (highest priority) order."""
        if self.is_empty:
            return None
        return self.orders[0]

    def _recalculate_aggregates(self) -> None:
        """Recalculate aggregate quantities."""
        self._total_quantity = sum(o.remaining_quantity for o in self.orders)
        self._visible_quantity = sum(o.visible_quantity for o in self.orders)
        self._order_count = len(self.orders)
        self._ids = {o.order_id for o in self.orders}

    def add_order(self, order: Order) -> None:
        """
        Add an order to this price level.

        Order is added at the back of the queue (lowest time priority).

        Args:
            order: Order to add
        """
        if order.price != self.price:
            raise ValueError(
                f"Order price {order.price} doesn't match " f"level price {self.price}"
            )

        if order.side != self.side:
            raise ValueError(
                f"Order side {order.side} doesn't match " f"level side {self.side}"
            )

        self.orders.append(order)
        self._ids.add(order.order_id)
        self._total_quantity += order.remaining_quantity
        self._visible_quantity += order.visible_quantity
        self._order_count += 1

    def remove_order(self, order_id: str) -> Optional[Order]:
        """
        Remove an order from this price level.

        Args:
            order_id: ID of order to remove

        Returns:
            Removed order, or None if not found
        """
        if order_id not in self._ids:
            return None

        for i, order in enumerate(self.orders):
            if order.order_id == order_id:
                del self.orders[i]
                self._ids.discard(order_id)
                # Incremental update — avoids O(n) full rescan
                self._total_quantity -= order.remaining_quantity
                self._visible_quantity -= order.visible_quantity
                self._order_count -= 1
                return order
        return None

    def __contains__(self, order_id: str) -> bool:
        """O(1) membership test by order id."""
        return order_id in self._ids

    def get_order(self, order_id: str) -> Optional[Order]:
        """
        Get an order by ID.

        Args:
            order_id: Order ID to find

        Returns:
            Order if found, else None
        """
        if order_id not in self._ids:
            return None

        for order in self.orders:
            if order.order_id == order_id:
                return order
        return None

    def record_fill(self, order: Order, filled: int, visible_before: int) -> None:
        """Keep the cached totals right after ``order``, resting here, filled.

        The book fills a resting order directly (``Order.fill``), so the level
        must be told: ``filled`` leaves the total, and the shown quantity drops
        from ``visible_before`` to what the order shows now (an iceberg shows its
        slice again until its remainder is smaller).
        """
        self._total_quantity -= filled
        self._visible_quantity -= visible_before - order.visible_quantity

    def pop_first_order(self) -> Optional[Order]:
        """
        Remove and return the first order (highest time priority).

        Returns:
            First order, or None if level is empty
        """
        if self.is_empty:
            return None

        order = self.orders.popleft()
        self._ids.discard(order.order_id)
        self._total_quantity -= order.remaining_quantity
        self._visible_quantity -= order.visible_quantity
        self._order_count -= 1
        return order

    def expire_orders(self, current_time: datetime) -> List[Order]:
        """
        Expire orders that have passed their expiry time.

        Args:
            current_time: Current simulation time

        Returns:
            List of expired orders
        """
        expired = []
        remaining = deque()

        for order in self.orders:
            if order.expiry_time is not None and current_time >= order.expiry_time:
                order.expire(at=current_time)
                expired.append(order)
            else:
                remaining.append(order)

        self.orders = remaining
        self._recalculate_aggregates()
        return expired
