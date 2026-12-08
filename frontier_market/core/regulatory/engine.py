"""
FME Regulatory Engine
=====================

Central coordinator for FME's trading rules and regulations: every simulation
component reads the rules through this engine.

The RegulatoryEngine provides:
- Timeline-aware rules enforcement
- Order validation (tick sizes, price limits, board routing)
- Session management
- Market/Security halt coordination

Usage:
------
>>> from frontier_market.core.regulatory import RegulatoryEngine
>>> engine = RegulatoryEngine.for_date("2024-06-19")
>>> engine.price_limits.set_previous_close("MZIM", 45.00)
>>>
>>> # Validate an order: the price is off the tick, so it is rounded.
>>> result = engine.validate_order(
...     ticker="MZIM",
...     quantity=150,
...     price=45.07,
...     value_fmu=6760.50,
... )
>>> result.is_valid, result.adjusted_price, result.board
(True, 45.05, <BoardType.NORMAL: 'NORMAL'>)
>>> result.warnings
['Price 45.07 invalid tick, rounded to 45.05']
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, date, time
from typing import Optional, List, Union

from .era_profile import MatchingMode
from .timeline import Timeline, get_timeline
from .board_lots import BoardLotRules, BoardType
from .tick_sizes import TickSizeRules
from .price_limits import PriceLimitRules
from .trading_sessions import TradingSessionRules, TradingSession, OrderValidity
from .reference_price import ReferencePriceEngine


def _as_datetime(value: Union[str, datetime, date]) -> datetime:
    """Coerce ``for_date``'s input to a datetime for the engine's clock.

    Mid-session (10:00) rather than midnight: an engine built for a date is
    being asked about that trading day, and midnight is before every session
    opens, so ``get_current_session`` would report BEFORE_HOURS for a date the
    caller clearly meant to trade on.
    """
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(10, 0))
    return datetime.combine(date.fromisoformat(str(value)[:10]), time(10, 0))


@dataclass
class ValidationResult:
    """Result of order validation."""

    is_valid: bool
    adjusted_price: Optional[float] = None
    board: Optional[BoardType] = None
    session: Optional[TradingSession] = None
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class RegulatoryEngine:
    """
    Central FME regulatory rules engine.

    Coordinates all rule subsystems:
    - Board lot rules (order routing)
    - Tick size rules (price validation)
    - Price limit rules (daily limits)
    - Trading session rules (timing)
    """

    timeline: Timeline
    board_lots: BoardLotRules
    tick_sizes: TickSizeRules
    price_limits: PriceLimitRules
    trading_sessions: TradingSessionRules
    reference_price_engine: ReferencePriceEngine = field(
        default_factory=ReferencePriceEngine
    )

    # Simulation time (can be set externally).
    #
    # The default is the wall clock, the only sensible answer when no date was
    # supplied at all. ``for_date`` seeds this from the date it was asked for,
    # so an engine built for 1954 runs its session lookups on a 1954 date.
    current_datetime: datetime = field(default_factory=lambda: datetime.now())

    def __post_init__(self):
        # Ensure all subsystems use the same timeline
        if hasattr(self.board_lots, "timeline"):
            self.board_lots.timeline = self.timeline
        if hasattr(self.price_limits, "timeline"):
            self.price_limits.timeline = self.timeline
        # Keep the intraday session regime consistent with the era so the
        # call-over and OTC timelines report call-over / dealer sessions (no continuous REGULAR),
        # regardless of how the engine was constructed.
        if hasattr(self.trading_sessions, "matching_mode"):
            self.trading_sessions.matching_mode = self.timeline.matching_mode

    @classmethod
    def for_date(
        cls,
        date_input: Union[str, datetime, date],
    ) -> "RegulatoryEngine":
        """
        Create a RegulatoryEngine for a specific date.

        This automatically selects the correct timeline and rules.

        Args:
            date_input: Target date

        Returns:
            Configured RegulatoryEngine
        """
        timeline = get_timeline(date_input)
        on = _as_datetime(date_input).date()
        # The date's tick table and session hours (both change on their own
        # dates, the tick table on 11 September 2006).
        tick_sizes = TickSizeRules(on=on)

        return cls(
            current_datetime=_as_datetime(date_input),
            timeline=timeline,
            board_lots=BoardLotRules(timeline=timeline),
            tick_sizes=tick_sizes,
            price_limits=PriceLimitRules(timeline=timeline),
            trading_sessions=TradingSessionRules.for_date(on),
            reference_price_engine=ReferencePriceEngine(tick_rules=tick_sizes),
        )

    @classmethod
    def for_timeline(cls, timeline: Timeline) -> "RegulatoryEngine":
        """
        Create a RegulatoryEngine for a specific timeline.

        The tick table and session hours are those of the era's first day (its
        last day for the open-past era); the clock stays the wall clock.
        :meth:`for_date` is exact for a date.

        Args:
            timeline: Target timeline enum

        Returns:
            Configured RegulatoryEngine
        """
        profile = timeline.profile
        on = profile.start or profile.end
        tick_sizes = TickSizeRules(on=on)

        return cls(
            timeline=timeline,
            board_lots=BoardLotRules(timeline=timeline),
            tick_sizes=tick_sizes,
            price_limits=PriceLimitRules(timeline=timeline),
            trading_sessions=TradingSessionRules.for_date(on),
            reference_price_engine=ReferencePriceEngine(tick_rules=tick_sizes),
        )

    def set_simulation_time(self, dt: datetime) -> None:
        """Set the current simulation time."""
        self.current_datetime = dt

    def get_current_session(self) -> TradingSession:
        """Get the current trading session (returns MARKET_HALT if halted)."""
        if self.price_limits.is_market_halted(self.current_datetime):
            return TradingSession.MARKET_HALT
        return self.trading_sessions.get_current_session(self.current_datetime)

    # ==================== Order validation ====================

    def validate_order(
        self,
        ticker: str,
        quantity: int,
        price: float,
        value_fmu: Optional[float] = None,
        pct_of_shares: float = 0.0,
        is_market_order: bool = False,
        validity: OrderValidity = OrderValidity.DAY,
        check_session: bool = True,
        board: Optional[BoardType] = None,
    ) -> ValidationResult:
        """
        Comprehensive order validation.

        Validates:
        1. Trading session allows order entry
        2. Tick size compliance
        3. Price limit compliance
        4. Board lot routing

        Args:
            ticker: Stock ticker
            quantity: Number of shares
            price: Order price
            value_fmu: Total value (calculated if None)
            pct_of_shares: Fraction of outstanding shares (0.0-1.0). Required
                for the block-trade two-path test; 0.0 means "not supplied",
                under which no order can qualify as a block trade.
            is_market_order: Whether this is a market order
            validity: Order validity type
            check_session: Whether to check trading session
            board: The board the order will actually land on. ``None`` derives
                it here from the routing rules.

        Returns:
            ValidationResult with validation details

        The board must be the one the order lands on
        --------------------------------------------
        ``BoardManager.submit_order`` accepts ``force_board``, so the board the
        order lands on can differ from the one routing would pick. Validating a
        re-derived board instead would, for example, accept a 5-share order
        forced onto the Block Trade Board as a valid odd lot and bypass every
        block-trade rule. The board is therefore an input, and the price limits
        are checked against it too, which is what applies the Block Trade
        Board's 30 % band.
        """
        errors = []
        warnings = []
        adjusted_price = price

        # Calculate value if not provided
        if value_fmu is None:
            value_fmu = price * quantity

        # 1. Session validation
        session = self.get_current_session()
        if check_session:
            can_submit, reason = self.trading_sessions.can_submit_order(
                session, is_market_order, validity
            )
            if not can_submit:
                errors.append(reason)

        # 2. Check market halt
        if self.price_limits.is_market_halted(self.current_datetime):
            errors.append("Market is currently halted")

        # 3. Check security halt (no trading for the rest of the session,
        #    Rule 6.10.4)
        if self.price_limits.is_security_halted(ticker):
            errors.append(f"Security {ticker} is halted for the rest of the session")

        # 3b. No market order on the trading system for a security that did not
        #     trade in the previous session (Rules 5.10.3 and 5.10.7). Every
        #     market-type order is refused (market, market-to-limit, MFMO,
        #     MFLO, MITO): each executes at the best available price.
        if (
            is_market_order
            and self.timeline.matching_mode == MatchingMode.CONTINUOUS_LOB
            and self.price_limits.market_orders_refused(ticker)
        ):
            errors.append(
                f"No market order for {ticker}: no trade was concluded in the "
                f"previous session (Rule 5.10.7)"
            )

        # 4. Tick size validation
        if not is_market_order:
            if not self.tick_sizes.is_valid_price(price):
                adjusted_price = self.tick_sizes.round_to_tick(price)
                warnings.append(
                    f"Price {price:.2f} invalid tick, "
                    f"rounded to {adjusted_price:.2f}"
                )

        # 5. Board routing. Resolved before the price check, because the band
        #    is board-specific (Block Trade 30 % off the 1-month VWAP, Recovery
        #    5 %, Normal 10 %); checking the price first would measure every
        #    order against the Normal band whatever board it landed on.
        if board is None:
            board = self.board_lots.get_board_for_order(
                ticker=ticker,
                quantity=quantity,
                value_fmu=value_fmu,
                pct_of_shares=pct_of_shares,
            )

        # 6. Price limit validation
        if not is_market_order:
            is_valid, clamped, reason = self.price_limits.check_price(
                ticker, adjusted_price, board
            )
            if not is_valid:
                if "below_lower" in reason or "above_upper" in reason:
                    errors.append(
                        f"Price {adjusted_price:.2f} outside limits: {reason}"
                    )
                    adjusted_price = clamped
                elif reason == "no_reference_price":
                    # There is no band to clamp to, so there is nothing to
                    # adjust -- the order is simply refused. Listed explicitly
                    # rather than folded into the branch above, because that
                    # branch's job is "clamp to the edge", and clamping to an
                    # unknown edge would turn (0.0, inf) into a pass.
                    errors.append(
                        f"No reference price for {ticker.upper()}: the daily "
                        f"band cannot be evaluated. Set a previous close, or "
                        f"mark the security newly listed if it genuinely has "
                        f"no reference."
                    )

        # 7. Board validation. ``pct_of_shares`` must be forwarded: without it
        #    the two-path test re-runs at 0 % and rejects the very block trade
        #    step 5 just routed.
        board_valid, board_reason = self.board_lots.validate_order_for_board(
            board, quantity, value_fmu, pct_of_shares
        )
        if not board_valid:
            errors.append(board_reason)

        is_valid = len(errors) == 0

        return ValidationResult(
            is_valid=is_valid,
            adjusted_price=adjusted_price,
            board=board,
            session=session,
            errors=errors,
            warnings=warnings,
        )

    # ==================== Board routing ====================

    def route_order(
        self,
        ticker: str,
        quantity: int,
        value_fmu: float,
        pct_of_shares: float = 0.0,
    ) -> BoardType:
        """
        Determine which board an order should be routed to.

        Args:
            ticker: Stock ticker
            quantity: Number of shares
            value_fmu: Total value in FMU
            pct_of_shares: Percentage of outstanding shares

        Returns:
            Target board
        """
        return self.board_lots.get_board_for_order(
            ticker=ticker,
            quantity=quantity,
            value_fmu=value_fmu,
            pct_of_shares=pct_of_shares,
        )

    # ==================== Tick sizes ====================

    # ==================== Price limits ====================

    def set_previous_close(self, ticker: str, price: float) -> None:
        """Set previous close for price limit and reference price calculation."""
        self.price_limits.set_previous_close(ticker, price)
        self.reference_price_engine.set_previous_reference(ticker, price)

    # ==================== Halts ====================

    def trigger_security_halt(self, ticker: str, reason: str = "") -> None:
        """Trigger a halt for a specific security."""
        self.price_limits.trigger_security_halt(ticker, reason)

    def trigger_market_halt(self, duration_minutes: int = 30) -> None:
        """Trigger a market-wide halt."""
        self.price_limits.trigger_market_halt(self.current_datetime, duration_minutes)

    def is_trading_halted(self, ticker: Optional[str] = None) -> bool:
        """
        Check if trading is halted.

        Args:
            ticker: If provided, check security-specific halt too

        Returns:
            True if trading is halted
        """
        if self.price_limits.is_market_halted(self.current_datetime):
            return True

        if ticker and self.price_limits.is_security_halted(ticker):
            return True

        return False

    # ==================== Session management ====================

    # ==================== Order expiry ====================

    def calculate_order_expiry(
        self,
        validity: OrderValidity,
        gtd_date: Optional[datetime] = None,
    ) -> datetime:
        """
        Calculate when an order will expire.

        Args:
            validity: Order validity type
            gtd_date: Target date for GTD orders

        Returns:
            Expiry datetime
        """
        return self.trading_sessions.calculate_expiry(
            validity=validity,
            submit_time=self.current_datetime,
            gtd_date=gtd_date,
        )

    # ==================== RECOVERY board ====================

    # ==================== Description ====================

    def describe(self) -> str:
        """Get human-readable description of current rules."""
        lines = [
            f"FME Regulatory Engine",
            "=" * 50,
            f"Timeline: {self.timeline.description}",
            "",
            self.trading_sessions.describe(),
            "",
            self.tick_sizes.describe(),
            "",
            self.price_limits.describe(),
            "",
            f"Board Lot Rules:",
            f"  Min Normal Board: {self.timeline.min_board_lot} shares",
            f"  Odd Lots Board: {'Yes' if self.timeline.has_odd_lots_board else 'No'}",
            f"  Block Trade Board: {'Yes' if self.timeline.has_block_trade_board else 'No'}",
            f"  Formal Market Makers: {'Yes' if self.timeline.has_formal_market_makers else 'No'}",
        ]
        return "\n".join(lines)
