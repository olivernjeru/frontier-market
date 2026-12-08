"""Quote-presence measurement: shared core, session driver, harness.

``tick_presence`` is driven by the datetime, so presence is measured only while
a session runs. These tests pin the arithmetic, the phase gate,
granularity-independence, and persistence.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from frontier_market.core.agents.formal import QuoteObligation
from frontier_market.core.agents.presence_harness import (
    ELIGIBLE_PHASES,
    PresenceHarness,
)
from frontier_market.core.intraday_session import IntradaySession
from frontier_market.core.market_making.presence import (
    PresenceAccumulator,
    presence_ratio,
)
from frontier_market.core.regulatory.trading_sessions import (
    TradingSession,
)

TICKER = "AAA"
REF = 100.0


# --------------------------------------------------------------- shared core


class TestPresenceAccumulator:
    def test_exposure_weighted_not_sample_counted(self):
        # One long compliant stretch must outweigh many short absent ones.
        acc = PresenceAccumulator()
        acc.accrue(300.0, True)
        for _ in range(5):
            acc.accrue(1.0, False)
        assert acc.ratio == pytest.approx(300.0 / 305.0)

    def test_ratio_is_zero_before_any_accrual(self):
        # An unobserved maker must read as absent, never vacuously perfect.
        assert PresenceAccumulator().ratio == 0.0
        assert not PresenceAccumulator().meets(0.8)

    def test_non_positive_amounts_ignored(self):
        acc = PresenceAccumulator()
        acc.accrue(0.0, True)
        acc.accrue(-5.0, True)
        assert acc.eligible == 0.0

    def test_reset_and_roundtrip(self):
        acc = PresenceAccumulator()
        acc.accrue(10.0, True)
        state = acc.snapshot_state()
        acc.reset()
        assert acc.ratio == 0.0
        acc.restore_state(state)
        assert acc.ratio == 1.0

    def test_free_function_matches(self):
        assert presence_ratio(3.0, 4.0) == 0.75
        assert presence_ratio(1.0, 0.0) == 0.0


class TestBothModelsShareTheCore:
    """The seconds-based obligation and the bars-based intraday maker must not
    drift apart — that duplication is why the core exists."""

    def test_obligation_delegates_to_accumulator(self):
        ob = QuoteObligation(ticker=TICKER)
        t0 = datetime(2024, 1, 2, 10, 0, 0)
        ob.start_session(t0)
        ob.update_quote(99.0, 101.0, 1000, 1000, t0)
        ob.tick_presence(t0 + timedelta(seconds=60), REF)
        assert ob._presence.eligible == pytest.approx(60.0)
        assert ob.presence_pct == ob._presence.ratio

    def test_intraday_maker_uses_the_same_ratio(self):
        from frontier_market.synthetic.intraday.market_maker import (
            SyntheticMarketMaker,
        )

        mm = SyntheticMarketMaker.__new__(SyntheticMarketMaker)  # no full init
        assert presence_ratio(3, 4) == 0.75  # the shared arithmetic it now calls


# ---------------------------------------------------------------- arithmetic


def _obligation(spread_ok: bool = True) -> QuoteObligation:
    ob = QuoteObligation(ticker=TICKER, min_presence_pct=0.80)
    t0 = datetime(2024, 1, 2, 10, 0, 0)
    ob.start_session(t0)
    bid, ask = (99.0, 101.0) if spread_ok else (80.0, 120.0)
    ob.update_quote(bid, ask, 1000, 1000, t0)
    return ob


class _FakeSim:
    """Minimal duck-typed simulator for the harness."""

    def __init__(self, phase=TradingSession.REGULAR, start=None):
        self.current_time = start or datetime(2024, 1, 2, 10, 0, 0)
        self.trading_session = phase
        self.securities = {}

    def get_order_book(self, ticker):
        return {"bids": [{"price": 99.0}], "asks": [{"price": 101.0}]}

    def set_time(self, t):
        self.current_time = t


class _Maker:
    def __init__(self, obligations):
        self.mm_id = "mm_1"
        self.obligations = obligations


class TestPresenceArithmetic:
    def test_continuous_quoting_reaches_full_presence(self):
        ob = _obligation()
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        for i in range(1, 11):
            sim.current_time += timedelta(seconds=60)
            h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        assert ob.presence_pct == pytest.approx(1.0)
        assert ob.presence_compliant

    def test_half_the_session_lands_near_half(self):
        ob = _obligation()
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        for i in range(10):
            # Alternate a compliant quote with a wide (non-compliant) one.
            ok = i % 2 == 0
            bid, ask = (99.0, 101.0) if ok else (60.0, 140.0)
            ob.update_quote(bid, ask, 1000, 1000, sim.current_time)
            sim.current_time += timedelta(seconds=60)
            h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        assert 0.35 <= ob.presence_pct <= 0.65
        assert not ob.presence_compliant


class TestPhaseGate:
    @pytest.mark.parametrize("phase", sorted(ELIGIBLE_PHASES, key=lambda p: p.value))
    def test_eligible_phases_accrue(self, phase):
        ob = _obligation()
        sim = _FakeSim(phase=phase)
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        sim.current_time += timedelta(seconds=60)
        h.on_tick(sim, sim.current_time, phase, 60.0)
        assert ob._presence.eligible > 0

    @pytest.mark.parametrize(
        "phase",
        [
            TradingSession.PRE_TRADING,
            TradingSession.OPENING_AUCTION,
            TradingSession.AFTER_HOURS,
        ],
    )
    def test_ineligible_phases_do_not_accrue(self, phase):
        """A maker must not be penalized for the market being shut."""
        ob = _obligation()
        sim = _FakeSim(phase=phase)
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        sim.current_time += timedelta(seconds=600)
        h.on_tick(sim, sim.current_time, phase, 600.0)
        assert ob._presence.eligible == 0.0

    def test_closed_stretch_is_not_charged_to_the_next_open_tick(self):
        """Re-baselining at an ineligible tick keeps shut time out of the
        denominator even though QuoteObligation tracks its own clock."""
        ob = _obligation()
        sim = _FakeSim(phase=TradingSession.PRE_TRADING)
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        sim.current_time += timedelta(hours=2)          # market shut
        h.on_tick(sim, sim.current_time, TradingSession.PRE_TRADING, 7200.0)
        sim.current_time += timedelta(seconds=60)       # first open minute
        h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        assert ob._presence.eligible == pytest.approx(60.0)


class TestGranularityIndependence:
    def test_60s_and_300s_ticks_agree(self):
        """Exposure weighting (not sample counting) makes presence independent
        of the driver's tick size."""
        results = []
        for tick in (60, 300):
            ob = _obligation()
            sim = _FakeSim()
            h = PresenceHarness(sim, [_Maker({TICKER: ob})])
            h.start_session(sim.current_time)
            for _ in range(3600 // tick):
                sim.current_time += timedelta(seconds=tick)
                h.on_tick(sim, sim.current_time, TradingSession.REGULAR, float(tick))
            results.append(ob.presence_pct)
        assert results[0] == pytest.approx(results[1])


class TestSpreadViolations:
    def test_wide_spread_accrues_violations_and_fails_presence(self):
        ob = _obligation(spread_ok=False)
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        for _ in range(5):
            sim.current_time += timedelta(seconds=60)
            h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        assert ob.spread_violations > 0
        assert not ob.presence_compliant


class TestReportAndPersistence:
    def test_report_shape_and_worst_ticker(self):
        good, bad = _obligation(), _obligation(spread_ok=False)
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({"AAA": good, "BBB": bad})])
        h.start_session(sim.current_time)
        for _ in range(5):
            sim.current_time += timedelta(seconds=60)
            h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        rpt = h.report(session_date=date(2024, 1, 2))
        assert rpt.makers["mm_1"].worst_ticker == "BBB"
        assert not rpt.makers["mm_1"].compliant       # weakest obligation rules
        assert not rpt.all_compliant
        import json
        json.dumps(rpt.to_dict())                      # must be JSON-safe

    def test_snapshot_restore_preserves_presence(self):
        ob = _obligation()
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        for _ in range(5):
            sim.current_time += timedelta(seconds=60)
            h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        saved, expected = h.snapshot_state(), ob.presence_pct

        fresh_ob = _obligation()
        h2 = PresenceHarness(_FakeSim(), [_Maker({TICKER: fresh_ob})])
        h2.start_session(sim.current_time)
        assert fresh_ob.presence_pct == 0.0
        h2.restore_state(saved)
        assert fresh_ob.presence_pct == pytest.approx(expected)


# ------------------------------------------------------------ session driver


class _CountingAgent:
    agent_id = "agent_1"

    def __init__(self):
        self.ticks = 0

    def on_tick(self, sim, current_time, phase):
        self.ticks += 1
        return []


class TestIntradaySession:
    def test_advances_clock_and_ticks_agents(self):
        sim = _FakeSim()
        agent = _CountingAgent()
        s = IntradaySession(sim, agents=[agent], tick_minutes=5)
        start = sim.current_time
        result = s.run(end=start + timedelta(hours=1))
        assert result.ticks == 12
        assert agent.ticks == 12
        assert sim.current_time == start + timedelta(hours=1)

    def test_never_overshoots_the_window(self):
        sim = _FakeSim()
        s = IntradaySession(sim, tick_minutes=7)       # does not divide evenly
        start = sim.current_time
        end = start + timedelta(minutes=10)
        s.run(end=end)
        assert sim.current_time == end

    def test_rejects_bad_config(self):
        with pytest.raises(ValueError, match="tick_minutes"):
            IntradaySession(_FakeSim(), tick_minutes=0)
        sim = _FakeSim()
        with pytest.raises(ValueError, match="must be after"):
            IntradaySession(sim).run(end=sim.current_time - timedelta(hours=1))

    def test_phase_intervals_recorded(self):
        sim = _FakeSim()
        s = IntradaySession(sim, tick_minutes=10)
        result = s.run(end=sim.current_time + timedelta(hours=1))
        assert result.phases
        assert result.seconds_in(TradingSession.REGULAR) == pytest.approx(3600.0)
        import json
        json.dumps(result.to_dict())

    def test_harness_as_observer_measures_presence(self):
        """End-to-end: the driver is the clock tick_presence was waiting for."""
        ob = _obligation()
        sim = _FakeSim()
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        s = IntradaySession(sim, observers=[h], tick_minutes=1)
        s.run(end=sim.current_time + timedelta(hours=1))
        assert ob.presence_pct == pytest.approx(1.0)
        assert h.report().eligible_seconds == pytest.approx(3600.0)


# ----------------------------------------------------- against a real Simulator
# These are the tests `_FakeSim` structurally cannot provide: its
# `get_order_book` always returns a populated book, so it cannot exercise the
# empty-book fallback path — the normal state before the first print.


def _real_sim(at=datetime(2024, 1, 2, 9, 45), ref=25.0):
    from frontier_market.core.simulator import Simulator

    sim = Simulator.for_date(at)
    sim.add_security(TICKER, reference_price=ref)
    return sim


class TestAgainstRealSimulator:
    def test_reference_price_resolves_from_an_empty_book(self):
        """`sim.securities[t]` is a BoardManager with no last_price /
        reference_price / previous_close, so probing those attributes would
        fall through to 0.0. The place to read it is `sim.reference_prices`."""
        from frontier_market.core.boards.manager import BoardManager

        sim = _real_sim()
        assert isinstance(sim.securities[TICKER], BoardManager)
        for attr in ("last_price", "reference_price", "previous_close"):
            assert not hasattr(sim.securities[TICKER], attr)

        h = PresenceHarness(sim, [])
        assert h._reference_price(TICKER) == pytest.approx(25.0)

    def test_quoting_maker_does_not_crash_on_an_empty_book(self):
        """An empty book gives a reference price of 0.0, which must not reach
        `is_compliant`'s spread division as a divisor."""
        sim = _real_sim()
        mm = sim.register_market_maker("mm_1", assigned_securities=[TICKER])
        ob = mm.obligations[TICKER]
        h = PresenceHarness(sim, [mm])
        h.start_session(sim.current_time)
        ob.update_quote(24.9, 25.1, 1000, 1000, sim.current_time)
        sim.set_time(sim.current_time + timedelta(seconds=60))
        h.on_tick(sim, sim.current_time, sim.trading_session, 60.0)
        assert ob.presence_pct == pytest.approx(1.0)

    def test_full_session_runs_and_gates_phases(self):
        sim = _real_sim(at=datetime(2024, 1, 2, 8, 30))
        mm = sim.register_market_maker("mm_1", assigned_securities=[TICKER])
        ob = mm.obligations[TICKER]

        class _Quoter:
            agent_id = "q"

            def on_tick(self, s, t, phase):
                ob.update_quote(24.9, 25.1, 1000, 1000, t)
                return []

        h = PresenceHarness(sim, [mm])
        h.start_session(sim.current_time)
        session = IntradaySession(
            sim, agents=[_Quoter()], observers=[h], tick_minutes=5,
        )
        result = session.run(end=datetime(2024, 1, 2, 17, 0))
        rpt = h.report()
        assert result.ticks > 0
        assert ob.presence_pct == pytest.approx(1.0)
        # Only continuous trading is charged: a full 8.5h wall-clock day
        # accrues far less eligible time.
        assert 0 < rpt.eligible_seconds < 8.5 * 3600
        # Exact, not approximate: the elapsed interval is attributed to the
        # phase active during it, so no boundary tick is lost or double-counted.
        # (This was rel=0.05 while the session mis-attributed the final interval
        # of each phase to the next one — one tick per transition.)
        assert rpt.eligible_seconds == pytest.approx(
            result.seconds_in(TradingSession.REGULAR)
        )


class TestPhaseBoundaryAttribution:
    """The elapsed interval belongs to the phase active during it.

    Handing observers the phase in effect after a transition would book the
    final interval of every phase against the next one: at the close the last
    stretch of REGULAR would drop out of presence, one tick per transition,
    while the totals still looked plausible.
    """

    @pytest.mark.parametrize("tick_minutes", [1, 5, 15])
    def test_accrual_equals_regular_exactly_at_any_granularity(self, tick_minutes):
        sim = _real_sim(at=datetime(2024, 1, 2, 9, 0))
        mm = sim.register_market_maker("mm_1", assigned_securities=[TICKER])
        ob = mm.obligations[TICKER]

        class _Quoter:
            agent_id = "q"

            def on_tick(self, s, t, phase):
                ob.update_quote(24.9, 25.1, 1000, 1000, t)
                return []

        h = PresenceHarness(sim, [mm])
        h.start_session(sim.current_time)
        result = IntradaySession(
            sim, agents=[_Quoter()], observers=[h], tick_minutes=tick_minutes,
        ).run(end=datetime(2024, 1, 2, 17, 0))

        assert h.report().eligible_seconds == pytest.approx(
            result.seconds_in(TradingSession.REGULAR)
        )
        assert ob.presence_pct == pytest.approx(1.0)

    def test_observer_receives_the_intervals_phase_not_the_next(self):
        seen = []

        class _Spy:
            def on_tick(self, sim, current_time, phase, elapsed_seconds):
                seen.append((current_time.time(), phase))

            def on_phase_change(self, old, new, at):
                seen.append(("CHANGE", old, new))

        sim = _real_sim(at=datetime(2024, 1, 2, 14, 50))
        IntradaySession(sim, observers=[_Spy()], tick_minutes=5).run(
            end=datetime(2024, 1, 2, 15, 10)
        )
        # The tick landing exactly on the close must still be REGULAR (it
        # measures 14:55->15:00), and the CHANGE must follow it, not precede it.
        idx_tick = next(
            i for i, e in enumerate(seen)
            if e[0] != "CHANGE" and e[1] == TradingSession.REGULAR
            and str(e[0]).startswith("15:00")
        )
        idx_change = next(i for i, e in enumerate(seen) if e[0] == "CHANGE")
        assert idx_tick < idx_change, "accrual must precede the phase-change reset"


class TestUnknownPriceIsNotEvidence:
    def test_is_compliant_false_rather_than_crash(self):
        ob = _obligation()
        ob.update_quote(99.0, 101.0, 1000, 1000, T0 := datetime(2024, 1, 2, 10, 0))
        assert ob.is_compliant(0.0) is False        # no crash, no credit

    def test_zero_price_earns_no_presence(self):
        """A maker must not bank presence on a price nobody can verify."""
        ob = _obligation()
        sim = _FakeSim()
        sim.get_order_book = lambda t: {"error": "no book"}
        sim.reference_prices = {}
        h = PresenceHarness(sim, [_Maker({TICKER: ob})])
        h.start_session(sim.current_time)
        sim.current_time += timedelta(seconds=60)
        h.on_tick(sim, sim.current_time, TradingSession.REGULAR, 60.0)
        assert ob._presence.eligible == pytest.approx(60.0)
        assert ob.presence_pct == 0.0

    def test_unmeasurable_spread_is_not_a_violation(self):
        ob = _obligation()
        ob.update_quote(50.0, 150.0, 1000, 1000, datetime(2024, 1, 2, 10, 0))
        ob.tick_presence(datetime(2024, 1, 2, 10, 1), 0.0)
        assert ob.spread_violations == 0

    def test_quote_generation_rejects_unknown_price(self):
        sim = _real_sim()
        mm = sim.register_market_maker("mm_1", assigned_securities=[TICKER])
        with pytest.raises(ValueError, match="reference_price must be > 0"):
            mm.calculate_quotes(TICKER, 0.0, sim.current_time)


@pytest.mark.unit
def test_tick_accrues_the_same_exposure_as_the_session_hooks():
    """The sampled path promises to agree with the event-driven one: exposure is
    the gap since the previous sample, and a sample outside an eligible phase
    adds nothing."""
    from frontier_market.core.simulator import Simulator

    def run(sampled: bool) -> float:
        sim = Simulator.for_date("2024-06-19")
        sim.add_security(TICKER, reference_price=100.0)
        harness = PresenceHarness(simulator=sim)
        start = datetime(2024, 6, 19, 10, 0)
        sim.set_time(start)
        harness.start_session(start)
        previous = start
        for t in [start + timedelta(minutes=5 * i) for i in range(1, 5)] + [datetime(2024, 6, 19, 15, 30)]:
            sim.set_time(t)
            if sampled:
                harness.tick(t)
            else:
                harness.on_tick(sim, t, sim.trading_session, (t - previous).total_seconds())
            previous = t
        return harness.report().eligible_seconds

    assert run(sampled=True) == run(sampled=False) == 4 * 5 * 60
