"""
FME Matching Engine
===================

Coordinates order matching across the order book with FME-specific rules.

Features:
---------
- Opening Auction matching (maximum volume algorithm)
- Continuous trading matching
- Stop order activation
- Market data generation
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple
from collections import defaultdict

from .order import Order, OrderSide, OrderType, OrderStatus, OrderValidity
from .book import OrderBook, Trade
from ..regulatory.era_profile import normal_board_limit_on

if TYPE_CHECKING:  # import-cycle-free: regulatory imports orderbook, not vice versa
    from ..regulatory.board_lots import BoardType


@dataclass
class AuctionResult:
    """Result of auction matching."""

    ticker: str
    equilibrium_price: Optional[float]
    matched_quantity: int
    unmatched_bid_quantity: int
    unmatched_ask_quantity: int
    trades: List[Trade]
    timestamp: datetime


@dataclass
class MatchingEngine:
    """
    Central matching engine for FME simulation.

    Handles:
    - Continuous matching during regular trading
    - Opening auction matching (9:00-9:30 AM)
    - Closing auction matching
    - Stop order activation
    - Market data dissemination

    Attributes:
        order_books: Dict of ticker -> OrderBook
        regulatory_engine: Regulatory engine for rules
        stop_orders: Dict of ticker -> list of stop orders
        current_time: Simulation time
    """

    order_books: Dict[str, OrderBook] = field(default_factory=dict)
    regulatory_engine: Optional[object] = None
    stop_orders: Dict[str, List[Order]] = field(
        default_factory=lambda: defaultdict(list)
    )
    current_time: datetime = field(default_factory=datetime.now)

    # Auction state
    auction_orders: Dict[str, List[Order]] = field(
        default_factory=lambda: defaultdict(list)
    )
    is_in_auction: bool = False
    # When True, a print that crosses a parked stop's trigger price fires that
    # stop and routes it as a market/limit order, cascading (a stop fill can
    # move the price into another stop) under a depth guard. With the default
    # False, stops are only checked at submission time and, once activated,
    # are returned to the caller rather than executed: the driving loop must
    # run the activation itself.
    auto_activate_stops: bool = False

    def get_or_create_book(self, ticker: str) -> OrderBook:
        """Get or create an order book for a ticker."""
        if ticker not in self.order_books:
            self.order_books[ticker] = OrderBook(
                ticker=ticker,
                regulatory_engine=self.regulatory_engine,
            )
        return self.order_books[ticker]

    def set_time(self, dt: datetime) -> None:
        """Set simulation time for all components."""
        self.current_time = dt
        for book in self.order_books.values():
            book.set_time(dt)

    # ==================== Continuous trading ====================

    def submit_order(
        self,
        ticker: str,
        side: OrderSide,
        order_type: OrderType,
        quantity: int,
        price: Optional[float] = None,
        trader_id: str = "UNKNOWN",
        board: Optional["BoardType"] = None,
        pct_of_shares: float = 0.0,
        **kwargs,
    ) -> Tuple[Order, List[Trade]]:
        """
        Submit an order for matching.

        During auction: Order is queued for auction matching.
        During continuous trading: Order is matched immediately.

        Args:
            ticker: Stock ticker
            side: BUY or SELL
            order_type: Order type
            quantity: Order quantity
            price: Limit price
            trader_id: Trader ID
            board: The board this order is landing on, for validation. ``None``
                lets the regulatory engine derive it.
            pct_of_shares: Fraction of outstanding shares, for the block-trade
                two-path test.
            **kwargs: Additional order parameters

        Returns:
            (order, trades) tuple

        ``board`` / ``pct_of_shares`` are named rather than left to ``**kwargs``
        because ``kwargs`` is splatted straight into ``Order(...)`` on the
        auction and stop paths, and neither is an ``Order`` field -- passing
        them through would raise ``TypeError`` the first time an order was
        entered pre-open.
        """
        book = self.get_or_create_book(ticker)

        # Stop and market-if-touched orders park until their trigger is reached
        if order_type in (OrderType.STOP, OrderType.STOP_LIMIT, OrderType.MITO):
            return self._submit_stop_order(
                book, side, order_type, quantity, price, trader_id, **kwargs
            )

        # During auction, queue orders
        if self.is_in_auction:
            order = self._queue_auction_order(
                ticker, side, order_type, quantity, price, trader_id,
                board=board, pct_of_shares=pct_of_shares, **kwargs,
            )
            return order, []

        # Continuous trading - match immediately
        order, trades = book.submit_order(
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            trader_id=trader_id,
            board=board,
            pct_of_shares=pct_of_shares,
            **kwargs,
        )
        # A print may have crossed resting stops: fire them (opt-in).
        if self.auto_activate_stops and trades:
            trades = list(trades) + self._drain_triggered_stops(book)
        return order, trades

    def _submit_stop_order(
        self,
        book: OrderBook,
        side: OrderSide,
        order_type: OrderType,
        quantity: int,
        price: Optional[float],
        trader_id: str,
        stop_price: float,
        **kwargs,
    ) -> Tuple[Order, List[Trade]]:
        """Submit a stop or market-if-touched order (both park until triggered).

        It keeps the caller's validity (``**kwargs`` reach ``Order``, as on the
        auction path) and gets the expiry the book gives any order of that
        validity, so ``expire_orders`` retires an untriggered DAY stop at the
        close instead of carrying it into the next session.
        """
        order = Order(
            ticker=book.ticker,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            stop_price=stop_price,
            trader_id=trader_id,
            submit_time=self.current_time,
            **kwargs,
        )
        if book.regulatory_engine is not None:
            try:
                order.expiry_time = book.regulatory_engine.calculate_order_expiry(
                    validity=order.validity, gtd_date=order.gtd_date,
                )
            except ValueError as exc:
                # A bad or absent GTD target rejects the order, as in the book.
                order.reject(str(exc), at=self.current_time)
                book.orders[order.order_id] = order
                return order, []

        # Store in stop order queue
        self.stop_orders[book.ticker].append(order)
        book.orders[order.order_id] = order

        # Check if already triggered by the current market.
        if self.auto_activate_stops:
            # Fire it (and any cascade) immediately.
            return order, self._drain_triggered_stops(book)
        # Legacy: activate in place but do not execute (bit-identical default).
        self._check_stop_activation(book.ticker, book.last_trade_price)
        return order, []

    def _drain_triggered_stops(self, book: OrderBook) -> List[Trade]:
        """Fire every stop the current last price has triggered and match it,
        iterating for cascades (a stop fill can move the price into another
        stop). Bounded by a depth guard against oscillating stop pairs.

        Each triggered stop — already converted by ``activate_stop`` to MARKET
        (from STOP) or LIMIT (from STOP_LIMIT) — is routed as a fresh order via
        the book's normal matching path; the original stop record stays as
        ``STOPPED`` (its status meaning "triggered and routed"). Only called
        when ``auto_activate_stops`` is enabled.
        """
        _MAX_CASCADE = 20
        trades: List[Trade] = []
        for _ in range(_MAX_CASCADE):
            activated = self._check_stop_activation(
                book.ticker, book.last_trade_price
            )
            if not activated:
                break
            for stop in activated:
                _routed, stop_trades = book.submit_order(
                    side=stop.side,
                    order_type=stop.order_type,
                    quantity=stop.remaining_quantity,
                    price=stop.price,
                    trader_id=stop.trader_id,
                )
                trades.extend(stop_trades)
        return trades

    def _check_stop_activation(
        self,
        ticker: str,
        last_price: Optional[float],
    ) -> List[Order]:
        """
        Check and activate parked stop and market-if-touched orders that have been triggered.

        Args:
            ticker: Stock ticker
            last_price: Last trade price

        Returns:
            List of activated stop orders
        """
        if last_price is None:
            return []

        activated = []
        remaining = []

        for order in self.stop_orders[ticker]:
            if not order.is_active:
                continue

            triggered = False

            if order.order_type == OrderType.MITO:
                # Market if touched (Rule 5.8): a buy when the price falls to
                # or below its trigger, a sell when it rises to or above.
                if order.is_buy and last_price <= order.stop_price:
                    triggered = True
                if order.is_sell and last_price >= order.stop_price:
                    triggered = True
            else:
                # Buy stop: triggered when price rises to/above stop price
                if order.is_buy and last_price >= order.stop_price:
                    triggered = True

                # Sell stop: triggered when price falls to/below stop price
                if order.is_sell and last_price <= order.stop_price:
                    triggered = True

            if triggered:
                order.activate_stop()
                activated.append(order)
            else:
                remaining.append(order)

        self.stop_orders[ticker] = remaining
        return activated

    # ==================== Opening auction ====================

    def start_auction(self) -> None:
        """Start auction period (orders queue, no matching)."""
        self.is_in_auction = True
        self.auction_orders.clear()

    def _queue_auction_order(
        self,
        ticker: str,
        side: OrderSide,
        order_type: OrderType,
        quantity: int,
        price: Optional[float],
        trader_id: str,
        board: Optional["BoardType"] = None,
        pct_of_shares: float = 0.0,
        **kwargs,
    ) -> Order:
        """Queue an order for auction matching.

        During opening auction, only limit orders are accepted.
        Market orders are rejected.
        """
        # No market orders during auction
        if order_type in (
            OrderType.MARKET,
            OrderType.MARKET_TO_LIMIT,
            OrderType.MFMO,
            OrderType.MFLO,
            OrderType.MITO,
        ):
            order = Order(
                ticker=ticker,
                side=side,
                order_type=order_type,
                quantity=quantity,
                price=price,
                trader_id=trader_id,
                submit_time=self.current_time,
            )
            order.reject("Market orders prohibited during opening auction")
            return order

        order = Order(
            ticker=ticker,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            trader_id=trader_id,
            submit_time=self.current_time,
            **kwargs,
        )
        book = self.get_or_create_book(ticker)

        # Pre-open entry IS order entry, and must clear the same regulatory
        # checks as continuous entry. This path built the order and queued it
        # directly, so ``RegulatoryEngine.validate_order`` — the only caller of
        # which is ``OrderBook.submit_order`` — never ran: price limits, tick
        # size, session rules and validity were all skipped during the auction.
        # A limit price forty times outside the daily band was accepted at the
        # pre-open and rejected a minute later in continuous trading.
        if book.regulatory_engine is not None:
            result = book.regulatory_engine.validate_order(
                ticker=ticker,
                quantity=quantity,
                price=price or 0,
                value_fmu=(price or 0) * quantity,
                pct_of_shares=pct_of_shares,
                is_market_order=False,
                validity=order.validity,
                board=board,
            )
            if not result.is_valid:
                order.reject("; ".join(result.errors))
                return order
            if result.adjusted_price and result.adjusted_price != price:
                order.price = result.adjusted_price

        order.status = OrderStatus.PENDING

        self.auction_orders[ticker].append(order)
        book.orders[order.order_id] = order

        return order

    # Validities whose residual must not rest: they are "execute now or die".
    # Enum members, not names: matching on ``.name`` would degrade to "no
    # match" if a string leaked in as the validity, disabling this guard
    # without an error. Comparing against members means a bad value cannot
    # disarm the check — ``Order.__post_init__`` normalizes or raises.
    _NO_REST_VALIDITY = frozenset({OrderValidity.IOC, OrderValidity.FOK})

    def _park_uncrossed(self, book: "OrderBook", orders: List[Order]) -> None:
        """Park auction interest that did not cross into the continuous book.

        Pre-open entry exists so that interest which does not cross at the
        auction becomes the opening continuous book. This runs on every exit of
        the auction, including a one-sided pre-open and a book with the bid
        below the ask: an order left out would stay ``PENDING`` with full size
        and in ``get_active_orders``, but in no price level, so it could never
        trade.

        IOC/FOK residual is canceled rather than rested: those validities mean
        "execute now or not at all".

        Idempotent: ``OrderBook._add_to_book`` refuses to rest an order twice,
        which matters because ``end_auction`` re-runs the auction for every
        ticker still queued.
        """
        for order in orders:
            if order.remaining_quantity <= 0 or not order.is_active:
                continue
            if not order.is_limit_order:
                continue
            if order.validity in self._NO_REST_VALIDITY:
                order.cancel(f"{order.validity.name}: no cross at auction")
                continue
            book._add_to_book(order)

    def run_auction(
        self,
        ticker: str,
        reference_price: Optional[float] = None,
    ) -> AuctionResult:
        """
        Run opening auction for a ticker.

        Uses Maximum Volume Algorithm:
        1. Find price that maximizes matched quantity
        2. Equilibrium constrained to the session's normal-board limit around
           the previous session VWAP: 10 %, 15 % in the call-over eras
        3. Tie-breaker: price closest to previous VWAP
        4. Execute all matchable orders at equilibrium price

        Args:
            ticker: Stock ticker
            reference_price: Previous session VWAP for price constraint.
                If None, the book's last_trade_price is used.

        Returns:
            AuctionResult with equilibrium price and trades
        """
        orders = self.auction_orders.get(ticker, [])
        book = self.get_or_create_book(ticker)

        # Use reference price from argument, or fall back to book's last trade
        ref_price = reference_price or book.last_trade_price

        if not orders:
            return AuctionResult(
                ticker=ticker,
                equilibrium_price=None,
                matched_quantity=0,
                unmatched_bid_quantity=0,
                unmatched_ask_quantity=0,
                trades=[],
                timestamp=self.current_time,
            )

        # Separate bids and asks
        bids = [o for o in orders if o.is_buy and o.is_limit_order]
        asks = [o for o in orders if o.is_sell and o.is_limit_order]

        # Sort: bids descending, asks ascending
        bids.sort(key=lambda o: -o.price)
        asks.sort(key=lambda o: o.price)

        if not bids or not asks:
            # One-sided pre-open: nothing can cross, but the interest must
            # still become the opening continuous book.
            self._park_uncrossed(book, orders)
            return AuctionResult(
                ticker=ticker,
                equilibrium_price=None,
                matched_quantity=0,
                unmatched_bid_quantity=sum(o.quantity for o in bids),
                unmatched_ask_quantity=sum(o.quantity for o in asks),
                trades=[],
                timestamp=self.current_time,
            )

        # Find equilibrium price using maximum volume algorithm
        equilibrium_price, max_volume = self._find_equilibrium_price(
            bids, asks, ref_price
        )

        if equilibrium_price is None:
            # Two-sided but no overlap (the ordinary healthy pre-open) — or no
            # admissible equilibrium. Same rule: the interest becomes the book.
            self._park_uncrossed(book, orders)
            return AuctionResult(
                ticker=ticker,
                equilibrium_price=None,
                matched_quantity=0,
                unmatched_bid_quantity=sum(o.quantity for o in bids),
                unmatched_ask_quantity=sum(o.quantity for o in asks),
                trades=[],
                timestamp=self.current_time,
            )

        # Execute auction trades at equilibrium price
        trades = self._execute_auction_trades(ticker, bids, asks, equilibrium_price)

        # Residual interest becomes the continuous book (same rule as the
        # no-cross paths above — one implementation, one behavior).
        self._park_uncrossed(book, orders)

        # Update book's last trade
        if trades:
            book.last_trade_price = equilibrium_price
            book.last_trade_time = self.current_time
            book.trades.extend(trades)

        return AuctionResult(
            ticker=ticker,
            equilibrium_price=equilibrium_price,
            matched_quantity=sum(t.quantity for t in trades),
            unmatched_bid_quantity=sum(
                o.remaining_quantity for o in bids if o.remaining_quantity > 0
            ),
            unmatched_ask_quantity=sum(
                o.remaining_quantity for o in asks if o.remaining_quantity > 0
            ),
            trades=trades,
            timestamp=self.current_time,
        )

    def run_call_over(
        self,
        tickers: List[str],
        reference_prices: Optional[Dict[str, float]] = None,
    ) -> Dict[str, "AuctionResult"]:
        """Run a call-over: each security is called in turn and crossed once.

        The defining feature of the pre-electronic call-over market (1954 to 10
        September 2006)
        is that securities are called sequentially, each clearing at a single
        maximum-volume price — exactly the opening-auction algorithm,
        applied one ticker at a time. This reuses :meth:`run_auction` per ticker
        (no new matching logic). For the continuous electronic market (from 11
        September 2006) use
        ``submit_order``; for the pre-1954 OTC market use
        ``core/orderbook/dealer_market.DealerMarket``.

        Args:
            tickers: securities to call, in call order.
            reference_prices: optional per-ticker reference (previous VWAP) for
                the +/-10% clearing constraint.

        Returns:
            Dict mapping ticker -> :class:`AuctionResult` for each call.
        """
        refs = reference_prices or {}
        return {t: self.run_auction(t, refs.get(t)) for t in tickers}

    def _find_equilibrium_price(
        self,
        bids: List[Order],
        asks: List[Order],
        reference_price: Optional[float] = None,
    ) -> Tuple[Optional[float], int]:
        """
        Find equilibrium price that maximizes matched volume.

        Constrained, when a reference is given, to the session's normal-board
        limit around it: 10 %, and 15 % in the call-over eras
        (``normal_board_limit_on`` by the engine's date), the band order
        validation applies. Tie-breaker: price closest to the reference.

        Args:
            bids: Sorted bid orders (descending)
            asks: Sorted ask orders (ascending)
            reference_price: Previous session VWAP, the center of the band

        Returns:
            (equilibrium_price, max_volume)
        """
        # Collect all candidate prices
        prices = set()
        for order in bids + asks:
            if order.price is not None:
                prices.add(order.price)

        if not prices:
            return None, 0

        # The day's limit around the reference, when one is available.
        if reference_price is not None and reference_price > 0:
            band = normal_board_limit_on(self.current_time.date())
            lower_bound = reference_price * (1.0 - band)
            upper_bound = reference_price * (1.0 + band)
            prices = {p for p in prices if lower_bound <= p <= upper_bound}

        if not prices:
            return None, 0

        prices = sorted(prices)

        max_volume = 0
        best_price = None

        for price in prices:
            # Calculate supply (asks willing to sell at or below this price)
            supply = sum(
                o.quantity for o in asks if o.price is not None and o.price <= price
            )

            # Calculate demand (bids willing to buy at or above this price)
            demand = sum(
                o.quantity for o in bids if o.price is not None and o.price >= price
            )

            # Matched volume is minimum of supply and demand
            volume = min(supply, demand)

            if volume > max_volume:
                max_volume = volume
                best_price = price
            elif volume == max_volume and volume > 0:
                # Tie-breaker: price closest to reference VWAP
                if reference_price is not None:
                    curr_dist = abs(price - reference_price)
                    best_dist = abs(best_price - reference_price)
                    if curr_dist < best_dist:
                        best_price = price
                else:
                    # No reference: prefer higher price (favors sellers)
                    if best_price is None or price > best_price:
                        best_price = price

        return best_price, max_volume

    def _execute_auction_trades(
        self,
        ticker: str,
        bids: List[Order],
        asks: List[Order],
        equilibrium_price: float,
    ) -> List[Trade]:
        """
        Execute auction trades at equilibrium price.

        All trades execute at the single equilibrium price.

        Args:
            ticker: Stock ticker
            bids: Bid orders (sorted descending)
            asks: Ask orders (sorted ascending)
            equilibrium_price: Auction clearing price

        Returns:
            List of executed trades
        """
        trades = []
        book = self.get_or_create_book(ticker)

        # Filter matchable orders
        matchable_bids = [
            o for o in bids if o.price >= equilibrium_price and o.is_active
        ]
        matchable_asks = [
            o for o in asks if o.price <= equilibrium_price and o.is_active
        ]

        # Match in time priority
        bid_idx = 0
        ask_idx = 0

        while bid_idx < len(matchable_bids) and ask_idx < len(matchable_asks):
            bid = matchable_bids[bid_idx]
            ask = matchable_asks[ask_idx]

            # Skip fully filled orders
            if bid.remaining_quantity == 0:
                bid_idx += 1
                continue
            if ask.remaining_quantity == 0:
                ask_idx += 1
                continue

            # Self-trade prevention (6.6.3)
            if book.enable_self_trade_prevention:
                bid_broker = bid.broker_id or bid.trader_id
                ask_broker = ask.broker_id or ask.trader_id
                if bid_broker == ask_broker:
                    if not (bid.is_omnibus or ask.is_omnibus):
                        # Cancel the smaller order
                        if bid.remaining_quantity <= ask.remaining_quantity:
                            bid.cancel("Self-trade prevention")
                            bid_idx += 1
                        else:
                            ask.cancel("Self-trade prevention")
                            ask_idx += 1
                        continue

            # Calculate fill quantity
            fill_qty = min(bid.remaining_quantity, ask.remaining_quantity)

            # Execute fill at equilibrium price
            bid.fill(fill_qty, equilibrium_price)
            ask.fill(fill_qty, equilibrium_price)

            # Create trade. Same allocator as the continuous path -- the
            # auction must not mint ids in a second format or a second
            # sequence, or the venue-uniqueness invariant holds on one path
            # only (see ``OrderBook._next_trade_id``).
            trade = Trade(
                trade_id=book._next_trade_id(),
                ticker=ticker,
                price=equilibrium_price,
                quantity=fill_qty,
                buyer_order_id=bid.order_id,
                seller_order_id=ask.order_id,
                buyer_trader_id=bid.trader_id,
                seller_trader_id=ask.trader_id,
                aggressor_side=OrderSide.BUY,  # Convention for auction
                timestamp=self.current_time,
            )
            trades.append(trade)

            # Move to next orders if fully filled
            if bid.remaining_quantity == 0:
                bid_idx += 1
            if ask.remaining_quantity == 0:
                ask_idx += 1

        return trades

    def end_auction(self) -> Dict[str, AuctionResult]:
        """
        End auction period and run matching for all tickers.

        Returns:
            Dict of ticker -> AuctionResult
        """
        results = {}

        for ticker in self.auction_orders.keys():
            results[ticker] = self.run_auction(ticker)

        self.is_in_auction = False
        self.auction_orders.clear()

        return results

    # ==================== Session management ====================

    def purge_orders(self, ticker: str, reason: str = "purged") -> int:
        """Cancel every pending order in ``ticker``'s book and its parked stop
        and market-if-touched orders. Returns the number canceled."""
        n = 0
        book = self.order_books.get(ticker)
        if book is not None:
            for order_id, order in list(book.orders.items()):
                if order.is_active and book.cancel_order(order_id):
                    n += 1
        parked = self.stop_orders.get(ticker, [])
        for order in parked:
            if order.is_active:
                order.cancel(reason, at=self.current_time)
                n += 1
        if parked:
            self.stop_orders[ticker] = []
        return n

    def expire_orders(
        self, as_of: Optional[datetime] = None
    ) -> Dict[str, List[Order]]:
        """
        Expire orders across all books.

        Args:
            as_of: Instant to measure against; defaults to each book's clock.

        Returns:
            Dict of ticker -> expired orders
        """
        expired = {}
        for ticker, book in self.order_books.items():
            expired[ticker] = book.expire_orders(as_of=as_of)
        # Parked stops are in no price level, so the books cannot see them.
        when = as_of if as_of is not None else self.current_time
        for ticker, stops in self.stop_orders.items():
            due = [o for o in stops if o.expiry_time is not None and when >= o.expiry_time]
            if due:
                for order in due:
                    order.expire(at=when)
                self.stop_orders[ticker] = [o for o in stops if o not in due]
                expired.setdefault(ticker, []).extend(due)
        return expired
