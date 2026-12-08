"""
FME Board Manager
=================

Manages parallel trading boards with automatic order routing.

Each security can have multiple boards:
- Normal Board: Always present
- Odd Lots Board: Present in timelines before July 2025
- Block Trade Board: Present from Feb 2023 onwards
- Recovery board: For distressed securities

Orders are automatically routed based on:
1. Quantity (odd lot vs normal)
2. Value (block trade threshold)
3. Security status (recovery board)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from ..regulatory import RegulatoryEngine
from ..regulatory.board_lots import BoardType
from ..orderbook import (
    OrderBook,
    Order,
    OrderSide,
    OrderType,
    MatchingEngine,
)
from ..orderbook.book import Trade


@dataclass
class BoardManager:
    """
    Manages multiple trading boards for a single security.

    Provides automatic order routing and aggregated market data.

    Attributes:
        ticker: Stock ticker symbol
        regulatory_engine: Regulatory engine for rules
        boards: Dict mapping BoardType to OrderBook
        matching_engine: Matching engine for order execution
    """

    ticker: str
    regulatory_engine: RegulatoryEngine

    # Board order books
    boards: Dict[BoardType, OrderBook] = field(default_factory=dict)

    # Matching engines per board
    matching_engines: Dict[BoardType, MatchingEngine] = field(default_factory=dict)

    # Statistics
    total_trades: int = 0
    total_volume: int = 0
    total_value: float = 0.0

    def __post_init__(self):
        """Initialize available boards based on timeline.

        Routing and recovery membership use the regulatory engine's
        ``board_lots``, the same rules ``validate_order`` reads; the manager
        keeps no copy of its own.
        """
        # Always create Normal Board
        self._create_board(BoardType.NORMAL)

        # Create Odd Lots Board if available
        if self.regulatory_engine.timeline.has_odd_lots_board:
            self._create_board(BoardType.ODD_LOTS)

        # Create Block Trade Board if available
        if self.regulatory_engine.timeline.has_block_trade_board:
            self._create_board(BoardType.BLOCK_TRADE)

        # Recovery board is created on-demand

    def _create_board(self, board_type: BoardType) -> OrderBook:
        """Create an order book for a board type.

        ``book_id`` is what keeps trade ids -- and therefore settlement
        obligation ids -- unique across the venue. This is the only place that
        knows both the ticker and the board, so it is the only place that can
        set it (see ``OrderBook._next_trade_id``).
        """
        book = OrderBook(
            ticker=self.ticker,
            regulatory_engine=self.regulatory_engine,
            book_id=f"{self.ticker}:{board_type.value}",
        )
        self.boards[board_type] = book

        engine = MatchingEngine(regulatory_engine=self.regulatory_engine)
        engine.order_books[self.ticker] = book
        self.matching_engines[board_type] = engine

        return book

    def get_board(self, board_type: BoardType) -> Optional[OrderBook]:
        """Get order book for a board type."""
        return self.boards.get(board_type)

    def set_time(self, dt: datetime) -> None:
        """Set simulation time for all boards."""
        for book in self.boards.values():
            book.set_time(dt)
        for engine in self.matching_engines.values():
            engine.set_time(dt)

    # ==================== Order routing ====================

    def route_order(
        self,
        quantity: int,
        value_fmu: float,
        pct_of_shares: float = 0.0,
    ) -> BoardType:
        """
        Determine which board an order should be routed to.

        Args:
            quantity: Number of shares
            value_fmu: Total trade value in FMU
            pct_of_shares: Percentage of outstanding shares

        Returns:
            Target board type
        """
        return self.regulatory_engine.board_lots.get_board_for_order(
            ticker=self.ticker,
            quantity=quantity,
            value_fmu=value_fmu,
            pct_of_shares=pct_of_shares,
        )

    def submit_order(
        self,
        side: OrderSide,
        quantity: int,
        price: Optional[float] = None,
        trader_id: str = "UNKNOWN",
        order_type: OrderType = OrderType.LIMIT,
        force_board: Optional[BoardType] = None,
        pct_of_shares: float = 0.0,
        **kwargs,
    ) -> Tuple[BoardType, Order, List[Trade]]:
        """
        Submit an order with automatic board routing.

        Args:
            side: BUY or SELL
            quantity: Order quantity
            price: Limit price
            trader_id: Trader identifier
            order_type: Order type
            force_board: Force routing to specific board
            pct_of_shares: Fraction of outstanding shares (0.0-1.0). The
                block-trade two-path test needs it, and without it no order can
                ever route to ``BLOCK_TRADE``: ``is_block_trade(value, 0.0)`` is
                False on both paths, so the board this class creates from
                Feb 2023 is unreachable without it.
            **kwargs: Additional order parameters

        Returns:
            (board_type, order, trades) tuple
        """
        # Reject order entry during a market-wide circuit-breaker halt, and in a
        # security halted for the rest of the session (Rule 6.10.4).
        reg = self.regulatory_engine
        halt = None
        if reg is not None:
            if reg.price_limits.is_market_halted(reg.current_datetime):
                halt = "market_halted"
            elif reg.price_limits.is_security_halted(self.ticker):
                halt = "security_halted"
        if halt is not None:
            # Built here rather than in a book, so the simulated clock has to
            # be supplied explicitly or the order carries a wall-clock stamp.
            now = reg.current_datetime
            rejected = Order(
                ticker=self.ticker,
                side=side,
                order_type=order_type,
                quantity=quantity,
                price=price,
                trader_id=trader_id,
                stop_price=kwargs.get("stop_price"),
                submit_time=now,
            )
            rejected.reject(halt, at=now)
            return BoardType.NORMAL, rejected, []

        # Calculate order value
        value_fmu = (price or 0) * quantity

        # Determine target board
        if force_board is not None:
            board_type = force_board
        else:
            board_type = self.route_order(quantity, value_fmu, pct_of_shares)

        # Check if board exists
        if board_type not in self.boards:
            # Fall back to Normal Board
            board_type = BoardType.NORMAL

        # Get matching engine for this board
        engine = self.matching_engines[board_type]

        # Submit order. ``board_type`` and ``pct_of_shares`` travel with it so
        # the book validates the board the order is actually landing on -- with
        # ``force_board`` the resolved board and the routing rules' own answer
        # can differ, and validating the latter would let a 5-share order onto
        # the Block Trade Board as a valid odd lot.
        order, trades = engine.submit_order(
            ticker=self.ticker,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            trader_id=trader_id,
            board=board_type,
            pct_of_shares=pct_of_shares,
            **kwargs,
        )

        # Update statistics
        self.total_trades += len(trades)
        for trade in trades:
            self.total_volume += trade.quantity
            self.total_value += trade.value

        return board_type, order, trades

    def cancel_order(
        self,
        order_id: str,
        board_type: Optional[BoardType] = None,
    ) -> bool:
        """
        Cancel an order.

        Args:
            order_id: Order ID to cancel
            board_type: Board to search (all if None)

        Returns:
            True if order was canceled
        """
        if board_type is not None:
            book = self.boards.get(board_type)
            if book:
                return book.cancel_order(order_id)
            return False

        # Search all boards
        for book in self.boards.values():
            if book.cancel_order(order_id):
                return True

        return False

    # ==================== RECOVERY board ====================

    def add_to_recovery_board(self, entry_date=None) -> None:
        """
        Move security to recovery board.

        Creates recovery board if it doesn't exist.
        Applies 5% price limits instead of 10%.

        Args:
            entry_date: Date of entry for 2-year tenure tracking.
        """
        if BoardType.RECOVERY not in self.boards:
            self._create_board(BoardType.RECOVERY)

        self.regulatory_engine.board_lots.add_to_recovery_board(self.ticker, entry_date)

    def is_on_recovery_board(self) -> bool:
        """Check if security is on recovery board."""
        return self.regulatory_engine.board_lots.is_recovery_security(self.ticker)

    # ==================== Market data ====================

    def get_normal_board_price(self) -> Optional[float]:
        """
        Get the reference price from Normal Board.

        This is the price used for indices and market cap.
        """
        book = self.boards.get(BoardType.NORMAL)
        if book is None:
            return None

        return book.last_trade_price or book.mid_price

    def get_main_board_price(self) -> Optional[float]:
        """The security's price where it trades: the last trade, else the mid,
        on the recovery board while it is on it, otherwise on the normal board.

        This is the simulator's default close and the price its index reads.
        Reading the normal board alone left a recovery security's close at its
        listing price whatever it traded at.
        """
        board = BoardType.RECOVERY if self.is_on_recovery_board() else BoardType.NORMAL
        book = self.boards.get(board)
        if book is None:
            return None
        return book.last_trade_price or book.mid_price

    def get_all_l1(self) -> Dict[str, dict]:
        """Get Level 1 data for all boards."""
        return {
            board_type.value: book.get_l1() for board_type, book in self.boards.items()
        }

    # ==================== AUCTION ====================

    def start_auction(self) -> None:
        """Start opening auction on all boards."""
        for engine in self.matching_engines.values():
            engine.start_auction()

    def run_auction(self) -> Dict[str, object]:
        """Run auction matching on all boards."""
        results = {}
        for board_type, engine in self.matching_engines.items():
            results[board_type.value] = engine.run_auction(self.ticker)
        return results

    def end_auction(self) -> Dict[str, object]:
        """End auction and return results."""
        results = {}
        for board_type, engine in self.matching_engines.items():
            board_results = engine.end_auction()
            if self.ticker in board_results:
                results[board_type.value] = board_results[self.ticker]
        return results

    # ==================== Session management ====================

    def expire_orders(
        self, as_of: Optional[datetime] = None
    ) -> Dict[str, List[Order]]:
        """Expire orders on all boards.

        ``as_of`` defaults to each book's own clock. Pass the session close to
        end a day regardless of where the clock happens to sit.
        """
        expired = {}
        for board_type, engine in self.matching_engines.items():
            board_expired = engine.expire_orders(as_of=as_of)
            if self.ticker in board_expired:
                expired[board_type.value] = board_expired[self.ticker]
        return expired

    def purge_orders(self, reason: str = "purged") -> int:
        """Cancel every pending order on every board, parked stops and
        market-if-touched orders included (a security halt purges them, Rule
        6.10.5). Returns the number canceled."""
        n = 0
        for engine in self.matching_engines.values():
            n += engine.purge_orders(self.ticker, reason=reason)
        return n

    def clear_all(self) -> None:
        """Clear all orders and trades on all boards."""
        for book in self.boards.values():
            book.clear()
        self.total_trades = 0
        self.total_volume = 0
        self.total_value = 0.0

    # ==================== Statistics ====================

    def get_statistics(self) -> dict:
        """Get statistics across all boards."""
        stats = {
            "ticker": self.ticker,
            "timeline": self.regulatory_engine.timeline.value,
            "total_trades": self.total_trades,
            "total_volume": self.total_volume,
            "total_value": self.total_value,
            "reference_price": self.get_main_board_price(),
            "boards": {},
        }

        for board_type, book in self.boards.items():
            stats["boards"][board_type.value] = {
                "trade_count": len(book.trades),
                "order_count": len(book.orders),
                "bid_levels": len(book.bids),
                "ask_levels": len(book.asks),
                "last_price": book.last_trade_price,
                "spread": book.spread,
            }

        return stats
