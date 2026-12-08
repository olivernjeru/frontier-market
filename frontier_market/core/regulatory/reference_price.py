"""
FME Reference Price & VWAP Calculation
=======================================

Implements FME's reference price under R2025 Rules 7.6.1 to 7.6.6, the trading
rules FME follows (sources document, section 2.4).

Reference Price Rules:
----------------------
- Reference price = Volume Weighted Average Price (VWAP).
- VWAP is the average selling price of the security during
  the Regular Trading session, weighted by the volume of securities traded
  at each price.
- The reference price is rounded to the nearest tick (bidding
  advance).
- If the reference price equals the upper/lower limit, the
  limit is used.
- A session without trades keeps the previous session's reference
  price (Rule 7.6.5).
- The closing price is only updated if 100 or more shares
  are traded during the session (the "100-share threshold", Rule 7.6.6).

Buy-In Board Reference:
-------------------------------------
- Buy-in price must be ≥ 2% above the higher of previous average price
  or current market price.

ETF Reference:
--------------------------
- ETF reference price = the last traded price on the Normal Board in the
  session (Rule 7.8.1); in a session without trades, the market makers'
  firm quotes set it (Rule 7.8.2), which FME takes as the mid of the best
  firm bid and offer. No FME security is an ETF unless a caller marks one
  (``mark_etf``).

Newly Listed Securities:
------------------------------------
- No reference price on day 1 (no price limits).
- Limit orders with disclosed quantity only.

Citations:
    R2025 Rules 6.4.1.4 and 7.6-7.8, the trading rules FME follows.
    The sources document (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 2.4)
    lists where FME differs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import math

from .tick_sizes import TickSizeRules


@dataclass
class TradeSummary:
    """Summary of a single trade for VWAP calculation."""
    price: float
    quantity: int

    @property
    def value(self) -> float:
        return self.price * self.quantity


@dataclass
class ReferencePriceEngine:
    """
    Calculates reference prices per R2025 Rules 7.6-7.8.

    The reference price is the VWAP from the Regular Trading session,
    subject to the 100-share threshold.

    Attributes:
        tick_rules: Tick size rules for rounding.
        previous_reference_prices: Ticker → previous day's reference price.
        current_session_trades: Ticker → list of trades in current session.
        closing_prices: Ticker → computed closing price for current day.
        newly_listed: Set of tickers listed today (no reference price).
        etf_tickers: Tickers that are ETFs (Rule 7.8 reference).
        etf_firm_quotes: ETF ticker -> the market makers' best firm (bid, offer)
            this session.
    """

    tick_rules: TickSizeRules = field(default_factory=TickSizeRules)

    # Previous day's reference prices (set at start of day)
    previous_reference_prices: Dict[str, float] = field(default_factory=dict)

    # Current session trade accumulation
    current_session_trades: Dict[str, List[TradeSummary]] = field(
        default_factory=dict
    )

    # Output: computed closing prices
    closing_prices: Dict[str, float] = field(default_factory=dict)

    # Newly listed securities (no reference price on day 1)
    newly_listed: set = field(default_factory=set)

    # ETFs and their market makers' firm quotes (Rule 7.8)
    etf_tickers: set = field(default_factory=set)
    etf_firm_quotes: Dict[str, Tuple[float, float]] = field(default_factory=dict)

    # Minimum shares for closing price update
    CLOSING_UPDATE_THRESHOLD: int = 100

    def set_previous_reference(self, ticker: str, price: float) -> None:
        """
        Set previous day's reference price for a ticker.

        Args:
            ticker: Stock ticker (uppercased internally).
            price: Previous session's reference price.
        """
        self.previous_reference_prices[ticker.upper()] = price

    def update_previous_references(self, prices: Dict[str, float]) -> None:
        """Bulk update previous reference prices."""
        for ticker, price in prices.items():
            self.previous_reference_prices[ticker.upper()] = price

    def mark_newly_listed(self, ticker: str) -> None:
        """
        Mark a security as newly listed.

        Per No reference price on first day of listing.
        Price limits do not apply.

        Args:
            ticker: Newly listed ticker.
        """
        self.newly_listed.add(ticker.upper())

    def clear_newly_listed(self, ticker: str) -> None:
        """Remove a ticker from newly listed status (next day)."""
        self.newly_listed.discard(ticker.upper())

    def is_newly_listed(self, ticker: str) -> bool:
        """Check if a ticker is newly listed (day 1)."""
        return ticker.upper() in self.newly_listed

    def mark_etf(self, ticker: str) -> None:
        """Mark a ticker as an ETF: its reference price follows Rule 7.8."""
        self.etf_tickers.add(ticker.upper())

    def set_etf_firm_quotes(self, ticker: str, bid: float, offer: float) -> None:
        """Record the market makers' best firm quotes for an ETF this session
        (Rule 7.8.2 sets the reference from them when the ETF does not trade)."""
        self.etf_firm_quotes[ticker.upper()] = (bid, offer)

    # ==================== Trade recording ====================

    def record_trade(self, ticker: str, price: float, quantity: int) -> None:
        """
        Record a trade during the Regular Trading session.

        Only trades from the Regular Trading session (09:31–15:00)
        contribute to the VWAP calculation.

        Args:
            ticker: Stock ticker.
            price: Execution price.
            quantity: Shares traded.
        """
        ticker = ticker.upper()
        if ticker not in self.current_session_trades:
            self.current_session_trades[ticker] = []
        self.current_session_trades[ticker].append(
            TradeSummary(price=price, quantity=quantity)
        )

    def clear_session_trades(self) -> None:
        """Clear accumulated trades (and ETF firm quotes) for a new session."""
        self.current_session_trades.clear()
        self.closing_prices.clear()
        self.etf_firm_quotes.clear()

    # ==================== VWAP calculation ====================

    def calculate_vwap(self, ticker: str) -> Optional[float]:
        """
        Calculate VWAP for a ticker from current session trades.

        VWAP = Σ(price_i × quantity_i) / Σ(quantity_i)

        Per Uses all trades from Regular Trading session.

        Args:
            ticker: Stock ticker.

        Returns:
            VWAP value, or None if no trades.

        Citation:
            Reference price is VWAP of regular session.
        """
        ticker = ticker.upper()
        trades = self.current_session_trades.get(ticker, [])

        if not trades:
            return None

        total_value = math.fsum(t.value for t in trades)
        total_quantity = sum(t.quantity for t in trades)

        if total_quantity == 0:
            return None

        return total_value / total_quantity

    def get_session_volume(self, ticker: str) -> int:
        """Get total volume traded in current session for a ticker."""
        ticker = ticker.upper()
        trades = self.current_session_trades.get(ticker, [])
        return sum(t.quantity for t in trades)

    def get_session_trade_count(self, ticker: str) -> int:
        """Get number of trades in current session for a ticker."""
        ticker = ticker.upper()
        return len(self.current_session_trades.get(ticker, []))

    # ==================== Reference price ====================

    def compute_reference_price(
        self,
        ticker: str,
        price_limit_lower: Optional[float] = None,
        price_limit_upper: Optional[float] = None,
    ) -> Tuple[float, str]:
        """
        Compute the reference price for a ticker.

        Applies R2025 Rules 7.6.1 to 7.6.6:
        - Reference = VWAP
        - Rounded to nearest tick
        - If VWAP = limit, use limit
        - No trades: keep the previous reference
        - Only update closing if ≥ 100 shares traded

        For ETFs: the last trade, else the market makers' quotes (Rule 7.8).
        For newly listed: (no reference on day 1).

        Args:
            ticker: Stock ticker.
            price_limit_lower: Lower daily price limit (optional).
            price_limit_upper: Upper daily price limit (optional).

        Returns:
            (reference_price, reason) tuple.
        """
        ticker = ticker.upper()

        # ETF: the session's last trade (Rule 7.8.1), else the market makers'
        # firm quotes (7.8.2), else the previous reference.
        if ticker in self.etf_tickers:
            etf_trades = self.current_session_trades.get(ticker, [])
            if etf_trades:
                last = self.tick_rules.round_to_tick(etf_trades[-1].price)
                return last, "etf_last_trade_rule_7_8_1"
            quotes = self.etf_firm_quotes.get(ticker)
            if quotes is not None and quotes[0] > 0 and quotes[1] > 0:
                mid = self.tick_rules.round_to_tick((quotes[0] + quotes[1]) / 2.0)
                return mid, "etf_firm_quotes_rule_7_8_2"
            prev = self.previous_reference_prices.get(ticker)
            if prev is not None:
                return prev, "no_trades_previous_reference"
            return 0.0, "no_trades_no_previous"

        # Newly listed — no reference price
        if ticker in self.newly_listed:
            return 0.0, "newly_listed_no_reference_rule_7_7"

        # Get previous reference
        prev_ref = self.previous_reference_prices.get(ticker)
        trades = self.current_session_trades.get(ticker, [])
        total_volume = sum(t.quantity for t in trades)
        trade_count = len(trades)

        # No trades: keep previous reference
        if trade_count == 0:
            if prev_ref is not None:
                return prev_ref, "no_trades_previous_reference"
            return 0.0, "no_trades_no_previous"

        # Less than 100 shares → don't update closing price
        if total_volume < self.CLOSING_UPDATE_THRESHOLD:
            if prev_ref is not None:
                return prev_ref, "below_100_share_threshold_rule_7_6_6"
            # If no previous reference, we still compute VWAP
            # (this handles edge case of new security with thin trading)

        # Compute VWAP
        vwap = self.calculate_vwap(ticker)
        if vwap is None:
            return prev_ref or 0.0, "vwap_computation_failed"

        # Round to nearest tick
        ref_price = self.tick_rules.round_to_tick(vwap)

        # If reference = limit, use that limit
        if price_limit_lower is not None and ref_price <= price_limit_lower:
            ref_price = price_limit_lower
        if price_limit_upper is not None and ref_price >= price_limit_upper:
            ref_price = price_limit_upper

        return ref_price, "vwap_rule_7_6_1"

    def compute_closing_price(
        self,
        ticker: str,
        price_limit_lower: Optional[float] = None,
        price_limit_upper: Optional[float] = None,
    ) -> Tuple[float, str]:
        """
        Compute the closing price for a ticker.

        The closing price is the reference price, but only updates
        if ≥ 100 shares were traded.

        Args:
            ticker: Stock ticker.
            price_limit_lower: Lower price limit.
            price_limit_upper: Upper price limit.

        Returns:
            (closing_price, reason) tuple.
        """
        ticker = ticker.upper()
        ref_price, reason = self.compute_reference_price(
            ticker, price_limit_lower, price_limit_upper
        )

        # Store as closing price
        self.closing_prices[ticker] = ref_price
        return ref_price, reason

    def compute_all_closing_prices(
        self,
        price_limits: Optional[Dict[str, Tuple[float, float]]] = None,
    ) -> Dict[str, Tuple[float, str]]:
        """
        Compute closing prices for all traded tickers.

        Args:
            price_limits: Optional dict of ticker → (lower, upper) limits.

        Returns:
            Dict of ticker → (closing_price, reason).
        """
        results = {}
        all_tickers = set(self.current_session_trades.keys()) | set(
            self.previous_reference_prices.keys()
        )

        for ticker in all_tickers:
            lower, upper = None, None
            if price_limits and ticker in price_limits:
                lower, upper = price_limits[ticker]

            price, reason = self.compute_closing_price(ticker, lower, upper)
            results[ticker] = (price, reason)

        return results

    # ==================== Day transition ====================

    def end_of_day(self) -> Dict[str, float]:
        """
        Process end-of-day: compute all closing prices, then
        promote them to be next day's previous references.

        Returns:
            Dict of ticker → closing price for the day.
        """
        # Compute closing prices for any tickers that haven't been computed yet
        for ticker in set(self.current_session_trades.keys()):
            if ticker not in self.closing_prices:
                self.compute_closing_price(ticker)

        # The closing prices become next day's previous references
        day_closes = dict(self.closing_prices)

        # For tickers not traded today, carry forward previous reference
        for ticker, prev in self.previous_reference_prices.items():
            if ticker not in day_closes:
                day_closes[ticker] = prev

        return day_closes

    def start_new_day(self, new_references: Optional[Dict[str, float]] = None) -> None:
        """
        Start a new trading day.

        Promotes closing prices to previous references and clears session.

        Args:
            new_references: Override reference prices (e.g. from end_of_day output).
        """
        if new_references:
            self.previous_reference_prices = {
                k.upper(): v for k, v in new_references.items()
            }
        else:
            # Promote closing prices
            for ticker, price in self.closing_prices.items():
                self.previous_reference_prices[ticker] = price

        self.clear_session_trades()

        # Clear newly listed status (they get a reference after day 1)
        self.newly_listed.clear()
