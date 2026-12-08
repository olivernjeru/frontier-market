"""
Synthetic Price-Series Generator
================================

Calibrated daily OHLCV simulator for the synthetic market.

Model
-----
Multi-factor log-return decomposition, with the market and industry factors
King (1966) found in stock returns ("Market and industry factors in stock price
behavior", The Journal of Business 39(1, Pt. 2), 139-190):
    r_{i,t} = beta_i^M * f^M_t + beta_i^S * f^S_{sector(i),t} + eps_{i,t}

where
    f^M_t  ~ N(market_drift / 252, market_vol / sqrt(252))      -- daily market factor
    f^S_t  ~ N(0, sector_vol / sqrt(252))                       -- daily sector factor
    eps_t  ~ N(per-asset drift, per-asset idio_vol / sqrt(252)) -- idiosyncratic

Each asset has:
    beta_i^M  -- market beta drawn from N(1.0, 0.30)
    beta_i^S  -- sector loading drawn from N(1.0, 0.20)
    drift_i   -- annual drift drawn from N(market_drift, 0.10)
    idio_i    -- idiosyncratic vol drawn from log-normal around target

Daily move clamped to the normal board's limit on the day, a fraction of the
previous close: 10 %, and 15 % in the call-over eras
(``era_profile.normal_board_limit_on``). (Block-trade ±30% and Recovery ±5%
bands are encoded for downstream use but not applied here, since this is
the Normal-Board reference series.)

Volatility clustering (opt-in, ``vol_clustering=True``)
------------------------------------------------------
With all innovations Gaussian, the baseline model is conditionally Gaussian:
its daily returns have ~0 excess kurtosis and ~0 squared-return autocorrelation
(no fat tails, no volatility clustering). The opt-in ``vol_clustering`` mode
replaces the constant market-factor variance with a GARCH(1,1) recursion
(Bollerslev 1986), mirroring the intraday path's volatility model:
    sigma^2_t = omega + (alpha + leverage * I[eps_{t-1} < 0]) * eps^2_{t-1}
                      + beta * sigma^2_{t-1}
    omega     = sigma^2_long * (1 - alpha - leverage/2 - beta)

The ``leverage/2`` term is load-bearing in both places: it is the GJR
covariance-stationarity condition and the only way the unconditional variance
is actually preserved. Omitting it would let parameters such as alpha=0.12,
beta=0.86, leverage=0.05 pass the guard with a true persistence of 1.005 -- an
explosive process with no finite unconditional level. See
``DEFAULT_GARCH_ALPHA``.

The clustered market-volatility regime multiplier ``sigma_t / sigma_long`` also
scales each asset's sector and idiosyncratic shocks, so persistent high-/low-vol
regimes appear market-wide (positive, slowly-decaying squared-return ACF). An
optional GJR ``leverage`` term raises next-day variance after down-moves. Default
off -> byte-identical output to the plain Gaussian model (the clustering path
consumes no RNG when disabled).

Note on fat tails (a real modeling tension, not a bug): the FME ±10% Normal-
Board clamp (``enforce_normal_board_limit``) truncates extreme daily
moves, so a hard-limit market structurally cannot exhibit fat *daily* return
tails — clustering raises kurtosis, the clamp caps it, and the net daily excess
kurtosis stays near zero (mild platykurtosis on high-clustering settings). This
is faithful to a price-limit market; the unbounded fat tails of textbook equity
data live at intraday frequency (see the intraday GARCH path) or with the clamp
disabled. ``vol_clustering`` therefore targets the *clustering* stylized fact,
which the clamp does not erase.

Measured on the default world with corporate-action-adjusted returns, the
cross-sectional mean excess kurtosis is **-0.008**, with 100 % of tickers inside
the ±2 band and a worst single ticker of 0.33: the clamp does what this
paragraph says. Measured on raw closes instead, every split and bonus ex-date
reads as a market move, and the same world shows a mean of 24.03 (MOLO alone
313.5 on one -69.7 % print), an artifact of the measurement, not of the clamp.

Volume model
------------
    log10(volume_i,t) ~ N(volume_log_mean(outstanding_i), volume_log_std)
where ``volume_log_mean`` is anchored at ~ 1e-4 of free-float (a
typical EM turnover ratio) with day-of-week tilt (Mon/Fri slightly lower)
and occasional spikes.

OHLCV construction
------------------
For each day, draw:
    close_t  -- from log-return process above
    range_t  -- intraday relative range, log-normal around 1.5%
    open_t   -- close_{t-1} + small overnight component
    high_t   -- max(open_t, close_t) * (1 + range_t * uniform(0.0, 1.0))
    low_t    -- min(open_t, close_t) / (1 + range_t * uniform(0.0, 1.0))
This guarantees ``low <= open, close <= high`` by construction.

Determinism: same ``seed`` -> identical OHLCV series.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from ..core.regulatory.era_profile import normal_board_limit_on
from .securities import SyntheticSecurity


def _seed_for(master_seed: int, *parts: object) -> int:
    """SHA-256 sub-seed under the reserved ``"prices|"`` namespace."""
    key = "prices|" + "|".join(str(p) for p in (master_seed, *parts))
    return int.from_bytes(
        hashlib.sha256(key.encode("utf-8")).digest()[:8], "big"
    ) & 0x7FFF_FFFF_FFFF_FFFF

if False:  # pragma: no cover - typing only, avoids import cycle at runtime
    from .news import NewsImpactPath


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TRADING_DAYS_PER_YEAR = 252

# FME price-band constants. The clamp reads the day's limit by date (15 % in
# the call-over eras); NORMAL_BOARD_LIMIT is the current rule's.
NORMAL_BOARD_LIMIT = 0.10   # ±10% Normal Board
RECOVERY_BOARD_LIMIT = 0.05  # ±5% recovery board (not applied to Normal series)

# Default factor calibration (annualized).
DEFAULT_MARKET_DRIFT = 0.05      # 5% annual expected return
DEFAULT_MARKET_VOL = 0.18        # 18% annual market-factor vol
DEFAULT_SECTOR_VOL = 0.10        # 10% annual sector-factor vol
DEFAULT_PER_ASSET_DRIFT_STD = 0.10
DEFAULT_PER_ASSET_IDIO_VOL_MEAN = 0.20  # 20% annual idio
DEFAULT_PER_ASSET_IDIO_VOL_STD = 0.05
DEFAULT_PER_ASSET_BETA_MARKET_MEAN = 1.0
DEFAULT_PER_ASSET_BETA_MARKET_STD = 0.30
DEFAULT_PER_ASSET_BETA_SECTOR_MEAN = 1.0
DEFAULT_PER_ASSET_BETA_SECTOR_STD = 0.20

# Volume calibration.
# Daily traded volume as a fraction of shares outstanding, before noise.
#
# This is the median level, not the mean. Realized volume is this ratio times
# log-normal noise (``DEFAULT_VOLUME_LOG_STD``) times occasional spikes, and
# both multiply the mean upward while leaving the median where it is set.
# Measured (seed 7, 40 names, 252 days):
#
#     median daily turnover  4.12e-4  = 1.03x this ratio  -> 10.4% annualized
#     mean   daily turnover  6.49e-4  = 1.62x this ratio  -> 16.4% annualized
#
# The 1.62x is fully explained, not noise:
#   * Jensen's inequality on the log-normal volume multiplier. With log10 std
#     0.40, sigma_ln = 0.40*ln(10) = 0.921 and E[e^X] = e^(sigma^2/2) = 1.528x.
#   * Volume spikes: 2% of days at 4x = 1 + 0.02*(4-1) = 1.060x.
#   * Product 1.620x against a measured 1.622x.
#
# Quote the median (~10% annualized) when describing the configured tape and
# the mean (~16%) when reasoning about aggregate traded value; earlier
# revisions of this comment gave "~10% annualized" without saying which, which
# understates realized liquidity by ~60%. Real frontier exchanges run ~5-15%
# annualized, so the median is the figure that matches the sourced range.
#
# At a tenth of this ratio (1e-4), one fund manager's capital would be
# thousands of times a name's daily traded value. Override per-world via
# SyntheticMarket.generate(turnover_ratio=...).
DEFAULT_TURNOVER_RATIO = 4e-4
DEFAULT_VOLUME_LOG_STD = 0.40    # log10 std for volume noise
DEFAULT_DOW_TILT = {0: 0.95, 1: 1.00, 2: 1.05, 3: 1.05, 4: 0.95}  # Mon..Fri
DEFAULT_VOLUME_SPIKE_PROB = 0.02
DEFAULT_VOLUME_SPIKE_MULTIPLIER = 4.0

# Intraday range
DEFAULT_RANGE_LOG_MEAN = math.log(0.015)  # ~1.5%
DEFAULT_RANGE_LOG_STD = 0.4

# Overnight gap fraction of daily move
DEFAULT_OVERNIGHT_GAP_FRACTION = 0.30

# Daily conditional-volatility (GJR-GARCH) calibration — used only when the
# opt-in ``vol_clustering`` mode is enabled. GARCH(1,1) form from Bollerslev
# (1986); the asymmetry term from Glosten, Jagannathan & Runkle (1993).
#
# Under GJR the covariance-stationarity condition is
# ``alpha + leverage/2 + beta < 1``. Parameters such as alpha=0.12, beta=0.86,
# leverage=0.05 sum to **1.005** -- an explosive variance process with a
# negative implied unconditional variance (``omega`` below zero) --
# which ``PriceSimulator`` refuses at construction.
#
# The values below are inside the published daily-equity ranges (alpha
# 0.04-0.10, beta 0.85-0.95, persistence 0.95-0.99). Measured with the
# calibrator's own moments (each name's squared-return ACF(1) and annualized
# vol, corporate actions removed, averaged over the names) on daily-only worlds
# of 40 securities and 1,200 days, seeds 0-7, ``vol_clustering=True``:
#
#   alpha beta  lev  persist  acf1 min/mean/max     vol   seeds passing
#   0.07  0.89  0.04  0.980   0.091 / 0.129 / 0.157 0.283      8/8
#   0.06  0.90  0.04  0.980   0.076 / 0.113 / 0.140 0.285      8/8
#   0.06  0.88  0.04  0.960   0.061 / 0.083 / 0.099 0.289      8/8  <-- chosen
#   0.05  0.90  0.03  0.965   0.046 / 0.066 / 0.077 0.290      8/8
#
# All four pass ``validate_market_calibration``, a hard gate, on every seed,
# inside its squared-return ACF(1) band of 0.030 to 0.20. The chosen set has
# the lowest persistence of the four.
DEFAULT_GARCH_ALPHA = 0.06   # ARCH coefficient (reaction to last shock)
DEFAULT_GARCH_BETA = 0.88    # GARCH coefficient (volatility persistence)
DEFAULT_GARCH_LEVERAGE = 0.04  # GJR asymmetry: extra variance after down-moves


# ---------------------------------------------------------------------------
# Data records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OHLCVBar:
    """A single daily OHLCV bar."""

    ticker: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int

    def __post_init__(self) -> None:
        # Defensive checks — these are invariants the simulator must always uphold.
        if not (self.low <= self.open <= self.high):
            raise ValueError(
                f"{self.ticker}@{self.date}: invalid bar — "
                f"open {self.open} not in [low {self.low}, high {self.high}]"
            )
        if not (self.low <= self.close <= self.high):
            raise ValueError(
                f"{self.ticker}@{self.date}: invalid bar — "
                f"close {self.close} not in [low {self.low}, high {self.high}]"
            )
        if self.volume < 0:
            raise ValueError(f"{self.ticker}@{self.date}: negative volume {self.volume}")
        # ``volume: int`` is a contract, not a suggestion: aggregation can
        # produce share counts like 5344226.999999999, floating-point residue
        # that would leak into ADV, participation and impact without an error.
        # Coerced here, at the one place every bar is constructed. Rounding
        # (not truncation) keeps the aggregate faithful.
        if not isinstance(self.volume, int):
            object.__setattr__(self, "volume", int(round(self.volume)))


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


# Default coupling between bank flight-pressure and equity returns. A value
# of 0.0 disables the coupling (default — backwards compatible). A small
# positive value such as 0.10 means a +1.0 (max) flight-pressure subtracts
# 10% from that day's annualized return — i.e., a daily ~0.04% drag.
DEFAULT_FLIGHT_PRESSURE_BETA = 0.0


@dataclass
class PriceSimulator:
    """Multi-factor calibrated OHLCV simulator for the synthetic market.

    Parameters
    ----------
    seed
        Master seed; full determinism of all output.
    market_drift, market_vol, sector_vol
        Annualized parameters for the market and per-sector return factors.
    per_asset_idio_vol_mean, per_asset_idio_vol_std
        Idiosyncratic volatility distribution across the asset universe.
    turnover_ratio
        Mean daily turnover (volume / outstanding-shares).
    volume_log_std
        log10-volume noise stddev.
    enable_dow_tilt
        Apply day-of-week volume tilt (Mon/Fri lower).
    enable_volume_spikes
        Inject occasional volume spikes (event days).
    enforce_normal_board_limit
        Clamp daily close moves to ±10% of previous close.
    flight_pressure_beta
        Coupling coefficient between central-bank flight pressure and
        equity returns. When > 0 and ``simulate(...)`` receives a
        ``bank_pressure_path``, each daily log-return is reduced by
        ``flight_pressure_beta * pressure[t] / 252`` (annualized drag
        scaled to a daily decrement). This models capital-flight
        dynamics: an easing-rate surprise compresses the local-currency
        carry, foreign holders exit, and equity prices fall.
        Default 0.0 (no coupling — backwards compatible).
    """

    seed: int = 0
    market_drift: float = DEFAULT_MARKET_DRIFT
    market_vol: float = DEFAULT_MARKET_VOL
    sector_vol: float = DEFAULT_SECTOR_VOL
    per_asset_idio_vol_mean: float = DEFAULT_PER_ASSET_IDIO_VOL_MEAN
    per_asset_idio_vol_std: float = DEFAULT_PER_ASSET_IDIO_VOL_STD
    turnover_ratio: float = DEFAULT_TURNOVER_RATIO
    volume_log_std: float = DEFAULT_VOLUME_LOG_STD
    enable_dow_tilt: bool = True
    enable_volume_spikes: bool = True
    enforce_normal_board_limit: bool = True
    flight_pressure_beta: float = DEFAULT_FLIGHT_PRESSURE_BETA
    # Volume-volatility coupling (stylized fact): multiply the drawn volume by
    # (1 + k * min(|r| / sigma_asset, 5)) where r is the day's realized log
    # return and sigma_asset the asset's expected daily vol. Deterministic
    # arithmetic on the existing draw — consumes no extra RNG, so 0.0
    # (default) leaves volumes bit-for-bit unchanged.
    volume_return_coupling: float = 0.0
    # FX-equity coupling: when an fx_depreciation_path is supplied to
    # simulate(), each day's market factor is reduced by
    # fx_equity_beta * max(0, depreciation_1d) — foreign holders de-risk when
    # the FMU weakens. Daily units (depreciation is already a daily
    # fraction). Default 0.0 (decoupled).
    fx_equity_beta: float = 0.0
    # News-day volume surge: when a news_impact is supplied, a day's drawn
    # volume is multiplied by (1 + news_volume_beta * (news_vol_mult - 1)), so
    # earnings / scandal days trade heavier directly (not just via the
    # volume-return channel). Deterministic arithmetic on the existing draw —
    # no extra RNG. 0.0 (default) = no direct news-volume effect.
    news_volume_beta: float = 0.0
    # News-day range (spread) widening: the daily high-low band is widened
    # around its mid by (1 + news_spread_beta * (news_vol_mult - 1)) on news
    # days — the tape's in-data representation of wider spreads / intraday
    # ranges on news days (the explicit L2 bid-ask is a downstream / loop
    # concern per the tape-vs-loop matrix). 0.0 (default) = off.
    news_spread_beta: float = 0.0
    # Volatility clustering (opt-in): when True, the market-factor variance
    # follows a GARCH(1,1) recursion and its regime multiplier also scales each
    # asset's idiosyncratic shock — producing persistent vol regimes (positive
    # squared-return ACF) and the accompanying fat tails. Default False gives the
    # conditionally-Gaussian model bit-for-bit (no extra RNG). See the
    # module docstring "Volatility clustering" section.
    vol_clustering: bool = False
    #: Per-day GARCH regime multiplier (sigma_t / sigma_long) recorded by
    #: ``simulate()`` when ``vol_clustering`` is on, else ``None``. Pure output
    #: -- never read by ``simulate()`` itself. The intraday-up path in
    #: ``world.py`` threads it into each day's base volatility so the same
    #: market regime drives both paths and daily-aggregate clustering
    #: propagates to the intraday-up path.
    last_vol_regime_path: Optional[List[float]] = field(
        default=None, init=False, repr=False, compare=False
    )
    garch_alpha: float = DEFAULT_GARCH_ALPHA
    garch_beta: float = DEFAULT_GARCH_BETA
    garch_leverage: float = DEFAULT_GARCH_LEVERAGE

    # ---- Validation-ablation knobs ----------------------
    #
    # Why these exist. The stylized-fact battery gates on seven facts, and a
    # fact's discriminating power can only be measured against a matched null:
    # the same world with that one property removed or reversed. Three such
    # nulls were already reachable (``vol_clustering=False``,
    # ``PricePathConfig(garch_alpha=0, garch_beta=0)``,
    # ``VolumeProfileConfig(u_depth=1.0)``). The two daily facts below had no
    # null at all, because both are upper bounds -- a generator that produces
    # nothing passes them -- so violating them needs a knob that adds the
    # effect, not one that removes it.
    #
    # Both default to the no-op value and consume ZERO extra RNG draws, so a
    # default world is bit-identical to one generated before they existed.
    # Verified: all four ``FROZEN_DEFAULTS`` fingerprints unchanged.

    #: AR(1) coefficient on the market factor's deviation from its mean.
    #: Targets fact 1, ``absence_of_linear_autocorrelation`` (mean|ACF(1..10)|
    #: <= 0.10). The market factor drives every ticker through
    #: ``beta_market``, so autocorrelating it autocorrelates returns
    #: universe-wide. Applied as pure arithmetic on the existing draw.
    #: 0.0 (default) = off, and the recursion is skipped entirely.
    #: |value| must be < 1 for the AR(1) to be stationary.
    market_return_ar1: float = 0.0

    #: Reverse the GJR asymmetry so that UP moves raise volatility.
    #: Targets fact 3, ``leverage_effect`` (corr(r_t,|r_{t+1}|) <= 0.05).
    #: The shipped model fires the extra variance term on a negative previous
    #: shock, giving the negative correlation the fact bounds. Setting
    #: ``garch_leverage`` to zero only removes the effect -- the fact still
    #: passes, because it is an upper bound. Firing on a positive shock instead
    #: inverts the sign of the correlation and can actually violate it.
    #:
    #: Implemented as a sign flip rather than by allowing a negative
    #: ``garch_leverage``, by design: a negative coefficient subtracts from
    #: the conditional variance and can drive it below zero, which would make
    #: ``math.sqrt(gc_var)`` raise. The flip keeps every variance term
    #: non-negative and leaves ``garch_persistence`` unchanged, so the
    #: stationarity guard above stays valid without modification.
    #: Requires ``vol_clustering=True`` to have any effect.
    garch_leverage_inverted: bool = False

    def __post_init__(self) -> None:
        # GARCH parameters are only consulted when vol_clustering is on, but we
        # validate ranges unconditionally so a misconfiguration fails fast.
        if not (0.0 <= self.garch_alpha < 1.0):
            raise ValueError("garch_alpha must be in [0, 1)")
        if not (0.0 <= self.garch_beta < 1.0):
            raise ValueError("garch_beta must be in [0, 1)")
        if self.garch_leverage < 0.0:
            raise ValueError("garch_leverage must be non-negative")
        if not (-1.0 < self.market_return_ar1 < 1.0):
            raise ValueError(
                "market_return_ar1 must be in (-1, 1) for AR(1) stationarity, "
                f"got {self.market_return_ar1}"
            )
        # GJR stationarity, not plain GARCH stationarity. With a leverage term
        # the covariance-stationarity condition is alpha + leverage/2 + beta < 1
        # (the /2 because the asymmetry fires on down-moves, i.e. half the time
        # under symmetric innovations). Without the leverage term,
        # alpha=0.12, beta=0.86, leverage=0.05 would pass while summing to
        # 1.005 -- an explosive variance process. See ``garch_persistence``.
        if self.garch_persistence >= 1.0:
            raise ValueError(
                "garch_alpha + garch_leverage/2 + garch_beta must be < 1 for "
                f"GJR stationarity, got {self.garch_persistence:.4f}"
            )

    @property
    def garch_persistence(self) -> float:
        """GJR-GARCH(1,1) persistence, ``alpha + leverage/2 + beta``.

        Must be < 1 for the conditional variance to have a finite
        unconditional level. Typical daily-equity estimates sit at 0.95-0.99
        (Bollerslev 1986; Glosten, Jagannathan & Runkle 1993).
        """
        return self.garch_alpha + self.garch_leverage / 2.0 + self.garch_beta

    # ---- Public API ----

    def simulate(
        self,
        securities: Sequence[SyntheticSecurity],
        n_days: int,
        start_date: Optional[date] = None,
        bank_pressure_path: Optional[Sequence[float]] = None,
        dates: Optional[Sequence[date]] = None,
        news_impact: Optional["NewsImpactPath"] = None,
        fx_depreciation_path: Optional[Sequence[float]] = None,
        macro_market_drift_add: Optional[Sequence[float]] = None,
        macro_market_vol_mult: Optional[Sequence[float]] = None,
        macro_sector_reprice: Optional[Sequence[Mapping[str, float]]] = None,
    ) -> Dict[str, List[OHLCVBar]]:
        """Generate ``n_days`` daily OHLCV bars per security.

        Parameters
        ----------
        securities
            The synthetic universe.
        n_days
            Number of trading days to simulate.
        start_date
            First trading day. Defaults to ``date(2024, 1, 2)`` (a Tuesday).
        dates
            Optional shared trading-day axis (length >= n_days; see
            :mod:`frontier_market.synthetic.trading_days`). When absent, the
            weekday-only axis from ``start_date`` is used (holidays
            ignored).
        news_impact
            Optional :class:`~frontier_market.synthetic.news.NewsImpactPath`.
            Applied post-draw as pure arithmetic on the existing
            idiosyncratic shock — ``r += drift_add/252 + jump +
            (vol_mult - 1) * eps`` — consuming ZERO extra RNG draws, so a
            world with and without news shares identical stochastic shocks
            (the event-study property).
        fx_depreciation_path
            Optional per-day FMU depreciation fractions (e.g.
            ``[max(0, s.depreciation_1d) for s in fx_path]``). Combined with
            ``fx_equity_beta`` into a market-factor drag, mirroring the
            flight-pressure coupling.
        macro_market_drift_add, macro_market_vol_mult, macro_sector_reprice
            Optional per-day macro->equity coupling arrays, built by
            :func:`frontier_market.synthetic.macro.build_equity_coupling`:
            a uniform annualized market-drift add (discount + risk-appetite),
            a market-vol multiplier (risk-off regime), and a per-day
            ``{sector: return}`` de-meaned rate-duration repricing (cross-
            sectional tilt with zero market mean). All applied as pure
            arithmetic on the existing draws — zero extra RNG, so they preserve
            reproducibility and the event-study property. Default ``None``
            (decoupled — bit-identical).

        Returns
        -------
        Dict mapping ticker -> list of ``OHLCVBar`` (length ``n_days``).
        """
        if n_days < 0:
            raise ValueError(f"n_days must be non-negative, got {n_days}")
        # Regime-path recording (see the field docstring): a fresh list per
        # simulate() call when clustering is on, else None.
        self.last_vol_regime_path = [] if self.vol_clustering else None
        if n_days == 0:
            return {sec.ticker: [] for sec in securities}
        if not securities:
            return {}
        if dates is not None and len(dates) < n_days:
            raise ValueError(
                f"dates length {len(dates)} is shorter than n_days={n_days}"
            )

        # Bank-pressure coupling: if a path is supplied, validate length.
        if bank_pressure_path is not None:
            if len(bank_pressure_path) < n_days:
                raise ValueError(
                    f"bank_pressure_path length {len(bank_pressure_path)} "
                    f"is shorter than n_days={n_days}"
                )
            for i, p in enumerate(bank_pressure_path[:n_days]):
                if not (0.0 <= float(p) <= 1.0):
                    raise ValueError(
                        f"bank_pressure_path[{i}]={p} out of [0,1] range"
                    )

        if fx_depreciation_path is not None and len(fx_depreciation_path) < n_days:
            raise ValueError(
                f"fx_depreciation_path length {len(fx_depreciation_path)} "
                f"is shorter than n_days={n_days}"
            )
        for _nm, _arr in (
            ("macro_market_drift_add", macro_market_drift_add),
            ("macro_market_vol_mult", macro_market_vol_mult),
            ("macro_sector_reprice", macro_sector_reprice),
        ):
            if _arr is not None and len(_arr) < n_days:
                raise ValueError(
                    f"{_nm} length {len(_arr)} is shorter than n_days={n_days}"
                )

        start_date = start_date or date(2024, 1, 2)

        # Per-asset parameters (deterministic from seed).
        params = self._calibrate_per_asset(securities)
        sectors = sorted({sec.sector for sec in securities})

        # Simulation RNGs.
        market_rng = random.Random(self.seed + 100)
        sector_rng = random.Random(self.seed + 200)
        idio_rng = random.Random(self.seed + 300)
        range_rng = random.Random(self.seed + 400)
        gap_rng = random.Random(self.seed + 500)
        volume_rng = random.Random(self.seed + 600)

        # State: previous close per ticker.
        last_close: Dict[str, float] = {sec.ticker: sec.initial_price for sec in securities}
        out: Dict[str, List[OHLCVBar]] = {sec.ticker: [] for sec in securities}

        cur_date = (
            dates[0] if dates is not None
            else self._next_trading_day(start_date - timedelta(days=1))
        )

        sigma_m_daily = self.market_vol / math.sqrt(TRADING_DAYS_PER_YEAR)
        mu_m_daily = self.market_drift / TRADING_DAYS_PER_YEAR
        sigma_s_daily = self.sector_vol / math.sqrt(TRADING_DAYS_PER_YEAR)

        # GJR-GARCH(1,1) market-factor variance state (opt-in ``vol_clustering``).
        # omega is chosen so the unconditional variance equals sigma_m_daily**2,
        # leaving the long-run market vol unchanged; only its time structure
        # (clustering) is added. When vol_clustering is off, none of this is
        # consulted and the plain draw path runs unchanged.
        #
        # Note the ``/2`` term (``garch_persistence`` includes it): without the
        # leverage contribution the unconditional variance is not preserved,
        # and for some parameters ``1 - alpha - leverage/2 - beta`` is
        # negative, so the process has no finite unconditional level at all.
        gc_omega = sigma_m_daily ** 2 * (1.0 - self.garch_persistence)
        gc_var = sigma_m_daily ** 2      # initialize at long-run variance
        gc_eps_prev = 0.0
        # AR(1) state: the previous day's market-factor deviation from its mean.
        # Zero on day 0, so the recursion starts from the unconditional mean.
        ar1_prev_dev = 0.0

        for day_idx in range(n_days):
            if dates is not None:
                cur_date = dates[day_idx]
            # Daily market factor.
            if self.vol_clustering:
                # Evolve conditional variance from the previous realized shock,
                # then draw a standardized innovation scaled by the current sigma.
                gc_var = (
                    gc_omega
                    + self.garch_alpha * (gc_eps_prev ** 2)
                    + self.garch_beta * gc_var
                )
                # GJR asymmetry. Normally fires on a negative previous shock
                # (down moves raise volatility -> the leverage effect, a
                # negative corr(r_t, |r_{t+1}|)). ``garch_leverage_inverted``
                # fires it on a positive shock instead, which flips the sign of
                # that correlation -- the matched null for fact 3, which is an
                # upper bound and so cannot be violated by merely removing the
                # effect. Either way the added term is non-negative, so
                # ``gc_var`` cannot be driven below zero.
                _adverse = (
                    gc_eps_prev > 0.0 if self.garch_leverage_inverted
                    else gc_eps_prev < 0.0
                )
                if self.garch_leverage > 0.0 and _adverse:
                    gc_var += self.garch_leverage * (gc_eps_prev ** 2)
                gc_sigma = math.sqrt(gc_var)
                eps_m = gc_sigma * market_rng.gauss(0.0, 1.0)
                f_market = mu_m_daily + eps_m
                gc_eps_prev = eps_m
                vol_regime_mult = (
                    gc_sigma / sigma_m_daily if sigma_m_daily > 0 else 1.0
                )
            else:
                f_market = market_rng.gauss(mu_m_daily, sigma_m_daily)
                vol_regime_mult = 1.0
            # AR(1) on the market factor (fact-1 matched null). Applied after
            # the draw as pure arithmetic -- zero extra RNG -- so a world with
            # the knob on shares its stochastic shocks with one that has it off,
            # the same event-study property the news and macro channels keep.
            # Guarded rather than multiplied by zero so the default path is
            # untouched, not merely arithmetically equivalent.
            if self.market_return_ar1 != 0.0:
                f_market += self.market_return_ar1 * ar1_prev_dev
                ar1_prev_dev = f_market - mu_m_daily
            if self.last_vol_regime_path is not None:
                self.last_vol_regime_path.append(vol_regime_mult)
            # Macro vol regime: scale the market factor's deviation from its mean
            # (risk-off raises vol). Zero extra RNG — reproducible.
            if macro_market_vol_mult is not None:
                f_market = mu_m_daily + (f_market - mu_m_daily) * float(
                    macro_market_vol_mult[day_idx]
                )
            # Per-sector factors. Under vol clustering, the same market-wide vol
            # regime scales the systematic sector shocks too (volatility is
            # systemic), so high-/low-vol regimes move the whole return variance
            # together — yielding realistic clustering strength and the fat tails
            # of a vol mixture. Zero extra RNG (pure scaling of the existing draw).
            f_sector = {s: sector_rng.gauss(0.0, sigma_s_daily) for s in sectors}
            if self.vol_clustering and vol_regime_mult != 1.0:
                f_sector = {s: v * vol_regime_mult for s, v in f_sector.items()}

            # Macro market-level drift (discount + risk-appetite), annualized ->
            # daily, applied uniformly via beta_market (mirrors the flight drag).
            macro_drift_daily = 0.0
            if macro_market_drift_add is not None:
                macro_drift_daily = (
                    float(macro_market_drift_add[day_idx]) / TRADING_DAYS_PER_YEAR
                )
            macro_reprice_today = (
                macro_sector_reprice[day_idx]
                if macro_sector_reprice is not None else None
            )

            # Capital-flight drag: subtract ``beta * pressure / 252`` from
            # the day's market factor. Applied uniformly across the
            # universe (it is a market-wide regime signal). Per-asset
            # beta_market then re-scales the drag heterogeneously.
            flight_drag_daily = 0.0
            if bank_pressure_path is not None and self.flight_pressure_beta > 0.0:
                pressure_t = float(bank_pressure_path[day_idx])
                flight_drag_daily = (
                    self.flight_pressure_beta * pressure_t / TRADING_DAYS_PER_YEAR
                )
            # FX-equity drag: depreciation is already a daily fraction.
            if fx_depreciation_path is not None and self.fx_equity_beta > 0.0:
                flight_drag_daily += self.fx_equity_beta * max(
                    0.0, float(fx_depreciation_path[day_idx])
                )

            # The day's normal-board limit (15 % in the call-over eras).
            limit_today = normal_board_limit_on(cur_date)
            for sec in securities:
                p = params[sec.ticker]
                idio_daily = p["idio_vol"] / math.sqrt(TRADING_DAYS_PER_YEAR)
                drift_daily = p["drift"] / TRADING_DAYS_PER_YEAR
                eps = idio_rng.gauss(drift_daily, idio_daily)
                # Volatility clustering: the market-wide vol regime also scales
                # the idiosyncratic deviation (zero extra RNG — pure arithmetic on
                # the existing draw, matching the macro_market_vol_mult pattern).
                if self.vol_clustering and vol_regime_mult != 1.0:
                    eps = drift_daily + (eps - drift_daily) * vol_regime_mult
                r = (
                    p["beta_market"] * (f_market - flight_drag_daily + macro_drift_daily)
                    + p["beta_sector"] * f_sector[sec.sector]
                    + eps
                )
                # De-meaned sector rate-duration repricing (cross-sectional tilt;
                # zero market mean -> orthogonal to the market channel above).
                if macro_reprice_today is not None:
                    r += macro_reprice_today.get(sec.sector, 0.0)
                # News impact: pure arithmetic on the existing draw (zero
                # extra RNG) — with/without-news worlds share idio shocks.
                if news_impact is not None:
                    ni_drift, ni_vol, ni_jump = news_impact.for_day(
                        sec.ticker, day_idx
                    )
                    if ni_drift or ni_jump or ni_vol != 1.0:
                        r = (
                            r
                            + ni_drift / TRADING_DAYS_PER_YEAR
                            + ni_jump
                            + (ni_vol - 1.0) * (eps - drift_daily)
                        )
                prev = last_close[sec.ticker]
                proposed_close = prev * math.exp(r)

                # Clamp to the day's limit of prev close, except in a session
                # in which the issuer announces results or material
                # information (Rule 5.10.5(i)). The first session ex entitlement
                # (5.10.5(ii)) needs no exemption here: the entitlement's price
                # adjustment is applied to the tape after this clamp.
                limit_applies = not (
                    news_impact is not None
                    and news_impact.is_issuer_event_day(sec.ticker, day_idx)
                )
                if self.enforce_normal_board_limit and limit_applies:
                    upper = prev * (1.0 + limit_today)
                    lower = prev * (1.0 - limit_today)
                    proposed_close = max(lower, min(upper, proposed_close))

                # Construct OHLCV bar.
                open_, high, low = self._build_ohl(
                    prev_close=prev,
                    close=proposed_close,
                    range_rng=range_rng,
                    gap_rng=gap_rng,
                )
                # The OHL bounds were rounded to 4 decimals; close stays at
                # full precision (so the price-limit clamp is exact). Widen
                # bounds, if necessary, to satisfy the bar invariants.
                high = max(high, proposed_close, open_)
                low = min(low, proposed_close, open_)
                # News-day range (spread) widening: expand the high-low band
                # around its mid on news days. Band only grows, so open/close
                # stay within [low, high] (bar invariant preserved). No RNG.
                if self.news_spread_beta > 0.0 and news_impact is not None:
                    _, _nv_s, _ = news_impact.for_day(sec.ticker, day_idx)
                    if _nv_s > 1.0:
                        _f = 1.0 + self.news_spread_beta * (_nv_s - 1.0)
                        _mid = (high + low) / 2.0
                        high = _mid + (high - _mid) * _f
                        low = max(0.01, _mid - (_mid - low) * _f)
                vol = self._draw_volume(
                    outstanding=sec.outstanding_shares,
                    cur_date=cur_date,
                    rng=volume_rng,
                )

                # Volume-volatility coupling: deterministic multiplier on the
                # drawn volume (no extra RNG draws; off by default).
                if self.volume_return_coupling > 0.0 and prev > 0:
                    sigma_asset = math.sqrt(
                        (p["beta_market"] * sigma_m_daily) ** 2
                        + (p["beta_sector"] * sigma_s_daily) ** 2
                        + idio_daily ** 2
                    )
                    if sigma_asset > 0:
                        realized = abs(math.log(proposed_close / prev))
                        vol = int(
                            vol * (
                                1.0 + self.volume_return_coupling
                                * min(realized / sigma_asset, 5.0)
                            )
                        )

                # News-day volume surge: heavier trading on news days,
                # keyed to the day's news volatility multiplier. No extra RNG.
                if self.news_volume_beta > 0.0 and news_impact is not None:
                    _, _nv, _ = news_impact.for_day(sec.ticker, day_idx)
                    if _nv > 1.0:
                        vol = int(vol * (1.0 + self.news_volume_beta * (_nv - 1.0)))

                bar = OHLCVBar(
                    ticker=sec.ticker,
                    date=cur_date,
                    open=open_,
                    high=high,
                    low=low,
                    close=proposed_close,
                    volume=vol,
                )
                out[sec.ticker].append(bar)
                last_close[sec.ticker] = proposed_close

            cur_date = self._next_trading_day(cur_date)

        return out

    # ---- Internals ----

    def _calibrate_per_asset(
        self, securities: Sequence[SyntheticSecurity],
    ) -> Dict[str, Dict[str, float]]:
        """Draw per-asset {drift, idio_vol, beta_market, beta_sector} deterministically.

        Per-asset drift is centered at 0 (Not at ``market_drift``) — the
        market drift is contributed by ``f_market`` itself; per-asset
        drift adds heterogeneous deviation around the cross-sectional
        mean. Centring on ``market_drift`` here would double-count it.
        """
        # Its own namespace: the securities factory's sector draw uses the
        # integer stream ``seed + 1``, and two draws on one stream would not
        # be independent.
        rng = random.Random(_seed_for(self.seed, "per_asset"))
        params: Dict[str, Dict[str, float]] = {}
        for sec in securities:
            params[sec.ticker] = {
                "drift": rng.gauss(0.0, DEFAULT_PER_ASSET_DRIFT_STD),
                "idio_vol": max(
                    0.05,
                    rng.gauss(self.per_asset_idio_vol_mean, self.per_asset_idio_vol_std),
                ),
                "beta_market": rng.gauss(
                    DEFAULT_PER_ASSET_BETA_MARKET_MEAN,
                    DEFAULT_PER_ASSET_BETA_MARKET_STD,
                ),
                "beta_sector": rng.gauss(
                    DEFAULT_PER_ASSET_BETA_SECTOR_MEAN,
                    DEFAULT_PER_ASSET_BETA_SECTOR_STD,
                ),
            }
        return params

    @staticmethod
    def _next_trading_day(d: date) -> date:
        """Skip weekends; holidays not tracked here (use MarketCalendar in caller)."""
        nd = d + timedelta(days=1)
        while nd.weekday() >= 5:  # Sat=5, Sun=6
            nd += timedelta(days=1)
        return nd

    @staticmethod
    def _build_ohl(
        prev_close: float,
        close: float,
        range_rng: random.Random,
        gap_rng: random.Random,
    ) -> Tuple[float, float, float]:
        """Build (open, high, low) consistent with prev_close and close."""
        # Overnight gap: a fraction of (close - prev_close)
        gap_fraction = gap_rng.uniform(
            -DEFAULT_OVERNIGHT_GAP_FRACTION, DEFAULT_OVERNIGHT_GAP_FRACTION,
        ) + 0.5  # bias toward 0.5
        open_ = prev_close + (close - prev_close) * gap_fraction

        # Intraday range relative to mid.
        range_log = range_rng.gauss(DEFAULT_RANGE_LOG_MEAN, DEFAULT_RANGE_LOG_STD)
        rng_pct = math.exp(range_log)
        mid = (open_ + close) / 2.0

        # Build high/low symmetrically around the range.
        half_range = mid * rng_pct / 2.0
        high = max(open_, close) + abs(range_rng.uniform(0.0, 1.0)) * half_range
        low = min(open_, close) - abs(range_rng.uniform(0.0, 1.0)) * half_range

        # Numerical safety floor.
        low = max(low, 0.01)
        return round(open_, 4), round(high, 4), round(low, 4)

    def _draw_volume(
        self,
        outstanding: int,
        cur_date: date,
        rng: random.Random,
    ) -> int:
        """Draw a daily volume integer."""
        base = outstanding * self.turnover_ratio
        if base <= 0:
            return 0
        log_base = math.log10(base)
        noise = rng.gauss(0.0, self.volume_log_std)
        log_vol = log_base + noise
        if self.enable_dow_tilt:
            tilt = DEFAULT_DOW_TILT.get(cur_date.weekday(), 1.0)
            log_vol += math.log10(tilt)
        if self.enable_volume_spikes and rng.random() < DEFAULT_VOLUME_SPIKE_PROB:
            log_vol += math.log10(DEFAULT_VOLUME_SPIKE_MULTIPLIER)
        vol = int(10 ** log_vol)
        return max(0, vol)


def simulate_prices(
    securities: Sequence[SyntheticSecurity],
    n_days: int,
    seed: int = 0,
    start_date: Optional[date] = None,
) -> Dict[str, List[OHLCVBar]]:
    """One-shot convenience: simulate ``n_days`` of OHLCV from ``seed``."""
    return PriceSimulator(seed=seed).simulate(securities, n_days, start_date=start_date)
