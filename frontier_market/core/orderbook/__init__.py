"""
FME Order Book Module
=====================

Full limit order book implementation with FME-specific rules.

Features:
---------
- Price/Time Priority (FIFO within price level)
- Market Orders (execute against best available)
- Iceberg Orders (25% visible minimum)
- Self-Trade Prevention
- Order modification and cancellation
- Integration with regulatory engine

Components:
-----------
- Order: Individual order representation
- PriceLevel: Orders aggregated by price
- OrderBook: Single-security order book
- MatchingEngine: Order matching and execution

Usage:
------
>>> from frontier_market.core.orderbook import OrderBook, OrderSide, OrderType
>>> book = OrderBook(ticker="MZIM")
>>> buy, trades = book.submit_order(
...     side=OrderSide.BUY,
...     order_type=OrderType.LIMIT,
...     price=45.05,
...     quantity=100,
...     trader_id="TRADER_001",
... )
>>> sell, trades = book.submit_order(
...     side=OrderSide.SELL,
...     order_type=OrderType.LIMIT,
...     price=45.05,
...     quantity=100,
...     trader_id="TRADER_002",
... )
>>> len(trades), trades[0].price, trades[0].quantity
(1, 45.05, 100)
"""

from .order import Order, OrderSide, OrderType, OrderStatus, OrderValidity
from .price_level import PriceLevel
from .book import OrderBook, Trade
from .matching import MatchingEngine
from .call_over import (
    CallOverIntent,
    CallOverFill,
    CallOverResult,
    clear_call_over,
)
from .dealer_market import (
    DealerMarket,
    DealerBook,
    DealerMarketConfig,
    DealerFill,
    dealer_config_for_era,
)

__all__ = [
    "Order",
    "OrderSide",
    "OrderType",
    "OrderStatus",
    "OrderValidity",
    "PriceLevel",
    "OrderBook",
    "Trade",
    "MatchingEngine",
    # Pre-electronic matching modes (call-over auction + OTC dealer)
    "CallOverIntent",
    "CallOverFill",
    "CallOverResult",
    "clear_call_over",
    "DealerMarket",
    "DealerBook",
    "DealerMarketConfig",
    "DealerFill",
    "dealer_config_for_era",
]
