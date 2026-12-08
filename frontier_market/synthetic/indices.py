"""
Synthetic Index Construction
============================

Builds SYN-20, SYN-25, SYN-10, and SYN-ASI on the synthetic constituent
set, using the existing ``frontier_market.core.indices`` engines (geometric
mean for SYN-20, capped free-float for SYN-25, etc.).

Constituent selection respects spirit:
    - SYN-20: 20 most liquid by free-float market cap.
    - SYN-25: 25 most liquid + sector-diversification target + 10% per-name cap.
    - SYN-10: top 10 by market cap.
    - SYN-ASI: all securities (full universe; market-cap weighted with divisor).

Where a published index curates its constituents by hand against eligibility
criteria, this module's picker uses a deterministic ranking
on outstanding-shares × initial-price (a market-cap proxy), with optional
sector-diversification re-balancing. For research, this is sufficient: the
synthetic indices are the ``core/indices`` engines (geometric mean / divisor /
capping) with synthetic constituents.

Module surface:
    - ``select_top_n_by_market_cap`` -- ranking helper.
    - ``build_syn20`` -- returns a configured ``Index20`` with synthetic constituents.
    - ``build_syn25`` -- returns ``Index25`` with synthetic constituents (10% cap).
    - ``build_syn10`` -- returns ``Index10``.
    - ``build_syn_asi`` -- returns ``AllShareIndex`` covering the full synthetic universe.
    - ``build_all_indices`` -- convenience: all four at once.
    - ``build_all_reconstituted_series`` -- index level series of a dynamic
      universe, maintained by the live index's rules
      (``core/indices/maintenance.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from ..core.indices.all_share import AllShareIndex
from ..core.indices.index10 import Index10
from ..core.indices.index20 import Index20
from ..core.indices.index25 import Index25
from .securities import SyntheticSecurity


# ---------------------------------------------------------------------------
# Constituent selection
# ---------------------------------------------------------------------------


def _market_cap(sec: SyntheticSecurity) -> float:
    """Market-cap proxy from synthetic security record (initial price × outstanding)."""
    return sec.initial_price * sec.outstanding_shares


def select_top_n_by_market_cap(
    securities: Sequence[SyntheticSecurity], n: int,
) -> List[SyntheticSecurity]:
    """Return the top-``n`` securities by market-cap (proxy)."""
    if n < 0:
        raise ValueError(f"n must be non-negative, got {n}")
    return sorted(securities, key=_market_cap, reverse=True)[:n]


def select_diverse_top_n(
    securities: Sequence[SyntheticSecurity],
    n: int,
    max_per_sector: int = 4,
) -> List[SyntheticSecurity]:
    """Top-``n`` by market cap, with at most ``max_per_sector`` per sector.

    Used by SYN-25 to mimic the sector diversification implicit in a
    hand-curated 25-name constituent list (e.g., banking is heavily
    represented but not all 25 are banks).
    """
    if n < 0:
        raise ValueError(f"n must be non-negative, got {n}")
    ranked = sorted(securities, key=_market_cap, reverse=True)
    out: List[SyntheticSecurity] = []
    sector_counts: Dict[str, int] = {}
    for sec in ranked:
        if len(out) >= n:
            break
        if sector_counts.get(sec.sector, 0) >= max_per_sector:
            continue
        out.append(sec)
        sector_counts[sec.sector] = sector_counts.get(sec.sector, 0) + 1
    # If we couldn't fill due to sector diversity, fill remainder ignoring caps.
    if len(out) < n:
        existing = {s.ticker for s in out}
        for sec in ranked:
            if len(out) >= n:
                break
            if sec.ticker in existing:
                continue
            out.append(sec)
    return out


# ---------------------------------------------------------------------------
# Index builders
# ---------------------------------------------------------------------------


@dataclass
class IndexBuildResult:
    """Result of an index build: the index instance + the constituent list."""

    name: str
    index: object  # one of Index20, Index25, Index10, AllShareIndex
    constituents: List[SyntheticSecurity]

    @property
    def tickers(self) -> List[str]:
        return [s.ticker for s in self.constituents]


def build_syn20(securities: Sequence[SyntheticSecurity]) -> IndexBuildResult:
    """Build the SYN-20 (synthetic INDEX-20) — geometric mean, top 20 by market cap."""
    constituents = select_top_n_by_market_cap(securities, 20)
    if len(constituents) < 20:
        raise ValueError(
            f"SYN-20 requires at least 20 securities, got {len(constituents)}"
        )
    index = Index20()
    index.constituents = [s.ticker for s in constituents]
    # Initialize previous_index using the actual constituent prices, then compute current.
    # Index 20 uses geometric mean of price ratios; with all ratios = 1.0 at t=0, value
    # equals previous_index (the base). We keep the default base value and let the
    # caller advance via `compute()` calls.
    return IndexBuildResult(name="SYN-20", index=index, constituents=list(constituents))


def _default_free_floats(
    constituents: Sequence[SyntheticSecurity],
    free_float: float = 1.0,
) -> Dict[str, float]:
    """Default free-float = 1.0 (full float). Synthetic securities don't yet
    track the founder/strategic blocks that keep a listed company's free float < 1."""
    return {s.ticker: free_float for s in constituents}


def build_syn25(
    securities: Sequence[SyntheticSecurity],
    max_per_sector: int = 4,
) -> IndexBuildResult:
    """Build the SYN-25 — free-float-cap with 10% per-constituent cap.

    Initializes the underlying ``Index25`` with constituent prices,
    outstanding shares, and free-float factors so that ``compute()``
    yields finite values immediately.
    """
    constituents = select_diverse_top_n(securities, 25, max_per_sector=max_per_sector)
    if len(constituents) < 25:
        raise ValueError(
            f"SYN-25 requires at least 25 securities, got {len(constituents)}"
        )
    index = Index25()
    index.constituents = [s.ticker for s in constituents]
    prices = {s.ticker: s.initial_price for s in constituents}
    shares = {s.ticker: s.outstanding_shares for s in constituents}
    free_floats = _default_free_floats(constituents)
    index.initialize(prices, shares, free_floats)
    return IndexBuildResult(name="SYN-25", index=index, constituents=list(constituents))


def build_syn10(securities: Sequence[SyntheticSecurity]) -> IndexBuildResult:
    """Build the SYN-10 — top 10 by market cap.

    Initializes the underlying ``Index10`` with constituent prices,
    outstanding shares, and free-float factors so that ``compute()``
    yields finite values immediately.
    """
    constituents = select_top_n_by_market_cap(securities, 10)
    if len(constituents) < 10:
        raise ValueError(
            f"SYN-10 requires at least 10 securities, got {len(constituents)}"
        )
    index = Index10()
    index.constituents = [s.ticker for s in constituents]
    prices = {s.ticker: s.initial_price for s in constituents}
    shares = {s.ticker: s.outstanding_shares for s in constituents}
    free_floats = _default_free_floats(constituents)
    index.initialize(prices, shares, free_floats)
    return IndexBuildResult(name="SYN-10", index=index, constituents=list(constituents))


def build_syn_asi(securities: Sequence[SyntheticSecurity]) -> IndexBuildResult:
    """Build the SYN-ASI — full universe, market-cap weighted with divisor.

    Initializes the divisor from the universe's initial prices and outstanding
    shares (matches ``AllShareIndex.initialize``).
    """
    if not securities:
        raise ValueError("SYN-ASI requires at least one security")
    index = AllShareIndex()
    prices = {s.ticker: s.initial_price for s in securities}
    shares = {s.ticker: s.outstanding_shares for s in securities}
    index.initialize(prices, shares)
    return IndexBuildResult(
        name="SYN-ASI", index=index, constituents=list(securities),
    )


def build_all_indices(
    securities: Sequence[SyntheticSecurity],
) -> Dict[str, IndexBuildResult]:
    """Convenience: build SYN-20 / SYN-25 / SYN-10 / SYN-ASI in one call."""
    return {
        "SYN-20": build_syn20(securities),
        "SYN-25": build_syn25(securities),
        "SYN-10": build_syn10(securities),
        "SYN-ASI": build_syn_asi(securities),
    }


# ---------------------------------------------------------------------------
# Index levels over a dynamic universe, maintained by the live index's rules
# ---------------------------------------------------------------------------


_SERIES_KEYS = {
    "SYN-20": "index20", "SYN-25": "index25", "SYN-10": "index10", "SYN-ASI": "all_share",
}


def build_all_reconstituted_series(
    securities: Sequence[SyntheticSecurity],
    prices: Dict[str, Sequence],
    *,
    base: float = 100.0,
    corporate_actions: Sequence[object] = (),
) -> Dict[str, List[float]]:
    """Index level series for a dynamic universe (securities list and delist
    within the run), maintained by the same rules as the live index.

    Returns ``{name: [level per day]}`` for SYN-20 / SYN-25 / SYN-10 / SYN-ASI,
    each starting at ``base``. The indices start from the securities listed
    on the first day: SYN-20 and SYN-10 hold the largest by market cap,
    SYN-25 the largest with at most four per sector, SYN-ASI all of them
    (fewer when fewer are listed). From then on
    :class:`~frontier_market.core.indices.maintenance.IndexMaintenance` keeps
    them current over the world's bars, exactly as the simulation loop does
    with ``compute_indices=True``: capital changes on their ex-date (from
    ``corporate_actions``), delisted members replaced, listings joining
    SYN-ASI, and six-monthly reviews. There are no trades here, so the SYN-10
    review ranks without deals. A day a security did not print carries its
    last price in ``prices``.
    """
    from bisect import bisect_left

    from ..core.indices.engine import IndexEngine
    from ..core.indices.maintenance import IndexMaintenance

    tickers = [s.ticker for s in securities if prices.get(s.ticker)]
    if not tickers:
        return {}
    dates = [bar.date for bar in prices[tickers[0]]]
    start = dates[0]
    listed = [
        s for s in securities
        if s.ticker in tickers and (s.listing_date is None or s.listing_date <= start)
    ]
    if not listed:
        return {}

    engine = IndexEngine()
    engine.index20.constituents = [s.ticker for s in select_top_n_by_market_cap(listed, 20)]
    engine.index25.constituents = [s.ticker for s in select_diverse_top_n(listed, 25)]
    engine.index10.constituents = [s.ticker for s in select_top_n_by_market_cap(listed, 10)]
    engine.initialize(
        prices={s.ticker: prices[s.ticker][0].close for s in listed},
        shares={s.ticker: s.outstanding_shares for s in listed},
        index20_previous=base, all_share_initial=base,
        index25_initial=base, index10_initial=base,
    )
    engine.maintenance = IndexMaintenance.for_securities(securities, start, use_deals=False)

    # An action takes effect on the first bar dated on or after its ex-date
    # (the convention of ``simulation.corporate_actions.actions_by_step``).
    by_bar: Dict[int, list] = {}
    for action in corporate_actions:
        i = bisect_left(dates, action.ex_date)
        if 0 < i < len(dates):
            by_bar.setdefault(i, []).append(action)

    out: Dict[str, List[float]] = {name: [] for name in _SERIES_KEYS}
    for i, d in enumerate(dates):
        close = {t: prices[t][i].close for t in tickers if i < len(prices[t])}
        volume = {t: prices[t][i].volume for t in tickers if i < len(prices[t])}
        engine.maintenance.before_day(engine, d, by_bar.get(i, ()))
        values = engine.end_of_day(close)
        engine.maintenance.after_day(engine, d, close, volume)
        for name, key in _SERIES_KEYS.items():
            out[name].append(values[key])
    return out
