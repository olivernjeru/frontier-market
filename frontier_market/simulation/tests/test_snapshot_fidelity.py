"""Snapshot fidelity across a fresh-roster restore.

A restore into the same simulation object keeps any state living outside the
account ledgers (a stateful behavior's accumulators, buyback-program counters)
in memory, so a divergence would stay hidden. The real persistence path —
snapshot to disk, later reconstruct the sim from scratch and restore — does
not have that luxury. These tests rebuild a fresh roster before restoring.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.core.corporate_actions.buybacks import (
    BuybackProgram,
)
from frontier_market.participants.behaviors.base import MarketView
from frontier_market.participants.kits.buyback_issuer.kit import (
    BuybackIssuerKit,
)
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.snapshot import restore, snapshot
from frontier_market.simulation.tape import PriceTape


def _fresh_mm_scenario():
    return build_scenario(
        seed=7, n_days=40, n_securities=26, start_date=date(2024, 1, 2),
        with_market_makers=1,
    )


def _mm_view(sc, p):
    """The view the loop would give ``p``, with its own random stream."""
    sim = sc.simulation
    i = sim.current_index
    return MarketView(
        prices=sim.tape.prices_at(i), tickers=sim.tape.tickers,
        history=sim.tape.history_at(i, sim.history_window),
        rng=sim._seat_rng(p.participant_id),
        sector_map=sim.sector_map, tier_map=sim.tier_map, day_index=i,
    )


def _mm(sc):
    return next(
        p for p in sc.participants if p.participant_id.startswith("market_maker")
    )


def _quotes(p, sc):
    return {
        (o.ticker, o.side.name): round(o.price, 6)
        for o in p.behavior.decide(p.archetype, p.account, p.portfolio, _mm_view(sc, p))
    }


class TestStatefulBehaviorSnapshot:
    def test_market_maker_fair_values_survive_fresh_restore(self):
        ref = _fresh_mm_scenario()
        for _ in range(20):
            ref.simulation.step()
        ref_quotes = _quotes(_mm(ref), ref)

        a = _fresh_mm_scenario()
        for _ in range(20):
            a.simulation.step()
        snap = snapshot(a.simulation)

        b = _fresh_mm_scenario()   # fresh roster: MM kit starts with empty state
        assert _mm(b).behavior._fair_values == {}
        restore(b.simulation, snap)
        assert _mm(b).behavior._fair_values, "fair values not restored"
        assert _quotes(_mm(b), b) == ref_quotes, (
            "restored market maker quotes diverge from the original"
        )

    def test_snapshot_carries_behavior_and_program_keys(self):
        sc = _fresh_mm_scenario()
        for _ in range(5):
            sc.simulation.step()
        snap = snapshot(sc.simulation)
        assert "behaviors" in snap and "buyback_programs" in snap
        # The market maker contributed state; stateless behaviors did not.
        assert any(k.startswith("market_maker") for k in snap["behaviors"])

    def test_stateless_behaviors_are_not_captured(self):
        # A retail-only roster has no stateful behavior, so nothing is stored.
        reg = ParticipantRegistry()
        n = 6
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={"AAA": [50.0] * n}, volumes={"AAA": [1e7] * n},
        )
        sim = MarketSimulation(
            tape, [reg.build_participant("retail_1", "retail")], seed=1,
        )
        sim.run(max_steps=3)
        assert snapshot(sim)["behaviors"] == {}


class TestBuybackProgramSnapshot:
    def _build(self, prog):
        n = 40
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={"AAA": [50.0] * n}, volumes={"AAA": [1e6] * n},
        )
        reg = ParticipantRegistry()
        issuer = reg.build_participant(
            "issuer_AAA", "issuer", capital=1e9,
            behavior=BuybackIssuerKit("AAA", prog),
        )
        return MarketSimulation(
            tape, [issuer], seed=1, era_aware=True,
            buyback_programs={"AAA": prog},
        )

    def _prog(self):
        return BuybackProgram(
            ticker="AAA", commencement_date=date(2024, 1, 2),
            shares_class_total=10_000_000, nominal_value=1.0,
            avg_daily_volume_4w=1e6,
        )

    def test_annual_capacity_survives_fresh_restore(self):
        prog = self._prog()
        prog.record_buyback(400_000)
        sim = self._build(prog)
        sim.run(max_steps=3)
        consumed = prog.shares_bought_this_fy
        assert consumed > 0
        snap = snapshot(sim)

        prog2 = self._prog()          # fresh program: counters at 0
        sim2 = self._build(prog2)
        assert prog2.shares_bought_this_fy == 0
        restore(sim2, snap)
        assert prog2.shares_bought_this_fy == consumed, (
            "restored issuer forgot its consumed annual capacity — could "
            "breach the cap"
        )
        assert prog2.treasury_shares == prog.treasury_shares
        # The issuer kit reads the same object, so its sizing sees it too.
        assert sim2.participants[0].behavior.program.shares_bought_this_fy == consumed


class TestIndexEngineSnapshot:
    def _fresh(self):
        return build_scenario(
            seed=7, n_days=40, n_securities=30, start_date=date(2024, 1, 2),
            compute_indices=True,
        )

    def test_index_history_and_rollforward_survive_fresh_restore(self):
        ref = self._fresh()
        for _ in range(20):
            ref.simulation.step()

        a = self._fresh()
        for _ in range(20):
            a.simulation.step()
        snap = snapshot(a.simulation)

        b = self._fresh()
        assert b.simulation.index_history == []
        restore(b.simulation, snap)
        assert len(b.simulation.index_history) == 20
        assert (
            b.simulation.index_engine.index20.previous_index
            == a.simulation.index_engine.index20.previous_index
        )
        # Continue both: index values must stay in lock-step.
        for _ in range(10):
            ref.simulation.step()
            b.simulation.step()
        assert ref.simulation.index_history[-1] == b.simulation.index_history[-1]


class TestDealerBookSnapshot:
    def _fresh(self):
        # Pre-1954 => OTC_DEALER matching mode, so a dealer book is built.
        return build_scenario(
            seed=5, n_days=30, n_securities=8, start_date=date(1948, 6, 1),
            era_aware=True,
        )

    def test_dealer_inventory_survives_fresh_restore(self):
        ref = self._fresh()
        for _ in range(15):
            ref.simulation.step()
        assert ref.simulation._dealer_book is not None, "OTC era must build a dealer"
        ref_inv = ref.simulation._dealer_book.snapshot_state()

        a = self._fresh()
        for _ in range(15):
            a.simulation.step()
        snap = snapshot(a.simulation)

        b = self._fresh()
        assert b.simulation._dealer_book is None
        restore(b.simulation, snap)
        assert b.simulation._dealer_book.snapshot_state() == ref_inv
        # Continuation must be bit-identical.
        for _ in range(10):
            ref.simulation.step()
            b.simulation.step()
        prices = {
            t: ref.tape.closes[t][ref.simulation.current_index - 1]
            for t in ref.tape.closes
        }
        ref_eq = {p.participant_id: round(p.account.equity(prices), 6)
                  for p in ref.participants}
        b_eq = {p.participant_id: round(p.account.equity(prices), 6)
                for p in b.participants}
        assert ref_eq == b_eq


class TestLifecycleRiskHistory:
    """Per-participant risk history survives a snapshot round trip.

    ``LifecycleState`` holds peak equity, the running max drawdown,
    start-of-day equity and the breach counters. Without them in the snapshot
    a restore would silently reset every participant's risk history, with
    consequences a green suite would not show: a ``max_drawdown_pct`` limit keyed
    on a peak of 0.0 can never bind (``check_risk`` guards on
    ``peak_equity > 0``), and ``Participant.statistics()["max_drawdown"]``
    would report zero for a book that had already lost money.
    """

    def test_drawdown_history_survives_a_fresh_restore(self):
        a = build_scenario(seed=11, n_days=60, n_securities=30)
        for _ in range(40):
            if not a.simulation.step():
                break
        ref = {
            p.participant_id: p.lifecycle.snapshot_state()
            for p in a.simulation.participants
        }
        assert any(s["max_drawdown"] > 0.0 for s in ref.values()), (
            "the fixture must actually accumulate a drawdown, or this test "
            "passes vacuously"
        )

        b = build_scenario(seed=11, n_days=60, n_securities=30)
        restore(b.simulation, snapshot(a.simulation))

        got = {
            p.participant_id: p.lifecycle.snapshot_state()
            for p in b.simulation.participants
        }
        assert got == ref

    def test_previous_close_marks_survive_a_fresh_restore(self):
        """Without these, the bar after a restore marks start-of-day at its own
        close and ``max_daily_loss_pct`` goes blind for exactly one session."""
        a = build_scenario(seed=11, n_days=60, n_securities=30)
        for _ in range(40):
            if not a.simulation.step():
                break
        assert a.simulation._sod_marks

        b = build_scenario(seed=11, n_days=60, n_securities=30)
        restore(b.simulation, snapshot(a.simulation))
        assert dict(b.simulation._sod_marks) == dict(a.simulation._sod_marks)


class TestMarketHealthSnapshot:
    """The market-health counts live on the simulation, outside the accounts.

    They move no result, so a restore without them still reproduces the run,
    but its ``RunResult.health`` then covers only the days after the restore
    (60 of 120 days, 184 of 372 fills, on this fixture before the fix).
    """

    def test_a_restored_run_reports_the_whole_run(self):
        kw = dict(seed=0, n_days=120, n_securities=10)
        whole = build_scenario(**kw).simulation.run()

        a = build_scenario(**kw).simulation
        a.run(max_steps=60)
        b = build_scenario(**kw).simulation
        restore(b, snapshot(a))
        resumed = b.run()

        assert resumed.final_equity == whole.final_equity
        assert resumed.health.days == 120
        assert resumed.health == whole.health


class TestBackwardCompatibility:
    def test_old_snapshot_without_new_keys_still_restores(self):
        sc = _fresh_mm_scenario()
        for _ in range(6):
            sc.simulation.step()
        snap = snapshot(sc.simulation)
        # Simulate an older snapshot (none of these keys present).
        for key in (
            "behaviors", "buyback_programs", "impact_saturation_count",
            "index_engine", "index_history", "dealer_book",
            "lifecycles", "sod_marks", "market_health",
            "compliance", "maker_taker_policy", "deals_today",
            "last_known_prices",
        ):
            snap.pop(key, None)
        restore(sc.simulation, snap)   # must not raise
        assert sc.simulation.current_index == 6
