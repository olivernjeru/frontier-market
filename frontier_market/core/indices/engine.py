"""
Index Engine
============

Coordinator that orchestrates all four FME equity indices and
integrates with the simulator's regulatory engine for circuit breakers.

Usage:
    engine = IndexEngine()
    engine.initialize(prices, shares, free_floats)
    engine.update(current_prices)        # intraday
    eod = engine.end_of_day(prices)      # close
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Sequence, TYPE_CHECKING

from .index20 import Index20
from .all_share import AllShareIndex
from .index25 import Index25
from .index10 import Index10
from .maintenance import IndexMaintenance

if TYPE_CHECKING:
    from ..regulatory import RegulatoryEngine


@dataclass
class IndexEngine:
    """
    Coordinates computation of all four FME indices.

    Provides a single interface for:
    - Initializing all indices from security data
    - Updating intraday values
    - End-of-day roll-forward
    - Circuit breaker detection (via INDEX-20 → RegulatoryEngine)

    Attributes:
        index20: Index 20 (geometric, equal-weighted)
        all_share: ASI (market-cap weighted, all equities)
        index25: Index 25 (free-float cap-weighted, 10% individual cap)
        index10: Index 10 (float-adjusted market-cap, top 10)
        regulatory_engine: Optional link for circuit breaker triggers
        maintenance: Optional :class:`~.maintenance.IndexMaintenance` that
            keeps membership and adjustments current; ``None`` leaves the
            members as they were set at initialization
    """

    index20: Index20 = field(default_factory=Index20)
    all_share: AllShareIndex = field(default_factory=AllShareIndex)
    index25: Index25 = field(default_factory=Index25)
    index10: Index10 = field(default_factory=Index10)

    regulatory_engine: Optional["RegulatoryEngine"] = field(
        default=None, repr=False
    )
    maintenance: Optional[IndexMaintenance] = field(default=None, repr=False)

    def initialize(
        self,
        prices: Dict[str, float],
        shares: Dict[str, int],
        free_floats: Optional[Dict[str, float]] = None,
        index20_previous: Optional[float] = None,
        all_share_initial: Optional[float] = None,
        index25_initial: Optional[float] = None,
        index10_initial: Optional[float] = None,
    ) -> None:
        """
        Initialize all four indices.

        Args:
            prices: {ticker: reference_price} for all listed securities
            shares: {ticker: shares_outstanding}
            free_floats: {ticker: free_float_fraction} (defaults to 1.0)
            index20_previous: Previous close of INDEX-20 (default from the rule set)
            nsi_initial: Initial ASI value
            index25_initial: Initial INDEX-25 value
            index10_initial: Initial INDEX-10 value
        """
        ff = free_floats or {}

        # INDEX-20: geometric, only needs prices for its 20 constituents
        if index20_previous is not None:
            self.index20.previous_index = index20_previous

        # ASI: market-cap weighted, all traded securities
        all_share_kwargs = {}
        if all_share_initial is not None:
            all_share_kwargs["initial_index"] = all_share_initial
        self.all_share.initialize(prices, shares, **all_share_kwargs)

        # INDEX-25: free-float cap-weighted
        index25_kwargs = {}
        if index25_initial is not None:
            index25_kwargs["initial_index"] = index25_initial
        self.index25.initialize(prices, shares, ff, **index25_kwargs)

        # INDEX-10: float-adjusted
        index10_kwargs = {}
        if index10_initial is not None:
            index10_kwargs["initial_index"] = index10_initial
        self.index10.initialize(prices, shares, ff, **index10_kwargs)

    def update(self, current_prices: Dict[str, float]) -> Dict[str, float]:
        """
        Update all indices with current prices (intraday).

        Args:
            current_prices: {ticker: latest_price_or_vwap}

        Returns:
            {"index20": value, "all_share": value, "index25": value, "index10": value}
        """
        values = {
            "index20": self.index20.compute(current_prices),
            "all_share": self.all_share.compute(current_prices),
            "index25": self.index25.compute(current_prices),
            "index10": self.index10.compute(current_prices),
        }
        return values

    def end_of_day(self, closing_prices: Dict[str, float]) -> Dict[str, float]:
        """
        Compute final values and roll forward for next day.

        Args:
            closing_prices: {ticker: closing_price}

        Returns:
            Final index values for the day
        """
        values = {
            "index20": self.index20.end_of_day(closing_prices),
            "all_share": self.all_share.end_of_day(closing_prices),
            "index25": self.index25.end_of_day(closing_prices),
            "index10": self.index10.end_of_day(closing_prices),
        }
        return values

    # ------------------------------------------------------------- persistence
    _SNAPSHOT_INDICES = ("index20", "all_share", "index25", "index10")

    def snapshot_state(self) -> Dict[str, Any]:
        """Serializable copy of every index's mutable run-state.

        Captures each sub-index's instance ``__dict__`` wholesale (all fields
        are JSON-safe: floats, str->float dicts, lists, None), which is future-
        proof against new fields and reproduces derived properties like
        ``change_pct`` / ``circuit_breaker_triggered`` (both computed from these
        fields). The ``regulatory_engine`` link lives on the engine, not the
        sub-indices, so it is not touched. See ``simulation/snapshot.py``.
        """
        state = {
            name: copy.deepcopy(vars(getattr(self, name)))
            for name in self._SNAPSHOT_INDICES
        }
        if self.maintenance is not None:
            state["maintenance"] = copy.deepcopy(vars(self.maintenance))
        return state

    def restore_state(self, state: Dict[str, Any]) -> None:
        """Reinstate the mutable state produced by :meth:`snapshot_state`."""
        for name in self._SNAPSHOT_INDICES:
            saved = state.get(name)
            if saved is not None:
                getattr(self, name).__dict__.update(copy.deepcopy(saved))
        saved = state.get("maintenance")
        if saved is not None and self.maintenance is not None:
            self.maintenance.__dict__.update(copy.deepcopy(saved))

    def check_circuit_breaker(self, continuous: bool = False) -> bool:
        """
        Check if INDEX-20 has dropped more than 5 %, triggering a market halt
        (Rule 9.4.1(ii)): from the previous close at the opening session, from
        the session's opening value during continuous trading
        (``continuous=True``). The halt lasts 30 minutes, the rule's maximum.

        Returns True and triggers halt via regulatory engine if condition met.
        """
        triggered = (
            self.index20.circuit_breaker_triggered_from_open if continuous
            else self.index20.circuit_breaker_triggered
        )
        if not triggered:
            return False

        if self.regulatory_engine is not None:
            self.regulatory_engine.trigger_market_halt(duration_minutes=30)

        return True

    def adjust_for_corporate_action(
        self,
        ticker: str,
        old_price: float,
        new_price: float,
        old_shares: int,
        new_shares: int,
    ) -> None:
        """
        Adjust all applicable indices for a corporate action.

        Args:
            ticker: Affected security
            old_price: Price before adjustment
            new_price: Price after adjustment
            old_shares: Shares before
            new_shares: Shares after
        """
        # INDEX-20 (geometric, uses price ratios only — pass adjustment factor)
        if ticker in self.index20.constituents and old_price > 0:
            self.index20.adjust_for_corporate_action(
                ticker, new_price / old_price
            )

        # ASI (every listed security; a security it does not hold is not added)
        if ticker in self.all_share.shares_outstanding:
            self.all_share.adjust_divisor_for_corporate_action(
                ticker, old_price, new_price, old_shares, new_shares
            )

        # INDEX-25 (if constituent)
        if ticker in self.index25.constituents:
            self.index25.adjust_divisor(
                ticker, old_price, new_price, old_shares, new_shares
            )

        # INDEX-10 (if constituent)
        if ticker in self.index10.constituents:
            self.index10.adjust_divisor(
                ticker, old_price, new_price, old_shares, new_shares
            )

    def set_constituents(
        self,
        key: str,
        members: Sequence[str],
        prices: Mapping[str, float],
        shares: Mapping[str, float],
        free_floats: Mapping[str, float],
    ) -> None:
        """Replace the members of ``index20``, ``index25`` or ``index10``
        without moving its level.

        ``prices`` are the reference prices (the last close, adjusted for
        capital changes going ex). INDEX-20 keeps each continuing member's
        previous price and starts a new member from its reference price.
        INDEX-25 and INDEX-10 take the new members' shares and free floats
        (INDEX-25 also recomputes its capping factors), then reset the
        divisor so that their value at ``prices`` is unchanged.
        """
        if key == "index20":
            idx = self.index20
            idx.previous_prices = {
                t: (idx.previous_prices[t] if t in idx.previous_prices else prices[t])
                for t in members
                if t in idx.previous_prices or prices.get(t, 0.0) > 0.0
            }
            idx.constituents = list(members)
            return
        idx = getattr(self, key)
        idx.constituents = list(members)
        idx.shares_outstanding = {t: int(shares.get(t, 0)) for t in members}
        idx.free_float_factors = {t: free_floats.get(t, 1.0) for t in members}
        if key == "index25":
            idx._compute_capping_factors(dict(prices))
        idx.rebase(prices)

    def set_all_share(
        self,
        members: Sequence[str],
        prices: Mapping[str, float],
        shares: Mapping[str, float],
    ) -> None:
        """Set the all-share index's securities (a listing joins, a delisting
        leaves) and reset its divisor so that its value at ``prices`` is
        unchanged."""
        self.all_share.shares_outstanding = {t: int(shares.get(t, 0)) for t in members}
        self.all_share.rebase(prices)
