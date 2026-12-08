"""
Risk Actions
============

The mitigation half of the engine.

- :class:`Decision` is the verdict from a *pre-trade* ``vet_intent`` call:
  allow or reject a single order intent.
- :class:`Mitigation` is a *post-trade* discretionary action proposed by the
  :class:`~frontier_market.risk.policy.RiskPolicy`. Some mitigations the engine
  enacts itself (freeze a participant in ``RiskState``); others must be enacted
  by the driver (a market halt stops the loop), so :meth:`RiskEngine.mitigate`
  returns :class:`AppliedMitigation` records the driver consumes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class Verdict(Enum):
    """Pre-trade verdicts the risk engine can return.

    There is no downsize verdict, by construction. ``vet_intent`` runs after
    the participant's own hard ``ConstraintSet`` gate, and both test the same
    ``max_position_pct``, so any intent reaching the risk engine has already
    passed the threshold a downsize would apply. ``submit_order``, the
    order-entry point, gates on the same ``check_order`` and never consults the
    risk engine. In practice ``approval_capped`` and ``liquidity_capped`` in the
    behavior layer size orders well inside the limit first. A downsize on a
    path the hard gate already guards would be redundant wherever it sat.
    """

    ALLOW = "allow"
    REJECT = "reject"


@dataclass(frozen=True)
class Decision:
    """Outcome of a pre-trade ``vet_intent`` check on one order intent."""

    verdict: Verdict
    reason: str = ""

    @classmethod
    def allow(cls) -> "Decision":
        return cls(Verdict.ALLOW)

    @classmethod
    def reject(cls, reason: str) -> "Decision":
        return cls(Verdict.REJECT, reason=reason)

    @property
    def ok(self) -> bool:
        """True unless the intent is rejected outright."""
        return self.verdict is not Verdict.REJECT


class MitigationKind(Enum):
    """Discretionary mitigations the policy can propose.

    Every member is proposed by ``RiskPolicy`` and enacted by either the
    engine or the driver. There is no forced liquidation, ticker halt, quote
    widening or margin call: every HARD signal is scoped either to a
    participant or to the whole market, none to a ticker, and the daily loop
    has no margin system or quoting hook to act on.

    ``RiskPolicy.propose_recovery`` proposes ``UNFREEZE_PARTICIPANT`` when a
    frozen participant's breach clears, so a freeze lasts only while the breach
    does.
    """

    FREEZE_PARTICIPANT = "freeze_participant"      # engine-enacted (RiskState)
    UNFREEZE_PARTICIPANT = "unfreeze_participant"  # engine-enacted (RiskState)
    MARKET_HALT = "market_halt"                    # driver-enacted (stops the round)


@dataclass(frozen=True)
class Mitigation:
    """A proposed discretionary action against a participant or the market."""

    kind: MitigationKind
    scope: str                       # "participant" | "market"
    reason: str = ""
    participant_id: Optional[str] = None
    ticker: Optional[str] = None
    params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AppliedMitigation:
    """Result of routing a proposed mitigation through mode + enforcement."""

    mitigation: Mitigation
    applied: bool             # engine actually enacted it (e.g. froze the participant)
    observed_only: bool       # target is an OBSERVE participant -> signal only
    channel_decision: str = "auto"   # "auto" | "approve" | "deny" | "modify"
