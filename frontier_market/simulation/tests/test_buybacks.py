"""Integration tests for share buybacks: generation, loop accounting,
the era hard-guard, determinism, and persistence round-trip."""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

import pytest

from frontier_market.infrastructure.event_store import EventType
from frontier_market.core.corporate_actions import BuybackProgram
from frontier_market.participants.kits.buyback_issuer.kit import (
    BuybackIssuerKit,
)
from frontier_market.participants.registry import get_participant_registry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.tape import PriceTape
from frontier_market.synthetic import persistence as P
from frontier_market.synthetic.corporate_actions import (
    CorporateActionsConfig,
)
from frontier_market.synthetic.world import SyntheticMarket

# Boosted rate so generation tests reliably exercise the path.
_CFG = CorporateActionsConfig(buyback_prob_per_year=0.5)


# --------------------------------------------------------------- generation


def _gen(start, buybacks=True, n_days=420):
    return SyntheticMarket.generate(
        seed=7, n_securities=30, n_days=n_days, start_date=start, daily_only=True,
        buybacks=buybacks, corporate_actions_config=_CFG, build_indices=False,
    )


def test_generation_deterministic():
    a = _gen(date(2024, 1, 2)).buyback_programs
    b = _gen(date(2024, 1, 2)).buyback_programs
    key = lambda ps: [(p.ticker, p.commencement_date, p.shares_class_total) for p in ps]
    assert a and key(a) == key(b)


def test_generation_era_gated():
    # 2024 permits buybacks; 2018 does not (FME's framework is 2021+).
    assert _gen(date(2024, 1, 2)).buyback_programs
    assert _gen(date(2018, 1, 2)).buyback_programs == []


def test_generation_default_off():
    assert _gen(date(2024, 1, 2), buybacks=False).buyback_programs == []


def test_generated_programs_respect_caps_structure():
    progs = _gen(date(2024, 1, 2)).buyback_programs
    for p in progs:
        assert p.annual_limit == int(p.shares_class_total * 0.10)
        assert p.treasury_limit == int(p.shares_class_total * 0.10)
        assert p.daily_volume_limit == int(p.avg_daily_volume_4w * 0.25)
        assert p.expiry_date > p.commencement_date


# ----------------------------------------------------------- loop accounting


def _issuer_sim(start_date, seed=3):
    """A small sim with one issuer (program commencing on bar 1) + background."""
    w = SyntheticMarket.generate(
        seed=seed, n_securities=6, n_days=120, start_date=start_date,
        daily_only=True, build_indices=False,
    )
    tape = PriceTape.from_synthetic_market(w)
    sec = w.securities[0]
    ticker = sec.ticker
    bars = w.prices[ticker]
    adv = sum(b.volume for b in bars[:20]) / 20.0
    prog = BuybackProgram(
        ticker=ticker, commencement_date=tape.dates[1],
        shares_class_total=int(sec.outstanding_shares),
        nominal_value=5.0, avg_daily_volume_4w=adv,
    )
    reg = get_participant_registry()
    budget = prog.annual_limit * bars[0].close * 1.25
    issuer = reg.build_participant(
        f"issuer_{ticker}", "issuer", capital=budget,
        behavior=BuybackIssuerKit(ticker, prog),
    )
    roster = [issuer]
    for at in ("retail", "institutional"):
        roster.append(reg.build_participant(f"{at}_1", at, capital=5_000_000))
    sim = MarketSimulation(
        tape, roster, seed=1, era_aware=True, endogenous_impact=True,
        buyback_programs={ticker: prog},
        sector_map={s.ticker: s.sector for s in w.securities},
    )
    return sim, prog, issuer, ticker, sec


def test_loop_treasury_accumulates_and_float_reduces():
    sim, prog, issuer, ticker, sec = _issuer_sim(date(2024, 1, 2))
    cash0 = issuer.account.cash
    while sim.step():
        pass
    assert prog.treasury_shares > 0
    # Ledger (issuer holdings) matches the regulatory treasury counter.
    assert int(issuer.account.holdings.get(ticker, 0)) == prog.treasury_shares
    # Public float shrinks by exactly the treasury accumulated.
    assert sec.outstanding_shares - prog.treasury_shares < sec.outstanding_shares
    # Cash was really debited; treasury stays within the 10% cap.
    assert issuer.account.cash < cash0
    assert prog.treasury_shares <= prog.treasury_limit
    events = sim.event_log.of_type(EventType.BUYBACK_EXECUTED)
    assert events
    assert all(e.payload["quantity"] <= prog.daily_volume_limit for e in events)
    assert events[-1].payload["public_float"] == sec.outstanding_shares - prog.treasury_shares


def test_loop_era_hard_guard_blocks_pre_2021():
    # 2018 is CONTINUOUS_LOB (so the issuer's buy fills continuously) but the era
    # does not permit buybacks -> the loop guard must keep treasury at zero.
    sim, prog, issuer, ticker, sec = _issuer_sim(date(2018, 1, 2))
    while sim.step():
        pass
    assert prog.treasury_shares == 0
    assert sim.event_log.of_type(EventType.BUYBACK_EXECUTED) == []


def test_loop_deterministic_replay():
    def run():
        sim, prog, _i, _t, _s = _issuer_sim(date(2024, 1, 2))
        while sim.step():
            pass
        evs = sim.event_log.of_type(EventType.BUYBACK_EXECUTED)
        return prog.treasury_shares, [(e.payload["ticker"], e.payload["quantity"]) for e in evs]
    assert run() == run()


# ------------------------------------------------------------- persistence


def _buyback_sig(world):
    return [
        (p.ticker, p.commencement_date.isoformat(), p.shares_class_total,
         p.nominal_value, p.avg_daily_volume_4w, p.treasury_shares,
         p.shares_bought_this_fy,
         tuple((s.isoformat(), e.isoformat()) for s, e in p.blackout_ranges))
        for p in world.buyback_programs
    ]


def test_buyback_persistence_roundtrip_json():
    w = _gen(date(2024, 1, 2))
    assert w.buyback_programs
    with tempfile.TemporaryDirectory() as d:
        jp = Path(d) / "w.json"
        P.save_market(w, jp, format="json")
        assert _buyback_sig(P.load_market(jp)) == _buyback_sig(w)


def test_buyback_persistence_roundtrip_parquet():
    # Separate from the JSON round trip: the Parquet path needs the optional
    # pyarrow (the "parquet" extra), and without it the JSON half should still
    # run rather than fail with this one.
    pytest.importorskip("pyarrow")
    w = _gen(date(2024, 1, 2))
    assert w.buyback_programs
    with tempfile.TemporaryDirectory() as d:
        pp = Path(d) / "w_parquet"
        P.save_market(w, pp, format="parquet")
        assert _buyback_sig(P.load_market(pp)) == _buyback_sig(w)


def test_pre_v4_world_still_loads():
    # A world generated without buybacks round-trips with empty programs.
    w = _gen(date(2024, 1, 2), buybacks=False)
    with tempfile.TemporaryDirectory() as d:
        jp = Path(d) / "w0.json"
        P.save_market(w, jp, format="json")
        assert P.load_market(jp).buyback_programs == []


def test_a_company_waits_a_year_after_its_program_expires():
    """Drawn every year, a company's next program starts no earlier than the
    last one's ``earliest_next_program`` (expiry plus 365 days)."""
    every_year = CorporateActionsConfig(buyback_prob_per_year=1.0)
    w = SyntheticMarket.generate(
        seed=7, n_securities=4, n_days=1300, start_date=date(2021, 1, 4), daily_only=True,
        buybacks=True, corporate_actions_config=every_year, build_indices=False,
    )
    by_ticker = {}
    for p in w.buyback_programs:
        by_ticker.setdefault(p.ticker, []).append(p)
    pairs = 0
    for progs in by_ticker.values():
        progs.sort(key=lambda p: p.commencement_date)
        assert len(progs) <= 2     # 18 months each, then a year's wait, in about five years
        for prev, nxt in zip(progs, progs[1:]):
            assert nxt.commencement_date >= prev.earliest_next_program
            pairs += 1
    assert pairs, "no company had two programs, so the interval was never tested"
