"""
Per-Bar True-Price Simulation
=============================

Free-running stochastic intraday price path. Daily OHLC emerges as the
aggregate of these bars (option A, intraday-up).

Model
-----
Geometric Brownian Motion in log-returns, with mean reversion to a slow
drift, plus a GARCH(1,1)-flavored volatility-clustering process. Each
per-bar move is clamped to the rule-grounded board-level circuit-breaker
band relative to the previous *daily* close:

    Normal Board: ±10 %
    Recovery board: ±5 %

Per-bar mid-prices are tick-snapped to the tick-size grid.

Process
-------
Let ``s_k`` denote the (log) mid-price at bar ``k`` and ``Δt`` the bar
interval as a fraction of one trading day.

    σ_k² = ω + α · ε_{k-1}² + β · σ_{k-1}²        (GARCH(1,1))
    ε_k  ~ N(0, 1)
    s_k  = s_{k-1} + (μ - σ_k²/2) · Δt + σ_k · √Δt · ε_k
    mid_k = exp(s_k)
    mid_k ← clip(mid_k, prev_close × (1 - L), prev_close × (1 + L))
    mid_k ← tick_round(mid_k)

where ``μ`` is the per-bar drift and ``L`` is the board limit.

Free-running, not anchored: the same security's daily close in the
intraday-up path will *not* equal the daily-only path's close for the
same seed. The two paths share calibration parameters (annual drift,
annual vol) but are different processes at different resolutions.

Era awareness
-------------
Volatility scaling can be tuned per-era. A pre-2014 era (broker-driven
informal liquidity, + Timeline) typically warrants a higher
``annual_vol`` since the bid-ask was wider; this is left to the caller
via :class:`PricePathConfig`.

Session integration
-------------------
- During PRE_TRADING and POST_CLOSE_CORRECTIONS: no GBM evolution; mid
  price is set to the previous bar's close. Auction phases produce
  single prints handled in :mod:`bars`, not here.
- During CONTINUOUS: full GBM evolution with circuit-breaker clamping.
- During OPENING_AUCTION / CLOSING_AUCTION: this module emits a single
  bar holding the auction equilibrium price (computed by callers). The
  GBM process is not advanced inside the auction interval — it picks
  back up at the start of the next continuous bar.

Determinism
-----------
Same ``(security, date, seed)`` triple yields the same path. The seed
is the master generator seed combined with the security ticker hash
and the date, so different securities and different days are
independent draws.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import List, Optional, Tuple

from ...core.regulatory.era_profile import normal_board_limit_on
from ...core.regulatory.tick_sizes import TickSizeRules
from ...core.regulatory.timeline import Timeline, get_timeline
from .sessions import (
    SESSION_SCHEDULE_CONTINUOUS,
    SessionPhase,
    TradingDaySchedule,
    schedule_for_date,
)
from ..securities import SyntheticSecurity


# ---------------------------------------------------------------------------
# Calibration constants (annual)
# ---------------------------------------------------------------------------

TRADING_DAYS_PER_YEAR = 252
SECONDS_PER_TRADING_DAY = 6 * 3600 + 30 * 60  # 08:45 → 15:15

DEFAULT_ANNUAL_DRIFT = 0.05         # 5 % expected
DEFAULT_ANNUAL_VOL = 0.18           # 18 % per year baseline
DEFAULT_GARCH_ALPHA = 0.08          # ARCH coefficient
DEFAULT_GARCH_BETA = 0.90           # GARCH coefficient (persistence)

# Board limits
#: The current rule's normal-board limit (Rule 5.10.1). Paths take the era's
#: limit by date (``normal_board_limit_on``); this names today's value.
NORMAL_BOARD_LIMIT_PCT = 0.10
RECOVERY_BOARD_LIMIT_PCT = 0.05


# ---------------------------------------------------------------------------
# Configuration & data structures
# ---------------------------------------------------------------------------


@dataclass
class PricePathConfig:
    """Tunable parameters for the per-bar price simulation.

    Defaults reflect a typical emerging-market large-cap. Pre-2014 / smaller-
    cap experiments should pass a higher ``annual_vol`` to reflect wider
    spreads and thinner liquidity.
    """

    annual_drift: float = DEFAULT_ANNUAL_DRIFT
    annual_vol: float = DEFAULT_ANNUAL_VOL
    garch_alpha: float = DEFAULT_GARCH_ALPHA
    garch_beta: float = DEFAULT_GARCH_BETA
    #: The normal board's daily limit; ``None`` takes the era's on the trading
    #: date (15 % in the call-over eras, 10 % after).
    board_limit_pct: Optional[float] = None

    def __post_init__(self) -> None:
        if self.annual_vol <= 0:
            raise ValueError("annual_vol must be positive")
        if not (0 <= self.garch_alpha < 1):
            raise ValueError("garch_alpha must be in [0, 1)")
        if not (0 <= self.garch_beta < 1):
            raise ValueError("garch_beta must be in [0, 1)")
        if self.garch_alpha + self.garch_beta >= 1.0:
            # Non-stationary GARCH is allowed but warns on high persistence;
            # we enforce strict stationarity here.
            raise ValueError(
                f"garch_alpha + garch_beta must be < 1 for stationarity, "
                f"got {self.garch_alpha + self.garch_beta:.4f}"
            )
        if self.board_limit_pct is not None and not (0 < self.board_limit_pct < 1):
            raise ValueError("board_limit_pct must be in (0, 1)")


@dataclass
class PathBar:
    """A single intraday bar along the price path."""

    timestamp: datetime
    phase: SessionPhase
    mid: float
    realized_return: float  # log-return from previous bar


@dataclass
class PricePath:
    """A full trading-day per-bar mid-price stream for one security."""

    ticker: str
    trading_date: date
    bar_interval_seconds: float
    bars: List[PathBar] = field(default_factory=list)

    @property
    def n_bars(self) -> int:
        return len(self.bars)

    def closes(self) -> List[float]:
        """Mid-price at each bar — convenient for aggregation downstream."""
        return [b.mid for b in self.bars]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _seed_for(master_seed: int, ticker: str, trading_date: date) -> int:
    """Combine master_seed with ticker and date for stable per-day RNG state.

    Uses SHA-256 for stable cross-platform hashing — Python's built-in
    ``hash()`` is salted per process and would break determinism.
    """
    key = f"{master_seed}|{ticker}|{trading_date.isoformat()}".encode("utf-8")
    digest = hashlib.sha256(key).digest()
    return int.from_bytes(digest[:8], "big", signed=False) & 0x7FFF_FFFF_FFFF_FFFF


def _enumerate_bars(
    schedule: TradingDaySchedule,
    bar_interval_seconds: float,
    trading_date: date,
) -> List[Tuple[datetime, SessionPhase]]:
    """Walk the schedule and emit (timestamp, phase) pairs at bar_interval_seconds.

    Pre-trading and post-close phases yield one representative bar each
    (the start of the phase) since no continuous price evolution occurs
    in them. Continuous trading is sub-divided at ``bar_interval_seconds``.
    Auction phases yield one bar each at the auction time.
    """
    bars: List[Tuple[datetime, SessionPhase]] = []

    def _at(t: time) -> datetime:
        return datetime.combine(trading_date, t)

    for window in schedule:
        if window.phase in (
            SessionPhase.PRE_TRADING,
            SessionPhase.POST_CLOSE_CORRECTIONS,
        ):
            bars.append((_at(window.start), window.phase))
            continue
        if window.phase in (
            SessionPhase.OPENING_AUCTION,
            SessionPhase.CLOSING_AUCTION,
        ):
            bars.append((_at(window.start), window.phase))
            continue
        # CONTINUOUS — sub-divide at bar_interval_seconds
        start_dt = _at(window.start)
        end_dt = _at(window.end)
        cursor = start_dt
        step = timedelta(seconds=bar_interval_seconds)
        while cursor < end_dt:
            bars.append((cursor, SessionPhase.CONTINUOUS))
            cursor += step
    return bars


@lru_cache(maxsize=None)
def _continuous_bar_count(bar_interval_seconds: float) -> int:
    """Continuous bars in a day of the current hours, at this bar interval."""
    return sum(
        1 for _, ph in _enumerate_bars(
            SESSION_SCHEDULE_CONTINUOUS, bar_interval_seconds, date(2025, 8, 8)
        )
        if ph == SessionPhase.CONTINUOUS
    )


def _clamp_to_band(price: float, prev_close: float, limit_pct: float) -> float:
    """Apply board-level circuit-breaker clamp."""
    upper = prev_close * (1.0 + limit_pct)
    lower = prev_close * (1.0 - limit_pct)
    return max(lower, min(upper, price))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def simulate_intraday_path(
    security: SyntheticSecurity,
    trading_date: date,
    previous_close: float,
    bar_interval_seconds: float = 60.0,
    config: Optional[PricePathConfig] = None,
    seed: int = 0,
    schedule: Optional[TradingDaySchedule] = None,
    tick_rules: Optional[TickSizeRules] = None,
    drift_add: float = 0.0,
    vol_mult: float = 1.0,
    jump: float = 0.0,
    price_limit_applies: bool = True,
) -> PricePath:
    """Simulate one trading day of per-bar mid prices for ``security``.

    Parameters
    ----------
    security
        SyntheticSecurity providing ticker, sector, etc.
    trading_date
        Calendar date of the simulated session.
    previous_close
        Previous-session close — anchors the circuit-breaker band and
        seeds the price level. Must be > 0.
    bar_interval_seconds
        Granularity for the CONTINUOUS phase. Default 60.0; sub-minute
        values allow high-frequency cadences (from 1 October 2019
        ``SyntheticMarket.generate`` logs a notice; sources document,
        section 2.8). Must be > 0, as in
        ``SyntheticMarket.generate`` and ``make_volume_profile``.
    config
        Calibration parameters; defaults reflect a typical EM large-cap.
    seed
        Master seed — combined with ticker and date for the per-day RNG.
    schedule
        Override the default schedule for ``trading_date`` (only useful
        for tests).
    tick_rules
        Override the tick-size rule set (only useful for tests).
        rules are applied by default.
    drift_add
        Exogenous annualized drift addition for this day (e.g. capital-flight
        drag ``-flight_pressure_beta * pressure``, news drift). Applied
        per-bar; 0.0 (default) is bit-identical to the unadjusted path.
    vol_mult
        Exogenous volatility multiplier for this day (event-driven vol). The
        GARCH state itself stays in baseline units — the multiplier is a pure
        per-day overlay, so multi-day decay is the caller's responsibility.
        1.0 (default) is bit-identical.
    jump
        One-shot exogenous log-return applied at a deterministic
        "announcement bar" (derived from seed|ticker|date by hash — consumes
        no RNG draws, so the day's stochastic shocks are identical with and
        without the jump). The board-limit clamp applies unless
        ``price_limit_applies`` is False, so a jump larger than the band is
        absorbed by the circuit breaker, as it would be in the book. 0.0
        (default) is bit-identical.
    price_limit_applies
        Whether the board-limit clamp applies this session. False in a session
        in which the issuer announces results or material information (Rule
        5.10.5(i)); the world generator passes it from the news stream.

    Returns
    -------
    PricePath populated with per-bar timestamps, phases, mids, and the
    realized log-return between consecutive bars (0 for non-CONTINUOUS bars,
    except the calls of a call-over day, which move the price).
    """
    if previous_close <= 0:
        raise ValueError(f"previous_close must be > 0, got {previous_close}")
    if bar_interval_seconds <= 0:
        raise ValueError(f"bar_interval_seconds must be > 0, got {bar_interval_seconds}")
    if vol_mult <= 0:
        raise ValueError(f"vol_mult must be > 0, got {vol_mult}")

    cfg = config or PricePathConfig()
    sched = schedule or schedule_for_date(trading_date)
    tr = tick_rules or TickSizeRules(on=trading_date)
    limit_pct = (
        cfg.board_limit_pct if cfg.board_limit_pct is not None
        else normal_board_limit_on(trading_date)
    )

    rng = random.Random(_seed_for(seed, security.ticker, trading_date))

    enumerated = _enumerate_bars(sched, bar_interval_seconds, trading_date)
    n_continuous = sum(1 for _, ph in enumerated if ph == SessionPhase.CONTINUOUS)

    # Per-bar drift and vol calibrated from annual values, on the day of the
    # current hours (08:45 -> 15:15). A date whose own hours give another
    # number of continuous bars (10:31 -> 13:00 from 11 September 2006 to 31
    # January 2008) rescales the per-bar scale so the day carries the same
    # drift and variance: FME takes daily volatility as independent of the
    # session hours (stylized). An explicit ``schedule`` is used as given.
    bars_per_day = max(1, int(SECONDS_PER_TRADING_DAY / bar_interval_seconds))
    if schedule is None and n_continuous > 0:
        n_reference = _continuous_bar_count(bar_interval_seconds)
        if n_continuous != n_reference:
            bars_per_day = bars_per_day * n_continuous / n_reference
    bars_per_year = bars_per_day * TRADING_DAYS_PER_YEAR
    mu_bar = (cfg.annual_drift + drift_add) / bars_per_year
    sigma_long = cfg.annual_vol / math.sqrt(bars_per_year)
    omega = (sigma_long ** 2) * (1.0 - cfg.garch_alpha - cfg.garch_beta)
    var_bar = sigma_long ** 2  # GARCH state, initialized at long-run var
    last_eps = 0.0

    # Announcement bar for the one-shot jump: hash-derived (no RNG draws).
    jump_bar = (
        _seed_for(seed, f"jump|{security.ticker}", trading_date) % n_continuous
        if jump != 0.0 and n_continuous > 0
        else -1
    )

    # A call-over day has no continuous phase, so its price moves at the calls:
    # each call draws one return, and the calls share the day's drift and
    # variance (the annual figures over TRADING_DAYS_PER_YEAR), so the day
    # carries the variance of a continuous day (stylized). A one-shot jump
    # lands on the first call.
    call_phases = (SessionPhase.OPENING_AUCTION, SessionPhase.CLOSING_AUCTION)
    n_calls = (
        sum(1 for _, ph in enumerated if ph in call_phases)
        if n_continuous == 0 else 0
    )
    if n_calls:
        mu_call = (cfg.annual_drift + drift_add) / TRADING_DAYS_PER_YEAR / n_calls
        var_call = cfg.annual_vol ** 2 / TRADING_DAYS_PER_YEAR / n_calls
    call_idx = 0

    log_mid = math.log(previous_close)
    prev_emitted_mid = previous_close
    bars: List[PathBar] = []
    cont_idx = 0

    for ts, phase in enumerated:
        if phase == SessionPhase.CONTINUOUS:
            # GARCH update (state kept in baseline units; vol_mult is a
            # pure per-day overlay on the emitted shock).
            var_bar = omega + cfg.garch_alpha * (last_eps ** 2) + cfg.garch_beta * var_bar
            sigma_bar = math.sqrt(var_bar)
            eps = rng.gauss(0.0, 1.0)
            base_shock = sigma_bar * eps
            var_used = var_bar * (vol_mult * vol_mult)
            log_mid = log_mid + (mu_bar - 0.5 * var_used) + base_shock * vol_mult
            if cont_idx == jump_bar:
                log_mid += jump
            cont_idx += 1
            last_eps = base_shock
            mid_raw = math.exp(log_mid)
            mid_clamped = (
                _clamp_to_band(mid_raw, previous_close, limit_pct)
                if price_limit_applies else mid_raw
            )
            mid_snapped = tr.round_to_tick(mid_clamped)
            # If clamp / snap moved us, re-anchor log-state so subsequent
            # bars evolve from the actual emitted mid (no compounding drift
            # from a clamp that wouldn't actually have happened in the book).
            log_mid = math.log(mid_snapped)
            realized = math.log(mid_snapped / prev_emitted_mid) if prev_emitted_mid > 0 else 0.0
            bars.append(PathBar(timestamp=ts, phase=phase, mid=mid_snapped, realized_return=realized))
            prev_emitted_mid = mid_snapped
        elif n_calls and phase in call_phases:
            # A call-over day's call (see above).
            eps = rng.gauss(0.0, 1.0)
            var_used = var_call * (vol_mult * vol_mult)
            log_mid = log_mid + (mu_call - 0.5 * var_used) + math.sqrt(var_call) * eps * vol_mult
            if call_idx == 0 and jump != 0.0:
                log_mid += jump
            call_idx += 1
            mid_raw = math.exp(log_mid)
            mid_clamped = (
                _clamp_to_band(mid_raw, previous_close, limit_pct)
                if price_limit_applies else mid_raw
            )
            mid_snapped = tr.round_to_tick(mid_clamped)
            log_mid = math.log(mid_snapped)
            realized = math.log(mid_snapped / prev_emitted_mid) if prev_emitted_mid > 0 else 0.0
            bars.append(PathBar(timestamp=ts, phase=phase, mid=mid_snapped, realized_return=realized))
            prev_emitted_mid = mid_snapped
        else:
            # PRE_TRADING / OPENING_AUCTION / CLOSING_AUCTION /
            # POST_CLOSE_CORRECTIONS on a continuous day: no GBM evolution at
            # this layer. Auction equilibrium prices are filled in by `bars.py`.
            mid_snapped = tr.round_to_tick(prev_emitted_mid)
            bars.append(PathBar(timestamp=ts, phase=phase, mid=mid_snapped, realized_return=0.0))
            prev_emitted_mid = mid_snapped

    return PricePath(
        ticker=security.ticker,
        trading_date=trading_date,
        bar_interval_seconds=bar_interval_seconds,
        bars=bars,
    )
