"""
Daily price limits by era
=========================

Enforces the daily price limits of R2025 Rule 5.10, the trading rules FME
follows (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 2.1).

Price Limits:
-------------------------
- Normal Board: ±10% from previous session VWAP
- Recovery board: ±5%
- Block Trade Board: ±30% from 1-month average
- Newly Listed: NO limits on day-1

Security halts and exemptions:
------------------------------
- A security halt stops trading in the security for the rest of the session
  (Rule 6.10.4); the order book purges its pending orders (Rule 6.10.5,
  ``Simulator.halt_security``); the next session trades without the daily
  limit (Rule 6.10.6).
- Rule 5.10.5 lifts the daily limit for a session in which the issuer
  announces results or material information (i) or the security trades ex
  entitlement for the first time (ii): the caller that knows those events
  declares them (``exempt_from_limits``). A security that has not traded for
  over three calendar months (iii) is exempt from the trade dates the rules
  record (``record_trade``).

Reference Price Logic:
---------------------------------
1. Previous session's VWAP
2. If single trade or <100 shares, carry forward
3. For IPOs/newly listed, no reference

Recovery board:
  A security placed on the recovery board stays there for the run.

Usage:
------
>>> from frontier_market.core.regulatory import PriceLimitRules, get_timeline
>>> rules = PriceLimitRules(get_timeline("2024-06-19"))
>>> rules.set_previous_close("MZIM", 100.0)
>>> ok, clamped, reason = rules.check_price("MZIM", 115.0)
>>> ok, round(clamped, 2), reason
(False, 110.0, 'above_upper_limit_110.00')
>>> [round(limit, 2) for limit in rules.get_limits("MZIM")]
[90.0, 110.0]
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Dict
from datetime import date, datetime, timedelta
import calendar as _calendar

from .timeline import Timeline
from .board_lots import BoardType


#: Reasons a session trades without the daily limit.
LIMIT_EXEMPT_AFTER_HALT = "after_security_halt_rule_6_10_6"
LIMIT_EXEMPT_ANNOUNCEMENT = "results_or_material_information_rule_5_10_5_i"
LIMIT_EXEMPT_EX_ENTITLEMENT = "first_session_ex_entitlement_rule_5_10_5_ii"
LIMIT_EXEMPT_UNTRADED = "untraded_over_three_months_rule_5_10_5_iii"


def _add_months(d: date, months: int) -> date:
    """``d`` plus whole calendar months, the day clamped to the month's length."""
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, _calendar.monthrange(y, m)[1]))


@dataclass
class PriceLimitRules:
    """
    Price limit enforcement for FME trading.

    Attributes:
        timeline: Current regulatory timeline
        previous_closes: Dict of ticker -> previous close price
        halt_until: If set, market is halted until this time
        security_halts: Tickers halted for the rest of this session
        limit_exempt: Tickers that trade this session without the daily
            limit, with the rule that exempts them
        last_traded_on: Ticker -> the last date it traded
        session_date: The current session's date, once a session is started
            with one
        traded_last_session: Tickers that traded in the previous session;
            ``None`` until a previous session is known (Rule 5.10.7)
    """

    timeline: Timeline = field(default_factory=lambda: Timeline.POST_JULY_2025)
    previous_closes: Dict[str, float] = field(default_factory=dict)
    halt_until: Optional[datetime] = None
    security_halts: set = field(default_factory=set)
    limit_exempt: Dict[str, str] = field(default_factory=dict)
    last_traded_on: Dict[str, date] = field(default_factory=dict)
    session_date: Optional[date] = None
    traded_last_session: Optional[set] = None

    # Newly listed securities — no price limits on day-1
    newly_listed_tickers: set = field(default_factory=set)

    # Block trade 1-month VWAP reference prices
    block_trade_reference_prices: Dict[str, float] = field(default_factory=dict)

    def is_newly_listed(self, ticker: str) -> bool:
        """Check if a ticker is in its newly-listed day-1."""
        return ticker.upper() in self.newly_listed_tickers

    def add_newly_listed(self, ticker: str) -> None:
        """Mark a security as newly listed (no price limits)."""
        self.newly_listed_tickers.add(ticker.upper())

    def end_newly_listed(self, ticker: str) -> None:
        """Remove newly-listed status after day-1."""
        self.newly_listed_tickers.discard(ticker.upper())

    def get_limit_percentage(self, board: BoardType) -> float:
        """
        Get the price limit percentage for a board type.

        ±10% of previous day's average price on Normal Board
        ±5% on recovery board
        Block Trade: ±30% from 1-month average

        Args:
            board: Board type

        Returns:
            Limit as decimal (e.g., 0.10 for ±10%)
        """
        if board == BoardType.RECOVERY:
            return self.timeline.recovery_board_limit_pct  # 5%
        elif board == BoardType.BLOCK_TRADE:
            return 0.30  # 30% from 1-month average
        else:
            return self.timeline.normal_board_limit_pct  # 10%

    def _has_reference(
        self,
        ticker: str,
        board: BoardType = BoardType.NORMAL,
    ) -> bool:
        """Whether a usable reference price exists for ``ticker`` on ``board``.

        Mirrors ``get_limits``'s own lookup exactly -- block trades prefer the
        1-month VWAP and fall back to the previous close -- so the two can
        never disagree about whether a band exists.
        """
        t = ticker.upper()
        if board == BoardType.BLOCK_TRADE:
            ref = self.block_trade_reference_prices.get(
                t, self.previous_closes.get(t, 0.0)
            )
        else:
            ref = self.previous_closes.get(t, 0.0)
        return ref is not None and ref > 0

    def get_limits(
        self,
        ticker: str,
        board: BoardType = BoardType.NORMAL,
    ) -> tuple[float, float]:
        """
        Get the lower and upper price limits for a ticker.

        Block Trade uses 1-month VWAP as reference.
        Other boards use previous session close.

        Args:
            ticker: Stock ticker
            board: Board type

        Returns:
            (lower_limit, upper_limit)
        """
        t = ticker.upper()

        # Block trades: reference is 1-month VWAP, not previous close
        if board == BoardType.BLOCK_TRADE:
            ref = self.block_trade_reference_prices.get(
                t, self.previous_closes.get(t, 0.0)
            )
        else:
            ref = self.previous_closes.get(t, 0.0)

        if ref is None or ref <= 0:
            return 0.0, float("inf")

        limit_pct = self.get_limit_percentage(board)
        lower = ref * (1 - limit_pct)
        upper = ref * (1 + limit_pct)

        return lower, upper

    def check_price(
        self,
        ticker: str,
        price: float,
        board: BoardType = BoardType.NORMAL,
    ) -> tuple[bool, float, str]:
        """
        Check if a price is within limits.

        Args:
            ticker: Stock ticker
            price: Proposed price
            board: Board type

        Returns:
            (is_valid, clamped_price, reason)
        """
        ticker = ticker.upper()

        # Newly listed — no price limits on day-1
        if self.is_newly_listed(ticker):
            return True, price, "newly_listed_exempt_rule_7_7"

        # A halted security does not trade for the rest of the session.
        if ticker in self.security_halts:
            return False, price, "security_halted_rule_6_10_4"

        # This session trades without the daily limit (Rules 5.10.5, 6.10.6).
        exempt = self.limit_exempt.get(ticker)
        if exempt is not None:
            return True, price, exempt

        # No reference price means reject, not "any price is fine".
        #
        # ``get_limits`` returns ``(0.0, inf)`` when there is no previous
        # close, which is an honest answer to "what is the band" and a
        # dangerous one to "may this price trade": a price of 1,000,000 on an
        # unknown ticker would pass. That would be a fail-open default in the
        # component whose whole job is refusing prices.
        #
        # A security legitimately without a reference is what the
        # newly-listed exemption above is for, and it is checked first -- so
        # reaching here with no reference means the ticker is unknown to the
        # limit rules, not that it is exempt. Refuse it and say so.
        #
        # Not merged with ``ReferencePriceEngine.newly_listed``, which is a
        # third vocabulary for the same idea: blind merging of near-duplicate
        # status vocabularies can disable the rules that read one of them (see
        # the ``tier_map`` row of the reachability table in
        # ``simulation/README.md``, where ``BidAskSpreadModel`` keeps its own
        # ``LiquidityTier`` vocabulary and hardcoded map alongside the loop's).
        if not self._has_reference(ticker, board):
            return False, price, "no_reference_price"

        lower, upper = self.get_limits(ticker, board)

        if price < lower:
            return False, lower, f"below_lower_limit_{lower:.2f}"

        if price > upper:
            return False, upper, f"above_upper_limit_{upper:.2f}"

        return True, price, "within_limits"

    def set_previous_close(self, ticker: str, price: float) -> None:
        """Set the previous close price for a ticker."""
        self.previous_closes[ticker.upper()] = price

    # ==================== Security halt ====================

    def trigger_security_halt(
        self,
        ticker: str,
        reason: str = "material_information",
    ) -> None:
        """
        Halt trading in a ticker for the rest of the session (Rule 6.10.4).

        The order book purges the ticker's pending orders (Rule 6.10.5;
        ``Simulator.halt_security`` does both), and the next session trades
        without the daily limit (Rule 6.10.6, :meth:`start_new_session`).

        Args:
            ticker: Stock ticker to halt
            reason: Reason for halt (logged)
        """
        self.security_halts.add(ticker.upper())

    def start_new_session(self, on: Optional[date] = None) -> None:
        """Begin a session. The last session's halts lift, and those securities
        trade this session without the daily limit (Rule 6.10.6); the last
        session's other exemptions end; with ``on`` given, a security whose
        last recorded trade is more than three calendar months before it is
        exempt (Rule 5.10.5(iii)). The securities that traded in the session
        just ended are kept for Rule 5.10.7 (:meth:`market_orders_refused`)."""
        self.limit_exempt = {t: LIMIT_EXEMPT_AFTER_HALT for t in self.security_halts}
        self.security_halts.clear()
        if on is not None:
            if self.session_date is not None and on > self.session_date:
                self.traded_last_session = {
                    t for t, last in self.last_traded_on.items()
                    if last == self.session_date
                }
            self.session_date = on
            for t, last in self.last_traded_on.items():
                if t not in self.limit_exempt and _add_months(last, 3) < on:
                    self.limit_exempt[t] = LIMIT_EXEMPT_UNTRADED

    def exempt_from_limits(self, ticker: str, reason: str) -> None:
        """Lift the daily limit on ``ticker`` for this session, under ``reason``
        (Rule 5.10.5: :data:`LIMIT_EXEMPT_ANNOUNCEMENT`,
        :data:`LIMIT_EXEMPT_EX_ENTITLEMENT`)."""
        self.limit_exempt[ticker.upper()] = reason

    def record_trade(self, ticker: str, on: date) -> None:
        """Record that ``ticker`` traded on ``on`` (for Rule 5.10.5(iii))."""
        self.last_traded_on[ticker.upper()] = on

    def market_orders_refused(self, ticker: str) -> bool:
        """Whether no market order may be entered for ``ticker`` this session:
        no trade was concluded in it in the previous session (Rules 5.10.3 and
        5.10.7). Not on a security's first session, nor before a previous
        session is known."""
        if self.traded_last_session is None:
            return False
        t = ticker.upper()
        return t not in self.traded_last_session and t not in self.newly_listed_tickers

    def is_security_halted(self, ticker: str) -> bool:
        """Check if a ticker is under security halt."""
        return ticker.upper() in self.security_halts

    # ==================== MARKET HALT ====================

    def trigger_market_halt(
        self,
        current_datetime: datetime,
        duration_minutes: int = 30,
    ) -> None:
        """
        Trigger a market-wide trading halt.

        Args:
            current_datetime: Current time
            duration_minutes: Halt duration (default 30 minutes, the most
                R2025 Rule 9.4.1(ii) allows)
        """
        self.halt_until = current_datetime + timedelta(minutes=duration_minutes)

    def is_market_halted(self, current_datetime: datetime) -> bool:
        """Check if market is currently halted."""
        if self.halt_until is None:
            return False
        return current_datetime < self.halt_until

    def clear_market_halt(self) -> None:
        """Clear market halt."""
        self.halt_until = None

    # ==================== Block trade pricing ====================

    def set_block_trade_reference(self, ticker: str, one_month_vwap: float) -> None:
        """
        Set the 1-month VWAP reference for block trade pricing.

        Args:
            ticker: Stock ticker
            one_month_vwap: 1-month volume-weighted average price
        """
        self.block_trade_reference_prices[ticker.upper()] = one_month_vwap

    # ==================== Description ====================

    def describe(self) -> str:
        """Get human-readable description of price limit rules."""
        lines = [
            "FME Price Limits:",
            "-" * 30,
            f"Normal Board: ±{self.get_limit_percentage(BoardType.NORMAL)*100:.0f}%",
            f"Recovery board: ±{self.get_limit_percentage(BoardType.RECOVERY)*100:.0f}%",
            f"Block Trade: ±{self.get_limit_percentage(BoardType.BLOCK_TRADE)*100:.0f}%",
            f"Market Halt Trigger: Index 20 drops > 5%",
            f"Halt Duration: 30 minutes",
        ]
        return "\n".join(lines)
