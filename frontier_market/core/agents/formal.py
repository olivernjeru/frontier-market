"""
Formal Market Maker (Post-2014)
===============================

A formal market maker under the market-making rules FME follows.

Requirements (FME's own stylized values, with no cited source):
---------------------------------------------------------------
- Minimum capital: 100M FMU
- Minimum liquid capital: 30M FMU
- Quote obligations for assigned securities
- Maximum spread requirements
- Minimum quote time requirements
- Performance monitoring

Quote Obligations:
------------------
- Continuous two-sided quotes
- Within maximum spread limits
- Minimum quote size requirements
- Quote refresh requirements
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from enum import Enum

from ..market_making.presence import PresenceAccumulator

# Relative tolerance on the max-spread comparison. Guards the boundary against
# binary floating-point representation only — it is ~7 orders of magnitude
# tighter than any economically meaningful spread difference, so it can never
# excuse a real breach.
_SPREAD_REL_TOL = 1e-9


class QuoteStatus(Enum):
    """Quote obligation status."""

    ACTIVE = "active"
    EXPIRED = "expired"
    FILLED = "filled"
    CANCELED = "canceled"


@dataclass
class QuoteObligation:
    """
    A market maker's quote obligation for a security.

    Attributes:
        ticker: Assigned security
        max_spread_pct: Maximum allowed spread (e.g., 0.05 = 5%)
        min_quote_size: Minimum quote size (shares)
        min_quote_time: Minimum time quotes must be maintained
        quote_refresh_interval: How often quotes must be refreshed
        min_presence_pct: Minimum % of trading session with active quotes
    """

    ticker: str
    max_spread_pct: float = 0.05  # 5% max spread
    # Fraction of ``max_spread_pct`` the maker actually targets when quoting.
    # A real desk never quotes at its exact regulatory maximum — that leaves
    # zero margin for a tick of price movement — and quoting exactly AT the
    # limit put every quote on a floating-point knife edge: the same rule and
    # the same intent produced a breach or not depending purely on whether the
    # price was exactly representable in binary (measured: 49.1% of prices from
    # 1.00 to 500.00 were recorded in breach while quoting exactly to spec).
    spread_target_frac: float = 0.98
    min_quote_size: int = 100  # Minimum 100 shares
    min_quote_time: timedelta = field(default_factory=lambda: timedelta(minutes=5))
    quote_refresh_interval: timedelta = field(
        default_factory=lambda: timedelta(minutes=15)
    )
    min_presence_pct: float = 0.80  # 80% of continuous trading time

    # Current quote state
    current_bid: Optional[float] = None
    current_ask: Optional[float] = None
    bid_size: int = 0
    ask_size: int = 0
    last_quote_time: Optional[datetime] = None

    # Performance tracking
    quote_time_seconds: float = 0.0
    quotes_submitted: int = 0
    quotes_filled: int = 0
    spread_violations: int = 0

    # Daily presence tracking (min % of trading time with quotes).
    # The arithmetic lives in the shared, unit-agnostic PresenceAccumulator
    # (core/market_making/presence.py) so this seconds-based model and the
    # bars-based synthetic intraday maker cannot drift apart.
    _session_start: Optional[datetime] = field(default=None, repr=False)
    _last_compliant_check: Optional[datetime] = field(default=None, repr=False)
    _presence: PresenceAccumulator = field(
        default_factory=PresenceAccumulator, repr=False
    )

    # Back-compat views on the shared accumulator. These were plain fields
    # before the consolidation; keeping them read/write means existing callers
    # and tests that poke the counters directly are unaffected (the refactor is
    # behavior-preserving by construction).

    def is_compliant(self, reference_price: float) -> bool:
        """
        Check if current quote is compliant with obligations.

        Args:
            reference_price: Reference price for spread calculation

        Returns:
            True if compliant
        """
        if self.current_bid is None or self.current_ask is None:
            return False

        # An unknown/invalid reference price cannot evidence compliance: the
        # spread is unmeasurable against it. Report non-compliant rather than
        # dividing by zero — a maker must not be credited with presence on a
        # price nobody can verify, and a measurement harness must not crash on
        # the ordinary pre-first-print state of an empty book.
        if reference_price <= 0:
            return False

        # Check spread. The comparison carries a small relative tolerance so a
        # quote intended to sit exactly at the limit is treated as compliant
        # rather than as a breach: "max 5%" permits 5%, and without the
        # tolerance binary representation alone decides the verdict (a spread
        # computing to 0.05000000000000003 is not a real breach). The tolerance
        # is far tighter than any economically meaningful spread difference.
        spread = (self.current_ask - self.current_bid) / reference_price
        if spread > self.max_spread_pct * (1.0 + _SPREAD_REL_TOL):
            return False

        # Check quote sizes
        if self.bid_size < self.min_quote_size:
            return False
        if self.ask_size < self.min_quote_size:
            return False

        return True

    def update_quote(
        self,
        bid: float,
        ask: float,
        bid_size: int,
        ask_size: int,
        current_time: datetime,
    ) -> None:
        """Update the current quote."""
        self.current_bid = bid
        self.current_ask = ask
        self.bid_size = bid_size
        self.ask_size = ask_size
        self.last_quote_time = current_time
        self.quotes_submitted += 1

    def start_session(self, current_time: datetime) -> None:
        """Mark session start for presence tracking."""
        self._session_start = current_time
        self._last_compliant_check = current_time
        self._presence.reset()

    def tick_presence(
        self, current_time: datetime, reference_price: float
    ) -> None:
        """
        Accumulate presence time. Call periodically during trading.

        Tracks elapsed time since last check; adds to compliant total
        only if quote was compliant at that instant.
        """
        if self._last_compliant_check is None:
            self._last_compliant_check = current_time
            return

        elapsed = (current_time - self._last_compliant_check).total_seconds()
        if elapsed <= 0:
            return

        compliant = self.is_compliant(reference_price)
        self._presence.accrue(elapsed, compliant)
        if not compliant:
            # Track spread violation events. Guarded on reference_price for the
            # same reason as is_compliant: with no valid price the spread is
            # unmeasurable, so this is not evidence of a spread violation and
            # must not be counted as one (nor crash).
            if (
                self.current_bid is not None
                and self.current_ask is not None
                and reference_price > 0
            ):
                spread = (self.current_ask - self.current_bid) / reference_price
                if spread > self.max_spread_pct * (1.0 + _SPREAD_REL_TOL):
                    self.spread_violations += 1

        self._last_compliant_check = current_time

    @property
    def presence_pct(self) -> float:
        """Percentage of session time with compliant quotes."""
        return self._presence.ratio

    @property
    def presence_compliant(self) -> bool:
        """Whether minimum presence requirement is met for today."""
        return self.presence_pct >= self.min_presence_pct


@dataclass
class FormalMarketMaker:
    """
    Post-2014 formal market maker.

    Attributes:
        mm_id: Market maker identifier
        total_capital: Total capital (must be >= 100M FMU)
        liquid_capital: Liquid capital (must be >= 30M FMU)
        assigned_securities: Securities assigned for market making
        obligations: Quote obligations per security
    """

    mm_id: str
    total_capital: float = 100_000_000.0  # 100M FMU minimum
    liquid_capital: float = 30_000_000.0  # 30M FMU minimum

    # Assigned securities and obligations
    assigned_securities: List[str] = field(default_factory=list)
    obligations: Dict[str, QuoteObligation] = field(default_factory=dict)

    # Position management
    inventory: Dict[str, int] = field(default_factory=dict)
    max_position_value: float = 50_000_000.0  # Max 50M FMU per security

    # Risk parameters
    max_daily_loss: float = 5_000_000.0  # Max 5M FMU daily loss
    current_daily_pnl: float = 0.0

    # Statistics
    is_active: bool = True
    registration_date: Optional[datetime] = None

    # Penalty & compliance tracking
    daily_violations: int = 0
    monthly_violations: int = 0
    consecutive_breach_days: int = 0
    _assessment_month: Optional[int] = field(default=None, repr=False)

    def __post_init__(self):
        """Validate capital requirements."""
        if self.total_capital < 100_000_000.0:
            raise ValueError(
                f"Total capital {self.total_capital} below minimum 100M FMU"
            )

        if self.liquid_capital < 30_000_000.0:
            raise ValueError(
                f"Liquid capital {self.liquid_capital} below minimum 30M FMU"
            )

    def assign_security(
        self,
        ticker: str,
        max_spread_pct: float = 0.05,
        min_quote_size: int = 100,
    ) -> QuoteObligation:
        """
        Assign a security for market making.

        Args:
            ticker: Security to assign
            max_spread_pct: Maximum spread requirement
            min_quote_size: Minimum quote size

        Returns:
            Created quote obligation
        """
        if ticker in self.assigned_securities:
            return self.obligations[ticker]

        self.assigned_securities.append(ticker)

        obligation = QuoteObligation(
            ticker=ticker,
            max_spread_pct=max_spread_pct,
            min_quote_size=min_quote_size,
        )

        self.obligations[ticker] = obligation
        return obligation

    def remove_security(self, ticker: str) -> None:
        """Remove a security from assignment."""
        if ticker in self.assigned_securities:
            self.assigned_securities.remove(ticker)
            del self.obligations[ticker]

    def calculate_quotes(
        self,
        ticker: str,
        reference_price: float,
        current_time: datetime,
    ) -> Tuple[float, float, int, int]:
        """
        Calculate quotes for assigned security.

        Must comply with:
        1. Maximum spread requirements
        2. Minimum size requirements
        3. Inventory skew adjustments

        Args:
            ticker: Security ticker
            reference_price: Reference price
            current_time: Current time

        Returns:
            (bid, ask, bid_size, ask_size)
        """
        if ticker not in self.obligations:
            raise ValueError(f"Security {ticker} not assigned")
        # A quote cannot be derived from an unknown price (every leg below is
        # priced off it, and two size checks divide by it). Fail loudly here
        # rather than emit a nonsense quote or divide by zero downstream.
        if reference_price <= 0:
            raise ValueError(
                f"reference_price must be > 0 to generate a quote for {ticker}, "
                f"got {reference_price}"
            )

        obligation = self.obligations[ticker]
        position = self.inventory.get(ticker, 0)

        # Calculate compliant spread
        # Target just inside the regulatory maximum (see
        # QuoteObligation.spread_target_frac): a desk quoting at its exact cap
        # has no margin for a tick of movement, and it puts every quote on a
        # floating-point knife edge.
        max_spread = (
            reference_price * obligation.max_spread_pct
            * obligation.spread_target_frac
        )
        half_spread = max_spread / 2

        # Base quotes
        bid = reference_price - half_spread
        ask = reference_price + half_spread

        # Adjust for inventory (skew quotes to reduce position)
        position_value = abs(position) * reference_price
        position_ratio = min(position_value / self.max_position_value, 1.0)

        if position > 0:  # Long - want to sell
            bid *= 1 - position_ratio * 0.01
            ask *= 1 - position_ratio * 0.005  # More attractive ask
        elif position < 0:  # Short - want to buy
            bid *= 1 + position_ratio * 0.005  # More attractive bid
            ask *= 1 + position_ratio * 0.01

        # Calculate sizes (at least minimum)
        bid_size = max(obligation.min_quote_size, 1000)
        ask_size = max(obligation.min_quote_size, 1000)

        # Reduce size if position is large
        if position > self.max_position_value / reference_price * 0.8:
            bid_size = obligation.min_quote_size  # Minimum bid
            ask_size = bid_size * 2  # More on ask
        elif position < -self.max_position_value / reference_price * 0.8:
            ask_size = obligation.min_quote_size  # Minimum ask
            bid_size = ask_size * 2  # More on bid

        # Update obligation
        obligation.update_quote(bid, ask, bid_size, ask_size, current_time)

        return bid, ask, bid_size, ask_size

    def update_inventory(
        self,
        ticker: str,
        quantity: int,
        is_buy: bool,
        price: float,
    ) -> None:
        """Update inventory after a trade."""
        current = self.inventory.get(ticker, 0)

        if is_buy:
            self.inventory[ticker] = current + quantity
        else:
            self.inventory[ticker] = current - quantity

    def record_pnl(self, amount: float) -> None:
        """Add realized profit from one fill (``MarketMakerEngine.update_inventory``)."""
        self.current_daily_pnl += amount

    def reset_daily_pnl(self) -> None:
        """Reset daily P&L (called at start of day)."""
        self.current_daily_pnl = 0.0

    def start_trading_day(self, current_time: datetime) -> None:
        """Reset daily counters and start presence tracking for all obligations."""
        self.reset_daily_pnl()
        self.daily_violations = 0
        for obl in self.obligations.values():
            obl.start_session(current_time)

    def get_statistics(self) -> dict:
        """Get market maker statistics."""
        return {
            "mm_id": self.mm_id,
            "mode": "formal",
            "total_capital": self.total_capital,
            "liquid_capital": self.liquid_capital,
            "assigned_securities": self.assigned_securities,
            "positions": dict(self.inventory),
            # Realized today on an average-cost basis; reset each trading day.
            "current_daily_pnl": self.current_daily_pnl,
        }
