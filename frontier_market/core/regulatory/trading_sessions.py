"""
FME Trading Session Rules
=========================

Implements the trading sessions of R2025 Rule 6.1, the trading rules FME
follows (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 2.2).

Trading Sessions (the current hours, 09:00 - 15:00):
-----------------------------------------------------
1. Pre-Trading   (08:45 – 08:59:59)  — GTC/GTD cancellation only, no new orders
   (the cancellation restriction is not enforced: the order book's
   ``cancel_order`` checks no session)
2. Opening Auction (09:00 – 09:30:59) — Limit orders only, max-volume match
3. Regular Trading (09:31 – 14:59:59) — Continuous price/time priority matching
4. Close/Correction (15:00 – 15:14:59) — Post-trade corrections, VWAP closing calc
5. After Hours     (≥ 15:15)           — No trading activity

Note: The FME does not have a Pre-Close Auction session.  The market transitions
directly from Regular Trading to a 15-minute close/correction window.

Session hours by date (:data:`SESSION_HOURS_SCHEDULE`): 10:00 - 12:00 on the
floor, from 1954 to 10 September 2006; 10:00 - 13:00 from 11 September 2006,
when automated trading began; 09:00 - 15:00 from 1 February 2008. The phases
sit at fixed offsets from each day's open and close (pre-trading from 15
minutes before the open, the regular session from 31 minutes after it, the
correction window for 15 minutes after the close), so the current hours give
the times above. Before 1954 the dealer session runs 09:00 - 15:00 (stylized).

Order Validity:
---------------
- Day Order (DO): Expires at the close of the session it was entered in
- Good Till Canceled (GTC): Expires on the last trading day not later than
  30 calendar days after its input date (Rule 5.2)
- Good Till Date (GTD): until the specified date
- IOC / FOK: Immediate execution or cancel

Usage:
------
>>> from datetime import datetime
>>> from frontier_market.core.regulatory import TradingSessionRules
>>> rules = TradingSessionRules.for_date("2024-06-19")
>>> session = rules.get_current_session(datetime(2024, 6, 19, 10, 30))
>>> session
<TradingSession.REGULAR: 'REGULAR'>
>>> rules.is_continuous_trading(session)
True
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from datetime import date as _date, datetime, time, timedelta
from typing import Dict, List, Optional, Tuple

from .calendar import MarketCalendar
from .era_profile import (
    CONTINUOUS_TRADING_FROM,
    MatchingMode,
    dated_value,
    get_era_profile,
)

# Shared trading-day calendar (caches holidays per year). Order horizons are
# counted in trading days and rolled onto trading days: a horizon expressed in
# calendar days lands on a weekend or public holiday for a large fraction of
# submission dates, and an order whose expiry falls on a non-trading day would
# die at the previous close instead of when its contract says.
_CALENDAR = MarketCalendar()


def _as_date(on) -> _date:
    """A ``date`` from a date, datetime or ISO string."""
    if isinstance(on, datetime):
        return on.date()
    if isinstance(on, str):
        return _date.fromisoformat(on[:10])
    return on

#: GTC horizon: a GTC order expires on a date not later than this many calendar
#: days from its input date (Rule 5.2).
GTC_MAX_CALENDAR_DAYS = 30

#: Session open and close, by the date they took effect (sources document,
#: section 2.2). Before 1954: the dealer session (stylized). From 1954 to 10
#: September 2006: the floor's two hours, which the sources give for the
#: open-outcry floor and FME applies back to 1954 (simplified). From 11 September
#: 2006: automated trading, three hours. From 1 February 2008: six hours.
SESSION_HOURS_SCHEDULE: Tuple[Tuple[Optional[_date], Tuple[time, time]], ...] = (
    (None, (time(9, 0), time(15, 0))),
    (_date(1954, 1, 1), (time(10, 0), time(12, 0))),
    (CONTINUOUS_TRADING_FROM, (time(10, 0), time(13, 0))),
    (_date(2008, 2, 1), (time(9, 0), time(15, 0))),
)

#: Phase offsets from the open and close, in minutes (Rule 6.1 at the current
#: hours: pre-trading 08:45, opening auction 09:00, regular trading 09:31, close
#: 15:00, after hours 15:15).
_PRE_TRADING_LEAD_MIN = 15
_REGULAR_OFFSET_MIN = 31
_CORRECTION_WINDOW_MIN = 15


def session_hours_on(on: _date) -> Tuple[time, time]:
    """The session's (open, close) on ``on`` (:data:`SESSION_HOURS_SCHEDULE`)."""
    return dated_value(SESSION_HOURS_SCHEDULE, on)


def _shift(t: time, minutes: int) -> time:
    return (datetime.combine(_date(2000, 1, 3), t) + timedelta(minutes=minutes)).time()


def session_times_on(on: _date) -> Dict[str, time]:
    """The five phase boundaries of the session on ``on``, keyed by the
    :class:`TradingSessionRules` field names."""
    open_, close = session_hours_on(on)
    return {
        "PRE_TRADING_START": _shift(open_, -_PRE_TRADING_LEAD_MIN),
        "OPENING_AUCTION_START": open_,
        "REGULAR_START": _shift(open_, _REGULAR_OFFSET_MIN),
        "CLOSE_START": close,
        "AFTER_HOURS_START": _shift(close, _CORRECTION_WINDOW_MIN),
    }


class TradingSession(Enum):
    """
    FME Trading Session Types.

    In the continuous market (from 11 September 2006) the FME operates five
    intraday phases. There is NO pre-close auction; the market moves directly from
    continuous trading to a close/correction window where VWAP-based closing prices
    are computed. In the pre-electronic eras the continuous ``REGULAR`` phase does
    not exist: call-over eras (1954 to 10 September 2006) hold two auction calls
    (``OPENING_AUCTION`` = morning call, and a closing call) with a non-continuous
    ``CALL_TRADING`` window between them; the OTC dealer era (pre-1954) is open
    for dealer trading (``CALL_TRADING``) across the whole session.  Which regime
    applies is determined by the active era's ``MatchingMode`` (see
    :class:`TradingSessionRules`). The times below are the current hours'.
    """

    BEFORE_HOURS = "BEFORE_HOURS"        # < 08:45
    PRE_TRADING = "PRE_TRADING"          # 08:45 – 08:59:59
    OPENING_AUCTION = "OPENING_AUCTION"  # 09:00 – 09:30:59
    REGULAR = "REGULAR"                  # 09:31 – 14:59:59 (CONTINUOUS_LOB eras only)
    CLOSE = "CLOSE"                      # 15:00 – 15:14:59 (correction window)
    AFTER_HOURS = "AFTER_HOURS"          # ≥ 15:15
    MARKET_HALT = "MARKET_HALT" # Emergency halt
    CALL_TRADING = "CALL_TRADING"        # Open under a non-continuous regime
                                          # (call-over / OTC dealer eras)

    @property
    def allows_order_entry(self) -> bool:
        """Whether new orders can be entered."""
        return self in (
            TradingSession.OPENING_AUCTION,
            TradingSession.REGULAR,
            TradingSession.CALL_TRADING,
        )

    @property
    def allows_continuous_execution(self) -> bool:
        """Whether continuous order matching occurs in this phase.

        It is ``self == REGULAR``, and ``REGULAR`` exists only in
        ``CONTINUOUS_LOB`` eras (from 11 September 2006): across all three
        matching modes it is ``False`` in every phase of the call-over and OTC
        eras, including the OTC
        dealer window and the call-over morning call, which are precisely when
        those markets trade. Gating anything era-general on it disables that
        thing for every date before 11 September 2006, with no test failing
        and no error.

        **If you want "can a trade happen in this phase", you want
        ``TradingSessionRules.effective_matching_mode(session) != "NONE"``,**
        which is era-aware. Use this property only when you specifically mean
        continuous matching, as opposed to an auction cross or a dealer
        negotiation.

        Opening auction collects orders but defers matching to a single price
        calculation at 09:30:59, so it is excluded here by design.
        """
        return self == TradingSession.REGULAR

    @property
    def allows_market_orders(self) -> bool:
        """Whether market orders are allowed.

        Market orders prohibited during Opening Auction
        and all non-trading sessions.
        """
        return self == TradingSession.REGULAR

    @property
    def matching_mode(self) -> str:
        """Matching algorithm to use."""
        if self == TradingSession.OPENING_AUCTION:
            return "AUCTION"
        elif self == TradingSession.REGULAR:
            return "CONTINUOUS"
        return "NONE"

    @property
    def price_visible(self) -> bool:
        """Whether order book prices are visible to participants."""
        return self not in (
            TradingSession.PRE_TRADING,
            TradingSession.BEFORE_HOURS,
        )


class OrderValidity(Enum):
    """Order validity types."""

    DAY = "DAY"  # Expires at the session's close
    GTC = "GTC"  # Good Till Canceled (at most 30 calendar days)
    GTD = "GTD"  # Good Till Date (specified date)
    IOC = "IOC"  # Immediate Or Cancel
    FOK = "FOK"  # Fill Or Kill


@dataclass
class TradingSessionRules:
    """
    Trading session boundaries and timing rules.

    The five intraday phases and their boundaries at the current hours:

        Phase              Start      End        Rule
        ───────────────    ─────      ────       ─────
        Pre-Trading        08:45      09:00      6.1.3
        Opening Auction    09:00      09:31      6.1.3, 7.2
        Regular Trading    09:31      15:00      6.1.3
        Close/Correction   15:00      15:15      6.1.3, 7.6
        After Hours        15:15      —          6.1.3

    :meth:`for_date` and :meth:`set_date` take the boundaries for a date's hours
    (:func:`session_times_on`); an instance built directly keeps the current
    hours unless it is given others.

    Manages:
    - Session boundary determination
    - Order entry / cancellation windows
    - Auction timing
    - Order validity and expiration
    """

    # Session boundaries (the current hours; see :func:`session_times_on`)
    PRE_TRADING_START: time = time(8, 45)
    OPENING_AUCTION_START: time = time(9, 0)
    REGULAR_START: time = time(9, 31)
    CLOSE_START: time = time(15, 0)
    AFTER_HOURS_START: time = time(15, 15)

    # Active era's market microstructure (drives which intraday regime applies).
    # CONTINUOUS_LOB = 5-phase continuous (the default);
    # CALL_OVER = two auction calls, no continuous phase; OTC_DEALER = dealer session.
    matching_mode: MatchingMode = MatchingMode.CONTINUOUS_LOB

    #: Whether the boundaries follow the dated hours (set by :meth:`for_date` and
    #: :meth:`set_date`). When they do, an order's expiry day closes at that
    #: day's own hours.
    follows_dated_hours: bool = field(default=False, repr=False)

    @classmethod
    def for_date(cls, on, **kwargs) -> "TradingSessionRules":
        """Build session rules for a date: the era's matching mode and the date's
        session hours.

        ``on`` may be a ``date``, ``datetime`` or ISO ``str``.  Any boundary-time
        overrides may be passed as ``kwargs`` (rarely needed); they replace the
        dated hours.
        """
        d = _as_date(on)
        times = session_times_on(d)
        times.update(kwargs)
        return cls(
            matching_mode=get_era_profile(d).matching_mode,
            follows_dated_hours=not kwargs,
            **times,
        )

    def set_date(self, on) -> None:
        """Take the session hours of ``on``. The hours change on their own dates
        (:data:`SESSION_HOURS_SCHEDULE`), so a multi-day session calls this at
        each day's start."""
        for name, value in session_times_on(_as_date(on)).items():
            setattr(self, name, value)
        self.follows_dated_hours = True

    def get_current_session(self, dt: datetime) -> TradingSession:
        """
        Determine the current trading session from a datetime, for the active era.

        Boundaries are the instance's five fields (shown at the current hours;
        the dated hours shift them, see :func:`session_times_on`).

        CONTINUOUS_LOB (from 11 September 2006):
        - < 08:45 → BEFORE_HOURS; 08:45 → PRE_TRADING; 09:00 → OPENING_AUCTION;
          09:31 → REGULAR; 15:00 → CLOSE (correction); ≥ 15:15 → AFTER_HOURS.

        CALL_OVER (1954 to 10 September 2006) — two auction calls, no continuous
        phase:
        - open → OPENING_AUCTION (morning call) to 31 minutes after the open;
          then CALL_TRADING (accumulate, no continuous matching) to the close;
          close → OPENING_AUCTION (closing call) for 15 minutes.

        OTC_DEALER (pre-1954) — dealer market across the open session:
        - open → CALL_TRADING until 15 minutes after the close.
        """
        t = dt.time()

        if t < self.PRE_TRADING_START:
            return TradingSession.BEFORE_HOURS
        elif t < self.OPENING_AUCTION_START:
            return TradingSession.PRE_TRADING

        if self.matching_mode == MatchingMode.CONTINUOUS_LOB:
            if t < self.REGULAR_START:
                return TradingSession.OPENING_AUCTION
            elif t < self.CLOSE_START:
                return TradingSession.REGULAR
            elif t < self.AFTER_HOURS_START:
                return TradingSession.CLOSE
            return TradingSession.AFTER_HOURS

        if self.matching_mode == MatchingMode.CALL_OVER:
            if t < self.REGULAR_START:
                return TradingSession.OPENING_AUCTION       # morning call
            elif t < self.CLOSE_START:
                return TradingSession.CALL_TRADING          # no continuous trading
            elif t < self.AFTER_HOURS_START:
                return TradingSession.OPENING_AUCTION       # closing call
            return TradingSession.AFTER_HOURS

        # OTC_DEALER: dealer trading across the whole open session.
        if t < self.AFTER_HOURS_START:
            return TradingSession.CALL_TRADING
        return TradingSession.AFTER_HOURS

    def is_continuous_trading(self, session: TradingSession) -> bool:
        """Whether continuous price/time matching is active (CONTINUOUS_LOB only)."""
        return (
            self.matching_mode == MatchingMode.CONTINUOUS_LOB
            and session == TradingSession.REGULAR
        )

    def effective_matching_mode(self, session: TradingSession) -> str:
        """Era-aware matching algorithm for a session.

        Returns one of ``"CONTINUOUS"``, ``"AUCTION"``, ``"CALL"``, ``"DEALER"``,
        ``"NONE"``.  The phase-level :pyattr:`TradingSession.matching_mode` is
        continuous-centric; this overlays the active era's :class:`MatchingMode`.
        """
        if self.matching_mode == MatchingMode.CONTINUOUS_LOB:
            return session.matching_mode  # AUCTION / CONTINUOUS / NONE
        if self.matching_mode == MatchingMode.CALL_OVER:
            return "CALL" if session == TradingSession.OPENING_AUCTION else "NONE"
        # OTC_DEALER
        return "DEALER" if session == TradingSession.CALL_TRADING else "NONE"

    def call_times(self) -> List[time]:
        """Clearing times for call-over eras (morning + closing call); else empty."""
        if self.matching_mode == MatchingMode.CALL_OVER:
            return [self.REGULAR_START, self.CLOSE_START]
        return []

    def can_submit_order(
        self,
        session: TradingSession,
        is_market_order: bool = False,
        validity: OrderValidity = OrderValidity.DAY,
    ) -> tuple[bool, str]:
        """
        Check if an order can be submitted in the given session.

        Args:
            session: Current trading session
            is_market_order: Whether order is a market order
            validity: Order validity. IOC/FOK require a continuously matching
                session — see below.

        Returns:
            (can_submit, reason)
        """
        if session == TradingSession.MARKET_HALT:
            return False, "Market is halted"

        if not session.allows_order_entry:
            return False, f"Order entry not allowed during {session.value}"

        if is_market_order and not session.allows_market_orders:
            return False, f"Market orders prohibited during {session.value}"

        # "Execute now or not at all" needs a session that executes now, so an
        # IOC or FOK entered into the opening auction is refused.
        #
        # ``is_continuous_trading`` is era-aware, so this also rejects IOC/FOK
        # in the CALL_OVER and OTC_DEALER eras, which have no continuous
        # session at all: an immediate-or-cancel order is anachronistic there.
        # Auction residual is handled separately and defensively by
        # ``MatchingEngine._park_uncrossed``, which cancels rather than rests
        # it for orders that reach the auction queue directly.
        if validity in (OrderValidity.IOC, OrderValidity.FOK):
            if not self.is_continuous_trading(session):
                return (
                    False,
                    f"{validity.value} orders require continuous trading, "
                    f"not {session.value}",
                )

        return True, ""

    # ==================== Order validity ====================

    def is_trading_day(self, d: _date) -> bool:
        """Whether the exchange trades on ``d``: not a weekend or a public holiday.

        The same calendar dates every order's expiry (``_close_on``), so a session
        on a day this rejects would date its DAY orders to the next session.
        """
        return _CALENDAR.is_business_day(d)

    def _close_at(self, d: _date) -> datetime:
        """Session close on the trading day ``d``, at that day's hours when the
        boundaries follow the dated hours."""
        close = session_hours_on(d)[1] if self.follows_dated_hours else self.CLOSE_START
        return datetime.combine(d, close)

    def _close_on(self, d: _date) -> datetime:
        """Session close on ``d``, rolled forward if ``d`` does not trade."""
        if not _CALENDAR.is_business_day(d):
            d = _CALENDAR.next_business_day(d)
        return self._close_at(d)

    def calculate_expiry(
        self,
        validity: OrderValidity,
        submit_time: datetime,
        gtd_date: Optional[datetime] = None,
    ) -> datetime:
        """
        Calculate order expiry time.

        Expiries land on trading days. A GTC order expires on a date not later
        than 30 calendar days from its input date (Rule 5.2): the close of the
        last trading day on or before that date. A GTD target that does not
        trade rolls forward to the next session.

        Args:
            validity: Order validity type
            submit_time: Order submission time
            gtd_date: Target date for GTD orders

        Returns:
            Expiry datetime
        """
        if validity == OrderValidity.DAY:
            # End of the session it was entered in.
            return self._close_on(submit_time.date())

        elif validity == OrderValidity.GTC:
            # "Not later than 30 days from the date on which it was input": the
            # last trading day on or before the 30th calendar day.
            last = submit_time.date() + timedelta(days=GTC_MAX_CALENDAR_DAYS)
            if not _CALENDAR.is_business_day(last):
                last = _CALENDAR.previous_business_day(last)
            return self._close_at(last)

        elif validity == OrderValidity.GTD:
            if gtd_date is None:
                raise ValueError("GTD orders require a target date")
            target = gtd_date.date()
            if target < submit_time.date():
                raise ValueError(
                    f"GTD target {target} is before the submission date "
                    f"{submit_time.date()}"
                )
            # A non-trading target rolls forward to the next session, so the
            # order lives at least as long as the caller asked, rather than
            # expiring on a day the market never opened.
            return self._close_on(target)

        elif validity in (OrderValidity.IOC, OrderValidity.FOK):
            # Immediate: already expired the instant it fails to fill. These
            # must never rest — ``OrderBook.submit_order`` refuses to book them
            # — so this is a backstop, not the mechanism.
            return submit_time

        # Default: end of the entry session
        return self._close_on(submit_time.date())

    def is_order_expired(
        self,
        expiry_time: datetime,
        current_time: datetime,
    ) -> bool:
        """Check if an order has expired."""
        return current_time >= expiry_time

    def age_gtc_orders(
        self,
        orders: list,
        current_date: datetime,
    ) -> list:
        """
        Age orders and return the expired ones.

        Orders are expected to carry ``expiry_time`` (the attribute
        :class:`~frontier_market.core.orderbook.order.Order` actually has).

        Args:
            orders: List of order objects
            current_date: Current time to age against

        Returns:
            List of expired orders

        Scope: this is a helper over a caller-supplied list, not the live
        expiry mechanism. ``OrderBook.expire_orders`` is: it sweeps on every
        clock advance, and it is era-aware; prefer it. This helper reads
        ``Order.expiry_time`` and agrees with that mechanism
        (``current_time >= expiry_time``). Despite its name it ages any order
        that carries an expiry, not only GTC orders.
        """
        expired = []
        for order in orders:
            expiry = getattr(order, "expiry_time", None)
            if expiry is not None and self.is_order_expired(expiry, current_date):
                expired.append(order)
        return expired

    # ==================== Opening auction ====================

    def is_correction_window(self, dt: datetime) -> bool:
        """Check if within the post-close correction window (15 minutes from the close)."""
        session = self.get_current_session(dt)
        return session == TradingSession.CLOSE

    def describe(self) -> str:
        """Get human-readable description of trading sessions."""
        lines = [
            "FME Trading Sessions:",
            "-" * 50,
            f"  Pre-Trading:       {self.PRE_TRADING_START} – {self.OPENING_AUCTION_START}",
            f"  Opening Auction:   {self.OPENING_AUCTION_START} – {self.REGULAR_START}",
            f"  Regular Trading:   {self.REGULAR_START} – {self.CLOSE_START}",
            f"  Close/Correction:  {self.CLOSE_START} – {self.AFTER_HOURS_START}",
            f"  After Hours:       {self.AFTER_HOURS_START} –",
            "",
            "Order Rules:",
            " - Market orders prohibited during Opening Auction",
            "  - Pre-Trading: GTC/GTD cancellation only (not enforced by the order book)",
            "  - GTC orders: expire on the last trading day within 30 calendar days",
            f"  - Day orders expire at {self.CLOSE_START}",
        ]
        return "\n".join(lines)
