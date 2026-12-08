"""
Stylized-Fact Battery (daily + intraday microstructure)
=======================================================

Extends the daily 6-moment check in :mod:`.calibration` into a broader,
literature-cited battery, so a synthetic market can be shown to reproduce the
canonical stylized facts. A market whose returns lack them gives adaptive
agents, and any experiment built on them, a misleading signal.

Design stance (synthetic-only)
------------------------------
Targets are literature-sourced, not fitted to any real (licensed) exchange, so
worlds stay shareable and reproducible. The exchange is a fictional frontier
market whose design is *informed by* documented emerging-market
microstructure: the claim is stylized-fact fidelity, not replica fidelity to
any named exchange.

Relationship to :mod:`.calibration` -- one division of labor, not two validators
--------------------------------------------------------------------------------
These two modules answer different questions and are kept apart:

* :mod:`.calibration` owns **measurement primitives** (``_log_returns``,
  ``_autocorrelation_lag1``, ``_sample_excess_kurtosis``, ``compute_moments``)
  and the **cheap default gate**. ``validate_market_calibration`` checks six
  daily moments; ``require_market_calibration`` raises, and
  ``SyntheticMarket.generate`` calls it for any configuration that claims
  realism. It is cheap enough to run on every such world.
* **This module owns the full battery**: seven literature-cited facts across two
  frequencies, including the intraday ones the daily moment check cannot see.
  It imports the primitives above rather than reimplementing them, so the two
  can never disagree about what an autocorrelation is.

The battery is a strict superset of the gate's discriminating daily check, and
it is the more expensive of the two -- the intraday facts need an intraday-up
world. So the default gate stays cheap and this is available as an explicit
opt-in via ``require_stylized_facts`` (or
``SyntheticMarket.generate(require_stylized_facts=True)``).

What this adds over :mod:`.calibration`
---------------------------------------
Daily battery:
  - Return ACF decay curve (lags 1..K): near-zero linear autocorrelation.
  - Absolute-return ACF(1): positive (clustering) -- the discriminating daily
    fact (a Gaussian world fails). Squared-return ACF is computed and reported
    alongside as a robustness diagnostic but is not gated on; see
    ``StylizedFactThresholds.abs_return_acf1_min`` for the evidence behind that
    choice and for how the threshold was derived from the control arm.
  - Leverage effect: corr(r_t, |r_{t+1}|) <= 0 (reported; EM can be weak).

Intraday battery (only if ``world.has_intraday()``) -- this is where the fat
tails live, because the daily +/-10% board clamp (R2025 Rule 5.10) truncates
extreme daily moves so daily excess kurtosis sits near zero regardless of the
data-generating process. The clamp does not touch per-bar moves:
  - Intraday fat tails: per-bar excess kurtosis > 0.
  - Intraday volatility clustering: per-bar squared-return ACF(1) > 0.
  - Aggregational Gaussianity: excess kurtosis decreases as per-bar returns are
    block-aggregated toward the daily scale (Cont 2001).
  - Intraday U-shape: volume and |return| higher near the open/close than
    mid-session (Admati & Pfleiderer 1988; Wood et al. 1985).

Price impact (Kyle 1985; Hasbrouck 1991; Almgren et al. 2005) is not a
battery fact: in this architecture impact is a modeled friction
(participation^0.5 in ``frictions/market_impact.py``), not an emergent property
of the synthetic tape (see the thresholds note below).

Citations
---------
- Cont (2001), "Empirical properties of asset returns", Quantitative Finance 1(2).
- Bollerslev (1986), GARCH; volatility clustering persistence.
- Bekaert & Harvey (1997), "Emerging equity market volatility", JFE.
- Black (1976); Christie (1982) -- leverage effect.
- Kyle (1985); Hasbrouck (1991); Almgren, Thum, Hauptmann & Li (2005) -- impact.
- Admati & Pfleiderer (1988); Wood, McInish & Ord (1985) -- intraday U-shape.

Usage::

    from .stylized_facts import validate_stylized_facts, StylizedFactThresholds
    report = validate_stylized_facts(world)
    if not report.is_valid:
        print(report.failures())

The battery's curves are public for plotting: ``daily_acf_curves``,
``daily_excess_kurtosis``, ``kurtosis_by_block`` and
``intraday_volume_profile`` measure with the battery's own returns and
estimators, and ``frontier_market.viz.plot_stylized_facts`` draws them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .calibration import (
    _autocorrelation_lag1,
    _corporate_action_log_shifts,
    _log_returns,
    _sample_excess_kurtosis,
)
from .prices import OHLCVBar


# ---------------------------------------------------------------------------
# Thresholds (literature-guided; override per experiment)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StylizedFactThresholds:
    """Pass/fail thresholds for the stylized-fact battery.

    Lenient enough to avoid false negatives on short synthetic
    samples, but discriminating on the canonical facts (a conditionally-Gaussian
    daily-only world fails the clustering fact; a world without fat-tailed
    intraday returns fails the fat-tails fact).
    """

    # Daily
    acf_max_lag: int = 10
    return_acf_abs_mean_max: float = 0.10          # |linear ACF| should be small
    # volatility clustering -- the discriminating daily fact.
    #
    # Statistic: lag-1 autocorrelation of absolute returns, cross-ticker mean,
    # rather than mean ACF(1..5) of squared returns. Cont (2001) states the fact
    # for absolute as well as squared returns and notes |r| has larger and more
    # slowly decaying autocorrelation (the Taylor effect); r^2's sampling
    # variance depends on the fourth moment, which is exactly what is unstable
    # when intraday kurtosis is ~10. Measured at the canonical config (30
    # securities, 160 days, 60 s bars, seeds 0-7) against the
    # vol_clustering=False control arm, Cohen's d with population standard
    # deviations:
    #
    #   statistic                     mean     min   Cohen's d   pass >= 0.021
    #   mean ACF(1..5) of r^2       0.0437  0.0158      3.64        7/8
    #   ACF(1) of |r|               0.0814  0.0473      4.86        8/8
    #
    # Threshold: derived from the control arm. 0.021 is the max-margin
    # separator of an earlier draw of these worlds (control maximum +0.0167,
    # clustered minimum +0.0257). On the current draw, pooled over 160 and 252
    # days and seeds 0-7, the control's maximum is +0.0228 (seed 6, 252 days)
    # and the clustered minimum +0.0473, so the floor admits that one control
    # world of 16; it is kept, since the statistic, not the exact floor, is
    # what makes the fact discriminate (synthetic/README.md).
    abs_return_acf1_min: float = 0.021
    #: Reported alongside as a robustness diagnostic, never gated on.
    squared_return_acf_lags: int = 5
    leverage_max: float = 0.05                     # corr(r_t, |r_{t+1}|) <= this

    # Intraday. Note: ~90%+ of raw 60s returns are exactly zero (tick
    # discreteness), so raw per-bar excess kurtosis is a zero-inflation artifact.
    # Fat tails are therefore measured on lightly block-aggregated returns, which
    # gives a realistic, defensible value (excess kurtosis ~10 at ~5-bar blocks)
    # and still cleanly exceeds the threshold. Price impact is not a fact
    # here: in this architecture impact is a friction (participation^0.5 in
    # frictions/market_impact.py), not an emergent property of the synthetic tape.
    fat_tails_block: int = 5                        # aggregate this many bars first
    intraday_excess_kurtosis_min: float = 1.0       # fat tails (on fat_tails_block)
    intraday_vol_clustering_min: float = 0.03       # per-bar sq-ret ACF(1)
    intraday_ushape_ratio_min: float = 1.05         # (open+close)/mid volume
    aggregational_gaussianity_drop_min: float = 0.0  # kurtosis must not rise on aggregation

    min_daily_obs: int = 60
    min_intraday_obs: int = 200


# ---------------------------------------------------------------------------
# Result records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StylizedFact:
    """One measured stylized fact and its pass/fail verdict."""

    name: str
    frequency: str          # "daily" | "intraday"
    measured: float
    condition: str          # human-readable pass condition
    passed: bool
    citation: str

    def __str__(self) -> str:  # noqa: D401
        mark = "pass" if self.passed else "FAIL"
        return f"[{mark}] {self.name} ({self.frequency}): {self.measured:.4f} | {self.condition}"


@dataclass
class StylizedFactReport:
    """Report bundling every measured fact and the aggregate verdict."""

    facts: List[StylizedFact] = field(default_factory=list)
    summary: Dict[str, float] = field(default_factory=dict)
    skipped: List[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.facts) > 0 and all(f.passed for f in self.facts)

    def __bool__(self) -> bool:  # noqa: D401
        return self.is_valid

    def failures(self) -> List[str]:
        return [str(f) for f in self.facts if not f.passed]


# ---------------------------------------------------------------------------
# Estimators
# ---------------------------------------------------------------------------


def acf(x: np.ndarray, max_lag: int) -> List[float]:
    """Sample autocorrelation at lags 1..max_lag (NaN-safe, biased/1-N form)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 3:
        return [0.0] * max_lag
    x = x - x.mean()
    denom = float((x ** 2).sum())
    if denom == 0.0:
        return [0.0] * max_lag
    out: List[float] = []
    for lag in range(1, max_lag + 1):
        if lag >= n:
            out.append(0.0)
            continue
        out.append(float((x[:-lag] * x[lag:]).sum() / denom))
    return out


def _leverage_corr(rets: np.ndarray) -> Optional[float]:
    """corr(r_t, |r_{t+1}|): negative => leverage effect (down moves raise vol)."""
    if len(rets) < 4:
        return None
    a = rets[:-1]
    b = np.abs(rets[1:])
    if a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _block_aggregate(rets: np.ndarray, block: int) -> np.ndarray:
    """Sum consecutive returns into non-overlapping blocks (log-return additive)."""
    if block <= 1:
        return np.asarray(rets, dtype=float)
    n = (len(rets) // block) * block
    if n < block:
        return np.array([], dtype=float)
    return rets[:n].reshape(-1, block).sum(axis=1)


def _pooled_excess_kurtosis(
    rets_by_ticker: Sequence[np.ndarray], block: int
) -> Optional[float]:
    """Excess kurtosis of block-aggregated returns pooled across tickers.

    This is the defensible fat-tails estimator. Raw 60s kurtosis is a
    tick-discreteness artifact (~90% exact zeros), so we aggregate first. We do
    not standardize per ticker: that would up-weight illiquid tickers whose rare
    moves dominate their tiny variance, exploding the kurtosis (mean/standardized
    estimators give ~42 vs a realistic pooled ~10). Pooling raw block-returns is
    liquidity-weighted and yields realistic values (~8-10) that decline
    monotonically toward Gaussian under further aggregation (Cont 2001)."""
    pool: List[np.ndarray] = []
    for r in rets_by_ticker:
        agg = _block_aggregate(r, block)
        if len(agg) >= 4:
            pool.append(agg)
    if not pool:
        return None
    return _sample_excess_kurtosis(np.concatenate(pool))


# ---------------------------------------------------------------------------
# Daily prices -> daily facts
# ---------------------------------------------------------------------------


def _daily_returns_by_ticker(
    prices: Dict[str, List[OHLCVBar]],
    min_obs: int,
    actions_by_ticker: Optional[Dict[str, List[object]]] = None,
    active_by_ticker: Optional[Dict[str, List[bool]]] = None,
) -> List[np.ndarray]:
    """Daily log returns per ticker, with each corporate action's ex-date
    price effect removed (``calibration._corporate_action_log_shifts``, the
    calibration gate's own correction), so the battery measures market moves
    and not the accounting gap of a dividend, split or rights issue.

    With ``active_by_ticker`` (the world's ``active_mask``), only returns
    between two days the name traded are kept and the rest are joined, as
    ``calibration.compute_moments`` does: before a name lists, after it
    delists and on an era's no-trade day the world carries its last close
    flat, and those zeros and the jumps around them are not market moves."""
    series: List[np.ndarray] = []
    for ticker, bars in prices.items():
        if len(bars) < min_obs:
            continue
        r = _log_returns([b.close for b in bars])
        actions = (actions_by_ticker or {}).get(ticker)
        if len(r) and actions:
            r = r - _corporate_action_log_shifts(bars, actions)
        active = (active_by_ticker or {}).get(ticker)
        if len(r) and active:
            flags = np.asarray(active, dtype=bool)
            r = r[flags[:-1] & flags[1:]]
        if len(r) >= min_obs - 1:
            series.append(r)
    return series


def _world_daily_returns(world, min_obs: int) -> List[np.ndarray]:
    """The battery's daily return series for ``world``: one per name with at
    least ``min_obs`` bars, each corporate action's ex-date effect removed and
    only returns between two traded days kept (the world's ``active_mask``).
    ``world`` may be a bare prices dict (no corporate actions, every day
    traded)."""
    prices = world.prices if hasattr(world, "prices") else world
    actions_by_ticker: Dict[str, List[object]] = {}
    for action in getattr(world, "corporate_actions", None) or ():
        actions_by_ticker.setdefault(action.ticker, []).append(action)
    return _daily_returns_by_ticker(prices, min_obs, actions_by_ticker,
                                    getattr(world, "active_mask", None) or {})


def _mean_curve(curves: Sequence[List[float]]) -> List[float]:
    if not curves:
        return []
    arr = np.array(curves, dtype=float)
    return [float(v) for v in arr.mean(axis=0)]


# ---------------------------------------------------------------------------
# Intraday streams -> per-bar within-day returns
# ---------------------------------------------------------------------------


def _intraday_returns(world, min_obs: int):
    """Return (rets_by_ticker, zero_return_fraction).

    Returns are computed within each trading-day stream (to avoid spurious
    overnight jumps) over CONTINUOUS-phase bars with positive volume (auction
    prints excluded, as their jumps dominate the tails), then the per-day return
    arrays are concatenated per ticker.
    """
    rets_by_ticker: List[np.ndarray] = []
    n_total = 0
    n_zero = 0
    for _, streams in world.intraday.items():
        day_rets: List[np.ndarray] = []
        for stream in streams:
            closes = [b.close for b in stream.bars
                      if b.phase.name == "CONTINUOUS" and b.volume > 0 and b.close > 0]
            if len(closes) < 3:
                continue
            r = _log_returns(closes)
            day_rets.append(r)
            n_total += len(r)
            n_zero += int(np.sum(np.abs(r) < 1e-12))
        if day_rets:
            cat = np.concatenate(day_rets)
            if len(cat) >= min_obs:
                rets_by_ticker.append(cat)
    zero_frac = (n_zero / n_total) if n_total else 0.0
    return rets_by_ticker, zero_frac


def _intraday_ushape_ratio(world) -> Optional[float]:
    """Mean volume in the first+last time-tercile vs the middle tercile."""
    edge, mid = [], []
    for _, streams in world.intraday.items():
        for stream in streams:
            vols = [b.volume for b in stream.bars
                    if b.volume > 0 and b.phase.name == "CONTINUOUS"]
            n = len(vols)
            if n < 6:
                continue
            t = n // 3
            edge.extend(vols[:t]); edge.extend(vols[-t:])
            mid.extend(vols[t:n - t])
    if not edge or not mid or np.mean(mid) == 0:
        return None
    return float(np.mean(edge) / np.mean(mid))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_stylized_facts(
    world,
    thresholds: Optional[StylizedFactThresholds] = None,
) -> StylizedFactReport:
    """Validate a synthetic world against the daily + intraday stylized-fact battery.

    ``world`` must expose ``.prices`` (dict ticker -> list[OHLCVBar]); intraday
    facts are added when ``world.has_intraday()`` is true. Accepts a bare prices
    dict too (daily facts only). Daily returns exclude the ex-date price
    effect of the world's corporate actions (``world.corporate_actions``) and
    the days a name did not trade (``world.active_mask``).
    """
    th = thresholds or StylizedFactThresholds()
    report = StylizedFactReport()

    # --- Daily battery ---
    series = _world_daily_returns(world, th.min_daily_obs)
    if not series:
        report.skipped.append(f"daily: no ticker with >= {th.min_daily_obs} bars")
    else:
        ret_curves = [acf(r, th.acf_max_lag) for r in series]
        sq_curves = [acf(r ** 2, th.acf_max_lag) for r in series]
        abs_curves = [acf(np.abs(r), th.acf_max_lag) for r in series]
        ret_curve = _mean_curve(ret_curves)
        sq_curve = _mean_curve(sq_curves)
        abs_curve = _mean_curve(abs_curves)
        ret_abs_mean = float(np.mean(np.abs(ret_curve)))
        # Gated statistic (see StylizedFactThresholds.abs_return_acf1_min).
        abs_acf1 = float(abs_curve[0]) if abs_curve else 0.0
        # Reported for robustness, never gated on.
        sq_mean = float(np.mean(sq_curve[: th.squared_return_acf_lags]))
        lev = [v for v in (_leverage_corr(r) for r in series) if v is not None]
        lev_mean = float(np.mean(lev)) if lev else 0.0

        report.facts.append(StylizedFact(
            "absence_of_linear_autocorrelation", "daily", ret_abs_mean,
            f"mean|ACF(1..{th.acf_max_lag})| <= {th.return_acf_abs_mean_max}",
            ret_abs_mean <= th.return_acf_abs_mean_max, "Cont 2001"))
        # KNOWN confound: this statistic is inflated by a
        # nonstationary tick grid, not only by genuine clustering. Tick size
        # depends on the price level and the table is tiered, so a security
        # drifting across a tier boundary changes its relative tick -- the
        # rounding noise floor in returns -- by up to a factor of five. A shift
        # in the level of |r| inflates its lag-1 autocorrelation, so a world with
        # clustering switched off can still score positive here, and an
        # instrument whose price crosses a tier scores higher than one that
        # does not.
        #
        # Consequences for any study using this fact:
        #   - it worsens with horizon (more room to cross a tier), so more data
        #     does not help and a short run can look cleaner than a long one;
        #   - before trusting it, generate the matched ablation (a uniform tick,
        #     ``SyntheticMarket.generate(uniform_tick_size=...)``) and check the
        #     statistic is centered at zero there.
        report.facts.append(StylizedFact(
            "volatility_clustering", "daily", abs_acf1,
            f"|ret| ACF(1) >= {th.abs_return_acf1_min}",
            abs_acf1 >= th.abs_return_acf1_min, "Cont 2001; Bollerslev 1986"))
        report.facts.append(StylizedFact(
            "leverage_effect", "daily", lev_mean,
            f"corr(r_t,|r_t+1|) <= {th.leverage_max}",
            lev_mean <= th.leverage_max, "Black 1976; Christie 1982"))
        report.summary.update({
            "daily_n_tickers": float(len(series)),
            "daily_return_acf_abs_mean": ret_abs_mean,
            "daily_abs_return_acf1": abs_acf1,
            # Robustness diagnostics: mean squared-return ACF(1..5) and the
            # lag-1 squared-return ACF, reported so a reader can see what the
            # other candidate statistics say about the same world.
            "daily_squared_return_acf_mean": sq_mean,
            "daily_squared_return_acf1": float(sq_curve[0]) if sq_curve else 0.0,
            "daily_leverage_corr": lev_mean,
        })

    # --- Intraday battery ---
    if hasattr(world, "has_intraday") and world.has_intraday():
        rets_by_ticker, zero_frac = _intraday_returns(world, th.min_intraday_obs)
        if not rets_by_ticker:
            report.skipped.append(
                f"intraday: no ticker with >= {th.min_intraday_obs} bar-returns")
        else:
            # Fat tails: excess kurtosis of lightly block-aggregated returns,
            # pooled raw across tickers and not standardized per ticker (see
            # _pooled_excess_kurtosis; raw 60s returns are ~90% exact zeros from
            # tick discreteness, so raw kurtosis is an inflation artifact).
            exk = _pooled_excess_kurtosis(rets_by_ticker, th.fat_tails_block) or 0.0
            raw_exk = _pooled_excess_kurtosis(rets_by_ticker, 1) or 0.0
            clus = float(np.mean([_autocorrelation_lag1(r ** 2) for r in rets_by_ticker]))
            # Aggregational Gaussianity: kurtosis must not rise as returns are
            # aggregated fat_tails_block -> 4x block (Cont 2001).
            big = th.fat_tails_block * 4
            exk_big = _pooled_excess_kurtosis(rets_by_ticker, big)
            exk_big = exk_big if exk_big is not None else exk
            kurt_drop = exk - exk_big
            ushape = _intraday_ushape_ratio(world)

            report.facts.append(StylizedFact(
                "intraday_fat_tails", "intraday", exk,
                f"excess kurtosis (block={th.fat_tails_block}) >= {th.intraday_excess_kurtosis_min}",
                exk >= th.intraday_excess_kurtosis_min, "Cont 2001"))
            report.facts.append(StylizedFact(
                "intraday_volatility_clustering", "intraday", clus,
                f"per-bar sq-ret ACF(1) >= {th.intraday_vol_clustering_min}",
                clus >= th.intraday_vol_clustering_min, "Cont 2001; Bollerslev 1986"))
            report.facts.append(StylizedFact(
                "aggregational_gaussianity", "intraday", kurt_drop,
                f"kurtosis drop (block {th.fat_tails_block}->{big}) >= {th.aggregational_gaussianity_drop_min}",
                kurt_drop >= th.aggregational_gaussianity_drop_min, "Cont 2001"))
            if ushape is not None:
                report.facts.append(StylizedFact(
                    "intraday_volume_ushape", "intraday", ushape,
                    f"(open+close)/mid volume >= {th.intraday_ushape_ratio_min}",
                    ushape >= th.intraday_ushape_ratio_min,
                    "Admati & Pfleiderer 1988; Wood et al. 1985"))
            report.summary.update({
                "intraday_n_tickers": float(len(rets_by_ticker)),
                "intraday_excess_kurtosis_block": exk,
                "intraday_excess_kurtosis_raw": raw_exk,
                "intraday_zero_return_fraction": zero_frac,  # price discreteness (descriptive)
                "intraday_vol_clustering": clus,
                "aggregational_gaussianity_drop": kurt_drop,
                "intraday_ushape_ratio": float(ushape) if ushape is not None else float("nan"),
            })

    return report


# ---------------------------------------------------------------------------
# The battery's curves, for plotting (``frontier_market.viz.plot_stylized_facts``)
# ---------------------------------------------------------------------------
#
# Each function measures with the battery's own estimators and inputs, so a
# figure shows what the battery tests: the daily curves use the same returns
# (ex-date effects removed, untraded days skipped, the same minimum of bars
# per name), and the kurtosis curve the same pooled estimator over the same
# intraday returns.


def daily_acf_curves(
    world,
    max_lag: int = 20,
    thresholds: Optional[StylizedFactThresholds] = None,
) -> Tuple[List[float], List[float]]:
    """Mean autocorrelation of daily returns and of squared daily returns at
    lags 1..``max_lag``, averaged across names.

    The returns are the battery's (``validate_stylized_facts``): every name
    with at least ``thresholds.min_daily_obs`` bars, each corporate action's
    ex-date price effect removed, only returns between two traded days kept.
    Both lists are empty when no name has enough bars.
    """
    th = thresholds or StylizedFactThresholds()
    series = _world_daily_returns(world, th.min_daily_obs)
    return (_mean_curve([acf(r, max_lag) for r in series]),
            _mean_curve([acf(r ** 2, max_lag) for r in series]))


def daily_excess_kurtosis(
    world, thresholds: Optional[StylizedFactThresholds] = None
) -> Optional[float]:
    """Excess kurtosis of the battery's daily returns, pooled across names.

    The daily price limit truncates the largest daily moves, so this sits far
    below the intraday value (the module docstring explains why fat tails are
    tested intraday). ``None`` when no name has enough bars.
    """
    th = thresholds or StylizedFactThresholds()
    series = _world_daily_returns(world, th.min_daily_obs)
    if not series:
        return None
    return float(_sample_excess_kurtosis(np.concatenate(series)))


def kurtosis_by_block(
    world,
    blocks: Sequence[int] = (1, 5, 15, 30, 60),
    thresholds: Optional[StylizedFactThresholds] = None,
) -> Dict[int, float]:
    """Excess kurtosis of intraday returns summed over each block of bars,
    pooled across names: the aggregational Gaussianity curve (Cont 2001).

    Uses the battery's intraday returns and estimator, so ``blocks`` 5 and 20
    give the two values the battery's aggregational-Gaussianity fact
    compares. A block with too few sums is left out; the result is empty
    for a world without intraday bars.
    """
    th = thresholds or StylizedFactThresholds()
    if not (hasattr(world, "has_intraday") and world.has_intraday()):
        return {}
    rets, _ = _intraday_returns(world, th.min_intraday_obs)
    out: Dict[int, float] = {}
    for block in blocks:
        k = _pooled_excess_kurtosis(rets, block)
        if k is not None:
            out[block] = float(k)
    return out


def intraday_volume_profile(world, n_buckets: int = 10) -> List[float]:
    """Mean volume per bar in each of ``n_buckets`` equal slices of the
    continuous session, across names and days (expected U-shaped: Admati &
    Pfleiderer 1988).

    Counts continuous-phase bars with positive volume, as the battery's
    U-shape fact does; a day with fewer such bars than buckets is skipped. A
    bucket with no bars reads 0.0, and a world without intraday bars gives
    all zeros.
    """
    buckets: List[List[int]] = [[] for _ in range(n_buckets)]
    for _, streams in getattr(world, "intraday", {}).items():
        for stream in streams:
            vols = [b.volume for b in stream.bars
                    if b.phase.name == "CONTINUOUS" and b.volume > 0]
            n = len(vols)
            if n < n_buckets:
                continue
            for i, v in enumerate(vols):
                buckets[min(n_buckets - 1, i * n_buckets // n)].append(v)
    return [float(np.mean(b)) if b else 0.0 for b in buckets]


# ---------------------------------------------------------------------------
# The gate half
# ---------------------------------------------------------------------------


class StylizedFactError(RuntimeError):
    """A world was required to reproduce the battery and does not.

    The battery's counterpart to
    :class:`~frontier_market.synthetic.calibration.CalibrationError`, and a
    separate type: a world can pass the six-moment gate and still
    fail an intraday fact the gate cannot see, and a caller should be able to
    tell those two failures apart.

    Carries the :class:`StylizedFactReport` so a caller can inspect exactly
    which facts failed and what they measured.
    """

    def __init__(self, report: "StylizedFactReport", context: str = "") -> None:
        where = f" ({context})" if context else ""
        failures = report.failures()
        detail = "\n  ".join(failures) if failures else "no facts could be measured"
        super().__init__(
            f"synthetic world failed the stylized-fact battery{where}:\n  "
            + detail
            + "\n\nSee synthetic/stylized_facts.StylizedFactThresholds for what is "
            "being measured and why, and synthetic/README.md for the horizon "
            "requirements (daily facts need a long enough sample to be decidable)."
        )
        self.report = report


def require_stylized_facts(
    world,
    thresholds: Optional[StylizedFactThresholds] = None,
    context: str = "",
) -> StylizedFactReport:
    """:func:`validate_stylized_facts`, but it raises.

    Mirrors ``calibration.require_market_calibration`` so the two gates behave
    the same way, including the distinction that keeps a hard gate usable: a
    world with NO measurable facts is not condemned for it. "No evidence" and
    "bad evidence" are different, and conflating them fails every short
    unit-test world for the wrong reason.

    Raises :class:`StylizedFactError` only when facts were actually measured and
    at least one failed.
    """
    report = validate_stylized_facts(world, thresholds=thresholds)
    if report.facts and not report.is_valid:
        raise StylizedFactError(report, context)
    return report
