"""
Covered Short-Selling
=====================

Implements FME's covered short-selling rules (in force from 29 December 2017; the
sources document, section 4, gives the regulations they follow and where
FME differs).

Key rules:
    - Covered short selling only: a borrowing arrangement is required
    - Every short sale is declared to the exchange
    - Position reporting threshold: 5% of issued shares
    - Maximum short position: 10% of the shares in issue for each
      participant (the regulations count a participant with its related
      persons; FME has no related persons, so each participant stands alone)
    - CMR may suspend short sales of any or all securities

The regulations also let the regulator impose price controls and require a
weekly review of suspensions; neither is modeled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Set


# Regulatory thresholds
DISCLOSURE_THRESHOLD = 0.05   # 5% of issued shares triggers disclosure
MAX_PARTICIPANT_SHORT = 0.10  # 10% of issued shares per participant and security


@dataclass
class ShortPosition:
    """
    Tracks a short position for a single participant in a security.

    Attributes:
        holder_id: Participant/client identifier
        ticker: Security sold short
        quantity: Number of shares sold short
        borrowing_transaction_id: SLB transaction covering this position
        declared: Whether short sale has been declared to exchange
    """

    holder_id: str
    ticker: str
    quantity: int
    borrowing_transaction_id: str
    declared: bool = True # Must always be true


@dataclass
class ShortSellingManager:
    """
    Manages covered short-selling positions and enforcement.

    Validates:
    - Borrowing arrangement exists before allowing short sale
    - Aggregate position limits (10% per security)
    - Disclosure threshold (5%) notification
    - CMR suspension status
    """

    # {ticker: {holder_id: ShortPosition}}
    positions: Dict[str, Dict[str, ShortPosition]] = field(default_factory=dict)

    # Shares issued per security (for computing %)
    shares_issued: Dict[str, int] = field(default_factory=dict)
    # Times a disclosure/aggregate check ran against a ticker with no
    # issuance data and could not answer. Observability, not behavior --
    # a non-zero value means those checks were vacuous. See
    # ``check_disclosure_threshold``.
    unknown_issuance_checks: int = 0

    # Securities suspended from short selling by CMR
    suspended_tickers: Set[str] = field(default_factory=set)

    # Global short-selling suspension
    global_suspension: bool = False

    def validate_short_sale(
        self,
        holder_id: str,
        ticker: str,
        quantity: int,
        borrowing_transaction_id: Optional[str] = None,
    ) -> tuple[bool, str]:
        """
        Validate a proposed short sale against all rules.

        Returns:
            (is_valid, reason)
        """
        # CMR global suspension
        if self.global_suspension:
            return False, "Short selling globally suspended by CMR"

        # CMR per-security suspension
        if ticker in self.suspended_tickers:
            return False, f"Short selling suspended for {ticker}"

        # Must have borrowing arrangement
        if not borrowing_transaction_id:
            return False, "Covered short-selling only: must have borrowing arrangement"

        # The participant's own position cap
        issued = self.shares_issued.get(ticker, 0)
        if issued == 0:
            return False, f"No shares issued data for {ticker}"

        new_position = self.participant_short(holder_id, ticker) + quantity

        if new_position > issued * MAX_PARTICIPANT_SHORT:
            return (
                False,
                f"Would exceed the 10% short position limit "
                f"({new_position}/{issued} = {new_position/issued:.1%})",
            )

        return True, ""

    def open_position(
        self,
        holder_id: str,
        ticker: str,
        quantity: int,
        borrowing_transaction_id: str,
    ) -> None:
        """Record a new short sale position (declared)."""
        if ticker not in self.positions:
            self.positions[ticker] = {}

        existing = self.positions[ticker].get(holder_id)
        if existing is not None:
            existing.quantity += quantity
        else:
            self.positions[ticker][holder_id] = ShortPosition(
                holder_id=holder_id,
                ticker=ticker,
                quantity=quantity,
                borrowing_transaction_id=borrowing_transaction_id,
            )

    def close_position(
        self, holder_id: str, ticker: str, quantity: int
    ) -> int:
        """
        Reduce short position on buy-to-cover.

        Returns remaining short quantity.
        """
        ticker_positions = self.positions.get(ticker, {})
        pos = ticker_positions.get(holder_id)
        if pos is None:
            return 0

        pos.quantity = max(0, pos.quantity - quantity)
        if pos.quantity == 0:
            del ticker_positions[holder_id]
        return pos.quantity

    def participant_short(self, holder_id: str, ticker: str) -> int:
        """One participant's short quantity in a security."""
        position = self.positions.get(ticker, {}).get(holder_id)
        return position.quantity if position is not None else 0

    def _aggregate_short(self, ticker: str) -> int:
        """Total short quantity across all participants for a security."""
        return sum(
            p.quantity
            for p in self.positions.get(ticker, {}).values()
        )

    def check_disclosure_threshold(self, holder_id: str, ticker: str) -> bool:
        """
        Check if holder's position crosses 5% disclosure threshold.

        Returns True if disclosure is required.
        """
        issued = self.shares_issued.get(ticker, 0)
        if issued == 0:
            # Not "no disclosure required" -- "cannot tell". Returning False on
            # missing issuance data switches off a regulatory disclosure rule
            # for exactly the tickers whose data is incomplete, and the caller
            # cannot distinguish that from a genuine "under threshold", so the
            # case is counted for an audit to see.
            #
            # Left as False rather than raising because this is a reporting
            # predicate, not a gate: ``check_can_short`` independently refuses
            # a short with no issuance data, so nothing trades on the strength
            # of this returning False.
            self.unknown_issuance_checks += 1
            return False

        ticker_positions = self.positions.get(ticker, {})
        pos = ticker_positions.get(holder_id)
        if pos is None:
            return False

        return pos.quantity >= issued * DISCLOSURE_THRESHOLD

    def get_aggregate_short_pct(self, ticker: str) -> float:
        """Get aggregate short interest as % of issued shares.

        Returns 0.0 when issuance is unknown, which reads as "no short
        interest" and is indistinguishable from the genuine zero. The case is
        counted: a non-zero
        ``unknown_issuance_checks`` means some of these zeros were "cannot
        tell". Callers wanting the distinction should check that counter, or
        use ``aggregate_short_pct_or_none``.
        """
        issued = self.shares_issued.get(ticker, 0)
        if issued == 0:
            self.unknown_issuance_checks += 1
            return 0.0
        return self._aggregate_short(ticker) / issued

    def aggregate_short_pct_or_none(self, ticker: str) -> Optional[float]:
        """Aggregate short interest, or ``None`` when issuance is unknown.

        The honest form of :meth:`get_aggregate_short_pct` for callers that can
        handle "unknown": a 0.0 that means "no data" is the kind of value that
        ends up in a published table.
        """
        issued = self.shares_issued.get(ticker, 0)
        if issued == 0:
            return None
        return self._aggregate_short(ticker) / issued

    def suspend_ticker(self, ticker: str) -> None:
        """CMR suspends short selling for a security."""
        self.suspended_tickers.add(ticker)
