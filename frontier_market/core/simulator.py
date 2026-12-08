"""
FME Simulator
=============

Main coordinator class that ties all core components together.
This is the primary interface for running FME simulations.

The Simulator provides:
- Unified access to all simulation components
- Timeline-aware initialization
- Full trading session simulation
- Integration with all subsystems

Usage:
------
>>> from frontier_market.core.simulator import Simulator
>>>
>>> # Create simulator for a specific date
>>> sim = Simulator.for_date("2024-06-19")
>>>
>>> # Initialize securities
>>> _ = sim.add_security("MZIM", reference_price=45.50)
>>> _ = sim.add_security("KIBE", reference_price=38.25)
>>>
>>> # Submit orders
>>> board, order, trades = sim.submit_order(
...     ticker="MZIM",
...     side="BUY",
...     quantity=1000,
...     price=45.50,
...     trader_id="TRADER_001",
... )
>>>
>>> # Run opening auction
>>> auction_results = sim.run_opening_auction()
>>>
>>> # Get market state
>>> state = sim.get_market_state()
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, date, time, timedelta
from typing import Dict, List, Optional, Tuple, Union

import random

from .regulatory import (
    RegulatoryEngine,
    Timeline,
    TradingSession,
    MatchingMode,
    get_era_profile,
    settlement_cycle_for_date,
)
from .regulatory.trading_sessions import OrderValidity
from .orderbook import Order, OrderSide, OrderType
from .orderbook.book import Trade
from .orderbook.dealer_market import DealerBook, dealer_config_for_era
from .boards import BoardManager, BoardType
from .settlement import SettlementEngine, BUYIN_TRIGGER_TIME
from .agents import MarketMakerEngine
from ..infrastructure.exact_sum import exact_sum


@dataclass
class Simulator:
    """
    Main FME market simulation coordinator.

    Provides unified access to:
    - Regulatory engine (timeline-aware rules)
    - Order books (per security, per board)
    - Matching engine (continuous + auction)
    - Settlement engine (T+3 with buy-in)
    - Market maker engine (timeline-appropriate)

    Attributes:
        regulatory_engine: Central rules engine
        securities: Managed securities with board managers
        settlement_engine: T+3 settlement coordinator
        mm_engine: Market maker coordinator
        current_time: Simulation time
    """

    regulatory_engine: RegulatoryEngine

    # Security management
    securities: Dict[str, BoardManager] = field(default_factory=dict)
    reference_prices: Dict[str, float] = field(default_factory=dict)

    # Subsystems
    settlement_engine: SettlementEngine = field(default_factory=SettlementEngine)
    mm_engine: MarketMakerEngine = None

    # Optional market-risk engine (frontier_market.risk.RiskEngine). When set with
    # enable_settlement it observes counterparty risk per trade and drives
    # probabilistic delivery at T+3 (settlement failures -> buy-ins). With the
    # default None every delivery settles and no risk signal is emitted.
    risk_engine: Optional[object] = None

    # Optional FME reference-price engine (core.regulatory.reference_price).
    # Opt-in; with the default None the close is the last trade.
    #
    # Set, the session's closing/reference price follows the rules
    # ``ReferencePriceEngine`` implements (R2025 Rules 7.6.1 to 7.6.6): VWAP of
    # the session, rounded to tick, clamped to the daily price limits, with the
    # single-trade exception and the 100-share threshold. Unset, ``end_trading_day`` uses
    # ``BoardManager.get_main_board_price()`` -- the last trade (or the mid) --
    # which satisfies none of those rules. That close feeds
    # ``regulatory_engine.set_previous_close``, and hence the next day's price
    # limits, so the order-book path's default close does not follow the
    # reference-price rules. The daily tape-driven loop
    # (``simulation.MarketSimulation``) does not use ``Simulator`` at all.
    reference_price_engine: Optional[object] = None

    # Optional index engine (core.indices.IndexEngine), attached with
    # ``attach_index_engine``. Opt-in; with the default None the order-book path has
    # no index and no index-driven halt. Attached, every clock step prices the
    # index from each security's main-board price, and the session's first fall
    # of INDEX-20 by more than 5 % halts trading for 30 minutes, the rule's
    # maximum (the exchange's market-wide halt, Rule 9.4.1(ii)): measured from
    # the previous close until continuous trading starts, and from the
    # session's opening value (the index at the first continuous step) after;
    # ``end_trading_day`` rolls the previous close forward.
    index_engine: Optional[object] = None
    _index_halted_today: bool = field(default=False, repr=False)

    # Session state
    current_time: datetime = field(default_factory=datetime.now)
    is_in_auction: bool = False
    trading_session: TradingSession = TradingSession.BEFORE_HOURS

    #: Rolling per-day (value, volume) per ticker, for the block-trade
    #: one-month reference. Bounded at ``BLOCK_TRADE_VWAP_SESSIONS``.
    _month_window: Dict[str, "deque"] = field(default_factory=dict, repr=False)
    #: This session's [value, volume] per ticker, from the trades that set the
    #: average price (``BoardType.sets_average_price``); folded into
    #: ``_month_window`` and cleared at ``end_trading_day``.
    _session_prints: Dict[str, List[float]] = field(default_factory=dict, repr=False)

    #: Every trade this simulator has printed, in execution order, whatever
    #: path produced it.
    #:
    #: ``_record_trade`` is the single funnel for all three matching modes --
    #: continuous submit-time matching, the call-over auction, and OTC dealer
    #: negotiation -- so this is the only complete view. Walking
    #: ``board.trades`` instead misses the dealer path entirely, since
    #: ``_submit_dealer`` has no book to append to: a pre-1954 session read that
    #: way reports no trades while its reference prices move.
    trades: List[Trade] = field(default_factory=list)

    # Statistics
    total_orders: int = 0
    total_trades: int = 0
    total_volume: int = 0
    total_value: float = 0.0

    def __post_init__(self):
        """Initialize subsystems."""
        if self.mm_engine is None:
            self.mm_engine = MarketMakerEngine(regulatory_engine=self.regulatory_engine)
        # The settlement cycle changes on its own dates (T+14 before 1954, T+7
        # from 1954, T+5 from 1 August 2000, T+4 from 10 November 2004, T+3
        # from 4 July 2011: ``era_profile.SETTLEMENT_CYCLE_SCHEDULE``), the
        # same table the tape-driven loop reads. Set from the clock's date here
        # and again at each day's start.
        self.settlement_engine.settlement_days = settlement_cycle_for_date(
            self.current_time
        )

        # Era microstructure: the order-book matching dispatch follows the active
        # era's MatchingMode. CONTINUOUS_LOB (from 11 September 2006) = current
        # submit-time continuous matching. CALL_OVER (1954 to 10 September 2006) = boards accumulate
        # and clear at discrete calls (see run_call). OTC_DEALER (pre-1954) = orders
        # negotiate against an inventory-aware dealer book.
        self._matching_mode: MatchingMode = self.timeline.matching_mode
        self._dealer_book: Optional[DealerBook] = None
        self._dealer_rng: Optional[random.Random] = None
        if self._matching_mode == MatchingMode.OTC_DEALER:
            prof = get_era_profile(self.current_time.date())
            self._dealer_book = DealerBook(dealer_config_for_era(prof))
            self._dealer_rng = random.Random(self.current_time.toordinal())
        elif self._matching_mode == MatchingMode.CALL_OVER:
            # Arm auction accumulation so submitted orders queue for the next call
            # instead of matching continuously.
            self.start_opening_auction()

    @property
    def timeline(self) -> Timeline:
        """Current timeline."""
        return self.regulatory_engine.timeline

    @classmethod
    def for_date(
        cls,
        date_input: Union[str, datetime, date],
        start_in_trading_hours: bool = True,
    ) -> "Simulator":
        """
        Create simulator for a specific date.

        Automatically configures timeline-appropriate rules.

        Args:
            date_input: Target simulation date
            start_in_trading_hours: If True, set time to 10:00 AM (trading hours)

        Returns:
            Configured Simulator
        """
        engine = RegulatoryEngine.for_date(date_input)

        if isinstance(date_input, str):
            dt = datetime.strptime(date_input, "%Y-%m-%d")
        elif isinstance(date_input, date) and not isinstance(date_input, datetime):
            dt = datetime.combine(date_input, time(9, 0))
        else:
            dt = date_input

        # Default to trading hours (10:00 AM) for convenience
        if start_in_trading_hours and dt.hour < 10:
            dt = dt.replace(hour=10, minute=0, second=0, microsecond=0)

        # Set simulation time on regulatory engine
        engine.set_simulation_time(dt)

        sim = cls(
            regulatory_engine=engine,
            current_time=dt,
        )

        # Update trading session
        sim.trading_session = engine.get_current_session()

        return sim

    def set_time(self, new_time: datetime) -> None:
        """
        Set simulation time to a specific datetime.

        Args:
            new_time: The datetime to set
        """
        self.current_time = new_time

        # One clock drives the whole simulator, and each step below depends on
        # it:
        #
        # 1. The regulatory clock. Halts expire against it
        #    (``is_market_halted`` compares the current time with
        #    halt_until), session rules apply by it (an order entered during
        #    PRE_TRADING does not execute), and the market maker's quote
        #    presence is measured from it.
        # 2. The order-book clocks. ``Order.submit_time`` comes from them, so
        #    timestamps track simulated time and identical runs reproduce them.
        #    (Matching does not depend on them: price levels are FIFO by
        #    insertion order, a deque, not sorted on submit_time.)
        # 3. Expiries. ``expire_orders`` runs on every clock step, so an
        #    intraday horizon binds the moment it passes: an IOC residual
        #    leaves the book at once, and a DAY order ends with its day.
        self.regulatory_engine.set_simulation_time(new_time)
        for board_mgr in self.securities.values():
            board_mgr.set_time(new_time)
            board_mgr.expire_orders()

        # Update trading session based on new time
        self.trading_session = (
            self.regulatory_engine.trading_sessions.get_current_session(new_time)
        )
        self._update_index()

    def halt_security(self, ticker: str, reason: str = "material_information") -> None:
        """Halt trading in ``ticker`` for the rest of the session and purge its
        pending orders on every board (Rules 6.10.4 and 6.10.5). The next
        session trades it without the daily limit (Rule 6.10.6)."""
        ticker = ticker.upper()
        self.regulatory_engine.trigger_security_halt(ticker, reason)
        board_mgr = self.securities.get(ticker)
        if board_mgr is not None:
            board_mgr.purge_orders(reason=f"security halt: {reason}")

    def attach_index_engine(self, engine: object) -> None:
        """Drive ``engine`` from this simulator's clock and let its INDEX-20 halt
        the market (see ``index_engine``)."""
        engine.regulatory_engine = self.regulatory_engine
        self.index_engine = engine

    def _index_prices(self) -> Dict[str, float]:
        """Each security's main-board price, else its reference price."""
        prices = {}
        for ticker, board_mgr in self.securities.items():
            price = board_mgr.get_main_board_price()
            prices[ticker] = price if price else self.reference_prices[ticker]
        return prices

    def _update_index(self) -> None:
        """Price the attached index; the session's first INDEX-20 trigger halts
        the market for 30 minutes."""
        if self.index_engine is None:
            return
        self.index_engine.update(self._index_prices())
        index20 = self.index_engine.index20
        continuous = self.trading_session == TradingSession.REGULAR
        # The first continuous step prices the opening auction's prints: they
        # are the opening session's, so they are tested against the previous
        # close, and they set the opening value every later step is tested
        # against.
        opening_prints = continuous and index20.opening_index is None
        if not self._index_halted_today and self.index_engine.check_circuit_breaker(
            continuous=continuous and not opening_prints
        ):
            self._index_halted_today = True
        if opening_prints:
            index20.mark_open()

    def advance_time(self, minutes: int) -> None:
        """
        Advance simulation time by a number of minutes.

        Updates current_time and trading session state.

        Args:
            minutes: Number of minutes to advance
        """
        new_time = self.current_time + timedelta(minutes=minutes)
        self.set_time(new_time)

    # ==================== Security management ====================

    def add_security(
        self,
        ticker: str,
        reference_price: float,
        on_recovery_board: bool = False,
    ) -> BoardManager:
        """
        Add a security to the simulation.

        Creates board manager with appropriate boards for timeline.

        Args:
            ticker: Stock ticker
            reference_price: Initial reference price
            on_recovery_board: Whether on recovery board

        Returns:
            Created BoardManager
        """
        ticker = ticker.upper()

        if ticker in self.securities:
            return self.securities[ticker]

        # Create board manager
        board_mgr = BoardManager(
            ticker=ticker,
            regulatory_engine=self.regulatory_engine,
        )

        if on_recovery_board:
            board_mgr.add_to_recovery_board()

        # Start the new board on the simulator's clock, not wall-clock — a
        # security added mid-session must not stamp orders with datetime.now().
        board_mgr.set_time(self.current_time)

        self.securities[ticker] = board_mgr
        self.reference_prices[ticker] = reference_price

        # Update price references
        self.regulatory_engine.set_previous_close(ticker, reference_price)
        self.settlement_engine.set_previous_average(ticker, reference_price)
        self.mm_engine.set_reference_price(ticker, reference_price)
        # Seed the FME engine's day-1 reference (opt-in). Without it the
        # single-trade exception and the 100-share threshold have no previous
        # reference to fall back to and would return 0.0 on the first session.
        if self.reference_price_engine is not None:
            self.reference_price_engine.set_previous_reference(
                ticker, reference_price
            )

        # In call-over eras the board accumulates orders for the next call rather
        # than matching on submit, so arm auction mode on the freshly-added board.
        if self._matching_mode == MatchingMode.CALL_OVER:
            board_mgr.start_auction()

        return board_mgr

    def get_security(self, ticker: str) -> Optional[BoardManager]:
        """Get board manager for a security."""
        return self.securities.get(ticker.upper())

    def list_securities(self) -> List[str]:
        """List all securities in simulation."""
        return list(self.securities.keys())

    # ==================== Order submission ====================

    def submit_order(
        self,
        ticker: str,
        side: Union[str, OrderSide],
        quantity: int,
        price: Optional[float] = None,
        trader_id: str = "UNKNOWN",
        order_type: Union[str, OrderType] = OrderType.LIMIT,
        validity: Union[str, OrderValidity] = OrderValidity.DAY,
        force_board: Optional[BoardType] = None,
        pct_of_shares: float = 0.0,
        **kwargs,
    ) -> Tuple[BoardType, Order, List[Trade]]:
        """
        Submit an order to the simulation.

        Handles:
        - Order validation
        - Board routing
        - Matching (if continuous trading)
        - Settlement recording

        Args:
            ticker: Stock ticker
            side: "BUY" or "SELL"
            quantity: Order quantity
            price: Limit price (None for market orders)
            trader_id: Trader identifier
            order_type: Order type
            validity: Order validity
            force_board: Force specific board
            pct_of_shares: Fraction of the issuer's outstanding shares this
                order represents (0.0-1.0). The Block Trade Board is
                unreachable without it: the two-path test is
                ``(>= 3B FMU AND >= 5 %)`` or ``(< 3B FMU AND > 15 %)``, so at
                the 0.0 default neither path can be satisfied at any size or
                value. The caller supplies it because only the caller knows the
                issuer's share count -- the order book does not carry a
                securities registry.
            **kwargs: Additional order parameters

        Returns:
            (board_type, order, trades) tuple
        """
        ticker = ticker.upper()

        # Convert string enums. ``validity`` was omitted here for a long time
        # even though it is typed ``Union[str, OrderValidity]`` like the other
        # two, so a string reached the book and compared unequal to every enum
        # member. ``Order.__post_init__`` normalizes as well — belt and braces,
        # since the book can be driven directly — but coercing here keeps the
        # value consistent for anything this method does before constructing.
        if isinstance(side, str):
            side = OrderSide[side.upper()]
        if isinstance(order_type, str):
            order_type = OrderType[order_type.upper()]
        if isinstance(validity, str):
            validity = OrderValidity[validity.upper()]

        # Get or create security
        if ticker not in self.securities:
            raise ValueError(f"Security {ticker} not added to simulation")

        board_mgr = self.securities[ticker]

        # OTC dealer era (pre-1954): orders negotiate against the inventory-aware
        # dealer book rather than a limit order book.
        if self._matching_mode == MatchingMode.OTC_DEALER:
            return self._submit_dealer(
                ticker, side, quantity, price, trader_id, order_type
            )

        # Submit order
        # ``validity`` is an explicit named parameter, so it is not in
        # **kwargs — it has to be forwarded by name, or every order would come
        # out DAY whatever the caller asked for.
        board_type, order, trades = board_mgr.submit_order(
            side=side,
            quantity=quantity,
            price=price,
            trader_id=trader_id,
            order_type=order_type,
            force_board=force_board,
            validity=validity,
            pct_of_shares=pct_of_shares,
            **kwargs,
        )

        self.total_orders += 1
        self.total_trades += len(trades)

        # Record trades for settlement
        for trade in trades:
            self._record_trade(trade, board_type)

        return board_type, order, trades

    def _submit_dealer(
        self,
        ticker: str,
        side: OrderSide,
        quantity: int,
        price: Optional[float],
        trader_id: str,
        order_type: OrderType,
    ) -> Tuple[BoardType, Order, List[Trade]]:
        """OTC dealer execution (pre-1954, OTC_DEALER era).

        Negotiates one trade against the inventory-aware dealer book
        (``core/orderbook/dealer_market.py``: Ho-Stoll quote + DGP search + Nash
        bargaining). No limit order book is used: the order either fills at the
        negotiated price or returns unfilled (search failure / dealer inventory
        cap). The dealer is the counterparty.
        """
        # A price-less order is a market order to the dealer (the negotiated price
        # comes from the dealer quote), so it must not be typed as a LIMIT order.
        ot = order_type
        if price is None and ot == OrderType.LIMIT:
            ot = OrderType.MARKET
        # Simulated submit time and a deterministic id: this path constructs
        # its own Order rather than going through a book, so it gets neither
        # for free. Without them a pre-1954 dealer order would carry the wall
        # clock and an id that changes from run to run.
        order = Order(
            ticker=ticker,
            side=side,
            order_type=ot,
            quantity=quantity,
            price=price,
            trader_id=trader_id,
            submit_time=self.current_time,
            order_id=f"O-DEALER-{ticker}-{self.total_orders + 1:08d}",
        )
        self.total_orders += 1

        mid = self.reference_prices.get(ticker) or (price or 0.0)
        fill = self._dealer_book.negotiate(
            ticker=ticker,
            side_is_buy=(side == OrderSide.BUY),
            quantity=quantity,
            mid=mid,
            rng=self._dealer_rng,
        )
        if fill is None:
            return BoardType.NORMAL, order, []

        is_buy = side == OrderSide.BUY
        trade = Trade(
            trade_id=f"OTC-{self.total_trades + 1}-{ticker}",
            ticker=ticker,
            price=fill.price,
            quantity=fill.quantity,
            buyer_order_id=order.order_id if is_buy else "DEALER",
            seller_order_id="DEALER" if is_buy else order.order_id,
            buyer_trader_id=trader_id if is_buy else "DEALER",
            seller_trader_id="DEALER" if is_buy else trader_id,
            aggressor_side=side,
            timestamp=self.current_time,
        )
        order.fill(fill.quantity, fill.price)
        self.total_trades += 1
        self._record_trade(trade, BoardType.NORMAL)
        self.reference_prices[ticker] = fill.price
        return BoardType.NORMAL, order, [trade]

    def _contributes_to_reference_price(self) -> bool:
        """Whether trades in the current phase feed the session VWAP.

        Era-aware by design. ``TradingSession.allows_continuous_execution`` is
        ``self == REGULAR``, and ``REGULAR`` exists only in ``CONTINUOUS_LOB``
        eras: it is ``False`` in every phase of the call-over and OTC eras.
        Gating on it would record no trades before 11 September 2006, so the
        engine would never update a close there, without an error.

        * ``CONTINUOUS_LOB``: only ``REGULAR``, which is the cited rule --
          the reference price is the VWAP of the *Regular Trading* session, so
          the opening auction does not contribute.
        * ``CALL_OVER`` / ``OTC_DEALER``: there is no continuous "regular
          session" to speak of -- the call, or the dealer window, IS the
          market -- so any phase that can execute contributes. The cited rule
          presupposes the continuous market and cannot be applied literally.
        """
        rules = self.regulatory_engine.trading_sessions
        session = self.trading_session
        if self._matching_mode == MatchingMode.CONTINUOUS_LOB:
            return rules.is_continuous_trading(session)
        return rules.effective_matching_mode(session) != "NONE"

    def _record_trade(self, trade: Trade, board: BoardType) -> None:
        """Record a trade for settlement, and retain it.

        ``board`` is where it printed. Only a board that sets the average price
        (``BoardType.sets_average_price``: not odd lots, buy-ins or block trades)
        feeds the session close and the block-trade reference.
        """
        self.trades.append(trade)
        self.total_volume += trade.quantity
        self.total_value += trade.value
        # Trade dates, for the untraded-for-three-months exemption (Rule
        # 5.10.5(iii)).
        self.regulatory_engine.price_limits.record_trade(
            trade.ticker, self.current_time.date()
        )

        if board.sets_average_price:
            tally = self._session_prints.setdefault(trade.ticker, [0.0, 0.0])
            tally[0] += trade.value
            tally[1] += trade.quantity
            # FME reference price (opt-in): accumulate the session VWAP. No-op
            # unless a ``reference_price_engine`` was supplied.
            if (
                self.reference_price_engine is not None
                and self._contributes_to_reference_price()
            ):
                self.reference_price_engine.record_trade(
                    trade.ticker, trade.price, trade.quantity
                )

        # A registered market maker's fill moves its inventory and profit.
        for party, is_buy in ((trade.buyer_trader_id, True), (trade.seller_trader_id, False)):
            if self.mm_engine.get_market_maker(party) is not None:
                self.mm_engine.update_inventory(
                    party, trade.ticker, trade.quantity, is_buy, trade.price
                )

        self.settlement_engine.record_trade(
            trade_id=trade.trade_id,
            ticker=trade.ticker,
            buyer_id=trade.buyer_trader_id,
            seller_id=trade.seller_trader_id,
            quantity=trade.quantity,
            price=trade.price,
            trade_date=self.current_time.date(),
        )

        # Counterparty/settlement risk awareness (observational; the trade is
        # already matched). No-op unless a risk engine with enable_settlement.
        if self.risk_engine is not None:
            self.risk_engine.on_trade(
                trade.trade_id, trade.buyer_trader_id, trade.seller_trader_id,
                trade.ticker, trade.quantity, trade.price,
            )

    def cancel_order(
        self,
        ticker: str,
        order_id: str,
    ) -> bool:
        """Cancel an order."""
        ticker = ticker.upper()

        if ticker not in self.securities:
            return False

        return self.securities[ticker].cancel_order(order_id)

    # ==================== Auction management ====================

    def start_opening_auction(self) -> None:
        """Start opening auction phase."""
        self.is_in_auction = True

        for board_mgr in self.securities.values():
            board_mgr.start_auction()

    def run_opening_auction(self) -> Dict[str, dict]:
        """
        Run opening auction for all securities.

        Returns:
            Dict of ticker -> auction results
        """
        results = {}

        for ticker, board_mgr in self.securities.items():
            results[ticker] = board_mgr.run_auction()

            # Record auction trades for settlement
            for board_name, board_results in results[ticker].items():
                if hasattr(board_results, "trades"):
                    for trade in board_results.trades:
                        self._record_trade(trade, BoardType(board_name))

        self.is_in_auction = False
        return results

    def run_call(self, label: Optional[str] = None) -> Dict[str, dict]:
        """Run one call-over clearing across all securities (CALL_OVER eras).

        Each security is called and cleared once at a single maximum-volume price
         via the per-board auction, recording trades for settlement.
        After clearing, auction accumulation is re-armed so a subsequent call (e.g.
        the closing call) collects fresh orders — a call-over trading day runs this
        at the morning and closing call times (see ``TradingSessionRules.call_times``).
        For non-call-over eras this is a single opening-auction clearing.

        Args:
            label: optional tag (e.g. "morning", "closing") for callers/telemetry.

        Returns:
            Dict of ticker -> per-board auction results.
        """
        results = self.run_opening_auction()
        if self._matching_mode == MatchingMode.CALL_OVER:
            # Re-arm accumulation for the next call of the day.
            self.start_opening_auction()
        return results

    def end_opening_auction(self) -> Dict[str, dict]:
        """End auction and start continuous trading."""
        results = {}

        for ticker, board_mgr in self.securities.items():
            results[ticker] = board_mgr.end_auction()

        self.is_in_auction = False
        return results

    # ==================== Session management ====================

    def start_trading_day(self) -> None:
        """Initialize a new trading day.

        Raises:
            ValueError: if the exchange does not trade on the clock's date (a
                weekend or a public holiday in FME's calendar). Order expiry and
                settlement follow that calendar, so a session on such a day would
                date its DAY orders to the next session's close and carry them
                over. ``RegulatoryEngine.trading_sessions.is_trading_day`` tells
                which days trade.
        """
        today = self.current_time.date()
        if not self.regulatory_engine.trading_sessions.is_trading_day(today):
            raise ValueError(
                f"{today.isoformat()} is not a trading day (a weekend or a public "
                "holiday in FME's calendar); start the session on a trading day"
            )
        # A new session may halt once more on INDEX-20 (before the clock moves,
        # which prices the index).
        self._index_halted_today = False
        # The day's session hours and settlement cycle (both change on their
        # own dates), then the clock to the start of pre-trading. Session
        # rules built with explicit times keep them.
        sessions = self.regulatory_engine.trading_sessions
        if sessions.follows_dated_hours:
            sessions.set_date(today)
        self.settlement_engine.settlement_days = settlement_cycle_for_date(today)
        self.set_time(datetime.combine(today, sessions.PRE_TRADING_START))

        # Reset daily market-maker state, not the registry: a maker registered
        # before the open must still be there when the day begins.
        # ``MarketMakerEngine.start_trading_day`` resets each formal maker's
        # daily counters and begins presence tracking, leaving the registry
        # intact. Broker-driven makers carry no
        # daily state (no counters, no session hooks), so they need no reset.
        self.mm_engine.start_trading_day()

        # A new session: last session's security halts lift, into a session
        # without the daily limit (Rule 6.10.6); untraded securities are
        # checked for Rule 5.10.5(iii).
        self.regulatory_engine.price_limits.start_new_session(today)

        # Begin a fresh accumulation window for the FME reference price
        # (opt-in). ``end_trading_day`` already promotes and clears, so this is
        # a no-op in the normal end-then-start ordering; it is what protects a
        # caller who starts a day without having ended the previous one.
        if self.reference_price_engine is not None:
            self.reference_price_engine.start_new_day()

    def end_trading_day(self) -> dict:
        """
        End trading day and process settlements.

        Returns:
            End of day summary
        """
        # Expire orders as of the session close, not the current clock time.
        # This method ends the trading day, so a DAY order must not survive into
        # the next session (where it could fill at a price nobody still stood
        # behind), even when the caller ends the day before the close.
        # GTD/GTC horizons are unaffected: their expiry is later than today's
        # close, so this comparison leaves them resting.
        close_at = datetime.combine(
            self.current_time.date(),
            self.regulatory_engine.trading_sessions.CLOSE_START,
        )
        expired_orders = {}
        for ticker, board_mgr in self.securities.items():
            expired_orders[ticker] = board_mgr.expire_orders(as_of=close_at)

        # Block-trade reference: a rolling one-month VWAP.
        #
        # ``PriceLimitRules.get_limits`` reads ``block_trade_reference_prices``
        # for the Block Trade Board's +/-30 % band and falls back to the
        # previous close when the ticker is absent; this keeps it filled.
        #
        # A month, not a session: ``ReferencePriceEngine.calculate_vwap``
        # accumulates one session and is therefore the wrong instrument.
        self._accumulate_block_trade_reference()

        # Update reference prices.
        #
        # Two implementations, and the difference is not cosmetic. The default
        # path below takes the last trade (or the mid) on the security's main
        # board (the recovery board while it is on it): no VWAP, no tick
        # rounding, no price-limit clamp, no single-trade exception and no
        # 100-share threshold -- i.e. none of the rules that
        # ``core/regulatory/reference_price.py`` implements (R2025 Rules 7.6.1
        # to 7.6.6). Supply a
        # ``reference_price_engine`` to get the rule-faithful close instead.
        if self.reference_price_engine is not None:
            engine = self.reference_price_engine
            limits = {
                ticker: self.regulatory_engine.price_limits.get_limits(ticker)
                for ticker in self.securities
            }
            closes = engine.compute_all_closing_prices(price_limits=limits)
            for ticker, (price, _reason) in closes.items():
                if price and ticker in self.securities:
                    self.reference_prices[ticker] = price
                    self.regulatory_engine.set_previous_close(ticker, price)
            # Promote today's closes to tomorrow's references and clear the
            # session here rather than in ``start_trading_day``: a caller that
            # ends a day without starting the next one would otherwise carry
            # today's trades into tomorrow's VWAP.
            engine.start_new_day(
                new_references={t: p for t, (p, _r) in closes.items() if p}
            )
        else:
            for ticker, board_mgr in self.securities.items():
                new_price = board_mgr.get_main_board_price()
                if new_price:
                    self.reference_prices[ticker] = new_price
                    self.regulatory_engine.set_previous_close(ticker, new_price)

        # Roll the attached index: today's closes become tomorrow's previous
        # close for the INDEX-20 halt test.
        if self.index_engine is not None:
            self.index_engine.end_of_day(
                {t: self.reference_prices[t] for t in self.securities}
            )

        return {
            "date": self.current_time.date().isoformat(),
            "total_orders": self.total_orders,
            "total_trades": self.total_trades,
            "total_volume": self.total_volume,
            "total_value": self.total_value,
            "expired_orders": expired_orders,
        }

    # ==================== Settlement ====================

    #: Trading sessions in the block-trade reference window. ~21 sessions is a
    #: calendar month of trading; the rules say "one-month average" without
    #: fixing a session count, so this is a stated modeling choice rather than
    #: a cited constant.
    BLOCK_TRADE_VWAP_SESSIONS = 21

    def _accumulate_block_trade_reference(self) -> None:
        """Fold this session's prints into each ticker's rolling month VWAP.

        Volume-weighted across the window rather than a mean of daily VWAPs: a
        thin day should not carry the same weight as a heavy one, and a mean of
        means is not a VWAP.

        Only the trades that set the average price count
        (``BoardType.sets_average_price``): the rules keep odd-lot and buy-in
        prices out of the average price and report block trades off market, so
        a block trade does not move the reference that bands the next one. The
        rules say "average price ... for the last one month" without saying how
        it is weighted; volume weighting is a modeling choice.
        """
        session_prints, self._session_prints = self._session_prints, {}

        for ticker, (value, volume) in session_prints.items():
            if volume <= 0:
                continue
            window = self._month_window.setdefault(
                ticker, deque(maxlen=self.BLOCK_TRADE_VWAP_SESSIONS)
            )
            window.append((value, volume))

        for ticker, window in self._month_window.items():
            total_value = exact_sum(v for v, _q in window)
            total_volume = exact_sum(q for _v, q in window)
            if total_volume > 0:
                self.regulatory_engine.price_limits.set_block_trade_reference(
                    ticker, total_value / total_volume
                )

    def _buyin_market_prices(self) -> Dict[str, float]:
        """The prevailing price each buy-in price is compared with: the
        main-board price (else the reference price), or the best bid on the
        Normal Board for a security trading without the daily limit (Rules
        6.4.1.4 and 6.4.1.5)."""
        exempt = self.regulatory_engine.price_limits.limit_exempt
        out: Dict[str, float] = {}
        for ticker, board_mgr in self.securities.items():
            price = None
            if ticker in exempt:
                normal = board_mgr.get_board(BoardType.NORMAL)
                price = normal.best_bid if normal is not None else None
            if not price:
                price = board_mgr.get_main_board_price() or self.reference_prices.get(ticker)
            if price:
                out[ticker] = price
        return out

    def process_settlements(self) -> dict:
        """
        Process the settlements due on the current date.

        With a risk engine, it decides each seller's delivery, and a failed
        delivery is bought in at or after 11:30 (``BUYIN_TRIGGER_TIME``).
        Without one, delivery is not modeled: every obligation due delivers in
        full and settles, so there are no fails and no buy-ins.
        """
        current_date = self.current_time.date()

        if self.risk_engine is not None:
            # Risk-driven settlement: decide each due delivery (seeded
            # probabilistic failure). Delivered obligations settle; undelivered
            # seller obligations stay pending -> buy-in, so the step on the due
            # date settles or fails.
            settled, failed = [], []
            for obl in self.settlement_engine.get_obligations_due_on(current_date):
                if not obl.is_pending:
                    continue
                if obl.is_seller:
                    if self.risk_engine.decide_delivery(obl):
                        self.settlement_engine.record_securities_delivery(
                            obl.obligation_id, obl.remaining_quantity
                        )
                        settled.append(obl)
                    else:
                        failed.append(obl)  # left undelivered -> buy-in
                else:  # buyer: cash always delivered (modeled risk is delivery)
                    self.settlement_engine.record_cash_delivery(
                        obl.obligation_id, obl.remaining_cash
                    )
                    settled.append(obl)

            buyin_results = []
            if self.current_time.time() >= BUYIN_TRIGGER_TIME:
                buyin_results = self.settlement_engine.execute_buyins(
                    self.current_time, market_prices=self._buyin_market_prices(),
                )

            self.risk_engine.assess_settlement(settled, failed, buyin_results)

            return {
                "date": current_date.isoformat(),
                "settled": len(settled),
                "failed": len(failed),
                "buyins": len(buyin_results),
                "buyin_cost": exact_sum(r.cost_difference for r in buyin_results),
            }

        # Without a risk engine, delivery is not modeled: each obligation due
        # today delivers in full and settles. Nothing records a delivery
        # otherwise, so every obligation would count as failed on its date and
        # every seller would be bought in.
        settled = []
        for obl in self.settlement_engine.get_obligations_due_on(current_date):
            if not obl.is_pending:
                continue
            if obl.is_seller:
                self.settlement_engine.record_securities_delivery(
                    obl.obligation_id, obl.remaining_quantity
                )
            else:
                self.settlement_engine.record_cash_delivery(
                    obl.obligation_id, obl.remaining_cash
                )
            settled.append(obl)

        return {
            "date": current_date.isoformat(),
            "settled": len(settled),
            "failed": 0,
            "buyins": 0,
            "buyin_cost": 0,
        }

    # ==================== Market makers ====================

    def register_market_maker(
        self,
        mm_id: str,
        assigned_securities: Optional[List[str]] = None,
        capital: float = 100_000_000.0,
    ):
        """
        Register a market maker.

        Type depends on timeline (broker-driven or formal).
        """
        return self.mm_engine.register_market_maker(
            mm_id=mm_id,
            assigned_securities=assigned_securities,
            capital=capital,
        )

    def get_mm_quotes(
        self,
        mm_id: str,
        tickers: Optional[List[str]] = None,
    ) -> Dict[str, tuple]:
        """Get quotes from a market maker."""
        return self.mm_engine.get_quotes(mm_id, tickers)

    # ==================== Market state ====================

    def get_market_state(self) -> dict:
        """
        Get current market state.

        Returns comprehensive snapshot of simulation state.
        """
        securities_state = {}

        for ticker, board_mgr in self.securities.items():
            securities_state[ticker] = {
                "reference_price": self.reference_prices.get(ticker),
                "normal_board_price": board_mgr.get_normal_board_price(),
                "statistics": board_mgr.get_statistics(),
                "l1": board_mgr.get_all_l1(),
            }

        return {
            "timestamp": self.current_time.isoformat(),
            "timeline": self.timeline.value,
            "session": self.trading_session.value,
            "is_in_auction": self.is_in_auction,
            "securities": securities_state,
            "statistics": {
                "total_orders": self.total_orders,
                "total_trades": self.total_trades,
                "total_volume": self.total_volume,
                "total_value": self.total_value,
            },
            "settlement": self.settlement_engine.get_statistics(),
            "market_makers": self.mm_engine.get_all_statistics(),
        }

    def get_order_book(
        self,
        ticker: str,
        board: BoardType = BoardType.NORMAL,
        levels: int = 5,
    ) -> dict:
        """Get order book depth for a security."""
        ticker = ticker.upper()

        if ticker not in self.securities:
            return {"error": f"Security {ticker} not found"}

        board_mgr = self.securities[ticker]
        book = board_mgr.get_board(board)

        if book is None:
            return {"error": f"Board {board.value} not available"}

        return book.get_depth(levels)

    def describe(self) -> str:
        """Get human-readable description of simulation state."""
        lines = [
            "=" * 50,
            "FME Simulator",
            "=" * 50,
            f"Timeline: {self.timeline.description}",
            f"Current Time: {self.current_time}",
            f"Session: {self.trading_session.value}",
            f"In Auction: {self.is_in_auction}",
            "",
            f"Securities: {len(self.securities)}",
            f"Total Orders: {self.total_orders}",
            f"Total Trades: {self.total_trades}",
            f"Total Volume: {self.total_volume:,}",
            f"Total Value: {self.total_value:,.2f} FMU",
            "",
            self.regulatory_engine.describe(),
        ]
        return "\n".join(lines)
