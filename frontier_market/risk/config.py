"""
Risk Engine Configuration
=========================

Declarative configuration for the :class:`~frontier_market.risk.engine.RiskEngine`.

Two orthogonal axes:

- ``RiskMode`` — how mitigations are decided: ``AUTONOMOUS`` (auto-apply per
  policy, deterministic, default) vs ``SUPERVISED`` (route discretionary
  mitigations to a decision channel: terminal / script / agent) vs ``OFF``
  (engine is a no-op; both drivers run bit-identically).
- ``EnforcementPolicy`` — who a mitigation is enacted on: ``ENFORCE`` (the
  participant gets autonomous mitigation) vs ``OBSERVE`` (the participant
  receives only the risk *signal*, never a forced action beyond the hard
  regulatory gate).

The hard, per-intent regulatory gate (``ConstraintSet`` in
``participants/substrate/constraints.py``) is enforced by the participant layer
regardless of any of this — risk modes only govern the *discretionary* layer on
top.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RiskMode(Enum):
    """How the engine decides mitigations."""

    OFF = "off"                # engine is a no-op (determinism baseline)
    AUTONOMOUS = "autonomous"  # auto-mitigate per policy (default; deterministic)
    SUPERVISED = "supervised"  # discretionary mitigations routed to a DecisionChannel


class EnforcementPolicy(Enum):
    """Whether a mitigation is enacted on a participant or only observed."""

    ENFORCE = "enforce"  # autonomous mitigation applied
    OBSERVE = "observe"  # signal only, no forced action


@dataclass
class RiskConfig:
    """Per-engine risk configuration (thresholds + per-monitor enable flags)."""

    mode: RiskMode = RiskMode.AUTONOMOUS
    default_policy: EnforcementPolicy = EnforcementPolicy.ENFORCE

    # Monitor enable flags.
    enable_drawdown: bool = True
    enable_concentration: bool = True
    enable_market_wide: bool = True
    # The three below are off by default, each for its own reason:
    #
    # ``settlement``  -- needs each trade's buyer and seller, which only the
    #   order-book ``Simulator`` records. The daily loop records no pairing and
    #   no delivery on it can fail, so enabling it there produces signals about
    #   a mechanism that driver does not model. See
    #   ``simulation.scenario._build_risk_engine``.
    # ``liquidity``   -- a cost and noise choice; the monitor works. Turn it
    #   on for any study about exit liquidity.
    # ``stress``      -- works, and stays quiet on a default tape (see
    #   ``StressMonitor``). Turn it on with a volatility-clustered tape.
    enable_settlement: bool = False
    enable_liquidity: bool = False
    enable_stress: bool = False

    # Market-wide halt: INDEX-20 session drop > 5% halts trading.
    market_index_halt_pct: float = 0.05

    # Concentration: warn when a position/sector reaches this fraction of its
    # ConstraintSet hard limit (soft ladder the per-intent gate does not provide).
    concentration_warn_ratio: float = 0.80

    # Liquidity: warn when a held position exceeds this multiple of the
    # security's daily traded value -- i.e. how many days of volume it would
    # take to exit. (Not a cap on a single intent: that is
    # ``build_scenario(max_participation=...)``, a different instrument on a
    # different quantity.)
    #
    # 1.0x is the point where the metric means something: the position is
    # larger than an entire day's trading, so it cannot be exited in a day. A
    # much lower threshold warns on ordinary holdings in a thin frontier market,
    # and a warning on a large share of positions is noise. ``LiquidityMonitor``
    # escalates to SOFT at 5x the warn level: a week of volume to exit.
    liquidity_participation_warn: float = 1.0

    # Settlement / counterparty (order-book Simulator path only). Seed drives the
    # probabilistic delivery-failure draws (determinism); the stress multiplier
    # raises base failure rates (>1.0) for stress scenarios / tests.
    settlement_seed: int = 0
    settlement_stress_multiplier: float = 1.0
