"""Short-selling through the MarketSimulation loop: carry, accrual, replay."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.core.slb import SLBMarket
from frontier_market.core.orderbook.order import OrderSide
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.snapshot import snapshot, restore
from frontier_market.simulation.tape import PriceTape

TICKERS = ["MZIM", "KIBE", "RAFA"]  # Index-20 names


def _falling_tape(n: int = 12) -> PriceTape:
    dates = [date(2024, 6, 1) + timedelta(days=i) for i in range(n)]
    closes = {t: [50.0 * (1.0 - 0.01 * i) for i in range(n)] for t in TICKERS}
    volumes = {t: [5_000_000.0] * n for t in TICKERS}
    return PriceTape(dates=dates, closes=closes, volumes=volumes)


def _slb() -> SLBMarket:
    return SLBMarket(
        eligible_tickers=set(TICKERS),
        shares_issued={t: 1_000_000_000 for t in TICKERS},
    )


@pytest.fixture
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def test_short_carries_and_accrues_borrow_fee(registry):
    tape = _falling_tape()
    fm = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    slb = _slb()
    sim = MarketSimulation(tape, [fm], seed=1, slb_market=slb, record_events=False)
    assert fm.slb_market is slb

    # Open a covered short on day 0.
    p0 = tape.prices_at(0)["MZIM"]
    assert fm.on_fill("MZIM", OrderSide.SELL, 10_000, p0, tape.dates[0])
    assert fm.account.holdings["MZIM"] == -10_000
    assert fm.account.collateral_posted > 0

    fees0 = fm.account.cumulative_fees
    sim.run()  # carries the short; borrow fees accrue daily, MTM collateral
    assert fm.account.holdings["MZIM"] == -10_000          # still short at horizon
    assert fm.account.cumulative_fees > fees0              # borrow fees accrued
    # Falling tape => short is profitable on a mark-to-market basis.
    assert fm.account.unrealized_pnl(sim.prices()) > 0


def test_snapshot_restore_with_short_state(registry):
    tape = _falling_tape()
    fm = registry.build_participant("fm", "fund_manager", capital=1_000_000_000.0)
    sim = MarketSimulation(tape, [fm], seed=1, slb_market=_slb(), record_events=False)
    fm.on_fill("MZIM", OrderSide.SELL, 10_000, tape.prices_at(0)["MZIM"], tape.dates[0])
    sim.run(max_steps=4)

    snap = snapshot(sim)
    assert snap["slb"] is not None
    sim.run()
    baseline = round(fm.account.equity(sim.prices()), 4)
    baseline_short = fm.account.holdings.get("MZIM", 0)

    restore(sim, snap)
    sim.run()
    assert round(sim._by_id["fm"].account.equity(sim.prices()), 4) == baseline
    assert sim._by_id["fm"].account.holdings.get("MZIM", 0) == baseline_short
