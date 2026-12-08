"""
Order Intent
============

A participant's *desired* order, produced by its behavior and routed
through the exchange. Reuses the core order enums so intents map directly
onto the matching engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ...core.orderbook.order import OrderSide, OrderType


@dataclass
class OrderIntent:
    """A desired order emitted by a participant's behavior.

    Attributes:
        ticker: Security to trade.
        side: BUY or SELL (core ``OrderSide``).
        quantity: Number of shares (must be > 0).
        price: Limit price; ``None`` for market orders.
        order_type: Core ``OrderType`` (defaults to LIMIT).
    """

    ticker: str
    side: OrderSide
    quantity: int
    price: Optional[float] = None
    order_type: OrderType = OrderType.LIMIT

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"OrderIntent quantity must be > 0, got {self.quantity}")
        self.ticker = self.ticker.upper()

    @property
    def is_buy(self) -> bool:
        return self.side == OrderSide.BUY


@dataclass(frozen=True)
class OrderAction:
    """A management instruction for a resting order (cancel / amend).

    Behaviors may include these alongside :class:`OrderIntent` items in the
    list returned by ``decide()`` when the simulation runs with
    ``enable_resting_orders=True`` (a separate dataclass, not an OrderIntent
    flag, because cancel semantics fight OrderIntent's invariant that the
    quantity is positive). The loop dispatches by type; ownership is validated by the
    pending-order ledger.
    """

    kind: str                           # "cancel" | "amend"
    order_id: str
    new_price: Optional[float] = None   # amend only
    new_quantity: Optional[int] = None  # amend only

    def __post_init__(self) -> None:
        if self.kind not in ("cancel", "amend"):
            raise ValueError(f"kind must be 'cancel' or 'amend', got {self.kind!r}")
        if self.kind == "amend" and self.new_price is None and self.new_quantity is None:
            raise ValueError("amend requires new_price and/or new_quantity")
