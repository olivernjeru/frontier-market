"""
Settlement Obligation
=====================

Represents a pending settlement obligation from a trade.

Settlement follows the dated cycle, T+N *business days*
(``era_profile.SETTLEMENT_CYCLE_SCHEDULE``), skipping weekends and Frontier
public holidays via :class:`MarketCalendar`.

An obligation is ``PENDING`` until it settles (``SETTLED``), is bought in
(``BUYIN``) or is rescinded (``RESCINDED``). A failed delivery stays
``PENDING`` until the buy-in.
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime, date, time, timedelta
from typing import Optional

from ..regulatory.calendar import MarketCalendar

# Module-level shared calendar instance (lightweight, cacheable)
_DEFAULT_CALENDAR = MarketCalendar()


class SettlementStatus(Enum):
    """Settlement status."""

    PENDING = "PENDING"  # Awaiting settlement
    BUYIN = "BUYIN"  # Forced buy-in initiated
    SETTLED = "SETTLED"  # Fully settled
    RESCINDED = "RESCINDED"  # Buy-in not executed; the depository rescinds the trade (Rule 6.4.1.6)


@dataclass
class SettlementObligation:
    """
    Represents a pending settlement obligation.

    Each trade creates two obligations:
    - Buyer: Must deliver cash
    - Seller: Must deliver securities

    Attributes:
        obligation_id: Unique identifier
        trade_id: Originating trade ID
        ticker: Stock ticker
        party_id: Trader/broker ID
        party_type: "BUYER" or "SELLER"
        quantity: Number of shares
        price: Trade price
        trade_date: Date of trade (T)
        settlement_date: Required settlement date (T+N business days)
        status: Current settlement status
        value: Cash value (quantity * price)
    """

    trade_id: str
    ticker: str
    party_id: str
    party_type: str  # "BUYER" or "SELLER"
    quantity: int
    price: float
    trade_date: date

    # Auto-calculated
    settlement_date: date = None
    obligation_id: str = ""
    status: SettlementStatus = SettlementStatus.PENDING

    # Delivery tracking
    delivered_quantity: int = 0
    delivered_cash: float = 0.0

    # Timestamps, simulated rather than wall-clock, so a 1935 run produces
    # obligations dated 1935 and two identical runs agree. ``__post_init__``
    # derives ``created_at`` from ``trade_date`` -- the obligation is created by
    # the trade, so the trade's own date is the only defensible stamp and it
    # needs no clock plumbed in.
    created_at: Optional[datetime] = None
    settled_at: Optional[datetime] = None

    # Why the depository rescinded the trade (see ``rescind``).
    rescind_reason: Optional[str] = None

    # T+N settlement cycle (default T+3). The SettlementEngine sets this from
    # the dated settlement schedule, so earlier dates settle on longer cycles
    # (``era_profile.SETTLEMENT_CYCLE_SCHEDULE``).
    settlement_days: int = 3

    def __post_init__(self):
        """Calculate settlement date (T+settlement_days business days)."""
        if self.settlement_date is None:
            # T+N business days, skipping weekends & holidays
            self.settlement_date = _DEFAULT_CALENDAR.settlement_date(
                self.trade_date, cycle=self.settlement_days,
            )

        if not self.obligation_id:
            self.obligation_id = f"OBL-{self.trade_id}-{self.party_type}"

        if self.created_at is None:
            self.created_at = datetime.combine(self.trade_date, time.min)

    @property
    def value(self) -> float:
        """Total cash value."""
        return self.quantity * self.price

    @property
    def remaining_quantity(self) -> int:
        """Quantity still to be delivered."""
        return self.quantity - self.delivered_quantity

    @property
    def remaining_cash(self) -> float:
        """Cash still to be delivered."""
        return self.value - self.delivered_cash

    @property
    def is_buyer(self) -> bool:
        """Whether this is buyer's obligation."""
        return self.party_type == "BUYER"

    @property
    def is_seller(self) -> bool:
        """Whether this is seller's obligation."""
        return self.party_type == "SELLER"

    @property
    def is_pending(self) -> bool:
        """Whether settlement is still pending."""
        return self.status == SettlementStatus.PENDING

    def is_buyin_eligible(self, current_time: datetime) -> bool:
        """
        Whether buy-in should be triggered.

        Buy-in triggers at 11:30 AM on the settlement date if not delivered.
        """
        if self.status != SettlementStatus.PENDING:
            return False

        if not self.is_seller:  # Only sellers fail to deliver securities
            return False

        buyin_time = datetime.combine(
            self.settlement_date, datetime.strptime("11:30", "%H:%M").time()
        )

        return current_time >= buyin_time and self.remaining_quantity > 0

    def deliver_securities(self, quantity: int) -> bool:
        """
        Record securities delivery.

        Args:
            quantity: Quantity delivered

        Returns:
            True if fully delivered
        """
        if not self.is_seller:
            return False

        self.delivered_quantity = min(self.delivered_quantity + quantity, self.quantity)

        if self.delivered_quantity >= self.quantity:
            self._complete_settlement()
            return True

        return False

    def deliver_cash(self, amount: float) -> bool:
        """
        Record cash delivery.

        Args:
            amount: Amount delivered

        Returns:
            True if fully delivered
        """
        if not self.is_buyer:
            return False

        self.delivered_cash = min(self.delivered_cash + amount, self.value)

        if self.delivered_cash >= self.value:
            self._complete_settlement()
            return True

        return False

    def _complete_settlement(self, at: Optional[datetime] = None) -> None:
        """Mark as settled.

        ``at`` is the simulated settlement time. ``None`` falls back to the
        obligation's own settlement date rather than the wall clock, because
        the delivery methods do not receive a clock.
        """
        self.status = SettlementStatus.SETTLED
        self.settled_at = at or datetime.combine(self.settlement_date, time.min)

    def rescind(self, reason: str = "") -> None:
        """The buy-in was not executed and the securities not allocated: the
        depository rescinds the transaction (Rule 6.4.1.6). Terminal."""
        self.status = SettlementStatus.RESCINDED
        self.rescind_reason = reason or None

    def mark_buyin(self) -> None:
        """Mark as under buy-in process."""
        self.status = SettlementStatus.BUYIN
