"""
Quote-Presence Core
===================

The single definition of market-maker *presence*: what fraction of the time a
maker was eligible to quote did it actually maintain a compliant two-sided
quote (``min_presence_pct`` default 0.80).

Why this module exists
----------------------
Presence is measured in two units:

- :class:`~frontier_market.core.agents.formal.QuoteObligation` — seconds-based
  (``tick_presence`` accrues elapsed session time), the regulatory model.
- :class:`~frontier_market.synthetic.intraday.market_maker.SyntheticMarketMaker`
  — bars-based (``bars_quoted / bars_eligible``), the synthetic-tape model.

Two definitions of the same regulatory number could disagree, as quoting
itself could (see ``quote_core.py``). :class:`PresenceAccumulator` is
unit-agnostic — it accrues an abstract "exposure" amount, so seconds and bars
are both expressed through one implementation:

- seconds: ``accrue(elapsed_seconds, is_compliant)``
- bars:    ``accrue(1.0, is_compliant)`` per eligible bar

Methodology
-----------
Presence is an exposure-weighted ratio, not a count of observations:
``ratio = compliant_exposure / eligible_exposure``. Weighting matters because
sampling need not be uniform — a 300-second gap must count for 300 seconds, not
for one sample, or the measure becomes an artifact of the sampling cadence.
Only *eligible* exposure enters the denominator: time when the obligation does
not apply (pre-trading, auctions, after hours) is never accrued, so a maker is
not penalized for the market being shut. The caller owns that phase gate — this
module never guesses which phases are eligible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class PresenceAccumulator:
    """Exposure-weighted presence tally (unit-agnostic: seconds, bars, ...).

    Attributes:
        eligible: total exposure during which the obligation applied.
        compliant: the portion of it with a compliant quote.
    """

    eligible: float = 0.0
    compliant: float = 0.0

    def accrue(self, amount: float, is_compliant: bool) -> None:
        """Add ``amount`` of eligible exposure, of which all or none was
        compliant. Non-positive amounts are ignored (a zero-length or
        backwards interval carries no information)."""
        if amount <= 0:
            return
        self.eligible += amount
        if is_compliant:
            self.compliant += amount

    @property
    def ratio(self) -> float:
        """Compliant share of eligible exposure; 0.0 before any accrual.

        Note the pre-accrual value is 0.0, not 1.0 — an unobserved maker is
        reported as absent rather than vacuously perfect, so a harness that
        never runs cannot manufacture compliance.
        """
        if self.eligible <= 0:
            return 0.0
        return self.compliant / self.eligible

    def meets(self, floor: float) -> bool:
        """Whether presence reaches ``floor`` (e.g. ``min_presence_pct``)."""
        return self.ratio >= floor

    def reset(self) -> None:
        """Clear the tally (start of a new session)."""
        self.eligible = 0.0
        self.compliant = 0.0

    # ------------------------------------------------------------ persistence
    def snapshot_state(self) -> Dict[str, float]:
        """Serializable copy (mid-session state; see simulation/snapshot.py)."""
        return {"eligible": self.eligible, "compliant": self.compliant}

    def restore_state(self, state: Dict[str, Any]) -> None:
        """Reinstate a tally produced by :meth:`snapshot_state`."""
        self.eligible = float(state.get("eligible", 0.0))
        self.compliant = float(state.get("compliant", 0.0))


def presence_ratio(compliant: float, eligible: float) -> float:
    """Free-function form of :attr:`PresenceAccumulator.ratio`.

    For callers that already own their counters in their own units (e.g.
    ``bars_quoted`` / ``bars_eligible``) and want the shared arithmetic without
    restructuring their state.
    """
    if eligible <= 0:
        return 0.0
    return compliant / eligible


__all__ = ["PresenceAccumulator", "presence_ratio"]
