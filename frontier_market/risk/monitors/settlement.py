"""
Settlement / Counterparty Monitor
=================================

Counterparty + settlement-failure risk for the order-book path (the core
``Simulator``), which is the only driver that records both sides of a trade
(`Trade.buyer_trader_id` / `seller_trader_id`). The daily loop records no
pairing: from 11 September 2006 a fill is priced from the price series, and
before then a call crosses the participants' own orders (before 1954 the
dealer takes the other side) without recording who traded with whom. A sale
there needs shares the seller holds or has borrowed, and each fill books the
seller's shares at once, so no delivery can fail and the loop does not use
this monitor.

Wraps ``frontier_market.infrastructure.settlement_risk.SettlementRiskModel`` (counterparty
credit + delivery-failure model + margin). It:

- registers counterparties lazily and ``assess_trade_risk`` on each trade ->
  observational RiskSignals (the trade is already matched, so this is awareness,
  not a pre-trade block; the real mitigation is the FME buy-in);
- ``decide_delivery`` draws a seeded delivery outcome at T+3 (probabilistic
  failure from ``DeliveryFailureModel``), so some deliveries fail at settlement
  and lead to buy-ins;
- ``on_settlement`` records outcomes and emits settlement-failure / buy-in signals.

Determinism: a single seeded ``random.Random`` drives all delivery draws, so a
run reproduces given (seed, trade order).
"""

from __future__ import annotations

import random
from typing import Dict, List, Mapping, Optional, Tuple

from ..signals import RiskSignal, Severity

from ...infrastructure.settlement_risk import SettlementRiskModel


class SettlementMonitor:
    """Counterparty + settlement-failure risk over the core order-book path."""

    name = "settlement"

    _LEVEL_SEVERITY = {"HIGH": Severity.HARD, "MEDIUM": Severity.SOFT, "LOW": Severity.OK}

    def __init__(
        self,
        seed: int = 0,
        liquidity_tiers: Optional[Mapping[str, str]] = None,
        stress_multiplier: float = 1.0,
        model: Optional[SettlementRiskModel] = None,
    ) -> None:
        self.model = model or SettlementRiskModel()
        self._rng = random.Random(seed)
        self.liquidity_tiers: Dict[str, str] = dict(liquidity_tiers or {})
        if stress_multiplier > 1.0:
            # Raises the delivery-failure base rates (e.g. for stress scenarios /
            # tests that want visible failures). 1.0 keeps the model defaults.
            self.model.delivery_model.set_stress_level(stress_multiplier)

    # --------------------------------------------------------------- helpers
    def _ensure_counterparty(self, cp_id: str) -> None:
        if self.model.get_counterparty(cp_id) is None:
            self.model.register_counterparty(cp_id)

    def _tier(self, ticker: str) -> str:
        return self.liquidity_tiers.get(ticker, "medium_liquidity")

    # ------------------------------------------------------------- per trade
    def on_trade(
        self, trade_id: str, buyer: str, seller: str,
        ticker: str, quantity: int, price: float,
    ) -> List[RiskSignal]:
        """Assess a (already-matched) trade's counterparty/settlement risk."""
        self._ensure_counterparty(buyer)
        self._ensure_counterparty(seller)
        assessment = self.model.assess_trade_risk(
            trade_id=trade_id, buyer_id=buyer, seller_id=seller,
            ticker=ticker, quantity=quantity, price=price,
        )
        severity = self._LEVEL_SEVERITY.get(assessment.risk_level, Severity.OK)
        if severity is Severity.OK and not assessment.risk_flags:
            return []
        return [
            RiskSignal(
                monitor=self.name, kind="counterparty_risk",
                severity=max(severity, Severity.WARN), scope="settlement",
                participant_id=seller, ticker=ticker,
                value=assessment.expected_loss, threshold=assessment.trade_value * 0.01,
                reason=f"trade {trade_id} settlement risk {assessment.risk_level} "
                       f"(flags: {','.join(assessment.risk_flags) or 'none'})",
                detail={"flags": list(assessment.risk_flags),
                        "delivery_failure_prob": assessment.delivery_failure_probability,
                        "buyer": buyer, "seller": seller},
            )
        ]

    # ----------------------------------------------------------- settlement
    def decide_delivery(self, obligation) -> bool:
        """Seeded delivery outcome for a due seller obligation. True = delivers,
        False = fails (-> buy-in). Buyers always deliver cash here."""
        if not obligation.is_seller:
            return True
        cp = self.model.get_counterparty(obligation.party_id)
        if cp is None:
            self._ensure_counterparty(obligation.party_id)
            cp = self.model.get_counterparty(obligation.party_id)
        prob = self.model.delivery_model.predict_failure_probability(
            cp, obligation.ticker, obligation.quantity, obligation.value, self._tier(obligation.ticker),
        )
        return self._rng.random() >= prob

    def on_settlement(
        self, settled: List, failed: List, buyins: List,
    ) -> List[RiskSignal]:
        """Record outcomes into the counterparty model and emit failure signals."""
        signals: List[RiskSignal] = []
        buyin_by_oid = {b.obligation_id: b for b in buyins}
        for obl in settled:
            self.model.record_settlement(
                counterparty_id=obl.party_id, trade_id=obl.trade_id, ticker=obl.ticker,
                quantity=obl.quantity, value=obl.value, success=True, on_time=True,
            )
        for obl in failed:
            buyin = buyin_by_oid.get(obl.obligation_id)
            self.model.record_settlement(
                counterparty_id=obl.party_id, trade_id=obl.trade_id, ticker=obl.ticker,
                quantity=obl.quantity, value=obl.value, success=False, on_time=False,
                buyin_cost=(buyin.buyin_value if buyin else None),
            )
            signals.append(
                RiskSignal(
                    monitor=self.name, kind="settlement_failed", severity=Severity.HARD,
                    scope="settlement", participant_id=obl.party_id, ticker=obl.ticker,
                    value=obl.value, reason=f"{obl.party_id} failed to deliver "
                    f"{obl.quantity} {obl.ticker} (trade {obl.trade_id})",
                    detail={"buyin_cost_difference": (buyin.cost_difference if buyin else 0.0)},
                )
            )
        return signals
