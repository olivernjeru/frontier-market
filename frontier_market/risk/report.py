"""
Risk Reporting
==============

Aggregates one assessment's signals + applied mitigations for diagnostics, and
(optionally) emits them to the simulation ``EventLog`` so risk activity is part
of the event-sourced, replayable stream. Emission is best-effort: a missing or
incompatible event log never breaks a run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .actions import AppliedMitigation
from .signals import RiskSignal, Severity

from ..infrastructure.event_store import EventType


@dataclass
class RiskReport:
    """Signals + mitigations produced on one assessment bar."""

    day_index: int = 0
    signals: List[RiskSignal] = field(default_factory=list)
    mitigations: List[AppliedMitigation] = field(default_factory=list)

    def emit(self, event_log: Optional[object], mode: str = "full") -> None:
        """Append risk events to ``event_log`` (a simulation EventLog) if present."""
        if event_log is None:
            return
        for s in self.signals:
            if s.severity < Severity.HARD:
                continue
            event_log.record(
                EventType.RISK_BREACH_DETECTED,
                {
                    "monitor": s.monitor, "kind": s.kind, "scope": s.scope,
                    "participant": s.participant_id, "ticker": s.ticker,
                    "value": s.value, "threshold": s.threshold, "reason": s.reason,
                    "day_index": self.day_index,
                },
                aggregate_id=s.participant_id or "market",
                mode=mode,
            )
        for am in self.mitigations:
            m = am.mitigation
            event_log.record(
                EventType.RISK_MITIGATION_APPLIED,
                {
                    "kind": m.kind.value, "scope": m.scope, "participant": m.participant_id,
                    "ticker": m.ticker, "reason": m.reason, "applied": am.applied,
                    "observed_only": am.observed_only, "decision": am.channel_decision,
                    "day_index": self.day_index,
                },
                aggregate_id=m.participant_id or "market",
                mode=mode,
            )
