"""
FME Order Book Implementation
=============================

Full limit order book with FME-specific rules and regulatory integration.

Features:
---------
- Price/Time Priority (FIFO within price level)
- Bid/Ask management with sorted price levels
- Integration with RegulatoryEngine for validation
- Self-trade prevention
- Order lifecycle management
- Market depth snapshots
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple
import threading
import bisect

from .order import Order, OrderSide, OrderType, OrderStatus, OrderValidity
from .price_level import PriceLevel

if TYPE_CHECKING:  # import-cycle-free: regulatory imports orderbook, not vice versa
    from ..regulatory.board_lots import BoardType


class SortedPriceLevels:
    """
    Sorted price levels for order book.

    Uses bisect for O(log n) insertions and O(1) lookups.
    Avoids external dependency on sortedcontainers.
    """

    def __init__(self, descending: bool = False):
        """
        Initialize sorted price levels.

        Args:
            descending: If True, sort prices descending (for bids)
        """
        self._prices: List[float] = []
        self._levels: Dict[float, PriceLevel] = {}
        self._descending = descending

    def __len__(self) -> int:
        return len(self._prices)

    def __contains__(self, price: float) -> bool:
        return price in self._levels

    def __getitem__(self, price: float) -> PriceLevel:
        return self._levels[price]

    def __setitem__(self, price: float, level: PriceLevel) -> None:
        if price not in self._levels:
            if self._descending:
                # Insert in descending order
                bisect.insort(self._prices, -price)
            else:
                bisect.insort(self._prices, price)
        self._levels[price] = level

    def __delitem__(self, price: float) -> None:
        if price in self._levels:
            key = -price if self._descending else price
            idx = bisect.bisect_left(self._prices, key)
            if idx < len(self._prices) and self._prices[idx] == key:
                self._prices.pop(idx)  # O(n) shift but O(log n) find vs O(n) scan+shift
            del self._levels[price]

    def get(self, price: float, default=None):
        return self._levels.get(price, default)

    def items(self):
        """Iterate in sorted order."""
        for p in self._prices:
            actual_price = -p if self._descending else p
            yield actual_price, self._levels[actual_price]

    def values(self):
        """Iterate levels in sorted order."""
        for p in self._prices:
            actual_price = -p if self._descending else p
            yield self._levels[actual_price]

    def peekitem(self, index: int = 0) -> Tuple[float, PriceLevel]:
        """Get item at index without removing."""
        if not self._prices:
            raise KeyError("Empty container")
        p = self._prices[index]
        actual_price = -p if self._descending else p
        return actual_price, self._levels[actual_price]

    def clear(self) -> None:
        """Clear all levels."""
        self._prices.clear()
        self._levels.clear()


# Validities whose residual must never rest: "execute now or not at all".
_NO_REST_VALIDITY = frozenset({OrderValidity.IOC, OrderValidity.FOK})


@dataclass(slots=True)
class Trade:
    """Represents a completed trade (execution)."""

    trade_id: str
    ticker: str
    price: float
    quantity: int
    buyer_order_id: str
    seller_order_id: str
    buyer_trader_id: str
    seller_trader_id: str
    aggressor_side: OrderSide
    timestamp: datetime

    @property
    def value(self) -> float:
        """Trade value."""
        return self.price * self.quantity


@dataclass
class OrderBook:
    """
    Limit order book for a single security.

    Maintains bid and ask sides with price/time priority.
    Integrates with FME regulatory engine for validation.

    Attributes:
        ticker: Stock ticker symbol
        regulatory_engine: Optional regulatory engine for validation
        bids: Buy orders sorted by price (descending)
        asks: Sell orders sorted by price (ascending)
        orders: All orders indexed by order_id
        trades: Executed trades
        last_trade_price: Most recent trade price
        current_time: Simulation time
    """

    ticker: str
    regulatory_engine: Optional[object] = None  # RegulatoryEngine

    #: Identifies this book among all books in the venue, and is what makes
    #: ``trade_id`` unique (see ``_next_trade_id``). ``BoardManager`` sets it to
    #: ``"<TICKER>:<BOARD>"``; a standalone book defaults to its ticker.
    book_id: Optional[str] = None

    # Order storage - use our SortedPriceLevels instead of SortedDict
    bids: SortedPriceLevels = field(
        default_factory=lambda: SortedPriceLevels(descending=True)
    )
    asks: SortedPriceLevels = field(
        default_factory=lambda: SortedPriceLevels(descending=False)
    )
    orders: Dict[str, Order] = field(default_factory=dict)

    # Trade history
    trades: List[Trade] = field(default_factory=list)
    last_trade_price: Optional[float] = None
    last_trade_time: Optional[datetime] = None

    # Session state
    current_time: datetime = field(default_factory=datetime.now)
    is_open: bool = True

    # Counters, monotone for the life of the book: ``clear()`` does not reset
    # them; see ``_next_trade_id``.
    _trade_counter: int = 0
    _order_counter: int = 0

    # Thread safety
    _lock: threading.RLock = field(default_factory=threading.RLock)

    # Self-trade prevention
    enable_self_trade_prevention: bool = True

    # Earliest expiry among resting orders, or None when nothing can expire.
    # Sweeping happens on every clock advance, so the common case — a clock
    # move with nothing due — must cost O(1) rather than a walk of both sides.
    # Conservative: fills and cancels do not refresh it, so it may be stale-early
    # and trigger a redundant (harmless) sweep, never a missed one.
    _next_expiry: Optional[datetime] = None

    def __post_init__(self):
        """Initialize sorted dictionaries."""
        # Ensure we have proper sorted price levels
        if not isinstance(self.bids, SortedPriceLevels):
            self.bids = SortedPriceLevels(descending=True)

        if not isinstance(self.asks, SortedPriceLevels):
            self.asks = SortedPriceLevels(descending=False)

    @property
    def best_bid(self) -> Optional[float]:
        """Best (highest) bid price."""
        if len(self.bids) == 0:
            return None
        # First key in bids (sorted descending)
        return self.bids.peekitem(0)[0]

    @property
    def best_ask(self) -> Optional[float]:
        """Best (lowest) ask price."""
        if len(self.asks) == 0:
            return None
        return self.asks.peekitem(0)[0]

    @property
    def best_bid_quantity(self) -> int:
        """Quantity shown at the best bid (hidden iceberg quantity is not)."""
        if self.best_bid is None:
            return 0
        return self.bids[self.best_bid].visible_quantity

    @property
    def best_ask_quantity(self) -> int:
        """Quantity shown at the best ask (hidden iceberg quantity is not)."""
        if self.best_ask is None:
            return 0
        return self.asks[self.best_ask].visible_quantity

    @property
    def spread(self) -> Optional[float]:
        """Bid-ask spread."""
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def mid_price(self) -> Optional[float]:
        """Mid-price between bid and ask."""
        if self.best_bid is None or self.best_ask is None:
            return self.last_trade_price
        return (self.best_bid + self.best_ask) / 2

    def set_time(self, dt: datetime) -> None:
        """Set simulation time."""
        self.current_time = dt

    def _next_order_id(self) -> str:
        """Allocate the next order id for this book.

        Same scheme and the same reasons as ``_next_trade_id``: venue-unique
        (``book_id`` distinguishes every board of every security) and
        counter-derived, so a run replays to identical ids. The id is not
        private -- it propagates into ``Trade.buyer_order_id`` /
        ``seller_order_id`` -- so a random id would make nothing downstream of
        a fill comparable with another run.
        """
        self._order_counter += 1
        return f"O-{self.book_id or self.ticker}-{self._order_counter:08d}"

    def _next_trade_id(self) -> str:
        """Allocate the next trade id for this book.

        Venue-unique and deterministic
        ------------------------------
        Every board of every security has its own book, and
        ``SettlementObligation`` derives its primary key from the trade id
        (``OBL-<trade_id>-<party>``), so a counter scoped to one book would give
        the first trade on each board the same id: a Normal-board trade and an
        Odd-Lots trade on one ticker in one session would overwrite each other's
        obligations. Every security before July 2025 has both boards, so this
        would fire on the ordinary case. Including ``book_id`` makes the id
        unique across the venue, and it stays counter-derived rather than
        ``uuid4``/timestamp, so trade identity is reproducible.

        The counter is never reset: ``SettlementEngine`` keeps obligations keyed
        off the ids already issued, so resetting it in ``clear()`` would
        collide with them.
        """
        self._trade_counter += 1
        return f"T-{self.book_id or self.ticker}-{self._trade_counter:08d}"

    def _get_side(self, side: OrderSide) -> SortedDict:
        """Get the order side storage."""
        return self.bids if side == OrderSide.BUY else self.asks

    def _get_opposite_side(self, side: OrderSide) -> SortedDict:
        """Get the opposite order side storage."""
        return self.asks if side == OrderSide.BUY else self.bids

    # ==================== Order submission ====================

    def submit_order(
        self,
        side: OrderSide,
        order_type: OrderType,
        quantity: int,
        price: Optional[float] = None,
        trader_id: str = "UNKNOWN",
        broker_id: Optional[str] = None,
        validity: OrderValidity = OrderValidity.DAY,
        stop_price: Optional[float] = None,
        is_iceberg: bool = False,
        validate: bool = True,
        board: Optional["BoardType"] = None,
        pct_of_shares: float = 0.0,
        gtd_date: Optional[datetime] = None,
        min_visible_pct: float = 0.25,
        is_omnibus: bool = False,
        min_quantity: Optional[int] = None,
    ) -> Tuple[Order, List[Trade]]:
        """
        Submit a new order to the book.

        Args:
            side: BUY or SELL
            order_type: LIMIT, MARKET, etc.
            quantity: Order quantity
            price: Limit price
            trader_id: Trader identifier
            broker_id: Broker identifier
            validity: Order validity
            stop_price: Stop price for stop orders
            is_iceberg: Whether order is iceberg
            validate: Whether to validate with regulatory engine
            board: The board this order is landing on. Forwarded to
                ``validate_order`` so the order is validated against the board
                it actually reaches, and so the board's own price band applies.
            pct_of_shares: Fraction of outstanding shares, for the block-trade
                two-path test; forwarded with ``value_fmu`` so
                ``is_block_trade`` sees the order's real size.
            gtd_date: Target date for ``OrderValidity.GTD``, required for GTD:
                without it ``calculate_order_expiry`` raises.
            min_visible_pct: Iceberg disclosed fraction (>= 0.25).
            is_omnibus: Omnibus accounts are exempt from self-trade prevention.
            min_quantity: The stated minimum an MFMO or MFLO must fill on entry.

        ``min_visible_pct`` / ``is_omnibus`` are settable here because
        ``amend_order`` re-submits through this method rather than re-inserting
        the amended ``Order``; without them an amendment would revert an
        iceberg's disclosure and an omnibus order's exemption, the two fields
        ``Order.amend`` carries, one layer up.

        Returns:
            (order, trades) tuple
        """
        with self._lock:
            # Create order
            order = Order(
                ticker=self.ticker,
                side=side,
                order_type=order_type,
                price=price,
                quantity=quantity,
                trader_id=trader_id,
                broker_id=broker_id,
                validity=validity,
                stop_price=stop_price,
                is_iceberg=is_iceberg,
                submit_time=self.current_time,
                gtd_date=gtd_date,
                min_visible_pct=min_visible_pct,
                is_omnibus=is_omnibus,
                min_quantity=min_quantity,
            )

            # Book-scoped, counter-derived identity. Assigned before any
            # registration or rejection so every order this book sees carries a
            # reproducible id, including the ones that never make it in.
            order.order_id = self._next_order_id()

            # Validate with regulatory engine
            if validate and self.regulatory_engine is not None:
                result = self.regulatory_engine.validate_order(
                    ticker=self.ticker,
                    quantity=quantity,
                    price=price or 0,
                    value_fmu=(price or 0) * quantity,
                    pct_of_shares=pct_of_shares,
                    is_market_order=order.is_market_order,
                    validity=validity,
                    board=board,
                )

                if not result.is_valid:
                    order.reject("; ".join(result.errors), at=self.current_time)
                    return order, []

                # Apply price adjustment if needed
                if result.adjusted_price and result.adjusted_price != price:
                    order.price = result.adjusted_price

            # Calculate expiry. ``gtd_date`` must be threaded: GTD is the one
            # validity whose horizon is not derivable from the submit time.
            if self.regulatory_engine is not None:
                try:
                    order.expiry_time = self.regulatory_engine.calculate_order_expiry(
                        validity=validity, gtd_date=order.gtd_date,
                    )
                except ValueError as exc:
                    # A bad/absent GTD target is a rejected order, not an
                    # exception escaping the book: every other invalid order on
                    # this path is reported the same way.
                    order.reject(str(exc), at=self.current_time)
                    self.orders[order.order_id] = order
                    return order, []

            # Store order
            self.orders[order.order_id] = order
            order.status = OrderStatus.PENDING

            # MFMO / MFLO: the stated minimum must fill on entry, or nothing
            # does (Rules 5.6.1 and 5.7.2). Both execute as market orders, so
            # every level of the opposite side is reachable.
            if order.order_type in (OrderType.MFMO, OrderType.MFLO):
                opposite = self._get_opposite_side(order.side)
                available_qty = sum(level.total_quantity for level in opposite.values())
                if available_qty < (order.min_quantity or 1):
                    order.cancel(
                        f"{order.order_type.name}: minimum quantity not available",
                        at=self.current_time,
                    )
                    return order, []

            # FOK is all-or-nothing on validity rather than order type: a FOK
            # buy for 1,000 against 300 offered must not fill 300 and rest the
            # other 700. "Fill or kill" must not partially fill.
            if order.validity == OrderValidity.FOK:
                opposite = self._get_opposite_side(order.side)
                marketable = self._marketable_quantity(order, opposite)
                if marketable < order.quantity:
                    order.cancel("FOK: insufficient liquidity for full fill", at=self.current_time)
                    return order, []

            # Match immediately
            trades = self._match_order(order)

            # Add to book if not fully filled
            if order.remaining_quantity > 0 and order.is_active:
                if order.order_type == OrderType.MARKET:
                    # unexecuted market order balance expires
                    order.cancel("Unfilled market order", at=self.current_time)
                elif order.order_type == OrderType.MARKET_TO_LIMIT:
                    # convert unfilled balance to limit order
                    # at the last execution price
                    if order.average_fill_price > 0:
                        order.price = order.average_fill_price
                    elif order.price is None:
                        # Never executed — cancel (no reference price)
                        order.cancel("MTL: no execution price available", at=self.current_time)
                    order.order_type = OrderType.LIMIT
                    if order.is_active and order.price is not None:
                        self._add_to_book(order)
                elif order.order_type == OrderType.MFMO:
                    # MFMO: once its minimum has filled, the remainder expires
                    # (Rule 5.6.2).
                    order.cancel("MFMO: remainder expires", at=self.current_time)
                elif order.order_type == OrderType.MFLO:
                    # MFLO: remainder becomes limit at original limit price
                    # (price was set at submission). The stated minimum applied
                    # on entry only; a resting limit order carries none.
                    order.order_type = OrderType.LIMIT
                    order.min_quantity = None
                    if order.price is not None:
                        self._add_to_book(order)
                    else:
                        order.cancel("MFLO: no limit price specified", at=self.current_time)
                elif order.validity in _NO_REST_VALIDITY:
                    # "Execute now or not at all." Enforced here because this
                    # is the single place an order becomes resting; guarding
                    # only the entry point and the auction would leave the
                    # continuous path open, and an IOC residual could rest and
                    # trade hours later, since only a clock advance sweeps
                    # expiries intraday.
                    order.cancel(f"{order.validity.name}: not filled immediately", at=self.current_time)
                elif not order.is_market_order:
                    self._add_to_book(order)
                else:
                    order.cancel("Unfilled market order", at=self.current_time)

            return order, trades

    def _marketable_quantity(self, order: Order, opposite) -> int:
        """Quantity of ``opposite`` that ``order`` could actually cross with.

        A limit order can only take levels at or better than its price, so
        total book depth overstates what is reachable.
        """
        total = 0
        for price, level in opposite.items():
            if order.price is not None:
                if order.side == OrderSide.BUY and price > order.price:
                    continue
                if order.side == OrderSide.SELL and price < order.price:
                    continue
            total += level.total_quantity
        return total

    def is_resting(self, order: Order) -> bool:
        """Whether ``order`` currently sits in one of this book's price levels.

        This is the honest test of "live in the market". It is not the same as
        membership of ``self.orders``, which is the submission registry and
        holds every order the book has ever seen.

        O(1): resolves against the price level's id index, so making
        ``_add_to_book`` idempotent costs nothing per insertion.
        """
        level = self._get_side(order.side).get(order.price)
        return level is not None and order.order_id in level

    def _add_to_book(self, order: Order) -> None:
        """Add an order to the appropriate side.

        Idempotent by contract: an order rests at most once. Re-adding an
        already-resting order would duplicate it in its price level and
        double-count its size in depth (an 800-share residual reported as
        1,600), and the auction path re-adds, because ``end_auction`` re-runs
        ``run_auction`` for every ticker still in the auction queue. Enforcing
        the invariant here means no caller can break it.
        """
        if self.is_resting(order):
            return

        if order.expiry_time is not None:
            if self._next_expiry is None or order.expiry_time < self._next_expiry:
                self._next_expiry = order.expiry_time

        side_book = self._get_side(order.side)

        if order.price not in side_book:
            side_book[order.price] = PriceLevel(
                price=order.price,
                side=order.side,
            )

        side_book[order.price].add_order(order)

    def _remove_from_book(self, order: Order) -> bool:
        """Remove an order from the book."""
        side_book = self._get_side(order.side)

        if order.price not in side_book:
            return False

        level = side_book[order.price]
        removed = level.remove_order(order.order_id)

        # Remove empty price level
        if level.is_empty:
            del side_book[order.price]

        return removed is not None

    # ==================== Order matching ====================

    def _match_order(self, order: Order) -> List[Trade]:
        """
        Match an order against the opposite side.

        Implements price/time priority matching.

        Args:
            order: Order to match

        Returns:
            List of executed trades
        """
        trades = []
        opposite = self._get_opposite_side(order.side)

        while order.remaining_quantity > 0 and len(opposite) > 0:
            # Get best opposite price
            best_price, best_level = opposite.peekitem(0)

            # Check price match
            if order.is_limit_order:
                if order.is_buy and order.price < best_price:
                    break  # Can't match, buy price too low
                if order.is_sell and order.price > best_price:
                    break  # Can't match, sell price too high

            # Match with orders at this price level
            level_trades = self._match_with_level(order, best_level)
            trades.extend(level_trades)

            # Remove empty level
            if best_level.is_empty:
                del opposite[best_price]

        return trades

    def _match_with_level(
        self,
        aggressor: Order,
        level: PriceLevel,
    ) -> List[Trade]:
        """
        Match aggressor order with orders at a price level.

        Args:
            aggressor: Incoming order
            level: Price level to match against

        Returns:
            List of executed trades
        """
        trades = []

        while aggressor.remaining_quantity > 0 and not level.is_empty:
            passive = level.first_order

            if passive is None:
                break

            # Self-trade prevention (6.6.3)
            # Same broker on both sides prohibited, except omnibus accounts
            if self.enable_self_trade_prevention:
                aggressor_broker = aggressor.broker_id or aggressor.trader_id
                passive_broker = passive.broker_id or passive.trader_id
                if aggressor_broker == passive_broker:
                    if not (aggressor.is_omnibus or passive.is_omnibus):
                        # Cancel the passive order (maker)
                        passive.cancel("Self-trade prevention", at=self.current_time)
                        level.pop_first_order()
                        continue

            # Determine fill quantity
            fill_qty = min(
                aggressor.remaining_quantity,
                passive.remaining_quantity,
            )

            # Execute at passive (maker) price
            fill_price = passive.price

            # Fill both orders; the level's cached totals follow the passive fill.
            passive_visible = passive.visible_quantity
            aggressor.fill(fill_qty, fill_price, at=self.current_time)
            passive.fill(fill_qty, fill_price, at=self.current_time)
            level.record_fill(passive, fill_qty, passive_visible)

            # Create trade record
            trade = Trade(
                trade_id=self._next_trade_id(),
                ticker=self.ticker,
                price=fill_price,
                quantity=fill_qty,
                buyer_order_id=(
                    aggressor.order_id if aggressor.is_buy else passive.order_id
                ),
                seller_order_id=(
                    passive.order_id if aggressor.is_buy else aggressor.order_id
                ),
                buyer_trader_id=(
                    aggressor.trader_id if aggressor.is_buy else passive.trader_id
                ),
                seller_trader_id=(
                    passive.trader_id if aggressor.is_buy else aggressor.trader_id
                ),
                aggressor_side=aggressor.side,
                timestamp=self.current_time,
            )

            trades.append(trade)
            self.trades.append(trade)
            self.last_trade_price = fill_price
            self.last_trade_time = self.current_time

            # Remove fully filled passive order
            if passive.remaining_quantity == 0:
                level.pop_first_order()

        return trades

    # ==================== Order management ====================

    def cancel_order(self, order_id: str) -> bool:
        """
        Cancel an order.

        Args:
            order_id: Order ID to cancel

        Returns:
            True if order was canceled
        """
        with self._lock:
            if order_id not in self.orders:
                return False

            order = self.orders[order_id]

            if not order.is_active:
                return False

            # Remove from book
            self._remove_from_book(order)

            # Update status
            order.cancel(at=self.current_time)

            return True

    def amend_order(
        self,
        order_id: str,
        new_price: Optional[float] = None,
        new_quantity: Optional[int] = None,
    ) -> Tuple[Optional[Order], List[Trade]]:
        """
        Amend an order (creates new order, cancels old).

        Note: Amendments lose time priority.

        Args:
            order_id: Order to amend
            new_price: New price
            new_quantity: New quantity

        Returns:
            (new_order, trades) or (None, []) if failed
        """
        with self._lock:
            if order_id not in self.orders:
                return None, []

            old_order = self.orders[order_id]

            if not old_order.is_active:
                return None, []

            # Remove old order
            self._remove_from_book(old_order)

            # Create amended order
            new_order = old_order.amend(new_price, new_quantity)

            # Submit amended order. ``gtd_date`` has to travel: ``submit_order``
            # recomputes ``expiry_time`` from the regulatory engine, discarding
            # the value ``amend`` carried, so without the target here every
            # amendment of a GTD order would be rejected for having no target.
            return self.submit_order(
                side=new_order.side,
                order_type=new_order.order_type,
                quantity=new_order.quantity,
                price=new_order.price,
                trader_id=new_order.trader_id,
                broker_id=new_order.broker_id,
                validity=new_order.validity,
                is_iceberg=new_order.is_iceberg,
                stop_price=new_order.stop_price,
                gtd_date=new_order.gtd_date,
                min_visible_pct=new_order.min_visible_pct,
                is_omnibus=new_order.is_omnibus,
            )

    def get_active_orders(self) -> List[Order]:
        """Every order this book has seen that is still active.

        Reads the submission registry, not the price levels — so an order can
        appear here while resting nowhere and therefore being untradeable. That
        is intentional (callers use it to distinguish live from canceled/filled
        across an order's whole life), but it means it must not be used to
        render depth, queue position or exposure.

        For "what is actually in the market right now", use
        :meth:`get_resting_orders`.
        """
        return [o for o in self.orders.values() if o.is_active]

    def get_resting_orders(self) -> List[Order]:
        """Orders actually sitting in this book's price levels.

        Bids first (high to low), then asks (low to high); within a level, in
        time priority. This is the honest answer to "what can trade right now",
        and the accessor a depth/queue display should use.
        """
        # ``items()`` on the sorted-price container already yields levels in
        # book order (bids descending, asks ascending) — no re-sorting needed.
        resting: List[Order] = []
        for _price, level in self.bids.items():
            resting.extend(level.orders)
        for _price, level in self.asks.items():
            resting.extend(level.orders)
        return resting

    # ==================== Order expiry ====================

    def expire_orders(self, as_of: Optional[datetime] = None) -> List[Order]:
        """
        Expire orders that have passed their expiry time.

        Args:
            as_of: Instant to measure against. Defaults to this book's clock,
                which is what every intraday sweep wants. ``end_trading_day``
                passes the session close instead, so ending the day sweeps the
                day's orders regardless of where the caller left the clock.

        Returns:
            List of expired orders
        """
        with self._lock:
            when = as_of if as_of is not None else self.current_time
            if self._next_expiry is None or when < self._next_expiry:
                return []          # nothing can be due yet

            expired = []
            earliest: Optional[datetime] = None

            for side_book in [self.bids, self.asks]:
                empty_levels = []

                for price, level in side_book.items():
                    level_expired = level.expire_orders(when)
                    expired.extend(level_expired)

                    for remaining in level.orders:
                        if remaining.expiry_time is not None:
                            if earliest is None or remaining.expiry_time < earliest:
                                earliest = remaining.expiry_time

                    if level.is_empty:
                        empty_levels.append(price)

                for price in empty_levels:
                    del side_book[price]

            self._next_expiry = earliest
            return expired

    # ==================== Market depth ====================

    def get_depth(self, levels: int = 5) -> dict:
        """
        Get market depth snapshot.

        Each level shows its displayed quantity, as an exchange's depth does:
        the hidden part of an iceberg order is left out, though it can trade.

        Args:
            levels: Number of price levels to return

        Returns:
            Dict with bids and asks
        """
        bid_levels = []
        ask_levels = []

        for i, (price, level) in enumerate(self.bids.items()):
            if i >= levels:
                break
            bid_levels.append(
                {
                    "price": price,
                    "quantity": level.visible_quantity,
                    "orders": level.order_count,
                }
            )

        for i, (price, level) in enumerate(self.asks.items()):
            if i >= levels:
                break
            ask_levels.append(
                {
                    "price": price,
                    "quantity": level.visible_quantity,
                    "orders": level.order_count,
                }
            )

        return {
            "ticker": self.ticker,
            "timestamp": self.current_time.isoformat(),
            "bids": bid_levels,
            "asks": ask_levels,
            "spread": self.spread,
            "mid_price": self.mid_price,
            "last_trade": self.last_trade_price,
        }

    def get_l1(self) -> dict:
        """Get Level 1 (BBO) data."""
        return {
            "ticker": self.ticker,
            "bid_price": self.best_bid,
            "bid_size": self.best_bid_quantity,
            "ask_price": self.best_ask,
            "ask_size": self.best_ask_quantity,
            "spread": self.spread,
            "last_price": self.last_trade_price,
            "timestamp": self.current_time.isoformat(),
        }

    # ==================== Clearing ====================

    def clear(self) -> None:
        """Clear all orders and trades."""
        with self._lock:
            self.bids.clear()
            self.asks.clear()
            self.orders.clear()
            self.trades.clear()
            self.last_trade_price = None
            # ``_trade_counter`` is not reset: resetting it would make the book
            # re-issue trade ids it has already handed to the settlement engine
            # (which ``clear_all`` does not clear), so obligations would
            # collide. See ``_next_trade_id``.
