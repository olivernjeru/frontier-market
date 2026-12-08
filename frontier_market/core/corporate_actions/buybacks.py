"""
Share Buyback Rules
===================

Implements FME's constraints on listed-company share buybacks. They follow
the regulations the sources document cites
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 6.1), which also lists where
FME differs.

Pricing:
    Max: 10% above the average close of the trailing 30 days ending on the
         purchase date, re-checked on every purchase
    Min: nominal value or the prevailing market price on the date of the
         board resolution, whichever is higher (FME takes the program's
         commencement date as the resolution date)

Volume:
    ≤10% of shares of that class per financial year
    ≤10% treasury shares of that class
    ≤25% of avg daily volume (preceding 4 weeks)
    No buyback during pre-open session

Timing:
    18-month program window
    365-day interval between programs
    14-day blackout before half-yearly or annual financial statements

De-listing:
    75% approval of independent shareholders, ≤10% votes against
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional


@dataclass
class BuybackProgram:
    """
    Tracks a share buyback program's constraints and state.

    Attributes:
        ticker: Security being bought back
        commencement_date: Program start date
        shares_class_total: Total shares of the class at program start
        nominal_value: Par value per share
        avg_daily_volume_4w: Average daily volume over preceding 4 weeks
        treasury_shares: Current treasury shares of this class
        resolution_price: The prevailing market price on the date of the board
            resolution, which sets the price floor; FME takes the commencement
            date as that date. ``None``: the market price at each purchase.
    """

    ticker: str
    commencement_date: date
    shares_class_total: int
    nominal_value: float
    avg_daily_volume_4w: float
    treasury_shares: int = 0
    resolution_price: Optional[float] = None

    # Cumulative tracking
    shares_bought_this_fy: int = 0

    # Blackout dates (set externally when financial statement dates known)
    blackout_ranges: list = field(default_factory=list)

    # --- Program window ---

    @property
    def expiry_date(self) -> date:
        """Program must complete within 18 months."""
        return self.commencement_date + timedelta(days=548)  # ~18 months

    @property
    def earliest_next_program(self) -> date:
        """365-day interval between end of one and start of next."""
        return self.expiry_date + timedelta(days=365)

    def is_program_active(self, current_date: date) -> bool:
        """Check if program is within the 18-month window."""
        return self.commencement_date <= current_date <= self.expiry_date

    # --- Blackout ---

    def add_blackout(self, statement_date: date) -> None:
        """Add a 14-day blackout period before a financial statement date."""
        start = statement_date - timedelta(days=14)
        self.blackout_ranges.append((start, statement_date))

    def is_in_blackout(self, current_date: date) -> bool:
        """Check if current date falls within any blackout period."""
        return any(
            start <= current_date <= end
            for start, end in self.blackout_ranges
        )

    # --- Volume limits ---

    @property
    def annual_limit(self) -> int:
        """Max shares buyable this financial year: 10% of class."""
        return int(self.shares_class_total * 0.10)

    @property
    def treasury_limit(self) -> int:
        """Max treasury shares: 10% of class."""
        return int(self.shares_class_total * 0.10)

    @property
    def daily_volume_limit(self) -> int:
        """Max daily buyback volume: 25% of avg daily vol, preceding 4 weeks."""
        return int(self.avg_daily_volume_4w * 0.25)

    @property
    def remaining_annual_capacity(self) -> int:
        """Shares still available under the annual 10% cap."""
        return max(0, self.annual_limit - self.shares_bought_this_fy)

    @property
    def remaining_treasury_capacity(self) -> int:
        """Shares available before treasury limit is hit."""
        return max(0, self.treasury_limit - self.treasury_shares)

    # --- Pricing constraints ---

    def max_buyback_price(self, vwap_30d: float) -> float:
        """Max: 10% above the trailing 30-day average the caller supplies.

        FME re-checks this ceiling on each purchase date, against a trailing
        window ending that day; the issuer kit passes an unweighted mean of
        daily closes, so ``vwap_30d`` is a proxy rather than a volume-weighted
        price. The environment FME's rulebook is modeled on fixes the window
        at the board resolution instead. FME has no resolution event, and a
        rolling window is the stricter rule, so this is a departure by design.
        """
        return vwap_30d * 1.10

    def min_buyback_price(self, current_market_price: float) -> float:
        """Min: the nominal value or the prevailing market price on the date of
        the board resolution, whichever is higher (regulation 60(b); sources
        document, section 6.1). Without a ``resolution_price``, the market
        price at the purchase stands in for it."""
        reference = (
            self.resolution_price if self.resolution_price is not None
            else current_market_price
        )
        return max(self.nominal_value, reference)

    # --- Validation ---

    def validate_order(
        self,
        current_date: date,
        price: float,
        quantity: int,
        vwap_30d: float,
        current_market_price: float,
        is_pre_open: bool = False,
    ) -> tuple[bool, str]:
        """
        Validate a proposed buyback order against all constraints.

        Returns:
            (is_valid, rejection_reason) — reason is "" if valid.
        """
        if not self.is_program_active(current_date):
            return False, "Buyback program expired or not yet started"

        if self.is_in_blackout(current_date):
            return False, "Within 14-day blackout before financial statements"

        if is_pre_open:
            return False, "No buyback permitted during pre-open session"

        # Price bounds
        max_price = self.max_buyback_price(vwap_30d)
        min_price = self.min_buyback_price(current_market_price)
        if price > max_price:
            return False, f"Price {price} exceeds max {max_price:.2f} (10% above 30-day VWAP)"
        if price < min_price:
            return False, f"Price {price} below min {min_price:.2f} (higher of nominal/resolution-date market price)"

        # Daily volume
        if quantity > self.daily_volume_limit:
            return (
                False,
                f"Quantity {quantity} exceeds daily limit {self.daily_volume_limit} "
                f"(25% of avg daily vol)",
            )

        # Annual cap
        if self.shares_bought_this_fy + quantity > self.annual_limit:
            return (
                False,
                f"Would exceed annual 10% limit ({self.annual_limit} shares)",
            )

        # Treasury cap
        if self.treasury_shares + quantity > self.treasury_limit:
            return (
                False,
                f"Would exceed treasury 10% limit ({self.treasury_limit} shares)",
            )

        return True, ""

    def record_buyback(self, quantity: int) -> None:
        """Record a completed buyback execution."""
        self.shares_bought_this_fy += quantity
        self.treasury_shares += quantity

