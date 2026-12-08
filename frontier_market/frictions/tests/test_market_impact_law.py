"""The square-root impact law: form, sourcing, and one reachable cap.

These tests pin the law's form (the exponent and the proportionality to the
name's own volatility cannot drift), its calibration anchors (a caller that
supplies no volatility pays 1.5 % at 100 % of ADV), and two properties that
are invisible from outside the function: the model applies no cap of its own,
so the caller's ``ExecutionConfig.max_impact`` binds in both directions, and a
name with no traded value returns the unbounded sentinel.

See the "square-root law of market impact" block in
``frictions/market_impact.py`` for the derivation and the sources (Toth et al.
2011; Almgren et al. 2005; Bouchaud et al. 2018).
"""

from __future__ import annotations

import math

import pytest

from frontier_market.frictions.market_impact import (
    DEFAULT_IMPACT_DAILY_VOL,
    IMPACT_SQRT_LAW_PREFACTOR,
    NO_LIQUIDITY_IMPACT,
    EnhancedMarketImpactModel,
)

TRADING_DAYS = 252


@pytest.fixture(scope="module")
def model() -> EnhancedMarketImpactModel:
    return EnhancedMarketImpactModel()


class TestTheLawHasTheRightForm:
    def test_impact_scales_as_the_square_root_of_participation(self, model):
        """Quadrupling participation must double impact, not quadruple it.

        The 1/2 exponent is the whole content of the square-root law; a linear
        model would pass a "bigger orders cost more" test just as happily.
        """
        v = 1_000_000.0
        one_pct = model.calculate_market_impact("X", 0.01 * v, v)
        four_pct = model.calculate_market_impact("X", 0.04 * v, v)
        assert four_pct == pytest.approx(2.0 * one_pct, rel=1e-9)

    def test_impact_is_proportional_to_the_name_s_volatility(self, model):
        """A twice-as-volatile name costs twice as much at equal participation."""
        v = 1_000_000.0
        calm = model.calculate_market_impact("X", 0.1 * v, v, volatility=0.01)
        jumpy = model.calculate_market_impact("X", 0.1 * v, v, volatility=0.02)
        assert jumpy == pytest.approx(2.0 * calm, rel=1e-9)

    def test_matches_the_closed_form(self, model):
        v, q, sigma = 5_000_000.0, 500_000.0, 0.018
        expected = IMPACT_SQRT_LAW_PREFACTOR * sigma * math.sqrt(q / v)
        assert model.calculate_market_impact(
            "X", q, v, volatility=sigma
        ) == pytest.approx(expected, rel=1e-12)


class TestCalibrationAnchors:
    def test_default_sigma_reproduces_the_legacy_coefficient(self):
        """``Y * sigma_default == 0.015`` to three decimals.

        A caller that cannot supply a volatility pays 1.5 % at 100 % of ADV;
        only volatility-aware callers pay by the name's own sigma.
        """
        assert IMPACT_SQRT_LAW_PREFACTOR * DEFAULT_IMPACT_DAILY_VOL == pytest.approx(
            0.015, abs=5e-5
        )

    def test_default_sigma_matches_the_calibrator_s_volatility_target(self):
        """The fallback sigma must describe the world this package generates.

        Annualized, ``DEFAULT_IMPACT_DAILY_VOL`` has to sit inside the same
        band ``synthetic.calibration`` enforces on the tape -- otherwise the
        impact model and the realism gate would disagree about how volatile a
        frontier name is. The assertion keeps the two constants together.
        """
        from frontier_market.synthetic.calibration import (
            StylizedFactTargets,
        )

        targets = StylizedFactTargets()
        annualized = DEFAULT_IMPACT_DAILY_VOL * math.sqrt(TRADING_DAYS)
        assert abs(annualized - targets.annual_vol_mean) <= (
            2.0 * targets.annual_vol_std
        ), (
            f"default impact sigma is {annualized:.3f} annualized, outside the "
            f"calibrator's {targets.annual_vol_mean} +/- "
            f"{2 * targets.annual_vol_std} band"
        )

    def test_prefactor_is_order_unity(self):
        """Y is an order-unity constant across every published estimate.

        A value outside [0.5, 1.0] means someone tuned the impact model to
        taste rather than to the literature; fail loudly and make them say so.
        """
        assert 0.5 <= IMPACT_SQRT_LAW_PREFACTOR <= 1.0


class TestTheModelNoLongerCapsItself:
    """An internal cap would make ``ExecutionConfig.max_impact`` unable to bind
    from above, without an error or a warning."""

    def test_impact_exceeds_the_legacy_010_ceiling_when_the_law_says_so(self, model):
        v = 1_000_000.0
        # 200x ADV: absurd, which is the point -- the model must report what
        # the law says and let the caller decide the ceiling.
        impact = model.calculate_market_impact("X", 200.0 * v, v, volatility=0.02)
        assert impact > 0.10, (
            f"model returned {impact:.4f}; an internal cap is back and "
            "ExecutionConfig.max_impact is inert again"
        )

    def test_impact_exceeds_the_legacy_015_tier_ceiling_too(self, model):
        v = 1_000_000.0
        impact = model.calculate_market_impact("X", 400.0 * v, v, volatility=0.025)
        assert impact > 0.15

    def test_no_liquidity_returns_the_unbounded_sentinel(self, model):
        """Zero traded value means participation is undefined, not small.

        A small constant here would sit below every configured cap, so a name
        that did not trade at all would produce a cheap fill and no saturation
        record. The sentinel is above any plausible ceiling, so the truncation
        is counted.
        """
        assert model.calculate_market_impact("X", 1_000.0, 0.0) == NO_LIQUIDITY_IMPACT
        assert NO_LIQUIDITY_IMPACT > 0.5


class TestExecutionStyleAdjustmentsSurvive:
    def test_aggressive_costs_more_and_patient_costs_less(self, model):
        v = 1_000_000.0
        base = model.calculate_market_impact("X", 0.1 * v, v)
        eager = model.calculate_market_impact("X", 0.1 * v, v, is_aggressive=True)
        patient = model.calculate_market_impact("X", 0.1 * v, v, urgency=0.1)
        assert eager > base > patient

    def test_absent_or_nonsense_volatility_falls_back(self, model):
        v = 1_000_000.0
        expected = model.calculate_market_impact(
            "X", 0.1 * v, v, volatility=DEFAULT_IMPACT_DAILY_VOL
        )
        for bad in (None, 0.0, -0.01):
            assert model.calculate_market_impact(
                "X", 0.1 * v, v, volatility=bad
            ) == pytest.approx(expected)
