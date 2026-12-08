"""Market-viability diagnostics for a completed run.

Why it is needed
----------------
A run can lose its trading while it still looks normal: trades thin decile by
decile as execution costs grind the seats down. ``RunResult`` reports only
``steps``, ``reason`` and ``final_equity``, so a dying market and a healthy one
look the same through it, because a ruined seat's ``final_equity`` is simply
small, not obviously pathological. Measured on 5,000-day runs (seed 7, 40
names, two seats per archetype): the default market's last decile trades 1.13
times less than its first; without the participation cap
(``max_participation=None``), 3.19 times less, and 63 % of fills exceed what the
market can absorb.

This module is the instrument. It is pure observation: it accumulates nothing
the simulation acts on, and enabling it cannot change a single number.

What it measures
----------------
``total_orders``          How many orders reached the market, against
                          ``total_fills``, how many of them filled.
``trades_by_decile``      Is the market still functioning at the END of the run?
                          A trailing zero is the signature of the death spiral.
``slippage_*``            What does execution actually cost against the tape?
``impact_saturations``    How often did a fill exceed what the name could absorb?
``cost_share``            Per seat: (fees + slippage) / starting capital.
``inactive_participants`` Seats that stopped trading before the horizon ended --
                          ``ConstraintSet.check_order`` rejects permanently at
                          ``equity <= 0``, so a bankrupt seat goes silently mute.

Algorithm / data structure
--------------------------
Everything is accumulated in **O(1) per fill** and **O(participants + days)**
space, so instrumentation cannot itself become the memory problem it is meant to
detect:

* ``trades_by_day`` — one ``int`` per simulated day; deciles are computed at
  read time by slicing, never stored twice.
* Slippage quantiles come from a **fixed-bin histogram**, not a retained sample.
  Storing every observation would be unbounded (24,580 fills in the 800-day run
  that first exposed this); a 22-bucket histogram over the economically
  interesting range (0 to >20 %) gives median and p90 to within a bin edge at
  constant memory. Bins are finer where the mass is (sub-1 %) and coarsen out to
  the tail, because the decision this informs — "is execution plausible?" —
  needs resolution near typical costs, not near the extremes.
* Per-seat cost is two running floats (fee and slippage notional), read against
  ``Account.cumulative_fees`` at the end.
* Orders are one counter and one ``int`` per seat. An order is counted once,
  when it reaches the market: on the continuous path when it is priced, after
  the pre-trade checks; in a call or at the dealer when the day's batch
  collects it; and as a resting order when the order ledger accepts it (its
  cash or shares on hold). An amendment is not a new order. Each order fills
  at most once, so ``total_fills`` never exceeds ``total_orders``.

The histogram is a lossy summary by design. If you need exact quantiles, run the
stress tier, which retains samples for a bounded horizon.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

# Bin upper edges as a fraction of the reference price. Fine below 1 % (where
# a plausible frontier-market execution should sit), coarse into the tail (where
# we only need to know "pathological" and by roughly how much).
_SLIPPAGE_BIN_EDGES: tuple = (
    0.0005, 0.001, 0.002, 0.003, 0.004, 0.005, 0.0075,
    0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.075,
    0.10, 0.125, 0.15, 0.20, 0.30, 0.50, 1.0,
)


@dataclass
class MarketHealthAccumulator:
    """Live, O(1)-per-fill accumulator owned by :class:`MarketSimulation`.

    Kept separate from the report so the hot path touches only counters and the
    read-side arithmetic happens once, at the end.
    """

    trades_by_day: List[int] = field(default_factory=list)
    #: Orders that reached the market (see the module docstring for where).
    orders: int = 0
    #: participant_id -> number of orders over the whole run.
    orders_by_participant: Dict[str, int] = field(default_factory=dict)
    fills: int = 0
    #: Fills that carried a usable reference price. Distinct from ``fills``
    #: because slippage is undefined at a non-positive reference, and dividing
    #: the slippage sum by the wrong denominator is exactly the arithmetic bug
    #: that makes ``infrastructure.metrics.Histogram.get_mean`` wrong.
    slippage_obs: int = 0
    slippage_sum: float = 0.0
    slippage_hist: List[int] = field(
        default_factory=lambda: [0] * (len(_SLIPPAGE_BIN_EDGES) + 1)
    )
    slippage_notional: Dict[str, float] = field(default_factory=dict)
    #: participant_id -> number of fills over the whole run.
    fills_by_participant: Dict[str, int] = field(default_factory=dict)
    #: participant_id -> denial reason text -> count. Not bounded by a handful:
    #: the constraint check writes numbers and tickers into its reasons
    #: ("position 10000 exceeds limit 7894"), so the key set grows with the run.
    #: Normalize the text before counting by kind (README, known caveat 7).
    denials_by_participant: Dict[str, Dict[str, int]] = field(default_factory=dict)
    _today: int = 0

    def record_denials(self, participant_id: str, reasons) -> None:
        """Record why this seat's intents were refused on this bar.

        Reasons are bucketed rather than listed: the question a diagnostic must
        answer is "is this seat being refused, and for what", which a count per
        reason answers. Memory grows with the number of distinct reason texts,
        not with the number of denials, but those texts carry numbers and
        tickers, so it is not constant. Keeping every denial would
        grow faster still, in exactly the pathological runs this exists to detect.
        """
        for reason in reasons:
            key = str(reason)
            bucket = self.denials_by_participant.setdefault(participant_id, {})
            bucket[key] = bucket.get(key, 0) + 1

    def record_order(self, participant_id: str) -> None:
        """Record one order reaching the market. O(1), like ``record_fill``."""
        self.orders += 1
        self.orders_by_participant[participant_id] = (
            self.orders_by_participant.get(participant_id, 0) + 1
        )

    def record_fill(
        self,
        participant_id: str,
        reference_price: float,
        execution_price: float,
        quantity: float,
    ) -> None:
        """Record one execution. Must stay O(1) -- it runs per fill per day.

        ``reference_price`` is the tape price the fill was priced off; the
        difference from ``execution_price`` is exactly the spread + impact
        concession the participant paid.
        """
        self.fills += 1
        self._today += 1
        self.fills_by_participant[participant_id] = (
            self.fills_by_participant.get(participant_id, 0) + 1
        )
        if reference_price <= 0:
            return
        slip = abs(execution_price - reference_price) / reference_price
        self.slippage_obs += 1
        self.slippage_sum += slip
        self.slippage_hist[self._bin(slip)] += 1
        self.slippage_notional[participant_id] = (
            self.slippage_notional.get(participant_id, 0.0)
            + abs(execution_price - reference_price) * quantity
        )

    def end_day(self) -> None:
        self.trades_by_day.append(self._today)
        self._today = 0

    @staticmethod
    def _bin(slip: float) -> int:
        for i, edge in enumerate(_SLIPPAGE_BIN_EDGES):
            if slip <= edge:
                return i
        return len(_SLIPPAGE_BIN_EDGES)

    def _quantile(self, q: float) -> Optional[float]:
        """Upper edge of the bin containing the ``q``-th quantile.

        Reported as a bin edge, not an interpolated value, so the number is
        never more precise than the histogram that produced it.
        """
        if self.slippage_obs == 0:
            return None
        target = q * self.slippage_obs
        seen = 0
        for i, count in enumerate(self.slippage_hist):
            seen += count
            if seen >= target:
                return (
                    _SLIPPAGE_BIN_EDGES[i]
                    if i < len(_SLIPPAGE_BIN_EDGES)
                    else float("inf")
                )
        return float("inf")


@dataclass(frozen=True)
class MarketHealth:
    """Read-side diagnostic summary. Attached to :class:`RunResult`."""

    days: int
    #: Orders that reached the market over the run; each fills at most once.
    total_orders: int
    total_fills: int
    trades_by_decile: List[int]
    slippage_mean: Optional[float]
    slippage_median: Optional[float]
    slippage_p90: Optional[float]
    impact_saturations: int
    #: participant_id -> (fees + slippage) / starting capital.
    cost_share: Dict[str, float]
    #: Seats that never filled a single order over the whole run. A permanently
    #: inert archetype and a seat frozen out at ``equity <= 0`` both land here.
    inactive_participants: List[str]
    #: Seats refused on ``non-positive equity`` at least once. These are
    #: frozen out: ``ConstraintSet.check_order`` rejects every intent at
    #: ``equity <= 0``, so once a seat crosses that line it never trades again
    #: for the rest of the run -- and the loop's bankruptcy termination will not
    #: stop the run unless every seat is below its threshold. A non-empty list
    #: means the roster silently shrank mid-run.
    frozen_out_participants: List[str]
    #: participant_id -> denial reason -> count, for every refused intent.
    denials: Dict[str, Dict[str, int]]
    #: Deciles at the END of the run with zero trades. Non-empty == dead market.
    dead_trailing_deciles: int

    @property
    def market_died(self) -> bool:
        """True when the run ended with one or more zero-trade deciles.

        The precise signature of the defect this class was built to catch: the
        market does not merely thin out, it stops.
        """
        return self.dead_trailing_deciles > 0

    def summary(self) -> str:
        def _pct(v):
            return "n/a" if v is None else f"{v:.2%}"

        worst = max(self.cost_share.values(), default=0.0)
        return (
            f"days={self.days} orders={self.total_orders} fills={self.total_fills} "
            f"slippage(mean/med/p90)={_pct(self.slippage_mean)}/"
            f"{_pct(self.slippage_median)}/{_pct(self.slippage_p90)} "
            f"saturations={self.impact_saturations} "
            f"worst_cost_share={_pct(worst)} "
            f"inactive={len(self.inactive_participants)} "
            f"frozen_out={len(self.frozen_out_participants)} "
            f"dead_trailing_deciles={self.dead_trailing_deciles}"
        )


def _deciles(series: Sequence[int]) -> List[int]:
    """Sum ``series`` into ten equal-width buckets by position.

    Uses index arithmetic rather than ``numpy.array_split`` so the result is a
    plain ``list[int]`` (JSON-serializable, fingerprint-stable) and the module
    stays import-light.
    """
    n = len(series)
    if n == 0:
        return [0] * 10
    out = [0] * 10
    for i, v in enumerate(series):
        out[min(9, i * 10 // n)] += v
    return out


def build_market_health(
    acc: MarketHealthAccumulator,
    participants,
    impact_saturations: int,
) -> MarketHealth:
    """Fold the live accumulator into an immutable report."""
    by_decile = _deciles(acc.trades_by_day)

    dead_trailing = 0
    for v in reversed(by_decile):
        if v != 0:
            break
        dead_trailing += 1
    # A run with no trades at all is degenerate rather than "dying"; report it
    # as fully dead but do not pretend the deciles carry information.
    if acc.fills == 0:
        dead_trailing = 10

    cost_share: Dict[str, float] = {}
    for p in participants:
        pid = p.participant_id
        try:
            default_capital = p.archetype.default_capital
        except AttributeError:
            # No archetype capital (a test double, or a caller's own
            # participant): the account's starting cash is the base. Only the
            # lookup is guarded; an error inside the call is raised.
            capital = float(getattr(p.account, "initial_cash", 0.0) or 0.0)
        else:
            capital = float(default_capital())
        if capital <= 0:
            continue
        fees = float(getattr(p.account, "cumulative_fees", 0.0) or 0.0)
        slip = acc.slippage_notional.get(pid, 0.0)
        cost_share[pid] = (fees + slip) / capital

    inactive = sorted(
        p.participant_id
        for p in participants
        if acc.fills_by_participant.get(p.participant_id, 0) == 0
    )

    return MarketHealth(
        days=len(acc.trades_by_day),
        total_orders=acc.orders,
        total_fills=acc.fills,
        trades_by_decile=by_decile,
        slippage_mean=(
            acc.slippage_sum / acc.slippage_obs if acc.slippage_obs else None
        ),
        slippage_median=acc._quantile(0.5),
        slippage_p90=acc._quantile(0.9),
        impact_saturations=impact_saturations,
        cost_share=cost_share,
        inactive_participants=inactive,
        # Substring match rather than equality: the reason is a human-readable
        # message built at the rejection site, and pinning the exact wording
        # here would make a harmless reword silently stop detecting freeze-outs.
        frozen_out_participants=sorted(
            pid for pid, reasons in acc.denials_by_participant.items()
            if any("non-positive equity" in r for r in reasons)
        ),
        denials={
            pid: dict(reasons)
            for pid, reasons in sorted(acc.denials_by_participant.items())
        },
        dead_trailing_deciles=dead_trailing,
    )


__all__ = [
    "MarketHealth",
    "MarketHealthAccumulator",
    "build_market_health",
]
