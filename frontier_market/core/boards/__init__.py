"""
FME Board System Module
=======================

Implements FME's parallel trading boards with automatic order routing.

Board Types:
------------
- Normal Board: Standard trades that affect market price
- Odd Lots Board: Small trades that don't affect indices/reference prices
- Block Trade Board: Large institutional trades (off-market)
- Recovery board: Distressed securities with 5% limit

Features:
---------
- Automatic order routing based on quantity/value
- Separate order books per board
- Board-specific price limits
- Unified market data aggregation

Usage:
------
>>> from frontier_market.core.boards import BoardManager, BoardType
>>> from frontier_market.core.orderbook import OrderSide
>>> from frontier_market.core.regulatory import RegulatoryEngine
>>> engine = RegulatoryEngine.for_date("2024-06-19")
>>> manager = BoardManager(ticker="MZIM", regulatory_engine=engine)
>>> board, order, trades = manager.submit_order(
...     side=OrderSide.BUY,
...     quantity=50,  # Odd lot
...     price=45.05,
...     trader_id="TRADER_001",
... )
>>> print(board)
BoardType.ODD_LOTS
"""

# BoardType is canonical in regulatory/board_lots.py
from ..regulatory.board_lots import BoardType
from .manager import BoardManager

__all__ = [
    "BoardType",
    "BoardManager",
]
