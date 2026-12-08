"""
Risk engine unit tests.

Cover the identify -> decide (mode, enforcement) -> mitigate path without a full
simulation: drawdown freeze (ENFORCE) vs OBSERVE, market-wide halt,
concentration soft signal, OFF no-op, vet_intent liquidation allowance, and
snapshot/restore.
"""

from __future__ import annotations

import pytest

from frontier_market.participants.archetype import InvestorArchetype
from frontier_market.participants.participant import build_participant
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.core.orderbook.order import OrderSide, OrderType
from frontier_market.risk import (
    EnforcementPolicy,
    RiskConfig,
    RiskEngine,
    RiskMode,
    Severity,
    Verdict,
)


def _archetype(max_daily_loss=0.10, max_position_pct=0.5):
    cfg = {
        "description": "test",
        "fee_tier": {"brokerage_rate": 0.0},
        "capital_range": {"min_fmu": 1_000_000, "typical_fmu": 1_000_000},
        "trading_behavior": {"trading_style": "buy_hold"},
        "position_limits": {"max_position_pct": max_position_pct, "max_sector_pct": 1.0},
        "compliance": {"risk_limits": {"max_daily_loss_pct": max_daily_loss}},
        "typical_universe": {},
    }
    return InvestorArchetype.from_config("test", cfg)


def _participant(pid="P1", capital=1_000_000, **kw):
    return build_participant(pid, _archetype(**kw), capital=capital)


def _breach_daily_loss(p, prices):
    """Open the day at full equity then lose 20% (limit is 10%)."""
    p.start_trading_day(prices)
    p.account.cash *= 0.80


# --------------------------------------------------------------------- OFF

def test_off_mode_is_noop():
    eng = RiskEngine(RiskConfig(mode=RiskMode.OFF))
    p = _participant()
    _breach_daily_loss(p, {})
    assert eng.assess([p], {}) == []
    assert eng.mitigate([]) == []
    assert eng.vet_intent(p, OrderIntent("AAA", OrderSide.BUY, 1, price=10.0,
                                         order_type=OrderType.LIMIT), {}).verdict is Verdict.ALLOW
    assert not eng.is_frozen("P1")


# ----------------------------------------------------------------- drawdown

def test_drawdown_breach_freezes_enforced_participant():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))  # default ENFORCE
    p = _participant()
    _breach_daily_loss(p, {})

    signals = eng.assess([p], {})
    breaches = [s for s in signals if s.severity is Severity.HARD]
    assert any(s.kind == "daily_loss" for s in breaches)

    applied = eng.mitigate(signals)
    assert any(a.applied and not a.observed_only for a in applied)
    assert eng.is_frozen("P1")


def test_drawdown_breach_observed_only_for_learner():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    p = _participant()
    eng.mark_learner("P1")            # OBSERVE
    _breach_daily_loss(p, {})

    signals = eng.assess([p], {})
    assert any(s.severity is Severity.HARD for s in signals)  # signal still emitted

    applied = eng.mitigate(signals)
    assert applied and all(a.observed_only for a in applied)
    assert not eng.is_frozen("P1")    # an OBSERVE participant is not frozen


def test_set_policy_enforces_one_seat_under_an_observe_default():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS,
                                default_policy=EnforcementPolicy.OBSERVE))
    p1, p2 = _participant("P1"), _participant("P2")
    eng.set_policy("P1", EnforcementPolicy.ENFORCE)
    _breach_daily_loss(p1, {})
    _breach_daily_loss(p2, {})

    eng.mitigate(eng.assess([p1, p2], {}))
    assert eng.policy_for("P1") is EnforcementPolicy.ENFORCE
    assert eng.is_frozen("P1")
    assert not eng.is_frozen("P2")    # the default still only observes


def test_frozen_participant_may_only_liquidate():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    p = _participant()
    p.account.holdings["AAA"] = 100   # holds a long
    eng.state.freeze("P1", "test")

    buy = OrderIntent("AAA", OrderSide.BUY, 10, price=10.0, order_type=OrderType.LIMIT)
    sell = OrderIntent("AAA", OrderSide.SELL, 10, price=10.0, order_type=OrderType.LIMIT)
    assert eng.vet_intent(p, buy, {"AAA": 10.0}).verdict is Verdict.REJECT
    assert eng.vet_intent(p, sell, {"AAA": 10.0}).verdict is Verdict.ALLOW  # liquidating


# -------------------------------------------------------------- market-wide

def test_market_wide_drop_halts():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    eng.state.prev_index = 1000.0     # prior bar baseline
    signals = eng.assess([], {"AAA": 940.0})  # 6% drop > 5%
    assert any(s.kind == "market_halt" and s.severity is Severity.HARD for s in signals)
    eng.mitigate(signals)
    assert eng.state.market_halted


def test_market_wide_small_drop_does_not_halt():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    eng.state.prev_index = 1000.0
    signals = eng.assess([], {"AAA": 980.0})  # 2% drop
    assert not any(s.kind == "market_halt" for s in signals)
    eng.mitigate(signals)
    assert not eng.state.market_halted


# ------------------------------------------------------------ concentration

def test_concentration_emits_soft_signal_not_freeze():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    p = _participant(max_position_pct=0.5)
    # Buy 5000 @ 100 = 500k position funded from cash -> equity stays ~1M, so the
    # single-name weight is 0.5 (at the limit).
    p.account.cash -= 500_000
    p.account.holdings["AAA"] = 5000
    p.start_trading_day({"AAA": 100.0})
    signals = eng.assess([p], {"AAA": 100.0})
    conc = [s for s in signals if s.kind == "position_concentration"]
    assert conc and conc[0].severity >= Severity.SOFT
    eng.mitigate(signals)
    assert not eng.is_frozen("P1")    # concentration is observational, not a freeze


# ---------------------------------------------------------------- snapshot

def test_liquidity_flags_illiquid_position():
    cfg = RiskConfig(mode=RiskMode.AUTONOMOUS, enable_liquidity=True,
                     liquidity_participation_warn=0.10)
    eng = RiskEngine(cfg)
    p = _participant(max_position_pct=1.0)
    p.account.cash -= 500_000
    p.account.holdings["AAA"] = 5000           # 500k position
    p.start_trading_day({"AAA": 100.0})
    # Daily value = 100 * 1000 = 100k -> participation 5.0x (very illiquid).
    signals = eng.assess([p], {"AAA": 100.0}, volumes={"AAA": 1000.0})
    liq = [s for s in signals if s.kind == "position_liquidity"]
    assert liq and liq[0].severity >= Severity.SOFT
    eng.mitigate(signals)
    assert not eng.is_frozen("P1")             # liquidity is observational


def test_snapshot_restore_round_trips_frozen_state():
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    eng.state.freeze("P1", "drawdown")
    eng.state.prev_index = 1234.0
    eng.state.record_breach("daily_loss")
    snap = eng.snapshot()

    eng2 = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
    eng2.restore(snap)
    assert eng2.is_frozen("P1")
    assert eng2.state.prev_index == 1234.0
    assert eng2.state.breach_counts["daily_loss"] == 1
