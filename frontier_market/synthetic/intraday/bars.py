"""
Intraday OHLCV Bars + Auction Prints + Daily Aggregation
=========================================================

Combines a :class:`PricePath` and a :class:`VolumeProfile` into
canonical per-bar OHLCV records, computes the opening / closing
auction prints, and aggregates per-bar OHLCV up
to the daily summary that downstream code (and the daily aggregator
in :mod:`prices`) consumes.

Per-bar OHLCV
-------------
At sub-minute granularity each bar is a single sample of the GBM
process; modeling separate O / H / L sub-bar movement would require
sub-bar tick simulation. For now O = C = mid; H and L equal the mid
(point sample). Volume is the bar's profile volume. This gives
realistic *daily* OHLC after aggregation (H = max of intraday mids,
L = min, etc.) without overspecifying intraday sub-bar dynamics.

Opening auction
--------------------------
The Maximum Volume Algorithm:

    "Equilibrium price = the price at which the greatest number of
    securities are matched, constrained within ±10% of previous
    session's VWAP."

The synthetic market does not simulate the accumulating-orders
phase explicitly; we emit a single auction print using the price
path's opening-auction-bar mid, then enforce the day's limit (±10 %;
15 % in the call-over eras; none in an issuer's announcement session) against
the previous session's VWAP. Volume for the auction = the volume
profile's opening-auction allocation (~12 % of daily by default).

Closing auction
-------------------------
Closing print mid carries from the last continuous bar. Closing VWAP
is computed from the realized continuous-trading prints + the
opening / closing auction prints, weighted by their volumes.
floor: VWAP only updates if cumulative volume ≥ 100 shares; below
that, the previous session's VWAP carries forward.

Aggregation
-----------
``aggregate_to_daily`` collapses a list of :class:`IntradayBar` into
a single :class:`OHLCVBar` per the existing
``frontier_market.synthetic.prices.OHLCVBar`` shape so callers can
plug intraday-aggregated daily output straight into the existing
daily APIs.

``aggregate_bars(bars, target_minutes)`` re-samples per-bar OHLCV to
a coarser interval (e.g. 5-min from 1-min) by walking continuous bars
in fixed-size groups and computing the standard OHLCV roll-up.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import List, Optional

from ...core.regulatory.era_profile import normal_board_limit_on
from .price_path import PricePath
from .sessions import SessionPhase
from .volume_profile import VolumeProfile
from ..prices import OHLCVBar
from ...infrastructure.exact_sum import exact_sum

# ---------------------------------------------------------------------------
# Intra-bar range
# ---------------------------------------------------------------------------
#
# Methodology. For a driftless Brownian price observed over one bar, the
# expected log range is
#
#     E[ln(H / L)] = sigma_bar * sqrt(8 / pi)  ~=  1.596 * sigma_bar
#
# the same relationship that underpins the Parkinson (1980) high-low volatility
# estimator, ``sigma^2 = (1 / (4 ln 2)) * E[(ln(H/L))^2]`` -- Parkinson, "The
# extreme value method for estimating the variance of the rate of return",
# Journal of Business 53(1) 61-65. The bar's own conditional volatility is
# estimated from the path's realized per-bar returns, so a quiet bar gets a
# narrow range and a violent one a wide range without any extra parameter.
#
# Why this exists. Without it a continuous bar would be emitted with
# ``open = high = low = close = mid``: every intraday high would equal every
# intraday low, and anything reading a range off this stream -- a Parkinson
# estimator, a stop-loss, an intraday order book -- would see a market that
# never moves within a bar. Auction bars keep zero range: a single-price
# auction print is one price.
_RANGE_TO_SIGMA = math.sqrt(8.0 / math.pi)

#: Floor on the estimated per-bar sigma, as a fraction of price, so a path that
#: happens to be flat over the sample still produces a non-degenerate range
#: rather than a zero range.
_MIN_BAR_SIGMA = 1e-5

#: Absolute price floor, matching the daily generator's. A bar's low may not be
#: pushed to zero or below by the range draw.
_MIN_PRICE = 0.01


def _unit_draw(ticker: str, timestamp: datetime, salt: str) -> float:
    """A deterministic pseudo-uniform in [0, 1) for one bar.

    Algorithm / data structure. ``build_intraday_bars`` is handed no
    RNG, and giving it one would be worse than this: drawing from a shared
    stream makes bar construction order-dependent and can desynchronize a
    replay, which is the property the whole synthetic layer is built to
    guarantee. An md5 over ``ticker|timestamp|salt`` sliced to 8 hex digits is
    the same trick ``participants.behaviors.base.personality`` uses for
    per-seat draws: stable across runs and processes, independent per bar, and
    consuming nothing. md5 is a hash here, not a security primitive.
    """
    digest = hashlib.md5(
        f"{ticker}|{timestamp.isoformat()}|{salt}".encode("utf-8")
    ).hexdigest()
    return int(digest[:8], 16) / float(0xFFFFFFFF)


# Reuse Normal Board limit for the auction clamp.
NORMAL_BOARD_LIMIT_PCT = 0.10
VWAP_MIN_VOLUME = 100 #


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class IntradayBar:
    """One per-bar OHLCV record with phase + auction flag."""

    timestamp: datetime
    phase: SessionPhase
    open: float
    high: float
    low: float
    close: float
    volume: float
    is_auction: bool = False

    @property
    def vwap_contribution(self) -> float:
        """Price × volume contribution toward session VWAP."""
        return self.close * self.volume


@dataclass
class IntradayBarStream:
    """Aligned per-bar OHLCV stream for one security on one day."""

    ticker: str
    trading_date: date
    bar_interval_seconds: float
    bars: List[IntradayBar] = field(default_factory=list)

    @property
    def n_bars(self) -> int:
        return len(self.bars)

    def session_vwap(self) -> float:
        """cumulative VWAP across the session.

        Returns 0.0 if no traded volume (caller should carry forward
        previous session's VWAP).
        """
        total_pv = exact_sum(b.vwap_contribution for b in self.bars if b.volume > 0)
        total_v = exact_sum(b.volume for b in self.bars if b.volume > 0)
        if total_v < VWAP_MIN_VOLUME:
            return 0.0
        return total_pv / total_v


# ---------------------------------------------------------------------------
# Auction prints
# ---------------------------------------------------------------------------


def opening_auction_print(
    raw_mid: float,
    auction_volume: float,
    previous_session_vwap: float,
    limit_pct: float = NORMAL_BOARD_LIMIT_PCT,
) -> tuple[float, float]:
    """ Maximum Volume Algorithm — synthetic shortcut.

    Returns (equilibrium_price, volume). The price is ``raw_mid``
    clamped to ±``limit_pct`` of ``previous_session_vwap``. If the
    previous VWAP is unknown / zero, the raw mid is used unclamped.
    """
    if previous_session_vwap <= 0:
        return raw_mid, auction_volume
    upper = previous_session_vwap * (1.0 + limit_pct)
    lower = previous_session_vwap * (1.0 - limit_pct)
    return max(lower, min(upper, raw_mid)), auction_volume


def closing_auction_print(
    raw_mid: float,
    auction_volume: float,
    previous_close: float,
    limit_pct: float = NORMAL_BOARD_LIMIT_PCT,
) -> tuple[float, float]:
    """Closing auction print, clamped to the daily ±limit_pct band
    relative to the previous-session close ( Normal Board).
    """
    if previous_close <= 0:
        return raw_mid, auction_volume
    upper = previous_close * (1.0 + limit_pct)
    lower = previous_close * (1.0 - limit_pct)
    return max(lower, min(upper, raw_mid)), auction_volume


# ---------------------------------------------------------------------------
# Combine path + volume into OHLCV bars
# ---------------------------------------------------------------------------


def build_intraday_bars(
    price_path: PricePath,
    volume_profile: VolumeProfile,
    previous_close: float,
    previous_session_vwap: float = 0.0,
    limit_pct: Optional[float] = None,
    price_limit_applies: bool = True,
) -> IntradayBarStream:
    """Merge a :class:`PricePath` + :class:`VolumeProfile` into a per-bar
    OHLCV stream with rule-grounded auction prints.

    Auction bars use ``opening_auction_print`` / ``closing_auction_print``
    to clamp the auction equilibrium; their volume comes from the volume
    profile's auction allocation. Continuous bars use the path mid for
    O = H = L = C and the profile volume.

    Pre-trading and post-close-corrections bars are emitted with zero
    volume and the carry-forward mid (no actual trading occurs there
    ).

    ``limit_pct`` is the auctions' band; ``None`` takes the normal board's
    limit on the path's trading date (15 % in the call-over eras). With
    ``price_limit_applies=False`` (an issuer's announcement session, Rule
    5.10.5(i)) the auctions print the path's mid unclamped, as the path does.
    """
    if price_path.n_bars != volume_profile.n_bars:
        raise ValueError(
            f"price_path / volume_profile bar count mismatch: "
            f"{price_path.n_bars} vs {volume_profile.n_bars}"
        )
    if price_path.ticker != volume_profile.ticker:
        raise ValueError(
            f"ticker mismatch: path={price_path.ticker!r} vol={volume_profile.ticker!r}"
        )
    if previous_close <= 0:
        raise ValueError(f"previous_close must be > 0, got {previous_close}")

    bars: List[IntradayBar] = []
    band = (
        limit_pct if limit_pct is not None
        else normal_board_limit_on(price_path.trading_date)
    )

    # Per-bar conditional volatility, estimated once from the path's own
    # realized returns and used to scale every continuous bar's range. Taken
    # from the path rather than from a config so the range tracks whatever
    # volatility the path actually produced, including its GARCH regime.
    _rets = [
        pb.realized_return
        for pb in price_path.bars
        if pb.phase == SessionPhase.CONTINUOUS
    ]
    if len(_rets) >= 2:
        _mean = exact_sum(_rets) / len(_rets)
        _var = exact_sum((r - _mean) ** 2 for r in _rets) / len(_rets)
        sigma_bar = max(math.sqrt(_var), _MIN_BAR_SIGMA)
    else:
        sigma_bar = _MIN_BAR_SIGMA

    for pb, vb in zip(price_path.bars, volume_profile.bars):
        if pb.timestamp != vb.timestamp or pb.phase != vb.phase:
            raise ValueError(
                f"path/volume bar misalignment at {pb.timestamp}: "
                f"phases {pb.phase} vs {vb.phase}"
            )

        if pb.phase == SessionPhase.OPENING_AUCTION:
            price, vol = (
                opening_auction_print(
                    raw_mid=pb.mid,
                    auction_volume=vb.volume,
                    previous_session_vwap=previous_session_vwap or previous_close,
                    limit_pct=band,
                )
                if price_limit_applies else (pb.mid, vb.volume)
            )
            bars.append(IntradayBar(
                timestamp=pb.timestamp, phase=pb.phase,
                open=price, high=price, low=price, close=price,
                volume=vol, is_auction=True,
            ))
        elif pb.phase == SessionPhase.CLOSING_AUCTION:
            price, vol = (
                closing_auction_print(
                    raw_mid=pb.mid,
                    auction_volume=vb.volume,
                    previous_close=previous_close,
                    limit_pct=band,
                )
                if price_limit_applies else (pb.mid, vb.volume)
            )
            bars.append(IntradayBar(
                timestamp=pb.timestamp, phase=pb.phase,
                open=price, high=price, low=price, close=price,
                volume=vol, is_auction=True,
            ))
        else:
            # CONTINUOUS / PRE_TRADING / POST_CLOSE_CORRECTIONS
            #
            # A bar that traded gets a real high/low bracket around its mid
            # (see ``_RANGE_TO_SIGMA``); a bar with no volume is a
            # carry-forward quote, not a traded range, so it stays flat.
            if vb.volume > 0 and sigma_bar > 0:
                half = 0.5 * _RANGE_TO_SIGMA * sigma_bar * pb.mid
                up = half * (0.5 + _unit_draw(price_path.ticker, pb.timestamp, "h"))
                down = half * (0.5 + _unit_draw(price_path.ticker, pb.timestamp, "l"))
                high = pb.mid + up
                low = max(_MIN_PRICE, pb.mid - down)
            else:
                high = low = pb.mid
            bars.append(IntradayBar(
                timestamp=pb.timestamp, phase=pb.phase,
                open=pb.mid, high=high, low=low, close=pb.mid,
                volume=vb.volume, is_auction=False,
            ))

    return IntradayBarStream(
        ticker=price_path.ticker,
        trading_date=price_path.trading_date,
        bar_interval_seconds=price_path.bar_interval_seconds,
        bars=bars,
    )


# ---------------------------------------------------------------------------
# Daily aggregation
# ---------------------------------------------------------------------------


def aggregate_to_daily(stream: IntradayBarStream) -> OHLCVBar:
    """Collapse the day's per-bar OHLCV into a single daily ``OHLCVBar``.

    - **Open**: opening-auction print if present, else first continuous bar.
    - **Close**: closing-auction print if present, else last continuous bar.
    - **High** / **Low**: max / min over all bars with positive volume
      (so pre-trading / post-close zero-volume placeholders don't
      contaminate the range).
    - **Volume**: sum across all bars.
    """
    if not stream.bars:
        raise ValueError("Cannot aggregate an empty stream")

    open_bar = next(
        (b for b in stream.bars if b.phase == SessionPhase.OPENING_AUCTION),
        next((b for b in stream.bars if b.phase == SessionPhase.CONTINUOUS), stream.bars[0]),
    )
    close_bar = next(
        (b for b in reversed(stream.bars) if b.phase == SessionPhase.CLOSING_AUCTION),
        next(
            (b for b in reversed(stream.bars) if b.phase == SessionPhase.CONTINUOUS),
            stream.bars[-1],
        ),
    )
    traded_bars = [b for b in stream.bars if b.volume > 0]
    if traded_bars:
        high = max(b.high for b in traded_bars)
        low = min(b.low for b in traded_bars)
    else:
        high = max(b.high for b in stream.bars)
        low = min(b.low for b in stream.bars)
    volume = exact_sum(b.volume for b in stream.bars)

    return OHLCVBar(
        ticker=stream.ticker,
        date=stream.trading_date,
        open=open_bar.open,
        high=high,
        low=low,
        close=close_bar.close,
        volume=volume,
    )


# ---------------------------------------------------------------------------
# Re-aggregation to coarser intervals
# ---------------------------------------------------------------------------


def aggregate_bars(
    stream: IntradayBarStream,
    target_minutes: int,
) -> List[IntradayBar]:
    """Re-sample CONTINUOUS bars to a coarser interval (e.g. 1-min → 5-min).

    Auction and pre-/post-trading bars pass through unchanged. Only
    CONTINUOUS bars are grouped: each group of ``target_minutes ×
    60 / bar_interval_seconds`` consecutive continuous bars becomes
    one aggregated bar.

    Raises ValueError if ``target_minutes`` doesn't evenly divide the
    continuous-trading-window or doesn't cleanly multiply
    ``bar_interval_seconds``.
    """
    if target_minutes <= 0:
        raise ValueError("target_minutes must be > 0")
    target_secs = target_minutes * 60
    if stream.bar_interval_seconds <= 0:
        raise ValueError("source bar_interval_seconds must be > 0")
    if target_secs % stream.bar_interval_seconds != 0:
        raise ValueError(
            f"target_minutes ({target_minutes}) does not align with source "
            f"bar_interval_seconds ({stream.bar_interval_seconds})"
        )
    group_size = int(target_secs / stream.bar_interval_seconds)
    if group_size < 1:
        raise ValueError("group_size must be >= 1 — target finer than source")

    out: List[IntradayBar] = []
    cont_buffer: List[IntradayBar] = []

    def _flush_continuous() -> None:
        if not cont_buffer:
            return
        for i in range(0, len(cont_buffer), group_size):
            chunk = cont_buffer[i : i + group_size]
            if not chunk:
                continue
            out.append(IntradayBar(
                timestamp=chunk[0].timestamp,
                phase=SessionPhase.CONTINUOUS,
                open=chunk[0].open,
                high=max(b.high for b in chunk),
                low=min(b.low for b in chunk),
                close=chunk[-1].close,
                volume=exact_sum(b.volume for b in chunk),
                is_auction=False,
            ))
        cont_buffer.clear()

    for b in stream.bars:
        if b.phase == SessionPhase.CONTINUOUS:
            cont_buffer.append(b)
        else:
            _flush_continuous()
            out.append(b)
    _flush_continuous()

    return out
