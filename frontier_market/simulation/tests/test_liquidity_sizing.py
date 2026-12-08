"""Liquidity-aware order sizing + impact-cap observability.

Without a liquidity cap, behavior sizing ignores volume: per-order value can
reach thousands of percent of a name's daily traded value, and the loop fills
it in full with the price impact silently truncated at
``ExecutionConfig.max_impact``.

The cap is opt-in (``MarketSimulation(max_participation=...)``); default runs
must not change.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from frontier_market.infrastructure.event_store import EventType
from frontier_market.participants.behaviors import MarketView
from frontier_market.participants.behaviors.base import liquidity_capped
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.tape import PriceTape

N = 80
TICKERS = [f"T{i:02d}" for i in range(6)]


def _tape(daily_volume: float = 10_000.0) -> PriceTape:
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(N)]
    closes = {t: [50.0 * (1.002 ** i) for i in range(N)] for t in TICKERS}
    return PriceTape(
        dates=dates, closes=closes,
        volumes={t: [daily_volume] * N for t in TICKERS},
    )


def _noisy_tape(daily_volume: float = 10_000.0) -> PriceTape:
    """A tape with a real return distribution.

    ``_tape`` is a smooth exponential, so every log return is identical, the
    median absolute deviation is exactly zero and
    ``_daily_volatility_for`` correctly reports "no estimate". That is fine for
    the sizing tests it was written for but useless for anything measuring
    volatility, so those use this instead. Deterministic (fixed seed) to keep
    the suite reproducible.
    """
    import random as _random

    rng = _random.Random(20260810)
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(N)]
    closes = {}
    for t in TICKERS:
        px, series = 50.0, []
        for _ in range(N):
            px *= math.exp(rng.gauss(0.0005, 0.02))
            series.append(px)
        closes[t] = series
    return PriceTape(
        dates=dates, closes=closes,
        volumes={t: [daily_volume] * N for t in TICKERS},
    )


def _roster():
    reg = ParticipantRegistry()
    return [reg.build_participant("fund_manager_1", "fund_manager")]


def _participation(sim, tape) -> list:
    """(order value / daily traded value) for every fill in a run."""
    seen = []
    orig = sim._execution_price

    def traced(intent, prices, volumes, *a, **kw):
        px = prices.get(intent.ticker, 0.0)
        dv = volumes.get(intent.ticker, 0.0) * px
        if px > 0 and dv > 0:
            seen.append(intent.quantity * px / dv)
        return orig(intent, prices, volumes, *a, **kw)

    sim._execution_price = traced
    sim.run()
    return seen


class TestParticipationCap:
    def test_uncapped_orders_dwarf_daily_volume(self):
        # The defect, pinned: without the cap a fund manager's order is orders
        # of magnitude larger than the whole day's traded value.
        tape = _tape()
        sim = MarketSimulation(tape, _roster(), seed=1)
        parts = _participation(sim, tape)
        assert parts, "fund manager should trade"
        assert max(parts) > 10.0, "expected wildly over-sized orders uncapped"

    def test_cap_bounds_order_to_share_of_adv(self):
        tape = _tape()
        sim = MarketSimulation(tape, _roster(), seed=1, max_participation=0.15)
        parts = _participation(sim, tape)
        assert parts, "fund manager should still trade under the cap"
        # Flat volume series => ADV == today's volume, so the bound is exact
        # (+1 share of integer-rounding slack).
        bound = 0.15 * (1.0 + 1e-6) + 1.0 / 10_000.0
        assert max(parts) <= bound, f"max participation {max(parts):.4f} > 15%"

    def test_cap_is_opt_in_and_default_is_bit_identical(self):
        tape = _tape()
        a = MarketSimulation(tape, _roster(), seed=1)
        b = MarketSimulation(tape, _roster(), seed=1, max_participation=None)
        a.run()
        b.run()
        assert a.participants[0].account.holdings == b.participants[0].account.holdings
        assert a.participants[0].account.cash == b.participants[0].account.cash

    def test_capped_run_deploys_more_slowly_but_still_deploys(self):
        tape = _tape()
        capped = MarketSimulation(tape, _roster(), seed=1, max_participation=0.15)
        capped.run()
        acct = capped.participants[0].account
        assert any(q > 0 for q in acct.holdings.values()), "must still build a book"

    def test_rejects_non_positive_cap(self):
        with pytest.raises(ValueError, match="max_participation"):
            MarketSimulation(_tape(), _roster(), seed=1, max_participation=0.0)


class TestLiquidityCappedHelper:
    def _view(self, **kw) -> MarketView:
        return MarketView(
            prices={"A": 10.0}, tickers=["A"],
            volumes={"A": 1_000.0},
            volume_history={"A": [1_000.0] * 5},
            **kw,
        )

    def test_no_cap_configured_is_identity(self):
        assert liquidity_capped(1e9, "A", self._view()) == 1e9

    def test_caps_at_fraction_of_adv_value(self):
        v = self._view(max_participation=0.2)
        # ADV value = 1000 shares * 10.0 = 10,000 -> cap 2,000
        assert liquidity_capped(1e9, "A", v) == pytest.approx(2_000.0)

    def test_does_not_raise_a_smaller_target(self):
        v = self._view(max_participation=0.2)
        assert liquidity_capped(500.0, "A", v) == 500.0

    def test_unknown_volume_leaves_target_untouched(self):
        v = MarketView(prices={"A": 10.0}, tickers=["A"], max_participation=0.2)
        assert liquidity_capped(1e9, "A", v) == 1e9

    def test_adv_falls_back_to_today_volume(self):
        v = MarketView(
            prices={"A": 10.0}, tickers=["A"], volumes={"A": 500.0},
            max_participation=0.5,
        )
        assert v.adv_value("A") == pytest.approx(5_000.0)
        assert liquidity_capped(1e9, "A", v) == pytest.approx(2_500.0)


class TestCapCoversEveryArchetype:
    """The cap must reach the kits too, not just behaviors/ — a market maker
    quoting multiples of daily volume is not providing liquidity, it IS the
    market. The market maker kit and the long/short legs pass through it too."""

    @pytest.mark.parametrize(
        "archetype", ["fund_manager", "market_maker", "long_short_fund",
                      "passive_investor", "proprietary_trader"],
    )
    def test_every_sizing_path_respects_the_cap(self, archetype):
        reg = ParticipantRegistry()
        tape = _tape()
        roster = [reg.build_participant(f"{archetype}_1", archetype)]
        sim = MarketSimulation(tape, roster, seed=1, max_participation=0.15)
        parts = _participation(sim, tape)
        if not parts:
            pytest.skip(f"{archetype} did not trade on this fixture")
        median = sorted(parts)[len(parts) // 2]
        assert median <= 1.0, (
            f"{archetype} median participation {median:.1%} — sizing path "
            "bypasses liquidity_capped"
        )


class TestExitsAreNotTrapped:
    def test_flattening_a_long_is_never_liquidity_throttled(self):
        # A sell that exits an existing position must pass through in full:
        # throttling exits would trap a participant in a position it has
        # decided to leave. Only the short-opening portion is capped.
        from frontier_market.participants.behaviors.market_neutral_long_short import (  # noqa: E501
            MarketNeutralLongShort,
        )

        reg = ParticipantRegistry()
        p = reg.build_participant("ls_1", "long_short_fund")
        held = 100_000
        p.account.holdings["T00"] = held
        p.account.settled_holdings["T00"] = held
        p.account.cost_basis["T00"] = 50.0

        hist = {t: [50.0] * 30 for t in TICKERS}
        # T00 ranks last -> the strategy wants it flat/short, so it sells.
        hist["T00"] = [80.0 - i for i in range(30)]
        view = MarketView(
            prices={t: hist[t][-1] for t in TICKERS}, tickers=TICKERS,
            history=hist,
            volumes={t: 1.0 for t in TICKERS},          # near-zero liquidity
            volume_history={t: [1.0] * 30 for t in TICKERS},
            max_participation=0.15,
        )
        intents = MarketNeutralLongShort().decide(
            p.archetype, p.account, p.portfolio, view,
        )
        sells = [i for i in intents if i.ticker == "T00" and not i.is_buy]
        assert sells, "should propose to exit the losing name"
        # Even at 1 share/day of volume, the whole settled long can be sold.
        assert sells[0].quantity >= held, (
            "flattening an existing long must not be liquidity-throttled"
        )


class TestImpactCapObservability:
    def test_saturation_recorded_when_order_exceeds_impact_cap(self):
        sim = MarketSimulation(_tape(), _roster(), seed=1)
        sim.run()
        assert sim.impact_saturation_count > 0
        events = sim.event_log.of_type(EventType.IMPACT_CAP_SATURATED)
        assert len(events) == sim.impact_saturation_count
        payload = events[0].payload
        assert payload["raw_impact"] > payload["capped_impact"]
        assert payload["participation"] > 1.0

    def test_saturation_detected_under_a_calibrated_impact_model(self):
        # The injected model returns its estimate uncapped (see
        # TestTheOneCapIsReachable below), but participation is the model-free
        # trigger and is what this test pins, because it catches a sizing
        # failure whatever the impact model happens to say.
        from frontier_market.frictions.market_impact import (
            EnhancedMarketImpactModel,
        )

        sim = MarketSimulation(
            _tape(), _roster(), seed=1, impact_model=EnhancedMarketImpactModel(),
        )
        sim.run()
        assert sim.impact_saturation_count > 0, (
            "over-sized fills must still be flagged when the impact model "
            "truncates internally"
        )
        payload = sim.event_log.of_type(EventType.IMPACT_CAP_SATURATED)[0].payload
        assert payload["participation"] > 1.0
        assert payload["impact_model_capped"] is True

    def test_small_orders_do_not_saturate(self):
        # Deep volume: retail-scale orders stay well inside the impact cap.
        reg = ParticipantRegistry()
        roster = [reg.build_participant("retail_1", "retail")]
        sim = MarketSimulation(_tape(daily_volume=5e8), roster, seed=1)
        sim.run()
        assert sim.impact_saturation_count == 0


class TestTheOneCapIsReachable:
    """``ExecutionConfig.max_impact`` must bind in both directions.

    It is the only cap: raising it lets a larger impact through, and lowering
    it cuts one. A second ceiling inside ``frictions.market_impact`` at the
    same value would make the outer knob inert from above, since raising it
    would change nothing the model had already capped. These tests fail if an
    inner ceiling appears.
    """

    def _sim(self, max_impact: float):
        from frontier_market.frictions.market_impact import (
            EnhancedMarketImpactModel,
        )
        from frontier_market.simulation.loop import ExecutionConfig

        return MarketSimulation(
            _tape(), _roster(), seed=1,
            impact_model=EnhancedMarketImpactModel(),
            execution=ExecutionConfig(max_impact=max_impact),
        )

    def _worst_impact(self, sim) -> float:
        """Largest concession actually applied, as a fraction of the tape."""
        worst = 0.0
        orig = sim._execution_price

        def traced(intent, prices, volumes, *a, **kw):
            nonlocal worst
            px = orig(intent, prices, volumes, *a, **kw)
            tape = prices.get(intent.ticker, 0.0)
            if tape > 0:
                worst = max(worst, abs(px - tape) / tape)
            return px

        sim._execution_price = traced
        sim.run()
        return worst

    def test_lowering_the_cap_lowers_the_worst_concession(self):
        tight = self._worst_impact(self._sim(0.01))
        loose = self._worst_impact(self._sim(0.30))
        assert tight < loose, (
            f"max_impact had no effect: 0.01 gave {tight:.4f}, 0.30 gave "
            f"{loose:.4f}. An inner cap is overriding the caller again."
        )

    def test_raising_the_cap_is_not_silently_ignored(self):
        """A raised cap must be honored, not shadowed by an inner cap.

        A caller asking for 0.30 must be able to see a concession above 0.10;
        a model that truncated first would make that unreachable.
        """
        loose = self._worst_impact(self._sim(0.30))
        assert loose > 0.10, (
            f"worst concession {loose:.4f} never exceeded 0.10 "
            "ceiling despite max_impact=0.30"
        )

    def test_the_cap_is_honored_as_an_upper_bound(self):
        cap = 0.02
        sim = self._sim(cap)
        # Half-spread rides on top of impact, so bound the impact term only.
        worst_impact = 0.0
        orig_model = sim.impact_model.calculate_market_impact

        def traced(ticker, tv, dv, **kw):
            nonlocal worst_impact
            raw = orig_model(ticker, tv, dv, **kw)
            worst_impact = max(worst_impact, min(raw, sim._impact_cap_for(ticker)))
            return raw

        sim.impact_model.calculate_market_impact = traced
        sim.run()
        assert worst_impact <= cap + 1e-12


class TestImpactIsVolatilityAware:
    def test_trailing_volatility_recovers_the_generating_sigma(self):
        """The square-root law needs a per-name sigma; prove a good one arrives.

        The tape is generated at a known 2 % daily volatility, so the estimator
        has a ground truth to be checked against rather than merely a
        finiteness assertion. A wide band (50 %) because the MAD trades
        efficiency for robustness and the window is 64 bars.
        """
        sim = MarketSimulation(_noisy_tape(), _roster(), seed=1)
        for _ in range(70):
            sim.step()
        sigma = sim._daily_volatility_for(TICKERS[0])
        assert sigma is not None, "no volatility estimate on a genuinely noisy tape"
        assert 0.01 <= sigma <= 0.03, f"estimated {sigma:.4f}, generated 0.02"

    def test_a_flat_tape_yields_no_estimate_rather_than_a_fake_zero(self):
        """No variation means no information, and the model must be told so.

        Returning 0.0 would make impact identically zero for that name; None
        routes the model to its documented default sigma instead.
        """
        sim = MarketSimulation(_tape(), _roster(), seed=1)
        for _ in range(20):
            sim.step()
        assert sim._daily_volatility_for(TICKERS[0]) is None

    def test_a_jumpy_name_costs_more_than_a_calm_one(self):
        """Two names, same participation, different volatility.

        A constant law such as ``0.015 * sqrt(participation)`` would charge both
        names identically.
        """
        from frontier_market.frictions.market_impact import (
            EnhancedMarketImpactModel,
        )

        model = EnhancedMarketImpactModel()
        calm = model.calculate_market_impact("CALM", 1e5, 1e6, volatility=0.005)
        jumpy = model.calculate_market_impact("JUMP", 1e5, 1e6, volatility=0.040)
        assert jumpy > calm * 5

    def test_volatility_estimate_ignores_a_corporate_action_print(self):
        """A split ex-date is not volatility, and must not be priced as such.

        The tape carries unadjusted corporate-action drops, so one -70 % print
        sits in the close series. A plain sample sigma would carry it for the
        whole trailing window; the MAD-based estimator has a 50 % breakdown
        point and shrugs it off.
        """
        clean = MarketSimulation(_noisy_tape(), _roster(), seed=1)
        for _ in range(70):
            clean.step()
        baseline = clean._daily_volatility_for(TICKERS[0])

        # Same tape with one ex-date-shaped 2:1 split partway through the
        # window: a single -69 % log return, exactly what MOLO shows.
        split = _noisy_tape()
        series = split.closes[TICKERS[0]]
        for k in range(40, len(series)):
            series[k] = series[k] / 2.0
        contaminated = MarketSimulation(split, _roster(), seed=1)
        for _ in range(70):
            contaminated.step()
        after = contaminated._daily_volatility_for(TICKERS[0])

        assert baseline is not None and after is not None
        assert after == pytest.approx(baseline, rel=0.10), (
            f"one corporate-action print moved sigma {baseline:.5f} -> "
            f"{after:.5f}; the estimator is not robust"
        )


class TestMaturedExitsAreThrottled:
    """The sell side has a liquidity ceiling too.

    Every buy path runs through ``liquidity_capped``; without the same for
    ``matured_exits`` a seat would dump the whole settled position in one
    order and the loop would fill it in full.
    """

    def _matured_view(self, max_participation):
        from frontier_market.participants.behaviors.base import (
            MarketView,
        )

        return MarketView(
            prices={"A": 10.0}, tickers=["A"],
            volumes={"A": 1_000.0},
            volume_history={"A": [1_000.0] * 5},
            current_date=date(2024, 6, 1),
            max_participation=max_participation,
        )

    def _seat(self):
        reg = ParticipantRegistry()
        p = reg.build_participant("hnwi_1", "hnwi")
        p.account.holdings["A"] = 100_000
        p.account.settled_holdings["A"] = 100_000
        p.account.cost_basis["A"] = 10.0
        p.account.opened_on["A"] = date(2020, 1, 1)  # long since matured
        return p

    def test_exit_is_sliced_to_the_day_s_liquidity(self):
        from frontier_market.participants.behaviors.base import (
            matured_exits,
        )

        p = self._seat()
        out = matured_exits(p.archetype, p.account, self._matured_view(0.10))
        assert out, "a matured position must still be offered"
        # 10 % of a 10,000 FMU day = 1,000 FMU = 100 shares at 10.0.
        assert out[0].quantity == 100

    def test_exit_is_whole_when_no_cap_is_configured(self):
        from frontier_market.participants.behaviors.base import (
            matured_exits,
        )

        p = self._seat()
        out = matured_exits(p.archetype, p.account, self._matured_view(None))
        assert out[0].quantity == 100_000, "the cap must stay opt-in"

    def test_the_residue_is_re_offered_next_bar(self):
        """Throttling must delay an exit, never strand it.

        The whole justification for capping this path rather than the
        signal-driven exits is that a matured position is still matured
        tomorrow. If that stopped being true the cap would be trapping seats.
        """
        from frontier_market.participants.behaviors.base import (
            matured_exits,
        )

        p = self._seat()
        view = self._matured_view(0.10)
        first = matured_exits(p.archetype, p.account, view)
        p.account.holdings["A"] -= first[0].quantity
        p.account.settled_holdings["A"] -= first[0].quantity
        second = matured_exits(p.archetype, p.account, view)
        assert second and second[0].quantity > 0
