"""
Supervised-mode unit tests.

Channels (Callback/Terminal/Agent/Recorded), mode-as-authority, record-and-replay
reproducibility, and the replay-safety classification.
"""

from __future__ import annotations

from dataclasses import replace

from frontier_market.participants.archetype import InvestorArchetype
from frontier_market.participants.participant import build_participant
from frontier_market.risk import (
    AgentChannel,
    CallbackChannel,
    ChannelResponse,
    Mitigation,
    MitigationKind,
    Outcome,
    RecordedChannel,
    RiskConfig,
    RiskEngine,
    RiskMode,
    TerminalChannel,
)


def _participant(pid="P1", capital=1_000_000):
    cfg = {
        "description": "t", "fee_tier": {"brokerage_rate": 0.0},
        "capital_range": {"min_fmu": capital, "typical_fmu": capital},
        "trading_behavior": {"trading_style": "buy_hold"},
        "position_limits": {"max_position_pct": 0.5, "max_sector_pct": 1.0},
        "compliance": {"risk_limits": {"max_daily_loss_pct": 0.10}},
        "typical_universe": {},
    }
    return build_participant(pid, InvestorArchetype.from_config("t", cfg), capital=capital)


def _breached(pid="P1"):
    p = _participant(pid)
    p.start_trading_day({})
    p.account.cash *= 0.80   # 20% daily loss > 10% limit
    return p


def _supervised(channel):
    return RiskEngine(RiskConfig(mode=RiskMode.SUPERVISED), channel=channel)


# --------------------------------------------------------- channel outcomes

def test_supervised_without_a_channel_uses_the_autonomous_channel():
    eng = RiskEngine(RiskConfig(mode=RiskMode.SUPERVISED))
    assert eng.channel.name == "autonomous" and eng.channel_deterministic
    p = _breached()
    eng.mitigate(eng.assess([p], {}))
    assert eng.is_frozen("P1")
    assert [r.outcome for r in eng.decision_log] == [Outcome.APPROVE]


def test_supervised_deny_blocks_freeze():
    eng = _supervised(CallbackChannel(lambda m, c: "deny"))
    p = _breached()
    eng.mitigate(eng.assess([p], {}))
    assert not eng.is_frozen("P1")


def test_supervised_approve_freezes():
    eng = _supervised(CallbackChannel(lambda m, c: "approve"))
    p = _breached()
    eng.mitigate(eng.assess([p], {}))
    assert eng.is_frozen("P1")


def test_supervised_modify_enacts_modified_mitigation():
    def downgrade(proposal, ctx):
        return ChannelResponse(Outcome.MODIFY, replace(proposal, reason="downgraded"))

    eng = _supervised(CallbackChannel(downgrade))
    p = _breached()
    eng.mitigate(eng.assess([p], {}))
    assert eng.is_frozen("P1")
    assert eng.state.frozen["P1"] == "downgraded"


def test_autonomous_ignores_channel():
    # Mode is the authority: AUTONOMOUS auto-approves even if a deny-channel is set.
    eng = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS),
                     channel=CallbackChannel(lambda m, c: "deny"))
    p = _breached()
    eng.mitigate(eng.assess([p], {}))
    assert eng.is_frozen("P1")


# ----------------------------------------------------------- record & replay

def test_record_and_replay_reproduces_decisions():
    live = _supervised(AgentChannel(lambda m, c: "deny"))   # non-deterministic
    p = _breached()
    live.mitigate(live.assess([p], {}))
    assert not live.is_frozen("P1")
    log = live.decision_log
    assert log and all(r.label == "deny" for r in log)
    assert not live.is_replay_safe()

    replayed = _supervised(RecordedChannel(log))            # deterministic
    p2 = _breached()
    replayed.mitigate(replayed.assess([p2], {}))
    assert not replayed.is_frozen("P1")                     # same outcome
    assert replayed.is_replay_safe()


# -------------------------------------------------------------- replay-safety

def test_replay_safety_matrix():
    approve = CallbackChannel(lambda m, c: "approve")
    assert RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS)).is_replay_safe()
    assert RiskEngine(RiskConfig(mode=RiskMode.OFF)).is_replay_safe()
    assert _supervised(approve).is_replay_safe()                       # deterministic callback
    assert _supervised(RecordedChannel([])).is_replay_safe()
    assert not _supervised(TerminalChannel(input_fn=lambda p: "a",
                                           output_fn=lambda s: None)).is_replay_safe()
    assert not _supervised(AgentChannel(lambda m, c: "approve")).is_replay_safe()


# ----------------------------------------------------------- terminal channel

def test_terminal_channel_parses_input():
    m = Mitigation(MitigationKind.FREEZE_PARTICIPANT, "participant",
                   reason="x", participant_id="P1")
    deny = TerminalChannel(input_fn=lambda prompt: "d", output_fn=lambda s: None)
    appr = TerminalChannel(input_fn=lambda prompt: "", output_fn=lambda s: None)
    assert deny.decide(m, {}).outcome is Outcome.DENY
    assert appr.decide(m, {}).outcome is Outcome.APPROVE
