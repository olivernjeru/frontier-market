"""
Risk Engine
===========

The driver-agnostic orchestrator: identify (monitors) -> decide (mode, channel
and per-participant enforcement policy) -> mitigate.

It is a *library* both simulation drivers call, not something coupled to either
the tape-driven ``MarketSimulation`` or the order-book ``Simulator``:

- ``start_day(participants, prices, index_level)`` at session open.
- ``vet_intent(participant, intent, prices)`` pre-trade, per order intent ->
  ALLOW / REJECT (honors freezes; the hard regulatory gate is the
  participant layer's job and always applies on top of this).
- ``assess(...)`` post-fill / end-of-day -> list of ``RiskSignal``.
- ``mitigate(signals, ...)`` -> list of ``AppliedMitigation`` (freezes enacted
  internally; market/ticker halts + liquidations returned for the driver to enact).

Determinism: with ``RiskMode.AUTONOMOUS`` and the default policy the engine is a
pure function of (state, prices, participants), so snapshot/replay/counterfactual
hold. ``OFF`` makes every method a no-op.
"""

from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Sequence

from .actions import AppliedMitigation, Decision, Mitigation, MitigationKind
from .config import EnforcementPolicy, RiskConfig, RiskMode
from .control import AutonomousChannel, ChannelResponse, DecisionChannel, Outcome

from ..infrastructure.event_store import EventType
from .monitors.base import RiskContext
from .monitors.concentration import ConcentrationMonitor
from .monitors.drawdown import DrawdownMonitor
from .monitors.liquidity import LiquidityMonitor
from .monitors.market_wide import MarketWideMonitor
from .policy import RiskPolicy
from .report import RiskReport
from .signals import RiskSignal, Severity
from .state import RiskState
from ..infrastructure.exact_sum import exact_sum


class RiskEngine:
    """Orchestrates risk monitors, policy, and mitigation across either driver."""

    def __init__(
        self,
        config: Optional[RiskConfig] = None,
        channel: Optional[DecisionChannel] = None,
        *,
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        event_log: Optional[object] = None,
        policy: Optional[RiskPolicy] = None,
    ) -> None:
        self.config = config or RiskConfig()
        self.channel = channel or AutonomousChannel()
        self.policy = policy or RiskPolicy()
        self.state = RiskState()
        self.sector_map = dict(sector_map or {})
        self.tier_map = dict(tier_map or {})
        self.event_log = event_log
        # Per-participant enforcement policy (default from config), set with
        # ``set_policy`` or, for an OBSERVE-only participant, ``mark_learner``.
        self._policies: Dict[str, EnforcementPolicy] = {}
        self._monitors = self._build_monitors()
        # Ordered log of channel decisions made this run; the in-memory
        # record-and-replay vehicle (pass to a RecordedChannel to reproduce a
        # supervised run). Audit copies are also emitted to the event log.
        self._decision_log: List[ChannelResponse] = []
        # Settlement / counterparty monitor (order-book Simulator path only;
        # built on demand because it owns a SettlementRiskModel + seeded RNG).
        self._settlement = None
        if self.config.enable_settlement:
            from .monitors.settlement import SettlementMonitor
            self._settlement = SettlementMonitor(
                seed=self.config.settlement_seed,
                stress_multiplier=self.config.settlement_stress_multiplier,
            )

    # ------------------------------------------------------------- monitors
    def _build_monitors(self) -> list:
        c = self.config
        mons: list = []
        if c.enable_drawdown:
            mons.append(DrawdownMonitor())
        if c.enable_concentration:
            mons.append(ConcentrationMonitor(warn_ratio=c.concentration_warn_ratio))
        if c.enable_market_wide:
            mons.append(MarketWideMonitor(halt_pct=c.market_index_halt_pct))
        if c.enable_liquidity:
            mons.append(LiquidityMonitor(participation_warn=c.liquidity_participation_warn))
        if c.enable_stress:
            # Imported only when enabled, as the settlement monitor is.
            from .monitors.stress import StressMonitor
            mons.append(StressMonitor())
        return mons

    def _evaluates_participants(self) -> bool:
        """True when a monitor that can clear a freeze ran this bar.

        The recovery proposal reads "frozen AND no hard signal" as "recovered".
        That inference is only valid if a participant-scoped monitor actually
        evaluated every participant; with all of them disabled, no signal is
        produced for anyone and the same inference would release every frozen
        seat on the next bar. ``DrawdownMonitor`` is the one that produces the
        HARD participant breaches freezes come from, so it is the precondition.
        """
        return self.config.enable_drawdown

    # ----------------------------------------------------- enforcement policy
    def set_policy(self, participant_id: str, policy: EnforcementPolicy) -> None:
        self._policies[participant_id] = policy

    def mark_learner(self, participant_id: str) -> None:
        """Mark a participant OBSERVE-only: it receives signals, never a forced
        mitigation."""
        self._policies[participant_id] = EnforcementPolicy.OBSERVE

    def policy_for(self, participant_id: str) -> EnforcementPolicy:
        return self._policies.get(participant_id, self.config.default_policy)

    # --------------------------------------------------------------- lifecycle
    @property
    def off(self) -> bool:
        return self.config.mode is RiskMode.OFF

    def is_frozen(self, participant_id: str) -> bool:
        return self.state.is_frozen(participant_id)

    @property
    def channel_deterministic(self) -> bool:
        return bool(getattr(self.channel, "deterministic", True))

    @property
    def decision_log(self) -> List[ChannelResponse]:
        """Ordered channel decisions this run (pass to RecordedChannel to replay)."""
        return list(self._decision_log)

    def is_replay_safe(self) -> bool:
        """True unless SUPERVISED with a live (non-deterministic) channel — the
        case that voids deterministic replay / the counterfactual guarantee."""
        if self.config.mode is RiskMode.SUPERVISED:
            return self.channel_deterministic
        return True

    def start_day(
        self,
        participants: Sequence[object],
        prices: Mapping[str, float],
        index_level: Optional[float] = None,
    ) -> None:
        if self.off:
            return
        idx = index_level if index_level is not None else self._index(prices)
        if self.state.start_index <= 0:
            self.state.start_index = idx
        self.state.market_halted = False

    # --------------------------------------------------------------- pre-trade
    def vet_intent(self, participant: object, intent: object, prices: Mapping[str, float]) -> Decision:
        """Pre-trade verdict on one order intent (on top of the hard gate)."""
        if self.off:
            return Decision.allow()
        pid = participant.participant_id
        if self.state.is_frozen(pid):
            if self.policy_for(pid) is EnforcementPolicy.OBSERVE:
                return Decision.allow()  # OBSERVE: the freeze is observational only
            # ENFORCE: allow only position-reducing (liquidating) trades.
            if self._reduces_position(participant, intent):
                return Decision.allow()
            return Decision.reject(f"participant {pid} frozen: "
                                   f"{self.state.frozen.get(pid, 'risk')}")
        return Decision.allow()

    @staticmethod
    def _reduces_position(participant: object, intent: object) -> bool:
        held = participant.account.holdings.get(intent.ticker.upper(), 0.0)
        if intent.is_buy:
            return held < 0      # buying to cover a short
        return held > 0          # selling down a long

    # -------------------------------------------------------------- post-trade
    def assess(
        self,
        participants: Sequence[object],
        prices: Mapping[str, float],
        *,
        history: Optional[Mapping[str, Sequence[float]]] = None,
        volumes: Optional[Mapping[str, float]] = None,
        index_level: Optional[float] = None,
        day_index: int = 0,
    ) -> List[RiskSignal]:
        if self.off:
            return []
        idx = index_level if index_level is not None else self._index(prices)
        ctx = RiskContext(
            prices=prices, participants=participants, state=self.state,
            history=dict(history or {}), volumes=dict(volumes or {}),
            sector_map=self.sector_map, tier_map=self.tier_map,
            index_level=idx, day_index=day_index,
        )
        signals: List[RiskSignal] = []
        for mon in self._monitors:
            signals.extend(mon.evaluate(ctx))
        for s in signals:
            if s.severity >= Severity.HARD:
                self.state.record_breach(s.kind)
        # Roll the index baseline forward for next bar's market-wide check.
        self.state.prev_index = idx
        return signals

    def mitigate(
        self,
        signals: Sequence[RiskSignal],
        *,
        day_index: int = 0,
        mode: str = "full",
    ) -> List[AppliedMitigation]:
        if self.off:
            return []
        applied: List[AppliedMitigation] = []
        proposals = self.policy.propose(list(signals))
        # Recovery: lift freezes whose breach has cleared, but only when a
        # participant-scoped monitor ran this bar -- otherwise "no signal"
        # means "not evaluated", not "recovered", and every frozen seat would
        # be released immediately.
        if self.state.frozen and self._evaluates_participants():
            proposals = proposals + self.policy.propose_recovery(
                list(signals), list(self.state.frozen)
            )
        for proposal in proposals:
            # Mode is the authority: AUTONOMOUS auto-approves (channel ignored);
            # SUPERVISED routes the proposal to the decision channel.
            if self.config.mode is RiskMode.SUPERVISED:
                response = self.channel.decide(proposal, {"state": self.state})
            else:
                response = ChannelResponse(Outcome.APPROVE, proposal)
            self._record_decision(proposal, response, day_index, mode)
            if response.outcome is Outcome.DENY:
                applied.append(AppliedMitigation(proposal, applied=False,
                                                 observed_only=False,
                                                 channel_decision="deny"))
                continue
            mit: Mitigation = response.mitigation or proposal
            applied.append(self._enact(mit, response.label))
        report = RiskReport(day_index=day_index, signals=list(signals), mitigations=applied)
        report.emit(self.event_log, mode=mode)
        return applied

    def _record_decision(
        self, proposal: Mitigation, response: ChannelResponse, day_index: int, mode: str
    ) -> None:
        """Append to the in-memory replay log; emit an audit event for live
        (non-deterministic) channel decisions so the run replays from the log."""
        self._decision_log.append(response)
        if self.config.mode is RiskMode.SUPERVISED and not self.channel_deterministic \
                and self.event_log is not None:
            mit = response.mitigation or proposal
            self.event_log.record(
                EventType.RISK_DECISION_RECORDED,
                {
                    "outcome": response.label, "kind": mit.kind.value,
                    "scope": mit.scope, "participant": mit.participant_id,
                    "reason": mit.reason, "channel": getattr(self.channel, "name", "?"),
                    "day_index": day_index,
                },
                aggregate_id=mit.participant_id or "market",
                mode=mode,
            )

    def _enact(self, mit: Mitigation, decision_label: str) -> AppliedMitigation:
        # Participant-scoped mitigations respect the enforcement policy.
        if mit.scope == "participant" and mit.participant_id is not None:
            if self.policy_for(mit.participant_id) is EnforcementPolicy.OBSERVE:
                return AppliedMitigation(mit, applied=False, observed_only=True,
                                         channel_decision=decision_label)
            if mit.kind is MitigationKind.FREEZE_PARTICIPANT:
                self.state.freeze(mit.participant_id, mit.reason)
            elif mit.kind is MitigationKind.UNFREEZE_PARTICIPANT:
                self.state.unfreeze(mit.participant_id)
            return AppliedMitigation(mit, applied=True, observed_only=False,
                                     channel_decision=decision_label)
        # Market-scoped mitigations affect everyone -> always enacted.
        if mit.kind is MitigationKind.MARKET_HALT:
            self.state.market_halted = True
            # Durable record: ``market_halted`` is cleared by the next
            # ``start_day``, so without this a fired breaker is unobservable
            # once the bar ends. See RiskState.
            self.state.market_halt_count += 1
        return AppliedMitigation(mit, applied=True, observed_only=False,
                                 channel_decision=decision_label)

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _index(prices: Mapping[str, float]) -> float:
        """Equal-weight average price as a market index proxy (fractional moves
        of the mean approximate market-wide moves). A driver may pass a real
        index level (core.indices) instead."""
        vals = [p for p in prices.values() if p > 0]
        return exact_sum(vals) / len(vals) if vals else 0.0

    # ------------------------------------------- settlement (order-book path)
    def on_trade(
        self, trade_id: str, buyer: str, seller: str, ticker: str,
        quantity: int, price: float, *, day_index: int = 0, mode: str = "full",
    ) -> None:
        """Observational counterparty/settlement risk for a matched trade."""
        if self.off or self._settlement is None:
            return
        signals = self._settlement.on_trade(trade_id, buyer, seller, ticker, quantity, price)
        if signals:
            for s in signals:
                if s.severity >= Severity.HARD:
                    self.state.record_breach(s.kind)
            RiskReport(day_index=day_index, signals=signals).emit(self.event_log, mode=mode)

    def decide_delivery(self, obligation) -> bool:
        """Seeded delivery outcome for a due obligation (True = delivers)."""
        if self.off or self._settlement is None:
            return True
        return self._settlement.decide_delivery(obligation)

    def assess_settlement(
        self, settled, failed, buyins, *, day_index: int = 0, mode: str = "full",
    ) -> List[RiskSignal]:
        """Record settlement outcomes + emit failure/buy-in signals."""
        if self.off or self._settlement is None:
            return []
        signals = self._settlement.on_settlement(settled, failed, buyins)
        for s in signals:
            if s.severity >= Severity.HARD:
                self.state.record_breach(s.kind)
        RiskReport(day_index=day_index, signals=signals).emit(self.event_log, mode=mode)
        return signals

    # --------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        return {"state": self.state.snapshot()}

    def restore(self, snap: dict) -> None:
        self.state.restore(snap.get("state", {}))
