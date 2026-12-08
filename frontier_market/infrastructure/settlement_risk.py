# frontier_market is standalone: nothing here may import upward.
"""
Enhanced Settlement Risk Modeling
==================================

Comprehensive settlement risk management for T+3 settlement cycle
with counterparty risk assessment, delivery failure modeling,
and margin requirements.

Components:
-----------
1. Counterparty Risk Assessment
   - Credit scoring based on historical behavior
   - Default probability estimation
   - Exposure calculations

2. Delivery Failure Modeling
   - Historical failure rate analysis
   - Probabilistic failure prediction
   - Buy-in cost estimation

3. Margin Requirements
   - Initial margin calculation
   - Variation margin tracking
   - Margin call triggers

4. Settlement Risk Metrics
   - Gross settlement exposure
   - Net settlement exposure
   - Time-to-settlement risk
   - Concentration risk

Design Principles:
------------------
- Conservative: Err on side of caution
- Dynamic: Adjust risk based on market conditions
- Transparent: Clear risk attribution
- Proactive: Early warning system

Usage:
------
>>> from frontier_market.infrastructure import SettlementRiskModel
>>>
>>> model = SettlementRiskModel()
>>> _ = model.register_counterparty("broker_001", initial_rating="A")
>>>
>>> # Assess trade risk
>>> risk = model.assess_trade_risk(
...     trade_id="T1",
...     buyer_id="broker_001",
...     seller_id="broker_002",
...     ticker="MZIM",
...     quantity=10000,
...     price=45.50,
... )
>>> print(f"Expected loss: {risk.expected_loss:,.2f} FMU")
Expected loss: 409.50 FMU
>>>
>>> # Calculate margin
>>> margin = model.calculate_margin("broker_001")
>>> print(f"Required margin: {margin.required_margin:,.2f} FMU")
Required margin: 0.00 FMU
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, date, timedelta, timezone
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Set, Tuple
from collections import defaultdict
import math
import threading

from .exact_sum import exact_sum


class CreditRating(Enum):
    """Counterparty credit ratings."""

    AAA = ("AAA", 0.0001, 1.0)  # name, default_prob, risk_weight
    AA = ("AA", 0.0005, 1.1)
    A = ("A", 0.001, 1.2)
    BBB = ("BBB", 0.005, 1.5)
    BB = ("BB", 0.02, 2.0)
    B = ("B", 0.05, 3.0)
    CCC = ("CCC", 0.10, 5.0)
    CC = ("CC", 0.20, 8.0)
    C = ("C", 0.35, 10.0)
    D = ("D", 0.50, 15.0)  # In default

    def __init__(self, rating_name: str, default_prob: float, risk_weight: float):
        self.rating_name = rating_name
        self.default_probability = default_prob
        self.risk_weight = risk_weight


class SettlementStatus(Enum):
    """Status of a settlement obligation."""

    PENDING = auto()
    PARTIALLY_DELIVERED = auto()
    DELIVERED = auto()
    FAILED = auto()
    BUYIN_TRIGGERED = auto()
    COMPLETED = auto()


@dataclass
class CounterpartyRisk:
    """
    Risk profile for a counterparty.

    Tracks historical behavior, current exposures, and risk metrics.

    Attributes:
        counterparty_id: Unique identifier
        credit_rating: Current credit rating
        total_trades: Number of trades settled
        failed_settlements: Number of failed settlements
        late_settlements: Number of late settlements
        gross_exposure: Current gross exposure
        net_exposure: Current net exposure
        margin_posted: Margin collateral posted
    """

    counterparty_id: str
    credit_rating: CreditRating = CreditRating.BBB
    registration_date: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    # Historical performance
    total_trades: int = 0
    failed_settlements: int = 0
    late_settlements: int = 0
    successful_settlements: int = 0

    # Current exposures
    gross_exposure: float = 0.0
    net_exposure: float = 0.0
    pending_deliveries: float = 0.0
    pending_receipts: float = 0.0

    # Collateral
    margin_posted: float = 0.0
    margin_required: float = 0.0
    margin_call_pending: bool = False

    # Risk metrics
    var_95: float = 0.0  # Value at Risk (95%)
    expected_shortfall: float = 0.0  # Expected Shortfall
    max_single_exposure: float = 0.0

    # Tracking
    last_updated: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def failure_rate(self) -> float:
        """Historical settlement failure rate."""
        if self.total_trades == 0:
            return 0.0
        return self.failed_settlements / self.total_trades

    @property
    def on_time_rate(self) -> float:
        """Rate of on-time settlements."""
        if self.total_trades == 0:
            return 1.0
        return self.successful_settlements / self.total_trades

    @property
    def default_probability(self) -> float:
        """
        Adjusted default probability based on rating and history.

        Uses base rating probability adjusted by historical performance.
        """
        base_prob = self.credit_rating.default_probability

        # Adjust based on failure history
        if self.failure_rate > 0.1:
            # More than 10% failure rate - significant increase
            return min(1.0, base_prob * 3)
        elif self.failure_rate > 0.05:
            return min(1.0, base_prob * 2)
        elif self.failure_rate > 0.01:
            return min(1.0, base_prob * 1.5)
        else:
            return base_prob

    @property
    def is_margin_compliant(self) -> bool:
        """Check if margin requirements are met."""
        return self.margin_posted >= self.margin_required

    @property
    def margin_shortfall(self) -> float:
        """Calculate margin shortfall if any."""
        return max(0, self.margin_required - self.margin_posted)

    def record_settlement(
        self,
        success: bool,
        on_time: bool,
        value: float,
    ) -> None:
        """Record a settlement outcome."""
        self.total_trades += 1
        if success:
            if on_time:
                self.successful_settlements += 1
            else:
                self.late_settlements += 1
        else:
            self.failed_settlements += 1

        self._update_credit_rating()
        self.last_updated = datetime.now(timezone.utc)

    def _update_credit_rating(self) -> None:
        """Update credit rating based on performance."""
        if self.total_trades < 10:
            return  # Not enough history

        failure_rate = self.failure_rate

        # Downgrade on poor performance
        if failure_rate > 0.15:
            self._downgrade(2)
        elif failure_rate > 0.10:
            self._downgrade(1)
        elif failure_rate < 0.01 and self.total_trades > 50:
            # Upgrade on excellent performance
            self._upgrade(1)

    def _downgrade(self, levels: int) -> None:
        """Downgrade credit rating."""
        ratings = list(CreditRating)
        current_idx = ratings.index(self.credit_rating)
        new_idx = min(len(ratings) - 1, current_idx + levels)
        self.credit_rating = ratings[new_idx]

    def _upgrade(self, levels: int) -> None:
        """Upgrade credit rating."""
        ratings = list(CreditRating)
        current_idx = ratings.index(self.credit_rating)
        new_idx = max(0, current_idx - levels)
        self.credit_rating = ratings[new_idx]


@dataclass
class DeliveryFailureModel:
    """
    Probabilistic model for delivery failure prediction.

    Combines stylized base failure rates by liquidity tier, a market-stress
    multiplier and counterparty characteristics to predict the likelihood and
    impact of delivery failures. No external market data is used, past or present:
    the rates are parameters, not estimates, and ``failure_history`` holds only
    failures recorded during the simulation.

    Factors considered:
    - Counterparty credit rating
    - Historical failure rate
    - Trade size relative to market
    - Security liquidity
    - Market stress conditions
    """

    # Base failure probabilities by security liquidity
    base_failure_rates: Dict[str, float] = field(
        default_factory=lambda: {
            "high_liquidity": 0.001,  # 0.1% for liquid stocks
            "medium_liquidity": 0.005,  # 0.5% for medium
            "low_liquidity": 0.02,  # 2% for illiquid
        }
    )

    # Market stress multiplier
    stress_multiplier: float = 1.0

    # Historical failures for learning
    failure_history: List[Dict[str, Any]] = field(default_factory=list)

    def predict_failure_probability(
        self,
        counterparty: CounterpartyRisk,
        ticker: str,
        quantity: int,
        value: float,
        liquidity_tier: str = "medium_liquidity",
    ) -> float:
        """
        Predict probability of delivery failure.

        Args:
            counterparty: Counterparty risk profile
            ticker: Stock ticker
            quantity: Trade quantity
            value: Trade value
            liquidity_tier: Security liquidity tier

        Returns:
            Probability of failure (0-1)
        """
        base_rate = self.base_failure_rates.get(liquidity_tier, 0.01)

        # Counterparty adjustment
        cp_adj = counterparty.credit_rating.risk_weight

        # Historical performance adjustment
        if counterparty.failure_rate > 0.05:
            hist_adj = 2.0
        elif counterparty.failure_rate > 0.01:
            hist_adj = 1.5
        else:
            hist_adj = 1.0

        # Size adjustment (larger trades = higher risk)
        if value > 100_000_000:  # >100M FMU
            size_adj = 1.5
        elif value > 10_000_000:  # >10M FMU
            size_adj = 1.2
        else:
            size_adj = 1.0

        # Combined probability
        prob = base_rate * cp_adj * hist_adj * size_adj * self.stress_multiplier

        return min(1.0, prob)

    def predict_buyin_cost(
        self,
        ticker: str,
        quantity: int,
        reference_price: float,
        liquidity_tier: str = "medium_liquidity",
    ) -> Tuple[float, float]:
        """
        Predict expected buy-in cost if delivery fails.

        R2025 Rule 6.4.1.4 prices a buy-in at least 2 % above the previous
        average price (or the prevailing market price, if higher). This
        estimate applies the 2 % to ``reference_price`` and adds a stylized
        impact by liquidity tier.

        Returns:
            (expected_cost, worst_case_cost)
        """
        # R2025 Rule 6.4.1.4's 2 % premium
        fme_premium = 0.02

        # Additional market impact based on liquidity
        if liquidity_tier == "high_liquidity":
            impact = 0.005  # 0.5% additional
        elif liquidity_tier == "medium_liquidity":
            impact = 0.02  # 2% additional
        else:
            impact = 0.10  # 10% for illiquid

        expected_price = reference_price * (1 + fme_premium + impact)
        worst_case_price = reference_price * (1 + fme_premium + impact * 2)

        expected_cost = quantity * expected_price
        worst_case_cost = quantity * worst_case_price

        return expected_cost, worst_case_cost

    def record_failure(
        self,
        counterparty_id: str,
        ticker: str,
        quantity: int,
        value: float,
        buyin_cost: float,
    ) -> None:
        """Record a failure for model improvement."""
        self.failure_history.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "counterparty_id": counterparty_id,
                "ticker": ticker,
                "quantity": quantity,
                "value": value,
                "buyin_cost": buyin_cost,
                "buyin_premium": (buyin_cost / value - 1) if value > 0 else 0,
            }
        )

    def set_stress_level(self, multiplier: float) -> None:
        """Set market stress multiplier."""
        self.stress_multiplier = max(1.0, multiplier)


@dataclass
class MarginRequirement:
    """
    Margin requirement calculation and tracking.

    Calculates initial and variation margin based on:
    - Gross exposure
    - Risk-weighted exposure
    - Volatility
    - Counterparty risk
    """

    counterparty_id: str
    calculation_time: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    # Components
    initial_margin: float = 0.0
    variation_margin: float = 0.0
    additional_margin: float = 0.0

    # Breakdown
    exposure_margin: float = 0.0
    volatility_margin: float = 0.0
    concentration_margin: float = 0.0
    credit_margin: float = 0.0

    # Thresholds
    margin_call_threshold: float = 0.80  # Call at 80% utilization

    @property
    def required_margin(self) -> float:
        """Total required margin."""
        return self.initial_margin + self.variation_margin + self.additional_margin


@dataclass
class SettlementRiskAssessment:
    """
    Result of settlement risk assessment for a trade.

    Contains risk metrics and recommendations.
    """

    trade_id: str
    assessment_time: datetime
    buyer_id: str
    seller_id: str
    ticker: str
    quantity: int
    price: float
    trade_value: float

    # Risk metrics
    buyer_default_probability: float
    seller_default_probability: float
    joint_default_probability: float
    delivery_failure_probability: float

    # Expected losses
    expected_loss: float
    unexpected_loss: float  # 99th percentile
    worst_case_loss: float

    # Recommendations
    requires_margin_increase: bool
    margin_increase_amount: float
    risk_flags: List[str]

    @property
    def risk_level(self) -> str:
        """Categorize risk level."""
        if self.expected_loss / self.trade_value > 0.05:
            return "HIGH"
        elif self.expected_loss / self.trade_value > 0.01:
            return "MEDIUM"
        else:
            return "LOW"


@dataclass
class SettlementRiskModel:
    """
    Main settlement risk modeling engine.

    Integrates counterparty risk, delivery failure modeling,
    and margin calculations.

    Attributes:
        counterparties: Registered counterparty profiles
        delivery_model: Failure prediction model
        margin_rate: Base margin rate
        settlement_days: T+N settlement period
    """

    counterparties: Dict[str, CounterpartyRisk] = field(default_factory=dict)
    delivery_model: DeliveryFailureModel = field(default_factory=DeliveryFailureModel)

    # Configuration
    margin_rate: float = 0.10  # 10% base margin
    settlement_days: int = 3  # T+3
    concentration_threshold: float = 0.25  # 25% single counterparty limit

    # Exposure tracking
    system_gross_exposure: float = 0.0
    system_net_exposure: float = 0.0

    # Settlement records kept during the run
    settlement_history: List[Dict[str, Any]] = field(default_factory=list)

    # Thread safety
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def register_counterparty(
        self,
        counterparty_id: str,
        initial_rating: str = "BBB",
        initial_margin: float = 0.0,
    ) -> CounterpartyRisk:
        """
        Register a new counterparty.

        Args:
            counterparty_id: Unique identifier
            initial_rating: Initial credit rating
            initial_margin: Initial margin deposit

        Returns:
            CounterpartyRisk profile
        """
        with self._lock:
            rating = CreditRating[initial_rating.upper()]

            profile = CounterpartyRisk(
                counterparty_id=counterparty_id,
                credit_rating=rating,
                margin_posted=initial_margin,
            )

            self.counterparties[counterparty_id] = profile
            return profile

    def get_counterparty(self, counterparty_id: str) -> Optional[CounterpartyRisk]:
        """Get counterparty profile."""
        return self.counterparties.get(counterparty_id)

    def assess_trade_risk(
        self,
        trade_id: str,
        buyer_id: str,
        seller_id: str,
        ticker: str,
        quantity: int,
        price: float,
    ) -> SettlementRiskAssessment:
        """
        Assess settlement risk for a proposed trade.

        Args:
            trade_id: Trade identifier
            buyer_id: Buyer counterparty ID
            seller_id: Seller counterparty ID
            ticker: Stock ticker
            quantity: Trade quantity
            price: Trade price

        Returns:
            SettlementRiskAssessment with full risk analysis
        """
        with self._lock:
            trade_value = quantity * price

            # Get counterparty profiles
            buyer = self.counterparties.get(buyer_id)
            seller = self.counterparties.get(seller_id)

            if not buyer:
                buyer = self._create_default_profile(buyer_id)
            if not seller:
                seller = self._create_default_profile(seller_id)

            # Calculate default probabilities
            buyer_dp = buyer.default_probability
            seller_dp = seller.default_probability

            # Joint default (assuming independence)
            joint_dp = buyer_dp * seller_dp

            # Delivery failure probability. The model has no per-security
            # liquidity input: every trade is assessed at the medium tier.
            liquidity = "medium_liquidity"
            delivery_fp = self.delivery_model.predict_failure_probability(
                seller, ticker, quantity, trade_value, liquidity
            )

            # Expected loss calculation
            # Loss if buyer defaults = trade value (seller has securities, no payment)
            # Loss if seller defaults = buy-in cost - trade value
            buyin_cost, worst_buyin = self.delivery_model.predict_buyin_cost(
                ticker, quantity, price, liquidity
            )

            expected_loss = (
                buyer_dp * trade_value * 0.5  # LGD assumption: 50%
                + delivery_fp * (buyin_cost - trade_value)
            )

            # Unexpected loss (99th percentile approximation)
            unexpected_loss = expected_loss * 2.5

            # Worst case loss
            worst_case_loss = trade_value + (worst_buyin - trade_value)

            # Risk flags
            risk_flags = []
            if buyer_dp > 0.05:
                risk_flags.append("HIGH_BUYER_DEFAULT_RISK")
            if seller_dp > 0.05:
                risk_flags.append("HIGH_SELLER_DEFAULT_RISK")
            if delivery_fp > 0.05:
                risk_flags.append("HIGH_DELIVERY_FAILURE_RISK")
            if trade_value > 100_000_000:
                risk_flags.append("LARGE_TRADE_EXPOSURE")
            if liquidity == "low_liquidity":
                risk_flags.append("ILLIQUID_SECURITY")

            # Margin requirements
            requires_margin = len(risk_flags) > 0
            margin_increase = 0.0
            if requires_margin:
                margin_increase = expected_loss * 1.5

            return SettlementRiskAssessment(
                trade_id=trade_id,
                assessment_time=datetime.now(timezone.utc),
                buyer_id=buyer_id,
                seller_id=seller_id,
                ticker=ticker,
                quantity=quantity,
                price=price,
                trade_value=trade_value,
                buyer_default_probability=buyer_dp,
                seller_default_probability=seller_dp,
                joint_default_probability=joint_dp,
                delivery_failure_probability=delivery_fp,
                expected_loss=expected_loss,
                unexpected_loss=unexpected_loss,
                worst_case_loss=worst_case_loss,
                requires_margin_increase=requires_margin,
                margin_increase_amount=margin_increase,
                risk_flags=risk_flags,
            )

    def _create_default_profile(self, counterparty_id: str) -> CounterpartyRisk:
        """Create default profile for unknown counterparty."""
        profile = CounterpartyRisk(
            counterparty_id=counterparty_id,
            credit_rating=CreditRating.BB,  # Conservative default
        )
        self.counterparties[counterparty_id] = profile
        return profile

    def calculate_margin(
        self,
        counterparty_id: str,
        pending_settlements: Optional[List[Dict]] = None,
    ) -> MarginRequirement:
        """
        Calculate margin requirement for a counterparty.

        Args:
            counterparty_id: Counterparty ID
            pending_settlements: List of pending settlement obligations

        Returns:
            MarginRequirement with detailed breakdown
        """
        with self._lock:
            cp = self.counterparties.get(counterparty_id)
            if not cp:
                raise ValueError(f"Counterparty {counterparty_id} not registered")

            # Calculate exposure-based margin
            gross_exposure = cp.gross_exposure
            exposure_margin = gross_exposure * self.margin_rate

            # Volatility margin (based on settlement period risk)
            avg_volatility = 0.02  # 2% daily
            settlement_volatility = avg_volatility * math.sqrt(self.settlement_days)
            volatility_margin = gross_exposure * settlement_volatility * 2.33  # 99% CI

            # Concentration margin
            concentration_margin = 0.0
            if cp.max_single_exposure > self.concentration_threshold * gross_exposure:
                concentration_margin = (
                    cp.max_single_exposure
                    - self.concentration_threshold * gross_exposure
                ) * 0.5

            # Credit margin (based on rating)
            credit_margin = gross_exposure * cp.credit_rating.default_probability * 0.5

            # Total initial margin
            initial_margin = (
                exposure_margin
                + volatility_margin
                + concentration_margin
                + credit_margin
            )

            # Variation margin (mark-to-market)
            variation_margin = 0.0  # Would need price changes

            # Additional margin for stress scenarios
            additional_margin = 0.0
            if self.delivery_model.stress_multiplier > 1.5:
                additional_margin = initial_margin * 0.2

            margin = MarginRequirement(
                counterparty_id=counterparty_id,
                initial_margin=initial_margin,
                variation_margin=variation_margin,
                additional_margin=additional_margin,
                exposure_margin=exposure_margin,
                volatility_margin=volatility_margin,
                concentration_margin=concentration_margin,
                credit_margin=credit_margin,
            )

            # Update counterparty
            cp.margin_required = margin.required_margin
            cp.margin_call_pending = not cp.is_margin_compliant

            return margin

    def record_settlement(
        self,
        counterparty_id: str,
        trade_id: str,
        ticker: str,
        quantity: int,
        value: float,
        success: bool,
        on_time: bool,
        buyin_cost: Optional[float] = None,
    ) -> None:
        """
        Record settlement outcome for learning.

        Updates counterparty profile and failure model.
        """
        with self._lock:
            cp = self.counterparties.get(counterparty_id)
            if cp:
                cp.record_settlement(success, on_time, value)

            if not success and buyin_cost:
                self.delivery_model.record_failure(
                    counterparty_id, ticker, quantity, value, buyin_cost
                )

            self.settlement_history.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "counterparty_id": counterparty_id,
                    "trade_id": trade_id,
                    "ticker": ticker,
                    "quantity": quantity,
                    "value": value,
                    "success": success,
                    "on_time": on_time,
                    "buyin_cost": buyin_cost,
                }
            )

    def update_exposure(
        self,
        counterparty_id: str,
        gross_exposure: float,
        net_exposure: float,
        pending_deliveries: float,
        pending_receipts: float,
    ) -> None:
        """Update counterparty exposure."""
        with self._lock:
            cp = self.counterparties.get(counterparty_id)
            if cp:
                cp.gross_exposure = gross_exposure
                cp.net_exposure = net_exposure
                cp.pending_deliveries = pending_deliveries
                cp.pending_receipts = pending_receipts
                cp.last_updated = datetime.now(timezone.utc)

    def post_margin(self, counterparty_id: str, amount: float) -> bool:
        """
        Post margin collateral.

        Returns:
            True if margin requirements now met
        """
        with self._lock:
            cp = self.counterparties.get(counterparty_id)
            if not cp:
                return False

            cp.margin_posted += amount
            cp.margin_call_pending = not cp.is_margin_compliant
            return cp.is_margin_compliant

    def withdraw_margin(
        self,
        counterparty_id: str,
        amount: float,
    ) -> Tuple[bool, float]:
        """
        Withdraw excess margin.

        Returns:
            (success, withdrawn_amount)
        """
        with self._lock:
            cp = self.counterparties.get(counterparty_id)
            if not cp:
                return False, 0.0

            excess = cp.margin_posted - cp.margin_required
            withdrawable = max(0, min(amount, excess))

            if withdrawable > 0:
                cp.margin_posted -= withdrawable
                return True, withdrawable

            return False, 0.0

    def get_system_risk_summary(self) -> Dict[str, Any]:
        """Get system-wide risk summary."""
        with self._lock:
            total_gross = exact_sum(cp.gross_exposure for cp in self.counterparties.values())
            total_net = exact_sum(cp.net_exposure for cp in self.counterparties.values())
            total_margin_posted = exact_sum(
                cp.margin_posted for cp in self.counterparties.values()
            )
            total_margin_required = exact_sum(
                cp.margin_required for cp in self.counterparties.values()
            )

            # Count risk categories
            high_risk_count = sum(
                1
                for cp in self.counterparties.values()
                if cp.credit_rating.value >= CreditRating.B.value
            )

            margin_calls = sum(
                1 for cp in self.counterparties.values() if cp.margin_call_pending
            )

            return {
                "counterparty_count": len(self.counterparties),
                "total_gross_exposure": total_gross,
                "total_net_exposure": total_net,
                "total_margin_posted": total_margin_posted,
                "total_margin_required": total_margin_required,
                "margin_coverage_ratio": (
                    total_margin_posted / total_margin_required
                    if total_margin_required > 0
                    else float("inf")
                ),
                "high_risk_counterparties": high_risk_count,
                "margin_calls_pending": margin_calls,
                "stress_multiplier": self.delivery_model.stress_multiplier,
                "settlement_failure_rate": (
                    sum(1 for s in self.settlement_history if not s["success"])
                    / len(self.settlement_history)
                    if self.settlement_history
                    else 0.0
                ),
            }

    def set_stress_level(self, level: str) -> None:
        """
        Set market stress level.

        Args:
            level: "normal", "elevated", "high", "extreme"
        """
        multipliers = {
            "normal": 1.0,
            "elevated": 1.5,
            "high": 2.0,
            "extreme": 3.0,
        }
        self.delivery_model.set_stress_level(multipliers.get(level, 1.0))
