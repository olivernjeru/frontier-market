"""Opt-in intraday microstructure: L2 books and market-maker quote streams.

What it does
------------
Wires ``synthetic/intraday/order_book.py`` (L2 snapshots) and
``synthetic/intraday/market_maker.py`` (the era-aware synthetic market maker)
into world generation, ``SyntheticMarket.generate(microstructure=...)``, behind
a memory budget.

Tape-neutral by construction
----------------------------
Both generators are pure functions of an already-simulated price path and
volume profile:

    generate_l2_snapshots(ticker, price_path, volume_profile, previous_close, ...)
    SyntheticMarketMaker.quote_for(phase, mid, vol_estimate)

Neither can feed back into the path, so enabling this cannot move a single
price. ``test_microstructure.py::test_enabling_it_does_not_move_the_tape``
asserts this by comparing full tape hashes.

The market maker's quotes do not set the bar's high and low: ``bars.py``
derives the range with the ``_RANGE_TO_SIGMA`` heuristic. Quote-driven ranges
would be more realistic and would move the tape.

The budget, and why it is mandatory
-----------------------------------
L2 snapshots are enormous. Measured at the defaults (``n_levels=5``, 60-second
bars, 333 bars/day): **773.8 KB resident per ticker-day**. For the default
60-name x 252-day world the estimate is about **11,400 MB**.

So a request is refused unless it fits ``max_megabytes``: an unscoped
default-world request would exhaust memory on most machines, and an exception
naming the two parameters that fix it is better than a generator that uses all
the memory without warning.

Not persisted. ``synthetic.persistence`` stores the aggregated
``IntradayBarStream``, not the underlying ``PricePath`` / ``VolumeProfile``
that these generators consume, so an L2 book cannot be reconstructed from a
saved world and must be regenerated with the world.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, TYPE_CHECKING

if TYPE_CHECKING:  # heavy imports stay lazy; this module is imported eagerly
    from .intraday.market_maker import MMQuotePair, MMStatus
    from .intraday.order_book import L2BookStream

#: Measured resident cost of one ticker-day of L2 at ``n_levels=5`` and
#: 60-second bars (333 snapshots). Used for the budget estimate, so a caller is
#: told what a request will cost before it is paid.
L2_KB_PER_TICKER_DAY = 773.8

#: Default ceiling. Far below the ~11,400 MB a default world would need, so the
#: expensive case must be asked for explicitly.
DEFAULT_MAX_MEGABYTES = 512.0


@dataclass
class MicrostructureConfig:
    """What to materialize, and how much memory it may use.

    Args:
        tickers: Restrict to these securities. ``None`` means all, which is
            usually what blows the budget.
        max_days: Only the first ``max_days`` trading days. ``None`` means all.
        l2: Materialize per-bar L2 order-book snapshots (the expensive half).
        market_maker: Materialize per-bar MM quotes and end-of-day status. Cheap
            by comparison -- one quote pair per bar rather than 2 x n_levels
            price levels.
        max_megabytes: Refuse the request if the estimate exceeds this.
    """

    tickers: Optional[Sequence[str]] = None
    max_days: Optional[int] = None
    l2: bool = True
    market_maker: bool = True
    max_megabytes: float = DEFAULT_MAX_MEGABYTES

    def selected(self, all_tickers: Sequence[str]) -> List[str]:
        """Tickers to materialize, validated against the universe."""
        if self.tickers is None:
            return list(all_tickers)
        known = set(all_tickers)
        unknown = sorted(set(self.tickers) - known)
        if unknown:
            raise ValueError(
                f"MicrostructureConfig.tickers names securities that are not in "
                f"this world: {unknown}"
            )
        return [t for t in all_tickers if t in set(self.tickers)]

    def check_budget(self, n_tickers: int, n_days: int) -> float:
        """Estimate the L2 cost in MB and refuse if it exceeds the budget.

        Returns the estimate so a caller can report it.
        """
        if not self.l2:
            return 0.0
        estimate_mb = n_tickers * n_days * L2_KB_PER_TICKER_DAY / 1024.0
        if estimate_mb > self.max_megabytes:
            raise ValueError(
                f"intraday L2 for {n_tickers} tickers x {n_days} days needs about "
                f"{estimate_mb:,.0f} MB resident, over the {self.max_megabytes:,.0f} MB "
                f"budget. Scope it with MicrostructureConfig(tickers=[...], "
                f"max_days=N), set l2=False to keep only the market-maker "
                f"streams, or raise max_megabytes. "
                f"(Measured cost: {L2_KB_PER_TICKER_DAY:.0f} KB per ticker-day "
                f"at n_levels=5 and 60s bars.)"
            )
        return estimate_mb


@dataclass
class MicrostructureStreams:
    """Per-ticker microstructure, aligned to the world's trading days.

    ``l2[ticker][i]`` and ``mm_quotes[ticker][i]`` correspond to the *i*-th
    materialized day, which is the *i*-th day of the world when ``max_days`` is
    unset. ``days`` carries the dates so the alignment is never inferred.
    """

    days: List[date] = field(default_factory=list)
    l2: Dict[str, List["L2BookStream"]] = field(default_factory=dict)
    mm_quotes: Dict[str, List[List[Optional["MMQuotePair"]]]] = field(
        default_factory=dict
    )
    mm_status: Dict[str, List["MMStatus"]] = field(default_factory=dict)
    estimated_megabytes: float = 0.0

    def __bool__(self) -> bool:
        return bool(self.l2 or self.mm_quotes)

    @property
    def tickers(self) -> List[str]:
        return sorted(set(self.l2) | set(self.mm_quotes))

    def summary(self) -> dict:
        return {
            "tickers": len(self.tickers),
            "days": len(self.days),
            "l2_snapshots": sum(
                s.n_snapshots for streams in self.l2.values() for s in streams
            ),
            "mm_quotes": sum(
                sum(1 for q in day if q is not None)
                for streams in self.mm_quotes.values() for day in streams
            ),
            "estimated_megabytes": round(self.estimated_megabytes, 1),
        }


__all__ = [
    "DEFAULT_MAX_MEGABYTES",
    "L2_KB_PER_TICKER_DAY",
    "MicrostructureConfig",
    "MicrostructureStreams",
]
