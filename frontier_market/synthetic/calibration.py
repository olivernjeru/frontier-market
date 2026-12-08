"""
Calibration & Empirical-Moment Validation
=========================================

Holds literature-sourced moment targets for synthetic FME equities and a
validator that checks whether a generated price tape approximates them
within tolerance.

Why this matters
----------------
A synthetic market whose returns lack the canonical stylized facts gives
any model, strategy or agent tested on it a misleading picture. The targets
are:

    - Annualized volatility (per-asset and cross-sectional spread)
    - Drift (annualized expected return)
    - Skewness (asymmetry of daily-return distribution)
    - Excess kurtosis (near zero at daily frequency under the ±10% board clamp)
    - Return autocorrelation lag-1 (weak persistence)
    - Squared-return autocorrelation lag-1 (volatility clustering) -- the
      discriminating daily stylized fact (see ``StylizedFactTargets``)

These targets are literature-sourced stylized facts, not fitted to a
proprietary real-exchange dataset (this project is synthetic-only by design, so
worlds stay shareable and reproducible). See ``StylizedFactTargets`` for the
values and citations. Different research groups will tune these; the API is
calibration-target-agnostic. The Gaussian baseline tape reports as
uncalibrated (it has ~0 clustering); enable ``vol_clustering`` to meet
the clustering target.

Usage::

    from .calibration import (
        StylizedFactTargets,
        compute_moments,
        validate_market_calibration,
    )

    moments = compute_moments(world.prices["KIVU"])
    report = validate_market_calibration(world, StylizedFactTargets())
    if not report.is_calibrated:
        print(report.failures)
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .prices import OHLCVBar


# ---------------------------------------------------------------------------
# Stylized-fact targets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StylizedFactTargets:
    """Literature-sourced stylized-fact moment targets for FME's synthetic equities.

    Provenance (synthetic-only project — these are literature-sourced stylized
    facts, not fitted to any proprietary real-exchange dataset; that is a design
    choice for shareable, reproducible worlds):

    - The canonical stylized facts (volatility clustering, slow squared-return
      ACF decay, aggregational near-Gaussianity, weak/absent return ACF) follow
      Cont (2001), "Empirical properties of asset returns: stylized facts and
      statistical issues", Quantitative Finance 1(2).
    - Volatility clustering / GARCH persistence: Bollerslev (1986).
    - Emerging-market return moments (higher vol, mild skew): Bekaert & Harvey
      (1997), "Emerging equity market volatility", J. Financial Economics.

    Important — daily fat tails vs the FME ±10% board clamp: a hard price-limit
    market structurally truncates extreme daily moves, so daily
    excess kurtosis sits near zero regardless of the data-generating process. The
    discriminating daily stylized fact this validator enforces is therefore
    volatility clustering (squared-return ACF), which the price clamp does not
    erase; fat tails are an intraday property (see the intraday GARCH path). The
    baseline (Gaussian) tape has ~0 clustering and is flagged
    uncalibrated by these defaults — turn on ``vol_clustering`` (or
    ``realism_preset='clustered'``) to meet the clustering target. Override any
    field per-experiment (e.g., 2008-2010 crisis vs 2020-2022 stable).
    """

    # Per-asset moments
    annual_vol_mean: float = 0.30      # 30% annualized vol average
    annual_vol_std: float = 0.10       # cross-sectional dispersion
    annual_drift: float = 0.05         # 5% annual drift target
    annual_drift_tolerance: float = 0.10  # allow ±10% absolute deviation
    daily_return_skew: float = -0.20   # mild left-skew (slightly down-weighted)
    daily_return_skew_tolerance: float = 1.50  # skewness is high-variance from short windows
    # Daily excess kurtosis is near zero under the ±10% board clamp (fat tails are
    # truncated by the price limit, not a DGP failure). Kept non-discriminating.
    #
    # This target is for the daily-only path only: its justification is that
    # the clamp truncates a daily move that was drawn as a daily move. On the
    # intraday-up path the daily bar is an aggregate of
    # intraday moves, and fat-tailed intraday returns (excess kurtosis ~10) do
    # not become Gaussian on aggregation to one day -- that is Cont's
    # aggregational Gaussianity working exactly as documented, not a defect.
    # See ``intraday_up_excess_kurtosis_min`` / ``_max``.
    daily_excess_kurtosis: float = 0.0
    daily_excess_kurtosis_tolerance: float = 2.0

    # --- intraday-up path: a wide artifact detector, not a tight target -------
    #
    # Measured on the intraday-up path, 30 securities, 8 dev seeds x 2 horizons
    # x {clustered, baseline} (32 worlds): mean 5.68, sd 2.84, range
    # [1.93, 15.04]. Kurtosis is a fourth-moment statistic and is genuinely that
    # variable at these sample sizes -- a single extreme day moves it several
    # units, and the spread widens with horizon (252-day clustered reached
    # 15.04).
    #
    # So this is wide by design, and calling it a calibration target would be
    # overstating it. A tight band would reject a perfectly good held-out seed,
    # a worse failure than letting a borderline world through. What it can do
    # reliably is catch two gross pathologies:
    #
    #   * tails failing to propagate at all (excess kurtosis <= 0), meaning the
    #     intraday fat tails are not reaching the daily aggregate;
    #   * measurement artifacts in the tens-to-hundreds -- an unadjusted
    #     corporate action produces kurtosis of that order (313.5 on one ticker
    #     and 24.03 on the cross-section when ex-date drops are measured raw).
    #
    # Stated as explicit bounds rather than center-and-tolerance because the
    # admissible region is not symmetric about anything meaningful.
    intraday_up_excess_kurtosis_min: float = 0.0
    intraday_up_excess_kurtosis_max: float = 50.0
    return_acf_lag1: float = 0.05
    return_acf_lag1_tolerance: float = 0.20
    # Volatility clustering — the discriminating daily stylized fact. The
    # Gaussian baseline (~0) must fail and a vol_clustering world must pass;
    # that is the one guarantee this check exists to provide.
    #
    # The GARCH defaults are chosen for robustness across seeds rather than for
    # one seed's bullseye, so the band is set from their measured spread, not
    # centered on 0.10. Measured with this statistic at enforceable horizons (>400 obs/ticker):
    # 22 clustered worlds (daily-only 500d and 1000d, intraday-up 500d, 8/8/6
    # seeds, 30/30/15 securities) and 22 matched Gaussian controls.
    #
    #   clustered  mean 0.0721  sd 0.0160  range [0.0371, 0.0960]
    #   control    mean 0.0032  sd 0.0099  range [-0.0115, 0.0239]
    #
    # A band of 0.10 ± 0.06 admits 21 of those 22 and rejects seeds landing
    # near 0.040 on its boundary.
    #
    # Stated as explicit bounds because the constraint is genuinely asymmetric:
    #   min 0.030 — the max-margin separator: the observed gap between the
    #     control's maximum (0.0239) and the clustered minimum (0.0371) has
    #     its midpoint at 0.0305. Same rule the battery's own floor uses.
    #   max 0.20  — an upper bound is load-bearing and must not be dropped:
    #     the squared-return ACF(1) rises steeply as GARCH persistence nears 1
    #     (for GARCH(1,1), rho_1 = alpha (1 - beta^2 - alpha beta) /
    #     (1 - beta^2 - 2 alpha beta): 0.086 at alpha 0.06, beta 0.88; 0.20 at
    #     beta 0.93), so the bound catches an over-persistent configuration
    #     while admitting the observed 0.0960 with headroom for an unseen seed.
    squared_return_acf_lag1_min: float = 0.030
    squared_return_acf_lag1_max: float = 0.20

    #: Smallest clustering effect the check must be able to resolve, used only
    #: to decide whether a sample can answer at all. It is not a target and
    #: nothing is compared against it.
    #:
    #: At 0.10, 2/sqrt(n) < 0.10 gives the "more than 400 observations per
    #: ticker" rule of the three-state logic. Keying it to the lower bound of
    #: the band instead would demand >1,111 observations and stop judging
    #: worlds such as the 800-day Gaussian baseline, whose rejection is this
    #: check's one guarantee.
    clustering_resolution: float = 0.10


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MeasuredMoments:
    """Sample moments computed from a price tape."""

    ticker: str
    n_obs: int
    annual_vol: float
    annual_drift: float
    skew: float
    excess_kurtosis: float
    return_acf_lag1: float
    squared_return_acf_lag1: float


def _log_returns(closes: Sequence[float]) -> np.ndarray:
    """Compute daily log returns from a close-price series."""
    arr = np.asarray(closes, dtype=float)
    if len(arr) < 2:
        return np.array([], dtype=float)
    return np.diff(np.log(arr))


def _corporate_action_log_shifts(
    bars: Sequence[OHLCVBar], actions: Sequence[object]
) -> np.ndarray:
    """Per-return log price shift imposed mechanically by corporate actions.

    Why this exists
    ---------------
    The generator emits raw closes: a 2:1 split simply halves the printed
    price on its ex-date, and nothing back-adjusts the series. Measuring
    stylized facts on that series treats a scrip event as a market move, and
    the effect on a fourth moment is not subtle. Measured on the default world
    (seed 7, 1,200 days, 64 tickers):

    * cross-sectional **mean** excess kurtosis **24.03**, against a 0 +/- 2
      target -- the headline calibration failure;
    * cross-sectional **median** excess kurtosis **0.327**, with 73.4 % of
      tickers individually inside the band.

    Every outlier had a split or bonus issue in its history -- MOLO 313.5 (one
    -69.7 % print), KAJA 270.4 (four: -71.8 / -22.0 / -51.7 / -101.2 %), KERI
    269.6, ANDI 185.2 -- while tickers with cash dividends only (NAVI, KAGA)
    sat at ~0. The world was not producing fat tails; the ruler was measuring
    scrip events.

    An ex-date is not always A trading day. **40 % of the generated actions
    fall on a non-trading date** (measured: 128 of 320 cash dividends, 3 of 6
    splits), because the generator schedules annual dividends on 1 January and
    other actions on calendar month-starts. The price step then appears on the
    next trading bar, so matching on the exact ex-date silently misses two
    fifths of all actions -- which is exactly what a first version of this
    function did, leaving KAJA at excess kurtosis 472 on one uncorrected
    -101 % print spanning 2027-12-31 to 2028-01-03. Each action is therefore
    bound to the first bar dated on or after its ex-date.

    Algorithm / data structure. Each action is asked for its own
    price effect through :meth:`CorporateAction.adjusted_reference_price`, the
    same method the loop uses to reprice a holding on an ex-date, rather than
    this module re-deriving split ratios and dividend amounts. That keeps one
    definition of "what this action does to the price"; a new action subclass
    is handled without touching the calibrator. Placement is a ``bisect_left``
    over the bar dates (already sorted, so no sort is needed) -- O(A log B)
    against the O(A x B) a scan per action would cost, and unlike a
    date -> index ``dict`` it answers "next trading day" rather than only
    "exact match". Multiple actions landing on one bar compose
    multiplicatively, applied in sequence to the running cum price.

    Returns an array aligned with ``_log_returns(closes)`` (length
    ``len(bars) - 1``), holding ``log(ex_price / cum_price)`` at each affected
    return and 0.0 elsewhere. Subtracting it recovers the market return.
    """
    n = max(0, len(bars) - 1)
    shifts = np.zeros(n, dtype=float)
    if n == 0 or not actions:
        return shifts

    bar_dates = [b.date for b in bars]

    # bar index -> the actions whose price step lands on that bar, in ex-date
    # order so a split and a dividend in the same gap compose in sequence.
    landing: Dict[int, List[object]] = {}
    for action in sorted(
        (a for a in actions if getattr(a, "ex_date", None) is not None),
        key=lambda a: a.ex_date,
    ):
        idx = bisect.bisect_left(bar_dates, action.ex_date)
        # idx == 0 has no preceding bar to measure a return against; idx == len
        # is past the end of the tape.
        if 0 < idx < len(bars):
            landing.setdefault(idx, []).append(action)

    for idx, actions_here in landing.items():
        cum = float(bars[idx - 1].close)
        if cum <= 0:
            continue
        price = cum
        for action in actions_here:
            try:
                price = float(action.adjusted_reference_price(price))
            except Exception:
                # An action that cannot price itself must not silently corrupt
                # the correction -- leave this return uncorrected instead.
                price = cum
                break
        if price > 0:
            shifts[idx - 1] = math.log(price / cum)
    return shifts


def _autocorrelation_lag1(x: np.ndarray) -> float:
    """Sample autocorrelation at lag 1. NaN-safe."""
    if len(x) < 3:
        return 0.0
    x_mean = x.mean()
    num = ((x[:-1] - x_mean) * (x[1:] - x_mean)).sum()
    denom = ((x - x_mean) ** 2).sum()
    if denom == 0:
        return 0.0
    return float(num / denom)


def _sample_skew(x: np.ndarray) -> float:
    """Sample skewness (Fisher's definition, no bias correction)."""
    if len(x) < 3:
        return 0.0
    mean = x.mean()
    std = x.std(ddof=0)
    if std == 0:
        return 0.0
    return float(((x - mean) ** 3).mean() / (std ** 3))


def _sample_excess_kurtosis(x: np.ndarray) -> float:
    """Sample excess kurtosis (Fisher's normalization: 0 = normal)."""
    if len(x) < 4:
        return 0.0
    mean = x.mean()
    std = x.std(ddof=0)
    if std == 0:
        return 0.0
    return float(((x - mean) ** 4).mean() / (std ** 4) - 3.0)


def compute_moments(
    bars: Sequence[OHLCVBar],
    actions: Optional[Sequence[object]] = None,
    active: Optional[Sequence[bool]] = None,
) -> MeasuredMoments:
    """Compute summary moments from a single-ticker price tape.

    Pass ``actions`` (this ticker's :class:`CorporateAction` list) and the
    mechanical ex-date price steps are removed before any moment is taken --
    see :func:`_corporate_action_log_shifts` for why that is not optional if
    the numbers are going to mean anything. Omitting them measures the raw
    series, which gives a cross-sectional mean excess kurtosis of 24.03
    against a median of 0.327.

    Pass ``active`` (this ticker's row of the world's ``active_mask``) and only
    returns between two active bars are measured. A security listed or delisted
    during the run has flat or jumping prices outside its listed life, and
    counting them as returns inflates skew and kurtosis many times over.

    Returns a :class:`MeasuredMoments` record. With < 2 bars the
    record carries zeros throughout.
    """
    if not bars:
        return MeasuredMoments(
            ticker="<empty>", n_obs=0, annual_vol=0.0, annual_drift=0.0,
            skew=0.0, excess_kurtosis=0.0,
            return_acf_lag1=0.0, squared_return_acf_lag1=0.0,
        )
    ticker = bars[0].ticker
    closes = [b.close for b in bars]
    rets = _log_returns(closes)
    if len(rets) and actions:
        rets = rets - _corporate_action_log_shifts(bars, actions)
    if len(rets) and active is not None:
        flags = np.asarray(active, dtype=bool)
        rets = rets[flags[:-1] & flags[1:]]
    if len(rets) == 0:
        return MeasuredMoments(
            ticker=ticker, n_obs=0, annual_vol=0.0, annual_drift=0.0,
            skew=0.0, excess_kurtosis=0.0,
            return_acf_lag1=0.0, squared_return_acf_lag1=0.0,
        )
    annual_vol = float(rets.std(ddof=0) * math.sqrt(252))
    annual_drift = float(rets.mean() * 252)
    skew = _sample_skew(rets)
    excess_kurt = _sample_excess_kurtosis(rets)
    acf1 = _autocorrelation_lag1(rets)
    sq_acf1 = _autocorrelation_lag1(rets ** 2)
    return MeasuredMoments(
        ticker=ticker, n_obs=len(rets),
        annual_vol=annual_vol, annual_drift=annual_drift,
        skew=skew, excess_kurtosis=excess_kurt,
        return_acf_lag1=acf1, squared_return_acf_lag1=sq_acf1,
    )


# ---------------------------------------------------------------------------
# Aggregate validation
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# How the gate decides
# ---------------------------------------------------------------------------
#
# Each check blocks on its own evidence. A check whose sample is too short to
# decide (volatility clustering needs more than 400 bars per ticker) is reported
# as undecidable and blocks nothing; a check that ran and failed blocks at any
# horizon (``CalibrationReport.blocking_failures``, which
# ``require_market_calibration`` raises on).
#
# Daily excess kurtosis has a target per price path. On the daily-only path the
# daily move is drawn and then clamped by the price limit, so daily kurtosis sits
# near zero (target 0 +/- 2). On the intraday path the daily bar aggregates
# fat-tailed intraday moves and legitimately carries positive excess kurtosis;
# there the check is a wide artifact detector, [0, 50], not a calibration
# target (see ``StylizedFactTargets.intraday_up_excess_kurtosis_min``).


class CalibrationError(RuntimeError):
    """A world was required to be calibrated and is not.

    Raised by :func:`require_market_calibration` and, by extension, by
    ``SyntheticMarket.generate`` for any configuration that claims realism.
    Carries the :class:`CalibrationReport` so a caller can inspect exactly
    which targets were breached.
    """

    def __init__(self, report: "CalibrationReport", context: str = "") -> None:
        where = f" ({context})" if context else ""
        super().__init__(
            f"synthetic world failed its own calibration targets{where}:\n  "
            + "\n  ".join(report.failures)
            + "\n\nPass require_calibration=False to generate it anyway (and "
            "say so in any study that cites it), or see "
            "synthetic/calibration.StylizedFactTargets for what is being "
            "measured and why."
        )
        self.report = report


@dataclass
class CalibrationReport:
    """Report from validating a synthetic market against targets."""

    is_calibrated: bool
    measurements: List[MeasuredMoments] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    summary: Dict[str, float] = field(default_factory=dict)
    #: Whether the sample can discriminate volatility clustering at all. False
    #: on short worlds; see the clustering block in
    #: :func:`validate_market_calibration`.
    is_decidable: bool = False
    #: Procedural notices -- "this check could not be run" -- as opposed to
    #: substantive failures. Also present in :attr:`failures` so existing
    #: message-based callers keep working; separated here so the gate can tell
    #: "no evidence" from "bad evidence" per check rather than globally.
    undecidable: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # noqa: D401
        return self.is_calibrated

    @property
    def blocking_failures(self) -> List[str]:
        """Substantive failures only: a check that ran and did not pass.

        This is what the hard gate keys off. Decidability is judged per check,
        not for the world as a whole: a world too short to tell volatility
        clustering from its absence can still be condemned for, say, an excess
        kurtosis of 4.7 against a 0 +/- 2 target.

        Failing requires evidence, per check: an undecidable check contributes
        nothing either way, while a decidable one that fails is enforced.
        """
        procedural = set(self.undecidable)
        return [f for f in self.failures if f not in procedural]


def validate_market_calibration(
    market_or_prices,
    targets: Optional[StylizedFactTargets] = None,
    min_observations: int = 60,
) -> CalibrationReport:
    """Validate a synthetic market's per-asset and aggregate moments.

    Parameters
    ----------
    market_or_prices
        Either a ``SyntheticMarket`` instance or a ``dict[ticker -> list[OHLCVBar]]``.
    targets
        Empirical targets to compare against. Defaults to
        :class:`StylizedFactTargets`.
    min_observations
        Minimum bar count per ticker required to compute meaningful
        moments. Tickers below this are skipped.

    Returns
    -------
    :class:`CalibrationReport` with ``is_calibrated`` set, plus the
    per-ticker measurements and a ``failures`` list explaining any
    target breaches.
    """
    targets = targets or StylizedFactTargets()
    undecidable: List[str] = []

    if hasattr(market_or_prices, "prices"):
        prices = market_or_prices.prices
    else:
        prices = market_or_prices

    # Corporate actions, bucketed per ticker, so the moments are measured on an
    # adjusted return series. Without this a scrip event reads as a market
    # move; see ``_corporate_action_log_shifts``. A bare dict of bars carries
    # no actions, so that call path is unchanged.
    actions_by_ticker: Dict[str, List[object]] = {}
    for action in getattr(market_or_prices, "corporate_actions", ()) or ():
        ticker = getattr(action, "ticker", None)
        if ticker is not None:
            actions_by_ticker.setdefault(ticker, []).append(action)

    # The listed life of each security, when the world has one (a dynamic
    # universe); a bare dict of bars has none and is measured whole.
    active_mask = getattr(market_or_prices, "active_mask", None) or {}

    measurements: List[MeasuredMoments] = []
    for ticker, bars in prices.items():
        if len(bars) < min_observations:
            continue
        active = active_mask.get(ticker)
        m = compute_moments(bars, actions_by_ticker.get(ticker), active)
        if active is not None and m.n_obs < min_observations:
            continue
        measurements.append(m)

    failures: List[str] = []
    if not measurements:
        return CalibrationReport(
            is_calibrated=False, measurements=[],
            failures=[f"No tickers had >= {min_observations} bars"],
            summary={},
        )

    vols = np.array([m.annual_vol for m in measurements])
    drifts = np.array([m.annual_drift for m in measurements])
    skews = np.array([m.skew for m in measurements])
    kurts = np.array([m.excess_kurtosis for m in measurements])
    acfs = np.array([m.return_acf_lag1 for m in measurements])
    sq_acfs = np.array([m.squared_return_acf_lag1 for m in measurements])

    summary = {
        "n_tickers": len(measurements),
        "vol_mean": float(vols.mean()),
        "vol_std": float(vols.std(ddof=0)),
        "drift_mean": float(drifts.mean()),
        "skew_mean": float(skews.mean()),
        "excess_kurtosis_mean": float(kurts.mean()),
        "return_acf_lag1_mean": float(acfs.mean()),
        "squared_return_acf_lag1_mean": float(sq_acfs.mean()),
    }

    # Aggregate-level checks.
    if abs(summary["vol_mean"] - targets.annual_vol_mean) > targets.annual_vol_std * 2:
        failures.append(
            f"vol_mean {summary['vol_mean']:.3f} too far from target "
            f"{targets.annual_vol_mean:.3f} ± {2 * targets.annual_vol_std:.3f}"
        )
    # Drift is the noisiest moment, and its band must respect that.
    #
    # The annualized drift of a sample spanning ``T`` years has standard error
    # ``sigma / sqrt(T)``. At this world's ~0.30 annualized vol that is 0.137
    # over 1,200 bars (4.76 years) and 0.275 over 300 bars -- both wider than
    # the configured +/- 0.10 tolerance. Tested against the fixed band alone,
    # the drift check was measuring the luck of the draw at every horizon this
    # simulator actually runs: a 300-day clustered world failed at
    # ``drift_mean 0.281`` while a 1,200-day one passed at 0.089, from the same
    # generator and the same parameters. Getting the configured tolerance to
    # bind honestly would need roughly 36 years of daily data.
    #
    # The effective band is therefore the wider of the configured tolerance and
    # a 2-standard-error interval. Where data is plentiful the configured
    # tolerance takes over and the check is exactly as strict as it was
    # written to be; where it is scarce the check declines to draw a
    # conclusion the sample cannot support, rather than rejecting a perfectly
    # good world.
    mean_years = float(np.mean([m.n_obs for m in measurements])) / 252.0
    drift_se = (
        summary["vol_mean"] / math.sqrt(mean_years) if mean_years > 0 else float("inf")
    )
    drift_tolerance = max(targets.annual_drift_tolerance, 2.0 * drift_se)
    if abs(summary["drift_mean"] - targets.annual_drift) > drift_tolerance:
        failures.append(
            f"drift_mean {summary['drift_mean']:.3f} too far from target "
            f"{targets.annual_drift:.3f} ± {drift_tolerance:.3f} "
            f"(2 s.e. over {mean_years:.1f}y)"
        )
    if abs(summary["skew_mean"] - targets.daily_return_skew) > targets.daily_return_skew_tolerance:
        failures.append(
            f"skew_mean {summary['skew_mean']:.3f} too far from target "
            f"{targets.daily_return_skew:.3f} ± {targets.daily_return_skew_tolerance:.3f}"
        )
    # Path-aware. The intraday-up path's daily bars are aggregates
    # of fat-tailed intraday moves and legitimately carry positive excess
    # kurtosis; the daily-only path's are clamped draws and legitimately do not.
    # A bare prices dict cannot say which, so it takes the daily-only target --
    # the stricter of the two, and the historical default.
    _is_intraday_up = bool(
        getattr(market_or_prices, "has_intraday", None)
        and market_or_prices.has_intraday()
    )
    _kurt = summary["excess_kurtosis_mean"]
    if _is_intraday_up:
        if not (targets.intraday_up_excess_kurtosis_min
                <= _kurt
                <= targets.intraday_up_excess_kurtosis_max):
            failures.append(
                f"excess_kurtosis_mean {_kurt:.3f} outside the intraday-up range "
                f"[{targets.intraday_up_excess_kurtosis_min:.1f}, "
                f"{targets.intraday_up_excess_kurtosis_max:.1f}]"
            )
    elif abs(_kurt - targets.daily_excess_kurtosis) > targets.daily_excess_kurtosis_tolerance:
        failures.append(
            f"excess_kurtosis_mean {_kurt:.3f} too far from target "
            f"{targets.daily_excess_kurtosis:.3f} ± {targets.daily_excess_kurtosis_tolerance:.3f}"
        )
    if (
        abs(summary["return_acf_lag1_mean"] - targets.return_acf_lag1)
        > targets.return_acf_lag1_tolerance
    ):
        failures.append(
            f"return_acf_lag1_mean {summary['return_acf_lag1_mean']:.3f} too far from target "
            f"{targets.return_acf_lag1:.3f} ± {targets.return_acf_lag1_tolerance:.3f}"
        )

    # Volatility clustering: the discriminating check, and the one place where
    # sample size decides whether an answer exists at all.
    #
    # A lag-1 autocorrelation from ``n`` observations has standard error
    # ~``1/sqrt(n)`` (Bartlett). Discriminating "clustering" (target 0.10) from
    # "none" (0.0) at two standard errors therefore needs ``2/sqrt(n) < 0.10``,
    # i.e. **n > 400 observations**. Below that the estimator genuinely cannot
    # tell the two apart, and widening the band is not the answer: a band wide
    # enough for that lets a 252-day Gaussian world pass as calibrated,
    # destroying the integrity guarantee this check exists to provide.
    #
    # A short sample is therefore UNDECIDABLE rather than either outcome.
    # ``is_calibrated`` stays False -- nothing was demonstrated -- while
    # ``is_decidable`` goes False so the hard gate does not raise on a world
    # whose only fault is being short. Passing requires evidence; failing
    # requires evidence too.
    mean_obs = float(np.mean([m.n_obs for m in measurements]))
    acf_two_se = 2.0 / math.sqrt(mean_obs) if mean_obs > 0 else float("inf")
    # Decidability is about whether the sample can tell a clustered world from a
    # Gaussian one at all -- see ``StylizedFactTargets.clustering_resolution``.
    clustering_decidable = acf_two_se < targets.clustering_resolution
    if not clustering_decidable:
        undecidable.append(
            f"volatility clustering is UNDECIDABLE at {mean_obs:.0f} observations: "
            f"2 s.e. on the squared-return ACF is {acf_two_se:.3f}, which spans "
            f"the {targets.clustering_resolution:.2f} resolution floor. Needs > "
            f"{int((2.0 / targets.clustering_resolution) ** 2)} bars per ticker."
        )
        failures.append(undecidable[-1])
    elif not (
        targets.squared_return_acf_lag1_min
        <= summary["squared_return_acf_lag1_mean"]
        <= targets.squared_return_acf_lag1_max
    ):
        failures.append(
            f"squared_return_acf_lag1_mean {summary['squared_return_acf_lag1_mean']:.3f} "
            f"outside [{targets.squared_return_acf_lag1_min:.3f}, "
            f"{targets.squared_return_acf_lag1_max:.3f}]"
        )

    return CalibrationReport(
        is_calibrated=(len(failures) == 0),
        measurements=measurements,
        failures=failures,
        summary=summary,
        is_decidable=clustering_decidable,
        undecidable=undecidable,
    )


def require_market_calibration(
    market_or_prices,
    targets: Optional[StylizedFactTargets] = None,
    min_observations: int = 60,
    context: str = "",
) -> CalibrationReport:
    """:func:`validate_market_calibration`, but it raises.

    The gate half of the realism check: ``validate_market_calibration``
    reports, and this refuses an unrealistic world.

    Raises :class:`CalibrationError` when the world has measurements and a
    check that could be decided failed. A world with too few bars to judge is
    returned unchallenged: "no evidence" and "bad evidence" are different, and
    conflating them would fail every short unit-test world for the wrong
    reason. See :attr:`CalibrationReport.blocking_failures`.
    """
    report = validate_market_calibration(
        market_or_prices, targets=targets, min_observations=min_observations
    )
    if report.measurements and report.blocking_failures:
        raise CalibrationError(report, context)
    return report


# ---------------------------------------------------------------------------
# Coupling diagnostics (the sign signatures of the macro, FX and news couplings)
# ---------------------------------------------------------------------------
#
# The coupling magnitudes are indicative, so we validate the robust,
# economically-meaningful property: the sign. Cross-sectional sector tilts are
# checked for alignment conditioned on the realized driver direction (e.g. if
# rates net rose, high rate-duration-beta sectors should have done relatively
# better); news days should be more volatile. This makes the couplings
# empirically checkable.


@dataclass(frozen=True)
class CouplingDiagnostics:
    """Measured signatures of the macro->equity / FX / news couplings."""

    vol_clustering_mean: float                      # mean squared-return ACF1 (>0 = clustering)
    news_day_vol_ratio: Optional[float]             # mean |ret| news days / non-news days (>1)
    rate_duration_alignment: Optional[float]        # corr(rate-beta, sector ret) * sign(net rate move)
    fx_export_alignment: Optional[float]            # corr(fx-beta, sector ret) * sign(net depreciation)


def _sector_mean_returns(world, min_obs: int) -> Dict[str, float]:
    sec_of = {s.ticker: s.sector for s in world.securities}
    buckets: Dict[str, List[float]] = {}
    for tk, bars in world.prices.items():
        if len(bars) < min_obs:
            continue
        closes = [b.close for b in bars if b.close > 0]
        if len(closes) < 2:
            continue
        ret = math.log(closes[-1] / closes[0])
        buckets.setdefault(sec_of.get(tk), []).append(ret)
    return {s: float(np.mean(v)) for s, v in buckets.items() if s}


def _xcorr(xs: Sequence[float], ys: Sequence[float]) -> float:
    if len(xs) < 3:
        return 0.0
    x, y = np.asarray(xs, float), np.asarray(ys, float)
    if x.std() == 0 or y.std() == 0:
        return 0.0
    return float(np.corrcoef(x, y)[0, 1])


def _news_day_vol_ratio(world, min_obs: int) -> Optional[float]:
    if not getattr(world, "news_events", None):
        return None
    news_days: Dict[str, set] = {}
    for e in world.news_events:
        if e.ticker is not None:
            news_days.setdefault(e.ticker, set()).add(e.date)
    on: List[float] = []
    off: List[float] = []
    for tk, bars in world.prices.items():
        if len(bars) < min_obs:
            continue
        nd = news_days.get(tk, set())
        for i in range(1, len(bars)):
            if bars[i - 1].close > 0 and bars[i].close > 0:
                r = abs(math.log(bars[i].close / bars[i - 1].close))
                (on if bars[i].date in nd else off).append(r)
    if not on or not off or np.mean(off) == 0:
        return None
    return float(np.mean(on) / np.mean(off))


def measure_couplings(world, min_observations: int = 60) -> CouplingDiagnostics:
    """Measure the macro->equity / FX / news coupling signatures on a world."""
    from .macro import (
        SECTOR_FX_EXPORT_BETA,
        SECTOR_RATE_DURATION_BETA,
    )

    sector_ret = _sector_mean_returns(world, min_observations)
    sectors = sorted(sector_ret)

    rate_align: Optional[float] = None
    if getattr(world, "policy_rates", None) and len(world.policy_rates) >= 2 and len(sectors) >= 3:
        rates = [r.rate for r in world.policy_rates]
        net = rates[-1] - rates[0]
        if net != 0.0:
            c = _xcorr([SECTOR_RATE_DURATION_BETA.get(s, 0.0) for s in sectors],
                       [sector_ret[s] for s in sectors])
            rate_align = c * (1.0 if net > 0 else -1.0)

    fx_align: Optional[float] = None
    if getattr(world, "fx_rates", None) and len(sectors) >= 3:
        path = next(iter(world.fx_rates.values()))
        if len(path) >= 2 and path[0].rate > 0:
            net_dep = (path[-1].rate - path[0].rate) / path[0].rate
            if net_dep != 0.0:
                c = _xcorr([SECTOR_FX_EXPORT_BETA.get(s, 0.0) for s in sectors],
                           [sector_ret[s] for s in sectors])
                fx_align = c * (1.0 if net_dep > 0 else -1.0)

    active_mask = getattr(world, "active_mask", None) or {}
    sq_acfs = [
        compute_moments(b, active=active_mask.get(t)).squared_return_acf_lag1
        for t, b in world.prices.items() if len(b) >= min_observations
    ]
    vol_clustering = float(np.mean(sq_acfs)) if sq_acfs else 0.0

    return CouplingDiagnostics(
        vol_clustering_mean=vol_clustering,
        news_day_vol_ratio=_news_day_vol_ratio(world, min_observations),
        rate_duration_alignment=rate_align,
        fx_export_alignment=fx_align,
    )


def validate_couplings(world, min_observations: int = 60) -> List[str]:
    """Return a list of coupling-signature failures (empty = all aligned).

    Only checks couplings that are actually present/active in the world.
    """
    d = measure_couplings(world, min_observations)
    failures: List[str] = []
    if d.rate_duration_alignment is not None and d.rate_duration_alignment < 0:
        failures.append(
            f"rate-duration sector tilt misaligned ({d.rate_duration_alignment:.3f} < 0)")
    if d.fx_export_alignment is not None and d.fx_export_alignment < 0:
        failures.append(
            f"FX-export sector tilt misaligned ({d.fx_export_alignment:.3f} < 0)")
    if d.news_day_vol_ratio is not None and d.news_day_vol_ratio < 1.0:
        failures.append(
            f"news days not more volatile than non-news ({d.news_day_vol_ratio:.3f} < 1)")
    return failures
