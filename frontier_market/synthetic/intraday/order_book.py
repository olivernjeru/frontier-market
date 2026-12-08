"""
Per-Bar Synthetic L2 Order Book
===============================

Generates a full Level-2 order-book snapshot per bar, aligned with
:mod:`price_path` mids and :mod:`volume_profile` sizes. Per the
locked design (Q2 = a, gold standard), top-N levels each side are
materialized so any queue-position experiment has the data to model
fill probability, queue priority, and market-impact response.

Snapshot model
--------------
For each bar, given the mid price ``m_k`` and the bar's expected
volume ``v_k``:

  half-spread (FMU) = max(tick_at(m_k), spread_bps × m_k / 10_000)
  best_bid          = round_to_tick(m_k − half-spread)
  best_ask          = round_to_tick(m_k + half-spread)

Depth distribution at level ``ℓ ∈ {0, 1, …, n_levels − 1}``:

  weight_ℓ          = depth_decay ^ ℓ
  total_weight      = Σ weight_ℓ
  size at ℓ (per side) = (v_k / 2) · scale_factor · weight_ℓ / total_weight

``scale_factor`` calibrates "expected volume per bar" to "size resting
on the book at the snapshot instant"; default 5.0 reflects the order
book holding ~5× the per-bar trade volume in resting interest, which
matches loose empirical EM observations.

Rule grounding
------------
- Tick-snap on every quoted price.
- Best bid / ask never violate the daily ±10 % Normal Board (or ±5 %
  recovery board) circuit-breaker band relative to ``previous_close``
  ; the depth ladder is truncated at the band edge if
  ``n_levels`` would otherwise overflow.
- Pre-trading and post-close-corrections phases produce *empty* books
  by default, since matching does not occur. Callers may
  optionally request "accumulating" pre-trading books for visualization
  by passing ``include_pre_trading_book=True``.
- Auction phases publish a single snapshot of the resting book
  immediately after the auction print.

Determinism
-----------
Same ``(security, date, seed)`` triple yields the same per-bar L2
ladder, modulo a small per-bar randomization of the depth distribution
(seeded from the same hash chain as price_path / volume_profile).
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from ...core.regulatory.era_profile import normal_board_limit_on
from ...core.regulatory.tick_sizes import TickSizeRules
from .price_path import PricePath
from .sessions import SessionPhase
from .volume_profile import VolumeProfile
from ...infrastructure.exact_sum import exact_sum


# ---------------------------------------------------------------------------
# Calibration constants
# ---------------------------------------------------------------------------

DEFAULT_N_LEVELS = 5            # top-5 each side (gold standard for queue RL)
DEFAULT_SPREAD_BPS = 50.0       # 50 bps half-spread baseline (frontier-market)
DEFAULT_DEPTH_DECAY = 0.6       # exponential decay from BBO outward
DEFAULT_BOOK_SCALE = 5.0        # resting size = 5× per-bar trade volume
DEFAULT_DEPTH_NOISE_CV = 0.10   # bar-level noise on per-level sizes


# ---------------------------------------------------------------------------
# Configuration & data structures
# ---------------------------------------------------------------------------


@dataclass
class OrderBookConfig:
    """Tunable parameters for the synthetic L2 book."""

    n_levels: int = DEFAULT_N_LEVELS
    spread_bps: float = DEFAULT_SPREAD_BPS
    depth_decay: float = DEFAULT_DEPTH_DECAY
    book_scale: float = DEFAULT_BOOK_SCALE
    depth_noise_cv: float = DEFAULT_DEPTH_NOISE_CV
    #: The book's band; ``None`` takes the normal board's limit on the trading
    #: date (15 % in the call-over eras, 10 % after).
    board_limit_pct: Optional[float] = None
    include_pre_trading_book: bool = False

    def __post_init__(self) -> None:
        if self.n_levels < 1:
            raise ValueError("n_levels must be >= 1")
        if self.spread_bps <= 0:
            raise ValueError("spread_bps must be > 0")
        if not (0 < self.depth_decay <= 1):
            raise ValueError("depth_decay must be in (0, 1]")
        if self.book_scale <= 0:
            raise ValueError("book_scale must be > 0")
        if self.depth_noise_cv < 0:
            raise ValueError("depth_noise_cv must be >= 0")
        if self.board_limit_pct is not None and not (0 < self.board_limit_pct < 1):
            raise ValueError("board_limit_pct must be in (0, 1)")


@dataclass
class BookLevel:
    """One side-level of an L2 snapshot."""

    price: float
    size: float


@dataclass
class L2Snapshot:
    """Full L2 snapshot at one bar."""

    timestamp: datetime
    phase: SessionPhase
    mid: float
    bids: List[BookLevel]    # best-bid first, then descending price
    asks: List[BookLevel]    # best-ask first, then ascending price

    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Optional[float]:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def total_bid_size(self) -> float:
        return exact_sum(l.size for l in self.bids)

    @property
    def total_ask_size(self) -> float:
        return exact_sum(l.size for l in self.asks)


@dataclass
class L2BookStream:
    """A trading-day-long sequence of per-bar L2 snapshots for one security."""

    ticker: str
    snapshots: List[L2Snapshot] = field(default_factory=list)

    @property
    def n_snapshots(self) -> int:
        return len(self.snapshots)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _seed_for(master_seed: int, ticker: str, ts: datetime) -> int:
    """Per-bar deterministic seed (stable across platforms)."""
    key = f"book|{master_seed}|{ticker}|{ts.isoformat()}".encode("utf-8")
    digest = hashlib.sha256(key).digest()
    return int.from_bytes(digest[:8], "big", signed=False) & 0x7FFF_FFFF_FFFF_FFFF


def _build_one_side_ladder(
    starting_price: float,
    direction: int,                # -1 for bids (descending), +1 for asks (ascending)
    bar_volume_per_side: float,
    cfg: OrderBookConfig,
    tick_rules: TickSizeRules,
    band_lower: float,
    band_upper: float,
    rng: random.Random,
) -> List[BookLevel]:
    """Build the ladder away from BBO using exponential-decay sizing."""
    raw_weights = [cfg.depth_decay ** lvl for lvl in range(cfg.n_levels)]
    total_w = exact_sum(raw_weights)
    base_sizes = [
        bar_volume_per_side * cfg.book_scale * (w / total_w) for w in raw_weights
    ]
    # Add per-level lognormal noise; renormalize to preserve total resting size
    noisy = [
        s * math.exp(rng.gauss(-0.5 * cfg.depth_noise_cv ** 2, cfg.depth_noise_cv))
        for s in base_sizes
    ]
    if exact_sum(noisy) > 0:
        scale = exact_sum(base_sizes) / exact_sum(noisy)
        sizes = [s * scale for s in noisy]
    else:
        sizes = base_sizes

    levels: List[BookLevel] = []
    cursor = starting_price
    for lvl, sz in enumerate(sizes):
        # Step price by one tick at the *current* tick band
        tick = tick_rules.get_tick_size(cursor)
        if lvl > 0:
            cursor = cursor + direction * tick
        snapped = tick_rules.round_to_tick(cursor)
        # Honor the daily circuit-breaker band: stop adding levels that
        # would quote outside the band.
        if direction < 0 and snapped < band_lower:
            break
        if direction > 0 and snapped > band_upper:
            break
        levels.append(BookLevel(price=snapped, size=sz))
    return levels


def _empty_snapshot(ts: datetime, phase: SessionPhase, mid: float) -> L2Snapshot:
    return L2Snapshot(timestamp=ts, phase=phase, mid=mid, bids=[], asks=[])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate_l2_snapshots(
    ticker: str,
    price_path: PricePath,
    volume_profile: VolumeProfile,
    previous_close: float,
    config: Optional[OrderBookConfig] = None,
    seed: int = 0,
    tick_rules: Optional[TickSizeRules] = None,
) -> L2BookStream:
    """Build per-bar L2 snapshots that align with the supplied path and
    volume profile.

    Parameters
    ----------
    ticker
        Synthetic security ticker (must match ``price_path.ticker``).
    price_path
        Already-simulated :class:`PricePath` (per-bar mids).
    volume_profile
        Already-simulated :class:`VolumeProfile` (per-bar sizes).
    previous_close
        Previous-session close — anchors the daily circuit-breaker band
        used to truncate the depth ladder if it would overflow.
    config
        :class:`OrderBookConfig` with spread / depth / level parameters.
    seed
        Master seed; the per-bar RNG state is derived from this and the
        bar timestamp so each bar's depth noise is stable.
    tick_rules
        Override the tick-size rule set (test-only). By default the tick table
        of the path's trading date (the floor's before 11 September 2006).

    Returns
    -------
    :class:`L2BookStream` containing one snapshot per input bar. Bar
    indices, timestamps, and phases align 1:1 with the inputs.
    """
    if price_path.ticker != ticker:
        raise ValueError(
            f"ticker mismatch: requested {ticker!r}, price_path is {price_path.ticker!r}"
        )
    if price_path.n_bars != volume_profile.n_bars:
        raise ValueError(
            f"price_path / volume_profile bar count mismatch: "
            f"{price_path.n_bars} vs {volume_profile.n_bars}"
        )
    if previous_close <= 0:
        raise ValueError(f"previous_close must be > 0, got {previous_close}")

    cfg = config or OrderBookConfig()
    tr = tick_rules or TickSizeRules(on=price_path.trading_date)
    limit_pct = (
        cfg.board_limit_pct if cfg.board_limit_pct is not None
        else normal_board_limit_on(price_path.trading_date)
    )
    band_upper = previous_close * (1.0 + limit_pct)
    band_lower = previous_close * (1.0 - limit_pct)

    snapshots: List[L2Snapshot] = []

    for pb, vb in zip(price_path.bars, volume_profile.bars):
        if pb.timestamp != vb.timestamp or pb.phase != vb.phase:
            raise ValueError(
                f"path/volume bar misalignment at {pb.timestamp}: "
                f"phases {pb.phase} vs {vb.phase}"
            )

        # Phase-specific gating
        if pb.phase == SessionPhase.PRE_TRADING and not cfg.include_pre_trading_book:
            snapshots.append(_empty_snapshot(pb.timestamp, pb.phase, pb.mid))
            continue
        if pb.phase == SessionPhase.POST_CLOSE_CORRECTIONS:
            snapshots.append(_empty_snapshot(pb.timestamp, pb.phase, pb.mid))
            continue

        rng = random.Random(_seed_for(seed, ticker, pb.timestamp))

        # Half-spread = max(tick_at_mid, spread_bps × mid / 10_000)
        tick = tr.get_tick_size(pb.mid)
        bps_half = cfg.spread_bps * pb.mid / 10_000.0
        half_spread = max(tick, bps_half)

        best_bid_raw = pb.mid - half_spread
        best_ask_raw = pb.mid + half_spread
        best_bid = tr.round_to_tick(best_bid_raw)
        best_ask = tr.round_to_tick(best_ask_raw)

        # Ensure at least one tick gap if rounding pushed them together
        if best_ask <= best_bid:
            best_ask = tr.round_to_tick(best_bid + tr.get_tick_size(best_bid))

        # Volume per side: half the bar's expected volume per side
        # (auction bars hold the auction print volume, which is a
        # reasonable proxy for resting size at the auction snapshot).
        per_side_volume = max(0.0, vb.volume) / 2.0

        bids = _build_one_side_ladder(
            starting_price=best_bid,
            direction=-1,
            bar_volume_per_side=per_side_volume,
            cfg=cfg,
            tick_rules=tr,
            band_lower=band_lower,
            band_upper=band_upper,
            rng=rng,
        )
        asks = _build_one_side_ladder(
            starting_price=best_ask,
            direction=+1,
            bar_volume_per_side=per_side_volume,
            cfg=cfg,
            tick_rules=tr,
            band_lower=band_lower,
            band_upper=band_upper,
            rng=rng,
        )

        snapshots.append(
            L2Snapshot(
                timestamp=pb.timestamp,
                phase=pb.phase,
                mid=pb.mid,
                bids=bids,
                asks=asks,
            )
        )

    return L2BookStream(ticker=ticker, snapshots=snapshots)
