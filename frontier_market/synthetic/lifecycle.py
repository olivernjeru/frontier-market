"""
Synthetic Security Lifecycle
============================

Deterministic listing (IPO) / delisting schedule + the per-ticker
**active/printed mask** that unifies two concerns into one mechanism:

  - **lifecycle gating** — a security is inactive before its ``listing_date``
    and on/after its ``delisting_date``;
  - **era no-trade days** — on illiquid days a security simply does not
    print (``EraProfile.no_trade_probability``).

The mask is aligned to the world's date axis. The tape stays uniform-length
(masked days carry the prior close forward with zero printed volume — see
``world._apply_active_mask``), so every index-by-day consumer keeps working
with just one extra ``active_mask`` lookup. The contract is set out in
``COUPLED_ECONOMY_DESIGN.md`` ("Active mask"); it avoids non-uniform tapes,
which would break ``simulation.tape.PriceTape``.

Determinism: a pure function of the master seed under the reserved ``"list|"``
SHA-256 namespace (does not collide with any existing stream). A
``LifecycleConfig()`` of zero probabilities produces an empty schedule (every
security pre-listed, none delisting, no no-trade days), so the world is
bit-identical. ``SyntheticMarket.generate(dynamic_universe=True)`` without a
``lifecycle_config`` uses ``LifecycleConfig.era_default``: the eras' listing and
delisting rates over the run.

Algorithm / data structure: per-security Bernoulli draws
(IPO? / delist?) plus a uniform interior date for each event, and a
per-(ticker, day) Bernoulli for the no-trade mask. O(n_securities * n_days),
fully seeded.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

from ..core.regulatory.era_profile import get_era_profile
from .prices import TRADING_DAYS_PER_YEAR


def _seed_for(master_seed: int, *parts: object) -> int:
    """SHA-256 sub-seed under the reserved ``"list|"`` namespace."""
    key = "list|" + "|".join(str(p) for p in (master_seed, *parts))
    return int.from_bytes(
        hashlib.sha256(key.encode("utf-8")).digest()[:8], "big"
    ) & 0x7FFF_FFFF_FFFF_FFFF


def _interior(n: int, margin: float) -> Tuple[int, int]:
    """Day indices ``[lo, hi)`` in which listings and delistings are placed."""
    lo = int(n * margin)
    return lo, max(lo + 1, int(n * (1.0 - margin)))


@dataclass
class LifecycleConfig:
    """Tunable lifecycle probabilities. Defaults of 0 -> no dynamic events."""

    ipo_probability: float = 0.0        # P(a security IPOs mid-run), per security
    delist_probability: float = 0.0     # P(a security delists mid-run), per security
    no_trade_probability: float = 0.0   # per-(security, day) no-print prob
    # IPOs / delistings are confined to the interior of the horizon (skip the
    # first / last fraction so there is some pre / post context).
    interior_margin: float = 0.1

    def __post_init__(self) -> None:
        for n in ("ipo_probability", "delist_probability", "no_trade_probability"):
            if not 0.0 <= getattr(self, n) <= 1.0:
                raise ValueError(f"{n} must be in [0, 1]")
        if not 0.0 <= self.interior_margin < 0.5:
            raise ValueError("interior_margin must be in [0, 0.5)")

    @classmethod
    def era_default(
        cls, dates: Sequence[date], interior_margin: float = 0.1,
    ) -> "LifecycleConfig":
        """Probabilities from the eras' listing and delisting rates.

        ``EraProfile.listing_rate`` and ``delisting_rate`` are annual rates per
        listed company. Each trading day of the window in which
        :func:`build_lifecycle` places events adds its era's rates times
        1/252 of a year, so a run that crosses eras uses each era's rate for
        its own days. With ``H`` the summed delisting rate, a security delists
        with probability ``1 - exp(-H)`` (a constant hazard). With ``L`` the
        summed listing rate, a security lists mid-run with probability
        ``L / (1 + L)``, which makes the expected new listings ``L`` times the
        names listed at the start. No-trade days stay at 0 here; they come
        from ``era_aware_dynamics``.
        """
        lo, hi = _interior(len(dates), interior_margin) if dates else (0, 0)
        h_list = h_delist = 0.0
        for d in dates[lo:hi]:
            era = get_era_profile(d)
            h_list += era.listing_rate / TRADING_DAYS_PER_YEAR
            h_delist += era.delisting_rate / TRADING_DAYS_PER_YEAR
        return cls(
            ipo_probability=h_list / (1.0 + h_list),
            delist_probability=1.0 - math.exp(-h_delist),
            interior_margin=interior_margin,
        )


@dataclass(frozen=True)
class LifecycleResult:
    """Schedule + mask for one universe over one date axis."""

    listing_dates: Dict[str, Optional[date]]    # ticker -> IPO date (None = pre-listed)
    delisting_dates: Dict[str, Optional[date]]  # ticker -> delist date (None = never)
    active_mask: Dict[str, List[bool]]          # ticker -> per-day printed/tradable


def build_lifecycle(
    securities: Sequence[object],
    dates: Sequence[date],
    seed: int,
    config: Optional[LifecycleConfig] = None,
) -> LifecycleResult:
    """Build a deterministic lifecycle schedule + active mask.

    Honors any pre-existing ``delisting_date`` already on a security (e.g. the
    1954-1974 regional names) rather than overriding it.
    """
    cfg = config or LifecycleConfig()
    n = len(dates)
    if n == 0:
        return LifecycleResult({}, {}, {})

    lo, hi = _interior(n, cfg.interior_margin)

    listing: Dict[str, Optional[date]] = {}
    delisting: Dict[str, Optional[date]] = {}
    mask: Dict[str, List[bool]] = {}

    for sec in securities:
        ticker = getattr(sec, "ticker")
        existing_delist = getattr(sec, "delisting_date", None)
        rng = random.Random(_seed_for(seed, "evt", ticker))

        # IPO (mid-run listing).
        list_idx: Optional[int] = None
        if cfg.ipo_probability > 0.0 and rng.random() < cfg.ipo_probability:
            list_idx = rng.randrange(lo, hi)

        # Delisting: honor an existing (regional) date, else a fresh draw.
        delist_idx: Optional[int] = None
        if existing_delist is not None:
            delist_idx = next(
                (i for i, d in enumerate(dates) if d >= existing_delist), None)
            delisting[ticker] = existing_delist
        elif cfg.delist_probability > 0.0 and rng.random() < cfg.delist_probability:
            start = (list_idx + 1) if list_idx is not None else lo
            if start < hi:
                delist_idx = rng.randrange(start, hi)
                delisting[ticker] = dates[delist_idx]
            else:
                delisting[ticker] = None
        else:
            delisting[ticker] = None

        listing[ticker] = dates[list_idx] if list_idx is not None else None

        # Per-day mask: active within [list_idx, delist_idx) and not a no-trade
        # day. One no-trade roll per day (when enabled) keeps the stream aligned.
        nt_rng = random.Random(_seed_for(seed, "nt", ticker))
        m: List[bool] = []
        for i in range(n):
            roll = nt_rng.random() if cfg.no_trade_probability > 0.0 else 1.0
            active = True
            if list_idx is not None and i < list_idx:
                active = False
            elif delist_idx is not None and i >= delist_idx:
                active = False
            elif roll < cfg.no_trade_probability:
                active = False
            m.append(active)
        mask[ticker] = m

    return LifecycleResult(
        listing_dates=listing, delisting_dates=delisting, active_mask=mask)


__all__ = ["LifecycleConfig", "LifecycleResult", "build_lifecycle"]
