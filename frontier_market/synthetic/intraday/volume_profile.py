"""
Intraday Volume Profile
=======================

Produces a per-bar volume profile across the trading day with the
characteristic U-shape (heavy at open and close, light around midday)
plus discrete auction concentrations at the open and close.

Why U-shape
-----------
Empirical EM intraday data (and major venues globally) consistently
shows a U-shaped volume curve: information uncertainty is highest at
session open and traders concentrate liquidity at close to mark
positions. The synthetic profile reproduces this shape so any
volume-aware experiment (TWAP / VWAP execution, queue-position RL,
liquidity-tier-conditioned strategies) sees realistic intraday flow.

Auction concentrations
----------------------
 specifies an Opening Auction (09:00–09:30:59, single equilibrium
print) and a Closing Auction (15:00, single print). In practice these
concentrate a meaningful fraction of daily volume:

  - Opening auction:  ~ 12 % default of full-day volume
  - Closing auction:  ~ 8 %  default of full-day volume

These fractions are configurable per :class:`VolumeProfileConfig`.
The remaining ~80 % is distributed across CONTINUOUS bars under the
U-shape weighting.

Daily volume anchor
-------------------
A per-security ``daily_volume`` is provided by the caller (typically
derived from a liquidity-tier model or the security's market cap). The
profile scales to that total. Determinism: same ``(ticker, date, seed)``
yields the same profile.

Pre-trading and post-close phases produce zero traded volume by
definition (order entry only, then corrections only). They
still emit a bar slot at the start of the phase so the bar index
aligns with ``price_path.simulate_intraday_path``.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Tuple

from .sessions import (
    SessionPhase,
    TradingDaySchedule,
    schedule_for_date,
)
from ..securities import SyntheticSecurity
from ...infrastructure.exact_sum import exact_sum


SECONDS_PER_TRADING_DAY = 6 * 3600 + 30 * 60  # 08:45 → 15:15

DEFAULT_OPENING_AUCTION_FRAC = 0.12
DEFAULT_CLOSING_AUCTION_FRAC = 0.08
DEFAULT_U_DEPTH = 0.40    # midday volume vs. session-edge baseline
DEFAULT_NOISE_CV = 0.20   # coefficient of variation for per-bar volume noise


# ---------------------------------------------------------------------------
# Configuration & data structures
# ---------------------------------------------------------------------------


@dataclass
class VolumeProfileConfig:
    """Parameters of the U-shape + auction concentration model."""

    opening_auction_fraction: float = DEFAULT_OPENING_AUCTION_FRAC
    closing_auction_fraction: float = DEFAULT_CLOSING_AUCTION_FRAC
    u_depth: float = DEFAULT_U_DEPTH
    noise_cv: float = DEFAULT_NOISE_CV

    def __post_init__(self) -> None:
        if not (0 <= self.opening_auction_fraction < 1):
            raise ValueError("opening_auction_fraction must be in [0, 1)")
        if not (0 <= self.closing_auction_fraction < 1):
            raise ValueError("closing_auction_fraction must be in [0, 1)")
        total_auction = self.opening_auction_fraction + self.closing_auction_fraction
        if total_auction >= 1.0:
            raise ValueError(
                f"opening + closing auction fractions must sum to < 1, "
                f"got {total_auction:.3f}"
            )
        if not (0 < self.u_depth <= 1):
            raise ValueError("u_depth must be in (0, 1]")
        if self.noise_cv < 0:
            raise ValueError("noise_cv must be >= 0")


@dataclass
class VolumeBar:
    """A single bar's volume."""

    timestamp: datetime
    phase: SessionPhase
    volume: float


@dataclass
class VolumeProfile:
    """Per-bar volume across one trading day for one security."""

    ticker: str
    trading_date: date
    bar_interval_seconds: float
    daily_volume_target: float
    bars: List[VolumeBar] = field(default_factory=list)

    @property
    def n_bars(self) -> int:
        return len(self.bars)

    @property
    def opening_auction_volume(self) -> float:
        for b in self.bars:
            if b.phase == SessionPhase.OPENING_AUCTION:
                return b.volume
        return 0.0

    @property
    def closing_auction_volume(self) -> float:
        for b in self.bars:
            if b.phase == SessionPhase.CLOSING_AUCTION:
                return b.volume
        return 0.0

    @property
    def continuous_volume(self) -> float:
        return exact_sum(b.volume for b in self.bars if b.phase == SessionPhase.CONTINUOUS)

    @property
    def total_volume(self) -> float:
        return exact_sum(b.volume for b in self.bars)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _seed_for(master_seed: int, ticker: str, trading_date: date) -> int:
    """Deterministic per-day RNG seed (stable across platforms)."""
    key = f"vol|{master_seed}|{ticker}|{trading_date.isoformat()}".encode("utf-8")
    digest = hashlib.sha256(key).digest()
    return int.from_bytes(digest[:8], "big", signed=False) & 0x7FFF_FFFF_FFFF_FFFF


def _enumerate_bars(
    schedule: TradingDaySchedule,
    bar_interval_seconds: float,
    trading_date: date,
) -> List[Tuple[datetime, SessionPhase]]:
    """Same enumeration contract as ``price_path._enumerate_bars`` so the
    two paths emit aligned bar indices."""
    bars: List[Tuple[datetime, SessionPhase]] = []

    def _at(t: time) -> datetime:
        return datetime.combine(trading_date, t)

    for window in schedule:
        if window.phase in (
            SessionPhase.PRE_TRADING,
            SessionPhase.POST_CLOSE_CORRECTIONS,
            SessionPhase.OPENING_AUCTION,
            SessionPhase.CLOSING_AUCTION,
        ):
            bars.append((_at(window.start), window.phase))
            continue
        # CONTINUOUS — sub-divide
        start_dt = _at(window.start)
        end_dt = _at(window.end)
        cursor = start_dt
        step = timedelta(seconds=bar_interval_seconds)
        while cursor < end_dt:
            bars.append((cursor, SessionPhase.CONTINUOUS))
            cursor += step
    return bars


def _u_shape_weights(n: int, depth: float) -> List[float]:
    """Return ``n`` non-negative U-shape weights summing to ``n``.

    Parameterized so the midday weight equals ``depth × edge_weight``.
    For ``depth = 1`` the weights are flat; for ``depth → 0`` the U is
    sharp. Internally uses ``w_k = (1 - depth) · cos²(πk/(n-1)) + depth``,
    normalized so the mean weight is 1.
    """
    if n <= 0:
        return []
    if n == 1:
        return [1.0]
    raw = [
        (1.0 - depth) * (math.cos(math.pi * k / (n - 1)) ** 2) + depth
        for k in range(n)
    ]
    s = exact_sum(raw)
    return [w * n / s for w in raw]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def make_volume_profile(
    security: SyntheticSecurity,
    trading_date: date,
    daily_volume: float,
    bar_interval_seconds: float = 60.0,
    config: Optional[VolumeProfileConfig] = None,
    seed: int = 0,
    schedule: Optional[TradingDaySchedule] = None,
) -> VolumeProfile:
    """Generate a per-bar volume profile for one security on one day.

    Parameters
    ----------
    security
        SyntheticSecurity providing the ticker.
    trading_date
        Calendar date of the simulated session.
    daily_volume
        Target total volume for the day (shares). Must be >= 0.
    bar_interval_seconds
        Granularity of the CONTINUOUS phase. Same value used by
        ``price_path.simulate_intraday_path`` so bar indices align.
    config
        U-shape and auction-concentration parameters.
    seed
        Master seed; combined with ticker and date for determinism.
    schedule
        Override the default schedule (test-only).

    Returns
    -------
    A :class:`VolumeProfile` whose total bar volume sums to
    ``daily_volume`` (within floating-point tolerance).
    """
    if daily_volume < 0:
        raise ValueError(f"daily_volume must be >= 0, got {daily_volume}")
    if bar_interval_seconds <= 0:
        raise ValueError(f"bar_interval_seconds must be > 0, got {bar_interval_seconds}")

    cfg = config or VolumeProfileConfig()
    sched = schedule or schedule_for_date(trading_date)
    rng = random.Random(_seed_for(seed, security.ticker, trading_date))

    enumerated = _enumerate_bars(sched, bar_interval_seconds, trading_date)
    n_continuous = sum(1 for _, ph in enumerated if ph == SessionPhase.CONTINUOUS)

    if n_continuous > 0:
        open_vol = daily_volume * cfg.opening_auction_fraction
        close_vol = daily_volume * cfg.closing_auction_fraction
        continuous_vol = daily_volume - open_vol - close_vol
    else:
        # Auction-only day (call-over / OTC era — no continuous window): the
        # whole day's volume clears in the discrete calls. Split across the
        # opening / closing calls by their relative configured fractions so the
        # per-day total still equals daily_volume.
        of, cf = cfg.opening_auction_fraction, cfg.closing_auction_fraction
        tot = of + cf
        if tot > 0:
            open_vol = daily_volume * of / tot
            close_vol = daily_volume * cf / tot
        else:
            open_vol, close_vol = daily_volume, 0.0
        continuous_vol = 0.0

    if n_continuous > 0 and continuous_vol > 0:
        weights = _u_shape_weights(n_continuous, cfg.u_depth)
        # Add lognormal multiplicative noise per bar, then renormalize so
        # continuous_vol total is preserved exactly.
        noisy: List[float] = []
        for w in weights:
            mult = math.exp(rng.gauss(-0.5 * cfg.noise_cv ** 2, cfg.noise_cv))
            noisy.append(max(0.0, w * mult))
        noise_sum = exact_sum(noisy)
        if noise_sum > 0:
            scale = continuous_vol / noise_sum
            cont_vols = [v * scale for v in noisy]
        else:  # all-zero edge case — fall back to uniform
            cont_vols = [continuous_vol / n_continuous] * n_continuous
    else:
        cont_vols = [0.0] * n_continuous

    cont_iter = iter(cont_vols)
    bars: List[VolumeBar] = []
    for ts, phase in enumerated:
        if phase == SessionPhase.OPENING_AUCTION:
            bars.append(VolumeBar(timestamp=ts, phase=phase, volume=open_vol))
        elif phase == SessionPhase.CLOSING_AUCTION:
            bars.append(VolumeBar(timestamp=ts, phase=phase, volume=close_vol))
        elif phase == SessionPhase.CONTINUOUS:
            bars.append(VolumeBar(timestamp=ts, phase=phase, volume=next(cont_iter)))
        else:  # PRE_TRADING / POST_CLOSE_CORRECTIONS — no traded volume
            bars.append(VolumeBar(timestamp=ts, phase=phase, volume=0.0))

    return VolumeProfile(
        ticker=security.ticker,
        trading_date=trading_date,
        bar_interval_seconds=bar_interval_seconds,
        daily_volume_target=daily_volume,
        bars=bars,
    )
