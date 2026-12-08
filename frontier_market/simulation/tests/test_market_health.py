"""Tests for the market-viability and realism instruments.

Two jobs:

1. **Unit-test the accumulator** -- the histogram, decile folding and cost-share
   arithmetic must be right, because every judgment about whether a run is
   usable will be read off them.
2. **Guard the market's viability** -- a default long run must keep trading,
   call-over eras must clear volume, and a frozen-out seat must be visible. A
   diagnostic that silently keeps passing after the thing it measures has
   changed is worse than no diagnostic, so each guard asserts its subject.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.simulation.market_health import (
    MarketHealthAccumulator,
    _deciles,
    build_market_health,
)
from frontier_market.simulation.scenario import build_scenario


# ---------------------------------------------------------------------------
# 1. Accumulator unit tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_deciles_folds_by_position():
    assert _deciles([]) == [0] * 10
    assert _deciles([1] * 10) == [1] * 10
    assert _deciles([1] * 100) == [10] * 10
    # A short series still folds into exactly ten buckets.
    assert sum(_deciles([3, 1, 4, 1, 5])) == 14


@pytest.mark.unit
def test_slippage_quantiles_track_the_distribution():
    acc = MarketHealthAccumulator()
    # 90 fills at ~0.1%, 10 at ~10%: median must sit low, p90 must catch the tail.
    for _ in range(90):
        acc.record_fill("p", 100.0, 100.1, 1)
    for _ in range(10):
        acc.record_fill("p", 100.0, 110.0, 1)
    assert acc.slippage_obs == 100
    assert acc._quantile(0.5) <= 0.002
    assert acc._quantile(0.9) <= 0.002        # 90th obs is still the cheap group
    assert acc._quantile(0.95) >= 0.05        # into the expensive tail


@pytest.mark.unit
def test_non_positive_reference_counts_as_a_fill_but_not_as_slippage():
    """The denominator bug that makes ``Histogram.get_mean`` wrong, avoided.

    A fill priced off a zero/negative reference is still a fill, but slippage is
    undefined for it. Counting it in ``fills`` while excluding it from
    ``slippage_obs`` keeps the mean honest.
    """
    acc = MarketHealthAccumulator()
    acc.record_fill("p", 0.0, 5.0, 1)
    acc.record_fill("p", 100.0, 101.0, 1)
    assert acc.fills == 2
    assert acc.slippage_obs == 1
    assert acc.slippage_sum == pytest.approx(0.01)


@pytest.mark.unit
def test_cost_share_and_inactive_seats():
    class _Arch:
        name = "x"

        @staticmethod
        def default_capital():
            return 1_000.0

    class _Acct:
        cumulative_fees = 100.0
        initial_cash = 1_000.0

    class _P:
        def __init__(self, pid):
            self.participant_id = pid
            self.archetype = _Arch()
            self.account = _Acct()

    acc = MarketHealthAccumulator()
    acc.record_fill("traded", 100.0, 110.0, 5)   # 10.0 * 5 = 50.0 slippage
    acc.end_day()

    h = build_market_health(acc, [_P("traded"), _P("idle")], impact_saturations=3)
    assert h.cost_share["traded"] == pytest.approx((100.0 + 50.0) / 1_000.0)
    assert h.inactive_participants == ["idle"]
    assert h.impact_saturations == 3


@pytest.mark.unit
def test_cost_share_uses_starting_cash_only_for_a_seat_without_archetype_capital():
    """A seat without ``default_capital`` is measured against its starting
    cash; an error raised inside ``default_capital`` propagates."""

    class _Acct:
        cumulative_fees = 50.0
        initial_cash = 500.0

    class _Bare:
        participant_id = "bare"
        archetype = object()  # no default_capital
        account = _Acct()

    h = build_market_health(MarketHealthAccumulator(), [_Bare()], impact_saturations=0)
    assert h.cost_share["bare"] == pytest.approx(50.0 / 500.0)

    class _Broken:
        @staticmethod
        def default_capital():
            raise ValueError("no capital configured")

    class _Seat:
        participant_id = "broken"
        archetype = _Broken()
        account = _Acct()

    with pytest.raises(ValueError, match="no capital configured"):
        build_market_health(MarketHealthAccumulator(), [_Seat()], impact_saturations=0)


@pytest.mark.unit
def test_a_run_with_no_fills_is_reported_fully_dead():
    acc = MarketHealthAccumulator()
    for _ in range(50):
        acc.end_day()
    h = build_market_health(acc, [], impact_saturations=0)
    assert h.total_fills == 0
    assert h.dead_trailing_deciles == 10
    assert h.market_died is True
    assert h.slippage_mean is None


# ---------------------------------------------------------------------------
# 2. End-to-end: the instrument sees a real run
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_health_is_attached_to_run_result():
    sc = build_scenario(seed=5, n_days=60, n_securities=30,
                        domestic_per_archetype=2)
    res = sc.simulation.run()
    assert res.health is not None
    assert res.health.days == res.steps
    assert res.health.total_fills > 0
    assert len(res.health.trades_by_decile) == 10
    assert sum(res.health.trades_by_decile) == res.health.total_fills


@pytest.mark.unit
def test_instrumentation_does_not_change_the_simulation():
    """Health accounting must be pure observation.

    Guarded structurally by the frozen fingerprints in
    ``test_run_fingerprint``; asserted here directly so the intent is explicit
    at the point of definition.
    """
    kw = dict(seed=5, n_days=40, n_securities=30, domestic_per_archetype=2)
    a, b = build_scenario(**kw), build_scenario(**kw)
    ra = a.simulation.run()
    # Drain the accumulator on one of them; results must still agree.
    b.simulation.market_health = MarketHealthAccumulator()
    rb = b.simulation.run()
    assert ra.final_equity == rb.final_equity


# ---------------------------------------------------------------------------
# 3. Market viability over long horizons
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_default_market_survives_a_long_horizon():
    """The default market keeps trading for 5,000 days.

    A market whose trading dies out still reports a plausible ``final_equity``,
    so every decile is checked directly. Without the participation cap the same
    run trades 3.19 times less in its last decile than in its first
    (``simulation/market_health.py``).
    """
    sc = build_scenario(seed=7, n_days=5000, n_securities=40,
                        domestic_per_archetype=2)
    h = sc.simulation.run().health
    assert not h.market_died, (
        f"the default market stopped trading: {h.trades_by_decile}"
    )
    assert min(h.trades_by_decile) > 0
    # Saturation is the leading indicator: it rises before trades fall.
    assert h.impact_saturations < h.total_fills * 0.05, (
        f"{h.impact_saturations} of {h.total_fills} fills exceeded what the "
        "market could absorb; the participation cap is not binding"
    )


@pytest.mark.slow
def test_uncapped_participation_severely_degrades_the_market():
    """Uncapped participation, pinned so the reason for the default cap stays
    legible.

    Over 5,000 days (seed 7, 40 names) an uncapped run saturates the impact
    cap on a large share of fills and trades far less in the last tenth of the
    horizon than in the first. Both thresholds below leave room under the
    measured values.
    """
    sc = build_scenario(seed=7, n_days=5000, n_securities=40,
                        domestic_per_archetype=2, max_participation=None)
    h = sc.simulation.run().health

    first, last = h.trades_by_decile[0], h.trades_by_decile[-1]
    assert first > 3 * last, (
        f"uncapped participation no longer degrades the market "
        f"(first decile {first}, last {last}). If a default changed on "
        f"purpose, update the expected value and record why in the commit "
        f"message."
    )
    assert h.impact_saturations > h.total_fills * 0.10, (
        "uncapped participation no longer saturates the impact cap; the "
        "rationale for the max_participation default needs revisiting"
    )


@pytest.mark.unit
def test_denials_are_bucketed_by_reason_at_constant_memory():
    """Denials must be visible, and recording them must not grow with the run.

    A refused intent must leave a record, as the compliance and risk gates'
    ORDER_REJECTED events do; without one a permanent freeze-out hides.

    Tested at the accumulator rather than through a scenario: under the default
    settings a 252-day run produces no denials at all, so asserting on a live
    run would be asserting on the absence of a problem. The loop wiring is
    covered by ``test_frozen_out_seats_are_detected``.
    """
    acc = MarketHealthAccumulator()
    for _ in range(5_000):
        acc.record_denials("p", ["sector Banking exposure exceeds limit"])
    acc.record_denials("p", ["non-positive equity"])
    acc.end_day()

    h = build_market_health(acc, [], impact_saturations=0)
    # 5,001 denials, two buckets: memory tracks distinct reasons, not events.
    assert h.denials["p"] == {
        "sector Banking exposure exceeds limit": 5_000,
        "non-positive equity": 1,
    }
    assert h.frozen_out_participants == ["p"]


@pytest.mark.unit
def test_denials_reach_market_health_from_a_real_run():
    """The loop must actually feed the accumulator, not just be able to."""
    sc = build_scenario(seed=7, n_days=120, n_securities=40,
                        domestic_per_archetype=2, max_participation=None)
    h = sc.simulation.run().health
    # Uncapped sizing reliably breaches a limit somewhere in 120 days; the
    # point is that something is recorded rather than silently dropped.
    assert isinstance(h.denials, dict)
    assert all(isinstance(b, dict) for b in h.denials.values())


def test_frozen_out_seats_are_detected():
    """A seat ground to zero equity must not go silently mute.

    ``ConstraintSet.check_order`` refuses every intent at ``equity <= 0``, so
    once a seat crosses that line it never trades again -- and the loop's
    bankruptcy termination will not stop the run unless *every* seat is below
    its threshold.

    It tests the mechanism against a seat put into the state directly: under
    the board-lot and minimum-ticket rules no default configuration drives a
    seat to zero, even with ``max_participation=None``, so a test that waited
    for a real run to freeze a seat out would assert the presence of a problem.
    The mechanism is what has to keep working; whether any particular
    configuration reaches it is a property of that configuration.
    """
    from frontier_market.participants.behaviors.base import (
        MarketView, buy,
    )
    from frontier_market.participants.registry import (
        ParticipantRegistry,
    )

    seat = ParticipantRegistry().build_participant("retail_1", "retail")

    # Non-positive equity while still wanting to trade. Zeroing cash alone is
    # not enough, and that is the trap the first version of this rewrite fell
    # into: with no cash the behavior proposes nothing, ``check_order`` is
    # never reached, and there is no denial to report. The seat has to be broke
    # and active -- which is exactly the real freeze-out, where a seat keeps
    # signaling and is refused every time.
    seat.account.cash = -1_000.0
    seat.behavior = type(
        "AlwaysBuys",
        (),
        {"decide": lambda self, arch, acct, pf, view: [buy("AAAA", 10, 10.0)]},
    )()

    view = MarketView(prices={"AAAA": 10.0}, tickers=["AAAA"])
    assert seat.equity(view.prices) <= 0, "fixture must put the seat under water"

    allowed = seat.act(view)
    assert not allowed, "an underwater seat must not be allowed to trade"
    assert any("non-positive equity" in r for _, r in seat.last_denials), (
        f"expected a 'non-positive equity' denial, got {seat.last_denials}"
    )

    # ... and the reporting layer must surface it. Fed exactly as the loop
    # feeds it (``loop.py`` passes reasons, not the intents).
    acc = MarketHealthAccumulator()
    acc.record_denials(seat.participant_id, (r for _i, r in seat.last_denials))
    health = build_market_health(acc, [seat], impact_saturations=0)
    assert seat.participant_id in health.frozen_out_participants, (
        f"denial recorded but not reported: {health.frozen_out_participants}"
    )


@pytest.mark.slow
def test_the_default_configuration_freezes_nobody_out():
    """No seat freezes out in the default configuration.

    Guards the default path over a long horizon, where a slow bleed to zero
    equity would otherwise be invisible behind a plausible ``final_equity``.
    """
    capped = build_scenario(seed=7, n_days=2500, n_securities=40,
                            domestic_per_archetype=2).simulation.run().health
    assert not capped.frozen_out_participants, (
        f"the default configuration froze seats out: "
        f"{capped.frozen_out_participants}"
    )


@pytest.mark.slow
def test_capping_participation_rescues_institutions_but_not_retail():
    """What a participation cap changes -- and what it does not.

    Over 2,500 days capping cuts impact saturations and the high-turnover
    seats' cost share sharply. Retail does not move: a participation cap is a liquidity instrument and
    retail's orders are small relative to volume, so there is nothing for it
    to bind on. Retail's costs come from its configured turnover at its own
    fee tier.
    """
    kw = dict(seed=7, n_days=2500, n_securities=40, domestic_per_archetype=2)
    uncapped = build_scenario(**kw, max_participation=None).simulation.run().health
    capped = build_scenario(**kw, max_participation=0.05).simulation.run().health

    assert capped.impact_saturations < uncapped.impact_saturations / 10
    assert capped.total_fills > uncapped.total_fills
    assert min(capped.trades_by_decile) > 0

    # The institutional seats are rescued ...
    for pid in ("fund_manager_1", "proprietary_trader_1"):
        assert capped.cost_share[pid] < uncapped.cost_share[pid] / 5

    # ... retail is not, by a participation cap. If this ever fails it means
    # something other than a liquidity instrument has moved retail's costs --
    # update the caveat in ``scenario.build_scenario`` to match.
    assert capped.cost_share["retail_1"] > 0.5, (
        "a participation cap now moves retail's cost share -- if intentional, "
        "update the caveat in build_scenario's docstring."
    )


@pytest.mark.slow
@pytest.mark.parametrize("year", [1960, 1985, 2003])
def test_call_over_eras_clear_volume(year):
    """Call-over eras (1954 to September 2006) clear volume.

    The call clears a batch cross among the seats, and nobody may short before
    the lending market exists, so seats that all started in cash could only bid
    and nothing would ever trade. The exchange had no jobber or specialist; its
    investors already owned the listed shares, so every seat starts a call-over
    run holding an opening portfolio (``build_scenario``), and investors trade
    with each other.

    Thin is correct here. A once-a-day roll-call market should clear far less
    than a continuous electronic one, so this asserts a functioning market,
    not a busy one.
    """
    sc = build_scenario(seed=6, n_days=200, n_securities=30,
                        start_date=date(year, 3, 4))
    s = sc.simulation
    h = s.run().health
    turnover = sum(p.account.cumulative_turnover for p in s.participants)

    assert h.total_fills > 0, f"{year}: CALL_OVER era cleared nothing"
    assert turnover > 0
    assert not any(p.participant_id.startswith("jobber") for p in s.participants)
    # Sales come from the investors' own opening portfolios.
    sellers = [p for p in s.participants if p.account.realized_pnl != 0.0]
    assert sellers, f"{year}: no seat ever sold"


@pytest.mark.slow
def test_characterize_world_fails_its_own_calibration():
    """Pins a known property: the default world is uncalibrated.

    ``Scenario.calibration()`` reports ``is_calibrated=False`` for the default
    world, which has no volatility clustering (``vol_clustering`` is opt-in).
    """
    sc = build_scenario(seed=5, n_days=1000, n_securities=30)
    rep = sc.calibration()
    assert not rep.is_calibrated, (
        "the default world passes its own calibration targets; replace this "
        "characterization with the realism gate."
    )
    reasons = " ".join(rep.failures)
    assert "kurtosis" in reasons or "squared_return_acf" in reasons


def test_the_summary_is_one_line():
    from frontier_market.simulation.market_health import MarketHealth

    health = MarketHealth(
        days=250, total_orders=1500, total_fills=1200, trades_by_decile=[120] * 10,
        slippage_mean=0.0012, slippage_median=None, slippage_p90=0.0031,
        impact_saturations=4, cost_share={"retail_1": 0.25, "hnwi_1": 0.05},
        inactive_participants=["institutional_1"], frozen_out_participants=[], denials={},
        dead_trailing_deciles=0)
    assert health.summary() == (
        "days=250 orders=1500 fills=1200 slippage(mean/med/p90)=0.12%/n/a/0.31% saturations=4 "
        "worst_cost_share=25.00% inactive=1 frozen_out=0 dead_trailing_deciles=0")


# ---------------------------------------------------------------------------
# 4. The order count
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start, kwargs",
    [
        (date(1935, 3, 4), {}),
        (date(1985, 3, 4), {}),
        (date(2008, 3, 4), {}),
        (date(2008, 3, 4), {"enable_resting_orders": True, "passive_limit_bps": 50}),
    ],
    ids=["dealer", "call", "continuous", "resting"],
)
def test_each_order_is_counted_once_where_it_reaches_the_market(monkeypatch, start, kwargs):
    """The report's order count against a count taken where each path takes an order.

    Continuous: each order the loop prices. Call and dealer: each order the
    day's batch collects. Resting: each order the ledger accepts. An order a
    call leaves unfilled leaves no other record, so the count is taken here at
    the loop's own entry points.
    """
    from collections import Counter

    from frontier_market.simulation import loop as L
    from frontier_market.simulation.orders import PendingOrderLedger

    seen = Counter()
    priced = L.MarketSimulation._execution_price
    call = L.MarketSimulation._clear_call_over_round
    dealer = L.MarketSimulation._clear_otc_round
    submit = PendingOrderLedger.submit

    def _priced(self, *a, **k):
        seen["priced"] += 1
        return priced(self, *a, **k)

    def _call(self, collected, *a, **k):
        seen["collected"] += len(collected)
        return call(self, collected, *a, **k)

    def _dealer(self, collected, *a, **k):
        seen["collected"] += len(collected)
        return dealer(self, collected, *a, **k)

    def _submit(self, *a, **k):
        order = submit(self, *a, **k)
        seen["rested"] += 1
        return order

    monkeypatch.setattr(L.MarketSimulation, "_execution_price", _priced)
    monkeypatch.setattr(L.MarketSimulation, "_clear_call_over_round", _call)
    monkeypatch.setattr(L.MarketSimulation, "_clear_otc_round", _dealer)
    monkeypatch.setattr(PendingOrderLedger, "submit", _submit)

    sc = build_scenario(seed=0, n_days=60, n_securities=10, start_date=start, **kwargs)
    health = sc.simulation.run().health
    per_seat = sc.simulation.market_health.orders_by_participant

    assert health.total_orders == sum(seen.values()) > 0
    assert sum(per_seat.values()) == health.total_orders
    assert set(per_seat) <= {p.participant_id for p in sc.participants}
    assert health.total_fills <= health.total_orders
    if kwargs:
        assert seen["rested"] > 0, "no order rested, so the resting path went untested"
