"""
FME Settlement Engine
=====================

Settlement coordinator for the dated T+N cycle
(``era_profile.SETTLEMENT_CYCLE_SCHEDULE``).

Responsibilities:
-----------------
1. Track all trade settlements
2. Monitor settlement deadlines
3. Trigger buy-ins for failed deliveries
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Dict, List, Optional, Tuple
from collections import defaultdict

from .obligation import SettlementObligation
from .buyin import BuyInProcessor, BuyInResult


@dataclass
class SettlementEngine:
    """
    Main settlement engine (T+N; the ``core.Simulator`` sets N each day).

    Attributes:
        settlement_days: Settlement cycle in business days (default 3). The
            ``core.Simulator`` sets this from the dated settlement schedule
            (``era_profile.SETTLEMENT_CYCLE_SCHEDULE``) each trading day and
            passes it to each obligation.
        obligations: All settlement obligations
        buyin_processor: Buy-in processor
    """

    settlement_days: int = 3

    # Obligation storage
    obligations: Dict[str, SettlementObligation] = field(default_factory=dict)
    obligations_by_date: Dict[date, List[str]] = field(
        default_factory=lambda: defaultdict(list)
    )

    # Buy-in processor
    buyin_processor: BuyInProcessor = field(default_factory=BuyInProcessor)

    # Statistics
    total_obligations: int = 0
    settled_obligations: int = 0
    failed_obligations: int = 0

    def record_trade(
        self,
        trade_id: str,
        ticker: str,
        buyer_id: str,
        seller_id: str,
        quantity: int,
        price: float,
        trade_date: date,
    ) -> Tuple[SettlementObligation, SettlementObligation]:
        """
        Record a trade and create settlement obligations.

        Creates two obligations:
        - Buyer obligation (to deliver cash)
        - Seller obligation (to deliver securities)

        Args:
            trade_id: Trade identifier
            ticker: Stock ticker
            buyer_id: Buyer trader ID
            seller_id: Seller trader ID
            quantity: Trade quantity
            price: Trade price
            trade_date: Date of trade (T)

        Returns:
            (buyer_obligation, seller_obligation) tuple
        """
        # Create buyer obligation (cash delivery)
        buyer_obl = SettlementObligation(
            trade_id=trade_id,
            ticker=ticker,
            party_id=buyer_id,
            party_type="BUYER",
            quantity=quantity,
            price=price,
            trade_date=trade_date,
            settlement_days=self.settlement_days,
        )

        # Create seller obligation (securities delivery)
        seller_obl = SettlementObligation(
            trade_id=trade_id,
            ticker=ticker,
            party_id=seller_id,
            party_type="SELLER",
            quantity=quantity,
            price=price,
            trade_date=trade_date,
            settlement_days=self.settlement_days,
        )

        # Store obligations
        self._store_obligation(buyer_obl)
        self._store_obligation(seller_obl)

        return buyer_obl, seller_obl

    def _store_obligation(self, obligation: SettlementObligation) -> None:
        """Store an obligation and update indices.

        ``obligation_id`` is derived from ``trade_id`` (``OBL-<trade>-<party>``),
        so a duplicate here means the venue minted a duplicate trade id.
        Overwriting would lose a settlement obligation without an error and
        leave the three indices pointing at an id whose object is gone, so it is
        a hard error rather than a last-write-wins: the invariant
        ``total_obligations == len(obligations)`` is what
        ``test_obligation_identity`` asserts, and it can only hold if this
        raises.
        """
        existing = self.obligations.get(obligation.obligation_id)
        if existing is not None:
            raise ValueError(
                f"duplicate obligation_id {obligation.obligation_id!r}: "
                f"trade ids must be unique across the venue "
                f"(existing: {existing.ticker} {existing.quantity}@{existing.price}, "
                f"new: {obligation.ticker} {obligation.quantity}@{obligation.price})"
            )
        self.obligations[obligation.obligation_id] = obligation
        self.obligations_by_date[obligation.settlement_date].append(
            obligation.obligation_id
        )
        self.total_obligations += 1

    def get_pending_obligations(
        self,
        party_id: Optional[str] = None,
    ) -> List[SettlementObligation]:
        """Get all pending obligations."""
        obls = self.obligations.values()

        if party_id:
            obls = [o for o in obls if o.party_id == party_id]

        return [o for o in obls if o.is_pending]

    def get_obligations_due_on(
        self,
        settlement_date: date,
    ) -> List[SettlementObligation]:
        """Get all obligations due on a specific date."""
        return [
            self.obligations[obl_id]
            for obl_id in self.obligations_by_date.get(settlement_date, [])
        ]

    # ==================== Settlement processing ====================

    def process_settlement(
        self,
        current_date: date,
    ) -> Dict[str, List[SettlementObligation]]:
        """
        Process all settlements due on current date.

        Args:
            current_date: Current simulation date

        Returns:
            Dict with 'settled' and 'failed' lists
        """
        due_obligations = self.get_obligations_due_on(current_date)

        settled = []
        failed = []

        for obligation in due_obligations:
            if obligation.is_pending:
                # Check if delivered
                if obligation.is_seller:
                    if obligation.remaining_quantity == 0:
                        obligation._complete_settlement()
                        settled.append(obligation)
                        self.settled_obligations += 1
                    else:
                        failed.append(obligation)
                else:  # Buyer
                    if obligation.remaining_cash == 0:
                        obligation._complete_settlement()
                        settled.append(obligation)
                        self.settled_obligations += 1
                    else:
                        failed.append(obligation)

        return {
            "settled": settled,
            "failed": failed,
        }

    def execute_buyins(
        self,
        current_time: datetime,
        available_sellers: Optional[Dict[str, List[str]]] = None,
        market_prices: Optional[Dict[str, float]] = None,
    ) -> List[BuyInResult]:
        """
        Execute buy-ins for failed deliveries.

        Buy-ins trigger at 11:30 AM on the settlement day.

        Args:
            current_time: Current simulation time
            available_sellers: ``{ticker: [party_id, ...]}`` who can supply the
                stock. ``None`` (default) leaves the seller pool unmodeled and
                makes every buy-in with a reference price succeed; pass a map
                to make the rule that a buy-in with no sellers is rescinded
                live. The settlement engine cannot derive this itself -- it
                holds obligations, not inventories -- so the driver that owns
                the roster supplies it.
            market_prices: ``{ticker: price}``, the prevailing prices the
                buy-in prices are compared with (Rules 6.4.1.4-6.4.1.5).

        Returns:
            List of buy-in results
        """
        # Get pending seller obligations. Iterated in sorted-id order so a
        # buy-in run is deterministic regardless of dict insertion history.
        pending = [
            self.obligations[oid]
            for oid in sorted(self.obligations)
            if self.obligations[oid].is_pending and self.obligations[oid].is_seller
        ]

        results = self.buyin_processor.process_buyins(
            pending, current_time, available_sellers, market_prices,
        )

        # Update statistics
        for result in results:
            if result.success:
                self.failed_obligations += 1

        return results

    # ==================== Delivery recording ====================

    def record_securities_delivery(
        self,
        obligation_id: str,
        quantity: int,
    ) -> bool:
        """
        Record securities delivery for a seller obligation.

        Args:
            obligation_id: Obligation ID
            quantity: Quantity delivered

        Returns:
            True if fully delivered
        """
        obligation = self.obligations.get(obligation_id)

        if obligation is None:
            return False

        if obligation.deliver_securities(quantity):
            self.settled_obligations += 1
            return True

        return False

    def record_cash_delivery(
        self,
        obligation_id: str,
        amount: float,
    ) -> bool:
        """
        Record cash delivery for a buyer obligation.

        Args:
            obligation_id: Obligation ID
            amount: Amount delivered

        Returns:
            True if fully delivered
        """
        obligation = self.obligations.get(obligation_id)

        if obligation is None:
            return False

        if obligation.deliver_cash(amount):
            self.settled_obligations += 1
            return True

        return False

    # ==================== Price references ====================

    def set_previous_average(self, ticker: str, price: float) -> None:
        """Set previous session average for buy-in calculation."""
        self.buyin_processor.set_previous_average(ticker, price)

    # ==================== Statistics ====================

    def get_statistics(self) -> dict:
        """Get settlement engine statistics."""
        return {
            "total_obligations": self.total_obligations,
            "settled": self.settled_obligations,
            "failed": self.failed_obligations,
            "pending": len(self.get_pending_obligations()),
            "settlement_rate": (
                self.settled_obligations / self.total_obligations
                if self.total_obligations > 0
                else 0.0
            ),
            "buyin_statistics": self.buyin_processor.get_buyin_statistics(),
        }
