"""The validation-ablation knobs: ``market_return_ar1``, ``garch_leverage_inverted``.

What these knobs are for
------------------------
The stylized-fact battery gates on seven facts. A fact's discriminating power can
only be measured against a matched null -- the same world with that one property
removed or reversed. Two of the daily facts are upper bounds:

    absence_of_linear_autocorrelation   mean|ACF(1..10)| <= 0.10
    leverage_effect                     corr(r_t,|r_{t+1}|) <= 0.05

An upper bound is passed by a generator that produces nothing, so a null for it
must add the effect, not remove it. That is what these two knobs do, and it is
why they could not be built out of the pre-existing ablation surface
(``vol_clustering=False`` and the two intraday configs), all of which remove.

What is and is not asserted here
--------------------------------
Bit-identity of the defaults is the load-bearing test: these knobs must not be
able to move a world that does not ask for them.

The knobs are targeted but **Not surgical** in the sense of a single-fact ablation
(one whose six non-targeted facts return numerically identical values), and the
tests below pin that as a known property rather than papering over it. The reason
is mathematical, not an implementation defect: `volatility_clustering` is ACF(1)
of |r|, so any linear dependence added to r is inherited by |r|. One cannot
violate the linear-autocorrelation fact without moving the clustering statistic.
That the daily facts are not independent is a property of the battery worth
knowing before anyone designs a "one knob, one fact" experiment on it.
"""
from __future__ import annotations

import numpy as np
import pytest

from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.stylized_facts import (
    validate_stylized_facts,
)
from frontier_market.synthetic.world import SyntheticMarket

BASE = dict(n_securities=12, build_indices=False, require_calibration=False,
            daily_only=True, vol_clustering=True)


def _facts(seed: int = 3, n_days: int = 400, **kw):
    world = SyntheticMarket.generate(seed=seed, n_days=n_days, **BASE, **kw)
    return {f.name: f for f in validate_stylized_facts(world).facts}


def _closes(seed: int = 3, n_days: int = 200, **kw):
    world = SyntheticMarket.generate(seed=seed, n_days=n_days, **BASE, **kw)
    return {t: [b.close for b in bars] for t, bars in world.prices.items()}


# ---------------------------------------------------------------------------
# 1. The defaults are inert -- the load-bearing guarantee.
# ---------------------------------------------------------------------------

def test_defaults_are_bit_identical_to_not_passing_the_knobs():
    """A world that does not ask for these knobs must be unchanged by them."""
    assert _closes() == _closes(market_return_ar1=0.0,
                                garch_leverage_inverted=False)


def test_ar1_zero_is_bit_identical_even_with_clustering_off():
    a = SyntheticMarket.generate(seed=5, n_days=150, n_securities=8,
                                 build_indices=False, require_calibration=False,
                                 daily_only=True)
    b = SyntheticMarket.generate(seed=5, n_days=150, n_securities=8,
                                 build_indices=False, require_calibration=False,
                                 daily_only=True, market_return_ar1=0.0)
    assert {t: [x.close for x in v] for t, v in a.prices.items()} == \
           {t: [x.close for x in v] for t, v in b.prices.items()}


def test_inverted_leverage_is_inert_without_vol_clustering():
    """The GJR term only exists under clustering, so the flip must do nothing."""
    kw = dict(n_securities=8, build_indices=False, require_calibration=False,
              daily_only=True)
    a = SyntheticMarket.generate(seed=7, n_days=150, **kw)
    b = SyntheticMarket.generate(seed=7, n_days=150, garch_leverage_inverted=True,
                                 **kw)
    assert {t: [x.close for x in v] for t, v in a.prices.items()} == \
           {t: [x.close for x in v] for t, v in b.prices.items()}


# ---------------------------------------------------------------------------
# 2. Each knob moves its target fact in the registered direction.
# ---------------------------------------------------------------------------

def test_ar1_raises_linear_autocorrelation_and_can_violate_the_fact():
    base = _facts()["absence_of_linear_autocorrelation"].measured
    strong = _facts(market_return_ar1=0.85)["absence_of_linear_autocorrelation"]
    assert strong.measured > base
    assert not strong.passed, (
        "market_return_ar1=0.85 must VIOLATE the linear-autocorrelation fact; "
        f"measured {strong.measured:.4f} against the 0.10 ceiling")


def test_inverted_leverage_flips_the_sign_of_the_leverage_correlation():
    base = _facts()["leverage_effect"].measured
    flipped = _facts(garch_leverage_inverted=True)["leverage_effect"].measured
    assert base < 0.0, "the shipped model must show the leverage effect"
    assert flipped > base, "inverting the asymmetry must raise the correlation"


# ---------------------------------------------------------------------------
# 3. Known limits, pinned so they are not rediscovered as surprises.
# ---------------------------------------------------------------------------

def test_ar1_also_moves_the_clustering_statistic_and_that_is_expected():
    """Not surgical, and cannot be: |r| inherits r's linear dependence.

    Pinned because a future reader will otherwise assume this knob is a clean
    single-fact ablation (one that leaves the other facts numerically identical).
    It is not, and the
    obstruction is mathematical rather than an implementation defect.
    """
    base = _facts()["volatility_clustering"].measured
    moved = _facts(market_return_ar1=0.85)["volatility_clustering"].measured
    assert moved > base * 1.5, (
        "expected the clustering statistic to be substantially inflated by "
        "added linear dependence; if this no longer holds, the confound "
        "documented here has changed and the battery design must be revisited")


def test_market_return_ar1_rejects_nonstationary_values():
    for bad in (1.0, -1.0, 1.5):
        with pytest.raises(ValueError, match="market_return_ar1"):
            PriceSimulator(seed=0, market_return_ar1=bad)


def test_inverted_leverage_keeps_the_variance_process_valid():
    """The flip must not be able to produce a negative conditional variance.

    This is why the knob is a sign flip rather than a negative
    ``garch_leverage``: a negative coefficient subtracts from the conditional
    variance and can drive it below zero, where ``math.sqrt`` raises.
    """
    closes = _closes(seed=11, garch_leverage_inverted=True, n_days=300)
    flat = np.array([c for series in closes.values() for c in series], dtype=float)
    assert np.all(np.isfinite(flat)) and np.all(flat > 0.0)
    # And the guard that makes the alternative unsafe is still in place.
    with pytest.raises(ValueError, match="garch_leverage must be non-negative"):
        PriceSimulator(seed=0, garch_leverage=-0.05)


# ---------------------------------------------------------------------------
# 4. The uniform tick grid -- the control for rounding-driven statistics.
# ---------------------------------------------------------------------------

def test_uniform_tick_rules_override_BOTH_methods():
    """The base class delegates to module functions, so one override is not enough.

    ``TickSizeRules.round_to_tick`` calls the module-level ``round_to_tick``,
    not ``self.get_tick_size``. A subclass overriding only the getter is
    silently inert. Pinned so ``UniformTickSizeRules`` keeps overriding both.
    """
    from frontier_market.core.regulatory.tick_sizes import (
        TickSizeRules, UniformTickSizeRules,
    )
    uni, tiered = UniformTickSizeRules(1e-6), TickSizeRules()
    assert uni.get_tick_size(45.0) == 1e-6
    assert tiered.get_tick_size(45.0) != 1e-6
    # The load-bearing one: rounding must actually use the uniform tick.
    assert uni.round_to_tick(45.0347291) != tiered.round_to_tick(45.0347291)
    assert abs(uni.round_to_tick(45.0347291) - 45.034729) < 1e-9
    assert uni.round_to_tick(45.0347291, "down") <= 45.0347291
    assert uni.round_to_tick(45.0347291, "up") >= 45.0347291
    with pytest.raises(ValueError):
        UniformTickSizeRules(0.0)


def test_uniform_tick_size_is_inert_by_default_and_bites_when_set():
    from frontier_market.synthetic.stylized_facts import (
        validate_stylized_facts,
    )
    kw = dict(n_securities=6, build_indices=False, require_calibration=False,
              vol_clustering=True, intraday_bar_interval_seconds=60.0)

    def zero_fraction(**extra):
        w = SyntheticMarket.generate(seed=2000, n_days=30, **kw, **extra)
        return validate_stylized_facts(w).summary["intraday_zero_return_fraction"]

    default = zero_fraction()
    assert zero_fraction(uniform_tick_size=None) == default, "None must be inert"
    fine = zero_fraction(uniform_tick_size=1e-6)
    # The shipped tiered grid rounds most 60-second moves to zero; a fine grid
    # must not. This is the measurement that proves the override reaches the
    # snapping site rather than merely existing.
    assert default > 0.5, f"expected a high zero fraction on the tiered grid, got {default}"
    assert fine < 0.01, f"expected a near-zero zero fraction on a fine grid, got {fine}"


def test_uniform_tick_size_has_no_effect_on_a_daily_only_world():
    """It plumbs into the intraday price path only -- so daily-only is untouched."""
    kw = dict(n_securities=6, build_indices=False, require_calibration=False,
              daily_only=True, vol_clustering=True)
    a = SyntheticMarket.generate(seed=2000, n_days=120, **kw)
    b = SyntheticMarket.generate(seed=2000, n_days=120, uniform_tick_size=1e-6, **kw)
    assert {t: [x.close for x in v] for t, v in a.prices.items()} == \
           {t: [x.close for x in v] for t, v in b.prices.items()}
