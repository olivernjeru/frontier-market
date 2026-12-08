"""``turnover_ratio`` sets the median, not the mean.

Why this exists
---------------
``DEFAULT_TURNOVER_RATIO = 4e-4`` sets the median: "~0.04% daily, ~10%
annualized" describes the typical day, not the average, and the average is
~60% higher: realized volume multiplies the
ratio by log-normal noise and by occasional spikes, and both leave the median
where it is set while pushing the mean up.

Measured (seed 7, 40 names, 252 days):

    median daily turnover  4.12e-4  = 1.03x the ratio  -> 10.4% annualized
    mean   daily turnover  6.49e-4  = 1.62x the ratio  -> 16.4% annualized

methodology
---------------------
The gap is Jensen's inequality on a log-normal multiplier, plus the spike
process -- not sampling noise:

* ``DEFAULT_VOLUME_LOG_STD`` is a log10 standard deviation, so the natural-log
  sigma is ``0.40 * ln(10) = 0.921`` and ``E[e^X] = e^(sigma^2 / 2) = 1.528``.
  A log-normal's mean exceeds its median by exactly that factor.
* Volume spikes fire on ``DEFAULT_VOLUME_SPIKE_PROB`` of days at
  ``DEFAULT_VOLUME_SPIKE_MULTIPLIER``: ``1 + 0.02 * (4 - 1) = 1.060``.

Product 1.620 against a measured 1.622 -- the model is understood, not merely
observed, which is what lets this test assert a tight band instead of a loose
one.

These tests fail if the volume model changes without the documentation
following, which is how the ambiguity survived in the first place.
"""

from __future__ import annotations

import math
import statistics as st

import pytest

from frontier_market.synthetic import prices as P
from frontier_market.synthetic.world import SyntheticMarket


@pytest.fixture(scope="module")
def daily_turnover() -> list[float]:
    world = SyntheticMarket.generate(
        seed=7, n_securities=40, n_days=252, daily_only=True
    )
    shares = {s.ticker: s.outstanding_shares for s in world.securities}
    return [
        bar.volume / shares[ticker]
        for ticker, bars in world.prices.items()
        for bar in bars
    ]


@pytest.mark.unit
def test_median_daily_turnover_matches_the_configured_ratio(daily_turnover):
    """The knob means what the docstring says it means -- for the median."""
    ratio = st.median(daily_turnover) / P.DEFAULT_TURNOVER_RATIO
    assert ratio == pytest.approx(1.0, abs=0.10), (
        f"median daily turnover is {ratio:.2f}x the configured ratio; "
        "turnover_ratio is documented as the median level"
    )


@pytest.mark.unit
def test_mean_daily_turnover_is_inflated_by_the_predicted_factor(daily_turnover):
    """The mean/median gap must equal the model's own arithmetic.

    Asserting the prediction rather than the literal 1.62 keeps the test
    honest if someone retunes the noise or the spike process: the band moves
    with the parameters, and only an unexplained gap fails.
    """
    sigma_ln = P.DEFAULT_VOLUME_LOG_STD * math.log(10)
    jensen = math.exp(sigma_ln**2 / 2)
    spikes = 1 + P.DEFAULT_VOLUME_SPIKE_PROB * (
        P.DEFAULT_VOLUME_SPIKE_MULTIPLIER - 1
    )
    predicted = jensen * spikes

    measured = st.mean(daily_turnover) / P.DEFAULT_TURNOVER_RATIO
    assert measured == pytest.approx(predicted, rel=0.05), (
        f"mean turnover is {measured:.3f}x the configured ratio but the volume "
        f"model predicts {predicted:.3f}x (Jensen {jensen:.3f} x spikes "
        f"{spikes:.3f}). An unexplained gap means the volume model changed."
    )


@pytest.mark.unit
def test_annualized_turnover_brackets_the_documented_figures(daily_turnover):
    """Both published numbers, pinned together so neither drifts alone."""
    median_annual = st.median(daily_turnover) * 252
    mean_annual = st.mean(daily_turnover) * 252

    assert median_annual == pytest.approx(0.104, abs=0.015), (
        "the ~10% annualized median in prices.py / world.py no longer holds"
    )
    assert mean_annual == pytest.approx(0.164, abs=0.025), (
        "the ~16% annualized mean in prices.py / world.py no longer holds"
    )
    assert mean_annual > median_annual, (
        "a right-skewed volume distribution must have mean above median"
    )
