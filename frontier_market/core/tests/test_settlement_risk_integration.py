"""
Settlement / counterparty risk on the core order-book Simulator path.

The Simulator records trades with real counterparties; with a RiskEngine
(enable_settlement) it drives probabilistic delivery at T+3 (seeded), so the
settlement step settles or fails (-> buy-ins) and emits counterparty and
settlement risk signals.
"""

from __future__ import annotations

from datetime import datetime, time

from frontier_market.core.simulator import Simulator
from frontier_market.risk import (
    RiskConfig,
    RiskEngine,
    RiskMode,
    SettlementMonitor,
)


def _settle_one_trade(stress: float, seed: int = 1, qty: int = 1000):
    """Cross one trade (SELLER1 -> BUYER1), advance to T+3 11:30, settle."""
    eng = RiskEngine(RiskConfig(
        mode=RiskMode.AUTONOMOUS, enable_settlement=True,
        settlement_seed=seed, settlement_stress_multiplier=stress,
    ))
    sim = Simulator.for_date("2024-06-19")
    sim.risk_engine = eng
    sim.add_security("MZIM", reference_price=50.0)
    sim.submit_order(ticker="MZIM", side="SELL", quantity=qty, price=50.0, trader_id="SELLER1")
    sim.submit_order(ticker="MZIM", side="BUY", quantity=qty, price=50.0, trader_id="BUYER1")
    settlement_date = next(iter(sim.settlement_engine.obligations.values())).settlement_date
    sim.set_time(datetime.combine(settlement_date, time(11, 30)))
    return sim.process_settlements(), eng


def test_forced_delivery_failure_triggers_buyin_and_signal():
    res, eng = _settle_one_trade(stress=500.0)   # failure prob -> 1.0
    assert res["failed"] == 1 and res["settled"] == 1   # seller fails, buyer cash settles
    assert res["buyins"] == 1
    assert res["buyin_cost"] > 0                          # 2% buy-in premium
    assert eng.state.breach_counts.get("settlement_failed") == 1


def test_default_rate_settles_cleanly():
    res, eng = _settle_one_trade(stress=1.0)             # model defaults -> ~no failure
    assert res["failed"] == 0 and res["buyins"] == 0
    assert res["settled"] == 2                           # both legs deliver
    assert "settlement_failed" not in eng.state.breach_counts


def test_settlement_is_deterministic():
    a, _ = _settle_one_trade(stress=8.0, seed=42)
    b, _ = _settle_one_trade(stress=8.0, seed=42)
    assert a == b


def test_without_a_risk_engine_both_legs_deliver_and_settle():
    # No risk engine: delivery is not modeled, so both legs deliver in full
    # and settle on the due date. Fails, and so buy-ins, need the risk engine.
    sim = Simulator.for_date("2024-06-19")
    sim.add_security("MZIM", reference_price=50.0)
    sim.submit_order(ticker="MZIM", side="SELL", quantity=1000, price=50.0, trader_id="S1")
    sim.submit_order(ticker="MZIM", side="BUY", quantity=1000, price=50.0, trader_id="B1")
    sd = next(iter(sim.settlement_engine.obligations.values())).settlement_date
    sim.set_time(datetime.combine(sd, time(11, 30)))
    res = sim.process_settlements()
    assert (res["settled"], res["failed"], res["buyins"]) == (2, 0, 0)
    assert sim.risk_engine is None


def test_monitor_emits_counterparty_signal_on_large_trade():
    mon = SettlementMonitor(seed=0)
    # > 100M FMU notional -> LARGE_TRADE_EXPOSURE flag in assess_trade_risk.
    signals = mon.on_trade("T1", "BUYER1", "SELLER1", "MZIM", 3_000_000, 50.0)
    assert signals and signals[0].kind == "counterparty_risk"
    assert "LARGE_TRADE_EXPOSURE" in signals[0].detail["flags"]


def test_off_mode_settlement_is_noop():
    eng = RiskEngine(RiskConfig(mode=RiskMode.OFF, enable_settlement=True))
    eng.on_trade("T1", "B", "S", "MZIM", 100, 50.0)      # no-op
    assert eng.assess_settlement([], [], []) == []
    # decide_delivery defaults to True (deliver) when off.

    class _Obl:
        is_seller = True
    assert eng.decide_delivery(_Obl()) is True
