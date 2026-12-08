"""
Drawdown Monitor
================

Per-participant daily-loss and max-drawdown breaches. The monitor calls the
participant's own risk check (``Participant.risk_check`` /
``LifecycleState.check_risk``, driven by its archetype ``RiskLimits``) and
turns a failing result into a HARD signal the policy escalates to a freeze.
"""

from __future__ import annotations

from typing import List

from .base import RiskContext
from ..signals import RiskSignal, Severity


class DrawdownMonitor:
    """Emit a HARD signal when a participant breaches its daily-loss/drawdown limit."""

    name = "drawdown"

    def evaluate(self, ctx: RiskContext) -> List[RiskSignal]:
        signals: List[RiskSignal] = []
        for p in ctx.participants:
            # Reuses participant.risk_check (lifecycle.check_risk) -> CheckResult.
            result = p.risk_check(ctx.prices)
            if result.ok:
                continue
            reason = result.reason or "risk limit breached"
            kind = "daily_loss" if reason.startswith("daily loss") else "drawdown"
            signals.append(
                RiskSignal(
                    monitor=self.name,
                    kind=kind,
                    severity=Severity.HARD,
                    scope="participant",
                    participant_id=p.participant_id,
                    reason=reason,
                )
            )
        return signals
