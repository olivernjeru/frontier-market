"""Tests for the backtest runner (simulation/backtest.py)."""

from __future__ import annotations

import json

import pytest

from frontier_market.participants.behaviors import build_behavior
from frontier_market.risk import RiskConfig, RiskEngine
from frontier_market.simulation.backtest import (
    BacktestConfig,
    run_backtest,
    run_counterfactual_backtest,
    save_report,
)


def test_reports_whole_roster_with_consistent_shapes(tape, roster_factory):
    reports = run_backtest(tape, roster_factory)
    assert set(reports) == {"retail_1", "institutional_1", "crowd_1"}
    for r in reports.values():
        assert r.run.steps == len(tape)
        assert len(r.dates) == r.run.steps
        assert len(r.equity_curve) == r.run.steps + 1  # pre-run value first
        assert len(r.returns) == r.run.steps
        assert r.equity_curve[0] > 0
        assert r.metrics  # 20 steps -> metrics computed


def test_deterministic_same_seed_identical_reports(tape, roster_factory):
    a = run_backtest(tape, roster_factory, config=BacktestConfig(seed=7))
    b = run_backtest(tape, roster_factory, config=BacktestConfig(seed=7))
    for pid in a:
        assert a[pid].to_dict() == b[pid].to_dict()


def test_buy_hold_on_rising_tape_profits_with_tiny_drawdown(tape, registry):
    def factory():
        return [
            registry.build_participant(
                "bh_1", "institutional", capital=50_000_000,
                behavior=build_behavior("buy_hold"),
            )
        ]

    report = run_backtest(tape, factory)["bh_1"]
    assert report.equity_curve[-1] > report.equity_curve[0]
    assert report.metrics["mean_return"] > 0
    # Rising tape: only fees/frictions can dent the curve.
    assert report.metrics["max_drawdown"] > -0.02


def test_fill_statistics_harvested(tape, roster_factory):
    # retail_1 runs momentum, which trades on a rising tape (the value and
    # buy-hold archetypes in this roster may legitimately sit out).
    report = run_backtest(tape, roster_factory)["retail_1"]
    assert report.n_fills == len(report.fills) > 0
    assert report.total_fees > 0
    assert report.turnover > 0
    # Execution model is adverse (half-spread + impact): positive cost in bps.
    assert report.avg_cost_bps > 0


def test_track_ids_subset_and_unknown_id(tape, roster_factory):
    reports = run_backtest(tape, roster_factory, track_ids=["retail_1"])
    assert set(reports) == {"retail_1"}
    with pytest.raises(KeyError):
        run_backtest(tape, roster_factory, track_ids=["nobody"])


def test_reserved_sim_kwargs_rejected(tape, roster_factory):
    with pytest.raises(ValueError):
        run_backtest(tape, roster_factory, seed=1)


def test_counterfactual_background_provably_identical(tape, roster_factory):
    swap = "retail_1"
    baseline, counterfactual = run_counterfactual_backtest(
        tape, roster_factory, swap, build_behavior("buy_hold"),
    )
    assert baseline.participant_id == counterfactual.participant_id == swap
    # The swap changed what retail_1 does...
    assert baseline.equity_curve != counterfactual.equity_curve
    # ...and provably nothing else: re-run both rosters tracking the others.
    def swapped_factory():
        participants = roster_factory()
        for p in participants:
            if p.participant_id == swap:
                p.behavior = build_behavior("buy_hold")
        return participants

    base_all = run_backtest(tape, roster_factory)
    cf_all = run_backtest(tape, swapped_factory)
    for pid in ("institutional_1", "crowd_1"):
        assert base_all[pid].equity_curve == cf_all[pid].equity_curve


def test_counterfactual_unknown_swap_id(tape, roster_factory):
    with pytest.raises(KeyError):
        run_counterfactual_backtest(
            tape, roster_factory, "nobody", build_behavior("buy_hold"),
        )


def test_each_counterfactual_run_starts_from_the_objects_passed_in(
    tape, roster_factory,
):
    """A swap that changes nothing gives identical reports with a risk engine
    passed in, and the engine is left as it was. Shared between the runs, the
    engine would compare the second run's first day with the first run's last:
    the tape rises 1 % a day, so that reads as a fall of 16 % and halts the
    second run on its first day."""
    engine = RiskEngine(RiskConfig())
    before = engine.state.snapshot()
    own = next(p for p in roster_factory() if p.participant_id == "retail_1").behavior
    base, cf = run_counterfactual_backtest(
        tape, roster_factory, "retail_1", own, risk_engine=engine,
    )
    assert base.run.steps == cf.run.steps == len(tape)
    assert cf.equity_curve == base.equity_curve
    assert cf.fills == base.fills
    assert engine.state.snapshot() == before


def test_counterfactual_backtest_refuses_buyback_programs(tape, roster_factory):
    """Issuers built by the factory hold their own programs; a copy would split
    them from the loop's."""
    with pytest.raises(ValueError, match="buyback_programs"):
        run_counterfactual_backtest(
            tape, roster_factory, "retail_1", build_behavior("buy_hold"),
            buyback_programs={"MZIM": object()},
        )


def test_save_report_round_trip_with_spec(tape, roster_factory, tmp_path):
    report = run_backtest(tape, roster_factory, track_ids=["retail_1"])["retail_1"]
    path = save_report(report, tmp_path / "out" / "retail.json", spec={"name": "x", "params": {"k": 1}})
    data = json.loads(path.read_text())
    assert data["schema"] == "fme-backtest-report/1"
    assert data["spec"] == {"name": "x", "params": {"k": 1}}
    assert data["participant_id"] == "retail_1"
    assert len(data["equity_curve"]) == len(report.equity_curve)
    # Strict JSON: any non-finite metric (e.g. inf Calmar) must serialize as null.
    json.dumps(data, allow_nan=False)


def test_save_report_rejects_bad_spec(tape, roster_factory, tmp_path):
    report = run_backtest(tape, roster_factory, track_ids=["retail_1"])["retail_1"]
    with pytest.raises(TypeError):
        save_report(report, tmp_path / "x.json", spec="not-a-mapping")
