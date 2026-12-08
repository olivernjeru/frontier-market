"""
Integration tests: maker/taker fee policy + adaptive agents in the tape-driven loop.

Verifies the wiring end-to-end:
    - both maker (resting) and taker (marketable) fills occur and are role-tagged;
    - a zero schedule is bit-identical to running with no policy (additive hook);
    - determinism: same schedule + seed reproduces holdings and budget exactly;
    - the exogenous price path is identical across schedules (tape-driven), so the
      mechanism comparison is free of price-path confounding;
    - adaptation: a larger maker-vs-taker incentive raises the maker fill fraction;
    - budget accounting detects a deficit (naive rebate not funded by fees).
"""

from __future__ import annotations

import pytest

from frontier_market.synthetic.world import SyntheticMarket
from frontier_market.simulation import PriceTape, MarketSimulation
from frontier_market.participants.registry import get_participant_registry
from frontier_market.participants.behaviors.adaptive import (
    AdaptiveLiquidityBehavior,
)
from frontier_market.frictions.maker_taker import (
    MakerTakerSchedule,
    MakerTakerFeePolicy,
)


@pytest.fixture(scope="module")
def tape_and_tickers():
    world = SyntheticMarket.generate(seed=5, n_securities=10, n_days=40,
                                     daily_only=True, build_indices=False,
                                     vol_clustering=True)
    return PriceTape.from_synthetic_market(world), sorted(world.prices)


def _roster(tickers, schedule, adapt):
    reg = get_participant_registry()
    ps = [reg.build_participant(f"ret_{i}", "retail",
          behavior=AdaptiveLiquidityBehavior(schedule=schedule, adapt=adapt, universe=tickers))
          for i in range(6)]
    ps += [reg.build_participant(f"inst_{i}", "institutional",
           behavior=AdaptiveLiquidityBehavior(schedule=schedule, adapt=adapt, universe=tickers))
           for i in range(4)]
    return ps


def _run(tape, tickers, schedule, adapt, policy):
    sim = MarketSimulation(tape, _roster(tickers, schedule, adapt), seed=5,
                           enable_resting_orders=True, maker_taker_policy=policy,
                           record_events=False)
    sim.run()
    return sim


def test_both_roles_fill(tape_and_tickers):
    tape, tickers = tape_and_tickers
    sched = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=6.0)
    pol = MakerTakerFeePolicy(sched)
    _run(tape, tickers, sched, adapt=True, policy=pol)
    assert pol.n_maker_fills > 0, "no maker (resting) fills occurred"
    assert pol.n_taker_fills > 0, "no taker (marketable) fills occurred"
    assert pol.maker_volume > 0 and pol.taker_volume > 0


def test_zero_schedule_equals_no_policy(tape_and_tickers):
    tape, tickers = tape_and_tickers
    z = MakerTakerSchedule()
    sim_z = _run(tape, tickers, z, adapt=False, policy=MakerTakerFeePolicy(z))
    sim_n = _run(tape, tickers, z, adapt=False, policy=None)
    hz = {p.participant_id: dict(p.account.holdings) for p in sim_z.participants}
    hn = {p.participant_id: dict(p.account.holdings) for p in sim_n.participants}
    assert hz == hn
    cz = {p.participant_id: p.account.cash for p in sim_z.participants}
    cn = {p.participant_id: p.account.cash for p in sim_n.participants}
    assert cz == cn


def test_determinism_same_schedule(tape_and_tickers):
    tape, tickers = tape_and_tickers
    sched = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=6.0, retail_rebate_bps=3.0)
    pol1, pol2 = MakerTakerFeePolicy(sched), MakerTakerFeePolicy(sched)
    s1 = _run(tape, tickers, sched, adapt=True, policy=pol1)
    s2 = _run(tape, tickers, sched, adapt=True, policy=pol2)
    h1 = {p.participant_id: dict(p.account.holdings) for p in s1.participants}
    h2 = {p.participant_id: dict(p.account.holdings) for p in s2.participants}
    assert h1 == h2
    assert pol1.exchange_budget == pytest.approx(pol2.exchange_budget)
    assert pol1.n_maker_fills == pol2.n_maker_fills


def test_price_path_identical_across_schedules(tape_and_tickers):
    """Fixed agents under theta_A vs theta_B: identical total fill count (the
    exogenous price path is identical; only budgets differ)."""
    tape, tickers = tape_and_tickers
    a = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=6.0)
    b = MakerTakerSchedule(maker_fee_bps=-5.0, taker_fee_bps=12.0)
    pa, pb = MakerTakerFeePolicy(a), MakerTakerFeePolicy(b)
    _run(tape, tickers, a, adapt=False, policy=pa)
    _run(tape, tickers, b, adapt=False, policy=pb)
    assert (pa.n_maker_fills + pa.n_taker_fills) == (pb.n_maker_fills + pb.n_taker_fills)
    assert pa.exchange_budget != pb.exchange_budget  # fees differ


def test_adaptation_raises_maker_fraction(tape_and_tickers):
    tape, tickers = tape_and_tickers
    low = MakerTakerSchedule(maker_fee_bps=0.0, taker_fee_bps=2.0)
    high = MakerTakerSchedule(maker_fee_bps=-8.0, taker_fee_bps=15.0)
    pl, ph = MakerTakerFeePolicy(low), MakerTakerFeePolicy(high)
    _run(tape, tickers, low, adapt=True, policy=pl)
    _run(tape, tickers, high, adapt=True, policy=ph)

    def frac(p):
        tot = p.n_maker_fills + p.n_taker_fills
        return p.n_maker_fills / tot if tot else 0.0
    assert frac(ph) > frac(pl)


def test_deficit_detected_for_unfunded_rebate(tape_and_tickers):
    tape, tickers = tape_and_tickers
    # generous maker rebate, tiny taker fee -> exchange should run a deficit
    sched = MakerTakerSchedule(maker_fee_bps=-8.0, taker_fee_bps=1.0)
    pol = MakerTakerFeePolicy(sched)
    _run(tape, tickers, sched, adapt=True, policy=pol)
    assert not pol.is_budget_balanced()
    assert pol.rebates_paid > pol.fees_collected
