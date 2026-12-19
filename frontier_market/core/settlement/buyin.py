"""
Buy-In Processor
================

Handles automatic forced purchases when sellers fail to deliver.

Buy-ins (R2025 Rule 6.4.1):
---------------------------
1. Triggered at 11:30 AM on the settlement day (Rule 6.4.1.1)
2. Buy-in price = 2 % above the previous session average or the prevailing
   market price, whichever is higher (Rule 6.4.1.4); for a security trading
   without the daily limit, the prevailing best bid on the Normal Board takes
   the market price's place (Rule 6.4.1.5). The caller supplies the price.
3. Failing seller bears the cost difference
4. If no sellers are available the buy-in is not executed, and the depository
   rescinds the transaction (Rule 6.4.1.6)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from typing import List, Optional, Dict

from .obligation import SettlementObligation
from ...infrastructure.exact_sum import exact_sum

#: Single source of truth for the buy-in trigger time. Import this constant
#: rather than restating the literal.
BUYIN_TRIGGER_TIME = time(11, 30)


@dataclass
class BuyInResult:
    """Result of a buy-in execution."""

    obligation_id: str
    ticker: str
    original_quantity: int
    original_price: float
    buyin_quantity: int
    buyin_price: float
    cost_difference: float
    failing_party: str
    success: bool
    reason: str
    timestamp: datetime

    @property
    def buyin_value(self) -> float:
        """Total buy-in value."""
        return self.buyin_quantity * self.buyin_price


@dataclass
class BuyInProcessor:
    """
    Processes buy-in orders for failed deliveries.

    Attributes:
        buyin_premium_pct: Buy-in premium above previous average (default 2%)
        buyin_trigger_time: Time when buy-in triggers (11:30 AM)
        previous_averages: Dict of ticker -> previous session average price
    """

    buyin_premium_pct: float = 0.02  # 2% above
    buyin_trigger_time: time = field(default_factory=lambda: BUYIN_TRIGGER_TIME)

    # Price references
    previous_averages: Dict[str, float] = field(default_factory=dict)

    # Results tracking
    buyins_executed: List[BuyInResult] = field(default_factory=list)

    def set_previous_average(self, ticker: str, price: float) -> None:
        """Set previous session average price for a ticker."""
        self.previous_averages[ticker.upper()] = price

    def get_buyin_price(
        self, ticker: str, market_price: Optional[float] = None,
    ) -> Optional[float]:
        """
        Calculate buy-in price for a ticker.

        Buy-in price = 2 % above the previous average or ``market_price``,
        whichever is higher (Rules 6.4.1.4 and 6.4.1.5). ``market_price`` is
        the prevailing market price (the best bid on the Normal Board for a
        security trading without the daily limit); ``None`` or a non-positive
        value leaves the previous average alone.

        Args:
            ticker: Stock ticker
            market_price: The prevailing price the rule compares with

        Returns:
            Buy-in price, or None if no reference price
        """
        prev_avg = self.previous_averages.get(ticker.upper())

        if prev_avg is None or prev_avg <= 0:
            return None

        base = prev_avg
        if market_price is not None and market_price > base:
            base = market_price
        return base * (1 + self.buyin_premium_pct)

    def should_trigger_buyin(
        self,
        obligation: SettlementObligation,
        current_time: datetime,
    ) -> bool:
        """
        Check if buy-in should be triggered for an obligation.

        Args:
            obligation: Settlement obligation
            current_time: Current simulation time

        Returns:
            True if buy-in should trigger
        """
        return obligation.is_buyin_eligible(current_time)

    def execute_buyin(
        self,
        obligation: SettlementObligation,
        current_time: datetime,
        available_sellers: Optional[List[str]] = None,
        market_price: Optional[float] = None,
    ) -> BuyInResult:
        """
        Execute a buy-in for a failed delivery.

        Args:
            obligation: Settlement obligation that failed
            current_time: Current time
            available_sellers: Parties who can supply the stock. ``None`` means
                "not modeled", and the buy-in succeeds for callers that do not
                track a seller pool; an empty list means "nobody can sell", and
                the buy-in fails.
            market_price: The prevailing price the buy-in price is compared
                with (see :meth:`get_buyin_price`)

        Returns:
            BuyInResult with execution details

        Rule 4 of the buy-in procedure
        ------------------------------
        With an empty ``available_sellers`` the buy-in is not executed and the
        obligation is rescinded (Rule 6.4.1.6), so the failed-delivery path can
        be exercised.

        ``None`` vs ``[]`` is the whole contract: a failing absent case would
        turn every caller that does not model sellers into a stream of failed
        buy-ins.
        """
        ticker = obligation.ticker.upper()
        buyin_price = self.get_buyin_price(ticker, market_price)

        # No sellers => no buy-in, and the depository rescinds the transaction.
        if available_sellers is not None and len(available_sellers) == 0:
            obligation.rescind(reason="no_sellers_available")
            result = BuyInResult(
                obligation_id=obligation.obligation_id,
                ticker=ticker,
                original_quantity=obligation.quantity,
                original_price=obligation.price,
                buyin_quantity=0,
                buyin_price=0.0,
                cost_difference=0.0,
                failing_party=obligation.party_id,
                success=False,
                reason="No sellers available for buy-in - transaction rescinded",
                timestamp=current_time,
            )
            self.buyins_executed.append(result)
            return result

        # Check if buy-in is possible
        if buyin_price is None:
            result = BuyInResult(
                obligation_id=obligation.obligation_id,
                ticker=ticker,
                original_quantity=obligation.quantity,
                original_price=obligation.price,
                buyin_quantity=0,
                buyin_price=0.0,
                cost_difference=0.0,
                failing_party=obligation.party_id,
                success=False,
                reason="No reference price for buy-in",
                timestamp=current_time,
            )
            self.buyins_executed.append(result)
            return result

        # Mark obligation as under buy-in
        obligation.mark_buyin()

        # Calculate buy-in details
        remaining_qty = obligation.remaining_quantity
        cost_at_original = remaining_qty * obligation.price
        cost_at_buyin = remaining_qty * buyin_price
        cost_difference = cost_at_buyin - cost_at_original

        # The buy-in is recorded, not traded: no order reaches the book, and
        # the result carries the buy-in price and the cost difference.
        result = BuyInResult(
            obligation_id=obligation.obligation_id,
            ticker=ticker,
            original_quantity=obligation.quantity,
            original_price=obligation.price,
            buyin_quantity=remaining_qty,
            buyin_price=buyin_price,
            cost_difference=cost_difference,
            failing_party=obligation.party_id,
            success=True,
            reason="Buy-in executed at premium",
            timestamp=current_time,
        )

        self.buyins_executed.append(result)

        return result

    def process_buyins(
        self,
        obligations: List[SettlementObligation],
        current_time: datetime,
        available_sellers: Optional[Dict[str, List[str]]] = None,
        market_prices: Optional[Dict[str, float]] = None,
    ) -> List[BuyInResult]:
        """
        Process all obligations eligible for buy-in.

        Args:
            obligations: List of settlement obligations
            current_time: Current simulation time
            available_sellers: ``{ticker: [party_id, ...]}``. ``None`` (the
                default) means the seller pool is not modeled and every
                buy-in with a reference price succeeds. Supply it to apply
                ``execute_buyin``'s no-sellers rule. A ticker missing from
                a supplied map means no sellers for that ticker, which is the
                point of supplying it.
            market_prices: ``{ticker: price}``, the prevailing price each
                buy-in price is compared with (``get_buyin_price``).

        Returns:
            List of buy-in results
        """
        results = []

        for obligation in obligations:
            if self.should_trigger_buyin(obligation, current_time):
                sellers = (
                    None if available_sellers is None
                    else available_sellers.get(obligation.ticker.upper(), [])
                )
                result = self.execute_buyin(
                    obligation, current_time, sellers,
                    market_price=(market_prices or {}).get(obligation.ticker.upper()),
                )
                results.append(result)

        return results

    def get_buyin_statistics(self) -> dict:
        """Get statistics on buy-ins executed."""
        if not self.buyins_executed:
            return {
                "total_buyins": 0,
                "successful": 0,
                "failed": 0,
                "total_cost_difference": 0.0,
            }

        successful = [r for r in self.buyins_executed if r.success]
        failed = [r for r in self.buyins_executed if not r.success]

        return {
            "total_buyins": len(self.buyins_executed),
            "successful": len(successful),
            "failed": len(failed),
            "total_cost_difference": exact_sum(r.cost_difference for r in successful),
            "average_cost_difference": (
                exact_sum(r.cost_difference for r in successful) / len(successful)
                if successful
                else 0.0
            ),
            "buyins_by_ticker": self._group_by_ticker(),
        }

    def _group_by_ticker(self) -> Dict[str, int]:
        """Group buy-ins by ticker."""
        by_ticker = {}
        for result in self.buyins_executed:
            by_ticker[result.ticker] = by_ticker.get(result.ticker, 0) + 1
        return by_ticker
