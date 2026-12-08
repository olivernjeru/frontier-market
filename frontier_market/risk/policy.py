"""
Risk Policy
===========

Maps :class:`~frontier_market.risk.signals.RiskSignal` to proposed
:class:`~frontier_market.risk.actions.Mitigation`. Pure and stateless so the
proposal set is reproducible from the signal set (deterministic replay).

Severity ladder:
- HARD participant breach (daily-loss / drawdown) -> freeze the participant.
- HARD market breach (index halt) -> halt the market.
- WARN / SOFT -> no forced action; the signal is still surfaced (report).
- A frozen participant with no hard breach this bar -> unfreeze
  (:meth:`RiskPolicy.propose_recovery`).
"""

from __future__ import annotations

from typing import Iterable, List

from .actions import Mitigation, MitigationKind
from .signals import RiskSignal, Severity


class RiskPolicy:
    """Default severity-laddered mapping from signals to mitigations."""

    def propose(self, signals: List[RiskSignal]) -> List[Mitigation]:
        out: List[Mitigation] = []
        market_halt_emitted = False
        for s in signals:
            if s.severity < Severity.HARD:
                continue
            if s.scope == "participant" and s.participant_id is not None:
                out.append(
                    Mitigation(
                        kind=MitigationKind.FREEZE_PARTICIPANT,
                        scope="participant",
                        participant_id=s.participant_id,
                        reason=s.reason,
                        params={"signal": s.kind},
                    )
                )
            elif s.scope == "market" and s.kind == "market_halt" and not market_halt_emitted:
                market_halt_emitted = True
                out.append(
                    Mitigation(
                        kind=MitigationKind.MARKET_HALT,
                        scope="market",
                        reason=s.reason,
                        params={"drop": s.value, "threshold": s.threshold},
                    )
                )
        return out

    def propose_recovery(
        self, signals: List[RiskSignal], frozen_ids: Iterable[str]
    ) -> List[Mitigation]:
        """Unfreeze participants that are no longer breaching.

        Without recovery, a participant frozen on one bad bar would stay
        frozen for the rest of the run however quickly it recovered; under
        ``ENFORCE`` that restricts the seat to position-reducing trades and
        removes it from the market without any signal saying so.

        A participant is proposed for recovery when it is currently frozen and
        produced **no HARD participant-scoped signal in this assessment**. The
        caller must only invoke this when a participant-scoped monitor actually
        ran; otherwise "no signal" means "not evaluated" rather than
        "recovered", and every frozen seat would be released on the next bar.
        ``RiskEngine.mitigate`` enforces that precondition.
        """
        breaching = {
            s.participant_id
            for s in signals
            if s.severity >= Severity.HARD
            and s.scope == "participant"
            and s.participant_id is not None
        }
        return [
            Mitigation(
                kind=MitigationKind.UNFREEZE_PARTICIPANT,
                scope="participant",
                participant_id=pid,
                reason="risk limits no longer breached",
                params={"recovered": True},
            )
            for pid in sorted(frozen_ids)
            if pid not in breaching
        ]
