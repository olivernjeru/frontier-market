"""
Integration tests for the opt-in subsystems:

  - the daily volatility-clustering knob (``vol_clustering``)
  - the live ``IndexEngine`` in the loop (+ INDEX-20 circuit breaker)
  - the era-gated AML ``ComplianceMonitor`` (pre-trade block, a blocked seat's
    open orders canceled at the open, and post-trade filings: cash-transaction
    reports and the daily-total flag)
  - turnkey roster completeness (market makers + extra archetypes)

Every subsystem is opt-in and off by default; these tests prove (a) each one
runs in a real simulation when enabled, and (b) the default-off path is
unperturbed.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from frontier_market.core.indices.engine import IndexEngine
from frontier_market.infrastructure.event_store import EventType
from frontier_market.simulation.compliance import ComplianceMonitor
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.tape import PriceTape


#: Every opt-in that books fills on each path: taker and resting (maker) fills
#: in a continuous era, batch fills in the call-over and dealer eras.
_EVERY_OPT_IN = dict(
    seed=7, n_days=40, n_securities=30, domestic_per_archetype=2,
    compliance=True, risk_engine=True, compute_indices=True, slb_market=True,
    enable_resting_orders=True, passive_limit_bps=25.0, cash_interest=True,
    news=True, buybacks=True, with_market_makers=1, n_foreign=2, simulate_fx=True,
)

#: A continuous-era run with resting orders and the AML gate on: after 10 days,
#: 7 seats hold 284 open orders.
_RESTING_RUN = dict(
    seed=7, start_date=date(2022, 3, 1), n_days=20, n_securities=30,
    domestic_per_archetype=2, compliance=True, with_market_makers=1,
    enable_resting_orders=True, passive_limit_bps=25.0,
)


def _list_seats_with_open_orders(listing, days=10):
    """Run ``_RESTING_RUN`` for ``days`` days, then list every seat with an open
    order through ``listing(pre, seat)``, between steps. Returns the simulation,
    the seats, the number of open orders and each seat's fill count then."""
    sim = build_scenario(**_RESTING_RUN).simulation
    for _ in range(days):
        sim.step()
    open_orders = sim.order_ledger.open_orders()
    seats = sorted({o.participant_id for o in open_orders})
    for seat in seats:
        listing(sim.compliance.pre, seat)
    return sim, seats, len(open_orders), dict(sim.market_health.fills_by_participant)


def _compliance_events(sim, event_type):
    """The run's events of ``event_type`` the AML gate caused."""
    return [e for e in sim.event_log.of_type(event_type)
            if e.payload.get("reason") == "compliance_block"]


def _sqret_acf1(closes):
    """Lag-1 autocorrelation of squared log returns (volatility clustering).
    ``closes`` is a list of floats (use ``scenario.tape.closes``)."""
    r = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    sq = [x * x for x in r]
    m = sum(sq) / len(sq)
    d = sum((v - m) ** 2 for v in sq)
    if d == 0:
        return 0.0
    return sum((sq[i] - m) * (sq[i - 1] - m) for i in range(1, len(sq))) / d


def _mean_sqret_acf1(scenario):
    """Mean squared-return ACF(1), via the package's own calibrator.

    Not a fold of ``_sqret_acf1`` over ``scenario.tape.closes``: the tape
    carries unadjusted corporate-action ex-date drops, so a split prints as a
    large negative return whose square swamps the series and drags the
    autocorrelation toward zero. The calibrator adjusts for corporate actions
    first, and delegating means one definition of the statistic.
    ``_sqret_acf1`` stays below because the unit tests for the helper itself
    use it directly.
    """
    return scenario.calibration().summary["squared_return_acf_lag1_mean"]


# --------------------------------------------------------------- vol clustering
class TestVolClustering:
    """800-bar horizons, so the clustering statistic is measurable.

    With the stationary GJR scheme the true squared-return ACF(1) is ~0.09, and
    a lag-1 autocorrelation from 200 observations carries a standard error of
    ~0.07, so at that horizon the estimate cannot tell 0.09 from 0.03.

    800 bars is above the 400-observation decidability floor derived in
    ``synthetic.calibration`` (needs ``2/sqrt(n) < 0.10``), so the property is
    measurable here rather than being asserted on noise.
    """

    _DECIDABLE_DAYS = 800

    def test_clustering_raises_squared_return_acf(self):
        base = build_scenario(seed=7, start_date=date(2024, 1, 2),
                              n_days=self._DECIDABLE_DAYS, n_securities=30)
        clu = build_scenario(seed=7, start_date=date(2024, 1, 2),
                             n_days=self._DECIDABLE_DAYS, n_securities=30,
                             vol_clustering=True)
        base_acf = _mean_sqret_acf1(base)
        clu_acf = _mean_sqret_acf1(clu)
        # Baseline ~0 (conditionally Gaussian); clustered inside its target
        # band. The separation is the real content -- an absolute threshold
        # alone would go on passing if the baseline drifted up with it.
        assert base_acf < 0.04
        assert clu_acf > 0.04
        assert clu_acf > base_acf + 0.03

    def test_clustered_preset_enables_clustering(self):
        sc = build_scenario(seed=7, start_date=date(2024, 1, 2),
                            n_days=self._DECIDABLE_DAYS, n_securities=30,
                            realism_preset="clustered")
        assert _mean_sqret_acf1(sc) > 0.04

    def test_the_clustered_preset_passes_the_realism_gate(self):
        """The stronger statement, now that the gate exists.

        ``vol_clustering`` is the one configuration that claims realism, so it
        must satisfy the package's own targets rather than merely beating the
        baseline. ``build_scenario`` would raise ``CalibrationError`` if it did
        not, but assert it explicitly so the reason is legible here.
        """
        sc = build_scenario(seed=7, start_date=date(2024, 1, 2),
                            n_days=self._DECIDABLE_DAYS, n_securities=30,
                            realism_preset="clustered")
        report = sc.calibration()
        assert report.is_decidable
        assert report.is_calibrated, report.failures


# ------------------------------------------------------------------------ indices
class TestIndexEngineInLoop:
    def test_off_by_default_no_index_history(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=25,
                            n_securities=30)
        sc.simulation.run()
        assert sc.simulation.index_engine is None
        assert sc.simulation.index_history == []

    def test_indices_computed_live_each_day(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=25,
                            n_securities=30, compute_indices=True)
        res = sc.simulation.run()
        assert len(sc.simulation.index_history) == res.steps
        first_day, values = sc.simulation.index_history[0]
        assert set(values) == {"index20", "all_share", "index25", "index10"}
        i20 = [v["index20"] for _, v in sc.simulation.index_history]
        assert len(set(round(x, 6) for x in i20)) > 1  # the index actually moves

    def test_index20_circuit_breaker_halts_run(self, roster_factory):
        # A tape that drops every constituent 6% on day 2 trips the >5% INDEX-20
        # circuit breaker when index_halt_on_breaker is set.
        tickers = ["AAA", "BBB", "CCC"]
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(6)]
        levels = [100.0, 100.0, 94.0, 94.0, 94.0, 94.0]  # -6% on day index 2
        closes = {t: list(levels) for t in tickers}
        volumes = {t: [1_000_000.0] * 6 for t in tickers}
        tape = PriceTape(dates=dates, closes=closes, volumes=volumes)

        engine = IndexEngine()
        engine.index20.constituents = list(tickers)
        engine.initialize(prices={t: 100.0 for t in tickers},
                          shares={t: 1_000_000 for t in tickers})

        sim = MarketSimulation(
            tape, roster_factory(), seed=1,
            index_engine=engine, index_halt_on_breaker=True,
        )
        result = sim.run()
        assert sim.halted
        assert result.reason == "terminal_halt"
        assert result.steps < len(tape)  # stopped early at the breaker


# --------------------------------------------------------------------- compliance
class TestComplianceInLoop:
    def test_off_by_default(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=20,
                            n_securities=30)
        assert sc.simulation.compliance is None

    def test_era_gating(self):
        assert ComplianceMonitor.for_date(date(2024, 1, 2)).active is True
        assert ComplianceMonitor.for_date(date(2000, 1, 2)).active is False
        # The threshold rises on 6 October 2023 (``AML_THRESHOLD_UPLIFT``).
        from frontier_market.core.compliance.hooks import (
            CASH_THRESHOLD_POST_2023, CASH_THRESHOLD_PRE_2023,
        )
        assert ComplianceMonitor.for_date(date(2024, 1, 2)).post.cash_threshold_fmu == CASH_THRESHOLD_POST_2023
        assert ComplianceMonitor.for_date(date(2015, 1, 2)).post.cash_threshold_fmu == CASH_THRESHOLD_PRE_2023

    def test_the_regime_starts_when_the_act_commenced(self):
        """28 June 2010, the commencement, not 1 January of the year in its name."""
        assert ComplianceMonitor.for_date(date(2010, 6, 27)).active is False
        assert ComplianceMonitor.for_date(date(2010, 6, 28)).active is True

    def test_the_gate_follows_the_timeline_each_trading_day(self):
        from frontier_market.core.compliance.hooks import (
            CASH_THRESHOLD_POST_2023, CASH_THRESHOLD_PRE_2023,
        )
        m = ComplianceMonitor.for_date(date(2010, 6, 1))
        m.start_day(date(2010, 6, 25))
        assert m.active is False
        m.start_day(date(2010, 6, 28))
        assert m.active is True
        # The threshold rises on 6 October 2023, when the regulations that set
        # the lower amount were replaced (sources document, section 8);
        # 5 October is the lower amount's last day.
        m = ComplianceMonitor.for_date(date(2023, 10, 5))
        assert m.post.cash_threshold_fmu == CASH_THRESHOLD_PRE_2023
        m.start_day(date(2023, 10, 6))
        assert m.post.cash_threshold_fmu == CASH_THRESHOLD_POST_2023
        assert (ComplianceMonitor.for_date(date(2023, 10, 6)).post.cash_threshold_fmu
                == CASH_THRESHOLD_POST_2023)

    def test_both_thresholds_convert_at_the_default_rate(self):
        from frontier_market.core.compliance.hooks import (
            CASH_THRESHOLD_POST_2023, CASH_THRESHOLD_PRE_2023,
        )
        assert CASH_THRESHOLD_PRE_2023 == 10_000 * 130
        assert CASH_THRESHOLD_POST_2023 == 15_000 * 130

    def test_a_monitor_built_directly_keeps_its_setting(self):
        m = ComplianceMonitor(active=True)
        m.start_day(date(1995, 1, 2))
        assert m.active is True

    def test_a_run_crossing_the_start_is_gated_from_that_day(self):
        sc = build_scenario(seed=3, start_date=date(2010, 6, 1), n_days=40,
                            n_securities=30, compliance=True)
        sc.simulation.run()
        dates = sorted(s["date"] for s in sc.simulation.compliance.filings)
        assert dates and dates[0] >= "2010-06-28"

    def test_sanctioned_participant_cannot_trade(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=20,
                            n_securities=30, compliance=True)
        victim = sc.simulation.participants[0]
        sc.simulation.compliance.pre.add_sanction(victim.participant_id)
        cash_before = victim.account.cash
        sc.simulation.run()
        assert sc.simulation.compliance.blocked_count > 0
        assert victim.account.cash == cash_before  # never traded

    @pytest.mark.parametrize("listing", [
        lambda pre, seat: pre.add_sanction(seat),
        lambda pre, seat: pre.frozen_accounts.add(seat),
    ], ids=["sanctioned", "frozen_only"])
    def test_a_seat_listed_during_a_run_cannot_trade_through_resting_orders(self, listing):
        """A seat sanctioned, or only frozen, while its orders rest has them
        canceled at the next open, with their holds released, and books no
        fill from then on. The cancellations at the open count no blocked
        intent: ``blocked_count`` stays one per refused intent."""
        sim, seats, n_open, fills_then = _list_seats_with_open_orders(listing)
        assert n_open > 0
        sim.step()   # the next open
        by_id = {p.participant_id: p for p in sim.participants}
        for seat in seats:
            assert sim.order_ledger.open_orders(seat) == []
            assert by_id[seat].account.held_cash == 0.0
            assert by_id[seat].account.held_shares == {}
        assert len(_compliance_events(sim, EventType.ORDER_CANCELED)) == n_open
        while sim.step():
            pass
        fills = sim.market_health.fills_by_participant
        assert {s: fills.get(s, 0) - fills_then.get(s, 0) for s in seats} == dict.fromkeys(seats, 0)
        assert sim.compliance.blocked_count == len(
            _compliance_events(sim, EventType.ORDER_REJECTED))

    def test_the_gate_screens_sanctions_and_freezes_only(self):
        """The screening lists are the sanctioned and the frozen accounts. A
        list of politically exposed persons would change nothing in a run:
        customer due diligence is not modeled."""
        import dataclasses
        import inspect
        from frontier_market.core.compliance.hooks import PreTradeCheck
        assert [f.name for f in dataclasses.fields(PreTradeCheck)] == [
            "sanctioned_ids", "frozen_accounts"]
        assert set(inspect.signature(ComplianceMonitor.for_date).parameters) == {
            "as_of", "sanctioned_ids", "frozen_accounts"}
        state = ComplianceMonitor(active=True).snapshot_state()
        assert {k for k in state if k.endswith(("_ids", "_accounts"))} == {
            "sanctioned_ids", "frozen_accounts"}

    def test_the_open_check_counts_nothing(self):
        """``blocks`` answers for a sanctioned and a frozen account without
        counting; ``vet`` counts each intent it refuses."""
        m = ComplianceMonitor(active=True)
        m.pre.add_sanction("s")
        m.pre.frozen_accounts.add("f")
        assert [m.blocks(t) for t in ("s", "f", "x")] == [True, True, False]
        assert m.blocked_count == 0
        assert [m.vet(t) for t in ("s", "f", "x")] == [False, False, True]
        assert m.blocked_count == 2
        assert ComplianceMonitor(active=False, pre=m.pre).blocks("s") is False

    def test_large_trades_are_filed(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=40,
                            n_securities=30, compliance=True)
        sc.simulation.run()
        # Large institutional trades exceed the cash-reporting threshold.
        assert len(sc.simulation.compliance.filings) > 0

    @pytest.mark.parametrize("start", [date(2022, 3, 1), date(1985, 3, 4),
                                       date(1935, 3, 4)])
    def test_every_booked_fill_reaches_the_monitor(self, start):
        """One ``record_fill`` per booked fill, seat by seat: the taker and
        resting (maker) fills of a continuous era, and the batch fills of the
        call-over and dealer eras."""
        sim = build_scenario(start_date=start, **_EVERY_OPT_IN).simulation
        calls: dict = {}
        record = sim.compliance.record_fill

        def counted(trader_id, value_fmu, when=None):
            calls[trader_id] = calls.get(trader_id, 0) + 1
            return record(trader_id, value_fmu, when)

        sim.compliance.record_fill = counted
        sim.run()
        assert sim.market_health.fills > 0
        assert sum(calls.values()) == sim.market_health.fills
        assert calls == sim.market_health.fills_by_participant

    def test_the_daily_total_flag_files_once_per_seat_per_day(self):
        m = ComplianceMonitor(active=True)
        m.post.set_era_threshold(post_2023=True)   # FMU 1,950,000
        day1, day2 = date(2024, 1, 2), date(2024, 1, 3)
        for day in (day1, day2):
            m.start_day(day)
            for _ in range(4):                     # day totals 0.7, 1.4, 2.1, 2.8 M
                m.record_fill("a", 700_000.0, day)
            m.record_fill("b", 700_000.0, day)    # below the threshold all day
        assert m.flagged_count == 2
        assert [(f["trader_id"], f["date"]) for f in m.filings] == [
            ("a", "2024-01-02"), ("a", "2024-01-03")]

    def test_each_filing_names_its_kind(self):
        from frontier_market.core.compliance.hooks import (
            CASH_TRANSACTION_REPORT, DAILY_TOTAL_FLAG,
        )
        m = ComplianceMonitor(active=True)
        m.post.set_era_threshold(post_2023=True)   # FMU 1,950,000
        d = date(2024, 1, 2)
        m.start_day(d)
        m.record_fill("c", 2_000_000.0, d)   # at or above the threshold: a report
        m.record_fill("c", 2_000_000.0, d)   # each such fill is reported
        m.record_fill("c", 100_000.0, d)     # the day's total, reports included
        m.record_fill("c", 100_000.0, d)     # no second flag that day
        kinds = [CASH_TRANSACTION_REPORT, CASH_TRANSACTION_REPORT, DAILY_TOTAL_FLAG]
        assert [f["kind"] for f in m.filings] == kinds
        assert [t["kind"] for t in m.post.flagged_trades] == kinds

    def test_pre_regime_era_is_passthrough(self):
        # 1995 predates the AML regime -> monitor inactive, sanctions ignored.
        m = ComplianceMonitor.for_date(date(1995, 1, 2))
        m.pre.add_sanction("X")
        assert m.vet("X") is True


# ------------------------------------------------------------------------- roster
class TestRosterCompleteness:
    def test_market_makers_and_extra_archetypes_present(self):
        sc = build_scenario(seed=3, start_date=date(2024, 1, 2), n_days=15,
                            n_securities=30, with_market_makers=2,
                            extra_archetypes=["long_short_fund", "passive_investor",
                                              "crowdfunding_investor"])
        names = {getattr(p.archetype, "name", "") for p in sc.participants}
        assert {"market_maker", "long_short_fund", "passive_investor",
                "crowdfunding_investor"} <= names
        assert sc.simulation.run().steps > 0

    def test_old_era_excludes_modern_archetypes(self):
        sc = build_scenario(seed=3, start_date=date(1960, 1, 4), n_days=15,
                            n_securities=30, with_market_makers=3,
                            extra_archetypes=["long_short_fund"])
        names = {getattr(p.archetype, "name", "") for p in sc.participants}
        assert "market_maker" not in names
        assert "long_short_fund" not in names


# --------------------------------------------------------------------------- default-off integrity
class TestDefaultOffUnperturbed:
    def test_explicit_off_equals_default(self):
        kw = dict(seed=11, start_date=date(2024, 1, 2), n_days=30, n_securities=30)
        a = build_scenario(**kw)
        b = build_scenario(vol_clustering=False, compute_indices=False,
                           compliance=False, with_market_makers=0,
                           extra_archetypes=(), **kw)
        tk = next(iter(a.tape.closes))
        assert a.tape.closes[tk] == b.tape.closes[tk]
        assert [p.participant_id for p in a.participants] == \
            [p.participant_id for p in b.participants]
        assert a.simulation.run().final_equity == b.simulation.run().final_equity


# ----------------------------------------------------------------- cash interest
class TestCashInterestTurnkey:
    """``build_scenario(cash_interest=True)`` — the turnkey deposit-interest leg.

    The loop mechanism (`_cash_rate_for` carry-forward + `accrue_cash_interest`)
    is covered by ``test_loop_actions.py``; these tests pin the flag that
    reaches it from ``build_scenario``, in both directions.

    Opt-in because this is a large effect, not a rounding one: on by default it
    would move every frozen fingerprint. See the
    ``build_scenario`` docstring for the four caveats a study must declare.
    """

    _BASE = dict(n_days=40, n_securities=30, domestic_per_archetype=2, seed=0)

    def test_off_by_default_no_seat_earns_anything(self):
        """The negative control. If this fails, a default changed."""
        sc = build_scenario(**self._BASE)
        sc.simulation.run()
        assert sc.simulation._cash_rates == {}
        assert all(
            p.account.cumulative_interest == 0.0 for p in sc.participants
        ), "a default-configuration run accrued interest"

    def test_enabled_every_cash_holding_seat_accrues(self):
        sc = build_scenario(**self._BASE, cash_interest=True)
        assert sc.simulation._cash_rates, "policy rates did not reach the loop"
        sc.simulation.run()
        earners = [p for p in sc.participants if p.account.cumulative_interest > 0]
        assert len(earners) == len(sc.participants), (
            "not every seat accrued: "
            f"{[p.participant_id for p in sc.participants if p.account.cumulative_interest <= 0]}"
        )

    def test_interest_is_material_not_a_rounding_effect(self):
        """Why this flag is opt-in, as an assertion.

        At ~10 % a year, 40 trading days add about 1.6 % to idle cash. If this
        comes back as noise-level, either the policy-rate series or the accrual
        has silently broken and the "large effect" justification is stale.
        """
        off = build_scenario(**self._BASE)
        off.simulation.run()
        on = build_scenario(**self._BASE, cash_interest=True)
        on.simulation.run()

        by_id = {p.participant_id: p for p in off.participants}
        lifts = []
        for p in on.participants:
            base = by_id[p.participant_id].account
            if base.cash > 0:
                lifts.append(p.account.cash / base.cash - 1.0)
        assert lifts
        assert max(lifts) > 0.01, (
            f"largest cash lift {max(lifts):.4%} -- expected >1% over 40 days at "
            "~10% annual; the rate series or the accrual has changed"
        )

    def test_enabling_it_moves_the_run(self):
        """Enabling it changes the run, which is why it is a flag."""
        from .test_run_fingerprint import run_fp

        off = build_scenario(**self._BASE)
        on = build_scenario(**self._BASE, cash_interest=True)
        assert run_fp(off.simulation, off.simulation.run()) != run_fp(
            on.simulation, on.simulation.run()
        ), "cash_interest=True changed nothing -- the flag is not wired"

    def test_only_fmu_cash_accrues_not_home_cash(self):
        """Documented limitation, pinned so it cannot change unnoticed.

        A foreign seat's repatriated ``home_cash`` earns no interest; only the
        FMU ``cash`` balance does.

        Why this is constructed rather than observed. In a foreign scenario no
        seat meets the condition ``home_cash > 0 and cash == 0`` (both USD seats
        end fully invested in FMU with ``home_cash == 0``), so a test that
        observed a run would never reach its assertion. Setting the state up
        directly is the only way this guard can fail.
        """
        from frontier_market.participants.substrate.account import Account

        acct = Account(
            participant_id="foreign_probe", initial_cash=0.0, cash=0.0,
            home_currency="USD", home_cash=1_000_000.0,
        )
        credited = acct.accrue_cash_interest(0.10)

        assert credited == 0.0, "home_cash earned interest"
        assert acct.home_cash == 1_000_000.0, "home_cash balance moved"
        assert acct.cumulative_interest == 0.0

        # Positive control on the same account: FMU cash does accrue, so the
        # zero above is the limitation and not a dead code path.
        acct.cash = 1_000_000.0
        assert acct.accrue_cash_interest(0.10) > 0.0


# ------------------------------------------------------------- news and calendar
class TestNewsAndCalendarTurnkey:
    """``build_scenario(news=True, event_calendar=True)`` end to end.

    The producers are only half the story -- see
    ``participants/tests/test_event_risk.py`` for the three consumers. These
    tests pin the turnkey plumbing and, crucially, that the default path is
    untouched by any of it.
    """

    _BASE = dict(n_days=60, n_securities=30, domestic_per_archetype=2, seed=5)

    def test_default_carries_no_news_and_no_calendar(self):
        sc = build_scenario(**self._BASE)
        assert sc.world.news_events == []
        assert sc.simulation._news_by_date == {}
        assert sc.simulation.calendar is None

    def test_news_reaches_the_loop(self):
        sc = build_scenario(**self._BASE, news=True)
        assert sc.world.news_events, "no news generated"
        assert sc.simulation._news_by_date, "news never reached the loop"

    def test_calendar_reaches_the_loop_and_is_populated(self):
        sc = build_scenario(**self._BASE, event_calendar=True)
        assert sc.simulation.calendar is not None
        assert len(sc.simulation.calendar) > 0, "calendar is empty"

    def test_calendar_alone_is_tape_neutral(self):
        """``event_calendar`` is pure observation; only ``news`` moves the tape."""
        a = build_scenario(**self._BASE)
        b = build_scenario(**self._BASE, event_calendar=True)
        assert a.tape.closes == b.tape.closes

    def test_news_changes_the_tape(self):
        """Why ``news`` is a generator flag, not a loop one.

        News impacts (jump, decayed drift, vol multiplier) are priced into the
        generated path, so a news world is a different world -- not the same
        one with an extra observable attached.
        """
        a = build_scenario(**self._BASE)
        b = build_scenario(**self._BASE, news=True)
        assert a.tape.closes != b.tape.closes

    def test_behavior_actually_responds_to_the_news(self):
        """Guards against wiring the producers and leaving the fields unread.

        That was the state of ``news_today`` / ``news_recent`` / ``calendar``
        for over two months: published on every ``MarketView`` and read by
        nothing. Measured on this configuration: 206 entries priced under an
        event, 118 sized down and 83 refused outright.
        """
        from collections import Counter

        from frontier_market.participants.participant import Participant

        original = Participant._shape_order
        seen = Counter()

        def spy(self, item, view):
            severity = view.event_severity(item.ticker) if item.is_buy else 0.0
            shaped, reason = original(self, item, view)
            if item.is_buy and severity > 0:
                if shaped is None and reason == "event_risk":
                    seen["refused"] += 1
                elif shaped is not None and shaped.quantity < item.quantity:
                    seen["damped"] += 1
            return shaped, reason

        Participant._shape_order = spy
        try:
            build_scenario(
                **self._BASE, news=True, event_calendar=True
            ).simulation.run()
            with_news = dict(seen)

            seen.clear()
            build_scenario(**self._BASE).simulation.run()
            without_news = dict(seen)
        finally:
            Participant._shape_order = original

        assert with_news.get("damped", 0) > 0, "no entry was ever sized down"
        assert with_news.get("refused", 0) > 0, "no entry was ever refused"
        assert without_news == {}, (
            f"the event-risk damper fired on a DEFAULT run: {without_news}"
        )
